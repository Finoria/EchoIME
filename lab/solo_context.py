"""Paired synthetic regression for the Solo phrase bonus, with no user data."""

import os
from statistics import median
from time import perf_counter

from lab.build_solo import DATA


def cases(folder):
    for name in (
        "cases",
        "holdout",
        "fresh",
        "round6",
        "round7",
        "round8",
        "context17",
    ):
        for line in (folder / (name + ".txt")).read_text("utf8").splitlines():
            if name == "context17":
                ctx, target, key, *right = line.split()
                keys = [key]
            else:
                _, ctx, target, *keys = line.split()
                right = [keys.pop()] if name == "fresh" else []
            for form, key in enumerate(keys):
                yield name, form, ctx, target, key, "".join(right)


def main(*, nearby=False):
    os.environ["ProgramW6432"] = str(DATA / "empty-program-files")
    from lab.solo import BASE, HERE, Solo

    if BASE is not None:
        raise RuntimeError("Expected isolated mode")
    engine = Solo()
    bonus = engine.phrase_bonus
    bridge = engine.nearby
    rows = []
    try:
        samples = list(cases(HERE))
        extra = ("context18", "holdout18") if nearby else ()
        for dataset in extra:
            for line in (HERE / (dataset + ".txt")).read_text("utf8").splitlines():
                ctx, target, key = line.split()
                samples.append((dataset, 1, ctx, target, key, ""))
        for i, (name, form, ctx, target, key, right) in enumerate(samples):
            results = {}
            for enabled in (i % 2, 1 - i % 2):
                engine.phrase_bonus = bonus if enabled or nearby else lambda *_: None
                engine.nearby = bridge if enabled and nearby else lambda *_: None
                start = perf_counter()
                words, _ = engine.lookup(key, ctx, right)
                elapsed = (perf_counter() - start) * 1000
                pos = words.index(target) + 1 if target in words else 99
                results[enabled] = (pos, elapsed, words[0])
            if results[0][2] != results[1][2]:
                print(name, ctx, key, right, target, results[0][2], "->", results[1][2])
            rows.append((name, form, results))
        separate = ("context17", *extra)
        for label in ("old_sets", "initials", *separate):
            group = [
                r
                for n, f, r in rows
                if (n == label if label in separate else n not in separate)
                and (label != "initials" or f == 1)
            ]
            for mode in (0, 1):
                print(
                    label,
                    mode,
                    len(group),
                    [sum(r[mode][0] <= k for r in group) for k in (1, 6)],
                    "ms",
                    round(median(r[mode][1] for r in group), 2),
                )
    finally:
        engine.close()


if __name__ == "__main__":
    import sys

    main(nearby="--nearby" in sys.argv)
