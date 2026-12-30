"""Compare r152 strategies in individual offline processes with temporary profiles."""

import argparse
import json
import re
from pathlib import Path
from unittest.mock import patch

from lab import phrase_bench as old
from lab import phrase_worker
from lab import scene_bench as bench
from lab.initial_bench import digest
from lab.scene_set import ROOT, Lexicon, parse, prepare
from lab.spoken_tail import LIMIT
from lab.spoken_worker import PLANS, SpokenWorker

NEW = 128
MODES = ("forward", "reverse", "live", "controls")


def scenes(lines):
    rows = []
    labels = []
    for i, line in enumerate(lines):
        trial, rest = line.rsplit(" ", 1)
        r = parse(trial)
        if (
            r.partition != "run"
            or r.after
            or len(r.primary.word) != (3 if i < 64 else 4)
            or set(r.primary.keys[1]) & set("aeo")
            or not re.fullmatch(r"-|[一-鿿]{1,18}", rest)
            or r.group != "L" + str(1301 + i)
        ):
            raise ValueError(f"Malformed spoken input {r.group}")
        rows.append(r)
        # Only this label is retained. Never pass the author's intended
        # continuation as a right context, training sample or query feature.
        labels.append("end" if rest == "-" else "mid")
    if len(rows) != NEW or labels.count("end") != 48:
        raise ValueError("Unbalanced spoken inputs")
    return rows, labels


def dataset():
    rows, trials, labels, controls, history = old.dataset()
    fresh, groups = scenes((ROOT / "spoken_fresh.txt").read_text("utf8").splitlines())
    rows = rows + fresh
    added = prepare(rows, Lexicon.read_only(rows), history)[-NEW * 3 :]
    if [t.case.group for t in added[::3]] != [r.group for r in fresh]:
        raise ValueError("Input order mismatch")
    trials.extend(t for t in added if t.case.form == "initial")
    controls.extend(t for t in added if t.case.form != "initial")
    return rows, trials, labels + groups, controls, history


def inputs(data, mode):
    if mode == "controls":
        return data[3][-2 * NEW :]
    return old.inputs(data, mode)


def freeze(data):
    info = old.freeze(data)
    for name in (
        "phrase_vote.py",
        "spoken_tail.py",
        "spoken_worker.py",
        "spoken_bench.py",
        "spoken_fresh.txt",
    ):
        info["hashes"][name] = digest(ROOT / name)
    info["inputs"] = {m: bench.fingerprint(inputs(data, m)) for m in MODES}
    info["experiments"] = list(PLANS)
    return info


def validate(ts, run, version, plan, mode):
    bench.verify_run(ts, run, version, plan)
    if run["mode"] != mode:
        raise ValueError("Mode changed")
    for t, r in zip(ts, run["results"], strict=True):
        c = t.case
        reason, best = r["reason"], r["best"]
        added = sum(k in ("suffix", "chars") for k in best.values())
        tags = {"whole", "suffix", "chars"} | (
            {"1+2", "2+1"} if len(c.key) == 3 else {"2+2"}
        )
        if (
            reason
            not in ("bypass", "partial", "search", "keep", "release", "review", "pause")
            or not old.old.target(t)
            and reason != "bypass"
            or reason in ("bypass", "partial")
            and best
            or reason in ("keep", "release")
            and (len(c.key) != 3 or not best)
            or reason == "keep"
            and r["first"] in best
            or reason == "release"
            and (plan == "vote" or r["first"] not in best)
            or reason == "pause"
            and plan not in ("pause", "mix")
            or r["offered"] != len(best)
            or added > LIMIT
            or added
            and plan not in ("tail", "mix")
            or len(best) - added > (5 if len(c.key) == 3 else 3)
            or any(tag not in tags or len(w) != len(c.key) for w, tag in best.items())
        ):
            raise ValueError(f"Bad route for {c.group}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("plan", choices=("freeze", *PLANS))
    p.add_argument("directory", type=Path)
    p.add_argument("mode", choices=MODES, nargs="?", default="forward")
    a = p.parse_args()
    data = dataset()
    stamp = freeze(data)
    path = a.directory / "manifest.json"
    if a.plan == "freeze":
        a.directory.mkdir(parents=True, exist_ok=False)
        bench.save(path, stamp)
        print({k: len(inputs(data, k)) for k in MODES})
    else:
        if stamp != json.loads(path.read_text("utf8")):
            p.error("Benchmark changed")
        dest = a.directory / f"{a.plan}-{a.mode}.json"
        if dest.exists():
            p.error("Use a new destination")
        ts = inputs(data, a.mode)
        reverse = a.mode == "reverse"
        with patch.object(phrase_worker, "PhraseWorker", SpokenWorker):
            hits = old.evaluate(ts[::-1] if reverse else ts, a.plan)
        if reverse:
            hits.reverse()
        run = {
            "results": hits,
            "mode": a.mode,
            "manifest": digest(path),
            "variant": a.plan,
        }
        validate(ts, run, digest(path), a.plan, a.mode)
        bench.save(dest, run)
        print(a.plan, a.mode, bench.summary(hits))
