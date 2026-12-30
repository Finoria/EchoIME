"""Ephemeral, pronunciation-specific terms for the isolated typing window."""

import re
import secrets
import time
from collections import OrderedDict
from dataclasses import dataclass
from functools import lru_cache
from hashlib import blake2s

from adapt import SURNAMES
from decoder import INITIALS

NAME_STARTS = SURNAMES | set(
    "单舒纪欧皇诸司慕尉令夏公闻狐仇解查区朴翟贾覃缪任曾薄乐厉尹曲殷阮盛郁温蓝宁安冷江岑童景颜穆常郭左边包"
)

MANUAL = "手动"
JOINED = "逐字"
PICKED = "翻页"
LIMIT = 128


def name_field(left):
    # Literal field labels only. Never infer identity from the active app.
    return bool(
        re.search(
            r"(?:^|[，,。；;\s])(?:姓名|联系人|收件人|发件人|负责人|作者|角色名)[：:]\s*$",
            left[-16:],
        )
    )


def resolve(readings, word, raw, *, full=False):
    """Return the unique matching syllable sequence. Never guess a polyphone."""
    key = raw.strip().lower().replace("ü", "v").replace(" ", "'")
    if (
        not 1 <= len(word) <= 8
        or len(key) > 48
        or not re.fullmatch("[a-z]+(?:'[a-z]+)*", key)
    ):
        return None

    @lru_cache(None)
    def walk(i, j):
        if i == len(word):
            return {()} if j == len(key) else set()
        found = set()
        for syllable in readings.get(word[i], ()):
            forms = {syllable}
            if not full:
                forms.add(syllable[0])
                if syllable[:2] in INITIALS:
                    forms.add(syllable[:2])
            for form in forms:
                if key.startswith(form, j):
                    end = j + len(form)
                    end += key[end : end + 1] == "'"
                    for rest in walk(i + 1, end):
                        found.add((syllable, *rest))
                        if len(found) > 1:
                            return found
        return found

    results = walk(0, 0)
    return next(iter(results)) if len(results) == 1 else None


@dataclass
class Entry:
    word: str
    sounds: tuple
    source: str
    stamp: float
    count: int = 1
    field_only: bool = False

    @property
    def key(self):
        return self.word, self.sounds

    def matches(self, key):
        if not key.startswith(self.sounds[0][0]):
            return False
        offsets = {0}
        for sy in self.sounds:
            forms = {sy, sy[0]}
            if sy[:2] in INITIALS:
                forms.add(sy[:2])
            offsets = {
                j + (key[j : j + 1] == "'")
                for i in offsets
                for f in forms
                if key.startswith(f, i)
                for j in (i + len(f),)
            }
            if not offsets:
                return False
        return len(key) in offsets


def common_phrase(text, weights):
    # A common dictionary word or a chain of familiar adjacent pairs
    # is weak evidence of a new proper name.
    if (
        len(text) == 3
        and text[0] not in NAME_STARTS
        and weights.get(text[:2], 0) >= 800
    ):
        return True
    return weights.get(text, 0) >= 650 or (
        len(text) >= 3
        and all(weights.get(text[i : i + 2], 0) >= 800 for i in range(len(text) - 1))
    )


class Session:
    def __init__(self, readings, clock=time.monotonic, *, strengths=None):
        self.strengths = strengths
        self.hints = OrderedDict()
        self.salt = secrets.token_bytes(16)
        self.readings = readings
        self.clock = clock
        self.auto = False
        self.entries = OrderedDict()
        self.pending = OrderedDict()
        self.break_chain()

    def break_chain(self):
        self.chain = []
        self.provisional = {}
        self.position = 0
        self.last = 0

    def enable(self, value):
        self.auto = value
        self.hints.clear()
        self.pending.clear()
        self.break_chain()

    def forget(self, key=None):
        self.hints.clear()
        self.pending.clear()
        self.break_chain()
        if key is None:
            self.entries.clear()
        else:
            self.entries.pop(key, None)

    def prune(self):
        now = self.clock()
        for k, v in list(self.entries.items()):
            if v.source != MANUAL and now - v.stamp >= 7200:
                del self.entries[k]
        while self.hints and now - next(iter(self.hints.values()))[0] >= 7200:
            self.hints.popitem(last=False)
        while self.pending and now - next(iter(self.pending.values())) >= 1800:
            self.pending.popitem(last=False)

    def add(self, word, raw):
        sounds = resolve(self.readings, word, raw, full=True)
        if not sounds or len(word) < 2:
            raise ValueError("请填 2–8 个汉字和匹配的全拼，多音字可用空格分隔。")
        self._store(Entry(word, sounds, MANUAL, self.clock()))
        self.entries.move_to_end((word, sounds))
        self.hints.clear()
        self.break_chain()

    def _store(self, item):
        self.prune()
        old = self.entries.get(item.key)
        if old:
            if item.source == PICKED:
                item.field_only = old.field_only
            elif old.source == MANUAL or not old.field_only:
                item.field_only = False
            item.count = old.count + 1
            if old.source == MANUAL or (old.source == JOINED and item.source == PICKED):
                item.source = old.source
        elif len(self.entries) >= LIMIT:
            victim = next(
                (k for k, v in self.entries.items() if v.source != MANUAL), None
            )
            if victim is None:
                if item.source == MANUAL:
                    raise ValueError("已记满 128 条，请先删除一条。")
                return
            del self.entries[victim]
        self.entries[item.key] = item
        if not old or item.source != MANUAL:
            self.entries.move_to_end(item.key)

    def collapse(self, start):
        for k, p in list(self.provisional.items()):
            if p >= start:
                self.entries.pop(k, None)
                del self.provisional[k]

    def common(self, text):
        return bool(self.strengths and common_phrase(text, self.strengths(text)))

    def hint_key(self, left, right, sounds):
        if not (left or right):
            return None
        # Only a session-keyed digest of the local surroundings is retained.
        data = (left[-6:] + "\0" + right[:3]).encode("utf8", "surrogatepass")
        return (
            "".join(s[0] for s in sounds),
            blake2s(data, key=self.salt, digest_size=16).digest(),
        )

    def choose(self, word, key, index, left="", right=""):
        if not self.auto:
            return
        self.prune()
        now = self.clock()
        in_field = name_field(left)
        # A previously confirmed reading resolves ambiguous abbreviations
        # only if there is exactly one such pronunciation.
        existing = [
            v.sounds
            for v in self.entries.values()
            if (in_field or not v.field_only) and v.word == word and v.matches(key)
        ]
        sounds = (
            existing[0]
            if len(existing) == 1
            else resolve(self.readings, word, key, full=len(word) == 1)
        )
        if not sounds:
            self.break_chain()
            return
        if len(word) > 1:
            self.break_chain()
            saved = self.entries.get((word, sounds))
            if saved and saved.field_only and not in_field:
                return
            if index >= 6 or saved:
                self._store(Entry(word, sounds, PICKED, now, field_only=in_field))
                hint = self.hint_key(left, right, sounds)
                if hint and (word, sounds) in self.entries:
                    self.hints[hint] = (now, (word, sounds))
                    self.hints.move_to_end(hint)
                    if len(self.hints) > LIMIT:
                        self.hints.popitem(last=False)
            return
        if now - self.last > 15 or in_field:
            self.break_chain()
        self.last = now
        self.position += 1
        self.provisional = {
            k: p for k, p in self.provisional.items() if self.position - p < 4
        }
        self.chain = (self.chain + [(word, sounds[0], index, in_field)])[-8:]
        # Consecutive copies without a separator are also a boundary. Stop
        # before a sliding window starts remembering cyclic permutations.
        sequence = [x[:2] for x in self.chain]
        for n in (4, 3, 2):
            if len(sequence) >= 2 * n and sequence[-n:] == sequence[-2 * n : -n]:
                self.chain = self.chain[-n:]
                break
        for size in (4, 3, 2):
            if len(self.chain) < size:
                continue
            parts = self.chain[-size:]
            text = "".join(x[0] for x in parts)
            deliberate = any(x[2] > 0 for x in parts)
            if len(set(text)) == 1 or (
                size == 4
                and text[0] == text[-1]
                and any(k[0] == text[:3] for k in self.entries)
            ):
                continue
            marked = parts[0][3]
            if any(p[3] for p in self.chain[:-size]):
                continue
            if not marked:
                if size == 2 and (text[0] not in NAME_STARTS or not deliberate):
                    continue
                if size == 4 and not deliberate:
                    continue
                if size == 3 and text[0] not in NAME_STARTS and not deliberate:
                    continue
            if not marked and self.common(text):
                # A longer common phrase can disprove a provisional prefix
                # learned one keystroke earlier. Never remove a prior term.
                self.collapse(self.position - size + 1)
                break
            item = Entry(
                text, tuple(x[1] for x in parts), JOINED, now, field_only=marked
            )
            receipt = (text, item.sounds, marked)
            existing_entry = self.entries.get(item.key)
            if receipt in self.pending or (
                existing_entry and existing_entry.field_only == marked
            ):
                # Only collapse fragments just created inside this same run.
                # Previously confirmed short names and explicit terms survive.
                start = self.position - size + 1
                self.collapse(start)
                if item.key not in self.entries:
                    self.provisional[item.key] = start
                if not (marked and existing_entry and not existing_entry.field_only):
                    self._store(item)
                self.pending.pop(receipt, None)
                if (
                    len(sequence) >= 2 * size
                    and sequence[-size:] == sequence[-2 * size : -size]
                ):
                    # Remove unconfirmed windows across both copies too.
                    for pending in list(self.pending):
                        if pending[0] in text + text:
                            del self.pending[pending]
                    self.break_chain()
                break
            else:
                self.pending[receipt] = now
                if len(self.pending) > LIMIT:
                    self.pending.popitem(last=False)

    def promote(self, words, raw, contextual=None, left="", right=""):
        self.prune()
        key = raw.lower().replace("ü", "v").replace(" ", "'")
        if not self.entries or not re.fullmatch("[a-z]+(?:'[a-z]+)*", key):
            return words
        marked = name_field(left)
        hits = [
            v
            for v in reversed(self.entries.values())
            if (marked or not v.field_only) and v.matches(key)
        ]
        if not hits:
            return words
        # One late selection puts the word on page one without replacing
        # the ordinary first choice. Repeated or explicit picks can lead.
        hits.sort(
            key=lambda v: (v.source == PICKED and v.count < 2, v.source != MANUAL)
        )
        if marked:
            hits.sort(key=lambda v: not v.field_only)
        if self.auto and len(hits) > 1:

            def last_choice(v):
                hint = self.hints.get(self.hint_key(left, right, v.sounds))
                return hint[0] if hint and v.key == hint[1] else -1

            hits.sort(key=last_choice, reverse=True)
        fav = list(dict.fromkeys(v.word for v in hits))[:5]
        if words and hits[0].source == PICKED:
            # A very strong context can protect the ordinary winner even
            # after repeated selections of an unrelated abbreviation.
            protect = hits[0].count < 2
            if contextual and words[0] != fav[0]:
                top, chosen = words[0], fav[0]
                if top in contextual and chosen in contextual:
                    gap = contextual[top] / len(top) - contextual[chosen] / len(chosen)
                    protect = protect or gap > 3.8
            if protect:
                fav.insert(0, words[0])
        return list(dict.fromkeys([*fav, *words]))
