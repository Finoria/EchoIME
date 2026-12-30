"""Observe r155 second-letter pruning, without sending targets to the worker."""

import argparse
import json
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from lab import checkpoint_report as old
from lab import scout_worker as worker
from lab import stride_bench as runner
from lab.initial_bench import digest
from lab.scene_bench import save


def stamp(history):
    root = history / "r155/compare"
    return {
        "code": digest(Path(__file__)),
        "misses": digest(root / "misses.json"),
        "original": digest(root / "extra-forward.json"),
    }


def position(order, word):
    return order.index(word) + 1 if word in order else 0


def describe(target, event):
    first = position(event["first"], target[0])
    second = position(event["letters"].get(target[0], []), target[1])
    pair = position(event["pairs"], target[:2])
    if 0 < pair <= worker.WIDTH:
        raise ValueError("Second letter was retained")
    cause = "width" if pair else "branch" if second > worker.BRANCH else "missing"
    if not first or first > worker.WIDTH or (cause == "missing" and second):
        raise ValueError("Unmatched first character or branch")
    return {"first": first, "second": second, "pair": pair, "cause": cause}


def subset(history):
    root = history / "r155/compare"
    data = runner.prior.dataset()
    ts = runner.prior.inputs(data, "forward")
    source = json.loads((root / "extra-forward.json").read_text("utf8"))
    runner.replay.validate(ts, source, digest(root / "policy.json"), "extra", "forward")
    ids = {
        r["trial_id"]
        for r in json.loads((root / "misses.json").read_text("utf8"))["rows"]
        if r["extra"] == "second"
    }
    selected = [
        (t, row)
        for t, row in zip(ts, source["results"], strict=True)
        if row["trial_id"] in ids
    ]
    if len(selected) != 96:
        raise ValueError("Unexpected r155 second-letter set")
    return selected


def run(directory, history):
    import numpy as np

    selected = subset(history)
    best, advance = worker.best, worker.advance
    step, score = worker.beam.step, worker.beam.score
    events = []

    def record_best(fast, ctx, words, stop):
        def capture(m, c, ws, s):
            values = score(m, c, ws, s)
            order = sorted(ws, key=values.get, reverse=True)
            if len(ws[0]) == 1:
                events.append({"first": order, "letters": {}, "pairs": []})
            elif len(ws[0]) == 2:
                events[-1]["pairs"] = order
            return values

        with patch.object(worker.beam, "score", capture):
            return best(fast, ctx, words, stop)

    def record_next(fast, ctx, heads, alphabet, stop):
        def capture(m, c, hs, ids):
            values = step(m, c, hs, ids)
            if len(hs[0]) == 1:
                events[-1]["letters"] = {
                    h: [alphabet[j] for j in np.argsort(-row, kind="stable")]
                    for h, row in zip(hs, values, strict=True)
                }
            return values

        with patch.object(worker.beam, "step", capture):
            return advance(fast, ctx, heads, alphabet, stop)

    with (
        patch.object(worker, "best", record_best),
        patch.object(worker, "advance", record_next),
    ):
        hits = runner.evaluate([t for t, _ in selected], worker.Search("extra"))
    old.match_replay([r for _, r in selected], hits)
    rows = [
        {"id": r["trial_id"], **describe(t.case.target, e)}
        for (t, r), e in zip(selected, events, strict=True)
    ]
    save(directory / "second.json", {"stamp": stamp(history), "rows": rows})
    for name in ("branch", "width", "missing"):
        print(
            name,
            sorted(
                r["second" if name == "branch" else "pair"]
                for r in rows
                if r["cause"] == name
            ),
        )
    print("first", Counter(r["first"] // 8 for r in rows))


def verify(directory, history):
    report = json.loads((directory / "second.json").read_text("utf8"))
    if report["stamp"] != stamp(history):
        raise ValueError("Changed diagnostic source")
    by_id = {}
    for (_, r), item in zip(subset(history), report["rows"], strict=True):
        a, b, p = (item[k] for k in ("first", "second", "pair"))
        if (
            r["trial_id"] != item["id"]
            or not 1 <= a <= worker.WIDTH
            or b < 0
            or p < 0
            or 0 < p <= worker.WIDTH
            or (0 < b <= worker.BRANCH and not p)
            or item["cause"] != ("width" if p else "branch" if b else "missing")
        ):
            raise ValueError("Invalid second-letter trace")
        by_id[item["id"]] = item
    return by_id


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument("history", type=Path)
    a = p.parse_args()
    run(a.directory, a.history)
    verify(a.directory, a.history)
