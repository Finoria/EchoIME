"""Run from the project root. No production broker or user DB."""

import json
import math
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
os.environ["OPENBLAS_NUM_THREADS"] = "1"
from models import ROOT, load

from bench import resident
from cassotis import Dictionary
from predict import rank

NAMES = ["dict", "cassotis", "4m", "8m", "25m"]


def pool():
    d = Dictionary()
    cases = []
    try:
        for line in (HERE / "cases.txt").read_text(encoding="utf8").splitlines():
            domain, ctx, gold, *pys = line.split()
            for form, py in zip(["full", "initial", "mixed"], pys, strict=True):
                cases.append(
                    (
                        domain,
                        ctx,
                        gold,
                        form,
                        py,
                        list(dict.fromkeys(d.lookup(py)))[:18],
                    )
                )
    finally:
        d.close()
    return cases


def worker(name, cases):
    clock = time.perf_counter
    t = clock()
    model = load(name)
    cold = (clock() - t) * 1000

    def order(context, words):
        if not words or model is None:
            return words
        scores = model.score(context, words)
        assert len(scores) == len(words) and all(map(math.isfinite, scores.values()))
        return rank(words, {}, scores)

    try:
        order("这个项目很有", ["意义", "异议"])
        timings = []
        results = []
        cpu = time.process_time()
        for loop in range(3):
            for j, (domain, ctx, gold, form, py, words) in enumerate(cases):
                t = clock()
                ordered = order(ctx, words)
                if words:
                    timings.append(1000 * (clock() - t))
                r = ordered.index(gold) + 1 if gold in ordered else 0
                if not loop:
                    results.append(r)
                else:
                    assert results[j] == r

        cpu = time.process_time() - cpu
        out = {
            "name": name,
            "cold": round(cold),
            "rss": resident(),
            "cpu": round(cpu, 3),
            "mean": round(statistics.mean(timings), 3),
            "p50": round(statistics.median(timings), 3),
            "p95": round(sorted(timings)[math.ceil(0.95 * len(timings)) - 1], 3),
            "top1": results.count(1),
            "top6": sum(0 < x <= 6 for x in results),
            "ranks": results,
        }
        # Replay successive keystrokes with no pacing and without Echo's cache.
        lex = Dictionary()
        try:
            stream = [
                (ctx, list(dict.fromkeys(lex.lookup(py[:i])))[:18])
                for _, ctx, _, form, py, _ in cases
                if form == "full"
                for i in range(1, len(py) + 1)
            ]
        finally:
            lex.close()
        durations = []
        for ctx, candidates in stream:
            t = clock()
            assert sorted(order(ctx, candidates)) == sorted(candidates)
            durations.append(1000 * (clock() - t))
        out.update(
            keys=len(stream),
            key95=round(sorted(durations)[math.ceil(0.95 * len(stream)) - 1], 3),
        )
        print(json.dumps(out))
    finally:
        if model:
            model.close()


def main():
    cases = pool()
    print("cases", len(cases), "found", sum(c[2] in c[5] for c in cases))
    output = []
    for name in NAMES:
        data = json.loads(
            subprocess.check_output(
                [sys.executable, "-X", "utf8", str(Path(__file__)), name],
                input=json.dumps(cases).encode(),
            )
        )
        print({k: v for k, v in data.items() if k != "ranks"}, flush=True)
        output.append(data)
    report = {"cases": cases, "results": output}
    (ROOT / "result.json").write_text(
        json.dumps(report, ensure_ascii=False), encoding="utf8"
    )
    for i in [0, 3]:
        for key in dict.fromkeys(c[i] for c in cases):
            ix = [j for j, c in enumerate(cases) if c[i] == key]
            print(
                key,
                len(ix),
                sum(cases[j][2] in cases[j][5] for j in ix),
                [sum(o["ranks"][j] == 1 for j in ix) for o in output],
            )


if __name__ == "__main__":
    if len(sys.argv) > 1:
        worker(sys.argv[1], json.load(sys.stdin))
    else:
        main()
