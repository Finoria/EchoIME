"""Extend the base pool without changing personal dictionaries."""

import re
import sys
from functools import lru_cache
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from decoder import INITIALS, parses

SHORT = INITIALS | set("aeo")


def splits(key, syllables):
    if not re.fullmatch("[a-z]{1,24}(?:'[a-z]{1,24})*", key) or len(key) > 24:
        return []
    paths = parses(key, syllables)
    out = []
    if paths:
        for cost, parts in paths:
            if (
                cost <= paths[0][0] + 1.1
                and 2 <= len(parts) <= 6
                and any(t in SHORT for t in parts)
            ):
                out.append(parts)
    letters = tuple(key.replace("'", ""))
    if (
        2 <= len(letters) <= 6
        and all(t in SHORT for t in letters)
        and letters not in out
    ):
        out.append(letters)
    return out


def matches(word, spelling, parts, readings):
    if len(word) != len(parts):
        return False
    # Check the actual dictionary pronunciation even for polyphonic characters.
    offsets = {0}
    for c, t in zip(word, parts):
        choices = readings.get(c, ())
        offsets = {
            i + len(p)
            for i in offsets
            for p in choices
            if (p == t or t in SHORT and p.startswith(t)) and spelling.startswith(p, i)
        }
        if not offsets:
            return False
    return len(spelling) in offsets


class Expansion:
    def __init__(self, lex):
        self.lex = lex
        self.extra = lru_cache(256)(self._extra)

    def _extra(self, key):
        return self.lookup_paths(splits(key, self.lex.decoder.syllables))

    def lookup_paths(self, paths):
        decoder = self.lex.decoder
        words = {}
        for parts in paths:
            jp = "".join(t[0] for t in parts)
            limit = 192 if all(t in SHORT for t in parts) else 640
            rows = self.lex.db.execute(
                """SELECT t.text,t.pinyin FROM dict_jianpin j JOIN dict_base t ON j.word_id=t.id
            WHERE j.jianpin=? ORDER BY j.weight DESC,j.word_id LIMIT ?""",
                (jp, limit),
            )
            for w, p in rows:
                if w not in words and matches(
                    w, p.replace("'", ""), parts, decoder.readings
                ):
                    words[w] = None
                    if len(words) >= 192:
                        return tuple(words)
        return tuple(words)

    def pool(self, key, context):
        base = self.lex.lookup(key)
        extra = self.extra(key) if context.strip() else ()
        return list(dict.fromkeys([*base, *extra])), len(base)


def penalty(i, expanded):
    return min(0.18 * i, 0.9) + 0.002 * i if expanded else 0.18 * i


def order(words, base, logits):
    # Preserve original prior for unchanged pools. Bound the long-tail penalty.
    def value(item):
        i, w = item
        prior = penalty(i, len(words) != base)
        return max(-6, logits[w] / len(w)) - prior

    return [
        w
        for _, w in sorted(
            ((i, w) for i, w in enumerate(words) if w in logits),
            key=value,
            reverse=True,
        )
    ][:18]
