"""Versioned, single-worker prediction. Tk can consume ranking before generation."""

import sqlite3
import sys
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from hashlib import blake2b
from queue import Empty, Queue
from threading import Event, Lock
from time import monotonic
from typing import Protocol

import drama
from cassotis import Dictionary, Model
from completion import segment
from feedback import Pace


class Backend(Protocol):
    def score(self, before: str, words: list[str]) -> dict[str, float]: ...
    def predict(self, before: str, word: str) -> tuple[str, list[float]]: ...
    def close(self) -> None: ...


class Steps:
    def __init__(self):
        self.parts = ()

    def accept(self, count=1):
        result = "".join(self.parts[:count])
        self.parts = self.parts[count:]
        return result


def scores(words, memory, logits):
    def score(w):
        personal = memory.get(w, 0)
        prior = -0.18 * words.index(w)
        lm = logits.get(w)
        value = max(-6, lm / len(w)) if lm is not None else (-3 if logits else 0)
        return prior + value + personal

    return {w: score(w) for w in words}


def rank(words, memory, logits):
    return sorted(words, key=scores(words, memory, logits).__getitem__, reverse=True)


class ShortCache:
    """Small, expiring in-RAM cache. No context strings or personal weights in entries."""

    def __init__(self, clock=monotonic):
        self.clock = clock
        self.rows = OrderedDict()
        self.lock = Lock()
        self.generation = 0

    def clear(self):
        with self.lock:
            self.rows.clear()
            self.generation += 1

    def expire(self):
        with self.lock:
            self._expire()

    def _expire(self):
        now = self.clock()
        while self.rows and next(iter(self.rows.values()))[0] <= now:
            self.rows.popitem(last=False)

    def lookup(self, key, compute):
        with self.lock:
            generation = self.generation
            self._expire()
            if key in self.rows:
                return self.rows[key][1]
        result = compute()
        with self.lock:
            if generation == self.generation:
                self.rows[key] = (self.clock() + 45, result)
                if len(self.rows) > 48:
                    self.rows.popitem(last=False)
        return result


def fingerprint(*parts):
    return blake2b(repr(parts).encode("utf8"), digest_size=16).digest()


ERRORS = (OSError, RuntimeError, ValueError, AttributeError, sqlite3.Error)


class Superseded(Exception):
    pass


def make_engine():
    if "--dual" in sys.argv:
        from echo_dual import Background

        engine = Background()
        engine.enable_async_load()
        return engine
    return Predictor()


LOAD_MODES = ("按需加载", "启动预热", "空闲释放")
DUAL_WARM = "双模型预热"


class Predictor:
    def __init__(self, factory=Model):
        self.pool = ThreadPoolExecutor(1, thread_name_prefix="local-lm")
        self.cast_pool = ThreadPoolExecutor(1, thread_name_prefix="echo-role")
        self.out = Queue()
        self.early = Queue()
        self.cache = ShortCache()
        self.factory = factory
        self.model: Backend | None = None
        self.lex = None
        self.pending = None
        self.version = 0
        self.interrupt = Event()
        self.last_submit = 0.0

    def warmup(self):
        # Use the same serial worker as inference. No input, context or prediction.
        def load():
            if self.model is None:
                try:
                    self.model = self.factory()
                except ERRORS:
                    return False  # A later keystroke can retry normally.
            return True

        return self.pool.submit(load)

    def suspend(self):
        # Explicit AI off or private mode. Cancel before queueing cleanup so
        # a native call already in progress cannot publish a late completion.
        self.purge()
        return self.unload()

    def unload(self):
        # Preserve the optional fast ranker and its loader across idle periods.
        # The caller only requests this when there is no active composition.
        def release():
            if self.model is not None:
                self.model.close()
                self.model = None
            self.cache.clear()

        return self.pool.submit(release)

    def cancel(self):
        self.version += 1
        self.interrupt.set()
        if self.pending:
            self.pending.cancel()

    def purge(self):
        self.cancel()
        self.cache.clear()
        self.last_submit = 0.0
        self.poll()
        self.poll_order()

    def submit_query(
        self, key, ctx, q, *, after="", mode="均衡", capture=None, profile=None
    ):
        self.submit(
            ctx,
            q.words,
            q.weights,
            mode,
            q.tails,
            capture,
            after=after,
            profile=profile,
        )

    def submit(
        self,
        before,
        words,
        memory,
        mode="均衡",
        tails=None,
        capture=None,
        *,
        after="",
        profile=None,
        query_info=None,
    ):
        self.cancel()
        if not words:
            return
        now = monotonic()
        # A short burst can supersede the suffix before the model even finishes it.
        # Rank immediately. Only defer an uncached continuation during rapid typing.
        due = now + 0.044 if now - self.last_submit < 0.055 and len(words) > 1 else now
        self.last_submit = now
        self.interrupt = Event()
        self.pending = self.pool.submit(
            self._infer,
            self.version,
            before[-64:],
            list(words),
            dict(memory),
            mode,
            dict(tails or {}),
            capture,
            after[:12],
            self.interrupt,
            due,
            profile,
            query_info=query_info,
        )

    def _infer(
        self,
        v,
        before,
        words,
        memory,
        mode,
        tails,
        capture,
        after,
        interrupt,
        due,
        profile=None,
        *,
        query_info=None,
    ):
        order = rank(words, memory, {})
        status = "基础候选"
        try:
            if self.model is None:
                self.model = self.factory()
            if self.version != v:
                return
            if query_info is not None:
                order = self.rank_query(before, after, query_info, capture)
            elif len(words) > 1:

                def raw_scores():
                    scores = self.model.score(before, words)
                    return tuple(scores.get(w) for w in words)

                values = self.cache.lookup(
                    fingerprint("score", before, words), raw_scores
                )
                if interrupt.is_set():
                    return
                logits = {w: l for w, l in zip(words, values) if l is not None}
                if capture is not None:
                    capture.update(logits)
                if after and self.version == v:
                    # log P(right | left, candidate) = joint score minus prefix score.
                    # Keep a bounded preference; never concatenate right text into output.
                    suffix = after[:4]
                    candidates = [w for w in words if w in logits]

                    def joint_scores():
                        joined = [w + suffix for w in candidates]
                        both = self.model.score(before, joined)
                        return tuple(both.get(w) for w in joined)

                    try:
                        joint = self.cache.lookup(
                            fingerprint("right", before, suffix, candidates),
                            joint_scores,
                        )
                        cond = {
                            w: v - logits[w]
                            for w, v in zip(candidates, joint)
                            if v is not None
                        }
                        if len(cond) > 1:
                            baseline = sorted(cond.values())[len(cond) // 2]
                            for w, likelihood in cond.items():
                                memory[w] = memory.get(w, 0) + max(
                                    -1.4, min(3.8, (likelihood - baseline) * 0.65)
                                )
                    except ERRORS:
                        pass
                order = rank(words, memory, logits)
            if self.version != v:
                return
            status = self.model_status
            word = order[0]
            if after:
                self.out.put((v, order, (word,), "光标前后文排序"))
                return
            paced = isinstance(mode, Pace)
            is_actor = isinstance(profile, drama.Cue)
            if paced:
                pace, mode = mode, mode.mode
                if not is_actor:
                    if pace.defer:
                        # Empty parts let Tab and Space request a fresh post-commit tail.
                        self.out.put((v, order, (), "选词后再续写"))
                        return
                    self.early.put((v, order))
                    if interrupt.wait(pace.delay):
                        return
                    due = 0
            if is_actor:
                self.early.put((v, order))
                extra = drama.suggest(self.cast_pool, profile, word, interrupt)
                if interrupt.is_set() or v != self.version or profile.stop.is_set():
                    return
                if extra:
                    self.out.put((v, order, (word, extra), "对白角色 · 本地 Qwen"))
                    return
                profile = None
            if tails.get(word):
                self.out.put((v, order, (word, tails[word]), "角色口癖 · 文档补全"))
                return
            if profile:
                mode = profile.mode(mode)
                extra = profile.tail(before, word)
                if extra:
                    self.out.put((v, order, (word, extra), "本人表达偏好"))
                    return
            if not is_actor and not paced:
                self.early.put((v, order))

            parts = self.continue_word(before, word, mode, interrupt, due)
            if self.version == v:
                self.out.put((v, order, parts, status))
        except Superseded:
            return
        except ERRORS as exc:
            if interrupt.is_set():
                return
            word = order[0]
            if after:
                self.out.put((v, order, (word,), "光标前后文排序"))
                return
            if isinstance(mode, Pace) and mode.defer:
                self.out.put((v, order, (), "选词后再续写"))
            elif tails.get(word):
                self.out.put((v, order, (word, tails[word]), "角色口癖 · 文档补全"))
            else:
                self.out.put(
                    (
                        v,
                        order,
                        (word,),
                        status + " · " + (str(exc)[:22] or "推理不可用"),
                    )
                )

    model_status = "本机言泉模型 · 实时预测"

    def rank_query(self, before, after, query_info, capture):
        raise NotImplementedError

    def continue_word(self, before, word, mode, interrupt, due):
        def continuation():
            if interrupt.wait(max(0, due - monotonic()) if len(word) < 3 else 0):
                raise Superseded
            suffix, logs = self.model.predict(before, word)
            # A newer spelling may still have the same first choice. Purge
            # invalidates in-flight cache writes across privacy boundaries.
            if self.lex is None:
                self.lex = Dictionary()
            return suffix, logs, self.lex.strengths(suffix)

        cont = self.cache.lookup(fingerprint("continue", before, word), continuation)
        return segment(word, *cont, mode=mode)

    def poll_order(self):
        while True:
            try:
                v, order = self.early.get_nowait()
            except Empty:
                return None
            if v == self.version:
                return order

    def poll(self):
        while True:
            try:
                v, *row = self.out.get_nowait()
            except Empty:
                return None
            if v == self.version:
                self.poll_order()
                return row

    def _release(self):
        if self.lex:
            self.lex.close()
        if self.model:
            self.model.close()

    def close(self):
        self.cancel()
        self.pool.submit(self._release).result()
        self.cast_pool.shutdown(wait=False, cancel_futures=True)
        self.pool.shutdown(wait=True, cancel_futures=True)
        self.cache.clear()
