"""Experimental initial-spelling ranker. No installation or service entry point."""

import math
from dataclasses import dataclass
from types import SimpleNamespace

from cassotis import Dictionary
from echo_dual import Background, select
from lab.build_solo import DB
from lab.expand import Expansion, penalty
from lab.initial_pool import additions, eligible
from lab.initial_protect import append_best
from lab.initial_right import rerank
from predict import Superseded, fingerprint, rank


@dataclass(frozen=True)
class Policy:
    label: str
    limit: int = 0
    anchored: bool = False
    skip_lead: float | None = None


POLICIES = {
    "dual": Policy("双模型原版"),
    "protect": Policy("上轮保留名单", 6),
    "fixed": Policy("固定基准 · 6 词", 6, True),
    "two": Policy("固定基准 · 2 词", 2, True),
    "demand": Policy("按需补词 · 2 词", 2, True, 1.25),
}


def has_lead(pool, scores, threshold):
    if threshold is None or len(pool) < 2 or not scores:
        return False
    top = sorted(
        (max(-6, scores[w] / len(w)) - penalty(i, True) for i, w in enumerate(pool)),
        reverse=True,
    )
    return top[0] - top[1] >= threshold


def extend(policy, expansion, fast, source, key, ctx, q, stop):
    # Capture the ordinary fast pass without changing its input, prior or order.
    observed = {}

    def score(before, words):
        values = fast.score(before, words)
        observed.update(values)
        return values

    old, weights = select(
        expansion, SimpleNamespace(score=score), key, ctx, q, stop=stop, guard=True
    )
    n = len(old)
    if stop.is_set():
        raise Superseded
    pool = list(dict.fromkeys([*q.words, *expansion.extra(key)]))
    if (
        len(pool) > 18
        and len(pool) > len(q.words)
        and (
            observed.keys() != set(pool)
            or not all(map(math.isfinite, observed.values()))
        )
    ):
        raise RuntimeError("Unusable first-stage scores")
    if policy.limit == 0 or not 2 <= n < 24:
        return old, weights, n, "original"
    if has_lead(pool, observed, policy.skip_lead):
        return old, weights, n, "lead"
    extra = additions("both", expansion.lex, source(), key, pool)
    if not extra:
        return old, weights, n, "empty"
    if stop.is_set():
        raise Superseded
    words, adjusted = append_best(
        old, weights, extra, len(pool), fast.score(ctx, extra)
    )
    if stop.is_set():
        raise Superseded
    words = words[: n + policy.limit]
    return words, {w: adjusted[w] for w in words if w in adjusted}, n, "append"


class StableInitial(Background):
    """Single serial worker. The original shortlist size travels with the query."""

    def __init__(self, policy, observe=None, **kwargs):
        super().__init__(**kwargs)
        self.policy = policy
        self.observe = observe
        self.side = None

    def source(self):
        if self.side is None:
            self.side = Dictionary(DB)
        return SimpleNamespace(db=self.side.db, readings=self.side.decoder.readings)

    def _drop_fast(self):
        if self.side is not None:
            self.side.close()
            self.side = None
        super()._drop_fast()

    def _run(self, v, stop, key, ctx, q, after, mode, capture, due, profile):
        def ordinary():
            if self.observe:
                self.observe("bypass", 0, 0)
            return super(StableInitial, self)._run(
                v, stop, key, ctx, q, after, mode, capture, due, profile
            )

        if stop.is_set() or self.version != v:
            return
        if (
            profile is not None
            or capture is not None
            or self.disabled
            or not ctx.strip()
        ):
            return ordinary()
        try:
            if not self._ready():
                return ordinary()
            if self.expansion is None:
                if self.lex is None:
                    self.lex = Dictionary()
                self.expansion = Expansion(self.lex)
            if not eligible(key, ctx, q, self.expansion.lex.decoder):
                return ordinary()
            words, weights, n, state = extend(
                self.policy, self.expansion, self.fast, self.source, key, ctx, q, stop
            )
        except Superseded:
            return
        if stop.is_set() or self.version != v:
            return
        if self.observe:
            self.observe(state, n, len(words) - n)
        # Only augmented, right-context requests need a different scoring rule.
        info = None
        if self.policy.anchored and after and len(words) > n:
            info = (words, weights, n, stop)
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
            query_info=info,
        )

    def rank_query(self, before, after, query_info, capture):
        words, priors, count, stop = query_info
        suffix = after[:4]

        def evaluate(batch):
            if stop.is_set():
                raise Superseded
            result = self.model.score(before, batch)
            if result.keys() != set(batch) or not all(
                map(math.isfinite, result.values())
            ):
                raise RuntimeError("Incomplete right-context scores")
            return tuple(result[w] for w in batch)

        raw = self.cache.lookup(
            fingerprint("score", before, words), lambda: evaluate(words)
        )
        if stop.is_set():
            raise Superseded
        joint = self.cache.lookup(
            fingerprint("right", before, suffix, words),
            lambda: evaluate([w + suffix for w in words]),
        )
        if stop.is_set():
            raise Superseded
        if any(v is None or not math.isfinite(v) for v in (*raw, *joint)):
            raise RuntimeError("Invalid cached score")
        # Derive the center from the original prefix of this exact query.
        # Cache only raw logits so different prefix lengths cannot reuse a center.
        order, _ = rerank(
            rank, words, priors, dict(zip(words, raw, strict=True)), joint, count
        )
        return order
