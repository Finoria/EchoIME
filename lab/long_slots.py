"""Second round. Replay the same selections with dedicated whole-word slots."""

import argparse
import json
from pathlib import Path
from unittest.mock import patch

from lab import long_beam as beam
from lab import long_bench as runner
from lab import scene_bench as bench
from lab.initial_bench import digest

PLANS = {"narrow": "small", "split": "small", "wide": "join"}


def split(kinds, whole, mixed):
    if any(kinds[w] != "whole" for w in whole) or len(whole) > beam.PROPOSALS:
        raise ValueError("Invalid reserved words")
    return tuple(whole) + tuple(w for w in mixed if kinds[w] != "whole")[:2]


def append(page, weights, kinds, best, plan):
    if (
        plan != "guard"
        or len(best) > 5
        or len(best) != len(set(best))
        or not set(page).isdisjoint(best)
    ):
        raise ValueError("Unexpected slot allocation")
    # The first three slots use the original validator. Remaining joins use
    # exactly the same per-position compensation as the first three.
    words, prior = beam.append(page, weights, kinds, best[:3], plan)
    for w in best[3:]:
        if kinds[w] == "whole":
            raise ValueError("Whole word outside its reservation")
        prior[w] = 0.18 * len(words) - 1.95
        words.append(w)
    return words, prior


def evaluate(trials, experiment):
    measure = bench.measure

    def propose(model, lex, other, key, ctx, known, plan, stop):
        args = (model, lex, other, key, ctx, known)
        kinds, mixed = beam.propose(*args, PLANS[experiment], stop)
        if experiment == "narrow":
            return kinds, mixed
        if "whole" not in kinds.values():
            return kinds, mixed[:2]
        _, whole = beam.propose(*args, "whole", stop)
        return kinds, split(kinds, whole, mixed)

    def instrument(*args, **kwargs):
        from lab import long_worker

        with (
            patch.object(long_worker, "propose", propose),
            patch.object(long_worker, "append", append),
        ):
            return measure(*args, **kwargs)

    with patch.object(bench, "measure", instrument):
        return runner.evaluate(trials, "guard")


def validate(trials, run, version, plan, mode, refs):
    if run["mode"] != mode:
        raise ValueError("Slot input mismatch")
    bench.verify_run(trials, run, version, plan)
    for t, r in zip(trials, run["results"], strict=True):
        if not runner.target(t):
            if r["pool"] or r["original"] or r["best"] or r["existing"] or r["found"]:
                raise ValueError("Control affected")
            continue
        whole = refs["whole"][r["trial_id"]]["best"]
        mixed = refs[PLANS[plan]][r["trial_id"]]
        if any(r[k] != mixed[k] for k in ("original", "existing", "found", "pool")):
            raise ValueError("Source pool changed")
        expected = mixed["best"].copy()
        if plan != "narrow":
            kinds = whole | expected
            expected = {w: kinds[w] for w in split(kinds, whole, expected)}
        if list(expected.items()) != list(r["best"].items()):
            raise ValueError("Reservation changed")


def reference(directory, data):
    path = directory / "manifest.json"
    if runner.freeze(data) != json.loads(path.read_text("utf8")):
        raise ValueError("Frozen inputs changed")
    version = digest(path)
    stamp = {"manifest": version, "code": digest(Path(__file__)), "plans": PLANS}
    refs = {}
    for k in ("whole", "small", "join"):
        f = directory / f"{k}-forward.json"
        stamp[k] = digest(f)
        run = json.loads(f.read_text("utf8"))
        runner.validate(runner.inputs(data, "forward"), run, version, k, "forward")
        refs[k] = {r["trial_id"]: r for r in run["results"]}
    return stamp, refs


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("plan", choices=("freeze", *PLANS))
    p.add_argument("directory", type=Path)
    p.add_argument("mode", choices=runner.MODES, default="forward", nargs="?")
    a = p.parse_args()
    data = runner.dataset()
    stamp, refs = reference(a.directory, data)
    folder = a.directory / "slots"
    manifest = folder / "manifest.json"
    if a.plan == "freeze":
        folder.mkdir(exist_ok=False)
        bench.save(manifest, stamp)
        print("Slots frozen")
    else:
        if json.loads(manifest.read_text("utf8")) != stamp:
            p.error("Slot inputs changed")
        dest = folder / f"{a.plan}-{a.mode}.json"
        if dest.exists():
            p.error("Use a new file")
        trials = runner.inputs(data, a.mode)
        rev = a.mode == "reverse"
        hits = evaluate(trials[::-1] if rev else trials, a.plan)
        if rev:
            hits.reverse()
        run = {
            "manifest": digest(manifest),
            "variant": a.plan,
            "mode": a.mode,
            "results": hits,
        }
        validate(trials, run, digest(manifest), a.plan, a.mode, refs)
        bench.save(dest, run)
        print(a.plan, a.mode, bench.summary(hits))
