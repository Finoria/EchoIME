"""Freeze an independent mixed stream and fixed timing sample for both slot limits."""

import argparse
import json
from pathlib import Path

from lab import six_bench as runner
from lab.initial_bench import digest
from lab.long_bench import target
from lab.scene_set import ROOT, Lexicon, parse, prepare

ADDITIONAL = 352
SAMPLE = slice(7, None, 16)
MODES = ("live", "sample", "controls")


def controls(lines):
    rows = []
    for i, s in enumerate(lines):
        r = parse(s)
        prefix = "L" if i >= 264 else "T" if i >= 220 else "D"
        if (
            r.group != prefix + str(3201 + i)
            or r.partition != "run"
            or r.synonyms
            or r.intents
            or len(r.primary.word) != (2 if i < 176 else 3 if i < 264 else 4)
            or bool(r.after) != (i >= 88)
        ):
            raise ValueError(f"Invalid control {i + 1}")
        rows.append(r)
    if len(rows) != ADDITIONAL:
        raise ValueError("Incomplete controls")
    return rows


def dataset():
    original = runner.dataset()
    extra = controls((ROOT / "six_controls.txt").read_text("utf8").splitlines())
    rows = original[0] + extra
    # The historical stream also includes 272 legacy contexts outside Scene.
    # Validate the full scene set but append only the new controls.
    checked = prepare(rows, Lexicon.read_only(rows), original[4])
    trials = runner.prior.inputs(original, "live") + checked[-3 * ADDITIONAL :]
    main = runner.inputs(original, "forward")
    if len(trials) != 10044 or [t for t in trials if target(t)] != main:
        raise ValueError("Stream changed target sample")
    new = trials[-3 * (ADDITIONAL + runner.NEW) :]
    return original, {
        "live": trials,
        "sample": main[SAMPLE],
        "controls": [t for t in new if not target(t)],
    }


def stamp(directory, data):
    original, streams = data
    return {
        "manifest": runner.verify_inputs(directory, original),
        "code": digest(Path(__file__)),
        "cases": digest(ROOT / "six_controls.txt"),
        "inputs": {mode: runner.bench.fingerprint(ts) for mode, ts in streams.items()},
    }


def run(directory, plan, mode):
    data = dataset()
    path = directory / "stream.json"
    current = stamp(directory, data)
    if plan == "freeze":
        runner.bench.save(path, current)
        print({k: len(v) for k, v in data[1].items()})
        return
    if (
        plan == "extra"
        and mode == "live"
        or plan != "extra"
        and mode == "controls"
        or json.loads(path.read_text("utf8")) != current
    ):
        raise ValueError("Unexpected replay plan or stream changed")
    runner.execute(directory, data[1][mode], digest(path), plan, mode)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("plan", choices=("freeze", *runner.PLANS))
    p.add_argument("directory", type=Path)
    p.add_argument("mode", choices=MODES, nargs="?", default="live")
    a = p.parse_args()
    run(a.directory, a.plan, a.mode)
