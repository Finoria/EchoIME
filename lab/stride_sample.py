"""Matched timings with one serial worker per invocation and no other replays."""

import argparse
import json
from pathlib import Path

from lab import stride_gate as gate
from lab.initial_bench import digest
from lab.scene_bench import save, summary

runner = gate.runner
replay = gate.replay
worker = gate.worker
SAMPLE = slice(3, None, 16)
PLANS = ("review", "extra", "memo", "lean", "reach", "auto")


def verify(ts, record, plan, version, rule):
    if record["sample"] != digest(Path(__file__)) or plan not in PLANS:
        raise ValueError("Timing selection changed")
    subset = ts[SAMPLE]
    if plan in ("review", "extra", "memo"):
        if plan == "review":
            replay.baseline.validate(subset, record, version, plan, "forward")
        else:
            if record["variant"] != plan:
                raise ValueError("Wrong timing plan")
            runner.replay.validate(
                subset, dict(record, variant="extra"), version, "extra", "forward"
            )
        if any("decision" in r for r in record["results"]):
            raise ValueError("Unexpected timing decision")
    else:
        replay.validate(
            subset, record, version, plan, "forward", rule if plan == "auto" else None
        )


def run(directory, history, plan):
    data = runner.dataset()
    path = directory / "gate.json"
    current = gate.calibrate(directory, history, data)
    if json.loads(path.read_text("utf8")) != current:
        raise ValueError("Changed timing inputs")
    rule = gate.rule(current)
    ts = runner.inputs(data, "forward")
    if plan in ("review", "extra", "memo"):
        search = (
            worker.scout.tails if plan == "review" else worker.scout.Search("extra")
        )
        run_sample = replay.evaluate if plan == "memo" else runner.evaluate
    else:
        search = gate.Gated(rule) if plan == "auto" else worker.Search(plan)
        run_sample = replay.evaluate
    rows = run_sample(ts[SAMPLE], search)
    record = {
        "manifest": digest(path),
        "variant": plan,
        "mode": "forward",
        "sample": digest(Path(__file__)),
        "results": rows,
    }
    verify(ts, record, plan, digest(path), rule)
    save(directory / f"{plan}-sample.json", record)
    print(plan, summary(rows), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument("history", type=Path)
    p.add_argument("plan", choices=PLANS)
    a = p.parse_args()
    run(a.directory, a.history, a.plan)
