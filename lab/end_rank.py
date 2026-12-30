"""Sentence-end shortlist extension. No access to examples or user storage."""

from math import isfinite

from lab.expand import penalty
from predict import Superseded

# Unmodified finalists always come first and retain all their original priors.
# The optional neutral pass sees dictionary words alone, without the input.
PLANS = {"two": 0, "clip": 4, "raw": 4, "lift": 4, "one": 1}
PROBE = 64


def extras(plan, key, after, words, pool, raw, fast, stop):
    if stop.is_set():
        raise Superseded
    room = min(24 - len(words), PLANS[plan])
    if after or room <= 0 or len(words) < 2 or not 2 <= len(key) <= 6:
        return [], 0
    taken = set(words)
    if not taken.issubset(pool) or len(set(pool)) != len(pool):
        raise ValueError("Missing or duplicate candidate")
    prior = {
        w: penalty(i, True)
        for i, w in enumerate(pool)
        if w not in taken and len(w) == len(key)
    }
    if not prior:
        return [], 0
    if any(w not in raw or not isfinite(raw[w]) for w in prior):
        raise ValueError("Incomplete fast scores")
    mean = {w: raw[w] / len(w) for w in prior}
    if plan == "clip":
        mean = {w: max(-6, score) for w, score in mean.items()}
    # Use the same dictionary prior in all variants, including the first cut.
    selected = sorted(prior, key=lambda w: mean[w] - prior[w], reverse=True)[:PROBE]
    probes = 0
    if plan in ("lift", "one"):
        if stop.is_set():
            raise Superseded
        neutral = fast.score("", selected)
        if stop.is_set():
            raise Superseded
        if neutral.keys() != set(selected) or not all(map(isfinite, neutral.values())):
            raise ValueError("Incomplete neutral scores")
        probes = len(selected)
        for w in selected:
            mean[w] -= 0.5 * neutral[w] / len(w)
        selected.sort(key=lambda w: mean[w] - prior[w], reverse=True)
    if stop.is_set():
        raise Superseded
    return [(w, prior[w]) for w in selected[:room]], probes


def append(words, weights, more):
    if not more:
        return words, weights
    out = list(words)
    adjusted = dict(weights)
    for word, cost in more:
        if word in out or len(out) >= 24:
            raise ValueError("Invalid extension")
        adjusted[word] = 0.18 * len(out) - cost
        out.append(word)
    return out, adjusted
