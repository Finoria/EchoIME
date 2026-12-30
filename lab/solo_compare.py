"""Paired before/after scoring, each mode in a separate process."""

import json
import math
import os
import subprocess
import sys
from pathlib import Path
from statistics import median
from time import perf_counter

from lab.build_solo import DATA


def trial(mode):
    os.environ["ProgramW6432"] = str(DATA / "empty-program-files")
    from lab.solo import BASE, Solo

    assert BASE is None
    s = Solo()
    try:
        s.lookup("shi", "这件", baseline=mode == "old")
        sets = {}
        for filename in ("fresh.txt", "holdout.txt"):
            rows = []
            for line in (
                Path(__file__)
                .with_name(filename)
                .read_text(encoding="utf8")
                .splitlines()
            ):
                _, ctx, word, *keys = line.split()
                right = keys.pop() if filename == "fresh.txt" else ""
                assert len(keys) == 3
                for key in keys:
                    start = perf_counter()
                    words, _ = s.lookup(
                        key,
                        ctx,
                        right if mode == "both" else "",
                        baseline=mode == "old",
                    )
                    ms = (perf_counter() - start) * 1000
                    rows.append((words.index(word) + 1 if word in words else 99, ms))
            sets[filename] = rows
        print(json.dumps(sets))
    finally:
        s.close()


if __name__ == "__main__":
    if len(sys.argv) > 1:
        trial(sys.argv[1])
    else:
        for mode in ("old", "left", "both"):
            result = json.loads(
                subprocess.check_output(
                    [sys.executable, "-X", "utf8", "-m", "lab.solo_compare", mode],
                    text=True,
                )
            )
            for name, rows in result.items():
                if name == "holdout.txt" and mode == "both":
                    continue
                if mode == "old":
                    if name == "fresh.txt":
                        fresh = rows
                    else:
                        old = rows
                prev = fresh if name == "fresh.txt" else old
                times = sorted(t for _, t in rows)
                print(
                    name,
                    mode,
                    "top1/6/18",
                    *[sum(r <= n for r, _ in rows) for n in (1, 6, 18)],
                    "full/initial/mixed",
                    *[sum(r == 1 for r, _ in rows[k::3]) for k in range(3)],
                    "wins/losses",
                    sum(
                        a > 1 and b == 1
                        for (a, _), (b, _) in zip(prev, rows, strict=True)
                    ),
                    sum(
                        a == 1 and b > 1
                        for (a, _), (b, _) in zip(prev, rows, strict=True)
                    ),
                    "median/P95",
                    round(median(times), 2),
                    round(times[math.ceil(0.95 * len(times)) - 1], 2),
                )
