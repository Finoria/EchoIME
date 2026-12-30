"""Frozen, process-isolated synthetic initial-spelling comparisons."""

import argparse
import hashlib
import json
import sqlite3
from collections import Counter
from contextlib import ExitStack, closing
from pathlib import Path
from time import process_time
from types import SimpleNamespace
from unittest.mock import patch

from lab import scene_bench as bench
from lab.build_solo import DATA, DB
from lab.initial_pool import PLANS, choose
from lab.ranking_baseline import contrasts, corpus
from lab.scene_set import ROOT, Lexicon, Trial, load, parse, prepare


def dataset():
    previous, replay, history = load()
    fresh = [
        parse(line)
        for line in (ROOT / "initial_fresh.txt").read_text("utf8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    if not fresh or any(r.partition != "run" for r in fresh):
        raise ValueError("Expected only new runnable examples")
    scenes = previous + fresh
    rows = prepare(scenes, Lexicon.read_only(scenes), history)
    if rows[: len(replay)] != replay:
        raise ValueError("Legacy replay altered")
    legacy = corpus() + [c for p in ("pilot", "short", "reserve") for c in contrasts(p)]
    groups = {
        "r145": replay,
        "r146": rows[len(replay) :],
        "older": [Trial(c, (), (), "unknown") for c in legacy],
    }
    trials, labels = [], []
    for label, group in groups.items():
        for t in group:
            if t.case.form == "initial":
                labels.append(label)
                trials.append(t)
    controls = [
        t for group in groups.values() for t in group if t.case.form != "initial"
    ]
    return scenes, trials, labels, controls, history


def digest(file):
    with file.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def freeze(scenes, trials, labels, controls, history):
    from cassotis import BASE

    if not BASE:
        raise FileNotFoundError("Installed read-only dictionary unavailable")
    result = bench.manifest(scenes, trials, history)
    result["initial_batches"] = dict(Counter(labels))
    result["control_ids"] = bench.fingerprint(controls)
    result["control_size"] = len(controls)
    result["experiments"] = list(PLANS)
    sources = {
        "initial_pool": ROOT / "initial_pool.py",
        "initial_bench": ROOT / "initial_bench.py",
        "fresh": ROOT / "initial_fresh.txt",
        "installed_lexicon": BASE,
        "installed_readings": BASE.parent.parent / "char_lm/pinyin_readings.json",
    }
    result["hashes"].update({name: digest(path) for name, path in sources.items()})
    return result


def other_source(stack):
    db = stack.enter_context(
        closing(
            sqlite3.connect(
                DB.as_uri() + "?mode=ro&immutable=1", uri=True, check_same_thread=False
            )
        )
    )
    db.execute("PRAGMA query_only=ON")
    readings = json.loads((DATA / "char_lm/pinyin_readings.json").read_text("utf8"))
    return SimpleNamespace(db=db, readings=readings["readings"])


def evaluate(trials, plan):
    # Run once per process. Only the observer below sees the reference answer,
    # after the unlabelled candidate selection function has already returned.
    measure = bench.measure
    events = []
    usage = {"sampled_mib": 0}

    def instrument(*args, **kwargs):
        import echo_dual
        from bench import resident

        select = echo_dual.select
        with ExitStack() as stack:
            other = other_source(stack) if plan in ("side", "both", "wide") else None

            def record(expansion, fast, key, ctx, q, **params):
                if not events and key == "shijie" and ctx == "早上好":
                    return select(expansion, fast, key, ctx, q, **params)
                result, info = choose(
                    select, plan, other, expansion, fast, key, ctx, q, **params
                )
                case = trials[len(events)].case
                if (key, ctx) != (case.key, case.before[-64:]):
                    raise ValueError("Trace sequence mismatch")
                new, pool = (
                    info
                    if info is not None
                    else ((), set(q.words).union(expansion.extra(key)))
                )
                events.append(
                    {
                        "active": info is not None,
                        "added": len(new),
                        "pool": len(pool),
                        "finalists": len(result[0]),
                        "new_match": case.target in new,
                        "available": case.target in pool,
                        "passed": case.target in result[0],
                    }
                )
                if len(events) % 16 == 1 or len(events) == len(trials):
                    usage["sampled_mib"] = max(usage["sampled_mib"], resident())
                return result

            stack.enter_context(patch.object(echo_dual, "select", record))
            start = process_time()
            hits = measure(*args, **kwargs)
            usage["cpu_s"] = round(process_time() - start, 3)
            return hits

    with patch.object(bench, "measure", instrument):
        hits = bench.evaluate(trials, "dual")
    for hit, event in zip(hits, events, strict=True):
        hit.update(event)
    return hits, usage


def validate(trials, run, version, plan):
    bench.verify_run(trials, run, version, plan)
    for hit in run["results"]:
        if (
            (hit["rank"] and not hit["passed"])
            or (hit["passed"] and not hit["available"])
            or (hit["new_match"] and not hit["available"])
            or not 0 <= hit["added"] <= 192
            or (not hit["active"] and hit["added"])
            or (plan in ("dual", "extra") and hit["added"])
        ):
            raise ValueError("Inconsistent candidate trace")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["freeze", *PLANS])
    p.add_argument("directory", type=Path)
    p.add_argument("--controls", action="store_true")
    args = p.parse_args()
    data = dataset()
    frozen = freeze(*data)
    path = args.directory / "manifest.json"
    if args.action == "freeze":
        args.directory.mkdir(exist_ok=False, parents=True)
        bench.save(path, frozen)
        print(frozen["initial_batches"], frozen["control_size"], frozen["trials"])
        return
    if json.loads(path.read_text("utf8")) != frozen:
        p.error("Source or input changed after freeze")
    trials = data[3] if args.controls else data[1]
    suffix = "-controls.json" if args.controls else ".json"
    dest = args.directory / (args.action + suffix)
    if dest.exists():
        p.error("Output already exists")
    version = digest(path)
    hits, usage = evaluate(trials, args.action)
    run = {"manifest": version, "variant": args.action, "results": hits, "usage": usage}
    validate(trials, run, version, args.action)
    bench.save(dest, run)
    print(args.action, len(hits), usage)


if __name__ == "__main__":
    main()
