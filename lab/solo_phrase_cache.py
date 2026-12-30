"""Offline two-stage phrase cache. No file output or learning from lookups."""

import json
import os
import sys
import tempfile
from collections import Counter, defaultdict
from time import perf_counter_ns
from unittest.mock import patch

from lab.build_solo import DATA
from lab.solo_phrase_filter import scored
from lab.solo_phrase_pool import cases, fill, pool, select
from lab.solo_postrank import supplement
from lab.solo_preorder import run
from lab.solo_rescue import HEADS, additions

STAGES = ((10, 4), (18, 36))


def decide(model, batch, wide):
    scores = scored(model, batch, lift=False)
    return tuple(
        fill([], batch, scores, -16) if wide else select(batch, scores, relax=True)
    )


def lookup(table, model, batch, wide, stats):
    if not batch:
        return ()
    key = (wide, tuple(batch))
    selected = table.get(key)
    if selected is not None:
        stats["wide_hit" if wide else "base_hit"] += 1
        return selected
    stats["wide_miss" if wide else "base_miss"] += 1
    return decide(model, batch, wide)


def combine(base, wide):
    # At most len(base) of the four highest scores can duplicate a protected
    # word, so the first four eligible wide choices always suffice.
    return list(dict.fromkeys((*base, *wide)))[:4]


def build(engine, ranked):
    from lab.solo_typo import prepare
    from pipeline import query

    table = {}
    for (suffix,) in engine.lex.db.execute(
        "SELECT DISTINCT jianpin FROM dict_jianpin WHERE length(jianpin)=2 ORDER BY jianpin"
    ):
        for head in HEADS:
            key = head + suffix
            q = prepare(
                engine.lex, key, query(engine.lex, engine.mem, "实验", key, ""), ""
            )
            if ranked:
                old = engine.rank_candidates(key, "", "", q=q)[0][:18]
            for depth, cap in STAGES:
                batch = (
                    pool(engine, key, q, old, depth, cap)
                    if ranked
                    else additions(engine.lex.decoder, key, q, depth=depth, cap=cap)
                )
                slot = (cap == 36, tuple(batch))
                if batch and slot not in table:
                    table[slot] = decide(engine.model, batch, slot[0])
    return table


def size(table):
    # In-process object graph estimate, not process RSS. Count shared objects once.
    seen = set()

    def count(obj):
        if id(obj) in seen:
            return 0
        seen.add(id(obj))
        return sys.getsizeof(obj) + (
            sum(count(x) for x in obj) if isinstance(obj, tuple) else 0
        )

    memory = sys.getsizeof(table) + sum(count(k) + count(v) for k, v in table.items())
    wire = json.dumps(
        list(table.items()), ensure_ascii=False, separators=(",", ":")
    ).encode()
    return memory, len(wire)


def suggest(engine, key, q, old, table, stats):
    narrow = pool(engine, key, q, old, 10, 4)
    if table is None:
        base = select(narrow, scored(engine.model, narrow, lift=False), relax=True)
    else:
        base = list(lookup(table, engine.model, narrow, False, stats))
    selected = base
    if len(base) < 4:
        wide = pool(engine, key, q, old, 18, 36)
        if table is None:
            selected = fill(base, wide, scored(engine.model, wide, lift=False), -16)
        else:
            selected = combine(base, lookup(table, engine.model, wide, True, stats))
    return base, supplement(old, selected, limit=22)


def evaluate(engine, _host, _table):
    from lab.solo_typo import prepare
    from pipeline import query

    tables = {"direct": None}
    for name, ranked in (("dict", False), ("ranked", True)):
        start = perf_counter_ns()
        tables[name] = build(engine, ranked)
        elapsed = perf_counter_ns() - start
        print(
            name,
            "build s",
            round(elapsed / 1e9, 3),
            "entries",
            len(tables[name]),
            "memory/json bytes",
            *size(tables[name]),
        )
    data = cases(engine)
    times = defaultdict(list)
    hits = defaultdict(Counter)
    bad = []
    totals = Counter()
    modes = list(tables)
    for i, key in enumerate(sorted(data)):
        q = prepare(engine.lex, key, query(engine.lex, engine.mem, "实验", key, ""), "")
        old = engine.rank_candidates(key, "", "", q=q)[0][:18]
        outputs = {}
        offset = i % len(modes)
        for name in modes[offset:] + modes[:offset]:
            stats = Counter()
            start = perf_counter_ns()
            outputs[name] = suggest(engine, key, q, old, tables[name], stats)
            elapsed = perf_counter_ns() - start
            times[name].append(elapsed)
            if stats["wide_miss"] or stats["base_miss"]:
                times[name + "_fallback"].append(elapsed)
            hits[name].update(stats)
        base, merged = outputs["direct"]
        if (
            any(result != outputs["direct"] for result in outputs.values())
            or merged[: len(old) + len(base)] != old + base
        ):
            raise RuntimeError("ordered output mismatch")
        for group, word in data[key]:
            if word in merged[len(old) :]:
                totals[group] += 1
                if group == "bad" and word not in base:
                    bad.append((key, word))
    print("verified", len(data), dict(totals), "additional negatives", bad)
    for name, values in times.items():
        values.sort()
        print(
            name,
            len(values),
            dict(hits[name]),
            "us p50/p95/p99/max",
            *[
                round(values[int((len(values) - 1) * p)] / 1000, 1)
                for p in (0.5, 0.95, 0.99, 1)
            ],
        )


if __name__ == "__main__":
    with (
        tempfile.TemporaryDirectory() as temp,
        patch.dict(
            os.environ,
            {"LOCALAPPDATA": temp, "ProgramW6432": str(DATA / "empty-program-files")},
        ),
    ):
        run(evaluate)
