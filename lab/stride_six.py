"""Exploratory r156 replay of two additional slots on the diagnosed subset only."""

import argparse
import json
from pathlib import Path
from unittest.mock import patch

from lab import stride_loss as loss
from lab import stride_replay as replay
from lab import stride_trace as trace
from lab.initial_bench import digest
from lab.scene_bench import save, summary

runner = replay.runner
worker = replay.worker
COUNT = 6


def selected(ts, old, expanded, second):
    return [
        (t, b)
        for t, a, b in zip(ts, old, expanded, strict=True)
        if loss.affected(a, b, second)
    ]


def stamp(directory):
    return {
        "source": digest(directory / "reach-forward.json"),
        "code": digest(Path(__file__)),
        "count": COUNT,
        "trace": digest(directory / "reach-loss.json"),
        "policy": digest(directory / "policy.json"),
    }


def validate(directory, subset, record):
    if record["stamp"] != stamp(directory):
        raise ValueError("Changed six-slot comparison")
    with patch.object(worker.scout, "SLOTS", COUNT):
        replay.validate(
            [t for t, _ in subset],
            record,
            digest(directory / "policy.json"),
            "six",
            "forward",
        )
    for (_, a), b in zip(subset, record["results"], strict=True):
        original = list(a["best"].items())
        larger = list(b["best"].items())
        if (
            larger[: len(original)] != original
            or len(larger) > len(original) + COUNT - worker.scout.SLOTS
            or b["decision"] != a["decision"]
        ):
            raise ValueError("Expansion displaced an existing proposal")
    return {r["trial_id"]: r for r in record["results"]}


def run(directory, history):
    data = runner.dataset()
    policy = directory / "policy.json"
    if json.loads(policy.read_text("utf8")) != replay.stamp(directory, data):
        raise ValueError("Source changed")
    second = trace.verify(directory, history)
    ts = runner.inputs(data, "forward")
    prev = (
        json.loads((history / "r155/compare/extra-forward.json").read_text("utf8"))[
            "results"
        ]
        + json.loads((directory / "extra-fresh.json").read_text("utf8"))["results"]
    )
    broad = json.loads((directory / "reach-forward.json").read_text("utf8"))
    replay.validate(ts, broad, digest(policy), "reach", "forward")
    loss.verify(directory, history, "reach", second, prev, broad["results"])
    subset = selected(ts, prev, broad["results"], second)
    with patch.object(worker.scout, "SLOTS", COUNT):
        results = replay.evaluate([t for t, _ in subset], worker.Search("reach"))
    record = {
        "mode": "forward",
        "variant": "six",
        "manifest": digest(policy),
        "stamp": stamp(directory),
        "results": results,
    }
    validate(directory, subset, record)
    save(directory / "six.json", record)
    print(summary([r for _, r in subset]), summary(results))
    for (t, r), b in zip(subset, results, strict=True):
        if r["rank"] != b["rank"]:
            print(t.case.target, r["rank"], b["rank"])


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument("history", type=Path)
    a = p.parse_args()
    run(a.directory, a.history)
