"""Run paired conditions on synthetic contexts only."""

import csv
import math
import statistics
import sys
import time

from expand import Expansion, order
from run import HERE, Dictionary, load


def samples(path):
    for line in path.read_text(encoding="utf8").splitlines():
        _, ctx, word, *keys = line.split()
        for form, key in zip(("full", "initial", "mixed"), keys, strict=True):
            yield ctx, word, form, key


def evaluate(dataset, name, wide):
    lex = Dictionary()
    fast = load("8m") if name == "cascade" else None
    model = load("cassotis" if fast else name)
    e = Expansion(lex)
    try:
        model.score("你好", ["世界", "时间"])
        if fast:
            fast.score("你好", ["世界", "时间"])
        rows = []
        cpu = time.process_time()
        for ctx, word, form, key in samples(HERE / dataset):
            start = time.perf_counter()
            if wide:
                words, n = e.pool(key, ctx)
            else:
                words = lex.lookup(key)
                n = len(words)
            shortlist = words
            if fast and len(words) > 18:
                shortlist = order(words, n, fast.score(ctx, words))
            logits = model.score(ctx, shortlist)
            assert set(shortlist) == set(logits) and all(
                map(math.isfinite, logits.values())
            )
            ranked = order(words, n, logits)
            ms = (time.perf_counter() - start) * 1000
            r = ranked.index(word) + 1 if word in ranked else 0
            rows.append(
                (
                    dataset,
                    name,
                    int(wide),
                    form,
                    key,
                    word,
                    len(words),
                    int(word in words),
                    r,
                    ranked[0],
                    ms,
                )
            )
        cpu = time.process_time() - cpu
        times = sorted(x[-1] for x in rows)
        print(
            dataset,
            name,
            wide,
            "pool/18/6/1",
            *[
                sum(x[7] if k == 0 else 0 < x[8] <= k for x in rows)
                for k in [0, 18, 6, 1]
            ],
            "median/p95/cpu",
            round(statistics.median(times), 2),
            round(times[math.ceil(len(times) * 0.95) - 1], 2),
            round(cpu, 2),
            flush=True,
        )
        return [r[:-1] for r in rows]
    finally:
        model.close()
        if fast:
            fast.close()
        lex.close()


if __name__ == "__main__":
    datasets = ["cases.txt", "holdout.txt"] if "--both" in sys.argv else ["cases.txt"]
    results = []
    for dataset in datasets:
        for name in ("8m", "cassotis"):
            for wide in (False, True):
                results.extend(evaluate(dataset, name, wide))
        results.extend(evaluate(dataset, "cascade", True))
    if len(datasets) == 2:
        with (HERE / "comparison.csv").open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f, lineterminator="\n")
            writer.writerow(
                [
                    "dataset",
                    "model",
                    "expanded",
                    "form",
                    "key",
                    "target",
                    "size",
                    "found",
                    "rank",
                    "winner",
                ]
            )
            writer.writerows(results)
