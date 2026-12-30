"""Compare per-request suffix policies on frozen synthetic inputs, in isolated processes."""

import argparse
import json
from pathlib import Path
from unittest.mock import patch

from lab import phrase_worker
from lab import spoken_bench as prior
from lab.initial_bench import digest
from lab.scene_set import ROOT, Lexicon, parse, prepare
from lab.spoken_worker import SpokenWorker

PLANS = ("duel", "tail", "gate", "compact", "wide", "auto")
NEW = 128
MODES = prior.MODES


def scenes(lines):
    fresh, labels = [], []
    for i, line in enumerate(lines):
        before, rest = line.rsplit(" ", 1)
        row = parse(before)
        if (
            row.group != f"L{1429 + i}"
            or row.partition != "run"
            or row.after
            or len(row.primary.word) != (3 if i < 64 else 4)
            or row.synonyms
            or row.intents
            or set(row.primary.keys[1]) & set("aeo")
            or rest != "-"
            and not (1 <= len(rest) <= 18 and all("一" <= ch <= "鿿" for ch in rest))
        ):
            raise ValueError(f"Invalid spoken case {i}")
        fresh.append(row)
        labels.append("end" if rest == "-" else "mid")
    if len(labels) != NEW or any(
        labels[i : i + 64].count("end") != 24 for i in (0, 64)
    ):
        raise ValueError("Invalid spoken strata")
    return fresh, labels


def dataset():
    rows, trials, labels, controls, history = prior.dataset()
    fresh, kinds = scenes((ROOT / "select_fresh.txt").read_text("utf8").splitlines())
    rows = rows + fresh
    added = prepare(rows, Lexicon.read_only(rows), history)[-NEW * 3 :]
    if [t.case.group for t in added[::3]] != [r.group for r in fresh]:
        raise ValueError("Unexpected input order")
    trials.extend(t for t in added if t.case.form == "initial")
    controls.extend(t for t in added if t.case.form != "initial")
    return rows, trials, labels + kinds, controls, history


def inputs(data, mode):
    return (
        data[3][-2 * NEW :] if mode == "controls" else prior.old.old.inputs(data, mode)
    )


def freeze(data):
    info = prior.freeze(data)
    for name in ("select_fresh.txt", "select_bench.py"):
        info["hashes"][name] = digest(ROOT / name)
    info["experiments"] = list(PLANS)
    info["inputs"] = {m: prior.bench.fingerprint(inputs(data, m)) for m in MODES}
    return info


def implementation(plan):
    return digest(
        ROOT / ("spoken_worker.py" if plan in PLANS[:2] else "select_worker.py")
    )


def validate(ts, run, version, plan, mode):
    if run["implementation"] != implementation(plan):
        raise ValueError("Worker changed")
    if plan in PLANS[:2]:
        prior.validate(ts, run, version, plan, mode)
    else:
        validate_extra(ts, run, version, plan, mode)


def validate_extra(ts, run, version, plan, mode):
    from lab.select_worker import validate_routes

    prior.bench.verify_run(ts, run, version, plan)
    if run["mode"] != mode:
        raise ValueError("Replay mismatch")
    validate_routes(ts, run["results"], plan)


def run_experiment(plan, directory, mode):
    data = dataset()
    stamp = freeze(data)
    manifest = directory / "manifest.json"
    if plan == "freeze":
        directory.mkdir(parents=True, exist_ok=False)
        prior.bench.save(manifest, stamp)
        print({m: len(inputs(data, m)) for m in MODES})
        return
    if json.loads(manifest.read_text("utf8")) != stamp:
        raise ValueError("Changed benchmark")
    dest = directory / f"{plan}-{mode}.json"
    if dest.exists():
        raise ValueError("Provide an unused output path")
    worker = SpokenWorker
    if plan not in PLANS[:2]:
        from lab.select_worker import SelectWorker

        worker = SelectWorker
    ts = inputs(data, mode)
    reverse = mode == "reverse"
    version = digest(manifest)
    code = implementation(plan)
    with patch.object(phrase_worker, "PhraseWorker", worker):
        hits = prior.old.evaluate(ts[::-1] if reverse else ts, plan)
    if reverse:
        hits.reverse()
    run = {
        "results": hits,
        "mode": mode,
        "manifest": version,
        "variant": plan,
        "implementation": code,
    }
    validate(ts, run, version, plan, mode)
    prior.bench.save(dest, run)
    print(plan, mode, prior.bench.summary(hits), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("plan", choices=("freeze", *PLANS))
    p.add_argument("directory", type=Path)
    p.add_argument("mode", choices=MODES, nargs="?", default="forward")
    args = p.parse_args()
    run_experiment(args.plan, args.directory, args.mode)
