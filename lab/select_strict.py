"""Follow-up gate after the r153 sweep. Never alter the r151 lead test."""

import argparse
import json
from pathlib import Path
from unittest.mock import patch

from lab import phrase_worker
from lab import scene_bench as bench
from lab import select_bench as runner
from lab import select_worker as worker
from lab.initial_bench import digest

MARGIN = 0.85


def confident(fast, ctx, width, words, stop):
    worker.beam.check(stop)
    full = [w for w in words if len(w) == width]
    if len(full) < 2:
        return False
    scores = worker.beam.score(fast, ctx, full, stop)
    a, b = sorted(scores.values(), reverse=True)[:2]
    return a / width >= -4.6 and (a - b) / width >= MARGIN


def validate(ts, run, version, mode):
    bench.verify_run(ts, run, version, "strict")
    if (
        run["mode"] != mode
        or run["implementation"] != runner.implementation("gate")
        or run["policy"] != digest(Path(__file__))
        or run["margin"] != MARGIN
    ):
        raise ValueError("Follow-up configuration changed")
    worker.validate_routes(ts, run["results"], "gate")


def run(directory, mode):
    data = runner.dataset()
    manifest = directory / "manifest.json"
    if runner.freeze(data) != json.loads(manifest.read_text("utf8")):
        raise ValueError("Changed inputs")
    dest = directory / f"strict-{mode}.json"
    if dest.exists():
        raise ValueError("Use a new destination")
    ts = runner.inputs(data, mode)
    reverse = mode == "reverse"
    results = {
        "manifest": digest(manifest),
        "variant": "strict",
        "mode": mode,
        "implementation": runner.implementation("gate"),
        "policy": digest(Path(__file__)),
        "margin": MARGIN,
    }
    with (
        patch.object(phrase_worker, "PhraseWorker", worker.SelectWorker),
        patch.object(worker, "confident", confident),
    ):
        rows = runner.prior.old.evaluate(ts[::-1] if reverse else ts, "gate")
    results["results"] = rows[::-1] if reverse else rows
    validate(ts, results, digest(manifest), mode)
    bench.save(dest, results)
    print("strict", mode, bench.summary(rows), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument("mode", choices=("forward", "reverse", "live"))
    args = p.parse_args()
    run(args.directory, args.mode)
