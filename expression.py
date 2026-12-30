"""Local, closed-vocabulary expression statistics for a single explicit scope."""

import json
import re
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from statistics import median_low

from completion import PARTICLES
from history_import import read_own
from layers import Layers
from spaces import invalidate_style, join_write

STARTS = tuple(
    sorted(
        (
            "我觉得",
            "我感觉",
            "我的意思是",
            "我想问一下",
            "我想",
            "能不能",
            "能否",
            "你觉得",
            "你能不能",
            "你可以",
            "你先",
            "请帮我",
            "请先",
            "麻烦你",
            "帮我",
            "先不要",
            "要不然",
            "要不",
            "如果可以",
            "或许可以",
            "还有一点",
            "另外",
            "然后",
            "所以",
            "但是",
            "其实",
            "比如说",
            "好的",
            "欧克",
            "可以",
            "没问题",
            "非常好",
            "非常感谢",
            "谢谢你",
            "辛苦了",
            "明白了",
            "知道了",
            "继续",
            "开始",
        ),
        key=len,
        reverse=True,
    )
)
STEMS = (
    "好",
    "行",
    "是",
    "可以",
    "知道",
    "明白",
    "继续",
    "开始",
    "这样",
    "行不行",
    "对",
    "谢谢",
    "收到",
    "没问题",
    "辛苦",
    "好的",
)
MARKS = "！？。!?~～…."
ENDINGS = tuple(stem + ch for stem in STEMS for ch in PARTICLES)
OPTIONS = ("句式", "语气", "标点", "长度")
BOUNDARY = re.compile(r"[。！？!?\n；;]")


@dataclass(frozen=True)
class Expression:
    lines: int
    length: int
    starts: dict
    particles: dict
    endings: dict
    marks: dict
    pairs: dict
    options: tuple = OPTIONS

    def mode(self, chosen):
        if (
            "长度" in self.options
            and chosen == "均衡"
            and self.lines >= 5
            and self.length <= 8
        ):
            return "精简"
        return chosen

    def tail(self, before, word):
        # Suggest only a continuation. Never rewrite the text before the caret.
        line = BOUNDARY.split(before[-64:])[-1].lstrip()
        prefix = line + word
        if not word or len(prefix) > 10 or len(line) >= 64:
            return ""
        choices = {}
        if "句式" in self.options:
            choices.update(self.starts)
        if "语气" in self.options:
            choices.update(self.endings)
        if "标点" in self.options:
            for pair, n in self.pairs.items():
                if (
                    (pair[:-1] == prefix or pair[:-1] in choices)
                    and n >= 2
                    and n * 2 > choices.get(pair[:-1], 0)
                ):
                    choices.pop(pair[:-1], None)
                    choices[pair] = n
        matches = [
            (n, len(k), k)
            for k, n in choices.items()
            if n >= 2 and k.startswith(prefix) and k != prefix
        ]
        if not matches:
            return ""
        phrase = max(matches)[-1]
        return phrase[len(prefix) :]


def analyze(paths, me=None):
    if not 1 <= len(paths) <= 100:
        raise ValueError("一次请选择 1 至 100 份导出文件")
    budget = [0]
    return summarize(
        read_own(path, me, budget)[0] for path in dict.fromkeys(map(Path, paths))
    )


def summarize(texts):
    seen = set()
    sizes = []
    starts, particles, endings, marks, pairs = (Counter() for _ in range(5))
    for text in texts:
        digest = sha256(text.encode()).digest()
        if digest in seen:
            continue
        seen.add(digest)
        for raw in text.splitlines():
            line = raw.strip()
            if not re.search("[一-鿿]", line) or line.startswith(
                ("引用", "转发", "回复 ", "[转发", "「", "“", ">")
            ):
                continue
            body = line.rstrip(MARKS).rstrip()
            sizes.append(len(body))
            start = next((s for s in STARTS if body.startswith(s)), "")
            if start:
                starts[start] += 1
            if body[-1] in PARTICLES:
                particles[body[-1]] += 1
            if body in ENDINGS:
                endings[body] += 1
            if line[-1] in MARKS:
                marks[line[-1]] += 1
                if body in STARTS or body in ENDINGS or body in STEMS:
                    pairs[body + line[-1]] += 1
    if len(sizes) < 3:
        raise ValueError("至少需要 3 行可用的本人中文表达")
    return Expression(
        len(sizes),
        median_low(sizes),
        *(dict(c.most_common(12)) for c in (starts, particles, endings, marks, pairs)),
    )


def save(db, scope, profile):
    if not profile.options or not set(profile.options) <= set(OPTIONS):
        raise ValueError("请至少选择一项偏好")
    import voice

    voice.install(db, scope, (voice.encode(profile), 1, None, None, None))


def load(db, scope, *, include_disabled=False):
    row = db.execute(
        "SELECT profile,enabled FROM echo_expression WHERE scope=?", (scope,)
    ).fetchone()
    if not row or (not row[1] and not include_disabled):
        return None
    values = json.loads(row[0])
    values["options"] = tuple(values["options"])
    return Expression(**values)


def active(db, route):
    if route.space and not Layers.read(db, route.project).contact:
        return None
    if (
        route.space
        and not db.execute(
            "SELECT 1 FROM echo_people WHERE project=? AND space=?",
            (route.project, route.space),
        ).fetchone()
    ):
        return None
    return load(db, route.target)


def toggle(db, scope, enabled):
    with join_write(db):
        if db.execute(
            "UPDATE echo_expression SET enabled=? WHERE scope=? AND enabled<>?",
            (int(enabled), scope, int(enabled)),
        ).rowcount:
            invalidate_style(db, scope)


def erase(db, scope):
    with join_write(db):
        if db.execute("DELETE FROM echo_expression WHERE scope=?", (scope,)).rowcount:
            invalidate_style(db, scope)
        for table in ("echo_versions", "echo_mix"):
            db.execute(f"DELETE FROM {table} WHERE scope=?", (scope,))
