"""Local projects, contacts and session links."""

import re
import uuid
from contextlib import nullcontext
from dataclasses import dataclass
from hashlib import sha256

PREFIX = "~echo.person."
SCHEMA = """
CREATE TABLE IF NOT EXISTS echo_projects(name TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS echo_people(
 project TEXT, name TEXT, space TEXT UNIQUE NOT NULL, PRIMARY KEY(project,name));
CREATE TABLE IF NOT EXISTS echo_links(
 key TEXT PRIMARY KEY, kind TEXT, caption TEXT, project TEXT, space TEXT);
CREATE TABLE IF NOT EXISTS echo_paused_links(key TEXT PRIMARY KEY);
CREATE TRIGGER IF NOT EXISTS echo_drop_pause AFTER DELETE ON echo_links
BEGIN DELETE FROM echo_paused_links WHERE key=OLD.key; END;
CREATE TABLE IF NOT EXISTS echo_habits(
 scope TEXT, py TEXT, word TEXT, n INTEGER, stamp REAL, PRIMARY KEY(scope,py,word));
CREATE INDEX IF NOT EXISTS habit_lookup ON echo_habits(py);
CREATE TABLE IF NOT EXISTS echo_transfers(
 batch TEXT NOT NULL, origin TEXT NOT NULL, target TEXT NOT NULL,
 mode TEXT NOT NULL CHECK(mode IN ('继承','合并')),py TEXT NOT NULL,word TEXT NOT NULL,stamp REAL NOT NULL,
 UNIQUE(target,py,word,origin,mode));
CREATE INDEX IF NOT EXISTS echo_transfer_batch ON echo_transfers(batch);
CREATE TABLE IF NOT EXISTS echo_expression(scope TEXT PRIMARY KEY,profile TEXT NOT NULL,enabled INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS echo_mix(scope TEXT PRIMARY KEY,base TEXT,voice TEXT NOT NULL,ratio INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS echo_versions(id INTEGER PRIMARY KEY AUTOINCREMENT,scope TEXT NOT NULL,stamp REAL,snapshot TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS echo_version_scope ON echo_versions(scope,id);
CREATE TABLE IF NOT EXISTS echo_learning_epoch(scope TEXT PRIMARY KEY, token BLOB NOT NULL);
CREATE TRIGGER IF NOT EXISTS echo_drop_habit_prediction AFTER DELETE ON echo_habits
BEGIN
 INSERT OR REPLACE INTO echo_learning_epoch VALUES('habits',randomblob(16));
END;
CREATE TABLE IF NOT EXISTS echo_settings(key TEXT PRIMARY KEY, value TEXT);
"""


def join_write(db):
    # Nested SQLite context managers commit the caller's transaction on exit.
    return nullcontext() if db.in_transaction else db


def scope_key(scope):
    return sha256(scope.encode("utf8")).hexdigest() if scope else ""


def invalidate_learning(db, scope=None):
    if scope is None:
        db.execute("DELETE FROM echo_learning_epoch")
    db.execute(
        "INSERT OR REPLACE INTO echo_learning_epoch VALUES(?,randomblob(16))",
        (scope_key(scope),),
    )


def invalidate_prediction(db, scope):
    # A vocabulary-only edit must not reset the repeated-name learning threshold.
    db.execute(
        "INSERT OR REPLACE INTO echo_learning_epoch VALUES(?,randomblob(16))",
        ("view:" + scope_key(scope),),
    )


def style_revision(db, scope):
    return tuple(
        db.execute(
            "SELECT scope,token FROM echo_learning_epoch WHERE scope IN ('',?) ORDER BY scope",
            ("style:" + scope_key(scope),),
        )
    )


def invalidate_style(db, scope):
    # A saved expression belongs to exactly one project or contact.
    db.execute(
        "INSERT OR REPLACE INTO echo_learning_epoch VALUES(?,randomblob(16))",
        ("style:" + scope_key(scope),),
    )


def prediction_epoch(db, route, *, habits=False, style=False):
    project = scope_key(route.project)
    contact = scope_key(route.space)
    return tuple(
        db.execute(
            """SELECT scope,token FROM echo_learning_epoch
        WHERE scope IN ('','shared',?,?,?,?,?,?) ORDER BY scope""",
            (
                project,
                contact,
                "view:" + project,
                "view:" + contact,
                "habits" if habits else None,
                "style:" + (contact or project) if style else None,
            ),
        )
    )


def learning_epoch(db, scope):
    if (
        scope.startswith(PREFIX)
        and not db.execute(
            "SELECT 1 FROM echo_people WHERE space=?", (scope,)
        ).fetchone()
    ):
        return None
    return tuple(
        db.execute(
            "SELECT token FROM echo_learning_epoch WHERE scope IN ('',?) ORDER BY scope",
            (scope_key(scope),),
        )
    )


def label(s, size=36):
    if (
        not isinstance(s, str)
        or not 1 <= len(s.strip()) <= size
        or not s.strip().isprintable()
        or s.strip().startswith(PREFIX)
    ):
        raise ValueError(f"请填写 1 到 {size} 个可见字符")
    return s.strip()


@dataclass(frozen=True)
class Route:
    project: str
    space: str = ""
    role: str = ""

    @property
    def target(self):
        return self.space or self.project

    def resolve(self, library, app):
        p = next(iter(library.resolve(app=app)), self.project)
        if p != self.project:
            return Route(p)
        if (
            self.space
            and not library.db.execute(
                "SELECT 1 FROM echo_people WHERE project=? AND space=?", (p, self.space)
            ).fetchone()
        ):
            return Route(p)
        return self


class Directory:
    def __init__(self, mem):
        self.mem = mem
        self.db = mem.db

    def projects(self):
        names = ["试用", *self.mem.lib.projects()]
        if self.db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='personal'"
        ).fetchone():
            names.extend(r[0] for r in self.db.execute("SELECT p FROM personal"))
        return list(dict.fromkeys(p for p in names if not p.startswith(PREFIX)))

    def create(self, p):
        p = label(p)
        if p in self.projects():
            raise ValueError("已有同名项目，请直接切换")
        with self.db:
            self.db.execute("INSERT INTO echo_projects VALUES(?)", (p,))
        return p

    def people(self, p):
        return dict(
            self.db.execute(
                "SELECT name,space FROM echo_people WHERE project=? ORDER BY name", (p,)
            )
        )

    def add(self, p, name):
        name = label(name, 24)
        if name == "未选择" or name in self.people(p):
            raise ValueError("请换一个称呼或直接选择已有对象")
        key = PREFIX + uuid.uuid4().hex
        with join_write(self.db):
            self.db.execute("INSERT OR IGNORE INTO echo_projects VALUES(?)", (p,))
            self.db.execute("INSERT INTO echo_people VALUES(?,?,?)", (p, name, key))
        return key

    def contact_stamp(self, p, space):
        row = self.db.execute(
            "SELECT name FROM echo_people WHERE project=? AND space=?", (p, space)
        ).fetchone()
        if row:
            return row[0], learning_epoch(self.db, space)
        return None

    def remove(self, p, space, *, expected=None):
        with join_write(self.db):
            if not self.db.in_transaction:
                self.db.execute("BEGIN IMMEDIATE")
            if expected is not None and self.contact_stamp(p, space) != expected:
                return False
            if not self.db.execute(
                "DELETE FROM echo_people WHERE project=? AND space=?", (p, space)
            ).rowcount:
                return False
            self._erase_scope(space)
            return True

    def _erase_scope(self, space):
        self.db.execute(
            "DELETE FROM echo_learning_epoch WHERE scope IN (?,?,?)",
            (scope_key(space), "view:" + scope_key(space), "style:" + scope_key(space)),
        )
        for table in ("echo_expression", "echo_versions", "echo_mix"):
            self.db.execute(f"DELETE FROM {table} WHERE scope=?", (space,))
        self.db.execute("DELETE FROM echo_links WHERE space=?", (space,))
        self.db.execute("DELETE FROM echo_habits WHERE scope=?", (space,))
        for table in (
            "events",
            "settings",
            "feedback",
            "docs",
            "terms",
            "shared",
            "apps",
        ):
            self.db.execute("DELETE FROM " + table + " WHERE project=?", (space,))
        if self.db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='personal'"
        ).fetchone():
            self.db.execute("DELETE FROM choices WHERE p=?", (space,))
            self.db.execute("DELETE FROM personal WHERE p=?", (space,))

    def deletion_preview(self, p):
        if p == "试用" or p.startswith(PREFIX) or p not in self.projects():
            raise ValueError("请选择要删除的非默认项目")
        people = tuple(sorted(self.people(p).values()))
        links = self.db.execute(
            "SELECT count(*) FROM echo_links WHERE project=?", (p,)
        ).fetchone()[0]
        copies = self.db.execute(
            "SELECT count(*) FROM echo_transfers WHERE origin=? AND mode='合并'", (p,)
        ).fetchone()[0]
        return p, people, links, copies

    def delete_project(self, p, preview):
        db = self.db
        with join_write(db):
            if not db.in_transaction:
                db.execute("BEGIN IMMEDIATE")
            if self.deletion_preview(p) != preview:
                raise ValueError("项目范围已改变，请重新确认")
            for space in preview[1]:
                self._erase_scope(space)
            self._erase_scope(p)
            invalidate_learning(db, p)
            invalidate_style(db, p)
            db.execute("DELETE FROM echo_people WHERE project=?", (p,))
            db.execute("DELETE FROM echo_links WHERE project=?", (p,))
            db.execute("DELETE FROM echo_settings WHERE key=?", ("layers:" + p,))
            db.execute("DELETE FROM echo_projects WHERE name=?", (p,))
            affected = db.execute(
                "DELETE FROM echo_transfers WHERE target=? OR (origin=? AND mode='继承') RETURNING target",
                (p, p),
            ).fetchall()
            for target in {row[0] for row in affected} - {p}:
                invalidate_prediction(db, target)
            # Independent copies belong to the recipient. Keep undo by batch,
            # without disclosing the deleted source name or linking a recreated project.
            db.execute(
                "UPDATE echo_transfers SET origin=? WHERE origin=? AND mode='合并'",
                ("已删除项目 · " + uuid.uuid4().hex[:12], p),
            )

    def roles(self, p):
        return [
            r[0]
            for r in self.db.execute(
                "SELECT DISTINCT role FROM terms WHERE project=? AND role<>'' ORDER BY role",
                (p,),
            )
        ]

    def config(self):
        return dict(self.db.execute("SELECT key,value FROM echo_settings"))

    def save(self, key, value):
        with join_write(self.db):
            self.db.execute(
                "INSERT OR REPLACE INTO echo_settings VALUES(?,?)", (key, str(value))
            )


def restore_directory(db, data):
    for p in data.get("projects", []):
        db.execute("INSERT OR IGNORE INTO echo_projects VALUES(?)", (label(p, 64),))
    for p, n, k in data.get("people", []):
        if not re.fullmatch(re.escape(PREFIX) + "[a-f0-9]{32}", k):
            raise ValueError("对话对象标识错误")
        row = label(p, 64), label(n, 24), k
        if db.execute(
            "SELECT 1 FROM echo_people WHERE project=? AND name=? AND space=?", row
        ).fetchone():
            continue
        if db.execute(
            "SELECT 1 FROM echo_people WHERE (project=? AND name=?) OR space=?", row
        ).fetchone():
            raise ValueError("备份的对话对象存在同名冲突，已取消合并")
        db.execute("INSERT INTO echo_people VALUES(?,?,?)", row)
