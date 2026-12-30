"""Opt-in, local edit feedback. Persist no preceding context or full edit history."""

import hashlib
import re
import time
import uuid
from collections import Counter
from dataclasses import dataclass

from spaces import Route, invalidate_prediction, join_write, prediction_epoch

DAY = 86400
RETENTION = 30 * DAY
LIMIT = 400
WINDOW = 20
THRESHOLD = 3
KINDS = ("采纳", "跳过", "立即删除", "同音纠正", "措辞", "截短")
PAIRS = (
    ("我认为", "我觉得"),
    ("认为", "觉得"),
    ("但是", "不过"),
    ("因此", "所以"),
    ("非常", "特别"),
    ("是否可以", "能不能"),
    ("进行修改", "改一下"),
    ("是否", "是不是"),
    ("可以吗", "行吗"),
    ("回答", "解答"),
    ("我想知道", "我想问一下"),
    ("我想问一下", "我想问问"),
    ("谢谢你", "多谢你"),
    ("没关系", "没事"),
    ("我不清楚", "我不知道"),
    ("我明白了", "我知道了"),
    ("没有问题", "没问题"),
)
HAN = re.compile(r"[\u3400-\u9fff]{1,16}")


def han(s):
    return bool(HAN.fullmatch(s))


def signature(s):
    return hashlib.blake2s(s.encode("utf8"), digest_size=16).digest()


@dataclass(frozen=True)
class Signal:
    kind: str
    py: str = ""
    old: str = ""
    new: str = ""
    # 0=no meaningful tail shown; 1=skipped; 2=accepted
    tail: int = 0


@dataclass
class Observation:
    project: str
    role: str
    py: str
    first: str
    options: tuple
    start: int
    prefix: bytes
    accepted: str
    offered: bool
    when: float
    learned: str | None = None
    edit_time: float | None = None

    @classmethod
    def begin(
        cls, project, role, py, options, before, chunk, offered, now, learned=None
    ):
        return cls(
            project,
            role,
            py,
            options[0],
            tuple(options),
            len(before),
            signature(before),
            chunk,
            offered,
            now,
            learned,
        )

    def span(self, result):
        if len(result) < self.start or signature(result[: self.start]) != self.prefix:
            return None
        return result[self.start :]

    def assess(self, result, now, explicit=False):
        """Return (signal, undo positive selection). Never infer semantics of arbitrary rewrites."""
        text = self.span(result)
        if text is None or now - self.when > WINDOW:
            return None, False
        old = self.accepted
        tail = (2 if len(old) > len(self.first) else 1) if self.offered else 0
        if text == old or (text.startswith(old) and not explicit):
            return Signal("采纳", tail=tail), False
        if not text:
            if (
                self.edit_time if self.edit_time is not None else now
            ) - self.when <= 3 and han(self.first):
                return Signal(
                    "立即删除", self.py, self.first, tail=int(self.offered)
                ), True
            return None, False
        if text.startswith(self.first) and old.startswith(text):
            return Signal(
                "截短", tail=1 if text == self.first and self.offered else tail
            ), False
        if not han(old) or not han(text):
            return None, False
        replaced = not text.startswith(self.first)
        if old == self.first and text in self.options and text != old:
            return Signal("同音纠正", self.py, old, text, tail), True
        # Only short controlled pairs are inferred. A custom pair requires the user's
        # explicit 'mark phrasing' action, and still needs repeated independent samples.
        for a, b in PAIRS:
            for src, dst in ((a, b), (b, a)):
                if src in old and old.replace(src, dst, 1) == text:
                    return Signal("措辞", self.py, old, text, tail), replaced
        if explicit and 2 <= len(old) <= 12 and 2 <= len(text) <= 12:
            return Signal("措辞", self.py, old, text, tail), replaced
        return None, False


class Feedback:
    def __init__(self, db, clock=time.time):
        self.db = db
        self.clock = clock
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS feedback(
            uid TEXT PRIMARY KEY,project TEXT,role TEXT,kind TEXT,py TEXT,
            old TEXT,new TEXT,tail INTEGER,stamp REAL);
        CREATE INDEX IF NOT EXISTS fb_scope ON feedback(project,role,stamp);
        """)
        self.prune()

    def expire(self):
        with join_write(self.db):
            rows = self.db.execute(
                "DELETE FROM feedback WHERE stamp<=? RETURNING project",
                (self.clock() - RETENTION,),
            ).fetchall()
            for project in {row[0] for row in rows}:
                invalidate_prediction(self.db, project)

    def prune(self):
        with join_write(self.db):
            self.expire()
            self.db.execute(
                """DELETE FROM feedback WHERE rowid IN
                 (SELECT rowid FROM (SELECT rowid,row_number() OVER
                 (PARTITION BY project ORDER BY stamp DESC,rowid DESC) AS num FROM feedback)
                 WHERE num>?)""",
                (LIMIT,),
            )

    def _insert(self, row):
        uid, p, r, k, py, a, b, tail, stamp = row
        if not all(isinstance(s, str) for s in (uid, p, r, k, py, a, b)) or not (
            re.fullmatch("[a-f0-9]{32}", uid)
            and p.strip() == p
            and 0 < len(p) <= 64
            and p.isprintable()
            and len(r) <= 24
            and r.isprintable()
            and k in KINDS
            and type(tail) == int
            and tail in (0, 1, 2)
            and type(stamp) in (float, int)
            and 0 <= stamp <= self.clock() + 60
        ):
            raise ValueError("反馈记录字段无效")
        if k in ("立即删除", "同音纠正", "措辞"):
            if (
                not re.fullmatch("[a-z]{1,96}", py)
                or not han(a)
                or (b != "" if k == "立即删除" else (not han(b) or a == b))
            ):
                raise ValueError("不支持的反馈词组")
        elif py or a or b:
            raise ValueError("行为计数不能含原文")
        self.db.execute("INSERT OR IGNORE INTO feedback VALUES(?,?,?,?,?,?,?,?,?)", row)

    def add(self, p, r, s, *, expected=None):
        uid = uuid.uuid4().hex
        with join_write(self.db):
            if expected is not None:
                # Never recreate a removed project from a delayed edit or dialog.
                if not self.db.in_transaction:
                    self.db.execute("BEGIN IMMEDIATE")
                if prediction_epoch(self.db, Route(p)) != expected:
                    return None
            self._insert((uid, p, r, s.kind, s.py, s.old, s.new, s.tail, self.clock()))
            self.db.execute(
                """DELETE FROM feedback WHERE rowid IN
              (SELECT rowid FROM feedback WHERE project=? ORDER BY stamp DESC,rowid DESC LIMIT -1 OFFSET ?)""",
                (p, LIMIT),
            )
        return uid

    def rows(self, p):
        return self.db.execute(
            """SELECT uid,role,kind,py,old,new,tail,stamp FROM feedback
         WHERE project=? AND stamp>? ORDER BY stamp DESC,rowid DESC""",
            (p, self.clock() - RETENTION),
        ).fetchall()

    def remove(self, p, uid=None):
        with join_write(self.db):
            if uid is None:
                result = self.db.execute("DELETE FROM feedback WHERE project=?", (p,))
            else:
                result = self.db.execute(
                    "DELETE FROM feedback WHERE project=? AND uid=?", (p, uid)
                )
            if result.rowcount:
                invalidate_prediction(self.db, p)

    def remove_selected(self, project, role, snapshot, selected):
        ids = set(selected)
        if not ids or not ids <= {row[0] for row in snapshot if row[1] == role}:
            raise ValueError("请只选择当前角色的反馈。")
        with join_write(self.db):
            if not self.db.in_transaction:
                self.db.execute("BEGIN IMMEDIATE")
            current = [row for row in self.rows(project) if row[1] == role]
            if current != list(snapshot):
                raise ValueError("反馈已有变化，请核对刷新后的记录。")
            self.db.executemany(
                "DELETE FROM feedback WHERE project=? AND role=? AND uid=?",
                [(project, role, uid) for uid in ids],
            )
            invalidate_prediction(self.db, project)

    def profile(self, p, r):
        rows = self.db.execute(
            """SELECT kind,py,old,new,tail FROM feedback
               WHERE project=? AND role=? AND stamp>? ORDER BY stamp DESC,rowid DESC""",
            (p, r, self.clock() - RETENTION),
        )
        return Profile(rows)

    def dump(self):
        self.prune()
        return self.db.execute("SELECT * FROM feedback ORDER BY stamp,rowid").fetchall()

    def restore(self, rows, replace):
        if replace:
            self.db.execute("DELETE FROM feedback")
        for row in rows:
            self._insert(row)


@dataclass(frozen=True)
class Pace:
    mode: str
    delay: float = 0
    defer: bool = False


class Profile:
    @classmethod
    def from_history(cls, rows, excluded=()):
        return cls(row[2:7] for row in rows if row[0] not in excluded)

    def __init__(self, rows=()):
        self.counts = Counter()
        self.rates = []
        self.trims = 0
        for kind, py, a, b, tail in rows:
            if a:
                self.counts[kind, py, a, b] += 1
            # Choosing a word alone, correcting its spelling or deleting it
            # tells us nothing about whether a continuation was welcome.
            if len(self.rates) >= 8 or not tail:
                continue
            if kind == "截短":
                self.trims += 1
                self.rates.append(False)
            elif kind == "跳过" or (kind == "采纳" and tail == 2):
                self.rates.append(kind == "采纳")
        self.quiet = len(self.rates) >= 6 and sum(self.rates) / len(self.rates) < 0.25

    def pace(self, choice, *, defer_allowed=False, fallback="均衡"):
        if choice != "自适应":
            return choice
        if self.quiet:
            return Pace("精简", 0.12, defer_allowed)
        if self.trims >= 3:
            return Pace("精简", 0.08)
        if len(self.rates) >= 6 and sum(self.rates) / len(self.rates) >= 0.8:
            return Pace("积极")
        return fallback

    def net(self, key):
        kind, py, a, b = key
        return self.counts[key] - self.counts[kind, py, b, a]

    def adjust(self, py, words, weights):
        # Evidence is a tiebreaker. Bound the combined shift even if corrections
        # and deletions both target the same candidate, to preserve strong contexts.
        delta = Counter()
        for key in self.counts:
            kind, k, a, b = key
            if k != py or kind == "措辞" or a not in words:
                continue
            n = self.net(key)
            if n < THRESHOLD:
                continue
            extra = 0.1 * min(n - THRESHOLD, 4)
            if kind == "同音纠正" and b in words:
                delta[b] += 0.75 + extra
                delta[a] -= 0.45 + extra
            elif kind == "立即删除":
                delta[a] -= 0.6 + extra
        result = dict(weights)
        for w, shift in delta.items():
            result[w] = weights.get(w, 0) + max(-1, min(1.15, shift))
        return result

    def alternative(self, py, parts):
        full = "".join(parts)
        candidates = []
        for key in self.counts:
            kind, k, old, new = key
            if (
                kind == "措辞"
                and k == py
                and full.startswith(old)
                and self.net(key) >= THRESHOLD
            ):
                candidates.append((self.net(key), len(old), new))
        candidates.sort(reverse=True)
        if candidates and (
            len(candidates) == 1 or candidates[0][:2] != candidates[1][:2]
        ):
            return candidates[0][2]
        return ""
