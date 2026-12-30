"""Synthetic phrase replay. Run as python -m lab.solo_daily."""

import os
from statistics import median
from time import perf_counter

from lab.build_solo import DATA


def main():
    os.environ["ProgramW6432"] = str(DATA / "empty-program-files")
    from lab.solo import BASE, HERE, Solo

    if BASE is not None:
        raise RuntimeError("isolated runner required")
    engine = Solo()
    generate = engine.sentences
    try:
        cases = (HERE / "daily22.txt").read_text("utf8").splitlines()
        new = (HERE / "holdout22.txt").read_text("utf8").splitlines()
        for label, group in (
            ("full", cases[:10]),
            ("initials", cases[10:30]),
            ("tech", cases[30:40]),
            ("homophones", cases[40:]),
            ("new", new[:20]),
            ("new-tech", new[20:]),
            ("check", (HERE / "check22.txt").read_text("utf8").splitlines()),
        ):
            rows = [[], []]
            for i, line in enumerate(group):
                key, target, *ctx = line.split()
                if label in ("initials", "new", "new-tech", "check"):
                    assert len(key) == len(target) and all(
                        any(
                            p.startswith(k)
                            for p in engine.lex.decoder.readings.get(c, ())
                        )
                        for k, c in zip(key, target)
                    ), line
                first = ["", ""]
                for mode in (i % 2, 1 - i % 2):
                    engine.sentences = generate if mode else lambda _: []
                    engine.lex.clear_input_cache()
                    start = perf_counter()
                    words, _ = engine.lookup(key, "".join(ctx))
                    elapsed = (perf_counter() - start) * 1000
                    first[mode] = words[0]
                    rows[mode].append(
                        (words.index(target) + 1 if target in words else 99, elapsed)
                    )
                if first[0] != first[1]:
                    print(key, target, *first)
            for mode, r in enumerate(rows):
                print(
                    label,
                    mode,
                    len(r),
                    [sum(p <= k for p, _ in r) for k in (1, 6)],
                    round(median(t for _, t in r), 1),
                )
    finally:
        engine.close()


if __name__ == "__main__":
    main()
