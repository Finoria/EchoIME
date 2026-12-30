"""Trace the r151 length strategy on fresh pairs without sending targets to the model."""

import argparse
import json
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from lab import long_beam as beam
from lab import phrase_bench as runner
from lab import phrase_worker as worker
from lab.initial_bench import digest
from lab.initial_report import same_order

STAGES = {
    "original": "原精排已有",
    "added": "补查后进入精排",
    "cut": "补查找到，未进入精排",
    "pruned": "片段齐全，组合搜索未选中",
    "absent": "没有完整可用的片段组合",
}


def classify(word, page, kinds, best, parts):
    if word in page:
        return "original"
    if word in best:
        return "added"
    if word in kinds:
        return "cut"
    if any(word[:cut] in left and word[cut:] in right for cut, left, right in parts):
        return "pruned"
    return "absent"


def probe(directory):
    data = runner.dataset()
    manifest = directory / "manifest.json"
    if runner.freeze(data) != json.loads(manifest.read_text("utf8")):
        raise ValueError("Benchmark changed")
    trials = runner.inputs(data, "forward")
    source = directory / "length-forward.json"
    run = json.loads(source.read_text("utf8"))
    runner.validate(trials, run, digest(manifest), "length", "forward")
    fresh = trials[-runner.NEW :]
    reference = run["results"][-runner.NEW :]
    combine, choose = beam.combine, worker.choose
    events = []
    parts = []

    def capture(model, ctx, heads, tails, width, stop):
        if heads and tails:
            parts.append((len(heads[0]), frozenset(heads), frozenset(tails)))
        return combine(model, ctx, heads, tails, width, stop)

    def trace(model, lex, side, key, ctx, page, plan, stop):
        parts.clear()
        result = choose(model, lex, side, key, ctx, page, plan, stop)
        kinds, best, _, _ = result
        events.append((tuple(page), set(kinds), best, tuple(parts)))
        return result

    with patch.object(worker, "choose", trace), patch.object(beam, "combine", capture):
        hits = runner.evaluate(fresh, "length")
    same_order(reference, hits)
    rows = []
    for trial, ref, event, hit in zip(fresh, reference, events, hits, strict=True):
        if list(ref["best"].items()) != list(hit["best"].items()):
            raise ValueError("Recorded additions changed")
        stage = classify(trial.case.target, *event)
        if hit["rank"] and stage not in ("original", "added"):
            raise ValueError("Target absent from trace")
        rows.append({"trial_id": hit["trial_id"], "stage": stage})
    return {"source": digest(source), "code": digest(Path(__file__)), "rows": rows}


def verify(directory, hits):
    item = json.loads((directory / "probe.json").read_text("utf8"))
    if item["source"] != digest(directory / "length-forward.json") or item[
        "code"
    ] != digest(Path(__file__)):
        raise ValueError("Probe reference changed")
    for r, h in zip(item["rows"], hits, strict=True):
        if (
            r["trial_id"] != h["trial_id"]
            or r["stage"] not in STAGES
            or h["rank"]
            and r["stage"] not in ("original", "added")
        ):
            raise ValueError("Invalid diagnostic entry")
    return [r["stage"] for r in item["rows"]]


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    args = p.parse_args()
    dest = args.directory / "probe.json"
    if dest.exists():
        p.error("Choose a fresh folder")
    result = probe(args.directory)
    runner.bench.save(dest, result)
    print(Counter(r["stage"] for r in result["rows"]))
