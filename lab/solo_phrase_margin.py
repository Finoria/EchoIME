"""Compare per-spelling fourth-page filters on two synthetic development sets."""

import os
import tempfile
from collections import Counter, defaultdict
from itertools import groupby
from unittest.mock import patch

from lab.build_solo import DATA
from lab.solo_ambiguity import corpus_for
from lab.solo_model_pages import expand
from lab.solo_phrase_filter import scored
from lab.solo_phrase_holdout import THRESHOLD, holdout
from lab.solo_preorder import run

# Diagnostic examples only, never used to select a candidate.
WATCH = frozenset(("你本次", "你版主", "她厨房"))
HEADS = "我你他她"


def variants(batch, scores, priors):
    """Select by score, breaking ties and displaying survivors in source order."""
    ordered = sorted(batch, key=scores.__getitem__, reverse=True)
    best = scores[ordered[0]] if ordered else float("-inf")

    def subset(limit=4, floor=float("-inf")):
        chosen = set(ordered[:limit])
        return tuple(w for w in batch if w in chosen and scores[w] >= floor)

    fixed = subset(floor=THRESHOLD)
    # The same spelling ta can stand for either pronoun. Compare the
    # two continuations against the same initial-character prior.
    peak = max(priors["他"], priors["她"])

    def adjusted(w):
        return scores[w] + (peak - priors[w[0]] if w[0] in "他她" else 0)

    return {
        "all": tuple(batch),
        "fixed": fixed,
        "shared": tuple(w for w in batch if adjusted(w) >= THRESHOLD),
        "bounded": subset(floor=max(THRESHOLD - 1, min(THRESHOLD, best - 1))),
        "top1": subset(1),
        "top2": subset(2),
        "gap1": subset(floor=best - 1),
        "gap2": subset(floor=best - 2),
        "gap3": subset(floor=best - 3),
        "fixed_or_best": fixed or subset(1),
        "fixed_or_close": subset(floor=min(THRESHOLD, best - 1)),
    }


def evaluate(engine, _host, _table):
    from lab.solo_typo import prepare
    from pipeline import query

    priors = engine.model.score("", list(HEADS))
    print("initial scores", priors)
    previous = corpus_for(engine.lex.db)
    for name, data in (
        ("previous", previous),
        ("new", holdout(engine.lex.db, previous)),
    ):
        stats = defaultdict(Counter)
        misses = defaultdict(list)
        rescued = defaultdict(list)
        weak = []
        for key, items in groupby(data, key=lambda row: row[1]):
            q = prepare(
                engine.lex, key, query(engine.lex, engine.mem, "实验", key, ""), ""
            )
            old = engine.rank_candidates(key, "", "", q=q)[0][:18]
            extended = expand(engine, "", "", (key, q), old)
            batch = extended[len(old) :]
            if (
                extended[: len(old)] != old
                or len(batch) > 4
                or len(set(extended)) != len(extended)
            ):
                raise RuntimeError("changed original choices or duplicated words")
            scores = scored(engine.model, batch, lift=False)
            modes = variants(batch, scores, priors)
            if batch and not modes["fixed"]:
                word = modes["top1"][0]
                weak.append((round(scores[word], 2), key, word))
            targets = [(group, w) for group, _, w in items if w in batch]
            for mode, selected in modes.items():
                c = stats[mode]
                c["keys"] += 1
                c["pages"] += bool(selected)
                c["words"] += len(selected)
                c["watch"] += len(WATCH.intersection(selected))
                for group, w in targets:
                    c[group] += w in selected
                    if group == "phrase":
                        c[w[0]] += w in selected
                        c["matched"] += w in batch[: len(selected)]
                        if w not in selected:
                            misses[mode].append((key, w))
                        elif w not in modes["fixed"]:
                            rescued[mode].append((key, w))
        print(name, "weakest forced", sorted(weak)[:5])
        print("mode keys pages words whole phrase matched watch", HEADS)
        for mode, c in stats.items():
            print(
                mode,
                *(
                    c[x]
                    for x in (
                        "keys",
                        "pages",
                        "words",
                        "whole",
                        "phrase",
                        "matched",
                        "watch",
                        *HEADS,
                    )
                ),
            )
            if mode in ("top2", "gap2", "shared", "bounded"):
                print("miss", misses[mode][:4], "recovered vs fixed", rescued[mode][:4])


if __name__ == "__main__":
    with (
        tempfile.TemporaryDirectory() as temp,
        patch.dict(
            os.environ,
            {"LOCALAPPDATA": temp, "ProgramW6432": str(DATA / "empty-program-files")},
        ),
    ):
        run(evaluate)
