"""Bounded Mandarin spelling lattice over the installed read-only base lexicon."""

import json
import re
from functools import lru_cache

INITIALS = frozenset("bpmfdtnlgkhjqxrzcsyw") | {"zh", "ch", "sh"}


def unique(rows):
    return list(dict.fromkeys(rows))


def parses(key, syllables):
    # Explicit apostrophes are hard boundaries, never optional splits.
    paths = [[] for _ in range(len(key) + 1)]
    paths[0] = [(0, ())]
    for end in range(1, len(paths)):
        if key[end - 1] == "'":
            paths[end] = paths[end - 1]
            continue
        candidates = []
        for start in range(max(0, end - 6), end):
            token = key[start:end]
            if token in INITIALS:
                cost = 2.5
            elif token in syllables:
                cost = 1
            else:
                continue
            for score, path in paths[start]:
                candidates.append((score + cost, path + (token,)))
        paths[end] = sorted(candidates, key=lambda v: (v[0], -len(v[1][0])))[:4]
    return paths[-1]


class Decoder:
    def __init__(self, db, folder):
        self.db = db
        data = json.loads(
            (folder / "char_lm/pinyin_readings.json").read_text(encoding="utf8")
        )
        self.syllables = set(data["syllables"])
        self.readings = data["readings"]
        self.terms = lru_cache(maxsize=3072)(self._terms)
        self.decode = lru_cache(maxsize=128)(self._decode)
        self.initials = {}

    def direct(self, key, limit=18):
        return self.db.execute(
            "SELECT text,weight FROM dict_base WHERE pinyin=? ORDER BY weight DESC LIMIT ?",
            (key, limit),
        ).fetchall()

    def _terms(self, tokens):
        n = len(tokens)
        key = "".join(tokens)
        if n == 1 and key in INITIALS:
            if key not in self.initials:
                rows = []
                for syllable in sorted(self.syllables):
                    if syllable.startswith(key):
                        rows.extend(self.direct(syllable, 4))
                self.initials[key] = sorted(
                    ((w, v) for w, v in rows if len(w) == 1), key=lambda r: -r[1]
                )[:12]
            return self.initials[key]
        if not any(t in INITIALS for t in tokens):
            keys = [key]
            if n > 1:
                keys.insert(
                    0,
                    "".join(
                        ("'" if i and t[0] in "aeo" else "") + t
                        for i, t in enumerate(tokens)
                    ),
                )
            raw = []
            for k in unique(keys):
                raw.extend(self.direct(k, 12))
                if raw and k != key:
                    break
            return [
                (w, v)
                for w, v in raw
                if len(w) == n
                and (
                    n == 1
                    or all(t in self.readings.get(c, [t]) for t, c in zip(tokens, w))
                )
            ]
        jp = "".join(t[0] for t in tokens)
        if n > 6:
            return []
        pattern = re.compile(
            "".join(t + "[a-z]*?" if t in INITIALS else t for t in tokens)
        )
        rows = self.db.execute(
            """SELECT t.text,t.pinyin,j.weight,coalesce(f.score,0),coalesce(c.score,0)
            FROM dict_jianpin j JOIN dict_base t ON t.id=j.word_id
            LEFT JOIN dict_base_word_frequency f ON f.text=t.text
            LEFT JOIN dict_base_conversation_frequency c ON c.text=t.text
            WHERE j.jianpin=? ORDER BY j.weight DESC,j.word_id LIMIT 100""",
            (jp,),
        )
        scored = {}
        for w, p, b, f, c in rows:
            if (
                len(w) == n
                and pattern.fullmatch(p.replace("'", ""))
                and all(
                    (
                        t in INITIALS
                        and any(
                            part.startswith(t) for part in self.readings.get(c, [t])
                        )
                    )
                    or t in self.readings.get(c, [t])
                    for c, t in zip(w, tokens)
                )
            ):
                scored[w] = max(scored.get(w, 0), round(0.42 * b + 0.58 * f + 0.57 * c))
        return sorted(scored.items(), key=lambda x: -x[1])[:18]

    def _sentence(self, tokens):
        # Keep a beam of complete paths at every syllable boundary.
        beams = [[(0.0, "")]]
        for end in range(1, len(tokens) + 1):
            best = {}
            for start in range(max(0, end - 6), end):
                if not beams[start]:
                    continue
                length = end - start
                chunk = tokens[start:end]
                short = any(c in INITIALS for c in chunk)
                for index, (word, freq) in enumerate(self.terms(chunk)[:10]):
                    if length == 1:
                        value = (freq - 690) / 260 - (1.05 if short else 0.15)
                    else:
                        value = (freq - 860) / 340 + 1.28 * (length - 1)
                    value -= index * (0.025 if short else 0.06)
                    for base, head in beams[start]:
                        joined = head + word
                        best[joined] = max(best.get(joined, -1e6), base + value)
            beams.append(sorted(((v, w) for w, v in best.items()), reverse=True)[:22])
        return beams[-1]

    def _decode(self, key):
        if not re.fullmatch("[a-z']{1,96}", key):
            return (), (), False
        key = key.strip("'")
        if not key:
            return (), (), False
        paths = parses(key, self.syllables)
        exact = [w for w, _ in self.direct(key)] if key not in INITIALS else []
        if key in self.syllables and key not in INITIALS and "'" not in key:
            return tuple(exact), (key,), False
        if exact and (not paths or all(t not in INITIALS for t in paths[0][1])):
            return tuple(exact), paths[0][1] if paths else (key,), False
        options = {}
        split = ()
        if paths:
            split = paths[0][1]
            for cost, tokens in paths:
                if len(tokens) > 24 or cost > paths[0][0] + 1.1:
                    continue
                for score, text in self._sentence(tokens):
                    value = score - 3.4 * (cost - paths[0][0])
                    options[text] = max(options.get(text, -1e6), value)
        ranked = unique(exact + sorted(options, key=options.get, reverse=True))
        # A single adjacent transposition may repair a typo without altering the raw spelling.
        corrected = False
        if (
            4 <= len(key) <= 24
            and not exact
            and "'" not in key
            and (not ranked or any(t in INITIALS for t in split))
        ):
            repairs = []
            for i in range(len(key) - 1):
                if key[i] == key[i + 1]:
                    continue
                fix = key[:i] + key[i + 1] + key[i] + key[i + 2 :]
                for word, freq in self.direct(fix, 3):
                    if len(word) >= 2 and freq >= 500:
                        repairs.append((freq, word, fix))
            if repairs:
                repairs.sort(reverse=True)
                ranked = unique([w for _, w, _ in repairs[:3]] + ranked)
                newpaths = parses(repairs[0][2], self.syllables)
                if newpaths:
                    split = newpaths[0][1]
                corrected = True
        return tuple(ranked[:18]), split, corrected
