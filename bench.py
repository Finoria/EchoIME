"""Local smoke benchmark, built-in test text only. No personal DB access."""

import ctypes as c
from statistics import median
from time import perf_counter as clock
from time import process_time

from cassotis import Dictionary, Model
from memory import Memory
from predict import rank, segment


def resident():
    class Stats(c.Structure):
        _fields_ = [
            ("cb", c.c_ulong),
            ("faults", c.c_ulong),
            ("peak", c.c_size_t),
            ("current", c.c_size_t),
        ] + [(f"n{i}", c.c_size_t) for i in range(6)]

    buf = Stats()
    buf.cb = c.sizeof(buf)
    if not c.windll.psapi.GetProcessMemoryInfo(c.c_void_p(-1), c.byref(buf), buf.cb):
        raise OSError("无法读取进程工作集")
    return round(buf.current / 1048576, 1)


if __name__ == "__main__":
    t = clock()
    d = Dictionary()
    m = Model()
    print("model load ms", round(1000 * (clock() - t)))
    db = Memory()
    queries = [
        ("这件事没有任何", "yiyi"),
        ("他对这个方案提出了", "yiyi"),
        ("我觉得这个角色的", "dongzuo"),
        ("请大家按顺序", "yiyi"),
    ]
    ms = []
    t0 = clock()
    cpu = process_time()
    for index, (ctx, key) in enumerate(queries * 8):
        a = clock()
        words = d.lookup(key)
        personal = {i.word: i.score for i in db.items("test", key)}
        b = clock()
        order = rank(words, personal, m.score(ctx, words))
        w = order[0]
        t = clock()
        parts = segment(w, *m.predict(ctx, w))
        end = clock()
        ms.append(tuple(1000 * x for x in (b - a, t - b, end - t, end - a)))
        if index < 4:
            print(ctx, " | ".join(parts))
    print(
        "logical core equivalents, active:",
        round((process_time() - cpu) / (clock() - t0), 2),
    )
    print("resident MiB", resident())
    for title, samples in zip(["lookup", "rank", "continue", "all"], zip(*ms)):
        print(
            title,
            "median / p95 ms",
            round(median(samples), 2),
            round(sorted(samples)[30], 2),
        )
    db.close()
    d.close()
    m.close()
