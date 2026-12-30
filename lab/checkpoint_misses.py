"""Explain remaining r154 misses after ranking, never during candidate selection."""

import argparse
import json
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from lab import checkpoint_bench as runner
from lab import checkpoint_replay as replay
from lab import checkpoint_worker as worker
from lab import phrase_bench, phrase_worker
from lab.initial_bench import digest
from lab.phrase_report import replay as check_order
from lab.scene_bench import save

LABELS = {
    "off": "本题不适用补查",
    "skip": "0.85 门槛跳过补查",
    "absent": "检索范围内没有匹配开头",
    "head": "有匹配开头，但未用它查词尾",
    "suffix": "已查正确开头，未选中目标词尾",
    "budget": "拼出目标，未获追加名额",
    "rank": "进入精排但排在前 18 之后",
}


def classify(word, event):
    if word in event["final"]:
        return "rank"
    if word in event["pool"]:
        return "budget"
    if any(word.startswith(h) for h in event["tested"]):
        return "suffix"
    if any(word.startswith(h) for h in event["heads"]):
        return "head"
    return "absent"


def run(directory):
    data = runner.dataset()
    policy = directory / "policy.json"
    if json.loads(policy.read_text("utf8")) != replay.stamp(directory, data):
        raise ValueError("Changed policy")
    source = directory / "review-forward.json"
    ts = runner.inputs(data, "forward")
    record = json.loads(source.read_text("utf8"))
    replay.validate(ts, record, digest(policy), "review", "forward")
    missed = [
        (t, r) for t, r in zip(ts, record["results"], strict=True) if not r["rank"]
    ]
    events = []
    tails = worker.tails
    search = tails.extend
    score = worker.beam.score
    characters = tails.character_tails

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

    with (
        patch.object(phrase_worker, "PhraseWorker", replay.Measured),
        patch.object(tails, "extend", collect),
    ):
        actual = phrase_bench.evaluate([t for t, _ in missed], "review")
    reference = [r for _, r in missed]
    check_order(reference, actual)
    if any(
        replay.earlier(a) != replay.earlier(b)
        for a, b in zip(reference, actual, strict=True)
    ):
        raise ValueError("Changed pre-review candidates")
    traces = iter(events)
    rows = []
    for t, r in missed:
        reason = r["reason"].split("/")[0]
        if reason == "run":
            kind = classify(t.case.target, next(traces))
        else:
            kind = "skip" if reason == "skip" else "off"
        rows.append({"trial_id": r["trial_id"], "stage": kind})
    if next(traces, None) is not None:
        raise ValueError("Trace overflow")
    return {"code": digest(Path(__file__)), "source": digest(source), "rows": rows}


def verify(directory, records):
    report = json.loads((directory / "misses.json").read_text("utf8"))
    if report["code"] != digest(Path(__file__)) or report["source"] != digest(
        directory / "review-forward.json"
    ):
        raise ValueError("Miss report changed")
    out = {}
    for r, detail in zip(
        (x for x in records if not x["rank"]), report["rows"], strict=True
    ):
        stage = detail["stage"]
        if (
            r["trial_id"] != detail["trial_id"]
            or stage not in LABELS
            or (stage == "skip") != r["reason"].startswith("skip/")
            or (stage == "off") != (r["reason"] in ("bypass", "partial"))
        ):
            raise ValueError("Miss does not match input")
        out[r["trial_id"]] = stage
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    path = parser.parse_args().directory
    report = run(path)
    save(path / "misses.json", report)
    print(Counter(r["stage"] for r in report["rows"]))
