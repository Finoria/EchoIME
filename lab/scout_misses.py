"""Post-hoc trace of the two search paths. Targets are joined after replay."""

import argparse
import json
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from lab import checkpoint_misses as previous
from lab import checkpoint_report as report
from lab import checkpoint_worker, phrase_bench, phrase_worker
from lab import scout_bench as runner
from lab import scout_replay as replay
from lab import scout_worker as worker
from lab.initial_bench import digest
from lab.scene_bench import save

STAGES = {
    "off": "本题不适用",
    "skip": "按门槛跳过",
    "start": "第二个字之前就未能保留正确开头",
    "second": "未保留正确的前两个字",
    "third": "未保留正确的前三个字",
    "last": "已到最后一步，未拼出正确末字",
    "budget": "已拼出，未进追加的四个位置",
    "rank": "送进精排后仍排在前 18 之外",
}


def classify(word, event):
    if word in event["kept"]:
        return "rank"
    if word in event["found"]:
        return "budget"
    depth = max((len(w) for w in event["paths"] if word.startswith(w)), default=0)
    if depth == len(word) - 1:
        return "last"
    return ("start", "second", "third")[depth]


def explain(missed):
    events = []
    tails = worker.tails
    search = tails.extend
    score = worker.beam.score
    characters = tails.character_tails
    best = worker.best

    def collect(fast, lex, other, key, ctx, known, stop):
        event = {"heads": set(), "tested": set(), "pool": set(), "final": set(known)}

        def inspect(model, left, batch, interrupt):
            if left == ctx:
                event["pool" if len(batch[0]) == len(key) else "heads"].update(batch)
            elif left.startswith(ctx):
                event["tested"].add(left[len(ctx) :])
            else:
                raise ValueError("Unrecognized prefix")
            return score(model, left, batch, interrupt)

        def trace_heads(model, left, heads, *args):
            event["tested"].update(heads)
            return characters(model, left, heads, *args)

        with (
            patch.object(worker.beam, "score", inspect),
            patch.object(tails, "character_tails", trace_heads),
        ):
            extra = search(fast, lex, other, key, ctx, known, stop)
        event["final"].update(extra)
        events.append(event)
        return extra

    class Traced(worker.Search):
        def extend(self, *args):
            def keep(*a):
                out = best(*a)
                events[-1]["paths"].update(out)
                return out

            def observe(*a):
                result = collect(*a)
                events[-1]["paths"] = set()
                return result

            def select(fast, ctx, original, found, stop, plan):
                events[-1]["found"] = set(found)
                return choose(fast, ctx, original, found, stop, plan)

            choose = worker.select
            with (
                patch.object(tails, "extend", observe),
                patch.object(worker, "best", keep),
                patch.object(worker, "select", select),
            ):
                result = super().extend(*args)
            events[-1]["kept"] = events[-1]["final"].union(result)
            return result

    with (
        patch.object(phrase_worker, "PhraseWorker", replay.baseline.Measured),
        patch.object(checkpoint_worker, "tails", Traced("extra")),
    ):
        actual = phrase_bench.evaluate([t for t, _, _ in missed], "review")
    report.match_replay([r for _, _, r in missed], actual)
    traces = iter(events)
    rows = []
    for t, old, r in missed:
        reason = r["reason"].split("/")[0]
        if reason == "run":
            e = next(traces)
            base = previous.classify(t.case.target, e)
            new = classify(t.case.target, e)
        else:
            base = new = "skip" if reason == "skip" else "off"
        rows.append(
            {
                "trial_id": r["trial_id"],
                "review": base if not old["rank"] else "",
                "extra": new if not r["rank"] else "",
            }
        )
    if next(traces, None) is not None:
        raise ValueError("Trace overflow")
    return rows


def stamp(directory, history):
    old = history / "r154/compare"
    return {
        "code": digest(Path(__file__)),
        "previous": digest(Path(previous.__file__)),
        "old": digest(old / "review-forward.json"),
        "fresh": digest(directory / "review-fresh.json"),
        "extra": digest(directory / "extra-forward.json"),
    }


def verify(directory, history, base, expanded):
    record = json.loads((directory / "misses.json").read_text("utf8"))
    if record["stamp"] != stamp(directory, history):
        raise ValueError("Trace changed")
    old = json.loads((history / "r154/compare/misses.json").read_text("utf8"))
    known = {r["trial_id"]: r["stage"] for r in old["rows"]}
    out = {}
    missed = [
        (x, y)
        for x, y in zip(base, expanded, strict=True)
        if not x["rank"] or not y["rank"]
    ]
    for detail, (x, y) in zip(record["rows"], missed, strict=True):
        key = detail["trial_id"]
        if (
            key != x["trial_id"]
            or key != y["trial_id"]
            or key in out
            or (key in known and known[key] != detail["review"])
        ):
            raise ValueError("Mismatched miss")
        for r, name, allowed in ((x, "review", previous.LABELS), (y, "extra", STAGES)):
            v = detail[name]
            if r["rank"]:
                if v:
                    raise ValueError("Hit marked as missed")
            elif (
                v not in allowed
                or (v == "skip") != r["reason"].startswith("skip/")
                or (v == "off") != (r["reason"] in ("partial", "bypass"))
            ):
                raise ValueError("Invalid stage")
        out[key] = detail
    return out


def run(directory, history):
    data = runner.dataset()
    old = history / "r154/compare"
    ts = runner.inputs(data, "forward")
    policy = directory / "policy.json"
    if json.loads(policy.read_text("utf8")) != replay.stamp(directory, data):
        raise ValueError("Changed policy")
    expanded = json.loads((directory / "extra-forward.json").read_text("utf8"))
    replay.validate(ts, expanded, digest(policy), "extra", "forward")
    base = (
        json.loads((old / "review-forward.json").read_text("utf8"))["results"]
        + json.loads((directory / "review-fresh.json").read_text("utf8"))["results"]
    )
    rows = explain(
        [
            (t, x, y)
            for t, x, y in zip(ts, base, expanded["results"], strict=True)
            if not x["rank"] or not y["rank"]
        ]
    )
    save(directory / "misses.json", {"stamp": stamp(directory, history), "rows": rows})
    verify(directory, history, base, expanded["results"])
    for k in ("review", "extra"):
        print(k, Counter(r[k] for r in rows))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("history", type=Path)
    a = parser.parse_args()
    run(a.directory, a.history)
