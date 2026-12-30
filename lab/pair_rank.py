"""Offline r148 experiment. Score a bounded set of rejected words with the suffix."""

from math import isfinite

from lab.expand import penalty
from predict import Superseded

LIMIT = 96
ADD = 4
SUFFIX = 2


def rescue(words, weights, key, ctx, after, pool, raw, fast, stop, *, use_suffix):
    """Keep all existing finalists and priors. Never return any part of the suffix."""
    if stop.is_set():
        raise Superseded
    room = min(ADD, 24 - len(words))
    if room <= 0 or not after or len(key) != 2:
        return words, weights, 0
    if len(set(pool)) != len(pool) or not set(words) <= set(pool):
        raise ValueError("Inconsistent source pool")
    taken = set(words)
    rejected = {
        w: penalty(i, True)
        for i, w in enumerate(pool)
        if w not in taken and len(w) == len(key)
    }
    if not rejected:
        return words, weights, 0
    if not all(w in raw and isfinite(raw[w]) for w in rejected):
        raise ValueError("Missing prefix scores")
    # Use unclipped scores to break ties in the very long tail.
    left = {w: raw[w] / len(w) - prior for w, prior in rejected.items()}
    probe = sorted(left, key=left.get, reverse=True)[:LIMIT]
    if use_suffix:
        suffix = after[:SUFFIX]
        joined = [w + suffix for w in probe]
        values = fast.score(ctx, joined)
        if stop.is_set():
            raise Superseded
        if values.keys() != set(joined) or not all(map(isfinite, values.values())):
            raise ValueError("Missing suffix scores")
        for w in probe:
            left[w] += 0.65 * (values[w + suffix] - raw[w])
        probe.sort(key=left.get, reverse=True)
    result = list(words)
    adjusted = dict(weights)
    for w in probe[:room]:
        adjusted[w] = 0.18 * len(result) - rejected[w]
        result.append(w)
    return result, adjusted, len(probe)


def relaxed(rank, words, priors, scores, joint, count):
    """Ablation of final-score saturation, keeping the reference median unchanged."""
    if not 2 <= count <= len(words):
        raise ValueError("Invalid reference list")
    cond = {w: v - scores[w] for w, v in zip(words, joint, strict=True)}
    center = sorted(cond[w] for w in words[:count])[count // 2]
    weights = dict(priors)
    for w, likelihood in cond.items():
        weights[w] = weights.get(w, 0) + max(
            -1.4, min(6.0, (likelihood - center) * 0.65)
        )
    return rank(words, weights, scores), center
