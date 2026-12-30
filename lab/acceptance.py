"""Run python -m lab.acceptance in the development checkout, no live service."""

import json
import math
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from statistics import median
from time import perf_counter


def data(name):
    return [
        s.split()
        for s in Path(__file__)
        .with_name(f"accept_{name}.txt")
        .read_text(encoding="utf-8-sig")
        .splitlines()
    ]


def cases():
    for i, kind in enumerate(("full", "initial", "mixed", "insert")):
        for left, target, full, initial, mix, right in data("words"):
            yield (
                kind,
                left,
                target,
                (full, initial, mix, initial)[i],
                right if i == 3 else "",
            )
    for target, key in data("lines"):
        yield "sentence", "", target, key, ""
        m = len(key) // 2
        yield "missing", "", target, key[:m] + key[m + 1 :], ""


def run(solo):
    if solo:
        from lab.build_solo import DATA, DB

        os.environ["ProgramW6432"] = str(DATA / "empty-program-files")
    from bench import Dictionary, Memory, resident
    from cassotis import BASE
    from feedback import Pace
    from pipeline import query

    if solo:
        from lab.solo_host import BasicDictionary, SoloPredictor, prepare

        assert BASE is None
        lex, engine = BasicDictionary(DB), SoloPredictor()
    else:
        from echo_dual import Background

        lex, engine = Dictionary(), Background()
    mem = Memory()

    def lookup(left, key, right):
        q = query(lex, mem, "test", key, left)
        if solo:
            q = prepare(lex, key, q, left)
        if not q.words:
            return []
        engine.submit_query(key, left, q, after=right, mode=Pace("均衡", defer=True))
        engine.pending.result(timeout=30)
        v, order, _, _ = engine.out.get_nowait()
        assert v == engine.version and engine.model is not None
        if not solo:
            assert engine.fast and not engine.disabled, engine.disabled
        return order[:6]

    def complete(left, word):
        parts = engine.pool.submit(
            engine.continue_word, left, word, "均衡", engine.interrupt, 0
        ).result(timeout=30)
        return "".join(parts[1:])

    rows = []
    tails = []
    try:
        lookup("这是", "ceshi", "")
        complete("这是", "测试")
        for kind, left, target, key, right in cases():
            start = perf_counter()
            words = lookup(left, key, right)
            ms = (perf_counter() - start) * 1000
            rows.append(
                [kind, words.index(target) + 1 if target in words else 99, ms, words]
            )
        for left, word, *_, ref in data("words"):
            start = perf_counter()
            suffix = complete(left, word)
            tails.append([suffix, (perf_counter() - start) * 1000])
        mib = resident()
        misses = []
        if solo:
            # Replay outside the timed section to inspect the uncapped list.
            for case, row in zip(cases(), rows, strict=True):
                kind, left, target, key, right = case
                if kind not in ("initial", "mixed", "insert") or row[1] <= 6:
                    continue
                q = prepare(lex, key, query(lex, mem, "test", key, left), left)
                pool, _ = engine.pool.submit(
                    engine.model.rank_candidates, key, left, right, q=q
                ).result(timeout=30)
                assert pool[:6] == row[3]
                misses.append(
                    (kind, target, pool.index(target) + 1 if target in pool else None)
                )
        return {"rows": rows, "tails": tails, "mib": mib, "misses": misses}
    finally:
        engine.close()
        mem.close()
        lex.close()


def latency(values):
    return tuple(
        round(v, 2)
        for v in (median(values), sorted(values)[math.ceil(0.95 * len(values)) - 1])
    )


def compare():
    results = {}
    for mode in ("dual", "solo", "solo", "dual"):
        with tempfile.TemporaryDirectory() as root:
            r = json.loads(
                subprocess.check_output(
                    [sys.executable, "-X", "utf8", "-m", "lab.acceptance", mode],
                    env=dict(os.environ, LOCALAPPDATA=root, APPDATA=root),
                )
            )
        rows = r["rows"]
        if r["misses"]:
            print(r["misses"])
        print(mode, r["mib"], "MiB", flush=True)
        for group in ["all", *dict.fromkeys(a[0] for a in rows)]:
            subset = [row for row in rows if group in ("all", row[0])]
            print(
                group,
                len(subset),
                *[sum(row[1] <= k for row in subset) for k in (1, 6)],
                latency([row[2] for row in subset]),
            )
        tails = r["tails"]
        print(
            "tails",
            sum(bool(s) for s, _ in tails),
            sum(
                bool(s) and s[0] == w[-1][0]
                for (s, _), w in zip(tails, data("words"), strict=True)
            ),
            latency([t for _, t in tails]),
        )
        signature = ([row[3] for row in rows], [s for s, _ in tails])
        if mode in results:
            assert results[mode] == signature, "outputs changed between runs"
        results[mode] = signature
    for w, a, b in zip(
        data("words"), results["dual"][1], results["solo"][1], strict=True
    ):
        print(w[0] + w[1], a or "-", b or "-")
    for case, a, b in zip(cases(), results["dual"][0], results["solo"][0], strict=True):
        if a[:1] != b[:1]:
            print(case[0], case[2], a[:1], b[:1])


if __name__ == "__main__":
    if len(sys.argv) == 1:
        compare()
    else:
        print(json.dumps(run(sys.argv[1] == "solo")))
