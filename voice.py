"""Portable vocabulary-bounded style profiles. No scope identifiers in packages."""

import json
import stat
import time
from dataclasses import asdict
from pathlib import Path

import expression as ex
from extract import linked
from spaces import invalidate_style, join_write

FORMAT = "echo-expression-v1"
FIELDS = {
    "starts": set(ex.STARTS),
    "particles": set(ex.PARTICLES),
    "endings": set(ex.ENDINGS),
    "marks": set(ex.MARKS),
    "pairs": {
        word + mark
        for word in (*ex.STARTS, *ex.STEMS, *ex.ENDINGS)
        for mark in ex.MARKS
    },
}
SWITCH = {
    "starts": "句式",
    "particles": "语气",
    "endings": "语气",
    "marks": "标点",
    "pairs": "标点",
}
PRESETS = {
    "轻快同伴": ("好呀！", "收到啦！", "继续吧！", "我觉得可以", "你觉得呢"),
    "沉稳助手": (
        "好的。",
        "收到。",
        "我认为我们可以先整理现有信息。",
        "我觉得需要再确认一下细节。",
        "请先列出需要核对的内容。",
    ),
    "好奇搭档": (
        "好啊～",
        "你觉得怎么样？",
        "我想问一下具体是哪部分？",
        "能不能再试一次？",
        "这样吗？",
    ),
}


def preset(name):
    return ex.summarize(["\n".join(PRESETS[name] * 3)])


def valid(data):
    if not isinstance(data, dict) or set(data) != {
        "lines",
        "length",
        "options",
        *FIELDS,
    }:
        raise ValueError("风格字段不符合规范")
    n = data["lines"]
    if (
        type(n) is not int
        or not 3 <= n <= 100_000_000
        or type(data["length"]) is not int
        or not 1 <= data["length"] <= 8192
    ):
        raise ValueError("行数或长度无效")
    flags = data["options"]
    if (
        not isinstance(flags, (list, tuple))
        or not flags
        or not all(x in ex.OPTIONS for x in flags)
        or len(set(flags)) != len(flags)
    ):
        raise ValueError("开关无效")
    for key, allowed in FIELDS.items():
        values = data[key]
        if (
            not isinstance(values, dict)
            or len(values) > 12
            or any(
                k not in allowed or type(v) is not int or not 1 <= v <= n
                for k, v in values.items()
            )
            or sum(values.values()) > n
        ):
            raise ValueError("包含不允许的表达或统计")
    return ex.Expression(**{**data, "options": tuple(flags)})


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("存在重复字段")
    return result


def read(path):
    path = Path(path)
    if linked(path) or not stat.S_ISREG(path.stat().st_mode):
        raise ValueError("请选本地文件")
    with path.open("rb") as f:
        raw = f.read(32769)
    if len(raw) > 32768:
        raise ValueError("风格包不能超过 32 KiB")
    obj = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique)
    if (
        not isinstance(obj, dict)
        or set(obj) != {"format", "profile"}
        or obj["format"] != FORMAT
    ):
        raise ValueError("无法识别风格包版本")
    return valid(obj["profile"])


def write(path, profile):
    data = asdict(valid(asdict(profile)))
    with Path(path).open("x", encoding="utf8") as f:
        json.dump({"format": FORMAT, "profile": data}, f, ensure_ascii=False, indent=2)


def blend(base, role, percent):
    if type(percent) is not int or not 0 <= percent <= 100:
        raise ValueError("比例超出范围")
    if percent == 100:
        return role
    if not base:
        raise ValueError("混合前请先保存个人风格")
    if percent == 0:
        return base
    # Equalize sample sizes. Ignore one-off observations before scaling.
    profiles = ((base, 100 - percent), (role, percent))
    stats = {}
    for field, flag in SWITCH.items():
        weights = {}
        for p, share in profiles:
            if flag not in p.options:
                continue
            for k, n in getattr(p, field).items():
                if n >= 2:
                    weights[k] = weights.get(k, 0) + n * share * 100 // p.lines
        stats[field] = dict(
            sorted(((k, n) for k, n in weights.items() if n), key=lambda x: -x[1])[:12]
        )
    lengths = [(p.length, w) for p, w in profiles if "长度" in p.options]
    length = (
        round(sum(n * w for n, w in lengths) / sum(w for _, w in lengths))
        if lengths
        else 1
    )
    options = tuple(k for k in ex.OPTIONS if k in base.options or k in role.options)
    return ex.Expression(10000, length, **stats, options=options)


def encode(p):
    return json.dumps(asdict(p), ensure_ascii=False) if p else None


def state(db, scope):
    return db.execute(
        """SELECT profile,enabled,base,voice,ratio FROM echo_expression
      LEFT JOIN echo_mix USING(scope) WHERE scope=?""",
        (scope,),
    ).fetchone()


def components(db, scope):
    row = state(db, scope)
    if not row:
        return None, None, 100
    profile, _, base, voice, ratio = row
    if voice:
        return (
            valid(json.loads(base)) if base else None,
            valid(json.loads(voice)),
            ratio,
        )
    return valid(json.loads(profile)), None, 0


def install(db, scope, row):
    with join_write(db):
        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")
        old = state(db, scope)
        if old == row:
            return
        if old:
            db.execute(
                "INSERT INTO echo_versions(scope,stamp,snapshot) VALUES(?,?,?)",
                (scope, time.time(), json.dumps(old)),
            )
            db.execute(
                """DELETE FROM echo_versions WHERE scope=? AND id NOT IN
                (SELECT id FROM echo_versions WHERE scope=? ORDER BY id DESC LIMIT 10)""",
                (scope, scope),
            )
        db.execute(
            "INSERT OR REPLACE INTO echo_expression VALUES(?,?,?)", (scope, *row[:2])
        )
        invalidate_style(db, scope)
        db.execute("DELETE FROM echo_mix WHERE scope=?", (scope,))
        if row[3]:
            db.execute("INSERT INTO echo_mix VALUES(?,?,?,?)", (scope, *row[2:]))


def apply(db, scope, role, percent):
    base, _, _ = components(db, scope)
    profile = blend(base, role, percent)
    install(
        db,
        scope,
        (
            encode(profile),
            1,
            encode(base) if percent else None,
            encode(role) if percent else None,
            percent or None,
        ),
    )


def versions(db, scope):
    return db.execute(
        "SELECT id,stamp,snapshot FROM echo_versions WHERE scope=? ORDER BY id DESC",
        (scope,),
    ).fetchall()


def restore(db, scope, version):
    row = db.execute(
        "SELECT snapshot FROM echo_versions WHERE id=? AND scope=?", (version, scope)
    ).fetchone()
    if not row:
        raise ValueError("该版本已失效")
    install(db, scope, tuple(json.loads(row[0])))
