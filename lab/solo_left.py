"""Paired comparison of left-context ranking on synthetic cases."""

import os
from statistics import median
from time import perf_counter

from lab.build_solo import DATA


def datasets(HERE):
    from lab.solo_context import cases

    sets = {"legacy": [(l, t, k, r) for _, i, l, t, k, r in cases(HERE) if not r and i]}
    for file in ("context18", "holdout18"):
        sets["legacy"].extend(
            (*line.split(), "")
            for line in (HERE / (file + ".txt")).read_text("utf8").splitlines()
        )
    for name in ("accept_words", "check29", "terms29", "check30"):
        lines = [
            line.split()
            for line in (HERE / (name + ".txt")).read_text("utf8").splitlines()
        ]
        for index, label in [(3, "initial"), (4, "mixed")]:
            sets[name + "-" + label] = [(w[0], w[1], w[index], "") for w in lines]
    return sets


def main():
    os.environ["ProgramW6432"] = str(DATA / "empty-program-files")
    from lab.solo import BASE, HERE, Solo

    assert BASE is None
    s = Solo()
    original = s.left_phrases
    try:
        for label, group in datasets(HERE).items():
            times = [[], []]
            ranks = [[], []]
            for i, (l, t, k, r) in enumerate(group):
                first = ["", ""]
                for mode in (i % 2, 1 - i % 2):
                    s.left_phrases = original if mode else lambda *_: None
                    start = perf_counter()
                    words, _ = s.lookup(k, l, r)
                    times[mode].append((perf_counter() - start) * 1000)
                    ranks[mode].append(words.index(t) + 1 if t in words else 99)
                    first[mode] = words[:1]
                if first[0] != first[1]:
                    print(l, k, r, t, *first)
            print(
                label,
                len(group),
                [[sum(x <= n for x in rank) for n in (1, 6)] for rank in ranks],
                [round(median(ms), 2) for ms in times],
            )
    finally:
        s.close()


if __name__ == "__main__":
    main()
