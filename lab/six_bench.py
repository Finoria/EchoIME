"""New r157 target cases. Benchmark the frozen r156 policies without retuning them."""

import argparse
import json
import re
from pathlib import Path
from unittest.mock import patch

from lab import scene_bench as bench
from lab import stride_bench as prior
from lab import stride_replay as replay
from lab import stride_six as pilot
from lab import stride_worker as worker
from lab.initial_bench import digest
from lab.scene_set import ROOT, Lexicon, parse, prepare

NEW = 384
PLANS = ("extra", "four", "six")
MODES = ("fresh", "forward", "reverse")
GROUPS = prior.GROUPS
BUDGET = {"four": worker.scout.SLOTS, "six": pilot.COUNT}


def scenes(lines):
    fresh, labels = [], []
    for i, line in enumerate(lines):
        value, right = line.rsplit(" ", 1)
        r = parse(value)
        section = i % 192 // 32
        if (
            r.group != "DTLLLD"[section] + str(2801 + i)
            or r.partition != "run"
            or r.after
            or r.synonyms
            or r.intents
            or len(r.primary.word) != 3 + i // 192
            or set(r.primary.keys[1]) & set("aeo")
            or not re.fullmatch(r"-|[一-鿿]{1,18}", right)
            or section == 2
            and right != "-"
            or section == 3
            and right == "-"
        ):
            raise ValueError(f"Invalid six input at line {i + 1}")
        fresh.append(r)
        labels.append(GROUPS[section])
    if len(fresh) != NEW:
        raise ValueError("Incomplete fresh group")
    return fresh, labels


def dataset():
    rows, trials, labels, controls, history = prior.dataset()
    fresh, groups = scenes((ROOT / "six_fresh.txt").read_text("utf8").splitlines())
    rows = rows + fresh
    added = prepare(rows, Lexicon.read_only(rows), history)[-3 * NEW :]
    if [r.group for r in fresh] != [t.case.group for t in added[::3]]:
        raise ValueError("Unexpected evaluation order")
    trials.extend(t for t in added if t.case.form == "initial")
    controls.extend(t for t in added if t.case.form != "initial")
    return rows, trials, labels + groups, controls, history


def inputs(data, mode):
    if mode == "fresh":
        return data[1][-NEW:]
    if mode not in MODES:
        raise ValueError("Unsupported run")
    return prior.inputs(data, mode)


def freeze(data):
    stamp = prior.freeze(data)
    for name in (
        "stride_worker.py",
        "stride_replay.py",
        "stride_six.py",
        "six_bench.py",
        "six_fresh.txt",
    ):
        stamp["hashes"][name] = digest(ROOT / name)
    stamp["inputs"] = {mode: bench.fingerprint(inputs(data, mode)) for mode in MODES}
    stamp["experiments"] = list(PLANS)
    stamp["budgets"] = BUDGET
    return stamp


def verify_inputs(directory, data):
    path = directory / "manifest.json"
    if json.loads(path.read_text("utf8")) != freeze(data):
        raise ValueError("Changed implementation or inputs")
    return digest(path)


def evaluate(ts, plan):
    if plan == "extra":
        return prior.evaluate(ts, worker.scout.Search("extra"))
    with patch.object(worker.scout, "SLOTS", BUDGET[plan]):
        return replay.evaluate(ts, worker.Search("reach"))


def validate(ts, record, version, plan, mode):
    if record["mode"] != mode or mode not in (*MODES, "sample", "live", "controls"):
        raise ValueError("Replay order changed")
    # The historical checker uses these names for the recording order.
    order = mode if mode in replay.MODES else "forward"
    if plan == "extra":
        prior.replay.validate(ts, dict(record, mode=order), version, plan, order)
        if any("decision" in r for r in record["results"]):
            raise ValueError("Unexpected signal in earlier policy")
    else:
        with patch.object(worker.scout, "SLOTS", BUDGET[plan]):
            replay.validate(ts, dict(record, mode=order), version, plan, order)


def execute(directory, ts, version, plan, mode):
    dest = directory / f"{plan}-{mode}.json"
    if dest.exists():
        raise FileExistsError(dest)
    rows = evaluate(ts[::-1] if mode == "reverse" else ts, plan)
    if mode == "reverse":
        rows.reverse()
    record = {"mode": mode, "manifest": version, "variant": plan, "results": rows}
    validate(ts, record, version, plan, mode)
    bench.save(dest, record)
    print(plan, mode, bench.summary(rows), flush=True)


def run(directory, plan, mode):
    data = dataset()
    if plan == "freeze":
        directory.mkdir(parents=True, exist_ok=False)
        bench.save(directory / "manifest.json", freeze(data))
        print({m: len(inputs(data, m)) for m in MODES}, flush=True)
        return
    execute(directory, inputs(data, mode), verify_inputs(directory, data), plan, mode)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("plan", choices=("freeze", *PLANS))
    p.add_argument("directory", type=Path)
    p.add_argument("mode", choices=MODES, nargs="?", default="fresh")
    a = p.parse_args()
    run(a.directory, a.plan, a.mode)
