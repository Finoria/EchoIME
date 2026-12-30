"""One-key, dictionary-only suggestions for the standalone engine."""

import re
from dataclasses import dataclass, replace
from functools import lru_cache
from itertools import pairwise
from string import ascii_lowercase

from decoder import INITIALS
from pipeline import Query


@dataclass
class SoloQuery(Query):
    repairs: tuple = ()
    contextual: bool = False
    sentence: bool = False
    repair_paths: tuple = ()


def keyboard():
    positions = {
        c: (i + offset, j)
        for j, (row, offset) in enumerate(
            (("qwertyuiop", 0), ("asdfghjkl", 0.25), ("zxcvbnm", 0.75))
        )
        for i, c in enumerate(row)
    }
    return {
        c: tuple(
            d
            for d, (a, b) in positions.items()
            if c != d and abs(x - a) <= 1 and abs(y - b) <= 1
        )
        for c, (x, y) in positions.items()
    }


NEIGHBORS = keyboard()


def variants(key):
    for i, c in enumerate(key):
        left, right = key[:i], key[i + 1 :]
        yield left + right
        for ch in NEIGHBORS[c]:
            yield left + ch + right
    for i in range(len(key) + 1):
        for ch in ascii_lowercase:
            yield key[:i] + ch + key[i:]


def short_query(lex, key, q, before=""):
    if (
        q.weights
        or not 4 <= len(key) <= 16
        or not set(key) <= NEIGHBORS.keys()
        or set(key) <= INITIALS
        or "纠错" in q.label
    ):
        return q
    decoder = lex.decoder
    if key in decoder.syllables:
        return q
    exact = bool(decoder.direct(key, 1))
    if exact and (
        not q.words
        or len(q.words[0]) != 2
        or not re.search(r"[一-鿿]{4}$", before[-4:])
    ):
        return q
    # A single index lookup per distinct edit, no recursive decoding or private words.
    edits = sorted(set(variants(key)))
    marks = ",".join("?" for _ in edits)
    rows = lex.db.execute(
        f"""SELECT text,pinyin,weight FROM dict_base
        WHERE pinyin IN ({marks}) AND weight>=650 AND length(text) BETWEEN 2 AND 6
        ORDER BY weight DESC,id LIMIT 16""",
        edits,
    )
    found = {}
    for word, py, _ in rows:
        if word not in q.words and (not exact or len(word) == 2):
            found.setdefault(word, py)
        if not exact and len(found) == 2:
            break
    if not found:
        return q
    if not q.words:
        label = next(iter(found.values())) if len(set(found.values())) == 1 else key
        return replace(q, words=list(found), label="纠错 · " + label)
    return SoloQuery(**vars(q), repairs=tuple(found), contextual=exact)


def suggestion(model, before, words, scores, repairs):
    """Require both an advantage over literal readings and a lift over prior."""
    pool = [
        w
        for w in repairs
        if w not in scores and w not in before[-8:] and all(c in model.vocab for c in w)
    ]
    if not pool or not words or len(words[0]) != 2:
        return None
    values = model.score(before, pool)
    best = max(pool, key=values.get)
    value = values[best]
    literal = max(scores[w] for w in words if len(w) == 2)
    if value < -8 or value - literal < 4:
        return None
    if value - model.score("", [best])[best] < 2:
        return None
    return best


@lru_cache(maxsize=1)
def missing_letter(syllables):
    # Reverse index only the fixed syllable inventory, never a user's input.
    index = {}
    for token in sorted(syllables):
        for i in range(len(token)):
            index.setdefault(token[:i] + token[i + 1 :], set()).add(token)
    return {k: tuple(sorted(v)) for k, v in index.items()}


def local_edits(span, syllables, index):
    for i, c in enumerate(span):
        deleted = span[:i] + span[i + 1 :]
        if not deleted or deleted in syllables:
            yield deleted
        for ch in NEIGHBORS[c]:
            token = span[:i] + ch + span[i + 1 :]
            if token in syllables:
                yield token
    yield from index.get(span, ())


def splits(key, syllables):
    # Keep the shortest full-syllable parse on each side of the damaged span.
    n = len(key)
    left = {0: ()}
    right = {n: ()}
    for i in range(1, n + 1):
        options = [
            left[j] + (key[j:i],)
            for j in range(max(0, i - 6), i)
            if j in left and key[j:i] in syllables
        ]
        if options:
            left[i] = min(options, key=len)
        start = n - i
        options = [
            (key[start:j],) + right[j]
            for j in range(min(n, start + 6), start, -1)
            if j in right and key[start:j] in syllables
        ]
        if options:
            right[start] = min(options, key=len)
    paths = {}
    index = missing_letter(frozenset(syllables))
    for i, head in left.items():
        for j in range(i, min(i + 7, n) + 1):
            if j not in right:
                continue
            if not 4 <= len(head) + len(right[j]) <= 10:
                continue
            span = key[i:j]
            for token in local_edits(span, syllables, index):
                parts = head + ((token,) if token else ()) + right[j]
                if not 5 <= len(parts) <= 10:
                    continue
                repeated = len(span) > len(token) and any(
                    a == b for a, b in pairwise(span)
                )
                cost = (len(parts) - repeated, sum(len(s) == 1 for s in parts))
                paths[parts] = min(cost, paths.get(parts, cost))
    return sorted(paths, key=paths.get)[:40]


def assemble(decoder, paths):
    # Share dictionary work across overlapping parses, keeping one best phrase per prefix.
    best = {(): (0, "")}
    results = {}
    for path in paths:
        for end in range(1, len(path) + 1):
            prefix = path[:end]
            if prefix in best:
                continue
            choices = []
            for start in range(max(0, end - 3), end):
                terms = decoder.terms(path[start:end])
                if terms and path[:start] in best:
                    w, freq = terms[0]
                    score, prev = best[path[:start]]
                    choices.append(
                        (score + freq - 900 + 210 * (end - start - 1), prev + w)
                    )
            if choices:
                best[prefix] = max(choices)
        if path in best:
            score, text = best[path]
            if text not in results or score / len(path) > results[text][0]:
                results[text] = (score / len(path), path)
    return {
        w: results[w][1]
        for w in sorted(results, key=lambda w: results[w][0], reverse=True)[:24]
    }


def alternatives(decoder, paths):
    # Reparse whole spellings to allow a different syllable boundary at the edit.
    for path in paths:
        words, parts, corrected = decoder.decode("".join(path))
        if corrected or not 5 <= len(parts) <= 10 or any(p in INITIALS for p in parts):
            continue
        for i, word in enumerate(words[:12]):
            if len(word) == len(parts) and all(
                p in decoder.readings.get(ch, ()) for ch, p in zip(word, parts)
            ):
                yield word, i


def prepare(lex, key, q, before=""):
    original = short_query(lex, key, q, before)
    if (
        original is not q
        or q.weights
        or "纠错" in q.label
        or not 13 <= len(key) <= 32
        or not set(key) <= NEIGHBORS.keys()
        or sum(c in "aeiouv" for c in key) < 4
        or lex.decoder.direct(key, 1)
    ):
        return original
    paths = splits(key, lex.decoder.syllables)
    candidates = assemble(lex.decoder, paths)
    words = [w for w in candidates if w not in q.words]
    if not words:
        return q
    if not q.words:
        return replace(q, words=words[:16], label="纠错 · " + key)
    return SoloQuery(
        **vars(q),
        repairs=tuple(words),
        sentence=True,
        repair_paths=tuple(list(candidates.values())[:2]),
    )
