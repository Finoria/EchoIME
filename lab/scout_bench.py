"""Independent r155 retest of the r154 comparison. No role data or live editor input."""

import argparse
import json
import re
from pathlib import Path
from unittest.mock import patch

from lab import checkpoint_bench as prior
from lab import checkpoint_replay as baseline
from lab import (
    phrase_bench,
    phrase_worker,
    select_worker,
)
from lab import scene_bench as bench
from lab import select_strict as strict
from lab.initial_bench import digest
from lab.scene_set import ROOT, Lexicon, parse, prepare

NEW = 320
PLANS = ("strict", "review")
MODES = ("fresh", "controls", "forward", "reverse", "live")
GROUPS = ("daily", "tech", "spoken", "mid", "fiction")


def scenes(lines):
    fresh, labels = [], []
    for i, line in enumerate(lines):
        value, right = line.rsplit(" ", 1)
        r = parse(value)
        section = i % 160 // 32
        if (
            r.group != "DTLLL"[section] + str(2001 + i)
            or r.partition != "run"
            or r.after
            or r.synonyms
            or r.intents
            or len(r.primary.word) != 3 + i // 160
            or set(r.primary.keys[1]) & set("aeo")
            or not re.fullmatch(r"-|[一-鿿]{1,18}", right)
            or section == 2
            and right != "-"
            or section == 3
            and right == "-"
        ):
            raise ValueError(f"Invalid scout input at line {i + 1}")
        fresh.append(r)
        labels.append(GROUPS[section])
    if len(fresh) != NEW:
        raise ValueError("Incomplete fresh group")
    return fresh, labels


def dataset():
    rows, trials, labels, controls, history = prior.dataset()
    fresh, groups = scenes((ROOT / "scout_fresh.txt").read_text("utf8").splitlines())
    rows = rows + fresh
    added = prepare(rows, Lexicon.read_only(rows), history)[-3 * NEW :]
    if [r.group for r in fresh] != [t.case.group for t in added[::3]]:
        raise ValueError("Unexpected evaluation order")
    trials.extend(t for t in added if t.case.form == "initial")
    controls.extend(t for t in added if t.case.form != "initial")
    return rows, trials, labels + groups, controls, history


def inputs(data, mode):
    if mode == "controls":
        return data[3][-2 * NEW :]
    if mode == "fresh":
        return data[1][-NEW:]
    if mode not in MODES:
        raise ValueError("Unsupported run")
    return prior.inputs(data, mode)


def freeze(data):
    stamp = prior.freeze(data)
    for name in (
        "checkpoint_worker.py",
        "checkpoint_replay.py",
        "scout_bench.py",
        "scout_fresh.txt",
    ):
        stamp["hashes"][name] = digest(ROOT / name)
    stamp["inputs"] = {mode: bench.fingerprint(inputs(data, mode)) for mode in MODES}
    stamp["experiments"] = list(PLANS)
    stamp["margin"] = strict.MARGIN
    return stamp


def verify_inputs(directory, data):
    path = directory / "manifest.json"
    if json.loads(path.read_text("utf8")) != freeze(data):
        raise ValueError("Changed implementation or inputs")
    return digest(path)


def validate(ts, run, version, plan, mode):
    if plan == "strict":
        strict.validate(ts, run, version, mode)
    else:
        baseline.validate(ts, run, version, plan, mode)


def run(directory, plan, mode):
    data = dataset()
    if plan == "freeze":
        directory.mkdir(parents=True, exist_ok=False)
        bench.save(directory / "manifest.json", freeze(data))
        print({m: len(inputs(data, m)) for m in MODES}, flush=True)
        return
    version = verify_inputs(directory, data)
    ts = inputs(data, mode)
    dest = directory / f"{plan}-{mode}.json"
    if dest.exists():
        raise FileExistsError(dest)
    worker = baseline.Measured if plan == "review" else select_worker.SelectWorker
    with patch.object(phrase_worker, "PhraseWorker", worker):
        rev = mode == "reverse"
        ordered = ts[::-1] if rev else ts
        if plan == "strict":
            with patch.object(select_worker, "confident", strict.confident):
                results = phrase_bench.evaluate(ordered, "gate")
        else:
            results = phrase_bench.evaluate(ordered, plan)
    if rev:
        results.reverse()
    record = {
        "mode": mode,
        "manifest": version,
        "variant": plan,
        "results": results,
    }
    if plan == "strict":
        record.update(
            implementation=prior.prior.implementation(plan),
            policy=digest(Path(strict.__file__)),
            margin=strict.MARGIN,
        )
    validate(ts, record, version, plan, mode)
    bench.save(dest, record)
    print(plan, mode, bench.summary(results), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("plan", choices=("freeze", *PLANS))
    p.add_argument("directory", type=Path)
    p.add_argument("mode", choices=MODES, nargs="?", default="fresh")
    a = p.parse_args()
    run(a.directory, a.plan, a.mode)
