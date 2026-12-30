"""Local sparse pairwise ranker. Only a held-out win can activate a model."""

import json
import math
import re
import secrets
import time
from collections import Counter
from dataclasses import dataclass
from hashlib import blake2s

from predict import scores
from spaces import join_write

DAY = 86400
MAX_ROWS = 1200
MIN_ROWS = 32
BATCH = 8
LIMIT = 1.35
HAN = re.compile(r"[\u3400-\u9fff]{1,6}")
AUTO = "Echo 自动组词"
SURNAMES = set(
    "赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕张孔曹严华金魏陶姜谢邹喻柏水窦章云苏潘葛范彭郎鲁韦马苗方任袁柳史唐薛雷贺罗毕郝安常于傅齐康余顾孟黄萧姚邵汪祁毛林钟徐高夏蔡田胡霍万卢莫丁邓洪曾程叶肖杜许裴尹宋白邱熊陆季郭梁穆温董谭石戴江易段黎赖廖龙崔邢邵颜向"
)


def features(key, py, context, word, *, extended=False):
    def tag(value):
        return blake2s(value.encode("utf8"), key=key, digest_size=12).hexdigest()

    base = py + "|" + word
    short = tag(base + "|" + context[-2:]) if context else ""
    if extended and len(context) >= 4:
        return tag(base), [short, tag(base + "|4|" + context[-4:])]
    return tag(base), short


def bonus(model, pair):
    a, b = pair
    # Only the volatile Solo store generates two context tags.
    context = (
        sum(model.get(k, 0) for k in b) if isinstance(b, list) else model.get(b, 0)
    )
    return max(-LIMIT, min(LIMIT, model.get(a, 0) + context))


def winner(row, model):
    return max(range(len(row)), key=lambda i: row[i][2] + bonus(model, row[i][:2]))


def train(rows, checkpoint=lambda: None, initial=None, epochs=3):
    """Pairwise logistic gradient on the winner versus each alternative."""
    w = dict(initial or {})
    for _ in range(epochs):
        for i, (row, y) in enumerate(rows):
            if i % 16 == 0:
                checkpoint()
            for j, r in enumerate(row):
                if j == y:
                    continue
                diff = (row[y][2] + bonus(w, row[y][:2])) - (r[2] + bonus(w, r[:2]))
                step = 0.34 / ((1 + math.exp(max(-15, min(15, diff)))) * (len(row) - 1))
                for k, sign in ((y, 1), (j, -1)):
                    a, b = row[k][:2]
                    terms = (
                        ((a, 0.48), (b[0], 0.45), (b[1], 1.0))
                        if isinstance(b, list)
                        else ((a, 0.48), (b, 1.0))
                    )
                    for f, scale in terms:
                        if f:
                            w[f] = min(
                                1.1,
                                max(-1.1, 0.998 * w.get(f, 0) + scale * step * sign),
                            )
    checkpoint()
    return {k: round(v, 5) for k, v in w.items() if abs(v) > 0.002}


def hits(rows, model):
    return sum(winner(row, model) == y for row, y in rows)


def evaluate(rows, old, checkpoint=lambda: None):
    # Hold out a recent block and interleaved older cases. Interleaved cases
    # never enter the gradient, even after additional rounds.
    if len(rows) < MIN_ROWS:
        raise ValueError("样本不足")
    prefix, recent = rows[:-BATCH], rows[-BATCH:]
    history = [v for i, v in enumerate(prefix) if i % 5 == 4]
    learning = [v for i, v in enumerate(prefix) if i % 5 != 4]
    valid = history + recent
    # Incremental correction from newly eligible rows, followed by replay
    # to avoid erasing older habits. Neither block sees validation outcomes.
    warm = train(learning[-BATCH:], checkpoint, old, epochs=1) if old else {}
    new = train(learning, checkpoint, warm, epochs=2 if old else 3)
    counts = Counter(r[y][0] for r, y in learning)
    mem = sum(
        max(range(len(r)), key=lambda j: r[j][3] + math.log1p(counts[r[j][0]])) == y
        for r, y in valid
    )
    checkpoint()
    base, prev, candidate = (hits(valid, m) for m in ({}, old, new))
    # No regression on historical or recent subsets relative to the running model.
    safe = all(hits(s, new) >= hits(s, old) for s in (history, recent))
    keep = safe and candidate >= max(prev, base, mem) + max(
        2, math.ceil(0.04 * len(valid))
    )
    report = {
        "n": len(valid),
        "train": len(learning),
        "memory": mem,
        "base": base,
        "previous": prev,
        "new": candidate,
        "recent": hits(recent, new),
        "history": hits(history, new),
        "safe": safe,
        "promote": keep,
    }
    return new, report


def dumps(data):
    return json.dumps(data, separators=(",", ":"), allow_nan=False)


SCHEMA = """
CREATE TABLE IF NOT EXISTS personal(
 p TEXT PRIMARY KEY, salt BLOB NOT NULL, rev INTEGER DEFAULT 0, checked INTEGER DEFAULT 0,
 current TEXT DEFAULT '{}', backup TEXT DEFAULT '{}', report TEXT DEFAULT '{}');
CREATE TABLE IF NOT EXISTS choices(
 id INTEGER PRIMARY KEY AUTOINCREMENT,p TEXT NOT NULL,stamp REAL NOT NULL,py TEXT NOT NULL,
 sample TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS choice_by_project ON choices(p,id);
CREATE TRIGGER IF NOT EXISTS erase_weights AFTER DELETE ON choices BEGIN
 UPDATE personal SET rev=rev+1, checked=0,current='{}',backup='{}',report='{}' WHERE p=OLD.p;
END;
CREATE TRIGGER IF NOT EXISTS forget_training AFTER DELETE ON events BEGIN
 DELETE FROM choices WHERE p=OLD.project AND py=OLD.py;
END;
"""


@dataclass
class Job:
    p: str
    rev: int
    end: int
    rows: list
    old: dict


def prune_choices(db, now):
    rows = db.execute(
        "DELETE FROM choices WHERE stamp<=? RETURNING p", (now - 30 * DAY,)
    ).fetchall()
    return {row[0] for row in rows}


class Store:
    extended = False

    def __init__(self, db, clock=time.time):
        self.db = db
        self.clock = clock
        self.cache = {}
        db.executescript(SCHEMA)
        self.prune()

    def prune(self):
        with self.db:
            if prune_choices(self.db, self.clock()):
                self.cache.clear()

    def info(self, p):
        r = self.db.execute(
            "SELECT rev,length(current),report FROM personal WHERE p=?", (p,)
        ).fetchone()
        count = self.db.execute(
            "SELECT count(*) FROM choices WHERE p=?", (p,)
        ).fetchone()[0]
        if not r:
            return count, 0, False, {}
        return count, r[0], r[1] > 2, json.loads(r[2])

    def project(self, p):
        row = self.db.execute(
            "SELECT rev,salt FROM personal WHERE p=?", (p,)
        ).fetchone()
        if not row:
            self.cache.pop(p, None)
            return None, {}
        if self.cache.get(p, ())[:2] != row:
            current = self.db.execute(
                "SELECT current FROM personal WHERE p=?", (p,)
            ).fetchone()[0]
            self.cache[p] = (*row, json.loads(current))
        return self.cache[p][1:]

    def apply(self, p, py, before, words, weights):
        salt, model = self.project(p)
        if not model:
            return weights
        result = dict(weights)
        for word in words:
            if HAN.fullmatch(word):
                delta = bonus(
                    model, features(salt, py, before, word, extended=self.extended)
                )
                # Solo uses the absence of personal weights to enable phrase ranking.
                if delta or not self.extended:
                    result[word] = result.get(word, 0) + delta
        return result

    def record(self, p, py, before, words, weights, logits, chosen):
        if not re.fullmatch("[a-z]{2,30}", py) or not HAN.fullmatch(chosen):
            return False
        valid = [w for w in words if HAN.fullmatch(w)]
        if len(valid) < 2 or chosen not in valid:
            return False
        original = scores(words, weights, logits)
        prior = scores(words, weights, {})
        if not all(math.isfinite(original[w]) for w in valid):
            return False
        now = self.clock()
        with join_write(self.db):
            self.db.execute(
                "INSERT OR IGNORE INTO personal(p,salt) VALUES(?,?)",
                (p, secrets.token_bytes(16)),
            )
            salt, _ = self.project(p)
            row = [
                [
                    *features(salt, py, before, w, extended=self.extended),
                    round(original[w], 5),
                    round(prior[w], 5),
                ]
                for w in valid
            ]
            y = valid.index(chosen)
            last = self.db.execute(
                "SELECT stamp,sample FROM choices WHERE p=? ORDER BY id DESC LIMIT 1",
                (p,),
            ).fetchone()
            if last and now - last[0] < 0.45:
                a, b = json.loads(last[1])
                if a[b][:2] == row[y][:2]:
                    return False
            self.db.execute(
                "INSERT INTO choices(p,stamp,py,sample) VALUES(?,?,?,?)",
                (p, now, py, dumps([row, y])),
            )
            # Prune in batches to avoid invalidating a trained model every single key.
            if (
                self.db.execute(
                    "SELECT count(*) FROM choices WHERE p=?", (p,)
                ).fetchone()[0]
                > MAX_ROWS
            ):
                self.db.execute(
                    "DELETE FROM choices WHERE id IN (SELECT id FROM choices WHERE p=? ORDER BY id LIMIT 120)",
                    (p,),
                )
        return True

    def due(self):
        return [
            r[0]
            for r in self.db.execute(
                """SELECT c.p FROM choices c JOIN personal m ON c.p=m.p
            GROUP BY c.p HAVING count(*)>=? AND sum(c.id>m.checked)>=? ORDER BY min(c.id)""",
                (MIN_ROWS, BATCH),
            )
        ]

    def snapshot(self, p):
        return self.snapshot_from(self.db, p)

    @staticmethod
    def snapshot_from(db, p):
        return Store.decode_snapshot(*Store.read_snapshot(db, p))

    @staticmethod
    def read_snapshot(db, p):
        rev, old = db.execute(
            "SELECT rev,current FROM personal WHERE p=?", (p,)
        ).fetchone()
        rows = db.execute(
            "SELECT id,sample FROM choices WHERE p=? ORDER BY id", (p,)
        ).fetchall()
        return p, rev, old, rows

    @staticmethod
    def decode_snapshot(p, rev, old, rows):
        return Job(
            p, rev, rows[-1][0], [json.loads(r[1]) for r in rows], json.loads(old)
        )

    def publish(self, job, new, report):
        # Deletion, rollback or concurrent input invalidates a pending job.
        with self.db:
            update = "checked=?,report=?"
            args = [job.end, dumps(report)]
            if report["promote"]:
                update += ",backup=current,current=?,rev=rev+1"
                args.append(dumps(new))
            return (
                self.db.execute(
                    "UPDATE personal SET "
                    + update
                    + """ WHERE p=? AND rev=?
                AND (SELECT max(id) FROM choices WHERE p=?)=?""",
                    (*args, job.p, job.rev, job.p, job.end),
                ).rowcount
                == 1
            )

    def rollback(self, p, automatic=False):
        with join_write(self.db):
            return self.db.execute(
                """UPDATE personal SET rev=rev+1,current=backup,backup='{}',
                checked=(SELECT coalesce(max(id),0) FROM choices WHERE p=?),report=?
                WHERE p=? AND current!='{}'""",
                (p, dumps({"rollback": "自动" if automatic else "手动"}), p),
            ).rowcount

    def guard(self, p):
        record = self.db.execute(
            "SELECT checked,current,backup FROM personal WHERE p=? AND current!='{}'",
            (p,),
        ).fetchone()
        if not record:
            return False
        rows = self.db.execute(
            "SELECT sample FROM choices WHERE p=? AND id>? ORDER BY id DESC LIMIT ?",
            (p, record[0], BATCH),
        ).fetchall()
        if len(rows) < BATCH:
            return False
        recent = [json.loads(r[0]) for r in rows]
        current, backup = map(json.loads, record[1:])
        if hits(recent, current) + 2 <= max(hits(recent, backup), hits(recent, {})):
            with join_write(self.db):
                if hits(recent, backup) < hits(recent, {}):
                    self.db.execute("UPDATE personal SET backup='{}' WHERE p=?", (p,))
                return bool(self.rollback(p, True))
        return False

    def clear(self, p, py=None):
        with join_write(self.db):
            if py:
                self.db.execute("DELETE FROM choices WHERE p=? AND py=?", (p, py))
            else:
                self.db.execute("DELETE FROM choices WHERE p=?", (p,))
                self.db.execute("DELETE FROM personal WHERE p=?", (p,))
        self.cache.pop(p, None)
