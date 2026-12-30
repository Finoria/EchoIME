"""Bounded suffix lookup for literal initials. Synthetic, unscoped ranking only."""

from collections import defaultdict

from lab import long_beam as beam
from lab import long_slots as slots
from lab import phrase_vote as vote
from lab import phrase_worker as phrase
from lab import spoken_tail as tails
from lab.end_worker import EndWorker
from lab.spoken_worker import adjust
from predict import Superseded

STRATEGIES = ("gate", "compact", "wide", "auto")
TAGS = ("chars", "suffix")


def confident(fast, ctx, width, words, stop):
    """Compare existing full-length options together, before any extra tail work."""
    beam.check(stop)
    full = [w for w in words if len(w) == width]
    if len(full) < 2:
        return False
    raw = beam.score(fast, ctx, full, stop)
    a, b = sorted(raw.values(), reverse=True)[:2]
    return a / width >= -4.6 and (a - b) / width >= phrase.GAP


def follow(fast, ctx, heads, dict_tails, first, last, wide, stop):
    """One tree per remaining depth. Keep the two readings of a dictionary
    phrase together. Only an independently verified single character can
    also participate in the free pairing path.
    """
    import numpy as np

    beam.check(stop)
    endings = defaultdict(list)
    for w in dict_tails:
        endings[w[0]].append(w[1])
    letters = list(dict.fromkeys([*endings, *first]))
    finals = list(dict.fromkeys([*(w[1] for w in dict_tails), *last]))
    if not heads or not letters or not finals:
        return {}
    left = {v: i for i, v in enumerate(letters)}
    right = {v: i for i, v in enumerate(finals)}
    first_ids = np.array([left[ch] for ch in first], dtype=np.int64)
    last_ids = np.array([right[ch] for ch in last], dtype=np.int64)
    logits = beam.step(fast, ctx, heads, [fast.vocab[w] for w in letters])
    beam.check(stop)
    paths = {}
    for i, (h, row) in enumerate(zip(heads, logits, strict=True)):
        # Keep the same number of dictionary branches overall, spreading
        # them over more leading fragments in the wide policy.
        n = (10 if wide else 20) if i < 4 else (6 if wide else 12)
        for j in np.argsort(-row[: len(endings)], kind="stable")[:n]:
            paths[h + letters[j]] = (i, j, False)
        if i < (8 if wide else 4) and len(last_ids):
            for k in np.argsort(-row[first_ids], kind="stable")[: (8 if wide else 12)]:
                j = first_ids[k]
                paths[h + letters[j]] = (i, j, True)
    if not paths:
        return {}
    out = beam.step(fast, ctx, list(paths), [fast.vocab[w] for w in finals])
    beam.check(stop)
    grouped = defaultdict(dict)
    for (prefix, (i, j, dynamic)), row in zip(paths.items(), out, strict=True):
        h = heads[i]
        for ch in endings.get(letters[j], ()):
            grouped[h, "suffix"][prefix + ch] = logits[i, j] + row[right[ch]]
        if dynamic:
            for k in np.argsort(-row[last_ids], kind="stable")[:3]:
                ch = last[k]
                grouped[h, "chars"][prefix + ch] = logits[i, j] + row[last_ids[k]]
    result = {}
    for (h, tag), scores in grouped.items():
        for w in sorted(scores, key=scores.get, reverse=True)[
            : (5 if tag == "suffix" else 6)
        ]:
            result.setdefault(w, (tag, h))
    return result


def pack(fast, ctx, proposals, stop):
    if not proposals:
        return {}
    values = beam.score(fast, ctx, list(proposals), stop)

    def value(w):
        return values[w] / len(w) - (0.32 if proposals[w][0] == "chars" else 0)

    ordered = sorted(proposals, key=value, reverse=True)
    out = {}
    seen = set()
    for w in ordered:
        tag, h = proposals[w]
        if h not in seen:
            seen.add(h)
            out[w] = tag
            if len(out) == tails.LIMIT // 2:
                break
    for w in ordered:
        out[w] = proposals[w][0]
        if len(out) == tails.LIMIT:
            break
    return out


def extend(fast, lex, other, key, ctx, known, stop, wide):
    """Generate only dictionary-checked candidates. No persistent cache."""
    beam.check(stop)
    if len(key) not in (3, 4) or not set(key) <= beam.INITIALS or not ctx.strip():
        return {}
    parts = {}

    def fetch(k):
        beam.check(stop)
        if k not in parts:
            parts[k] = [
                w
                for w in beam.fragments(lex, other, k)
                if len(w) == len(k) and all(ch in fast.vocab for ch in w)
            ]
        return parts[k]

    proposals = {}
    for cut in (1, 2) if len(key) == 3 else (2,):
        heads = fetch(key[:cut])
        rest = fetch(key[cut:])
        if not heads:
            continue
        values = beam.score(fast, ctx, heads, stop)
        width = (4 if cut == 1 else 8) * (2 if wide else 1)
        heads = sorted(heads, key=values.get, reverse=True)[:width]
        if len(key) - cut == 2:
            extra = follow(
                fast, ctx, heads, rest, fetch(key[-2]), fetch(key[-1]), wide, stop
            )
            for w, tag in extra.items():
                if w not in known:
                    proposals.setdefault(w, tag)
        elif rest:
            import numpy as np

            logits = beam.step(fast, ctx, heads, [fast.vocab[ch] for ch in rest])
            beam.check(stop)
            for h, row in zip(heads, logits, strict=True):
                for j in np.argsort(-row, kind="stable")[:5]:
                    if h + rest[j] not in known:
                        proposals.setdefault(h + rest[j], ("suffix", h))
    return pack(fast, ctx, proposals, stop)


class SelectWorker(vote.VoteWorker):
    def __init__(self, plan, **kwargs):
        if plan not in STRATEGIES:
            raise ValueError("Unsupported policy")
        super().__init__(**kwargs)
        self.strategy = plan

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
                skip = self.strategy in ("gate", "auto") and confident(
                    self.fast, ctx, len(key), words, stop
                )
                if not skip:
                    args = (
                        self.fast,
                        self.expansion.lex,
                        self.source(),
                        key,
                        ctx,
                        set(words),
                        stop,
                    )
                    extra = (
                        tails.extend(*args)
                        if self.strategy == "gate"
                        else extend(*args, wide=self.strategy != "compact")
                    )
                    words, prior = tails.append(words, prior, extra)
                    kinds.update(extra)
                    best = (*best, *extra)
                if leader and best:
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
                        False,
                        stop,
                    )
                reason = ("skip/" if skip else "run/") + reason
        except Superseded:
            raise
        except Exception:  # noqa: BLE001 - preserve the original page on an optional backend failure
            self.failures += 1
            return page, weights
        beam.check(stop)
        if self.phrase_trace:
            self.phrase_trace(kinds, best, len(best), reason)
        return words, prior


def validate_routes(ts, hits, plan):
    from lab.long_bench import target

    for t, row in zip(ts, hits, strict=True):
        reason = row["reason"]
        best = row["best"]
        width = len(t.case.key)
        if row["offered"] != len(best):
            raise ValueError("Wrong number of proposals")
        if reason in ("bypass", "partial"):
            if best or (reason == "partial" and (not target(t) or width != 3)):
                raise ValueError("Invalid pass-through")
            continue
        route, _, action = reason.partition("/")
        n = sum(k in TAGS for k in best.values())
        allowed = ({"1+2", "2+1"} if width == 3 else {"2+2"}) | {"whole", *TAGS}
        if (
            not target(t)
            or route not in ("skip", "run")
            or action not in ("search", "keep", "release", "review")
            or route == "skip"
            and (n or plan not in ("gate", "auto"))
            or width != 3
            and action != "search"
            or action == "release"
            and row["first"] not in best
            or n > tails.LIMIT
            or len(best) - n > (5 if width == 3 else 3)
            or any(len(w) != width or tag not in allowed for w, tag in best.items())
        ):
            raise ValueError("Invalid proposal trace")
