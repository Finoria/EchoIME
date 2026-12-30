"""Compare both backends in fresh processes with the same query-to-rank timer."""

import json
import math
import os
import subprocess
import sys
from pathlib import Path
from statistics import median
from time import perf_counter

from lab.build_solo import DATA


def trial(mode, dataset):
    if mode == "solo":
        os.environ["ProgramW6432"] = str(DATA / "empty-program-files")
        from lab.solo import BASE, Solo

        assert BASE is None
        obj = Solo()

        def lookup(key, ctx):
            return obj.lookup(key, ctx)[0]
    else:
        from cassotis import Dictionary, Model
        from echo_dual import select, verified_model
        from lab.expand import Expansion
        from memory import Memory
        from pipeline import query
        from predict import rank

        mem = Memory()
        lex = Dictionary()
        exp = Expansion(lex)
        lm = Model()
        fast = verified_model()

        def lookup(key, ctx):
            q = query(lex, mem, "实验", key, ctx)
            words, weights = select(exp, fast, key, ctx, q, guard=True)
            return rank(words, weights, lm.score(ctx, words))[:18]

    from bench import resident

    lookup("shi", "这件")
    results = []
    for line in (
        Path(__file__).with_name(dataset).read_text(encoding="utf8").splitlines()
    ):
        _, ctx, word, *keys = line.split()
        if dataset == "fresh.txt":
            keys.pop()  # Keep the same left-only context for both backends.
        assert len(keys) == 3
        for key in keys:
            start = perf_counter()
            rows = lookup(key, ctx)
            dt = 1000 * (perf_counter() - start)
            results.append([rows.index(word) + 1 if word in rows else 99, dt])
    print(json.dumps([results, resident()]))
    if mode == "solo":
        obj.close()
    else:
        for thing in (lm, lex, fast, mem):
            thing.close()


def compare(dataset):
    both = []
    for mode in ("dual", "solo"):
        rows, mib = json.loads(
            subprocess.check_output(
                [sys.executable, "-X", "utf8", "-m", "lab.paired", mode, dataset],
                text=True,
            )
        )
        assert len(rows) == 96
        times = sorted(ms for _, ms in rows)
        print(
            mode,
            "top1/6/18",
            *[sum(rank <= n for rank, _ in rows) for n in (1, 6, 18)],
            "median/P95 ms",
            round(median(times), 2),
            round(times[math.ceil(0.95 * len(times)) - 1], 2),
            "MiB",
            mib,
        )
        both.append(rows)
    print(
        "top1 both/dual-only/solo-only/neither",
        *[
            sum((a[0] == 1, b[0] == 1) == pair for a, b in zip(*both, strict=True))
            for pair in ((True, True), (True, False), (False, True), (False, False))
        ],
    )


if __name__ == "__main__":
    if sys.argv[1:2] in (["solo"], ["dual"]):
        trial(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "holdout.txt")
    else:
        compare(
            "round8.txt"
            if "--round8" in sys.argv
            else "round7.txt"
            if "--round7" in sys.argv
            else "round6.txt"
            if "--round6" in sys.argv
            else "fresh.txt"
            if "--fresh" in sys.argv
            else "holdout.txt"
        )
