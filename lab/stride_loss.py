"""Post-hoc audit of the 96 old cuts and rank-boundary crossings in r156."""

import argparse
import json
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from lab import checkpoint_report as old
from lab import stride_replay as replay
from lab import stride_trace as trace
from lab.initial_bench import digest
from lab.scene_bench import save

runner = replay.runner
worker = replay.worker
scout = worker.scout
LABELS = {
    "retained": "进入前 18",
    "base": "原名单已有，精排未进前 18",
    "second": "开头未保留",
    "third": "第三字未保留",
    "letter": "末字未选中",
    "budget": "缺少追加位置",
    "rank": "追加后精排未进前 18",
    "common": "单字表截断",
}


def stamp(directory, history, plan):
    return {
        "old": digest(history / "r155/compare/extra-forward.json"),
        "fresh": digest(directory / "extra-fresh.json"),
        "code": digest(Path(__file__)),
        "source": digest(directory / f"{plan}-forward.json"),
        "second": digest(directory / "second.json"),
    }


def affected(x, y, second):
    return x["trial_id"] in second or any(
        (0 < x["rank"] <= k) != (0 < y["rank"] <= k) for k in (1, 6, 18)
    )


def classify(word, item, event, plan):
    if item["rank"]:
        return "retained"
    if word in event["initial"]:
        return "base"
    if word in event["choices"]:
        return "rank" if word in item["best"] else "budget"
    for i in range(1, len(word)):
        if word[: i + 1] in event["levels"][i]:
            continue
        if (
            plan == "lean"
            and word[i] not in event["letters"][i]
            and word[i] in event["full"][i]
            and (i != 1 or word[:2] not in event["indexed"])
        ):
            return "common"
        if i == len(word) - 1:
            return "letter"
        return "second" if i == 1 else "third"
    raise ValueError("Unrecognized path")


def observe(ts, plan):
    second, advance, best, select = (
        worker.second,
        scout.advance,
        scout.best,
        scout.select,
    )
    events = []

    def pair(fast, ctx, heads, letters, pairs, stop):
        out = second(fast, ctx, heads, letters, pairs, stop)
        events.append(
            {
                "levels": {1: set(out)},
                "letters": {1: set(letters)},
                "indexed": set(pairs),
            }
        )
        return out

    def branch(fast, ctx, heads, letters, stop):
        out = advance(fast, ctx, heads, letters, stop)
        depth = 2 if not heads else len(heads[0])
        events[-1]["levels"][depth] = set(out)
        events[-1]["letters"][depth] = set(letters)
        return out

    def narrow(fast, ctx, words, stop):
        out = best(fast, ctx, words, stop)
        if words and len(words[0]) == 3:
            events[-1]["levels"][2] = set(out)
        return out

    def choose(fast, ctx, original, found, stop, mode):
        e = events[-1]
        score = worker.beam.score
        e["choices"] = []

        def capture(model, left, words, interrupt):
            values = score(model, left, words, interrupt)

            def value(w):
                return values[w] / len(w) - (0.32 if found[w] == "chars" else 0.0)

            e["choices"] = sorted(found, key=value, reverse=True)
            return values

        with patch.object(worker.beam, "score", capture):
            out = select(fast, ctx, original, found, stop, mode)
        if [w for w in out if w not in original] != e["choices"][: scout.SLOTS]:
            raise ValueError("Changed proposal ordering")
        e["initial"] = set(original)
        return out

    class Observed(worker.Search):
        def extend(self, fast, lex, other, key, ctx, known, stop):
            with (
                patch.object(worker, "second", pair),
                patch.object(scout, "advance", branch),
                patch.object(scout, "best", narrow),
                patch.object(scout, "select", choose),
            ):
                result = super().extend(fast, lex, other, key, ctx, known, stop)
            events[-1]["initial"].update(known)
            if plan == "lean":
                events[-1]["full"] = {
                    i: set(worker.beam.fragments(lex, other, k)).intersection(
                        fast.vocab
                    )
                    for i, k in enumerate(key)
                }
            return result

    return replay.evaluate(ts, Observed(plan)), events


def run(directory, history, plan):
    data = runner.dataset()
    policy = directory / "policy.json"
    if replay.stamp(directory, data) != json.loads(policy.read_text("utf8")):
        raise ValueError("Changed replay")
    earlier = (
        json.loads((history / "r155/compare/extra-forward.json").read_text("utf8"))[
            "results"
        ]
        + json.loads((directory / "extra-fresh.json").read_text("utf8"))["results"]
    )
    second = trace.verify(directory, history)
    ts = runner.inputs(data, "forward")
    record = json.loads((directory / f"{plan}-forward.json").read_text("utf8"))
    replay.validate(ts, record, digest(policy), plan, "forward")
    subset = [
        (t, r)
        for t, x, r in zip(ts, earlier, record["results"], strict=True)
        if affected(x, r, second)
    ]
    hits, events = observe([t for t, _ in subset], plan)
    old.match_replay([r for _, r in subset], hits)
    rows = []
    for (t, r), event in zip(subset, events, strict=True):
        rows.append(
            {
                "id": r["trial_id"],
                "stage": classify(t.case.target, r, event, plan),
                "place": trace.position(event["choices"], t.case.target),
            }
        )
    save(
        directory / f"{plan}-loss.json",
        {"stamp": stamp(directory, history, plan), "rows": rows},
    )
    verify(directory, history, plan, second, earlier, record["results"])
    print(plan, len(rows), Counter(r["stage"] for r in rows if r["id"] in second))


def verify(directory, history, plan, second, earlier, current):
    report = json.loads((directory / f"{plan}-loss.json").read_text("utf8"))
    if stamp(directory, history, plan) != report["stamp"]:
        raise ValueError("Changed loss report")
    subset = [
        r for x, r in zip(earlier, current, strict=True) if affected(x, r, second)
    ]
    details = {}
    for r, d in zip(subset, report["rows"], strict=True):
        stage = d["stage"]
        if (
            d["id"] != r["trial_id"]
            or stage not in LABELS
            or bool(r["rank"]) != (stage == "retained")
            or type(d["place"]) is not int
            or d["place"] < 0
            or (d["place"] > scout.SLOTS) != (stage == "budget")
            or stage == "rank"
            and not 1 <= d["place"] <= scout.SLOTS
        ):
            raise ValueError("Invalid diagnosis")
        details[d["id"]] = d
    return details


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument("history", type=Path)
    p.add_argument("plan", choices=worker.PLANS)
    a = p.parse_args()
    run(a.directory, a.history, a.plan)
