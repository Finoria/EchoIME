"""Offline r150 comparison. Only one ranking worker per process."""

import argparse
import json
from pathlib import Path
from unittest.mock import patch

from lab import end_bench as previous
from lab import scene_bench as bench
from lab.initial_bench import digest
from lab.long_beam import PLANS, PROPOSALS
from lab.scene_set import ROOT, Lexicon, parse, prepare

MODES = ("forward", "reverse", "controls", "live")


def dataset():
    old, trials, labels, controls, history = previous.dataset()
    fresh = [
        parse(s)
        for s in (ROOT / "long_fresh.txt").read_text("utf8").splitlines()
        if s.strip()
    ]
    groups = ["three"] * 64 + ["four"] * 64
    for r, g in zip(fresh, groups, strict=True):
        if (
            r.partition != "run"
            or r.after
            or len(r.primary.word) != (3 if g == "three" else 4)
            or set(r.primary.keys[1]) & set("aeo")
        ):
            raise ValueError(f"Invalid long initial {r.group}")
    scenes = old + fresh
    added = prepare(scenes, Lexicon.read_only(scenes), history)[-3 * len(fresh) :]
    if [t.case.group for t in added[::3]] != [s.group for s in fresh]:
        raise ValueError("Changed run order")
    trials.extend(t for t in added if t.case.form == "initial")
    controls.extend(t for t in added if t.case.form != "initial")
    return scenes, trials, labels + groups, controls, history


def target(t):
    return t.case.form == "initial" and not t.case.after and len(t.case.key) in (3, 4)


def inputs(data, mode):
    if mode == "controls":
        return data[3][-256:]
    if mode == "live":
        out = []
        for i, t in enumerate(data[1]):
            left, right = data[3][i * 2 : i * 2 + 2]
            if left.case.group != t.case.group or right.case.group != t.case.group:
                raise ValueError("Control order mismatch")
            out.extend((left, t, right))
        return out
    return [t for t in data[1] if target(t)]


def freeze(data):
    info = previous.freeze(data)
    for name in (
        "end_worker.py",
        "long_fresh.txt",
        "long_beam.py",
        "long_worker.py",
        "long_bench.py",
    ):
        info["hashes"][name] = digest(ROOT / name)
    info["experiments"] = list(PLANS)
    info.pop("inside")
    info["inputs"] = {m: bench.fingerprint(inputs(data, m)) for m in MODES}
    return info


def evaluate(trials, plan):
    events = []
    engines = []
    measure = bench.measure

    def instrument(*args, **kwargs):
        import echo_dual
        from lab.long_worker import LongWorker

        class Traced(LongWorker):
            def _run(self, v, stop, key, ctx, q, after, *rest):
                self.event = {
                    "key": key,
                    "ctx": ctx,
                    "after": after,
                    "old": (),
                    "kinds": {},
                    "best": (),
                }
                super()._run(v, stop, key, ctx, q, after, *rest)
                events.append(self.event)

            def capture_event(self, key, ctx, old, kinds, best):
                self.event.update(old=old, kinds=kinds, best=best)

        def create():
            worker = Traced(plan)
            worker.trace = worker.capture_event
            engines.append(worker)
            return worker

        with patch.object(echo_dual, "Background", create):
            return measure(*args, **kwargs)

    with patch.object(bench, "measure", instrument):
        hits = bench.evaluate(trials, "dual")
    if (
        len(engines) != 1
        or engines[0].probe_failures
        or engines[0].composition_failures
        or any(
            getattr(engines[0], k) is not None for k in ("side", "fast", "expansion")
        )
    ):
        raise ValueError("Fallback or cleanup failure")
    if not events or events[0]["key"] != "shijie":
        raise ValueError("Warmup missing")
    for t, r, e in zip(trials, hits, events[1:], strict=True):
        c = t.case
        if (e["key"], e["ctx"], e["after"]) != (c.key, c.before[-64:], c.after[:12]):
            raise ValueError("Request order changed")
        old, kinds, best = e["old"], e["kinds"], e["best"]
        r.update(
            original=len(old),
            existing=c.target in old,
            pool=len(kinds),
            found=kinds.get(c.target, ""),
            best={w: kinds[w] for w in best},
        )
    return hits


def validate(trials, run, version, plan, mode):
    if run["mode"] != mode:
        raise ValueError("Wrong mode")
    bench.verify_run(trials, run, version, plan)
    for t, r in zip(trials, run["results"], strict=True):
        n, existing, pool, found, best = (
            r[k] for k in ("original", "existing", "pool", "found", "best")
        )
        tags = (
            {"whole"}
            if plan == "whole"
            else {"whole", "2+2"}
            if len(t.case.key) == 4
            else {"whole", "1+2", "2+1"}
        )
        if (
            not 0 <= n <= 24
            or (n and not target(t))
            or (existing and (not n or found))
            or (pool and (not n or plan == "base"))
            or (found and (not pool or found not in tags))
            or len(best) != min(PROPOSALS, pool)
            or not set(best.values()) <= tags
            or any(len(w) != len(t.case.key) for w in best)
            or (t.case.target in best and best[t.case.target] != found)
            or (n and r["rank"] and not (existing or t.case.target in best))
        ):
            raise ValueError(f"Bad trace for {t.case.group}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", choices=("freeze", *PLANS))
    parser.add_argument("directory", type=Path)
    parser.add_argument("mode", choices=MODES, nargs="?", default="forward")
    a = parser.parse_args()
    data = dataset()
    stamp = freeze(data)
    path = a.directory / "manifest.json"
    if a.plan == "freeze":
        a.directory.mkdir(parents=True, exist_ok=False)
        bench.save(path, stamp)
        print({k: len(inputs(data, k)) for k in MODES})
        return
    if stamp != json.loads(path.read_text("utf8")):
        parser.error("Frozen inputs changed")
    dest = a.directory / f"{a.plan}-{a.mode}.json"
    if dest.exists():
        parser.error("Use a new output")
    version = digest(path)
    trials = inputs(data, a.mode)
    rev = a.mode == "reverse"
    hits = evaluate(trials[::-1] if rev else trials, a.plan)
    if rev:
        hits.reverse()
    record = {"variant": a.plan, "manifest": version, "mode": a.mode, "results": hits}
    validate(trials, record, version, a.plan, a.mode)
    bench.save(dest, record)
    print(a.plan, a.mode, bench.summary(hits), sum(bool(h["best"]) for h in hits))


if __name__ == "__main__":
    main()
