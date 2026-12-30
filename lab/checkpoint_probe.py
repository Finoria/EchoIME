"""Explain changes in the synthetic shortlist by observing identical isolated replays."""

import argparse
import json
from pathlib import Path
from unittest.mock import patch

from lab import checkpoint_bench as runner
from lab import phrase_bench, phrase_worker
from lab import select_worker as batch
from lab.initial_bench import digest
from lab.phrase_report import replay
from lab.scene_bench import save
from lab.spoken_worker import SpokenWorker
from predict import scores

FOCUS = ("心跳包", "送了我", "发个消息")
STAGES = {
    "score": "进入精排，最后排序有变",
    "budget": "拼出了词，未获追加名额",
    "prefix": "词尾首字没有进入第二步",
    "tail": "已检查词尾首字，未选中词尾",
    "other": "其他组合路径",
}


def joined(directory, history, key):
    before = history / f"r153/compare/{key}-forward.json"
    fresh = directory / f"{key}-fresh.json"
    return [
        r for f in (before, fresh) for r in json.loads(f.read_text("utf8"))["results"]
    ]


def observe(trials, plan):
    events = []
    worker = SpokenWorker if plan == "tail" else batch.SelectWorker
    follow, step, pack = batch.follow, batch.beam.step, batch.pack

    def capture(fast, ctx, heads, tails, first, last, wide, stop):
        letters = list(dict.fromkeys(t[0] for t in tails))

        def trace(m, c, paths, ids):
            values = step(m, c, paths, ids)
            if paths is heads:
                for h, row in zip(heads, values, strict=True):
                    events[-1]["prefixes"][h] = sorted(
                        letters,
                        key=dict(zip(letters, row[: len(letters)], strict=True)).get,
                        reverse=True,
                    )
            else:
                events[-1]["tested"].update(paths)
            return values

        with patch.object(batch.beam, "step", trace):
            return follow(fast, ctx, heads, tails, first, last, wide, stop)

    def collect(fast, ctx, proposals, stop):
        events[-1]["pool"] = set(proposals)
        return pack(fast, ctx, proposals, stop)

    class Traced(worker):
        def _shortlist(self, key, ctx, q, stop):
            if len(key) not in (3, 4):
                return super()._shortlist(key, ctx, q, stop)
            event = {"prefixes": {}, "tested": set(), "pool": set()}
            events.append(event)
            words, prior = super()._shortlist(key, ctx, q, stop)
            raw = self.final_scores(ctx, words, stop)
            vals = scores(words, prior, raw)
            event["order"] = sorted(words, key=vals.get, reverse=True)
            event["scores"] = vals
            event["lm"] = raw
            return words, prior

    with (
        patch.object(phrase_worker, "PhraseWorker", Traced),
        patch.object(batch, "follow", capture),
        patch.object(batch, "pack", collect),
    ):
        rows = phrase_bench.evaluate(trials, plan)
    return rows, events


def classify(word, e):
    head = word[:-2]
    letters = e["prefixes"].get(head, [])
    index = letters.index(word[-2]) + 1 if word[-2] in letters else 0
    if word in e["order"]:
        where = "score"
    elif word in e["pool"]:
        where = "budget"
    elif index:
        where = "tail" if word[:-1] in e["tested"] else "prefix"
    else:
        where = "other"
    return where, index


def subset(ts, original, compact):
    return [
        (t, a, b)
        for t, a, b in zip(ts, original, compact, strict=True)
        if t.case.target in FOCUS or a["rank"] != b["rank"]
    ]


def run(directory, history, plan):
    data = runner.dataset()
    version = runner.verify_inputs(directory, data)
    ts = runner.inputs(data, "forward")
    chosen = subset(
        ts, joined(directory, history, "tail"), joined(directory, history, "compact")
    )
    ordered, events = observe([t for t, _, _ in chosen], plan)
    replay([a if plan == "tail" else b for _, a, b in chosen], ordered)
    details = []
    for (t, _, _), row, event in zip(chosen, ordered, events, strict=True):
        w = t.case.target
        where, idx = classify(w, event)
        order = event["order"]
        if row["candidates"] != order[:18]:
            raise ValueError("Unexpected output order")
        rank = order.index(w) + 1 if w in order else 0
        item = {"id": row["trial_id"], "rank": rank, "count": len(order)}
        if plan == "compact":
            item.update(stage=where, initial_rank=idx)
        if w in FOCUS and rank:
            item.update(
                mean=event["lm"][w] / len(w),
                score=event["scores"][w],
                floor=sum(raw / len(x) < -6 for x, raw in event["lm"].items()),
                edges={
                    str(k): event["scores"][order[k - 1]]
                    for k in (1, 6, 18)
                    if k <= len(order)
                },
            )
        details.append(item)
    return {
        "manifest": version,
        "code": digest(Path(__file__)),
        "plan": plan,
        "details": details,
    }


def verify(directory, version, ts, runs):
    result = {}
    chosen = subset(ts, runs["tail"], runs["compact"])
    for plan in ("tail", "compact"):
        trace = json.loads((directory / f"trace-{plan}.json").read_text("utf8"))
        if (
            trace["manifest"] != version
            or trace["code"] != digest(Path(__file__))
            or trace["plan"] != plan
        ):
            raise ValueError("Trace mismatch")
        for (_, a, b), item in zip(chosen, trace["details"], strict=True):
            ref = a if plan == "tail" else b
            pos = item["rank"]
            if (
                item["id"] != ref["trial_id"]
                or not 0 <= pos <= item["count"] <= 37
                or (pos if pos <= 18 else 0) != ref["rank"]
                or plan == "compact"
                and item["stage"] not in STAGES
            ):
                raise ValueError("Invalid trace record")
            result.setdefault(item["id"], {})[plan] = item
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("history", type=Path)
    parser.add_argument("plan", choices=("tail", "compact"))
    args = parser.parse_args()
    trace = run(args.directory, args.history, args.plan)
    save(args.directory / f"trace-{args.plan}.json", trace)
    print(args.plan, len(trace["details"]))
