"""Compare the opt-in technical ranking with and without Latin tool cues."""

import os
from statistics import median
from time import perf_counter
from unittest.mock import patch

from lab.build_solo import DATA
from lab.solo_domain import vocabulary


def groups(folder):
    def read(name):
        return [
            line.split()
            for line in (folder / (name + ".txt")).read_text("utf8").splitlines()
        ]

    pairs = read("pairs38")
    yield "tech", [(c, t, k) for k, c, t, d, u in pairs]
    yield "daily", [(d, u, k) for k, c, t, d, u in pairs]
    yield "mixed", read("mixed38")
    for name in ("fresh38", "verify38", "blind38", "final38"):
        rows = read(name)
        half = len(rows) // 2
        assert [r[2] for r in rows[:half]] == [r[2] for r in rows[half:]]
        yield name + "-tech", rows[:half]
        yield name + "-daily", rows[half:]


def compare(engine, label, rows):
    positions = [[], []]
    times = [[], []]
    for i, (before, target, key) in enumerate(rows):
        top = ["", ""]
        for mode in (i % 2, 1 - i % 2):
            with patch("lab.solo.vocabulary", vocabulary if mode else legacy):
                start = perf_counter()
                words, _ = engine.lookup(key, before, all_pages=True)
                times[mode].append((perf_counter() - start) * 1000)
            positions[mode].append(words.index(target) + 1 if target in words else 999)
            top[mode] = words[0]
        if top[0] != top[1]:
            print(before, key, target, *top)
    stats = [[sum(x <= k for x in p) for k in (1, 6)] for p in positions]
    print(
        label,
        len(rows),
        stats,
        [round(median(t), 2) for t in times],
    )
    return stats


def legacy(before, *, tools=False):
    return vocabulary(before)


if __name__ == "__main__":
    os.environ["ProgramW6432"] = str(DATA / "empty-program-files")
    from lab.solo import BASE, HERE, Solo

    assert BASE is None
    engine = Solo()
    engine.technical = True
    try:
        import sys

        totals = {"tech": [0] * 5, "daily": [0] * 5}
        for label, rows in groups(HERE):
            old, new = compare(engine, label, rows)
            bucket = totals["tech" if label.endswith("tech") else "daily"]
            for i, count in enumerate([len(rows), *old, *new]):
                bucket[i] += count
        print("count, old top1/6, new top1/6", totals)
        if "--history" in sys.argv:
            from lab.solo_left import datasets

            compare(
                engine,
                "history",
                [
                    (l, t, k)
                    for group in datasets(HERE).values()
                    for l, t, k, _ in group
                ],
            )
    finally:
        engine.close()
