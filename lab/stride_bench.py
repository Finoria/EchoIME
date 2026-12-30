"""Independent r156 retest of the r155 four extra proposals. No role data or live editor input."""

import argparse
import json
import re
from pathlib import Path
from unittest.mock import patch

from lab import phrase_bench, phrase_worker
from lab import scene_bench as bench
from lab import scout_bench as prior
from lab import scout_replay as replay
from lab.initial_bench import digest
from lab.scene_set import ROOT, Lexicon, parse, prepare

NEW = 384
PLANS = ("review", "extra")
MODES = ("fresh", "controls", "forward", "reverse", "live")
GROUPS = ("daily", "tech", "spoken", "mid", "fiction", "work")


def scenes(lines):
    fresh, labels = [], []
    for i, line in enumerate(lines):
        value, right = line.rsplit(" ", 1)
        r = parse(value)
        section = i % 192 // 32
        if (
            r.group != "DTLLLD"[section] + str(2401 + i)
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
            raise ValueError(f"Invalid stride input at line {i + 1}")
        fresh.append(r)
        labels.append(GROUPS[section])
    if len(fresh) != NEW:
        raise ValueError("Incomplete fresh group")
    return fresh, labels


def dataset():
    rows, trials, labels, controls, history = prior.dataset()
    fresh, groups = scenes((ROOT / "stride_fresh.txt").read_text("utf8").splitlines())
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
        "scout_worker.py",
        "scout_replay.py",
        "stride_bench.py",
        "stride_fresh.txt",
    ):
        stamp["hashes"][name] = digest(ROOT / name)
    stamp["inputs"] = {mode: bench.fingerprint(inputs(data, mode)) for mode in MODES}
    stamp["experiments"] = list(PLANS)
    return stamp


def verify_inputs(directory, data):
    path = directory / "manifest.json"
    if json.loads(path.read_text("utf8")) != freeze(data):
        raise ValueError("Changed implementation or inputs")
    return digest(path)


def validate(ts, record, version, plan, mode):
    if (
        mode not in ("fresh", "controls")
        or plan not in PLANS
        or mode == "controls"
        and plan != "review"
    ):
        raise ValueError("Invalid baseline")
    if plan == "review":
        prior.validate(ts, record, version, plan, mode)
        return
    # Keep the r155 validator intact; this sample is a forward replay of only the fresh cases.
    if record["mode"] != mode:
        raise ValueError("Wrong sample")
    replay.validate(ts, dict(record, mode="forward"), version, plan, "forward")


def evaluate(ts, search):
    with (
        patch.object(phrase_worker, "PhraseWorker", replay.baseline.Measured),
        patch.object(replay.previous, "tails", search),
    ):
        return phrase_bench.evaluate(ts, "review")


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
    search = replay.worker.Search("extra") if plan == "extra" else replay.worker.tails
    record = {
        "mode": mode,
        "manifest": version,
        "variant": plan,
        "results": evaluate(ts, search),
    }
    validate(ts, record, version, plan, mode)
    bench.save(dest, record)
    print(plan, mode, bench.summary(record["results"]), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("plan", choices=("freeze", *PLANS))
    p.add_argument("directory", type=Path)
    p.add_argument("mode", choices=("fresh", "controls"), nargs="?", default="fresh")
    a = p.parse_args()
    run(a.directory, a.plan, a.mode)
