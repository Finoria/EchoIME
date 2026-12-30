"""Lab-only comparisons for literal initials. No access to answers or user memory."""

from itertools import zip_longest
from math import isfinite
from types import SimpleNamespace

from decoder import INITIALS
from lab.expand import matches, penalty

# The baseline already scans the first 192 rows for a short spelling.
WINDOW = 192
RESCUE = 6
PLANS = {
    "dual": "双模型原版",
    "deep": "加深查词",
    "side": "独立词表补词",
    "both": "两种补词",
    "extra": "仅扩精排",
    "wide": "两种补词并扩精排",
}


def eligible(key, ctx, q, decoder):
    # Deliberately conservative: skip vowels, single syllables and explicit
    # boundaries. Never challenge a scoped, learned or styled query.
    return (
        2 <= len(key) <= 6
        and key not in INITIALS
        and set(key) <= INITIALS
        and key not in decoder.syllables
        and bool(ctx.strip())
        and bool(q.words)
        and not q.weights
        and not q.tails
    )


def lookup(db, readings, key, offset):
    rows = db.execute(
        """SELECT t.text,t.pinyin FROM dict_jianpin j JOIN dict_base t ON j.word_id=t.id
           WHERE j.jianpin=? ORDER BY j.weight DESC,j.word_id LIMIT ? OFFSET ?""",
        (key, WINDOW, offset),
    )
    parts = tuple(key)
    try:
        return [w for w, p in rows if matches(w, p.replace("'", ""), parts, readings)]
    finally:
        rows.close()


def merge(known, deep, side, maximum=WINDOW):
    seen = set(known)
    result = []
    for pair in zip_longest(deep, side):
        for word in pair:
            if word and word not in seen:
                seen.add(word)
                result.append(word)
                if len(result) == maximum:
                    return tuple(result)
    return tuple(result)


def additions(plan, lex, other, key, known):
    deep, side = (), ()
    if plan in ("deep", "both", "wide"):
        deep = lookup(lex.db, lex.decoder.readings, key, WINDOW)
    if plan in ("side", "both", "wide"):
        side = lookup(other.db, other.readings, key, 0)
    return merge(known, deep, side)


def widen(page, weights, pool, scores):
    # Keep the same first 18 inputs and their priors. Give the final ranker
    # at most six extra words chosen by the fast model without the word prior.
    if len(page) != 18 or not scores:
        return page, weights
    if scores.keys() != set(pool) or not all(map(isfinite, scores.values())):
        raise ValueError("Incomplete fast model scores")
    used = set(page)
    rest = [(i, w) for i, w in enumerate(pool) if w not in used]
    best = sorted(rest, key=lambda item: -scores[item[1]] / len(item[1]))
    page, weights = list(page), dict(weights)
    for i, word in best[:RESCUE]:
        weights[word] = 0.18 * len(page) - penalty(i, True)
        page.append(word)
    return page, weights


def choose(select, plan, other, expansion, fast, key, ctx, q, **params):
    if plan not in PLANS:
        raise ValueError("Unknown comparison")
    if not eligible(key, ctx, q, expansion.lex.decoder):
        return select(expansion, fast, key, ctx, q, **params), None

    old = expansion.extra(key)
    new = additions(plan, expansion.lex, other, key, [*q.words, *old])
    extended = (*old, *new)
    view = SimpleNamespace(lex=expansion.lex, extra=lambda _: extended)
    pool = list(dict.fromkeys([*q.words, *extended]))
    scores = {}

    def score(before, words):
        result = fast.score(before, words)
        scores.update(result)
        return result

    selected = select(view, SimpleNamespace(score=score), key, ctx, q, **params)
    if (
        len(pool) > 18
        and len(pool) > len(q.words)
        and (scores.keys() != set(pool) or not all(map(isfinite, scores.values())))
    ):
        raise ValueError("Unexpected fallback in fast selection")
    if plan in ("wide", "extra"):
        selected = widen(*selected, pool, scores)
    return selected, (new, pool)
