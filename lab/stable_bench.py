"""Isolated comparisons of the anchored initial ranker. Run as a module."""

import argparse
import json
from collections import Counter
from pathlib import Path
from time import process_time
from unittest.mock import patch

from lab import initial_bench as previous
from lab import scene_bench as bench
from lab.scene_set import ROOT, Lexicon, parse, prepare

PLANS = ("dual", "protect", "fixed", "two", "demand")


def read_fresh():
    fresh = [
        parse(line)
        for line in (ROOT / "stable_fresh.txt").read_text("utf8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    if len(fresh) != 120 or any(r.partition != "run" for r in fresh):
        raise ValueError("Unexpected batch")
    keys = set()
    for i in range(0, 48, 2):
        left, right = [r.primary for r in fresh[i : i + 2]]
        key = left.keys[1]
        if len(key) != 2 or key != right.keys[1] or key in keys:
            raise ValueError("Each contrast needs its own shared two-letter key")
        keys.add(key)
    if any(not 3 <= len(r.primary.word) <= 5 for r in fresh[48:]):
        raise ValueError("Expected 3 to 5 characters after contrast pairs")
    return fresh


def dataset():
    rows, trials, labels, controls, history = previous.dataset()
    fresh = read_fresh()
    scenes = rows + fresh
    all_items = prepare(scenes, Lexicon.read_only(scenes), history)
    new = all_items[-3 * len(fresh) :]
    if [t.case.group for t in new[::3]] != [r.group for r in fresh]:
        raise ValueError("Unexpected partition or order")
    trials += [t for t in new if t.case.form == "initial"]
    labels += ["pairs"] * 48 + ["phrases"] * 72
    controls += [t for t in new if t.case.form != "initial"]
    return scenes, trials, labels, controls, history


def freeze(data):
    stamp = previous.freeze(*data)
    stamp["experiments"] = list(PLANS)
    for filename in (
        "initial_protect.py",
        "initial_right.py",
        "stable_initial.py",
        "stable_bench.py",
        "stable_fresh.txt",
    ):
        stamp["hashes"][filename] = previous.digest(ROOT / filename)
    stamp["group_order"] = data[2]
    return stamp


def evaluate(trials, plan):
    measure = bench.measure
    events = []
    usage = {"mib": 0}

    def instrument(*args, **kwargs):
        import echo_dual
        from bench import resident
        from lab.stable_initial import POLICIES, StableInitial

        def observe(state, n, added):
            events.append((state, n, added))
            if len(events) % 16 == 2 or len(events) == len(trials) + 1:
                usage["mib"] = max(usage["mib"], resident())

        def factory():
            return StableInitial(POLICIES[plan], observe)

        with patch.object(echo_dual, "Background", factory):
            start = process_time()
            result = measure(*args, **kwargs)
            usage["cpu_s"] = round(process_time() - start, 3)
            return result

    with patch.object(bench, "measure", instrument):
        hits = bench.evaluate(trials, "dual")
    if not events or events[0] != ("bypass", 0, 0):
        raise ValueError("Missing warmup")
    for hit, (state, n, added) in zip(hits, events[1:], strict=True):
        hit.update(state=state, original=n, added=added)
    return hits, usage


def validate(trials, run, version, plan, controls=False):
    bench.verify_run(trials, run, version, plan)
    cap = {"dual": 0, "protect": 6, "fixed": 6, "two": 2, "demand": 2}[plan]
    for row in run["results"]:
        n, k, state = row["original"], row["added"], row["state"]
        if (
            state not in {"bypass", "original", "empty", "lead", "append"}
            or (state == "lead" and plan != "demand")
            or (state == "append") != bool(k)
            or not 0 <= k <= cap
            or n < 0
            or n + k > 24
            or (k and n < 2)
            or (controls and state != "bypass")
            or (state == "bypass" and n)
        ):
            raise ValueError("Invalid candidate counts or intervention")


def run_id(plan, control, reverse):
    return (
        plan
        + ("-controls" if control else "")
        + ("-reverse" if reverse else "")
        + ".json"
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=("freeze", *PLANS))
    p.add_argument("directory", type=Path)
    p.add_argument("--controls", action="store_true")
    p.add_argument("--reverse", action="store_true")
    args = p.parse_args()
    data = dataset()
    stamp = freeze(data)
    path = args.directory / "manifest.json"
    if args.action == "freeze":
        args.directory.mkdir(exist_ok=False, parents=True)
        bench.save(path, stamp)
        print(stamp["initial_batches"], stamp["control_size"], stamp["trials"])
        return
    if json.loads(path.read_text("utf8")) != stamp:
        p.error("Frozen inputs changed")
    version = previous.digest(path)
    trials = data[3] if args.controls else data[1]
    dest = args.directory / run_id(args.action, args.controls, args.reverse)
    if dest.exists():
        p.error("Refusing to overwrite a prior run")
    results, usage = evaluate(trials[::-1] if args.reverse else trials, args.action)
    if args.reverse:
        results.reverse()
    run = {
        "manifest": version,
        "variant": args.action,
        "reverse": args.reverse,
        "results": results,
        "usage": usage,
    }
    validate(trials, run, version, args.action, args.controls)
    bench.save(dest, run)
    print(args.action, len(results), usage, Counter(r["state"] for r in results))


if __name__ == "__main__":
    main()
