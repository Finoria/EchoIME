"""Compare candidate coverage with identical queries, no learning or live input."""

import os
from pathlib import Path

from lab.build_solo import DATA


def evaluate(engine):
    for name in ("cases", "holdout", "fresh", "round6", "round7"):
        ranks = []
        for line in (
            Path(__file__).with_name(name + ".txt").read_text("utf8").splitlines()
        ):
            _, ctx, target, *keys = line.split()
            for key in keys[:3]:
                trials = []
                for enabled in (False, True):
                    engine.wide = enabled
                    trials.append(engine.lookup(key, ctx, all_pages=True)[0])
                old, new = trials
                if new[0:1] != old[0:1] or not set(old).issubset(new):
                    raise AssertionError((ctx, key))
                ranks.append(
                    [
                        words.index(target) + 1 if target in words else 9999
                        for words in trials
                    ]
                )
                if ranks[-1][0] > 18 and ranks[-1][1] < ranks[-1][0]:
                    filtered = [
                        w for w in new if len(w) > 1 and w.startswith(target[0])
                    ]
                    print(
                        key,
                        target,
                        ranks[-1],
                        "after head selection",
                        filtered.index(target) + 1,
                    )
        print(
            name,
            len(ranks),
            "top 1/6/18/all old vs new",
            [
                [sum(row[i] <= limit for row in ranks) for limit in (1, 6, 18, 9998)]
                for i in (0, 1)
            ],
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
