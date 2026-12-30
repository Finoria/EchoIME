"""Offline fourth-page comparisons using only the shipped dictionary and model."""

import os
import tempfile
from collections import Counter, defaultdict
from itertools import groupby
from time import perf_counter_ns
from unittest.mock import patch

from lab.build_solo import DATA
from lab.solo_ambiguity import corpus_for
from lab.solo_model_pages import expand
from lab.solo_preorder import run


def scored(model, words, *, lift):
    if not words:
        return {}
    batch = list(words)
    if lift:
        batch += [part for word in words for part in (word[:1], word[1:])]
    scores = model.score("", list(dict.fromkeys(batch)))
    if not lift:
        return scores
    return {word: scores[word] - scores[word[:1]] - scores[word[1:]] for word in words}


def keep(words, scores, threshold):
    # Score only decides inclusion. Never reshuffle the displayed choices.
    return [w for w in words if scores[w] >= threshold]


def evaluate(engine, _host, _table):
    from lab.solo_typo import prepare
    from pipeline import query

    data = corpus_for(engine.lex.db)
    totals = defaultdict(Counter)
    times = defaultdict(list)
    single = {}
    flips = Counter()
    for i, (key, items) in enumerate(groupby(data, key=lambda row: row[1])):
        q = prepare(engine.lex, key, query(engine.lex, engine.mem, "实验", key, ""), "")
        old = engine.rank_candidates(key, "", "", q=q)[0][:18]
        start = perf_counter_ns()
        extended = expand(engine, "", "", (key, q), old)
        generated = perf_counter_ns() - start
        if (
            extended[: len(old)] != old
            or len(extended) > 22
            or len(set(extended)) != len(extended)
        ):
            raise RuntimeError("candidate list invariant")
        words = extended[len(old) :]
        modes = {"direct": words, "dict2": words[:2]}
        times["direct"].append(generated)
        for lift in (True, False) if i % 2 else (False, True):
            label = "lift" if lift else "joint"
            start = perf_counter_ns()
            scores = scored(engine.model, words, lift=lift)
            duration = perf_counter_ns() - start
            if words:
                times[label + "-extra"].append(duration)
            for threshold in (-2, -1, 0) if lift else (-18, -17, -16):
                begin = perf_counter_ns()
                mode = label + str(threshold)
                modes[mode] = keep(words, scores, threshold)
                times[mode].append(generated + duration + perf_counter_ns() - begin)
        modes["matched"] = words[: len(modes["joint-18"])]
        # Check whether a word-only score cache would reproduce batched decisions.
        for word in words:
            if word not in single:
                single[word] = engine.model.score("", [word])[word]
        for threshold in (-18, -17, -16):
            batch = modes["joint" + str(threshold)]
            alone = keep(words, single, threshold)
            flips[threshold] += len(set(batch) ^ set(alone))
        modes["single-18"] = keep(words, single, -18)
        # The target list is only consulted after all selections are fixed.
        targets = list(items)
        for mode, chosen in modes.items():
            counts = totals[mode]
            counts["keys"] += 1
            counts["pages"] += int(bool(chosen))
            counts["added"] += len(chosen)
            for group, _, target in targets:
                counts[group] += int(target in chosen)
        if key in ("nbc", "nbz", "tacf"):
            print(
                key, {m: modes[m] for m in ("direct", "joint-18", "joint-17", "lift-1")}
            )
    print("unique", len(single), "single vs batch flips", dict(flips))
    for mode, counts in totals.items():
        print(mode, dict(counts))
    for mode, values in times.items():
        values.sort()
        print(
            mode,
            "us p50/p95",
            len(values),
            *[round(values[int(len(values) * p)] / 1000, 1) for p in (0.5, 0.95)],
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
