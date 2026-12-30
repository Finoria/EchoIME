"""Follow-up to the frozen r146 comparison. Keep the original finalist list intact."""

import argparse
import json
import math
from pathlib import Path
from unittest.mock import patch

from lab import initial_bench as runner
from lab import initial_pool as initial
from lab import scene_bench as bench
from lab.expand import penalty

NAME = "protect"


def append_best(page, weights, new, start, scores):
    if set(new) != scores.keys() or not all(map(math.isfinite, scores.values())):
        raise ValueError("Incomplete supplement scores")
    if not set(page).isdisjoint(new) or len(set(new)) != len(new):
        raise ValueError("Duplicate supplement")
    room = min(initial.RESCUE, max(0, 24 - len(page)))

    # Compare with the same dictionary prior the concatenated pool would use.
    def prior(i):
        return penalty(start + i, True)

    def value(i):
        word = new[i]
        return max(-6, scores[word] / len(word)) - prior(i)

    result, adjusted = list(page), dict(weights)
    for i in sorted(range(len(new)), key=value, reverse=True)[:room]:
        word = new[i]
        adjusted[word] = 0.18 * len(result) - prior(i)
        result.append(word)
    return result, adjusted


def anchored(select, plan, other, expansion, fast, key, ctx, q, **params):
    if plan != "both":
        raise ValueError("Expected both supplementary sources")
    # Finish the original shortlist before scoring any new candidates.
    selected, info = initial.choose(
        select, "dual", None, expansion, fast, key, ctx, q, **params
    )
    if info is None:
        return selected, None
    _, pool = info
    new = initial.additions(plan, expansion.lex, other, key, pool)
    if new and len(selected[0]) < 24:
        selected = append_best(*selected, new, len(pool), fast.score(ctx[-64:], new))
    return selected, (new, [*pool, *new])


def check_reference(directory, data):
    path = directory / "manifest.json"
    if runner.freeze(*data) != json.loads(path.read_text("utf8")):
        raise ValueError("Original experiment changed")
    return {
        "reference": runner.digest(path),
        "followup": runner.digest(Path(__file__)),
        "supplement": NAME,
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=("freeze", NAME, "dual"))
    p.add_argument("directory", type=Path)
    p.add_argument("--controls", action="store_true")
    args = p.parse_args()
    data = runner.dataset()
    stamp = check_reference(args.directory, data)
    path = args.directory / "followup.json"
    if args.action == "freeze":
        bench.save(path, stamp)
        return
    if json.loads(path.read_text("utf8")) != stamp:
        p.error("Follow-up changed after freeze")
    suffix = "-controls.json" if args.controls else ".json"
    prefix = "repeat" if args.action == "dual" else NAME
    dest = args.directory / (prefix + suffix)
    if dest.exists():
        p.error("Output already exists")
    trials = data[3] if args.controls else data[1]
    if args.action == NAME:
        with patch.object(runner, "choose", anchored):
            hits, usage = runner.evaluate(trials, "both")
    else:
        hits, usage = runner.evaluate(trials, "dual")
    version = runner.digest(path)
    run = {"manifest": version, "variant": args.action, "results": hits, "usage": usage}
    runner.validate(trials, run, version, args.action)
    bench.save(dest, run)
    print(args.action, len(hits), usage)


if __name__ == "__main__":
    main()
