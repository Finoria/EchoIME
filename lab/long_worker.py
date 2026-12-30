"""Experimental long-initial ranking on the r149 serial worker. No service hook."""

from lab.end_worker import EndWorker
from lab.long_beam import PLANS, append, check, propose
from predict import Superseded


class LongWorker(EndWorker):
    def __init__(self, plan, observe=None, **kwargs):
        if plan not in PLANS:
            raise ValueError("Unknown proposal plan")
        super().__init__(**kwargs)
        self.plan = plan
        self.trace = observe
        self.composition_failures = 0

    def _shortlist(self, key, ctx, q, stop):
        page, weights = super()._shortlist(key, ctx, q, stop)
        if len(key) not in (3, 4):
            return page, weights
        check(stop)
        try:
            kinds, best = (
                ({}, ())
                if self.plan == "base"
                else propose(
                    self.fast,
                    self.expansion.lex,
                    self.source(),
                    key,
                    ctx,
                    set(page),
                    self.plan,
                    stop,
                )
            )
            result = append(page, weights, kinds, best, self.plan)
        except Superseded:
            raise
        except Exception:  # noqa: BLE001 - optional fast backend or side lexicon
            self.composition_failures += 1
            return page, weights
        check(stop)
        if self.trace:
            self.trace(key, ctx, tuple(page), kinds, best)
        return result
