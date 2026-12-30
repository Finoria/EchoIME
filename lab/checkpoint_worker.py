"""Experimental context-aware pruning and limited second looks. No fixture access."""

import itertools

from lab import long_beam as beam
from lab import long_slots as slots
from lab import phrase_vote as vote
from lab import phrase_worker as phrase
from lab import select_strict as strict
from lab import select_worker as batch
from lab import spoken_tail as tails
from lab.end_worker import EndWorker
from lab.spoken_worker import adjust
from predict import Superseded, rank, scores

PLANS = ("guided", "review")
COMBOS = ("1+2", "2+1", "2+2")


def follow(fast, ctx, heads, rest, first, last, stop):
    """Estimate how well each dictionary syllable leads into its last character.

    Use the shared left context as a cheap proxy for the second step. Both
    terms of the difference come from the same model call. The proxy only
    picks branches, never the final order.
    """
    import numpy as np

    beam.check(stop)
    out = {}
    if rest and heads:
        initials = list(dict.fromkeys(t[0] for t in rest))
        values = beam.score(fast, ctx, [*initials, *rest], stop)
        strength = dict.fromkeys(initials, float("-inf"))
        for t in rest:
            strength[t[0]] = max(strength[t[0]], values[t] - values[t[0]])
        lead = beam.step(fast, ctx, heads, [fast.vocab[ch] for ch in initials])
        beam.check(stop)
        continuation = np.array([strength[ch] for ch in initials])
        batches = {}
        for h, row in zip(heads, lead, strict=True):
            # Preserve eight plain starts even when the proxy is misleading.
            positions = set(np.argsort(-row, kind="stable")[:8])
            positions.update(np.argsort(-(row + continuation), kind="stable")[:16])
            accepted = {initials[j] for j in positions}
            batches[h] = [h + t for t in rest if t[0] in accepted]
        # Rescore complete phrases. Do not add scores from different
        # head-conditioned trees to rank the proposals.
        full = [w for words in batches.values() for w in words]
        scores_by_word = beam.score(fast, ctx, full, stop)
        for h, words in batches.items():
            order = sorted(words, key=scores_by_word.get, reverse=True)
            # The joint and per-head trees can reorder near ties. Resolve
            # only ambiguous cuts with the original full dictionary pass.
            close = (
                len(order) > 5
                and scores_by_word[order[4]] - scores_by_word[order[5]] <= 0.18
            )
            if close:
                local = beam.score(fast, ctx + h, rest, stop)
                order = [h + t for t in sorted(rest, key=local.get, reverse=True)[:5]]
            for w in order[:5]:
                out[w] = ("suffix", h)
    if first and last:
        for h, pieces in tails.character_tails(
            fast, ctx, heads[:4], first, last, stop
        ).items():
            for part in pieces:
                out.setdefault(h + part, ("chars", h))
    return out


def extend(fast, lex, other, key, ctx, known, stop):
    """Keep r152's cuts and slot allocation and change only the suffix pass."""
    import numpy as np

    beam.check(stop)
    if len(key) not in (3, 4) or not set(key) <= beam.INITIALS or not ctx.strip():
        return {}
    if len(ctx) > 60:
        return tails.extend(fast, lex, other, key, ctx, known, stop)
    cache = {}

    def fetch(spelling):
        beam.check(stop)
        if spelling not in cache:
            cache[spelling] = [
                w
                for w in beam.fragments(lex, other, spelling)
                if len(w) == len(spelling) and all(ch in fast.vocab for ch in w)
            ]
        return cache[spelling]

    candidates = {}
    for cut in (1, 2) if len(key) == 3 else (2,):
        heads = fetch(key[:cut])
        rest = fetch(key[cut:])
        if not heads:
            continue
        values = beam.score(fast, ctx, heads, stop)
        heads = sorted(heads, key=values.get, reverse=True)[: (4 if cut == 1 else 8)]
        if len(key) - cut == 2:
            candidates.update(
                follow(fast, ctx, heads, rest, fetch(key[-2]), fetch(key[-1]), stop)
            )
        elif rest:
            single = beam.step(fast, ctx, heads, [fast.vocab[ch] for ch in rest])
            beam.check(stop)
            for h, row in zip(heads, single, strict=True):
                for j in np.argsort(-row, kind="stable")[:5]:
                    candidates.setdefault(h + rest[j], ("suffix", h))
    return batch.pack(
        fast, ctx, {w: v for w, v in candidates.items() if w not in known}, stop
    )


def review(fast, ctx, words, prior, raw, kinds, stop):
    """Adjust only near-tied joins and the saturated lower pages.

    With the existing -6 floor, very different low-likelihood phrases can
    tie at the floor. Preserve the first page and soften that floor below it.
    """
    beam.check(stop)
    values = scores(words, prior, raw)
    order = sorted(words, key=values.get, reverse=True)
    adjusted = dict(prior)
    gaps = []
    for i, (a, b) in enumerate(itertools.pairwise(order)):
        if (
            kinds.get(a) == "suffix"
            and kinds.get(b) in COMBOS
            and len(a) == len(b)
            and values[a] - values[b] <= 0.18
            and (i == 0 or values[order[i - 1]] - values[a] > 1e-6)
            and raw[b] / len(b) > -6
        ):
            gaps.append((a, b))
    if gaps:
        quick = beam.score(fast, ctx, [w for pair in gaps for w in pair], stop)
        for a, b in gaps:
            if (quick[b] - quick[a]) / len(b) >= 0.18:
                # Place the review winner just before the newer proposal.
                adjusted[b] = prior.get(b, 0) + values[a] - values[b] + 1e-7
    for w in order[6:]:
        per_char = raw[w] / len(w)
        if per_char < -6:
            adjusted[w] = prior.get(w, 0) - min(0.54, (-6 - per_char) * 0.5)
    return adjusted


class Worker(vote.VoteWorker):
    def __init__(self, plan, **kwargs):
        if plan not in PLANS:
            raise ValueError("Unsupported checkpoint plan")
        super().__init__(**kwargs)
        self.plan = plan

    def _shortlist(self, key, ctx, q, stop):
        page, weights = EndWorker._shortlist(self, key, ctx, q, stop)
        if len(key) not in (3, 4):
            return page, weights
        try:
            beam.check(stop)
            reason, leader = (
                vote.fast_choice(self.fast, ctx, page, stop)
                if len(key) == 3
                else ("search", None)
            )
            if reason == "partial":
                words, prior = page, weights
                best, kinds = (), {}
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
                skip = strict.confident(self.fast, ctx, len(key), words, stop)
                if not skip:
                    search = extend if self.plan == "guided" else tails.extend
                    extra = search(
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
                if len(words) > 1:
                    raw = self.final_scores(ctx, words, stop)
                    if leader and best:
                        prior, reason = adjust(
                            self.fast,
                            self.model,
                            ctx,
                            page,
                            words,
                            prior,
                            raw,
                            leader,
                            False,
                            stop,
                        )
                    original = rank(words, prior, raw)
                    prior = review(
                        self.fast,
                        ctx,
                        words,
                        prior,
                        raw,
                        {w: kinds[w] for w in best},
                        stop,
                    )
                    self.record(original, rank(words, prior, raw))
                reason = ("skip/" if skip else "run/") + reason
        except Superseded:
            raise
        except Exception:  # noqa: BLE001 - optional scoring must not take down typing
            self.failures += 1
            return page, weights
        beam.check(stop)
        if self.phrase_trace:
            self.phrase_trace(kinds, best, len(best), reason)
        return words, prior

    def record(self, before, after):
        """Synthetic replay can record ordering changes here."""
