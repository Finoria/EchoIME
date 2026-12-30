"""Paired completion timings and synthetic typing soak. No broker or live input."""

import math
import os
from statistics import median
from time import perf_counter, process_time

from lab.build_solo import DATA


def compare(engine, rows, rounds):
    fast = engine.next_char
    chars = list(fast.chars)

    def reference(text):
        scores = engine.model.score(text, chars)
        best = max(scores, key=scores.get)
        return best, scores[best]

    timings = [[], []]
    cpu = [0.0, 0.0]
    try:
        for i in range(rounds + 1):
            for j, (before, word) in enumerate(rows):
                results = []
                for k in ((i + j) % 2, (i + j + 1) % 2):
                    engine.next_char = (reference, fast)[k]
                    start_cpu = process_time()
                    start = perf_counter()
                    parts = engine.complete(before, word)
                    elapsed = (perf_counter() - start) * 1000
                    if i:
                        timings[k].append(elapsed)
                        cpu[k] += process_time() - start_cpu
                    results.append(parts)
                if results[0] != results[1]:
                    raise AssertionError(f"completion mismatch at row {j}")
    finally:
        engine.next_char = fast
    for label, times, seconds in zip(("reference", "fixed"), timings, cpu):
        p95 = sorted(times)[math.ceil(len(times) * 0.95) - 1]
        print(
            label,
            len(times),
            "median/p95 ms",
            round(median(times), 3),
            round(p95, 3),
            "cpu s",
            round(seconds, 3),
        )


def soak(engine, rows, rounds):
    from bench import resident

    expected = {}
    samples = []
    for i in range(rounds):
        for j, (ctx, keys) in enumerate(rows):
            choices, _ = engine.lookup(keys[i % len(keys)], ctx)
            parts = engine.complete(ctx, choices[0])
            current = (choices, parts)
            if expected.setdefault((j, i % len(keys)), current) != current:
                raise AssertionError(f"unstable result at {i}/{j}")
        samples.append(resident())
    print("lookup + complete", len(rows) * rounds, "working set MiB", samples)


def main():
    os.environ["ProgramW6432"] = str(DATA / "empty-program-files")
    from lab.solo import BASE, HERE, Solo

    if BASE is not None:
        raise RuntimeError("expected isolated dictionary")
    pairs = [
        line.split() for line in (HERE / "tails.txt").read_text("utf8").splitlines()
    ]
    rows = []
    for name in ("cases.txt", "holdout.txt", "fresh.txt"):
        for line in (HERE / name).read_text("utf8").splitlines():
            _, ctx, word, *keys = line.split()
            if name == "fresh.txt":
                keys.pop()  # Optional right context. This measures left-only completion.
            if len(keys) != 3:
                raise ValueError("expected three spellings")
            pairs.append((ctx, word))
            rows.append((ctx, keys))
    engine = Solo()
    try:
        print(
            "fixtures",
            len(pairs),
            "characters",
            len(engine.next_char.chars),
            flush=True,
        )
        compare(engine, pairs, 6)
        soak(engine, rows, 24)
    finally:
        engine.close()


if __name__ == "__main__":
    main()
