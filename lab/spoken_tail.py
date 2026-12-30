"""Additional literal-initial paths. All fragments come from read-only dictionaries."""

from lab import long_beam as beam

LIMIT = 8


def character_tails(fast, ctx, heads, first, last, stop):
    """Allow two independent readings when a two-character phrase isn't indexed."""
    import numpy as np

    def alphabet(words):
        return [w for w in words if len(w) == 1 and w in fast.vocab]

    left, right = alphabet(first), alphabet(last)
    if not heads or not left or not right:
        return {}
    beam.check(stop)
    a = beam.step(fast, ctx, heads, [fast.vocab[w] for w in left])
    beam.check(stop)
    order = np.argsort(-a, axis=1, kind="stable")[:, :12]
    prefixes = [
        head + left[j] for head, row in zip(heads, order, strict=True) for j in row
    ]
    b = beam.step(fast, ctx, prefixes, [fast.vocab[w] for w in right])
    beam.check(stop)
    choices = {}
    for i, head in enumerate(heads):
        scores = {}
        for k, j in enumerate(order[i]):
            row = b[i * order.shape[1] + k]
            for m in np.argsort(-row, kind="stable")[:3]:
                scores[left[j] + right[m]] = float(a[i, j] + row[m])
        choices[head] = sorted(scores, key=scores.get, reverse=True)[:6]
    return choices


def extend(fast, lex, other, key, ctx, known, stop):
    """Score complete suffixes conditional on the head, keep diverse heads."""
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
                if all(ch in fast.vocab for ch in w)
            ]
        return parts[k]

    proposals = {}
    for cut in (1, 2) if len(key) == 3 else (2,):
        heads = fetch(key[:cut])
        tails = fetch(key[cut:])
        if not heads:
            continue
        values = beam.score(fast, ctx, heads, stop)
        heads = sorted(heads, key=values.get, reverse=True)[: (4 if cut == 1 else 8)]
        dynamic = {}
        if len(key) - cut == 2:
            dynamic = character_tails(
                fast, ctx, heads[:4], fetch(key[-2]), fetch(key[-1]), stop
            )
        for head in heads:
            if tails:
                scores = beam.score(fast, ctx + head, tails, stop)
                for tail in sorted(tails, key=scores.get, reverse=True)[:5]:
                    w = head + tail
                    if w not in known:
                        proposals.setdefault(w, ("suffix", head))
            for tail in dynamic.get(head, ()):
                w = head + tail
                if w not in known:
                    proposals.setdefault(w, ("chars", head))
    if not proposals:
        return {}
    # Do not compare uncalibrated logits from different per-head batches.
    values = beam.score(fast, ctx, list(proposals), stop)

    def value(w):
        return values[w] / len(w) - (0.32 if proposals[w][0] == "chars" else 0.0)

    ordered = sorted(proposals, key=value, reverse=True)
    out = {}
    represented = set()
    for word in ordered:
        kind, head = proposals[word]
        if head not in represented:
            represented.add(head)
            out[word] = kind
            if len(out) == LIMIT // 2:
                break
    for word in ordered:
        out[word] = proposals[word][0]
        if len(out) == LIMIT:
            break
    return out


def append(words, weights, tail):
    if len(tail) > LIMIT or not set(words).isdisjoint(tail) or len(words) > 29:
        raise ValueError("Invalid tail budget")
    words, prior = list(words), dict(weights)
    for w, tag in tail.items():
        cost = {"suffix": 1.95, "chars": 2.4}[tag]
        prior[w] = 0.18 * len(words) - cost
        words.append(w)
    return words, prior
