"""Paired tests for the optional Solo technical vocabulary."""

import os
from collections import defaultdict
from pathlib import Path

from lab.build_solo import DATA


def evaluate(s):
    totals = defaultdict(list)
    for name in ("cases", "holdout", "fresh", "round6", "round7", "round8"):
        for row in (
            Path(__file__).with_name(name + ".txt").read_text("utf8").splitlines()
        ):
            tag, ctx, word, *keys = row.split()
            for k in keys[:3]:
                result = []
                for enabled in (False, True):
                    s.technical = enabled
                    candidates, _ = s.lookup(k, ctx)
                    result.append(
                        candidates.index(word) + 1 if word in candidates else 99
                    )
                totals[name].append(result)
                if name == "round8":
                    totals[tag].append(result)
                if result[0] == 1 and result[1] != 1:
                    print("lost", ctx, k, word, candidates[:3])
    for tag, rows in totals.items():
        print(
            tag,
            len(rows),
            "top1/6 off vs on",
            [[sum(x[i] <= n for x in rows) for n in (1, 6)] for i in (0, 1)],
        )


if __name__ == "__main__":
    os.environ["ProgramW6432"] = str(DATA / "empty-program-files")
    from lab.solo import BASE, Solo

    assert BASE is None
    s = Solo()
    try:
        evaluate(s)
    finally:
        s.close()
