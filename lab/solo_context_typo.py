"""Compare literal and mistyped contexts with the r24 ranking path."""

import os
from statistics import median
from time import perf_counter

from lab.build_solo import DATA
from lab.solo_context import cases


def main():
    os.environ["ProgramW6432"] = str(DATA / "empty-program-files")
    from lab.solo import BASE, HERE, Solo
    from lab.solo_typo import prepare
    from pipeline import query

    assert BASE is None
    e = Solo()

    def compare(k, ctx, right=""):
        q = query(e.lex, e.mem, "实验", k, ctx)
        results = {}
        for enabled in (len(ctx) % 2, 1 - len(ctx) % 2):
            start = perf_counter()
            req = prepare(e.lex, k, q, ctx if enabled else "")
            words = e.rank_candidates(k, ctx, right, q=req)[0][:18]
            results[enabled] = (words, (perf_counter() - start) * 1000)
        old, t0 = results[0]
        new, t1 = results[1]
        assert old[:1] == new[:1], (k, ctx, old, new)
        return old, new, t1 - t0

    try:
        for file in ("context25.txt", "holdout25.txt"):
            pos = neg = wrong = 0
            times = []
            rows = (HERE / file).read_text("utf8").splitlines()
            for line in rows:
                key, target, ctx, control = line.split()
                old, new, extra = compare(key, ctx)
                assert target not in old
                pos += target in new[:2]
                wrong += old != new and target not in new[:2]
                times.append(extra)
                a, b, extra = compare(key, control)
                times.append(extra)
                neg += a != b
                if target not in new[:2] or a != b:
                    print(key, target, new[:2], a[:2], b[:2])
            print(file, len(rows), pos, wrong, neg, round(median(times), 2))
        rows = [compare(k, c, r) for _, _, c, _, k, r in cases(HERE)]
        print("legacy", len(rows), "changed", sum(a != b for a, b, _ in rows))
    finally:
        e.close()


if __name__ == "__main__":
    main()
