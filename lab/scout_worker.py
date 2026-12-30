"""Experimental bounded character search. No fixtures, profiles or user history."""

from lab import long_beam as beam
from lab import spoken_tail as tails

PLANS = ("swap", "extra")
WIDTH = 48
BRANCH = 5
SLOTS = 4


def best(fast, ctx, words, stop):
    """Keep only paths of one depth. Score together, never add logits across calls."""
    words = list(dict.fromkeys(words))
    if not words:
        return []
    values = beam.score(fast, ctx, words, stop)
    return sorted(words, key=values.get, reverse=True)[:WIDTH]


def advance(fast, ctx, heads, alphabet, stop):
    import numpy as np

    beam.check(stop)
    if not heads or not alphabet:
        return []
    rows = beam.step(fast, ctx, heads, [fast.vocab[ch] for ch in alphabet])
    beam.check(stop)
    return [
        head + alphabet[j]
        for head, row in zip(heads, rows, strict=True)
        for j in np.argsort(-row, kind="stable")[:BRANCH]
    ]


def scout(fast, lex, other, key, ctx, known, stop):
    """Read one initial at a time. Permit paths absent from the two-letter index."""
    beam.check(stop)
    if (
        len(key) not in (3, 4)
        or not set(key) <= beam.INITIALS
        or not ctx.strip()
        or len(ctx) > 60
    ):
        return {}
    parts = {}

    def fetch(k):
        beam.check(stop)
        if k not in parts:
            parts[k] = tuple(
                w
                for w in beam.fragments(lex, other, k)
                if len(w) == len(k) and all(c in fast.vocab for c in w)
            )
        return parts[k]

    heads = best(fast, ctx, fetch(key[0]), stop)
    generated = advance(fast, ctx, heads, fetch(key[1]), stop)
    # Rejoin the dictionary at the second depth. Keep a two-character
    # reading intact even if a character in it has no stand-alone reading.
    pairs = fetch(key[:2])
    heads = best(fast, ctx, [*generated, *pairs], stop)
    if len(key) == 4:
        heads = best(fast, ctx, advance(fast, ctx, heads, fetch(key[2]), stop), stop)
    candidates = advance(fast, ctx, heads, fetch(key[-1]), stop)
    if not candidates:
        return {}
    starts, ends = set(pairs), set(fetch(key[-2:]))
    singles = set(fetch(key[0]))

    def kind(w):
        if len(w) == 3:
            phrase = w[:2] in starts or (w[0] in singles and w[1:] in ends)
        else:
            phrase = w[:2] in starts and w[2:] in ends
        return "suffix" if phrase else "chars"

    return {w: kind(w) for w in candidates if w not in known}


def select(fast, ctx, original, found, stop, plan):
    """Protect the four diversified slots; compete for the rest or add four."""
    beam.check(stop)
    if (
        plan not in PLANS
        or len(original) > tails.LIMIT
        or not set(original).isdisjoint(found)
    ):
        raise ValueError("Invalid search budget")
    if not found:
        return original
    combined = {**original, **found}
    scores = beam.score(fast, ctx, list(combined), stop)

    def value(w):
        return scores[w] / len(w) - (0.32 if combined[w] == "chars" else 0.0)

    if plan == "extra":
        return {
            **original,
            **{w: found[w] for w in sorted(found, key=value, reverse=True)[:SLOTS]},
        }
    protected = list(original)[: tails.LIMIT - SLOTS]
    available = [w for w in combined if w not in protected]
    winners = set(
        protected
        + sorted(available, key=value, reverse=True)[: tails.LIMIT - len(protected)]
    )
    # Preserve original order for survivors, including exact ties.
    return {
        **{w: v for w, v in original.items() if w in winners},
        **{w: found[w] for w in sorted(found, key=value, reverse=True) if w in winners},
    }


class Search:
    """Injected in one isolated replay process. Keep the original ranking policy."""

    def __init__(self, plan):
        if plan not in PLANS:
            raise ValueError("Unsupported plan")
        self.plan = plan

    def extend(self, fast, lex, other, key, ctx, known, stop):
        original = tails.extend(fast, lex, other, key, ctx, known, stop)
        found = scout(fast, lex, other, key, ctx, known.union(original), stop)
        return select(fast, ctx, original, found, stop, self.plan)

    def append(self, words, prior, extra):
        if self.plan == "swap" or len(extra) <= tails.LIMIT:
            return tails.append(words, prior, extra)
        if len(extra) > tails.LIMIT + SLOTS or not set(extra).isdisjoint(words):
            raise ValueError("Invalid additional proposals")
        front = dict(list(extra.items())[: tails.LIMIT])
        out, weights = tails.append(words, prior, front)
        for word, tag in list(extra.items())[tails.LIMIT :]:
            weights[word] = 0.18 * len(out) - {"suffix": 1.95, "chars": 2.4}[tag]
            out.append(word)
        return out, weights
