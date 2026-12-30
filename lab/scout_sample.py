"""Fixed-stride serial timing sample. Invoke one plan at a time, with no other replays."""

import argparse
import json
from pathlib import Path
from unittest.mock import patch

from lab import phrase_bench, phrase_worker
from lab import scout_bench as runner
from lab import scout_replay as replay
from lab import scout_worker as worker
from lab.initial_bench import digest
from lab.scene_bench import save, summary

PLANS = ("review", *worker.PLANS)
SAMPLE = slice(4, None, 10)


def verify(directory, ts, record, plan):
    policy = directory / "policy.json"
    if record["sample"] != digest(Path(__file__)) or plan not in PLANS:
        raise ValueError("Changed timing sample")
    check = replay.validate if plan in worker.PLANS else runner.validate
    check(ts[SAMPLE], record, digest(policy), plan, "forward")


def run(directory, plan):
    data = runner.dataset()
    policy = directory / "policy.json"
    if json.loads(policy.read_text("utf8")) != replay.stamp(directory, data):
        raise ValueError("Changed benchmark")
    ts = runner.inputs(data, "forward")
    search = worker.Search(plan) if plan in worker.PLANS else worker.tails
    with (
        patch.object(phrase_worker, "PhraseWorker", replay.baseline.Measured),
        patch.object(replay.previous, "tails", search),
    ):
        results = phrase_bench.evaluate(ts[SAMPLE], "review")
    record = {
        "sample": digest(Path(__file__)),
        "manifest": digest(policy),
        "mode": "forward",
        "variant": plan,
        "results": results,
    }
    verify(directory, ts, record, plan)
    save(directory / f"{plan}-sample.json", record)
    print(plan, summary(results), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", choices=PLANS)
    parser.add_argument("directory", type=Path)
    a = parser.parse_args()
    run(a.directory, a.plan)
