"""Echo 0.4: local, source-addressable selections. No surrounding text is stored."""

import json
import math
import re
import sqlite3
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from feedback import Feedback
from library import Library
from spaces import PREFIX, invalidate_learning, invalidate_prediction, join_write

DAY = 86400


def data_folder():
    root = Path(__file__).resolve().parent
    if (root / "Echo-0.19.manifest").is_file():
        return root.parent / "data"
    return root / "data"


def spelling(s):
    s = re.sub(r"[ '\t]", "", s.lower().replace("ü", "v"))
    if not re.fullmatch("[a-z]{1,96}", s):
        raise ValueError("拼音请使用字母，ü 可用 v")
    return s


def field(s, size=64):
    if not isinstance(s, str) or not 0 < len(s.strip()) <= size or not s.isprintable():
        raise ValueError(f"请填写最多 {size} 字的单行文本")
    return s.strip()


@dataclass(frozen=True)
class Item:
    project: str
    py: str
    word: str
    count: int
    last: float
    sources: tuple
    level: str
    expires: float
    score: float
    bias: int

    @property
    def key(self):
        return self.project, self.py, self.word


def retention(count, pinned):
    tier = 3 if pinned else 2 if count >= 10 else 1 if count >= 3 else 0
    return ("临时", "短期", "长期", "永久")[tier], (7200, 7 * DAY, 30 * DAY, math.inf)[
        tier
    ]


@dataclass(frozen=True)
class WordHistory:
    key: tuple
    events: tuple

    def sources(self):
        result = {}
        for source, stamp, _, _ in self.events:
            count, last = result.get(source, (0, stamp))
            result[source] = (count + 1, max(last, stamp))
        return result

    def remaining(self, excluding=None):
        rows = [row for row in self.events if row[0] != excluding]
        if not rows:
            return 0, "", 0
        level, ttl = retention(len(rows), rows[0][3])
        return len(rows), level, max(row[1] for row in rows) + ttl


class Memory:
    def __init__(self, path=":memory:", clock=time.time):
        self.clock = clock
        self.db = sqlite3.connect(path)
        self.db.execute("PRAGMA secure_delete=ON")
        self.db.execute("PRAGMA temp_store=MEMORY")
        self.db.execute("PRAGMA trusted_schema=OFF")
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS events (
          uid TEXT PRIMARY KEY, project TEXT, py TEXT, word TEXT, source TEXT, stamp REAL
        );
        CREATE INDEX IF NOT EXISTS candidates ON events(project,py,word,stamp);
        CREATE TABLE IF NOT EXISTS settings (
          project TEXT, py TEXT, word TEXT, bias INTEGER, pinned INTEGER,
          PRIMARY KEY(project,py,word)
        );
        """)
        self.lib = Library(self.db)
        self.feedback = Feedback(self.db, self.clock)
        self.prune()

    def close(self):
        self.db.close()

    def learn(self, project, py, word, source="手选"):
        key = field(project), spelling(py), field(word)
        source = field(source, 128)
        now = self.clock()
        with join_write(self.db):
            self._live(*key[:2], word=key[2])
            last = self.db.execute(
                """SELECT max(stamp) FROM events WHERE
                project=? AND py=? AND word=? AND source=?""",
                (*key, source),
            ).fetchone()[0]
            # A double click should not promote a word.
            if last is not None and 0 <= now - last < 0.45:
                return None
            uid = uuid.uuid4().hex
            self.db.execute(
                "INSERT INTO events VALUES (?,?,?,?,?,?)", (uid, *key, source, now)
            )
            return uid

    def _live(self, project=None, py=None, word=None):
        now = self.clock()
        sql = """SELECT project,py,word,count(*),max(stamp),
                 json_group_array(DISTINCT source), coalesce(bias,0),coalesce(pinned,0)
                 FROM events LEFT JOIN settings USING(project,py,word) WHERE 1"""
        args = []
        for col, val in (("project", project), ("py", py), ("word", word)):
            if val is not None:
                sql += " AND " + col + "=?"
                args.append(val)
        rows = self.db.execute(sql + " GROUP BY project,py,word", args).fetchall()
        items = []
        expired = set()
        for p, k, w, n, last, src, bias, pin in rows:
            level, ttl = retention(n, pin)
            if now >= last + ttl:
                self._drop((p, k, w))
                expired.add(p)
                continue
            score = (2 + math.log2(n)) * 2 ** (-2 * max(0, now - last) / ttl) + bias
            if pin:
                score += 10
            items.append(
                Item(
                    p,
                    k,
                    w,
                    n,
                    last,
                    tuple(sorted(json.loads(src))),
                    level,
                    last + ttl,
                    score,
                    bias,
                )
            )
        self._finish_expiry(expired)
        return sorted(items, key=lambda a: (-a.score, -a.last, a.word))

    def _finish_expiry(self, expired):
        if expired:
            for project in expired:
                invalidate_prediction(self.db, project)
            self.lib.tidy()

    def items(self, project=None, py=None):
        with join_write(self.db):
            return self._live(project, spelling(py) if py else None)

    def prune(self):
        # Sweep inactive projects too, without ranking or materializing source text.
        now = self.clock()
        with join_write(self.db):
            self.db.execute("DELETE FROM echo_habits WHERE stamp<=?", (now - 30 * DAY,))
            self.feedback.expire()
            models = set()
            if self.db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='choices'"
            ).fetchone():
                from adapt import prune_choices

                models = prune_choices(self.db, now)
                for project in models:
                    invalidate_prediction(self.db, project)
            rows = self.db.execute(
                """SELECT project,py,word,count(*),max(stamp)
                FROM events LEFT JOIN settings USING(project,py,word)
                WHERE coalesce(pinned,0)=0 GROUP BY project,py,word
                HAVING max(stamp)<=?""",
                (now - retention(1, False)[1],),
            ).fetchall()
            expired = set()
            for p, py, word, n, last in rows:
                if now >= last + retention(n, False)[1]:
                    self._drop((p, py, word))
                    expired.add(p)
            self._finish_expiry(expired)
            return expired | models

    def _drop(self, key):
        for table in ("settings", "events"):
            self.db.execute(
                f"DELETE FROM {table} WHERE project=? AND py=? AND word=?", key
            )

    def word_history(self, key):
        rows = self.db.execute(
            """SELECT source,stamp,uid,coalesce(pinned,0)
            FROM events LEFT JOIN settings USING(project,py,word)
            WHERE project=? AND py=? AND word=? ORDER BY stamp DESC,uid""",
            key,
        )
        return WordHistory(key, tuple(rows))

    def revoke_word_source(self, preview, source, *, removes_word):
        key = preview.key
        with join_write(self.db):
            if not self.db.in_transaction:
                self.db.execute("BEGIN IMMEDIATE")
            now = self.clock()
            count, _, expiry = preview.remaining(source)
            gone = not count or expiry <= now
            if (
                self.word_history(key) != preview
                or source not in preview.sources()
                or preview.remaining()[2] <= now
                or gone != removes_word
            ):
                raise ValueError("词条或保留时间已变化，请重新查看来源。")
            if gone:
                self._drop(key)
                self.db.execute(
                    "DELETE FROM echo_habits WHERE scope=? AND py=? AND word=?", key
                )
            else:
                self.db.execute(
                    "DELETE FROM events WHERE project=? AND py=? AND word=? AND source=?",
                    (*key, source),
                )
            invalidate_learning(self.db, key[0])
            self.lib.tidy()

    def forget(self, key):
        with join_write(self.db):
            self.db.execute(
                "DELETE FROM echo_habits WHERE scope=? AND py=? AND word=?", key
            )
            self._drop(key)
            invalidate_learning(self.db, key[0])
            self.lib.tidy()

    def adjust(self, key, delta=0, pin=None):
        with join_write(self.db):
            rows = self._live(*key)
            if not rows:
                return
            item = rows[0]
            pinned = item.level == "永久" if pin is None else bool(pin)
            bias = max(-10, min(10, item.bias + int(delta)))
            self.db.execute(
                "INSERT OR REPLACE INTO settings VALUES(?,?,?,?,?)",
                (*key, bias, int(pinned)),
            )
            self._live(*key)

    def revoke(self, *, project=None, source=None, start=None, end=None, uid=None):
        terms, args = [], []
        for clause, val in (
            ("project=?", project),
            ("source=?", source),
            ("stamp>=?", start),
            ("stamp<?", end),
            ("uid=?", uid),
        ):
            if val is not None:
                terms.append(clause)
                args.append(val)
        if not terms:
            raise ValueError("请指定撤销范围")
        with join_write(self.db):
            affected = self.db.execute(
                "DELETE FROM events WHERE "
                + " AND ".join(terms)
                + " RETURNING project",
                args,
            ).fetchall()
            n = len(affected)
            for scope in {row[0] for row in affected}:
                invalidate_learning(self.db, scope)
            self.db.execute("""DELETE FROM settings WHERE NOT EXISTS
                (SELECT 1 FROM events e WHERE e.project=settings.project
                AND e.py=settings.py AND e.word=settings.word)""")
            self.lib.tidy()
            self._live()
            return n

    def save(self, path):
        # The input service may be writing on another connection.
        with join_write(self.db):
            if not self.db.in_transaction:
                self.db.execute("BEGIN IMMEDIATE")
            self._live()
            data = {
                "version": 3,
                "library": self.lib.dump(),
                "feedback": self.feedback.dump(),
            }
            for table in ("events", "settings"):
                data[table] = self.db.execute("SELECT * FROM " + table).fetchall()
        # Exclusive creation prevents overwriting an existing backup or database.
        with Path(path).open("x", encoding="utf8") as f:
            json.dump(data, f, ensure_ascii=False)

    def load(self, path, replace=False):
        self.restore_data(self.read_backup(path, replace), replace)

    def read_backup(self, path, replace):
        data = json.loads(Path(path).read_text(encoding="utf8"))
        if (
            not isinstance(data, dict)
            or type(data.get("version")) is not int
            or data["version"] not in (1, 2, 3)
        ):
            raise ValueError("不支持的备份版本")
        lib = data["library"] if data["version"] >= 2 else {}
        if not isinstance(lib, dict):
            raise TypeError("文档库格式无效")
        groups = [data["events"], data["settings"]]
        if data["version"] >= 2:
            groups.extend(lib[key] for key in ("docs", "shared", "apps"))
            groups.extend(lib.get(key, []) for key in ("people", "transfers"))
            if not isinstance(lib.get("projects", []), list):
                raise ValueError("项目列表格式无效")
        if data["version"] == 3:
            groups.append(data["feedback"])
        if any(
            not isinstance(group, list)
            or any(not isinstance(row, list) for row in group)
            for group in groups
        ):
            raise ValueError("备份列表格式无效")
        # Validate against the backup alone. An existing local entry must
        # never supply missing ownership evidence for an imported share.
        probe = Memory(clock=self.clock)
        try:
            probe.restore_data(data, replace)
        finally:
            probe.close()
        return data

    def restore_data(self, data, replace):
        lib = data["library"] if data["version"] >= 2 else {}
        people = {k for _, _, k in lib.get("people", [])}
        for rows, column in (
            (data["events"], 1),
            (data["settings"], 0),
            (lib.get("docs", []), 0),
            (data["feedback"] if data["version"] == 3 else [], 1),
        ):
            for row in rows:
                if not isinstance(row, list) or len(row) <= column:
                    raise ValueError("备份记录格式不正确")
                scope = field(row[column])
                if scope.startswith(PREFIX) and scope not in people:
                    raise ValueError("备份中存在没有对应对象的私有记录")
        with self.db:
            if replace:
                invalidate_learning(self.db)
                if self.db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='choices'"
                ).fetchone():
                    self.db.execute("DELETE FROM choices")
                    self.db.execute("DELETE FROM personal")
                self.db.execute("DELETE FROM events")
                self.db.execute("DELETE FROM settings")
            for uid, p, k, w, s, t in data["events"]:
                if (
                    not re.fullmatch("[0-9a-f]{32}", uid)
                    or not 0 <= t <= self.clock() + 60
                ):
                    raise ValueError("记录 ID 或时间异常")
                self.db.execute(
                    "INSERT OR IGNORE INTO events VALUES(?,?,?,?,?,?)",
                    (uid, field(p), spelling(k), field(w), field(s, 128), t),
                )
            for p, k, w, b, pin in data["settings"]:
                key = field(p), spelling(k), field(w)
                if type(b) != int or not -10 <= b <= 10 or pin not in (0, 1):
                    raise ValueError("权重或固定标志异常")
                if not self.db.execute(
                    "SELECT 1 FROM events WHERE project=? AND py=? AND word=?", key
                ).fetchone():
                    raise ValueError("缺失词条")
                self.db.execute(
                    "INSERT OR IGNORE INTO settings VALUES(?,?,?,?,?)", (*key, b, pin)
                )
            self.lib.restore(
                data["library"]
                if data["version"] >= 2
                else {"docs": [], "shared": [], "apps": []},
                replace,
            )
            self.feedback.restore(
                data["feedback"] if data["version"] == 3 else [], replace
            )
            self._live()
            self.feedback.prune()
