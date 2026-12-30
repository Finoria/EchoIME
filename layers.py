"""Independent recall preferences over existing memory records."""

from dataclasses import dataclass

import transfers
from spaces import PREFIX, invalidate_learning, invalidate_prediction


@dataclass(frozen=True)
class Layers:
    knowledge: bool = True
    contact: bool = True
    style: bool = True

    @classmethod
    def read(cls, db, project):
        row = db.execute(
            "SELECT value FROM echo_settings WHERE key=?", ("layers:" + project,)
        ).fetchone()
        if not row or len(row[0] or "") != 3 or set(row[0]) - set("01"):
            return cls()
        return cls(*(c == "1" for c in row[0]))

    def save(self, db, project, common):
        flags = "".join(
            "1" if x else "0" for x in (self.knowledge, self.contact, self.style)
        )
        with db:
            db.executemany(
                "INSERT OR REPLACE INTO echo_settings VALUES(?,?)",
                [("layers:" + project, flags), ("scene_common", str(int(common)))],
            )


def plan(db, route, kind):
    """Return parameterized filters shared by the count and delete operations."""
    p = route.project
    if not p or p.startswith(PREFIX):
        raise ValueError("请选择项目")
    if kind == "common":
        return [("echo_habits", "1", ())]
    if kind == "style":
        if not route.role:
            raise ValueError("请先选择具体角色")
        return [("terms", "project=? AND role=?", (p, route.role))]
    if kind == "contact":
        if (
            not route.space.startswith(PREFIX)
            or not db.execute(
                "SELECT 1 FROM echo_people WHERE project=? AND space=?",
                (p, route.space),
            ).fetchone()
        ):
            raise ValueError("请选择当前项目的对话对象")
        p = route.space
    elif kind != "knowledge":
        raise ValueError("未知的记忆分类")
    rows = [("events", "project=?", (p,)), ("terms", "project=? AND role=''", (p,))]
    if kind == "knowledge":
        rows.append(("echo_transfers", "target=?", (p,)))
    return rows


def count(db, route, kind):
    return sum(
        db.execute(f"SELECT count(*) FROM {table} WHERE {where}", args).fetchone()[0]
        for table, where, args in plan(db, route, kind)
    )


def clear(db, route, kind):
    with db:
        for table, where, args in plan(db, route, kind):
            db.execute(f"DELETE FROM {table} WHERE {where}", args)
        if kind == "common":
            return
        transfers.tidy(db)
        scope = route.space if kind == "contact" else route.project
        if kind == "style":
            invalidate_prediction(db, scope)
        else:
            invalidate_learning(db, scope)
            db.execute("DELETE FROM settings WHERE project=?", (scope,))
        db.execute(
            """DELETE FROM shared WHERE project=? AND NOT EXISTS
          (SELECT 1 FROM events e WHERE e.project=shared.project AND e.py=shared.py AND e.word=shared.word)
          AND NOT EXISTS (SELECT 1 FROM terms t WHERE t.project=shared.project
          AND t.py=shared.py AND t.word=shared.word)""",
            (scope,),
        )
