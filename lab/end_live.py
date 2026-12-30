"""Replay interleaved controls, sentence-end and right-context inputs on one worker."""

import argparse
import json
from pathlib import Path
from unittest.mock import patch

from lab import end_bench as runner
from lab.initial_bench import digest
from lab.initial_report import same_order
from lab.scene_set import ROOT


def replay(directory, output):
    data = runner.dataset()
    manifest = directory / "manifest.json"
    if json.loads(manifest.read_text("utf8")) != runner.freeze(data):
        raise ValueError("Frozen reference has changed")
    version = digest(manifest)
    expected = {}
    hashes = {}
    for mode in ("forward", "controls", "guard"):
        path = directory / f"lift-{mode}.json"
        run = json.loads(path.read_text("utf8"))
        runner.validate(runner.inputs(data, mode), run, version, "lift", mode)
        hashes[mode] = digest(path)
        for result in run["results"]:
            expected[result["trial_id"]] = result
    trials = []
    for i, t in enumerate(data[1]):
        left, right = data[3][i * 2 : i * 2 + 2]
        if left.case.group != t.case.group or right.case.group != t.case.group:
            raise ValueError("Control order mismatch")
        trials.extend((left, t, right))
    if len(expected) != len(trials):
        raise ValueError("Incomplete reference")
    source = {name: digest(ROOT / name) for name in ("end_live.py", "end_worker.py")}
    info = {"manifest": version, "hashes": hashes, "sources": source}
    measure = runner.bench.measure
    engines = []

    def instrument(*args, **kwargs):
        import echo_dual
        from lab.end_worker import EndWorker

        def create():
            engine = EndWorker()
            engines.append(engine)
            return engine

        # Replace only construction in the benchmark harness.
        with patch.object(echo_dual, "Background", create):
            return measure(*args, **kwargs)

    with patch.object(runner.bench, "measure", instrument):
        hits = runner.bench.evaluate(trials, "dual")
    if (
        len(engines) != 1
        or engines[0].probe_failures
        or any(
            getattr(engines[0], key) is not None
            for key in ("side", "fast", "expansion")
        )
    ):
        raise ValueError("Worker fallback or incomplete cleanup")
    same_order([expected[runner.bench.fingerprint([t])] for t in trials], hits)
    if any(source[name] != digest(ROOT / name) for name in source):
        raise ValueError("Worker changed during replay")
    info.update(
        n=len(hits), probe_failures=0, order="full-initial-mixed", matching=len(hits)
    )
    runner.bench.save(output, info)
    return info["n"]


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument("output", type=Path)
    a = p.parse_args()
    if a.output.exists():
        p.error("Use a new output path")
    print("Matched", replay(a.directory, a.output), "interleaved inputs")
