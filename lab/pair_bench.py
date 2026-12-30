"""r148: paired counterfactuals, measured in fresh offline processes."""

import argparse
import json
from collections import Counter
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from lab import scene_bench as bench
from lab import stable_bench as stable
from lab.initial_bench import digest
from lab.scene_set import ROOT, Lexicon, parse, prepare

PLANS = ("two", "fixed", "more", "tail", "relax")
PAIRS = ("pairs", "right", "left")


def contrast(rows):
    if len(rows) % 2:
        raise ValueError("Incomplete pair")
    keys = set()
    for a, b in zip(rows[::2], rows[1::2], strict=True):
        key = a.primary.keys[1]
        if (
            key in keys
            or key != b.primary.keys[1]
            or a.primary.word == b.primary.word
            or a.partition != "run"
            or b.partition != "run"
            or (a.before == b.before) == (a.after == b.after)
        ):
            raise ValueError(f"Pair mismatch at {a.group}")
        keys.add(key)
        if a.before == b.before:
            if not (a.after and b.after) or a.after[:4] == b.after[:4]:
                raise ValueError("Need two observable suffixes")
            yield "right"
        else:
            yield "left"


def dataset():
    rows, trials, labels, controls, history = stable.dataset()
    fresh = [
        parse(line)
        for line in (ROOT / "pair_fresh.txt").read_text("utf8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    groups = list(contrast(fresh))
    if groups != ["right"] * 48 + ["left"] * 48:
        raise ValueError("Invalid pair blocks")
    scenes = rows + fresh
    active = prepare(scenes, Lexicon.read_only(scenes), history)[-3 * len(fresh) :]
    if [t.case.group for t in active[::3]] != [r.group for r in fresh]:
        raise ValueError("Invalid order")
    trials += [t for t in active if t.case.form == "initial"]
    labels += [label for label in groups for _ in range(2)]
    controls += [t for t in active if t.case.form != "initial"]
    return scenes, trials, labels, controls, history


def masked(data):
    return [
        replace(t, case=replace(t.case, after=""))
        for t, label in zip(data[1], data[2], strict=True)
        if label == "right"
    ]


def freeze(data):
    stamp = stable.freeze(data)
    for name in ("pair_fresh.txt", "pair_bench.py", "pair_rank.py"):
        stamp["hashes"][name] = digest(ROOT / name)
    stamp.update(experiments=list(PLANS), masked=bench.fingerprint(masked(data)))
    return stamp


def evaluate(trials, plan):
    # Scoring sees only ordinary engine requests. Join labels to events after
    # the worker and model have exited. No raw model scores saved to disk.
    measure = bench.measure
    events = []

    def instrument(*args, **kwargs):
        import echo_dual
        from lab import stable_initial as live
        from lab.pair_rank import relaxed, rescue

        run, extend = live.StableInitial._run, live.extend
        select, additions = echo_dual.select, live.additions
        current = {}

        def wrap_run(engine, v, stop, key, ctx, q, after, *rest):
            current.clear()
            current.update(
                key=key, ctx=ctx, after=after, extra=(), probes=0, rescued=()
            )
            run(engine, v, stop, key, ctx, q, after, *rest)
            events.append(dict(current))

        def bypass(expansion, fast, key, ctx, q, **kw):
            words, weights = select(expansion, fast, key, ctx, q, **kw)
            current.update(
                pool=(*q.words, *expansion.extra(key)), selected=tuple(words)
            )
            return words, weights

        def get_extra(*args):
            current["extra"] = additions(*args)
            return current["extra"]

        def observe(policy, expansion, fast, source, key, ctx, q, stop):
            values = {}

            def score(left, words):
                scores = fast.score(left, words)
                values.update(scores)
                return scores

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
            pool = tuple(dict.fromkeys([*q.words, *expansion.extra(key)]))
            current["pool"] = pool
            after = current["after"]
            if plan in ("more", "tail") and after and 2 <= n < 24 and len(key) == 2:
                initial = len(words)
                words, weights, current["probes"] = rescue(
                    words,
                    weights,
                    key,
                    ctx,
                    after,
                    pool + current["extra"],
                    values,
                    fast,
                    stop,
                    use_suffix=plan == "tail",
                )
                current["rescued"] = tuple(words[initial:])
                if len(words) > n:
                    state = "append"
            current["selected"] = tuple(words)
            return words, weights, n, state

        with (
            patch.object(live.StableInitial, "_run", wrap_run),
            patch.object(echo_dual, "select", bypass),
            patch.object(live, "extend", observe),
            patch.object(live, "additions", get_extra),
            patch.object(live, "rerank", relaxed if plan == "relax" else live.rerank),
        ):
            return measure(*args, **kwargs)

    with patch.object(bench, "measure", instrument):
        hits, usage = stable.evaluate(trials, "fixed" if plan == "fixed" else "two")
    if not events or events[0]["key"] != "shijie":
        raise ValueError("Invalid warmup")
    for t, r, e in zip(trials, hits, events[1:], strict=True):
        c = t.case
        if (e["key"], e["ctx"], e["after"]) != (c.key, c.before[-64:], c.after[:12]):
            raise ValueError("Query order changed")
        selected = e["selected"]
        if not set(r["candidates"]) <= set(selected):
            raise ValueError("Result outside finalists")
        if r["state"] != "bypass" and len(selected) != r["original"] + r["added"]:
            raise ValueError("Unexpected finalist count")
        r.update(
            source="original"
            if c.target in e["pool"]
            else "supplement"
            if c.target in e["extra"]
            else "missing",
            selected=c.target in selected,
            probes=e["probes"],
            rescued=len(e["rescued"]),
            picked=c.target in e["rescued"],
        )
    return hits, usage


def validate(trials, run, stamp, plan, mode):
    if run["mode"] != mode:
        raise ValueError("Wrong replay mode")
    bench.verify_run(trials, run, stamp, plan)
    cap = 6 if plan in ("fixed", "more", "tail") else 2
    for t, r in zip(trials, run["results"], strict=True):
        n, k, state = r["original"], r["added"], r["state"]
        if (
            state not in ("original", "append", "bypass", "empty")
            or not 0 <= k <= cap
            or not 0 <= n <= 24 - k
            or (state == "append") != bool(k)
            or (k and n < 2)
            or (state == "bypass" and n)
            or (mode == "controls" and state != "bypass")
            or r["source"] not in ("missing", "original", "supplement")
            or (r["selected"] and r["source"] == "missing")
            or (r["rank"] and not r["selected"])
            or not 0 <= r["rescued"] <= min(4, k, r["probes"]) <= 4
            or not 0 <= r["probes"] <= 96
            or (r["picked"] and not (r["rescued"] and r["selected"]))
            or (
                r["probes"]
                and (
                    plan not in ("more", "tail")
                    or len(t.case.key) != 2
                    or not t.case.after
                )
            )
        ):
            raise ValueError(f"Unexpected trace for {t.case.group}")


def inputs(data, mode):
    if mode == "masked":
        return masked(data)
    return data[3] if mode == "controls" else data[1]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=("freeze", *PLANS))
    p.add_argument("directory", type=Path)
    p.add_argument(
        "mode",
        nargs="?",
        choices=("forward", "reverse", "controls", "masked"),
        default="forward",
    )
    a = p.parse_args()
    data = dataset()
    stamp = freeze(data)
    path = a.directory / "manifest.json"
    if a.action == "freeze":
        a.directory.mkdir(exist_ok=False, parents=True)
        bench.save(path, stamp)
        print(stamp["initial_batches"], stamp["control_size"], stamp["counts"])
        return
    if stamp != json.loads(path.read_text("utf8")):
        p.error("Frozen inputs changed")
    dest = a.directory / f"{a.action}-{a.mode}.json"
    if dest.exists():
        p.error("Use a new output")
    trials = inputs(data, a.mode)
    reverse = a.mode == "reverse"
    hits, usage = evaluate(trials[::-1] if reverse else trials, a.action)
    if reverse:
        hits.reverse()
    version = digest(path)
    record = {
        "mode": a.mode,
        "manifest": version,
        "variant": a.action,
        "usage": usage,
        "results": hits,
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
