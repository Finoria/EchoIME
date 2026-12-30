"""Synthetic long pinyin replay with exactly one edit per case."""

import os
import sys
from statistics import median
from time import perf_counter
from unittest.mock import patch

from lab.build_solo import DATA


def main():
    os.environ["ProgramW6432"] = str(DATA / "empty-program-files")
    from lab.solo import BASE, HERE, Solo
    from lab.solo_typo import NEIGHBORS, prepare, short_query
    from pipeline import query

    assert BASE is None
    e = Solo()
    compare = "--semantic" in sys.argv

    def previous(raw, q):
        with (
            patch("lab.solo.alternatives", lambda *_: ()),
            patch("lab.solo.sentence_order", lambda k, q, w, s: w),
        ):
            return e.rank_candidates(raw, "", "", q=prepare(e.lex, raw, q))[0]

    try:
        files = ("daily22", "holdout26", "check26")
        if compare:
            files += ("check27",)
        for file in files:
            lines = (HERE / (file + ".txt")).read_text("utf8").splitlines()[:10]
            for mode in range(5):
                rows = []
                for idx, line in enumerate(lines):
                    key, target = line.split()
                    i = (
                        len(key) // 2
                        if file == "daily22"
                        else 3 + (idx * 7) % (len(key) - 6)
                    )
                    c = key[i]
                    neighbor = NEIGHBORS[c][idx % len(NEIGHBORS[c])]
                    raw = (
                        key[:i]
                        + [c, "", c + c, neighbor, neighbor + c][mode]
                        + key[i + 1 :]
                    )
                    results = {}
                    for func in (
                        (prepare, short_query) if idx % 2 else (short_query, prepare)
                    ):
                        e.lex.clear_input_cache()
                        e.expansion.extra.cache_clear()
                        start = perf_counter()
                        q = query(e.lex, e.mem, "实验", raw, "")
                        if compare and func is short_query:
                            words = previous(raw, q)
                        else:
                            a = func(e.lex, raw, q)
                            words = e.rank_candidates(raw, "", "", q=a)[0]
                        results[func] = (words, (perf_counter() - start) * 1000)
                    old, base_ms = results[short_query]
                    new, ms = results[prepare]
                    if not compare:
                        assert not old or new[0] == old[0], (raw, old[:1], new[:1])
                    if target not in new[:6] or (not mode and old != new):
                        print(raw, target, old[:1], new[:2])
                    rows.append(
                        (
                            target in old[:6],
                            target in new[:6],
                            target in old[:1],
                            target in new[:1],
                            base_ms,
                            ms,
                        )
                    )
                print(
                    file,
                    mode,
                    [sum(r[j] for r in rows) for j in range(4)],
                    round(median(r[4] for r in rows), 2),
                    round(median(r[5] for r in rows), 2),
                )
    finally:
        e.close()


if __name__ == "__main__":
    main()
