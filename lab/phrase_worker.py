"""Offline length-specific initial ranking. No label, service or training interface."""

from lab import long_beam as beam
from lab import long_slots as slots
from lab.end_worker import EndWorker
from predict import Superseded

PLANS = ("base", "wide", "length", "lead", "agree", "both")
GAP = 0.65
MAX_LAG = 0.60


def lead_reason(model, ctx, page, stop):
    """Avoid a second search on a strong complete lead or mostly partial matches."""
    words = [w for w in page if len(w) == 3]
    if len(words) * 2 < len(page):
        return "partial"
    if len(words) < 2:
        return ""
    values = beam.score(model, ctx, words, stop)
    top = sorted((v / 3 for v in values.values()), reverse=True)
    return "lead" if top[0] >= -4.6 and top[0] - top[1] >= GAP else ""


def supported(model, ctx, page, best, stop):
    """Compare equal-length strings within one tree, not independent score scales."""
    words = [w for w in page if len(w) == 3]
    if not words or not best:
        return best
    scores = beam.score(model, ctx, [*words, *best], stop)
    floor = max(scores[w] for w in words) - 3 * MAX_LAG
    return tuple(w for w in best if scores[w] >= floor)


def choose(model, lex, source, key, ctx, page, plan, stop):
    beam.check(stop)
    if plan == "base":
        return {}, (), 0, "base"
    short = len(key) == 3
    if short and plan in ("lead", "both"):
        reason = lead_reason(model, ctx, page, stop)
        beam.check(stop)
        if reason:
            return {}, (), 0, reason
    args = (model, lex, source(), key, ctx, set(page))
    search = "small" if short and plan != "wide" else "join"
    kinds, best = beam.propose(*args, search, stop)
    if short or plan == "wide":
        if "whole" in kinds.values():
            _, whole = beam.propose(*args, "whole", stop)
            best = slots.split(kinds, whole, best)
        else:
            best = best[:2]
    n = len(best)
    if short and plan in ("agree", "both"):
        best = supported(model, ctx, page, best, stop)
    return kinds, best, n, "search"


class PhraseWorker(EndWorker):
    def __init__(self, plan, phrase_trace=None, **kwargs):
        if plan not in PLANS:
            raise ValueError("Unknown phrase plan")
        super().__init__(**kwargs)
        self.plan = plan
        self.phrase_trace = phrase_trace
        self.failures = 0

    def _shortlist(self, key, ctx, q, stop):
        page, weights = super()._shortlist(key, ctx, q, stop)
        if len(key) not in (3, 4):
            return page, weights
        try:
            kinds, best, n, reason = choose(
                self.fast,
                self.expansion.lex,
                self.source,
                key,
                ctx,
                page,
                self.plan,
                stop,
            )
            result = slots.append(page, weights, kinds, best, "guard")
        except Superseded:
            raise
        except Exception:  # noqa: BLE001 - preserve a valid original page on optional backend errors
            self.failures += 1
            return page, weights
        beam.check(stop)
        if self.phrase_trace:
            self.phrase_trace(kinds, best, n, reason)
        return result
