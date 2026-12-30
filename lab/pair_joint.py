"""Exploratory follow-up after r148 single-factor results. New freeze, same inputs."""

import argparse
import json
from pathlib import Path
from unittest.mock import patch

from lab import pair_bench as runner
from lab.initial_bench import digest

FOLLOW = {"joint": "more", "joint_tail": "tail"}


def stamp(directory, data):
    original = directory / "manifest.json"
    if runner.freeze(data) != json.loads(original.read_text("utf8")):
        raise ValueError("Original comparison changed")
    return {
        "manifest": digest(original),
        "code": digest(Path(__file__)),
        "bases": FOLLOW,
        "prior": {k: digest(directory / f"{k}-forward.json") for k in runner.PLANS},
    }


def evaluate(trials, name):
    measure = runner.bench.measure

    def augmented(*args, **kwargs):
        from lab import stable_initial
        from lab.pair_rank import relaxed

        with patch.object(stable_initial, "rerank", relaxed):
            return measure(*args, **kwargs)

    # Install the scoring adjustment after the disposable profile is ready.
    with patch.object(runner.bench, "measure", augmented):
        return runner.evaluate(trials, FOLLOW[name])


def validate(trials, run, version, name, mode):
    base = FOLLOW[name]
    if run["variant"] != name:
        raise ValueError("Wrong combined experiment")
    runner.validate(trials, dict(run, variant=base), version, base, mode)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=("freeze", *FOLLOW))
    p.add_argument("directory", type=Path)
    p.add_argument(
        "mode", choices=("forward", "reverse", "controls"), nargs="?", default="forward"
    )
    a = p.parse_args()
    data = runner.dataset()
    path = a.directory / "followup.json"
    info = stamp(a.directory, data)
    if a.action == "freeze":
        runner.bench.save(path, info)
        return
    if json.loads(path.read_text("utf8")) != info:
        p.error("Joint comparison changed")
    dest = a.directory / f"{a.action}-{a.mode}.json"
    if dest.exists():
        p.error("Refusing to overwrite prior trial")
    version = digest(path)
    trials = runner.inputs(data, a.mode)
    reverse = a.mode == "reverse"
    hits, usage = evaluate(trials[::-1] if reverse else trials, a.action)
    if reverse:
        hits.reverse()
    record = {
        "variant": a.action,
        "mode": a.mode,
        "manifest": version,
        "usage": usage,
        "results": hits,
    }
    validate(trials, record, version, a.action, a.mode)
    runner.bench.save(dest, record)
    print(a.action, a.mode, runner.bench.summary(hits), usage)


if __name__ == "__main__":
    main()
