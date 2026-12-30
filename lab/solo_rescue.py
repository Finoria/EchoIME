"""Offline-only comparison of bounded pronoun expansion on synthetic inputs."""

import os
import tempfile
from collections import Counter, defaultdict
from copy import copy
from itertools import groupby
from time import perf_counter_ns
from unittest.mock import patch

from lab.build_solo import DATA
from lab.solo_ambiguity import corpus_for, transition
from lab.solo_preorder import run

HEADS = {"w": "我", "wo": "我", "n": "你", "ni": "你", "t": "他她", "ta": "他她"}


def additions(decoder, key, q, *, depth=10, cap=4):
    from decoder import INITIALS

    if not 1 <= depth <= 18 or not 1 <= cap <= 36:
        raise ValueError("outside experiment bounds")
    head = key[:-2]
    if (
        head not in HEADS
        or key in decoder.syllables
        or q.weights
        or not all(c in INITIALS for c in key[-2:])
    ):
        return []
    available = {w for w, _ in decoder.terms((head,))[:10]}
    heads = [w for w in HEADS[head] if w in available]
    seen = set(q.words)
    extra = []
    for suffix, _ in decoder.terms(tuple(key[-2:]))[:depth]:
        for prefix in heads:
            word = prefix + suffix
            if word not in seen:
                seen.add(word)
                extra.append(word)
                if len(extra) == cap:
                    return extra
    return extra


def defer(new, extra):
    # Only the expanded ranking is available at inference time.
    if not extra:
        return new
    first = [word for word in new if word not in extra][:6]
    return first + [word for word in new if word not in first]


def evaluate(engine, host, _table):
    from lab.solo_typo import prepare
    from pipeline import query

    data = corpus_for(engine.lex.db)
    totals = defaultdict(Counter)
    times = defaultdict(list)
    counts = Counter()
    for i, (key, items) in enumerate(groupby(data, key=lambda row: row[1])):
        q = prepare(engine.lex, key, query(engine.lex, engine.mem, "实验", key, ""), "")
        provisional = host.provisional_order(key, "", "", q.words, q.weights)
        results = {}
        for mode in ("base", "extra") if i % 2 else ("extra", "base"):
            start = perf_counter_ns()
            trial = q
            if mode == "extra":
                extra = additions(engine.lex.decoder, key, q)
                if extra:
                    trial = copy(q)
                    trial.words = q.words + extra
                counts[len(extra)] += 1
                times["generate"].append(perf_counter_ns() - start)
            results[mode] = engine.rank_candidates(key, "", "", q=trial)[0]
            times[mode].append(perf_counter_ns() - start)
            if mode == "extra":
                tail = defer(results[mode], extra)
                times["tail"].append(perf_counter_ns() - start)
        old = results["base"]
        new = results["extra"]
        for group, _, target in items:
            if target not in provisional and target in extra:
                totals[group, "generated", 0]["added"] += 1
            for label, order in (("raw", new), ("tail", tail)):
                for n in (1, 6, 18):
                    totals[group, label, n][transition(old, order, target, n)] += 1
    print("extra per key", dict(counts))
    for label, values in times.items():
        values.sort()
        print(
            label,
            "us p50/p95",
            *[round(values[int(p * len(values))] / 1000, 1) for p in (0.5, 0.95)],
        )
    for bucket, counter in sorted(totals.items()):
        print(*bucket, dict(counter))


if __name__ == "__main__":
    with (
        tempfile.TemporaryDirectory() as temp,
        patch.dict(
            os.environ,
            {"LOCALAPPDATA": temp, "ProgramW6432": str(DATA / "empty-program-files")},
        ),
    ):
        run(evaluate)
