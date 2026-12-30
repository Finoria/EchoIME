"""Bounded composition of dictionary fragments with the local 8M model."""

from collections import defaultdict
from math import isfinite

from decoder import INITIALS
from lab.initial_pool import additions, lookup, merge
from predict import Superseded

FRAGMENTS = 448
PER_LETTER = 16
PROPOSALS = 3
PLANS = {"base": 0, "whole": 0, "small": 6, "join": 28, "guard": 28}


def check(stop):
    if stop.is_set():
        raise Superseded


def score(model, ctx, words, stop):
    check(stop)
    values = model.score(ctx, words)
    check(stop)
    if values.keys() != set(words) or not all(map(isfinite, values.values())):
        raise ValueError("Incomplete phrase scores")
    return values


def fragments(lex, other, key):
    """Check exact pronunciation per fragment, including polyphonic characters."""
    if not 1 <= len(key) <= 2 or not set(key) <= INITIALS:
        raise ValueError("Invalid fragment")
    if len(key) == 1:
        rows = lex.db.execute(
            """SELECT text,pinyin FROM dict_base WHERE pinyin>=? AND pinyin<?
               AND length(text)=1 AND weight>1 ORDER BY weight DESC,id LIMIT ?""",
            (key, chr(ord(key) + 1), FRAGMENTS),
        )
        try:
            return tuple(
                dict.fromkeys(
                    w for w, py in rows if py in lex.decoder.readings.get(w, ())
                )
            )
        finally:
            rows.close()
    main = lookup(lex.db, lex.decoder.readings, key, 0) + lookup(
        lex.db, lex.decoder.readings, key, 192
    )
    side = lookup(other.db, other.readings, key, 0)
    return merge((), main, side, FRAGMENTS)


def step(model, ctx, prefixes, ids):
    """Predict the next token for each prefix with one shared causal tree.

    The last axis in the ORT output is requested as one token per candidate.
    Only the (prefix node, allowed character ID) pairs vary in the gather.
    """
    import numpy as np

    if not prefixes or not len(ids) or len({len(p) for p in prefixes}) != 1:
        raise ValueError("Expected prefixes at one depth and a nonempty alphabet")
    nodes = [2] + [model.vocab.get(ch, 1) for ch in ctx]
    parents = list(range(-1, len(ctx)))
    depths = list(range(len(nodes)))
    edges = {}
    leaves = []
    for prefix in prefixes:
        at = len(ctx)
        for ch in prefix:
            token = model.vocab[ch]
            if (at, token) not in edges:
                edges[at, token] = len(nodes)
                nodes.append(token)
                parents.append(at)
                depths.append(depths[at] + 1)
            at = edges[at, token]
        leaves.append(at)
    visible = np.zeros((len(nodes), len(nodes)), bool)
    for i, parent in enumerate(parents):
        if parent >= 0:
            visible[i] = visible[parent]
        visible[i, i] = True
    targets = np.tile(ids, len(leaves)).reshape(-1, 1)
    lookup = np.repeat(np.asarray(leaves, dtype=np.int64), len(ids)).reshape(-1, 1)
    logits = model.run(
        np.asarray(nodes, dtype=np.int64),
        np.asarray(depths, dtype=np.int64),
        visible,
        targets,
        lookup,
        np.ones(len(lookup), dtype=np.int64),
    )
    if logits.shape != (len(targets),) or not np.isfinite(logits).all():
        raise ValueError("Invalid next-letter scores")
    return logits.reshape(len(leaves), len(ids))


def combine(model, ctx, heads, tails, width, stop):
    """The boundary lookup only proposes a small subset. Re-score complete phrases."""
    import numpy as np

    check(stop)
    heads = [w for w in heads if all(c in model.vocab for c in w)]
    buckets = defaultdict(list)
    for tail in tails:
        if all(c in model.vocab for c in tail):
            buckets[tail[0]].append(tail)
    if not heads or not buckets:
        return []
    scores = score(model, ctx, heads, stop)
    heads = sorted(heads, key=scores.get, reverse=True)[:width]
    letters = list(buckets)
    ids = np.array([model.vocab[c] for c in letters], dtype=np.int64)
    check(stop)
    logits = step(model, ctx, heads, ids)
    check(stop)
    batch = []
    for i, (word, row) in enumerate(zip(heads, logits, strict=True)):
        limit = 14 if i < 4 else 8 if i < 10 else 4
        for j in np.argsort(-row, kind="stable")[:limit]:
            batch.extend(word + tail for tail in buckets[letters[j]][:PER_LETTER])
    return batch


def propose(model, lex, other, key, ctx, known, plan, stop):
    check(stop)
    width = PLANS[plan]
    if (
        plan == "base"
        or len(key) not in (3, 4)
        or not set(key) <= INITIALS
        or not ctx.strip()
    ):
        return {}, ()
    full = additions("both", lex, other, key, known)
    kinds = dict.fromkeys(full, "whole")
    if width:
        local = {}

        def get(part):
            check(stop)
            if part not in local:
                local[part] = fragments(lex, other, part)
            return local[part]

        for cut in (1, 2) if len(key) == 3 else (2,):
            batch = combine(
                model,
                ctx,
                get(key[:cut]),
                get(key[cut:]),
                min(width, 12) if len(key) == 3 else width,
                stop,
            )
            for w in batch:
                if w not in known:
                    kinds.setdefault(w, str(cut) + "+" + str(len(key) - cut))
    if not kinds:
        return kinds, ()
    # All candidates are re-scored as whole strings. The two model calls that
    # proposed each join use different trees and their logits need not add up.
    values = score(model, ctx, list(kinds), stop)

    def value(w):
        return values[w] / len(w) + (0.18 if kinds[w] == "whole" else 0.0)

    best = sorted(kinds, key=value, reverse=True)[:PROPOSALS]
    if full and not any(kinds[w] == "whole" for w in best):
        best[-1] = max(full, key=value)
    return kinds, tuple(best)


def append(page, weights, kinds, best, plan):
    if (
        len(page) > 24
        or len(best) > PROPOSALS
        or len(set(best)) != len(best)
        or not set(page).isdisjoint(best)
    ):
        raise ValueError("Unexpected extra candidate")
    words, prior = list(page), dict(weights)
    for word in best:
        cost = 1.15 if kinds[word] == "whole" else 1.95 if plan == "guard" else 1.35
        prior[word] = 0.18 * len(words) - cost
        words.append(word)
    return words, prior
