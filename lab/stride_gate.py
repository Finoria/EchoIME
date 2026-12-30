"""Fit one stop rule to r155 only. The worker sees two scalar thresholds, not trials."""

import argparse
import json
from dataclasses import dataclass
from pathlib import Path

from lab import checkpoint_report as old
from lab import stride_replay as replay
from lab import stride_worker as worker
from lab.initial_bench import digest
from lab.scene_bench import changes, save

runner = replay.runner
LIMITS = (1, 6, 18)


@dataclass(frozen=True)
class StopRule:
    floor: float
    gap: float

    def __call__(self, signal):
        return signal is not None and signal[0] >= self.floor and signal[1] >= self.gap


class Gated(worker.scout.Search):
    """Run the unchanged r155 search only if existing proposals need help."""

    def __init__(self, skip):
        super().__init__("extra")
        self.skip = skip
        self.decision = None

    def extend(self, fast, lex, other, key, ctx, known, stop):
        original = worker.scout.tails.extend(fast, lex, other, key, ctx, known, stop)
        signal = worker.evidence(fast, ctx, known, original, len(key), stop)
        skip = self.skip(signal)
        worker.beam.check(stop)
        self.decision = {
            "signal": list(signal) if signal is not None else None,
            "skip": skip,
        }
        if skip:
            return original
        found = worker.scout.scout(
            fast, lex, other, key, ctx, known.union(original), stop
        )
        return worker.scout.select(fast, ctx, original, found, stop, "extra")


def simulate(original, extra, signals, rule):
    out = []
    count = 0
    for a, b, x in zip(original, extra, signals, strict=True):
        if a["trial_id"] != b["trial_id"] or a["trial_id"] != x["trial_id"]:
            raise ValueError("Different threshold inputs")
        stop = rule(x.get("decision", {}).get("signal"))
        out.append(a if stop else b)
        count += int(stop)
    return out, count


def fit(original, extra, signals):
    """Maximize calls avoided, subject to no lost hits at any of the three cuts."""
    grid = []
    for floor in (-2.0, -2.5, -3.0, -3.5, -4.0, -4.5, -5.0):
        for gap in (0.0, 0.2, 0.4, 0.6):
            out, count = simulate(original, extra, signals, StopRule(floor, gap))
            diff = {str(k): list(changes(extra, out, k)) for k in LIMITS}
            grid.append({"floor": floor, "gap": gap, "count": count, "diff": diff})
    safe = [r for r in grid if not any(loss for _, loss in r["diff"].values())]
    if not safe:
        raise ValueError("No admissible stop rule")
    return max(safe, key=lambda r: (r["count"], r["floor"], r["gap"])), grid


def calibrate(directory, history, data):
    if json.loads((directory / "policy.json").read_text("utf8")) != replay.stamp(
        directory, data
    ):
        raise ValueError("Changed search code")
    prev = history / "r155/compare"
    paths = [
        history / "r154/compare/review-forward.json",
        prev / "review-fresh.json",
        prev / "extra-forward.json",
    ]
    a, b, c = [json.loads(f.read_text("utf8"))["results"] for f in paths]
    original = a + b
    src = directory / "lean-forward.json"
    lean = json.loads(src.read_text("utf8"))
    ts = runner.inputs(data, "forward")
    policy = digest(directory / "policy.json")
    replay.validate(ts, lean, policy, "lean", "forward")
    end = len(ts) - runner.NEW
    if len(original) != end or end != 1307:
        raise ValueError("Training split changed")
    signals = lean["results"][:end]
    for x, y in zip(original, signals, strict=True):
        if old.prior.route("review", x) != old.prior.route("lean", y):
            raise ValueError("Changed original route")
    selected, grid = fit(original, c, signals)
    return {
        "policy": policy,
        "code": digest(Path(__file__)),
        "history": [digest(f) for f in paths],
        "sample": end,
        "source": digest(src),
        "choice": selected,
        "grid": grid,
    }


def rule(record):
    return StopRule(record["choice"]["floor"], record["choice"]["gap"])


def run(directory, history, mode):
    data = runner.dataset()
    path = directory / "gate.json"
    current = calibrate(directory, history, data)
    if mode == "freeze":
        save(path, current)
        print(current["choice"], flush=True)
        return
    if json.loads(path.read_text("utf8")) != current:
        raise ValueError("Changed gate")
    replay.execute(directory, data, digest(path), "auto", mode, Gated(rule(current)))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument("history", type=Path)
    p.add_argument("mode", choices=("freeze", *replay.MODES))
    a = p.parse_args()
    run(a.directory, a.history, a.mode)
