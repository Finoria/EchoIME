"""Follow-ups after measuring the untouched r153 baselines."""

import argparse
import json
from pathlib import Path
from unittest.mock import patch

from lab import checkpoint_bench as runner
from lab import checkpoint_worker as worker
from lab import phrase_bench, phrase_worker
from lab.initial_bench import digest
from lab.scene_bench import save, verify_run
from lab.select_worker import validate_routes


class Measured(worker.Worker):
    def record(self, before, after):
        self.event["before"] = before[:18]
        self.event["verified"] = after[:18]


def stamp(directory, data):
    return {
        "manifest": runner.verify_inputs(directory, data),
        "code": digest(Path(worker.__file__)),
        "replay": digest(Path(__file__)),
        "plans": list(worker.PLANS),
    }


def earlier(row):
    return row.get("before", row["candidates"])


def validate(ts, run, version, plan, mode):
    verify_run(ts, run, version, plan)
    if run["mode"] != mode:
        raise ValueError("Replay mode changed")
    validate_routes(ts, run["results"], "gate")
    for r in run["results"]:
        old = earlier(r)
        if r["reason"] in ("partial", "bypass"):
            if "before" in r or "verified" in r:
                raise ValueError("Unexpected review")
            continue
        if len(r["candidates"]) <= 1 and "before" not in r:
            continue
        if (
            not isinstance(old, list)
            or len(set(old)) != len(old)
            or not all(isinstance(w, str) and w for w in old)
            or len(old) != len(r["candidates"])
            or r["verified"] != r["candidates"]
        ):
            raise ValueError("Changed ranking after review")
        for i, w in enumerate(r["candidates"][:6]):
            if old[i] == w:
                continue
            promoted = (
                r["best"].get(w) in worker.COMBOS
                and old[i + 1 : i + 2] == [w]
                and r["best"].get(old[i]) == "suffix"
            )
            demoted = (
                i > 0
                and old[i - 1] == w
                and r["best"].get(w) == "suffix"
                and r["best"].get(old[i]) in worker.COMBOS
            )
            if not (promoted or demoted):
                raise ValueError("Unexpected first-page change")


def run(directory, plan, mode):
    data = runner.dataset()
    path = directory / "policy.json"
    current = stamp(directory, data)
    if plan == "freeze":
        save(path, current)
        return
    if current != json.loads(path.read_text("utf8")):
        raise ValueError("Policy changed")
    dest = directory / f"{plan}-{mode}.json"
    if dest.exists():
        raise FileExistsError(dest)
    version = digest(path)
    ts = runner.inputs(data, mode)
    reverse = mode == "reverse"
    with patch.object(phrase_worker, "PhraseWorker", Measured):
        results = phrase_bench.evaluate(ts[::-1] if reverse else ts, plan)
    if reverse:
        results.reverse()
    row = {"mode": mode, "manifest": version, "variant": plan, "results": results}
    validate(ts, row, version, plan, mode)
    save(dest, row)
    print(plan, mode, runner.bench.summary(results), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("plan", choices=("freeze", *worker.PLANS))
    p.add_argument("directory", type=Path)
    p.add_argument(
        "mode", choices=("forward", "reverse", "live"), nargs="?", default="forward"
    )
    a = p.parse_args()
    run(a.directory, a.plan, a.mode)
