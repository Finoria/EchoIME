"""Deterministic synthetic replay against Cassotis scores. No private inputs."""

import math
import random
import statistics
import time
from collections import Counter
from threading import Event

from adapt import Store, dumps, evaluate, hits
from budget import Throttle
from cassotis import Dictionary, Model
from memory import Memory

# Multi-meaning subjects and in-house wording preferences. Different sentence
# openings in the test block, never used in updates or acceptance decisions.
PAIRS = [
    ("yiyi", "说明", "意义", "提出", "异议"),
    ("gongshi", "重新", "公式", "申请", "公示"),
    ("jilu", "检查", "记录", "世界", "纪录"),
    ("shishi", "想再", "试试", "保持", "实时"),
    ("shijian", "约个", "时间", "突发", "事件"),
    ("shijie", "这个", "世界", "请问", "师姐"),
    ("shili", "举个", "事例", "创建", "实例"),
    ("lianxi", "保持", "联系", "反复", "练习"),
    ("shiyan", "现场", "试验", "物理", "实验"),
    ("youhua", "需要", "优化", "欣赏", "油画"),
    ("shixian", "要先", "实现", "移开", "视线"),
    ("shouji", "打开", "手机", "主动", "收集"),
]


def main():
    dictionary = Dictionary()
    lm = Model()
    clock = [1.0]
    mem = Memory(clock=lambda: clock[0])
    s = Store(mem.db, mem.clock)
    rnd = random.Random(611)
    cases = []
    for py, ca, wa, cb, wb in PAIRS:
        words = dictionary.lookup(py)
        for context, w in [(ca, wa), (cb, wb)]:
            assert w in words
            cases.append((py, context, w, words))

    def feed(project, cycles, prefixes, ambiguous=False):
        cached = {}
        for i in range(cycles):
            items = list(cases)
            rnd.shuffle(items)
            for py, ctx, w, words in items:
                before = (
                    prefixes[i % len(prefixes)]
                    + (
                        "甲组"
                        if ctx == next(x[1] for x in PAIRS if x[0] == py)
                        else "乙组"
                    )
                    if ambiguous
                    else prefixes[i % len(prefixes)] + ctx
                )
                if (py, before) not in cached:
                    cached[py, before] = lm.score(before, words)
                clock[0] += 1
                s.record(project, py, before, words, {}, cached[py, before], w)

    try:
        for label, amb in (("日常语境", False), ("分组用词", True)):
            feed(label, 6, ["今天", "现在", "这里"], amb)
            snap = s.snapshot(label)
            old, first = evaluate(snap.rows, {})
            s.publish(snap, old, first)
            feed(label, 6, ["我们", "这是", "记得"], amb)
            snap = s.snapshot(label)
            start = time.perf_counter()

            budget = Throttle(lambda: "", Event())
            candidate, report = evaluate(snap.rows, snap.old, budget)
            budget()
            wall = time.perf_counter() - start
            active = budget.work
            s.publish(snap, candidate, report)
            deployed = s.project(label)[1]
            print(label, "内部验证", report, "旧版上线", first["promote"])
            print(
                "参数",
                len(candidate),
                "序列化字节",
                len(dumps(candidate)),
                "训练活动 ms / 实际 ms",
                round(active * 1000, 2),
                round(wall * 1000, 2),
            )
            # Independent outer test set. Never used for release selection.
            # Encode the test rows with the same project salt, AFTER freezing all variants.
            feed(label, 1, ["下午"], amb)
            feed(label, 1, ["大家一起"], amb)
            outer = s.snapshot(label).rows[-48:]
            counts = Counter(r[y][0] for r, y in snap.rows)
            freq = sum(
                max(range(len(r)), key=lambda i: r[i][3] + math.log1p(counts[r[i][0]]))
                == y
                for r, y in outer
            )
            print(
                "独立集 48 条，统计/原版/上一轮/候选/上线",
                freq,
                *(hits(outer, m) for m in ({}, snap.old, candidate, deployed)),
            )
            times = []
            for _ in range(30):
                for py, ctx, w, words in cases:
                    start = time.perf_counter_ns()
                    s.apply(label, py, ctx, words, {})
                    times.append((time.perf_counter_ns() - start) / 1e6)
            print(
                "上线加权耗时 ms 中位/P95",
                round(statistics.median(times), 4),
                round(sorted(times)[int(0.95 * len(times))], 4),
            )
    finally:
        lm.close()
        dictionary.close()
        mem.close()


if __name__ == "__main__":
    main()
