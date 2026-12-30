"""Local document snapshots, routing and explicit cross-project links."""

import json
import math
import re
from collections import Counter
from dataclasses import dataclass

import transfers
from extract import Document, dialogue
from spaces import (
    PREFIX,
    SCHEMA,
    invalidate_prediction,
    join_write,
    label,
    learning_epoch,
    restore_directory,
    scope_key,
)


@dataclass(frozen=True)
class ImportState:
    target: str
    epoch: tuple | None
    view: tuple | None
    known: dict


class StaleImport(ValueError):
    """The destination changed after preview."""


class Library:
    def __init__(self, db):
        self.db = db
        db.executescript(SCHEMA)
        db.executescript("""
        CREATE TABLE IF NOT EXISTS docs(
          project TEXT, id TEXT, name TEXT, digest TEXT, stats TEXT,
          PRIMARY KEY(project,id)
        );
        CREATE TABLE IF NOT EXISTS terms(
          project TEXT,id TEXT,py TEXT,word TEXT,role TEXT,kind TEXT,n INTEGER,
          PRIMARY KEY(project,id,py,word,role)
        );
        CREATE INDEX IF NOT EXISTS doc_search ON terms(project,py);
        CREATE TABLE IF NOT EXISTS shared(
          project TEXT,py TEXT,word TEXT,PRIMARY KEY(project,py,word)
        );
        CREATE TRIGGER IF NOT EXISTS echo_unshare_prediction AFTER DELETE ON shared
        BEGIN
          INSERT OR REPLACE INTO echo_learning_epoch VALUES('shared',randomblob(16));
        END;
        CREATE TABLE IF NOT EXISTS apps(app TEXT PRIMARY KEY,project TEXT);
        """)

    def projects(self):
        return [
            r[0]
            for r in self.db.execute("""SELECT name AS project FROM echo_projects UNION SELECT project FROM events UNION
            SELECT project FROM docs UNION SELECT project FROM apps UNION SELECT project FROM feedback ORDER BY project""")
            if not r[0].startswith(PREFIX)
        ]

    def known(self, p):
        return dict(self.db.execute("SELECT id,digest FROM docs WHERE project=?", (p,)))

    def list(self, p):
        return self.db.execute(
            """SELECT d.id,d.name,d.digest,d.stats,count(t.py)
          FROM docs d LEFT JOIN terms t USING(project,id) WHERE d.project=?
          GROUP BY d.id ORDER BY d.name""",
            (p,),
        ).fetchall()

    def rows(self, p, key):
        return self.db.execute(
            """SELECT py,word,role,kind,n FROM terms WHERE project=? AND id=?
             ORDER BY kind IN ('专名','人物') DESC,kind='口癖' DESC,n DESC,length(word) DESC,word""",
            (p, key),
        ).fetchall()

    def _delete(self, p, key):
        self.db.execute("DELETE FROM terms WHERE project=? AND id=?", (p, key))
        if self.db.execute(
            "DELETE FROM docs WHERE project=? AND id=?", (p, key)
        ).rowcount:
            invalidate_prediction(self.db, p)

    def tidy(self):
        transfers.tidy(self.db)
        self.db.execute("""DELETE FROM shared WHERE NOT EXISTS
          (SELECT 1 FROM events e WHERE e.project=shared.project AND e.py=shared.py AND e.word=shared.word)
          AND NOT EXISTS (SELECT 1 FROM terms t WHERE t.project=shared.project
          AND t.py=shared.py AND t.word=shared.word)""")

    def import_state(self, p):
        # A fingerprint alone cannot detect changes to the user's excluded words.
        view = self.db.execute(
            "SELECT token FROM echo_learning_epoch WHERE scope=?",
            ("view:" + scope_key(p),),
        ).fetchone()
        return ImportState(p, learning_epoch(self.db, p), view, self.known(p))

    def _check_import(self, p, expected):
        if expected is None:
            return
        if not self.db.in_transaction:
            self.db.execute("BEGIN IMMEDIATE")
        if expected.epoch is None or self.import_state(p) != expected:
            raise StaleImport("目标记录已变化，本次未写入。请核对最新列表后重新选择。")

    def remove(self, p, key, *, expected=None):
        with join_write(self.db):
            self._check_import(p, expected)
            self._delete(p, key)
            self.tidy()

    def _insert(self, p, d):
        if not p or not all(
            isinstance(s, str) and re.fullmatch("[0-9a-f]{64}", s)
            for s in (d.key, d.fingerprint)
        ):
            raise ValueError("文档标识无效")
        if (
            not isinstance(d.name, str)
            or not 0 < len(d.name) <= 255
            or not isinstance(d.stats, dict)
            or len(d.terms) > 500
        ):
            raise ValueError("文档信息无效")
        for k, v in d.stats.items():
            if k not in ("对白", "正文", "动作", "独白") or type(v) != int or v < 0:
                raise ValueError("统计信息无效")
        self.db.execute(
            "INSERT INTO docs VALUES(?,?,?,?,?)",
            (p, d.key, d.name, d.fingerprint, json.dumps(d.stats, ensure_ascii=False)),
        )
        for py, w, role, kind, n in d.terms:
            if (
                not re.fullmatch("[a-z]{1,96}", py)
                or not isinstance(w, str)
                or not 0 < len(w) <= 24
                or not isinstance(role, str)
                or len(role) > 24
                or kind not in ("高频词", "口癖", "专名", "短语", "人物")
                or type(n) != int
                or not 1 <= n <= 1000000
            ):
                raise ValueError("文档词条无效")
        self.db.executemany(
            "INSERT INTO terms VALUES(?,?,?,?,?,?,?)", ((p, d.key, *t) for t in d.terms)
        )

    def apply(self, p, docs, *, expected=None):
        with join_write(self.db):
            self._check_import(p, expected)
            for d in docs:
                self._delete(p, d.key)
                self._insert(p, d)
            self.tidy()

    def share(self, p, py, w):
        if p.startswith(PREFIX):
            raise ValueError("对象词条不能全局共享")
        with self.db:
            if self.db.execute(
                "DELETE FROM shared WHERE project=? AND py=? AND word=?", (p, py, w)
            ).rowcount:
                return False
            if not self.db.execute(
                """SELECT 1 FROM events WHERE project=? AND py=? AND word=?
                UNION ALL SELECT 1 FROM terms WHERE project=? AND py=? AND word=? AND role='' AND kind<>'口癖' LIMIT 1""",
                (p, py, w, p, py, w),
            ).fetchone():
                raise ValueError("只能共享项目通用词，不能共享角色口癖")
            self.db.execute("INSERT INTO shared VALUES(?,?,?)", (p, py, w))
            self.tidy()
            return True

    def links(self, p):
        return set(self.db.execute("SELECT py,word FROM shared WHERE project=?", (p,)))

    def bindings(self):
        return self.db.execute("SELECT app,project FROM apps ORDER BY app").fetchall()

    def bind(self, app, p, *, expected=None):
        app = app.strip().lower()
        if not re.fullmatch(r"[^/\\:]{1,100}\.exe", app):
            raise ValueError("请填写程序名称，例如 Code.exe")
        with self.db:
            if expected is not None:
                if not expected and not p:
                    return
                if not expected:
                    change = self.db.execute(
                        "INSERT OR IGNORE INTO apps VALUES(?,?)", (app, p)
                    )
                elif p:
                    change = self.db.execute(
                        "UPDATE apps SET project=? WHERE app=? AND project=?",
                        (p, app, expected),
                    )
                else:
                    change = self.db.execute(
                        "DELETE FROM apps WHERE app=? AND project=?", (app, expected)
                    )
                if not change.rowcount:
                    raise ValueError("软件绑定已变化，请重新选择。")
            elif p:
                self.db.execute("INSERT OR REPLACE INTO apps VALUES(?,?)", (app, p))
            else:
                self.db.execute("DELETE FROM apps WHERE app=?", (app,))

    def resolve(self, key=None, app=""):
        if key:
            choices = [
                x[0]
                for x in self.db.execute(
                    "SELECT project FROM docs WHERE id=? ORDER BY project", (key,)
                )
            ]
            if choices:
                return choices
        return [
            x[0]
            for x in self.db.execute(
                "SELECT project FROM apps WHERE app=?", (app.strip().lower(),)
            )
        ]

    def weights(
        self,
        p,
        py,
        before,
        speaker="",
        *,
        private=False,
        knowledge=True,
        style=True,
        origins=None,
    ):
        # Equal content with different names contributes once. A role's idioms stay in that role.
        role, _ = dialogue(before.splitlines()[-1] if before else "")
        role = speaker or role
        counts = Counter()
        matched = set()
        named = set()
        rows = self.db.execute(
            """SELECT word,role,kind,digest,max(n) FROM terms JOIN docs USING(project,id)
            WHERE project=? AND py=? AND (role='' OR role=?)
            GROUP BY word,role,kind,digest""",
            (p, py, role),
        )
        for w, r, kind, _, n in rows:
            if (r and not style) or (not r and not knowledge):
                continue
            if origins is not None:
                origins.setdefault(w, set()).add(
                    ("角色口癖" if kind == "口癖" else "角色用词") if r else "项目文档"
                )
            counts[w] += n
            if r:
                matched.add(w)
            if kind in ("人物", "专名"):
                named.add(w)
        weights = {
            w: 1.6
            + min(2.4, math.log2(n) * 0.7)
            + (5 if w in matched else 0)
            + (2 if w in named else 0)
            for w, n in counts.items()
        }
        if private or not knowledge:
            return weights
        for (w,) in self.db.execute(
            """SELECT word FROM shared s WHERE py=? AND project<>? AND project NOT GLOB ?
               AND (EXISTS(SELECT 1 FROM events e WHERE e.project=s.project AND e.py=s.py AND e.word=s.word)
                 OR EXISTS(SELECT 1 FROM terms t WHERE t.project=s.project AND t.py=s.py AND t.word=s.word AND t.role='' AND t.kind<>'口癖'))""",
            (py, p, PREFIX + "*"),
        ):
            if origins is not None and w not in weights:
                origins.setdefault(w, set()).add("全局共享")
            weights.setdefault(w, 2.4)
        return weights

    def tail(self, p, word, before, speaker=""):
        role, _ = dialogue(before.splitlines()[-1] if before else "")
        role = speaker or role
        if not role or len(word) < 2:
            return ""
        row = self.db.execute(
            """SELECT word FROM terms WHERE project=? AND role=? AND kind='口癖'
           AND substr(word,1,?)=? AND length(word)>? ORDER BY n DESC,length(word) DESC,word LIMIT 1""",
            (p, role, len(word), word, len(word)),
        ).fetchone()
        return row[0][len(word) :] if row else ""

    def dump(self):
        return {
            "projects": [
                x[0] for x in self.db.execute("SELECT name FROM echo_projects")
            ],
            "people": self.db.execute(
                "SELECT project,name,space FROM echo_people"
            ).fetchall(),
            "docs": [
                (p, k, name, h, json.loads(st), self.rows(p, k))
                for p, k, name, h, st in self.db.execute("SELECT * FROM docs")
            ],
            "transfers": self.db.execute(
                "SELECT * FROM echo_transfers ORDER BY rowid"
            ).fetchall(),
            "shared": self.db.execute("SELECT * FROM shared").fetchall(),
            "apps": self.db.execute("SELECT * FROM apps").fetchall(),
        }

    def restore(self, data, replace):
        # Called inside the same transaction as the personal database restore.
        if replace:
            for table in (
                "terms",
                "docs",
                "apps",
                "shared",
                "echo_projects",
                "echo_people",
                "echo_habits",
                "echo_transfers",
                "echo_expression",
                "echo_versions",
                "echo_mix",
            ):
                self.db.execute("DELETE FROM " + table)
            # Pauses are local privacy preferences, never imported. Drop the
            # old route but keep the pause until the user explicitly rebinds.
            self.db.execute(
                "DELETE FROM echo_links WHERE key NOT IN (SELECT key FROM echo_paused_links)"
            )
            self.db.execute("UPDATE echo_links SET project='',space=''")
        restore_directory(self.db, data)
        if replace:
            transfers.restore(self.db, data.get("transfers", []))
        for p, k, name, h, stats, terms in data["docs"]:
            if not isinstance(p, str) or not 0 < len(p) <= 64:
                raise ValueError("项目名无效")
            if k not in self.known(p):
                self._insert(p, Document(k, name, h, stats, terms))
        for app, p in data["apps"]:
            if (
                not isinstance(app, str)
                or not isinstance(p, str)
                or not re.fullmatch(r"[^/\\:]{1,100}\.exe", app)
                or not 0 < len(p) <= 64
            ):
                raise ValueError("程序绑定无效")
            self.db.execute(
                "INSERT OR IGNORE INTO apps VALUES(?,?)", (app, label(p, 64))
            )
        for p, py, word in data["shared"]:
            if (
                label(p, 64) != p
                or not self.db.execute(
                    """SELECT 1 FROM events WHERE project=? AND py=? AND word=?
                UNION ALL SELECT 1 FROM terms WHERE project=? AND py=? AND word=?
                AND role='' AND kind<>'口癖' LIMIT 1""",
                    (p, py, word, p, py, word),
                ).fetchone()
            ):
                raise ValueError("备份只能共享有来源的项目通用词")
            self.db.execute("INSERT OR IGNORE INTO shared VALUES(?,?,?)", (p, py, word))
        self.tidy()
