"""Explicit per-scope snapshots. No training database or input text is serialized."""

import ctypes as c
import json
import math
import re
from ctypes import wintypes as w

from adapt import dumps
from spaces import join_write


class Blob(c.Structure):
    _fields_ = [("size", w.DWORD), ("data", c.c_void_p)]


def protect(data, *, opening=False):
    if not isinstance(data, bytes) or not 0 < len(data) <= 16 * 1024 * 1024:
        raise ValueError("模型大小无效。")
    raw = c.create_string_buffer(data)
    source = Blob(len(data), c.addressof(raw))
    output = Blob()
    try:
        api = c.WinDLL("crypt32")
        call = api.CryptUnprotectData if opening else api.CryptProtectData
        call.argtypes = [
            c.POINTER(Blob),
            c.c_void_p,
            c.c_void_p,
            c.c_void_p,
            c.c_void_p,
            w.DWORD,
            c.POINTER(Blob),
        ]
        call.restype = w.BOOL
        free = c.WinDLL("kernel32").LocalFree
        free.argtypes = [c.c_void_p]
        free.restype = c.c_void_p
        # CRYPTPROTECT_UI_FORBIDDEN, current user, no machine-wide flag.
        if not call(c.byref(source), None, None, None, None, 1, c.byref(output)):
            raise ValueError("无法保护或读取模型，请检查 Windows 账户和文件完整性。")
        try:
            return c.string_at(output.data, output.size)
        finally:
            c.memset(output.data, 0, output.size)
            free(output.data)
    except OSError as error:
        raise ValueError("Windows 数据保护不可用。") from error


def local(db):
    return bool(db.execute("PRAGMA database_list").fetchone()[2])


def exists(db, scope):
    return bool(
        local(db)
        and db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='solo_models'"
        ).fetchone()
        and db.execute("SELECT 1 FROM solo_models WHERE scope=?", (scope,)).fetchone()
    )


def forget(db, scope):
    if exists(db, scope):
        with join_write(db):
            db.execute("DELETE FROM solo_models WHERE scope=?", (scope,))


def restore(db, scope):
    if not exists(db, scope):
        raise ValueError("当前范围没有已保存的模型。")
    blob = db.execute(
        "SELECT payload FROM solo_models WHERE scope=?", (scope,)
    ).fetchone()[0]
    data = json.loads(protect(blob, opening=True))
    if (
        not isinstance(data, dict)
        or data.get("version") != 1
        or data.get("scope") != scope
    ):
        raise ValueError("模型版本或记忆范围不匹配。")
    salt = data.get("salt")
    weights = data.get("weights")
    if (
        not isinstance(salt, str)
        or not re.fullmatch("[0-9a-f]{32}", salt)
        or not isinstance(weights, dict)
        or not weights
        or any(
            not re.fullmatch("[0-9a-f]{24}", k)
            or type(v) not in (int, float)
            or not math.isfinite(v)
            or abs(v) > 1.1
            for k, v in weights.items()
        )
    ):
        raise ValueError("模型内容无效。")
    return bytes.fromhex(salt), weights


def transfer(learn, scope, *, save, check_training=None):
    db = learn.memory.db
    if not local(db) or not learn.enabled:
        raise ValueError("请使用本地词库并开启本次个人排序训练。")
    if learn.worker is not None:
        raise ValueError("正在评估模型，请稍后重试。")
    live = learn.store.db
    if live.in_transaction or db.in_transaction:
        raise ValueError("词库正在更新，请稍后重试。")
    if save:
        salt, weights = learn.store.project(scope)
        if not weights:
            raise ValueError("尚无可保存的模型。至少需 32 条有效样本并通过评估。")
        blob = protect(
            dumps(
                {"version": 1, "scope": scope, "salt": salt.hex(), "weights": weights}
            ).encode()
        )
    else:
        salt, weights = restore(db, scope)

    # The worker is idle and the broker is the sole owner of this connection.
    # Keep the old samples and rollback model recoverable until the replacement
    # is ready and any requested disk write has committed.
    # Windows account protection and database locks can outlast the consent
    # captured by the confirmation dialog. Recheck before each commit point.
    if check_training:
        check_training()
    with live:
        live.execute("BEGIN IMMEDIATE")
        learn.store.clear(scope)
        live.execute(
            "INSERT INTO personal(p,salt,current,rev) VALUES(?,?,?,1)",
            (scope, salt, dumps(weights)),
        )
        if check_training:
            check_training()
        if save:
            with db:
                db.execute("BEGIN IMMEDIATE")
                if check_training:
                    check_training()
                db.execute(
                    "CREATE TABLE IF NOT EXISTS solo_models(scope TEXT PRIMARY KEY,payload BLOB NOT NULL)"
                )
                db.execute(
                    "INSERT OR REPLACE INTO solo_models VALUES(?,?)", (scope, blob)
                )
                if check_training:
                    check_training()

    learn.abort.set()
    learn.finished = None
    learn.requests.clear()
    learn.next_check = 0
