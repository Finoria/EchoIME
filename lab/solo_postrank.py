"""Offline post-ranking recall experiment. No change to the host packet size."""

import os
import tempfile
from collections import Counter, defaultdict
from itertools import groupby
from time import perf_counter_ns
from unittest.mock import patch

from lab.build_solo import DATA
from lab.solo_ambiguity import corpus_for, transition
from lab.solo_preorder import run
from lab.solo_rescue import additions


def supplement(visible, extra, *, replace=0, limit=18):
    """Fill holes first, then replace at most the allowed number of tail slots."""
    if not 0 <= replace <= 4 or limit not in (18, 22):
        raise ValueError("invalid experiment bounds")
    if len(visible) < 6 or len(visible) > 18:
        return visible
    fresh = [word for word in dict.fromkeys(extra) if word not in visible][:4]
    take = min(len(fresh), limit - len(visible) + replace)
    if not take:
        return visible
    return visible[: limit - take] + fresh[:take]


def evaluate(engine, _host, _table):
    from lab.solo_typo import prepare
    from pipeline import query

    data = corpus_for(engine.lex.db)
    modes = [
        ("fill", 0, 18),
        ("one", 1, 18),
        ("two", 2, 18),
        ("four", 4, 18),
        ("append", 0, 22),
    ]
    stats = defaultdict(Counter)
    elapsed = defaultdict(list)
    for i, (key, items) in enumerate(groupby(data, key=lambda row: row[1])):
        q = prepare(engine.lex, key, query(engine.lex, engine.mem, "实验", key, ""), "")
        targets = list(items)
        start = perf_counter_ns()
        old = engine.rank_candidates(key, "", "", q=q)[0][:18]
        ranked = perf_counter_ns()
        extra = additions(engine.lex.decoder, key, q)
        generated = perf_counter_ns()
        elapsed["rank"].append(ranked - start)
        offset = i % len(modes)
        for label, replace, limit in modes[offset:] + modes[:offset]:
            begin = perf_counter_ns()
            new = supplement(old, extra, replace=replace, limit=limit)
            elapsed[label].append(generated - ranked + perf_counter_ns() - begin)
            if new[:6] != old[:6] or len(new) > limit or len(new) != len(set(new)):
                raise RuntimeError("page or uniqueness invariant failed")
            counts = stats[label]
            counts["keys"] += 1
            counts["changed"] += int(old != new)
            counts["removed"] += len(set(old) - set(new))
            counts["added"] += len(set(new) - set(old))
            for group, _, target in targets:
                outcome = transition(old, new, target, limit)
                if outcome in ("gained", "lost"):
                    counts[group + "_" + outcome] += 1
                    if outcome == "gained":
                        counts["page" + str(1 + new.index(target) // 6)] += 1
    for label, values in elapsed.items():
        values.sort()
        print(
            label,
            "us p50/p95",
            *[round(values[int(len(values) * p)] / 1000, 1) for p in (0.5, 0.95)],
            dict(stats[label]),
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
