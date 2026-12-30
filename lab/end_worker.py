"""Offline sentence-end prototype, directly usable as a serial ranking worker."""

from types import SimpleNamespace

from cassotis import Dictionary
from echo_dual import Background
from lab.end_rank import append, extras
from lab.expand import Expansion
from lab.initial_pool import eligible
from lab.stable_initial import POLICIES, StableInitial, extend
from predict import Superseded


class EndWorker(StableInitial):
    """r147 two-word base. Only re-examine unscoped sentence-end initials."""

    def __init__(self, **kwargs):
        super().__init__(POLICIES["two"], **kwargs)
        self.probe_failures = 0

    def _shortlist(self, key, ctx, q, stop):
        scores = {}

        def score(before, words):
            values = self.fast.score(before, words)
            scores.update((w, values[w]) for w in words)
            return values

        words, weights, n, _ = extend(
            self.policy,
            self.expansion,
            SimpleNamespace(score=score),
            self.source,
            key,
            ctx,
            q,
            stop,
        )
        if 2 <= n < 24:
            pool = list(dict.fromkeys([*q.words, *self.expansion.extra(key), *scores]))
            try:
                more, _ = extras("lift", key, "", words, pool, scores, self.fast, stop)
                return append(words, weights, more)
            except Superseded:
                raise
            except Exception:  # noqa: BLE001 - optional ORT call, retain the valid shortlist
                self.probe_failures += 1
        return words, weights

    def _run(self, v, stop, key, ctx, q, after, mode, capture, due, profile):
        if stop.is_set() or v != self.version:
            return
        if (
            after
            or capture is not None
            or profile is not None
            or not ctx.strip()
            or self.disabled
            or q.weights
            or q.tails
        ):
            return super()._run(
                v, stop, key, ctx, q, after, mode, capture, due, profile
            )
        try:
            if not self._ready():
                return Background._run(
                    self, v, stop, key, ctx, q, after, mode, capture, due, profile
                )
            if self.expansion is None:
                if self.lex is None:
                    self.lex = Dictionary()
                self.expansion = Expansion(self.lex)
            if not eligible(key, ctx, q, self.expansion.lex.decoder):
                return Background._run(
                    self, v, stop, key, ctx, q, after, mode, capture, due, profile
                )
            words, weights = self._shortlist(key, ctx, q, stop)
        except Superseded:
            return
        if not stop.is_set() and v == self.version:
            self._infer(
                v, ctx, words, weights, mode, q.tails, None, "", stop, due, None
            )
