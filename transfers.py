"""Explicit one-hop project vocabulary transfers. Never copy context or weights."""

import math
import re
import uuid

from recall import matches
from spaces import PREFIX, Directory, invalidate_prediction


def available(mem, source):
    if source.startswith(PREFIX) or source not in Directory(mem).projects():
        raise ValueError("请选择已有项目")
    rows = {(x.py, x.word): "项目词条" for x in mem.items(source)}
    for py, w in mem.db.execute(
        "SELECT DISTINCT py,word FROM terms WHERE project=? AND role='' AND kind<>'口癖'",
        (source,),
    ):
        rows.setdefault((py, w), "文档")
    return rows


def apply(mem, source, target, mode, selection):
    if (
        mode not in ("继承", "合并")
        or source == target
        or target not in Directory(mem).projects()
    ):
        raise ValueError("请指定两个不同的项目和有效操作")
    keys = list(dict.fromkeys(selection))
    if not 1 <= len(keys) <= 500:
        raise ValueError("每次请选择 1 到 500 个词")
    db = mem.db
    batch = uuid.uuid4().hex
    with db:
        db.execute("BEGIN IMMEDIATE")
        # Recheck the exact selection in the same write transaction as the insert.
        if source.startswith(PREFIX) or source not in Directory(mem).projects():
            raise ValueError("来源项目不存在")
        for py, w in keys:
            if (
                not isinstance(py, str)
                or not py
                or not isinstance(w, str)
                or not w
                or not eligible(mem, source, py, w)
            ):
                raise ValueError("来源词已变化，请刷新后重新选择")
            db.execute(
                """INSERT OR IGNORE INTO echo_transfers
                VALUES(?,?,?,?,?,?,?)""",
                (batch, source, target, mode, py, w, mem.clock()),
            )
        n = db.execute(
            "SELECT count(*) FROM echo_transfers WHERE batch=?", (batch,)
        ).fetchone()[0]
        if n:
            db.execute("INSERT OR IGNORE INTO echo_projects VALUES(?)", (target,))
    return batch, n


def eligible(mem, p, py, w):
    return bool(
        mem.db.execute(
            """SELECT 1 FROM terms WHERE project=? AND py=? AND word=?
        AND role='' AND kind<>'口癖' LIMIT 1""",
            (p, py, w),
        ).fetchone()
        or mem._live(p, py, w)
    )


def batches(db, target):
    return db.execute(
        """SELECT batch,origin,mode,count(*),max(stamp) FROM echo_transfers
        WHERE target=? GROUP BY batch ORDER BY max(stamp) DESC""",
        (target,),
    ).fetchall()


def undo(db, target, batch):
    with db:
        count = db.execute(
            "DELETE FROM echo_transfers WHERE target=? AND batch=?", (target, batch)
        ).rowcount
        if count:
            invalidate_prediction(db, target)
        return count


def tidy(db):
    affected = db.execute("""DELETE FROM echo_transfers WHERE mode='继承'
        AND NOT EXISTS (SELECT 1 FROM terms WHERE project=origin AND py=echo_transfers.py
        AND word=echo_transfers.word AND role='' AND kind<>'口癖')
        AND NOT EXISTS (SELECT 1 FROM events WHERE project=origin AND py=echo_transfers.py AND word=echo_transfers.word)
        RETURNING target""").fetchall()
    for target in {row[0] for row in affected}:
        invalidate_prediction(db, target)


def lookup(mem, dictionary, target, key, typed, *, origins=None):
    if target.startswith(PREFIX):
        return {}
    decoder = getattr(dictionary, "decoder", None)
    sql = """SELECT origin,mode,py,word FROM echo_transfers WHERE target=? AND py=?"""
    args = [target, key]
    if decoder and 2 <= len(key) <= 80:
        sql += """ UNION ALL SELECT origin,mode,py,word FROM echo_transfers
            WHERE target=? AND py GLOB ? AND length(py)>? AND length(word) BETWEEN 2 AND ?"""
        args.extend([target, key[0] + "*", len(key), len(key)])
    rows = mem.db.execute(sql, args).fetchall()
    found = {}
    with mem.db:
        for source, mode, py, w in rows:
            if source.startswith(PREFIX) or source == target:
                continue
            if py != key and not matches(w, py, typed, decoder.readings):
                continue
            if mode == "继承" and not eligible(mem, source, py, w):
                continue
            if origins is not None and w not in found:
                origins[w] = mode
            found.setdefault(w, py)
            if len(found) >= 8:
                break
    return found


def restore(db, rows):
    batches_seen = {}
    for batch, source, target, mode, py, w, stamp in rows:
        if (
            not re.fullmatch("[0-9a-f]{32}", batch)
            or not all(
                isinstance(p, str)
                and 1 <= len(p) <= 64
                and p.isprintable()
                and not p.startswith(PREFIX)
                for p in (source, target)
            )
            or source == target
            or mode not in ("继承", "合并")
            or not re.fullmatch("[a-z]{1,96}", py)
            or not isinstance(w, str)
            or not w.isprintable()
            or not 1 <= len(w) <= 64
            or not isinstance(stamp, (int, float))
            or not math.isfinite(stamp)
            or not 0 <= stamp <= 32503680000
            or batches_seen.setdefault(batch, (source, target, mode))
            != (source, target, mode)
        ):
            raise ValueError("项目间选词备份无效")
        db.execute(
            "INSERT INTO echo_transfers VALUES(?,?,?,?,?,?,?)",
            (batch, source, target, mode, py, w, stamp),
        )
