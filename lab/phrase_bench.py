"""Matched spelling trials. One isolated serial ranking worker per process."""

import argparse
import json
from pathlib import Path
from unittest.mock import patch

from lab import long_bench as old
from lab import scene_bench as bench
from lab.initial_bench import digest
from lab.phrase_worker import PLANS
from lab.scene_set import ROOT, Lexicon, parse, prepare

MODES = ("forward", "reverse", "live", "controls")
NEW = 128


def pairs(lines):
    rows = [parse(s) for s in lines if s.strip()]
    if len(rows) != NEW:
        raise ValueError("Expected 64 pairs")
    used = set()
    for i, (a, b) in enumerate(zip(rows[::2], rows[1::2], strict=True)):
        key = a.primary.keys[1]
        if (
            a.partition != "run"
            or b.partition != "run"
            or a.after
            or b.after
            or key != b.primary.keys[1]
            or key in used
            or a.before == b.before
            or a.primary.word == b.primary.word
            or len(key) != (3 if i < 32 else 4)
            or set(key) & set("aeo")
            or a.group == b.group
        ):
            raise ValueError(f"Pair mismatch at {a.group}")
        used.add(key)
    return rows


def dataset():
    rows, trials, labels, controls, history = old.dataset()
    fresh = pairs((ROOT / "phrase_pairs.txt").read_text("utf8").splitlines())
    scenes = rows + fresh
    added = prepare(scenes, Lexicon.read_only(scenes), history)[-NEW * 3 :]
    if [t.case.group for t in added[::3]] != [s.group for s in fresh]:
        raise ValueError("Pair order changed")
    trials.extend(t for t in added if t.case.form == "initial")
    controls.extend(t for t in added if t.case.form != "initial")
    return scenes, trials, labels + ["pair3"] * 64 + ["pair4"] * 64, controls, history


def inputs(data, mode):
    return data[3][-2 * NEW :] if mode == "controls" else old.inputs(data, mode)


def freeze(data):
    info = old.freeze(data)
    for name in (
        "long_slots.py",
        "phrase_bench.py",
        "phrase_pairs.txt",
        "phrase_worker.py",
    ):
        info["hashes"][name] = digest(ROOT / name)
    info["inputs"] = {mode: bench.fingerprint(inputs(data, mode)) for mode in MODES}
    info["experiments"] = list(PLANS)
    return info


def evaluate(trials, plan):
    engines = []
    events = []
    measure = bench.measure

    def instrument(*args, **kwargs):
        import echo_dual
        from lab.phrase_worker import PhraseWorker

        class Traced(PhraseWorker):
            def _run(self, v, stop, key, ctx, q, after, *rest):
                self.event = {
                    "request": (key, ctx, after),
                    "best": {},
                    "offered": 0,
                    "reason": "bypass",
                }
                super()._run(v, stop, key, ctx, q, after, *rest)
                events.append(self.event)

            def trace(self, kinds, best, n, reason):
                self.event.update(
                    best={w: kinds[w] for w in best}, offered=n, reason=reason
                )

        def create():
            w = Traced(plan)
            w.phrase_trace = w.trace
            engines.append(w)
            return w

        with patch.object(echo_dual, "Background", create):
            return measure(*args, **kwargs)

    with patch.object(bench, "measure", instrument):
        hits = bench.evaluate(trials, "dual")
    if (
        len(engines) != 1
        or engines[0].probe_failures
        or engines[0].failures
        or any(
            getattr(engines[0], k) is not None for k in ("side", "fast", "expansion")
        )
    ):
        raise ValueError("Fallback or cleanup failure")
    if not events or events[0]["request"][0] != "shijie":
        raise ValueError("Missing warmup")
    for t, r, e in zip(trials, hits, events[1:], strict=True):
        c = t.case
        if e.pop("request") != (c.key, c.before[-64:], c.after[:12]):
            raise ValueError("Unexpected request")
        r.update(e)
    return hits


def validate(trials, run, version, plan, mode):
    bench.verify_run(trials, run, version, plan)
    if run["mode"] != mode:
        raise ValueError("Wrong replay mode")
    for t, r in zip(trials, run["results"], strict=True):
        short = len(t.case.key) == 3
        best, n, reason = r["best"], r["offered"], r["reason"]
        allowed = {"whole", "1+2", "2+1"} if short else {"whole", "2+2"}
        if (
            reason not in {"bypass", "search", "base", "lead", "partial"}
            or not old.target(t)
            and reason != "bypass"
            or reason == "base"
            and plan != "base"
            or plan == "base"
            and reason not in {"base", "bypass"}
            or reason in ("lead", "partial")
            and not (short and plan in ("lead", "both"))
            or n
            and reason != "search"
            or not 0 <= len(best) <= n <= (5 if short or plan == "wide" else 3)
            or len(best) != n
            and not (short and plan in ("agree", "both"))
            or any(
                len(w) != len(t.case.key) or tag not in allowed
                for w, tag in best.items()
            )
        ):
            raise ValueError(f"Invalid intervention on {t.case.group}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("plan", choices=("freeze", *PLANS))
    p.add_argument("directory", type=Path)
    p.add_argument("mode", choices=MODES, nargs="?", default="forward")
    a = p.parse_args()
    data = dataset()
    manifest = a.directory / "manifest.json"
    stamp = freeze(data)
    if a.plan == "freeze":
        a.directory.mkdir(parents=True, exist_ok=False)
        bench.save(manifest, stamp)
        print({k: len(inputs(data, k)) for k in MODES})
    else:
        if stamp != json.loads(manifest.read_text("utf8")):
            p.error("Frozen comparison changed")
        dest = a.directory / f"{a.plan}-{a.mode}.json"
        if dest.exists():
            p.error("Use a fresh output file")
        trials = inputs(data, a.mode)
        rev = a.mode == "reverse"
        hits = evaluate(trials[::-1] if rev else trials, a.plan)
        if rev:
            hits.reverse()
        run = {
            "mode": a.mode,
            "manifest": digest(manifest),
            "variant": a.plan,
            "results": hits,
        }
        validate(trials, run, digest(manifest), a.plan, a.mode)
        bench.save(dest, run)
        print(a.plan, a.mode, bench.summary(hits))
