"""Measure model-ready to reply time under polling and notification.

Only synthetic scenarios, one in-flight query, no client pipe, UI, real profile
or simulated typing pauses. Run with python -m lab.rank_delivery --dual.
"""

import math
import sys
from pathlib import Path
from queue import Queue
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

from broker import Host, ReadyQueue
from predict import make_engine


def cases():
    rows = (
        Path(__file__).with_name("holdout.txt").read_text(encoding="utf8").splitlines()
    )
    return [(key, ctx) for _, ctx, _, *keys in map(str.split, rows) for key in keys]


class Timer(Host):
    def __init__(self, path, wake):
        super().__init__(path)
        self.wake = wake
        self.outputs = Queue()
        self.marks = {}

    def listen(self):
        self.ready.set()

    def open_predictor(self):
        # Change only the publication queue. Record each timestamp immediately
        # before insertion while its queue lock is held.
        engine = super().open_predictor() if self.wake else make_engine()
        for q, name in ((engine.early, "R"), (engine.out, "F")):
            if isinstance(q, ReadyQueue) != self.wake:
                raise AssertionError("unexpected queue type")

            def mark(item, put=q._put, stage=name):
                self.marks[stage] = perf_counter()
                put(item)

            q._put = mark
        return engine

    def show(self, h, seq, stage, label, words, parts=()):
        self.outputs.put((perf_counter(), seq, stage, tuple(words), tuple(parts)))
        return True

    def one(self, index, key, ctx):
        self.marks.clear()
        seq = f"010{index}"
        start = perf_counter()
        self.events.put((1, seq, f"{self.policy.version}|timing.exe", key, ctx))
        first = None
        provisional = None
        while True:
            at, tag, stage, words, parts = self.outputs.get(timeout=12)
            if seq != tag or not words:
                raise AssertionError("stale or empty reply")
            if stage == "D":
                provisional = (at - start) * 1000
                continue
            if first is None:
                ready = self.marks.get("R", self.marks.get("F"))
                if ready is None or not start <= ready <= at:
                    raise AssertionError("invalid publication timestamp")
                first = (at - start) * 1000, (at - ready) * 1000
            if stage == "F":
                if provisional is None:
                    raise AssertionError("missing provisional frame")
                return (provisional, *first, (at - start) * 1000), (words, parts)


def run(batch, wake):
    with (
        TemporaryDirectory() as tmp,
        patch("broker.endpoint", return_value=Path(tmp) / "unused"),
        patch("broker.reply", side_effect=AssertionError("unexpected pipe")),
    ):
        host = Timer(Path(tmp) / "trial.db", wake)
        host.start()
        try:
            if not host.ready.wait(8) or host.error:
                raise RuntimeError(host.error)
            host.one(1, "yiyi", "这件事很有")
            if host.engine.loading:
                host.engine.loading.result(20)
            host.one(2, "yiyi", "这件事很有")
            measured = [host.one(i, k, c) for i, (k, c) in enumerate(batch, 3)]
            if host.error or not host.engine.fast or host.engine.disabled:
                raise RuntimeError("dual backend unavailable")
            return measured
        finally:
            host.shutdown()


def main():
    if sys.argv[1:] != ["--dual"]:
        raise SystemExit("Use --dual to run the isolated paired test")
    times = {False: [], True: []}
    total = 0
    for reverse in (False, True):
        batch = cases()[::-1] if reverse else cases()
        pair = {}
        for wake in (reverse, not reverse):
            sample = run(batch, wake)
            pair[wake] = [value for _, value in sample]
            times[wake].extend(measurement for measurement, _ in sample)
            print(
                "round",
                int(reverse) + 1,
                "notify",
                wake,
                "queries",
                len(sample),
                flush=True,
            )
        if pair[False] != pair[True]:
            raise AssertionError("candidate order or segment mismatch")
        total += len(batch)
    print("identical candidate orders and continuations", total)
    for wake, measurements in times.items():
        for name, points in zip(
            ("dictionary", "ranked", "ready_to_reply", "final"),
            zip(*measurements, strict=True),
            strict=True,
        ):
            p95 = sorted(points)[math.ceil(0.95 * len(points)) - 1]
            print(
                "notify",
                wake,
                name,
                f"ms p50 {median(points):.3f} p95 {p95:.3f} max {max(points):.3f}",
            )


if __name__ == "__main__":
    main()
