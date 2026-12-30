"""Validate hand-authored synthetic scenes before any engine is imported."""

import json
import re
import sqlite3
import unicodedata
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from lab.build_solo import DATA, DB
from lab.ranking_baseline import FORMS, Case, contrasts, corpus

ROOT = Path(__file__).resolve().parent
SOURCES = ("daily", "tech", "lines", "mixed", "choices", "reserved")
CATEGORIES = {
    "D": "日常",
    "T": "技术",
    "L": "对白",
    "Z": "zh 对照",
    "C": "ch 对照",
    "S": "sh 对照",
    "A": "相近表达",
    "P": "意图不唯一",
}
PAIR = {"Z": "zh", "C": "ch", "S": "sh"}


@dataclass(frozen=True)
class Answer:
    word: str
    parts: tuple

    @property
    def keys(self):
        # Use the two-letter onset for the second syllable of a two-character
        # word. For longer words use one initial per remaining character.
        mixed = self.parts[0] + "".join(p[0] for p in self.parts[1:])
        if len(self.parts) == 2 and self.parts[1][:2] in PAIR.values():
            mixed += "h"
        return ("".join(self.parts), "".join(p[0] for p in self.parts), mixed)


@dataclass(frozen=True)
class Scene:
    partition: str
    group: str
    before: str
    primary: Answer
    after: str
    synonyms: tuple
    intents: tuple

    @property
    def answers(self):
        return (self.primary, *self.synonyms, *self.intents)


@dataclass(frozen=True)
class Trial:
    case: Case
    equivalents: tuple
    intents: tuple
    lexicon: str


def answer(value):
    word, pinyin = value.split("/")
    parts = tuple(pinyin.split("."))
    if (
        not re.fullmatch("[一-鿿]{2,6}", word)
        or len(word) != len(parts)
        or not all(re.fullmatch("[a-z]{1,6}", p) for p in parts)
    ):
        raise ValueError(f"Invalid answer {value}")
    return Answer(word, parts)


def parse(line):
    part, group, before, value, after, *alts = line.split()
    after = "" if after == "-" else after
    if (
        part not in ("run", "hold", "train")
        or not re.fullmatch("[DTLZCSAP][0-9]{2,5}", group)
        or before == "-"
        or len(before.encode("utf-16-le")) > 128
        or len(after.encode("utf-16-le")) > 24
    ):
        raise ValueError(f"Bad group or context: {group}")
    primary = answer(value)
    if len(set(primary.keys)) != 3:
        raise ValueError(f"{group}: three distinct forms required")
    labels = {"~": [], "?": []}
    seen = {primary.word}
    for tagged in alts:
        if tagged[0] not in labels:
            raise ValueError(f"{group}: mark alternative with ~ or ?")
        alias = answer(tagged[1:])
        if alias.word in seen or not any(
            a == b for a, b in zip(primary.keys, alias.keys)
        ):
            raise ValueError(
                f"{group}: duplicate or incompatible alternative {alias.word}"
            )
        seen.add(alias.word)
        labels[tagged[0]].append(alias)
    return Scene(
        part, group, before, primary, after, tuple(labels["~"]), tuple(labels["?"])
    )


def fixtures():
    result = []
    for source in SOURCES:
        path = ROOT / f"scenes_{source}.txt"
        for n, line in enumerate(path.read_text("utf8").splitlines(), 1):
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            try:
                scene = parse(line)
                if scene.partition != ("hold" if source == "reserved" else "run"):
                    raise ValueError("Partition does not match file")
                result.append(scene)
            except ValueError as e:
                raise ValueError(f"{path.name} line {n}: {e}") from e
    return result


def normalize(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    return re.sub(r"\d+", "0", "".join(c for c in text if c.isalnum() or c == "|"))


def signatures(scene):
    return {
        normalize(scene.before + text + scene.after)
        for text in ("|", *(a.word for a in scene.answers))
    }


class DuplicateIndex:
    """Exact and character bigram Dice matching. Invert bigrams to avoid all pairs."""

    def __init__(self):
        self.exact = {}
        self.rows = []
        self.postings = defaultdict(list)

    @staticmethod
    def tokens(text):
        return {text[i : i + 2] for i in range(len(text) - 1)}

    def add(self, value, name):
        text = normalize(value)
        if not text or text in self.exact:
            return
        self.exact[text] = name
        if len(text) >= 7:
            tokens = self.tokens(text)
            for tok in tokens:
                self.postings[tok].append(len(self.rows))
            self.rows.append((name, len(tokens)))

    def similar(self, value):
        text = normalize(value)
        if text in self.exact or len(text) < 7:
            return self.exact.get(text)
        tokens = self.tokens(text)
        shared = Counter(i for tok in tokens for i in self.postings[tok])
        for i, count in shared.items():
            name, size = self.rows[i]
            if 200 * count >= 82 * (size + len(tokens)):
                return name
        return None


def history():
    # Read named synthetic fixtures only. Never walk the user's profile or text files.
    words, texts = set(), set()
    old = corpus() + [
        x for name in ("pilot", "reserve", "short") for x in contrasts(name)
    ]
    for c in old:
        if c.form == "full":
            words.add(c.target)
            texts.update([c.before + c.target + c.after, c.before + "|" + c.after])

    def lines(names):
        for stem in names.split():
            for raw in (ROOT / (stem + ".txt")).read_text("utf8").splitlines():
                if raw.strip() and not raw.startswith("#"):
                    yield raw.split()

    def remember(left, target, right=""):
        words.add(target)
        texts.add(left + target + right)
        if left:
            texts.add(left + "|" + right)

    for a in lines(
        "accept_words check29 terms29 check30 context17 context18 holdout18 "
        "blind38 check39 final38 fresh38 mixed38 technical39 verify38"
    ):
        remember(a[0], a[1], a[-1] if len(a) in (4, 6) else "")
    for _, left, a, right, b in lines("pairs38"):
        remember(left, a)
        remember(right, b)
    for _, w, left, other in lines("context25 holdout25"):
        remember(left, w)
        texts.add(other + "|")
    for a in lines("check22 check26 check27 daily22 holdout22 holdout26"):
        remember(a[2] if len(a) > 2 else "", a[1])
    for a in lines("check31 check33 extra31 tails"):
        remember(a[0], a[1])
    for a in lines(
        "accept_lines check43 names names40 names43 names_check40 new_names "
        "ordinary39 ordinary40 ordinary43 phrase_check phrase_unseen phrases"
    ):
        remember("", a[0])
    return words, texts


def validate(rows, prior=((), ())):
    old, sentences = prior
    index = DuplicateIndex()
    for text in sorted(sentences):
        index.add(text, "earlier fixture")
    groups = defaultdict(list)
    owners, spellings = {}, {}
    for row in rows:
        group = row.group
        groups[group].append(row)
        for alias in row.answers:
            if alias.word in old or owners.setdefault(alias.word, group) != group:
                raise ValueError(f"{group}: reused target or alias {alias.word}")
            for key in (alias.keys[0], alias.keys[2]):
                if spellings.setdefault(key, row.partition) != row.partition:
                    raise ValueError(
                        f"{group}: spelling shared across partitions {key}"
                    )
        keys = sorted(signatures(row))
        for sig in keys:
            hit = index.similar(sig)
            if hit is not None:
                raise ValueError(f"{group}: context too close to {hit}")
        for sig in keys:
            index.add(sig, group)
    if not groups:
        raise ValueError("No scenes")
    for group, block in groups.items():
        if len({r.partition for r in block}) != 1:
            raise ValueError(f"{group}: partition mismatch")
        tail = PAIR.get(group[0])
        if tail:
            keys = {r.primary.keys[2] for r in block}
            if (
                sorted(len(r.primary.word) for r in block) != [2, 3]
                or len(keys) != 1
                or not next(iter(keys)).endswith(tail)
            ):
                raise ValueError(f"{group}: incomplete or mismatched contrast")
        elif len(block) != 1:
            raise ValueError(f"{group}: duplicate scene ID")


@dataclass
class Lexicon:
    readings: dict
    entries: dict

    @classmethod
    def read_only(cls, rows):
        readings = json.loads(
            (DATA / "char_lm/pinyin_readings.json").read_text("utf8")
        )["readings"]
        entries = defaultdict(set)
        wanted = sorted({a.word for r in rows for a in r.answers})
        with closing(sqlite3.connect(DB.as_uri() + "?mode=ro", uri=True)) as db:
            for i in range(0, len(wanted), 400):
                batch = wanted[i : i + 400]
                sql = (
                    "SELECT text,pinyin FROM dict_base WHERE text IN ("
                    + ",".join("?" * len(batch))
                    + ")"
                )
                for word, py in db.execute(sql, batch):
                    entries[word].add(py)
        return cls(readings, dict(entries))

    def label(self, item):
        for ch, syllable in zip(item.word, item.parts, strict=True):
            if syllable not in self.readings.get(ch, ()):
                raise ValueError(f"Unknown reading {ch}/{syllable} in {item.word}")
        if item.word not in self.entries:
            return "missing"
        return "word" if item.keys[0] in self.entries[item.word] else "reading"


def trials_for(row, label):
    result = []
    for i, (form, key) in enumerate(zip(FORMS, row.primary.keys, strict=True)):
        case = Case(
            row.group,
            CATEGORIES[row.group[0]],
            row.before,
            row.primary.word,
            row.after,
            form,
            key,
        )
        result.append(
            Trial(
                case,
                tuple(a.word for a in row.synonyms if a.keys[i] == key),
                tuple(a.word for a in row.intents if a.keys[i] == key),
                label,
            )
        )
    return result


def prepare(rows, lexicon, prior):
    validate(rows, prior)
    trials = []
    for row in rows:
        labels = [lexicon.label(item) for item in row.answers]
        if row.partition == "run":
            trials.extend(trials_for(row, labels[0]))
    if not trials:
        raise ValueError("No runnable scenes")
    return trials


def load():
    rows = fixtures()
    old = corpus() + [c for s in ("pilot", "short", "reserve") for c in contrasts(s)]
    previous = {c.key for c in old if c.form != "initial"}
    for row in rows:
        if row.partition == "hold":
            for answer in row.answers:
                if previous.intersection((answer.keys[0], answer.keys[2])):
                    raise ValueError(
                        f"{row.group}: reserved key matches old ranking fixtures"
                    )
    prior = history()
    return rows, prepare(rows, Lexicon.read_only(rows), prior), prior
