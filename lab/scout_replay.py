"""Run each r155 proposal policy in a separate, offline process."""

import argparse
import json
from pathlib import Path
from unittest.mock import patch

from lab import checkpoint_replay as baseline
from lab import checkpoint_worker as previous
from lab import phrase_bench, phrase_worker
from lab import scout_bench as runner
from lab import scout_worker as worker
from lab.initial_bench import digest
from lab.scene_bench import save, summary

MODES = ("forward", "reverse", "live")


def stamp(directory, data):
    return {
        "manifest": runner.verify_inputs(directory, data),
        "code": digest(Path(worker.__file__)),
        "replay": digest(Path(__file__)),
        "plans": list(worker.PLANS),
        "limits": {
            "swap": worker.tails.LIMIT,
            "extra": worker.tails.LIMIT + worker.SLOTS,
        },
    }


def validate(ts, run, version, plan, mode):
    if plan not in worker.PLANS or mode not in MODES:
        raise ValueError("Invalid replay")
    # The shared route checker reads the current maximum from spoken_tail.
    # This scope is validation only. The original generator always keeps 8.
    limit = worker.tails.LIMIT + (worker.SLOTS if plan == "extra" else 0)
    with patch.object(worker.tails, "LIMIT", limit):
        baseline.validate(ts, run, version, plan, mode)


def run(directory, plan, mode):
    data = runner.dataset()
    path = directory / "policy.json"
    current = stamp(directory, data)
    if plan == "freeze":
        save(path, current)
        return
    if json.loads(path.read_text("utf8")) != current:
        raise ValueError("Policy changed")
    dest = directory / f"{plan}-{mode}.json"
    if dest.exists():
        raise FileExistsError(dest)
    version = digest(path)
    ts = runner.inputs(data, mode)
    rev = mode == "reverse"
    with (
        patch.object(phrase_worker, "PhraseWorker", baseline.Measured),
        patch.object(previous, "tails", worker.Search(plan)),
    ):
        results = phrase_bench.evaluate(ts[::-1] if rev else ts, "review")
    if rev:
        results.reverse()
    record = {"mode": mode, "manifest": version, "variant": plan, "results": results}
    validate(ts, record, version, plan, mode)
    save(dest, record)
    print(plan, mode, summary(results), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("plan", choices=("freeze", *worker.PLANS))
    p.add_argument("directory", type=Path)
    p.add_argument("mode", choices=MODES, nargs="?", default="forward")
    args = p.parse_args()
    run(args.directory, args.plan, args.mode)
