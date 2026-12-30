"""Inspect rejected candidates in the frozen r148 sentence-end subset only."""

import argparse
import json
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from lab import pair_bench as previous
from lab import scene_bench as bench
from lab.expand import penalty
from lab.initial_bench import digest
from lab.initial_report import same_order


def diagnose(directory):
    data = previous.dataset()
    path = directory / "manifest.json"
    if previous.freeze(data) != json.loads(path.read_text("utf8")):
        raise ValueError("Unverified history")
    run = json.loads((directory / "two-forward.json").read_text("utf8"))
    previous.validate(data[1], run, digest(path), "two", "forward")
    sample = [
        (t, h)
        for t, h in zip(data[1], run["results"], strict=True)
        if not t.case.after and not h["selected"] and h["source"] != "missing"
    ]
    trials, refs = zip(*sample, strict=True)
    events = []
    measure = bench.measure

    def instrument(*args, **kwargs):
        from lab import stable_initial as live

        extend = live.extend

        def observe(policy, expansion, fast, source, key, ctx, q, stop):
            raw = {}

            def score(left, batch):
                values = fast.score(left, batch)
                raw.update(values)
                return values

            selection = extend(
                policy,
                expansion,
                SimpleNamespace(score=score),
                source,
                key,
                ctx,
                q,
                stop,
            )
            chosen = set(selection[0])
            pool = list(dict.fromkeys([*q.words, *expansion.extra(key), *raw]))
            words = {
                w: i
                for i, w in enumerate(pool)
                if w not in chosen and len(w) == len(key)
            }
            if not words.keys() <= raw.keys():
                raise ValueError("No scores for rejected items")
            blank = fast.score("", list(words))
            local = fast.score(ctx[-3:], list(words))
            left = {w: raw[w] / len(w) for w in words}

            def order(subtract=0, prior=1, recent=0, clip=False):
                def value(w):
                    x = max(-6, left[w]) if clip else left[w]
                    return (
                        (1 - recent) * x
                        + (recent * local[w] - subtract * blank[w]) / len(w)
                        - prior * penalty(words[w], True)
                    )

                return sorted(words, key=value, reverse=True)

            events.append(
                (
                    key,
                    ctx,
                    left,
                    {
                        "clipped": order(clip=True),
                        "plain": order(),
                        "raw": order(prior=0),
                        "relative": order(subtract=0.5),
                        "gain": order(subtract=1),
                        "recent": order(recent=1),
                        "blend": order(recent=0.5),
                    },
                )
            )
            return selection

        with patch.object(live, "extend", observe):
            return measure(*args, **kwargs)

    with patch.object(bench, "measure", instrument):
        results, _ = previous.stable.evaluate(trials, "two")
    same_order(refs, results)
    it = iter(events)
    rows = []
    for t, r in zip(trials, results, strict=True):
        c = t.case
        item = {"trial_id": r["trial_id"], "state": r["state"]}
        if r["state"] != "bypass":
            k, ctx, left, methods = next(it)
            if (k, ctx) != (c.key, c.before[-64:]) or c.target not in left:
                raise ValueError("Trace mismatch")
            item["clipped"] = left[c.target] <= -6
            item["positions"] = {
                name: order.index(c.target) + 1 for name, order in methods.items()
            }
        rows.append(item)
    if next(it, None):
        raise ValueError("Extra scores")
    return {"source": digest(Path(__file__)), "manifest": digest(path), "rows": rows}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument("output", type=Path)
    a = p.parse_args()
    out = diagnose(a.directory)
    rows = out["rows"]
    print(Counter(r.get("clipped") for r in rows))
    for name in next(r for r in rows if "positions" in r)["positions"]:
        print(
            name,
            [
                sum(r.get("positions", {}).get(name, 999) <= k for r in rows)
                for k in (1, 2, 4, 8, 16, 32)
            ],
        )
    a.output.parent.mkdir(exist_ok=True, parents=True)
    bench.save(a.output, out)
