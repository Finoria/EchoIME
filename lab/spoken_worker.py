"""End-of-input experiments. No synthetic marker is returned to a caller."""

from lab import long_beam as beam
from lab import long_slots as slots
from lab import phrase_vote as previous
from lab import phrase_worker as phrase
from lab import spoken_tail as tails
from lab.end_worker import EndWorker
from predict import Superseded, scores

PLANS = ("vote", "duel", "pause", "tail", "mix")
MARKS = "。？"


def ending(model, ctx, words, raw, stop):
    """Estimate a boundary from two virtual continuations, with the same prefix."""
    if not words:
        return {}
    paired = [w + m for w in words for m in MARKS]
    values = beam.score(model, ctx, paired, stop)
    return {w: min(0.0, max(values[w + m] - raw[w] for m in MARKS)) for w in words}


def adjust(fast, model, ctx, page, words, prior, raw, leader, broad, stop):
    updated = dict(prior)
    ends = {}
    if broad:
        ends = ending(model, ctx, words, raw, stop)
        for w, v in ends.items():
            updated[w] = updated.get(w, 0) - min(1.8, 0.36 * max(0.0, -4.0 - v))
    values = scores(words, updated, raw)
    first = max(page, key=values.get)
    new = max(words, key=values.get)
    default = "pause" if broad else "search"
    if first != leader or new in page:
        return updated, default
    # Check old and new in the SAME fast-model batch. A strong old lead on
    # the original list alone cannot justify suppressing a good newcomer.
    quick = beam.score(fast, ctx, [first, new], stop)
    if not ends:
        ends = ending(model, ctx, [first, new], raw, stop)
    gain = values[new] - values[first]
    if gain <= 0.30 or quick[first] >= quick[new] or ends[first] - ends[new] >= 2.5:
        updated[first] = updated.get(first, 0) + gain + 1e-6
        return updated, "keep"
    return updated, "release"


class SpokenWorker(previous.VoteWorker):
    def __init__(self, plan, **kwargs):
        if plan not in PLANS:
            raise ValueError("Unknown spoken plan")
        super().__init__(**kwargs)
        self.strategy = plan

    def _shortlist(self, key, ctx, q, stop):
        if self.strategy == "vote" or len(key) not in (3, 4):
            return super()._shortlist(key, ctx, q, stop)
        page, weights = EndWorker._shortlist(self, key, ctx, q, stop)
        try:
            beam.check(stop)
            reason, leader = (
                previous.fast_choice(self.fast, ctx, page, stop)
                if len(key) == 3
                else ("search", None)
            )
            if reason == "partial":
                kinds, best = {}, ()
                words, prior = page, weights
            else:
                kinds, best, _, _ = phrase.choose(
                    self.fast,
                    self.expansion.lex,
                    self.source,
                    key,
                    ctx,
                    page,
                    "length",
                    stop,
                )
                words, prior = slots.append(page, weights, kinds, best, "guard")
                if self.strategy in ("tail", "mix"):
                    extra = tails.extend(
                        self.fast,
                        self.expansion.lex,
                        self.source(),
                        key,
                        ctx,
                        set(words),
                        stop,
                    )
                    words, prior = tails.append(words, prior, extra)
                    kinds.update(extra)
                    best = (*best, *extra)
                broad = self.strategy in ("pause", "mix")
                if (broad or (leader and best)) and len(words) > 1:
                    raw = self.final_scores(ctx, words, stop)
                    prior, reason = adjust(
                        self.fast,
                        self.model,
                        ctx,
                        page,
                        words,
                        prior,
                        raw,
                        leader,
                        broad,
                        stop,
                    )
        except Superseded:
            raise
        except Exception:  # noqa: BLE001 - return the prior page on any optional backend failure
            self.failures += 1
            return page, weights
        beam.check(stop)
        if self.phrase_trace:
            self.phrase_trace(kinds, best, len(best), reason)
        return words, prior
