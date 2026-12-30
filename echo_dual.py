"""Optional cascade on the same serial worker as Echo's normal ranking."""

import hashlib
import math
from dataclasses import replace
from pathlib import Path
from threading import Event
from time import monotonic

from cassotis import Dictionary
from lab.expand import Expansion, order, penalty
from lab.models import Keys
from predict import Predictor


def verified_model():
    root = Path(__file__).resolve().parent
    folder = root / ".venv" / "models"
    files = set()
    for row in (root / "lab" / "SHA256SUMS").read_text(encoding="utf8").splitlines():
        digest, name = row.split()
        if not name.startswith("rerank-6x256."):
            continue
        if (
            Path(name).name != name
            or hashlib.sha256((folder / name).read_bytes()).hexdigest() != digest
        ):
            raise ValueError("8M model verification failed")
        files.add(name)
    if len(files) != 3:
        raise ValueError("8M model manifest incomplete")
    return Keys("8m", folder)


def select(expansion, fast, key, ctx, q, *, stop=None, guard=False):
    original = q.words, q.weights
    if not ctx.strip():
        return original
    extra = expansion.extra(key)
    words = list(dict.fromkeys([*q.words, *extra]))
    if len(words) == len(q.words) or (stop and stop.is_set()):
        return original
    protect = guard and key in expansion.lex.decoder.syllables
    keep = 18
    if len(words) > keep:
        try:
            logits = fast.score(ctx[-64:], words)
            if logits.keys() != set(words) or not all(
                map(math.isfinite, logits.values())
            ):
                return original
            best = order(words, len(q.words), logits)
        except Exception:  # noqa: BLE001 - optional ORT can raise several native errors
            return original
        # Reserve all scoped terms. If they crowd the shortlist, keep Echo's page.
        reserved = [w for w in q.words if w in q.weights or w in q.tails]
        if protect:
            reserved = list(
                dict.fromkeys(reserved + [w for w in q.words if len(w) == 1][:3])
            )
        if len(reserved) >= keep:
            return original
        chosen = set(list(dict.fromkeys([*reserved, *best]))[:keep])
        # Small mixed-spelling matches can be displaced by generated phrases.
        if guard and len(extra) <= keep:
            chosen.update([w for w in extra if w not in chosen][:6])
    else:
        chosen = set(words)
    page = []
    weights = {}
    for i, w in enumerate(words):
        if w in chosen:
            # Predictor applies its own linear prior to the compressed page.
            weights[w] = q.weights.get(w, 0) + 0.18 * len(page) - penalty(i, True)
            if protect and len(w) == 1:
                weights[w] += 0.6
            page.append(w)
    return page, weights


class Background(Predictor):
    def __init__(self, fast_factory=verified_model, **kwargs):
        super().__init__(**kwargs)
        self.fast_factory = fast_factory
        self.fast = None
        self.expansion = None
        self.disabled = None
        self.loading = None
        self.loader = None
        self.writer_warmup = None

    def warmup_dual(self):
        """Prime both local models without a query or waiting on the UI thread."""
        self.writer_warmup = self.warmup()

        def start():
            if not self.disabled:
                try:
                    # The ordinary first query can adopt the same pending load.
                    # Never wait on the loader from the serial inference worker.
                    self._ready()
                except Exception as exc:  # noqa: BLE001 - optional native backend
                    self.disabled = type(exc).__name__

        self.pool.submit(start)

    def warm_state(self):
        """Nonblocking status. Never adopt or dispose a model from the UI."""
        loading = self.loading
        writer = self.writer_warmup
        complete = loading is not None and loading.done()
        if self.disabled or (complete and (loading.cancelled() or loading.exception())):
            return "failed"
        if self.model is None:
            if (
                writer
                and writer.done()
                and (writer.cancelled() or writer.exception() or not writer.result())
            ):
                return "failed"
            return "loading"
        if self.fast is not None or complete:
            return "ready"
        return "loading"

    def _ready(self):
        if self.fast is None:
            if self.loader is not None:
                if self.loading is None:
                    self.loading = self.loader.submit(self.fast_factory)
                if not self.loading.done():
                    return False
                self.fast = self.loading.result()
                self.loading = None
            else:
                self.fast = self.fast_factory()
        return True

    def enable_async_load(self):
        from concurrent.futures import ThreadPoolExecutor

        self.loader = ThreadPoolExecutor(1, thread_name_prefix="echo-load")

    def submit_query(
        self, key, ctx, q, *, after="", mode="均衡", capture=None, profile=None
    ):
        self.cancel()
        if not q.words:
            return
        now = monotonic()
        due = (
            now + 0.044 if now - self.last_submit < 0.055 and len(q.words) > 1 else now
        )
        self.last_submit = now
        self.interrupt = Event()
        snapshot = replace(
            q,
            words=list(q.words),
            weights=dict(q.weights),
            tails=dict(q.tails),
            canonical={},
        )
        self.pending = self.pool.submit(
            self._run,
            self.version,
            self.interrupt,
            key,
            ctx[-64:],
            snapshot,
            after[:12],
            mode,
            capture,
            due,
            profile,
        )

    def _run(self, v, stop, key, ctx, q, after, mode, capture, due, profile):
        if stop.is_set():
            return
        words, weights = q.words, q.weights
        if ctx.strip() and not self.disabled:
            try:
                if self._ready():
                    if stop.is_set():
                        return
                    if self.expansion is None:
                        if self.lex is None:
                            self.lex = Dictionary()
                        self.expansion = Expansion(self.lex)
                    if not stop.is_set():
                        words, weights = select(
                            self.expansion,
                            self.fast,
                            key,
                            ctx,
                            q,
                            stop=stop,
                            guard=True,
                        )
            except Exception as exc:  # noqa: BLE001 - native optional backend
                self.disabled = type(exc).__name__
        if not stop.is_set() and self.version == v:
            self._infer(
                v,
                ctx,
                words,
                weights,
                mode,
                q.tails,
                capture,
                after,
                stop,
                due,
                profile,
            )

    def _clear_extra(self):
        if self.expansion:
            self.expansion.extra.cache_clear()
        self.cache.clear()

    def purge(self):
        super().purge()
        # Serialized behind any in-flight native call, before the next query.
        return self.pool.submit(self._clear_extra)

    @staticmethod
    def _close_unused(future):
        if not future.cancelled() and future.exception() is None:
            future.result().close()

    def _drop_fast(self):
        pending, self.loading = self.loading, None
        if pending is not None and not pending.cancel():
            # Native initialization cannot be interrupted. Detach the result
            # immediately and dispose it on completion, even after re-enable.
            pending.add_done_callback(self._close_unused)
        fast, self.fast = self.fast, None
        self.expansion = None
        if fast is not None:
            fast.close()

    def suspend(self):
        super().suspend()
        return self.pool.submit(self._drop_fast)

    def _release(self):
        if self.loader is not None:
            self.loader.shutdown(wait=False, cancel_futures=True)
        self._clear_extra()
        self._drop_fast()
        super()._release()
