"""Compare broad candidate generation with a fixed fourth-page display budget."""

import os
import tempfile
from collections import Counter, defaultdict
from time import perf_counter_ns
from unittest.mock import patch

from lab.build_solo import DATA
from lab.solo_ambiguity import corpus_for
from lab.solo_phrase_filter import scored
from lab.solo_phrase_holdout import THRESHOLD, holdout
from lab.solo_phrase_pairs import fixtures
from lab.solo_postrank import supplement
from lab.solo_preorder import run
from lab.solo_rescue import HEADS, additions

POOLS = ((10, 4), (10, 20), (18, 36))


def select(batch, scores, *, relax):
    if not batch:
        return []
    floor = THRESHOLD
    if relax:
        floor = max(floor - 1, min(floor, max(scores[w] for w in batch) - 1))
    ranked = sorted(batch, key=scores.__getitem__, reverse=True)
    chosen = {w for w in ranked[:4] if scores[w] >= floor}
    return [w for w in batch if w in chosen]


def pool(engine, key, q, old, depth, cap):
    if q.weights or len(old) != 18 or key in engine.homophones:
        return []
    return [
        w
        for w in additions(engine.lex.decoder, key, q, depth=depth, cap=cap)
        if w not in old
    ]


def cases(engine):
    previous = corpus_for(engine.lex.db)
    data = defaultdict(list)
    for name, corpus in (
        ("previous", previous),
        ("new", holdout(engine.lex.db, previous)),
    ):
        for group, key, word in corpus:
            data[key].append((name + "_" + group, word))
    for suffix, good, bad in fixtures(engine.lex.decoder.readings):
        for head, pronouns in HEADS.items():
            for pronoun in pronouns:
                data[head + suffix].extend(
                    [("good", pronoun + good), ("bad", pronoun + bad)]
                )
    return data


def fill(base, batch, scores, floor):
    if len(base) >= 4:
        return list(base)
    remaining = [w for w in batch if w not in base and scores[w] >= floor]
    return [
        *base,
        *sorted(remaining, key=scores.__getitem__, reverse=True)[: 4 - len(base)],
    ]


def record(counts, targets, batch, selected):
    counts["pool"] += len(batch)
    counts["shown"] += len(selected)
    for group, word in targets:
        counts[group + "_pool"] += int(word in batch)
        if word in selected:
            counts[group] += 1
            if group == "good":
                counts[word[0]] += 1


def evaluate(engine, _host, _table):
    from lab.solo_typo import prepare
    from pipeline import query

    stats = defaultdict(Counter)
    times = defaultdict(list)
    examples = defaultdict(list)
    data = cases(engine)
    for i, key in enumerate(sorted(data)):
        q = prepare(engine.lex, key, query(engine.lex, engine.mem, "实验", key, ""), "")
        old = engine.rank_candidates(key, "", "", q=q)[0][:18]
        offset = i % len(POOLS)
        outputs = {}
        for depth, cap in POOLS[offset:] + POOLS[:offset]:
            start = perf_counter_ns()
            batch = pool(engine, key, q, old, depth, cap)
            scores = scored(engine.model, batch, lift=False)
            elapsed = perf_counter_ns() - start
            for relax in (False, True):
                mode = cap, relax
                start = perf_counter_ns()
                selected = select(batch, scores, relax=relax)
                merged = supplement(old, selected, limit=22)
                times[mode].append(elapsed + perf_counter_ns() - start)
                if (
                    merged != old + selected
                    or len(merged) > 22
                    or len(set(merged)) != len(merged)
                ):
                    raise RuntimeError("display invariant failed")
                outputs[mode] = selected
                record(stats[mode], data[key], batch, selected)
        # Preserve every narrow selection. Time both passes, skipping
        # expanded inference when there is no fourth-page space left.
        start = perf_counter_ns()
        narrow = pool(engine, key, q, old, 10, 4)
        base = select(narrow, scored(engine.model, narrow, lift=False), relax=True)
        batch = pool(engine, key, q, old, 18, 36) if len(base) < 4 else narrow
        scores = scored(engine.model, batch, lift=False) if len(base) < 4 else {}
        elapsed = perf_counter_ns() - start
        for floor in (-18, -17, -16):
            mode = floor, True
            start = perf_counter_ns()
            selected = fill(base, batch, scores, floor)
            merged = supplement(old, selected, limit=22)
            times[mode].append(elapsed + perf_counter_ns() - start)
            if (
                base != outputs[4, True]
                or merged != old + selected
                or selected[: len(base)] != base
            ):
                raise RuntimeError("protected prefix changed")
            outputs[mode] = selected
            record(stats[mode], data[key], batch, selected)
        for mode, selected in outputs.items():
            base = outputs[4, mode[1]]
            for group, word in data[key]:
                if group in ("good", "bad") and (word in base) != (word in selected):
                    event = group + ("+" if word in selected else "-")
                    examples[mode, event].append((key, word))

    print(
        "keys",
        len(data),
        "cap relax pool shown good_pool bad_pool good bad 我你他她 previous_phrase new_phrase previous_whole new_whole us_p50_p95",
    )
    for mode, c in sorted(stats.items()):
        t = sorted(times[mode])
        print(
            (f"fill{mode[0]}" if mode[0] < 0 else mode[0]),
            mode[1],
            *(
                c[k]
                for k in (
                    "pool",
                    "shown",
                    "good_pool",
                    "bad_pool",
                    "good",
                    "bad",
                    *"我你他她",
                    "previous_phrase",
                    "new_phrase",
                    "previous_whole",
                    "new_whole",
                )
            ),
            *[round(t[int(p * len(t))] / 1000, 1) for p in (0.5, 0.95)],
        )
        if mode[0] != 4:
            for event in ("good+", "good-", "bad+", "bad-"):
                rows = examples[mode, event]
                print(event, len(rows), rows[:3])


if __name__ == "__main__":
    with (
        tempfile.TemporaryDirectory() as temp,
        patch.dict(
            os.environ,
            {"LOCALAPPDATA": temp, "ProgramW6432": str(DATA / "empty-program-files")},
        ),
    ):
        run(evaluate)
