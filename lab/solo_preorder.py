"""Offline provisional ranking experiment. Never store user input or start a live service."""

import argparse
import json
import os
import tempfile
from collections import Counter
from time import perf_counter
from unittest.mock import patch

from lab.build_solo import DATA

# Evaluation only. The generator does not see these keys or their targets.
NEW = {
    "woys": "我也是",
    "niys": "你也是",
    "tays": "他也是",
    "woyd": "我有点",
    "niyy": "你愿意",
    "woky": "我可以",
    "niky": "你可以",
    "taky": "他可以",
    "woxh": "我喜欢",
    "nixh": "你喜欢",
    "tazd": "他知道",
    "tazn": "他在哪",
    "taxy": "他需要",
    "wozl": "我这里",
    "nizl": "你这里",
    "woyg": "我应该",
    "njt": "那几天",
    "wzq": "五子棋",
    "tjt": "太极图",
    "nzt": "男侦探",
}
HOLDOUT = {
    "wozs": "我只是",
    "nizs": "你只是",
    "tazs": "他只是",
    "wosy": "我所有",
    "woyz": "我一直",
    "niyz": "你一直",
    "woxw": "我希望",
    "nixw": "你希望",
    "woyj": "我已经",
    "niyj": "你已经",
    "tayj": "他已经",
    "wozz": "我正在",
    "nizz": "你正在",
    "tazz": "他正在",
    "taxz": "他现在",
    "nixz": "你现在",
    "tazj": "他自己",
    "wozj": "我自己",
    "nizj": "你自己",
    "tahh": "他还好",
}
ALTERNATES = {
    "wjt": "为家庭",
    "womt": "我每天",
    "nimt": "你每天",
    "woxy": "我想要",
    "woxq": "我想起",
    "niyq": "你邀请",
    "wms": "我们是",
    "tms": "他们是",
}


def promote(table, key, order, *, before="", after="", weights=None, enabled=True):
    if not enabled or before or after or weights:
        return order
    entry = table.get(key)
    if not entry:
        return order
    original, slot, keep_first = entry
    if tuple(order) != original or not 0 < slot < len(order):
        return order
    if keep_first and slot < 6:
        return order
    start = int(keep_first)
    return [*order[:start], order[slot], *order[start:slot], *order[slot + 1 :]]


def suffix_pool(db):
    return [
        key
        for (key,) in db.execute(
            """SELECT jianpin FROM dict_jianpin WHERE length(jianpin)=2
        GROUP BY jianpin ORDER BY sum(weight) DESC,jianpin LIMIT 320"""
        )
    ]


def build(engine, host):
    from lab.solo_host import BasicDictionary
    from lab.solo_typo import prepare
    from pipeline import query

    suffixes = suffix_pool(engine.lex.db)
    table = {}
    stats = Counter()
    for head in ("wo", "ni", "ta", "w", "n", "t"):
        for suffix in suffixes:
            key = head + suffix
            q = prepare(
                engine.lex, key, query(engine.lex, engine.mem, "实验", key, ""), ""
            )
            stats["keys"] += 1
            if q.weights or len(q.words) < 2:
                stats["skip"] += 1
                continue
            raw = host.provisional_order(key, "", "", q.words, {})
            ranked, _ = engine.rank_candidates(key, "", "", q=q)
            if not ranked or ranked[0] not in raw:
                stats["absent"] += 1
            elif ranked[0] == raw[0]:
                stats["same"] += 1
            else:
                # Keep ambiguous initials, complete dictionary words and
                # established time expressions in first place.
                keep = (
                    len(head) == 1
                    or raw[0][1:] in BasicDictionary.temporal
                    or bool(
                        engine.lex.db.execute(
                            "SELECT 1 FROM dict_base WHERE text=? LIMIT 1", (raw[0],)
                        ).fetchone()
                    )
                )
                table[key] = (tuple(raw), raw.index(ranked[0]), keep)
    print(
        "generated",
        stats,
        "entries",
        len(table),
        "active",
        sum(not keep or slot >= 6 for _, slot, keep in table.values()),
        "bytes",
        len(json.dumps(table, ensure_ascii=False, separators=(",", ":")).encode()),
        flush=True,
    )
    return table


def evaluate(engine, host, table):
    from lab.solo_paced import CASES
    from lab.solo_typo import prepare
    from pipeline import query

    direct = {key: (words, slot, False) for key, (words, slot, _) in table.items()}
    for name, cases in (
        ("prior", CASES),
        ("new", NEW),
        ("alternate", ALTERNATES),
        ("holdout", HOLDOUT),
    ):
        totals = Counter()
        for key, target in cases.items():
            q = prepare(
                engine.lex, key, query(engine.lex, engine.mem, "实验", key, ""), ""
            )
            order = host.provisional_order(key, "", "", q.words, q.weights)
            result = promote(table, key, order, weights=q.weights)
            if sorted(order) != sorted(result):
                raise RuntimeError("candidate set changed")
            for label, items in (
                ("old", order),
                ("direct", promote(direct, key, order, weights=q.weights)),
                ("guard", result),
            ):
                totals[label] += int(items[0] == target)
                totals[label + "6"] += int(target in items[:6])
            if order != result:
                print(
                    name,
                    key,
                    target,
                    "top",
                    order[0],
                    "->",
                    result[0],
                    "target slot",
                    order.index(target) + 1 if target in order else None,
                    "->",
                    result.index(target) + 1 if target in result else None,
                )
        print(name, len(cases), totals, flush=True)


def run(report=evaluate):
    from lab.solo import Solo
    from lab.solo_host import BASE, SoloHost
    from lab.solo_trial import configure

    if BASE is not None:
        raise RuntimeError("independent engine only")
    host = SoloHost(":memory:")
    configure(host, (), False, False, False, False)
    host.start()
    try:
        if not host.ready.wait(10) or host.error:
            raise RuntimeError(host.error or "startup timeout")
        engine = Solo()
        try:
            start = perf_counter()
            table = build(engine, host)
            print("build seconds", round(perf_counter() - start, 2))
            report(engine, host, table)
            return table
        finally:
            engine.close()
    finally:
        host.shutdown()


if __name__ == "__main__":
    with (
        tempfile.TemporaryDirectory() as temp,
        patch.dict(
            os.environ,
            {"LOCALAPPDATA": temp, "ProgramW6432": str(DATA / "empty-program-files")},
        ),
    ):
        parser = argparse.ArgumentParser()
        parser.add_argument("--paced", action="store_true")
        args = parser.parse_args()
        entries = run()
        if args.paced:
            from lab.solo_paced import main

            main(entries)
