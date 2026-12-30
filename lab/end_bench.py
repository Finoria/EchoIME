"""Run each r149 variant in a separate offline Python process."""

import argparse
import json
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from lab import pair_bench as previous
from lab import pair_joint
from lab import scene_bench as bench
from lab.end_rank import PLANS, PROBE, append, extras
from lab.initial_bench import digest
from lab.scene_set import ROOT, Lexicon, parse, prepare

INSIDE = ("two", "relax", "joint", "joint_tail")
GROUPS = {
    "short": 32,
    "long": 32,
    "same": 24,
    "different": 24,
    "other": 48,
    "cue": 24,
    "weak": 24,
}


def fresh_scenes():
    fresh = [
        parse(s)
        for s in (ROOT / "end_fresh.txt").read_text("utf8").splitlines()
        if s.strip() and not s.lstrip().startswith("#")
    ]
    groups = [g for g, n in GROUPS.items() for _ in range(n)]
    for r, g in zip(fresh, groups, strict=True):
        if (
            r.partition != "run"
            or bool(r.after) != (g in ("cue", "weak"))
            or (g == "short" and len(r.before) > 6)
            or (g == "long" and len(r.before) <= 6)
        ):
            raise ValueError(f"Unexpected scene {r.group}")
    for i in range(64, 112, 2):
        a, b = fresh[i : i + 2]
        if (
            a.primary.keys[1] != b.primary.keys[1]
            or (a.primary.keys[0] == b.primary.keys[0]) != (groups[i] == "same")
            or a.before == b.before
            or a.primary.word == b.primary.word
        ):
            raise ValueError(f"Invalid contrast {a.group}")
    return fresh, groups


def dataset():
    rows, trials, labels, controls, history = previous.dataset()
    fresh, groups = fresh_scenes()
    scenes = rows + fresh
    added = prepare(scenes, Lexicon.read_only(scenes), history)[-3 * len(fresh) :]
    if [t.case.group for t in added[::3]] != [s.group for s in fresh]:
        raise ValueError("Bad trial order")
    trials.extend(t for t in added if t.case.form == "initial")
    controls.extend(t for t in added if t.case.form != "initial")
    return scenes, trials, labels + groups, controls, history


def inputs(data, mode):
    if mode == "controls":
        return data[3]
    if mode == "inside":
        return [
            t for t, g in zip(data[1], data[2], strict=True) if g in ("cue", "weak")
        ]
    return [t for t in data[1] if bool(t.case.after) == (mode == "guard")]


def freeze(data):
    info = previous.freeze(data)
    for name in ("end_fresh.txt", "end_bench.py", "end_rank.py", "pair_joint.py"):
        info["hashes"][name] = digest(ROOT / name)
    info["experiments"] = list(PLANS)
    info["inside"] = list(INSIDE)
    info["inputs"] = {
        k: bench.fingerprint(inputs(data, k))
        for k in ("forward", "guard", "inside", "controls")
    }
    return info


def evaluate(trials, plan):
    # The scope is the disposable serial worker. Never change an installed engine.
    events = []
    measure = bench.measure

    def instrument(*args, **kwargs):
        from lab import stable_initial as live

        run, extend = live.StableInitial._run, live.extend
        event = {}

        def capture(engine, version, stop, key, ctx, q, after, *rest):
            event.clear()
            event.update(key=key, ctx=ctx, after=after, extra=(), probes=0)
            run(engine, version, stop, key, ctx, q, after, *rest)
            events.append(event.copy())

        def select(policy, expansion, fast, source, key, ctx, q, stop):
            scores = {}

            def score(before, batch):
                values = fast.score(before, batch)
                scores.update((w, values[w]) for w in batch)
                return values

            words, weights, n, state = extend(
                policy,
                expansion,
                SimpleNamespace(score=score),
                source,
                key,
                ctx,
                q,
                stop,
            )
            if 2 <= n < 24 and not event["after"]:
                # The initial pass uses ordered q + expansion, the supplement pass
                # appends disjoint words. Use batch order, not model dict order.
                pool = list(dict.fromkeys([*q.words, *expansion.extra(key), *scores]))
                more, probes = extras(
                    plan, key, event["after"], words, pool, scores, fast, stop
                )
                words, weights = append(words, weights, more)
                event.update(extra=tuple(w for w, _ in more), probes=probes)
                if more:
                    state = "append"
            return words, weights, n, state

        with (
            patch.object(live.StableInitial, "_run", capture),
            patch.object(live, "extend", select),
        ):
            return measure(*args, **kwargs)

    with patch.object(bench, "measure", instrument):
        hits, usage = previous.stable.evaluate(trials, "two")
    if not events or events[0]["key"] != "shijie":
        raise ValueError("Missing warmup")
    for t, r, e in zip(trials, hits, events[1:], strict=True):
        c = t.case
        if (e["key"], e["ctx"], e["after"]) != (c.key, c.before[-64:], c.after[:12]):
            raise ValueError("Request order changed")
        r.update(
            rescued=len(e["extra"]),
            probes=e["probes"],
            picked=c.target in e["extra"],
            novel=[w for w in e["extra"] if w in r["candidates"]],
        )
    return hits, usage


def validate(trials, run, version, plan, mode):
    if run["mode"] != mode:
        raise ValueError("Mode mismatch")
    if mode == "inside":
        if plan in pair_joint.FOLLOW:
            pair_joint.validate(trials, run, version, plan, mode)
        else:
            previous.validate(trials, run, version, plan, mode)
        return
    bench.verify_run(trials, run, version, plan)
    for t, r in zip(trials, run["results"], strict=True):
        k, p, n, s = r["rescued"], r["probes"], r["original"], r["state"]
        unseen = r["novel"]
        if (
            s not in {"bypass", "original", "append", "empty"}
            or not 0 <= k <= PLANS[plan]
            or not k <= r["added"] <= k + 2
            or n < 0
            or n + r["added"] > 24
            or (s == "append") != bool(r["added"])
            or (r["added"] and n < 2)
            or not 0 <= p <= PROBE
            or (p > 0) != (plan in ("lift", "one") and k > 0)
            or (p and p < k)
            or (k and (t.case.after or t.case.form != "initial"))
            or (s == "bypass" and n)
            or (mode == "controls" and s != "bypass")
            or len(set(unseen)) != len(unseen)
            or len(unseen) > k
            or not set(unseen) <= set(r["candidates"])
            or (r["picked"] and not k)
            or (r["picked"] and r["rank"] and t.case.target not in unseen)
            or (not r["picked"] and t.case.target in unseen)
        ):
            raise ValueError(f"Invalid end trace {t.case.group}")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "action", choices=("freeze", *PLANS, *[k for k in INSIDE if k not in PLANS])
    )
    p.add_argument("directory", type=Path)
    p.add_argument(
        "mode",
        nargs="?",
        choices=("forward", "reverse", "guard", "inside", "controls"),
        default="forward",
    )
    a = p.parse_args()
    data = dataset()
    stamp = freeze(data)
    path = a.directory / "manifest.json"
    if a.action == "freeze":
        a.directory.mkdir(parents=True, exist_ok=False)
        bench.save(path, stamp)
        print(stamp["counts"], [(k, len(inputs(data, k))) for k in stamp["inputs"]])
        return
    if a.action not in (INSIDE if a.mode == "inside" else PLANS):
        p.error("Wrong experiment")
    if stamp != json.loads(path.read_text("utf8")):
        p.error("Frozen inputs changed")
    dest = a.directory / f"{a.action}-{a.mode}.json"
    if dest.exists():
        p.error("Use a new destination")
    version = digest(path)
    trials = inputs(data, a.mode)
    reverse = a.mode == "reverse"
    if a.mode == "inside":
        impl = pair_joint if a.action in pair_joint.FOLLOW else previous
        hits, usage = impl.evaluate(trials, a.action)
    else:
        hits, usage = evaluate(trials[::-1] if reverse else trials, a.action)
    if reverse:
        hits.reverse()
    record = {
        "variant": a.action,
        "manifest": version,
        "mode": a.mode,
        "results": hits,
        "usage": usage,
    }
    validate(trials, record, version, a.action, a.mode)
    bench.save(dest, record)
    print(
        a.action,
        a.mode,
        bench.summary(hits),
        usage,
        Counter(r["rescued"] for r in hits),
    )


if __name__ == "__main__":
    main()
