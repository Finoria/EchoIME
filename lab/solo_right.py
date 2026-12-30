"""Paired comparison of right-context ranking on synthetic cases."""

import os
from statistics import median
from time import perf_counter

from lab.build_solo import DATA


def main():
    os.environ["ProgramW6432"] = str(DATA / "empty-program-files")
    from lab.solo import BASE, HERE, Solo
    from lab.solo_context import cases

    assert BASE is None
    s = Solo()
    original = s.right_pool
    try:
        sets = {"legacy": [(l, t, k, r) for _, _, l, t, k, r in cases(HERE) if r]}
        for name in ("accept_words", "check29", "terms29"):
            lines = [
                line.split()
                for line in (HERE / (name + ".txt")).read_text("utf8").splitlines()
            ]
            for index, label in [(3, "initial"), (4, "mixed")]:
                sets[name + "-" + label] = [
                    (w[0], w[1], w[index], w[-1]) for w in lines
                ]
        for label, group in sets.items():
            times = [[], []]
            ranks = [[], []]
            for i, (l, t, k, r) in enumerate(group):
                first = ["", ""]
                for mode in (i % 2, 1 - i % 2):
                    s.right_pool = original if mode else lambda *_: []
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
