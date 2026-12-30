"""Inspect r152 misses after isolated ranking. Persist no off-list dictionary text."""

import argparse
import json
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from lab import phrase_worker
from lab import spoken_bench as runner
from lab import spoken_tail as tails
from lab.initial_bench import digest
from lab.phrase_report import replay
from lab.spoken_worker import SpokenWorker

LABELS = {
    "skip": "本次没有补查词尾",
    "rank": "进入精排但未排进前 18",
    "budget": "拼出目标词，但没有进入新增的 8 个位置",
    "suffix": "试过正确开头，没选中目标词尾",
    "head": "有匹配的开头，未进入词尾搜索",
    "absent": "可用片段中没有匹配的开头",
}


def classify(w, stats):
    if stats is None:
        return "skip"
    if w in stats["final"]:
        return "rank"
    if w in stats["proposal"]:
        return "budget"
    if any(w.startswith(x) for x in stats["tested"]):
        return "suffix"
    if any(w.startswith(x) for x in stats["available"]):
        return "head"
    return "absent"


def probe(directory):
    data = runner.dataset()
    manifest = directory / "manifest.json"
    if runner.freeze(data) != json.loads(manifest.read_text("utf8")):
        raise ValueError("Benchmark changed")
    version = digest(manifest)
    file = directory / "tail-forward.json"
    run = json.loads(file.read_text("utf8"))
    ts = runner.inputs(data, "forward")
    runner.validate(ts, run, version, "tail", "forward")
    misses = [(t, r) for t, r in zip(ts, run["results"], strict=True) if not r["rank"]]
    events = []
    extend = tails.extend
    score = tails.beam.score
    dynamic = tails.character_tails

    def trace(fast, lex, other, key, ctx, known, stop):
        stats = {
            "available": set(),
            "tested": set(),
            "proposal": set(),
            "final": set(known),
        }

        def observe(m, left, batch, interrupt):
            if left == ctx:
                stats["proposal" if len(batch[0]) == len(key) else "available"].update(
                    batch
                )
            else:
                if not left.startswith(ctx):
                    raise ValueError("Unexpected scoring context")
                stats["tested"].add(left[len(ctx) :])
            return score(m, left, batch, interrupt)

        def characters(m, left, heads, *rest):
            stats["tested"].update(heads)
            return dynamic(m, left, heads, *rest)

        with (
            patch.object(tails.beam, "score", observe),
            patch.object(tails, "character_tails", characters),
        ):
            extra = extend(fast, lex, other, key, ctx, known, stop)
        stats["final"].update(extra)
        events.append(stats)
        return extra

    with (
        patch.object(phrase_worker, "PhraseWorker", SpokenWorker),
        patch.object(tails, "extend", trace),
    ):
        results = runner.old.evaluate([t for t, _ in misses], "tail")
    replay([r for _, r in misses], results)
    active = [r for r in results if r["reason"] not in ("bypass", "partial")]
    by_id = {r["trial_id"]: event for r, event in zip(active, events, strict=True)}
    rows = [
        {
            "trial_id": r["trial_id"],
            "stage": classify(t.case.target, by_id.get(r["trial_id"])),
        }
        for t, r in misses
    ]
    return {
        "source": digest(file),
        "manifest": version,
        "code": digest(Path(__file__)),
        "rows": rows,
    }


def verify(directory, records):
    result = json.loads((directory / "misses.json").read_text("utf8"))
    if (
        result["source"] != digest(directory / "tail-forward.json")
        or result["manifest"] != digest(directory / "manifest.json")
        or result["code"] != digest(Path(__file__))
    ):
        raise ValueError("Probe changed")
    stages = {}
    for r, s in zip((x for x in records if not x["rank"]), result["rows"], strict=True):
        if (
            r["trial_id"] != s["trial_id"]
            or s["stage"] not in LABELS
            or (s["stage"] == "skip") != (r["reason"] in ("bypass", "partial"))
        ):
            raise ValueError("Unexpected missing candidate")
        stages[r["trial_id"]] = s["stage"]
    return stages


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    a = p.parse_args()
    dest = a.directory / "misses.json"
    if dest.exists():
        p.error("Use a new directory")
    item = probe(a.directory)
    runner.bench.save(dest, item)
    print(Counter(x["stage"] for x in item["rows"]))
