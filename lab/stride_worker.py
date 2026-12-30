"""Bounded search after r155's original eight proposals, without fixture access."""

from lab import long_beam as beam
from lab import scout_worker as scout

PLANS = ("reach", "lean")
SECOND = 96
FANOUT = 12
COMMON = 160


def evidence(fast, ctx, known, original, width, stop):
    """One common score scale for the existing full-length candidates."""
    words = sorted(w for w in known.union(original) if len(w) == width)
    if len(words) < 2:
        return None
    values = beam.score(fast, ctx, words, stop)
    a, b = sorted(values.values(), reverse=True)[:2]
    return (a / width, (a - b) / width)


def second(fast, ctx, heads, letters, pairs, stop):
    """Expand one letter per verified pronunciation, then rejoin intact pairs."""
    import numpy as np

    beam.check(stop)
    batch = list(pairs)
    if heads and letters:
        matrix = beam.step(fast, ctx, heads, [fast.vocab[c] for c in letters])
        beam.check(stop)
        # Word pairs retain their dictionary readings, including characters
        # with no matching single-character reading.
        words = [
            h + letters[j]
            for h, row in zip(heads, matrix, strict=True)
            for j in np.argsort(-row, kind="stable")[:FANOUT]
        ]
        batch = words + batch
    batch = list(dict.fromkeys(batch))
    if not batch:
        return []
    values = beam.score(fast, ctx, batch, stop)
    return sorted(batch, key=values.get, reverse=True)[:SECOND]


def find(fast, lex, other, key, ctx, blocked, stop, plan):
    beam.check(stop)
    if plan not in PLANS:
        raise ValueError("Unknown character search")
    if (
        len(key) not in (3, 4)
        or not set(key) <= beam.INITIALS
        or not ctx.strip()
        or len(ctx) > 60
    ):
        return {}

    def pieces(spelling):
        beam.check(stop)
        return [
            w
            for w in beam.fragments(lex, other, spelling)
            if len(w) == len(spelling) and all(ch in fast.vocab for ch in w)
        ]

    def singles(k):
        letters = pieces(k)
        return letters[:COMMON] if plan == "lean" else letters

    # The first character always uses the entire original dictionary.
    first = pieces(key[0])
    heads = scout.best(fast, ctx, first, stop)
    pairs = pieces(key[:2])
    heads = second(fast, ctx, heads, singles(key[1]), pairs, stop)
    if len(key) == 4:
        heads = scout.best(
            fast, ctx, scout.advance(fast, ctx, heads, singles(key[2]), stop), stop
        )
    batch = scout.advance(fast, ctx, heads, singles(key[-1]), stop)
    if not batch:
        return {}
    starts, ends = set(pairs), set(pieces(key[-2:]))
    initial = set(first)

    def indexed(word):
        if len(word) == 3:
            return word[:2] in starts or (word[0] in initial and word[1:] in ends)
        return word[:2] in starts and word[2:] in ends

    return {w: ("suffix" if indexed(w) else "chars") for w in batch if w not in blocked}


class Search(scout.Search):
    def __init__(self, variant, skip=None):
        super().__init__("extra")
        if variant not in PLANS:
            raise ValueError("Unknown search variant")
        self.variant = variant
        self.skip = skip
        self.decision = None

    def extend(self, fast, lex, other, key, ctx, known, stop):
        original = scout.tails.extend(fast, lex, other, key, ctx, known, stop)
        signal = evidence(fast, ctx, known, original, len(key), stop)
        skip = bool(self.skip and self.skip(signal))
        beam.check(stop)
        self.decision = {
            "signal": list(signal) if signal is not None else None,
            "skip": skip,
        }
        if skip:
            return original
        found = find(
            fast, lex, other, key, ctx, known.union(original), stop, self.variant
        )
        return scout.select(fast, ctx, original, found, stop, "extra")
