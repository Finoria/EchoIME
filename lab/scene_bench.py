"""Replay the frozen synthetic scene set in disposable processes. No personal database."""

import argparse
import csv
import json
import math
import os
import sys
import tempfile
from collections import Counter
from contextlib import nullcontext
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from lab.build_solo import DATA, DB
from lab.ranking_baseline import measure, summary, trial_splits
from lab.ranking_guard import POLICY
from lab.scene_set import ROOT, load

VARIANTS = {
    "base": "独立原版",
    "split": "直接扩展",
    "guard": "保守方案",
    "dual": "双模型",
    "dual_split": "双模型扩展",
}
LABELS = ("strict", "equivalent", "intent")
LEXICON = {"word": "整词收录", "reading": "读音未收录", "missing": "无整词"}
FORMS = {"full": "全拼", "initial": "简拼", "mixed": "混拼"}


def fingerprint(items):
    data = [asdict(i) for i in items]
    return sha256(
        json.dumps(data, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def manifest(rows, trials, history):
    # Hash only synthetic resources and the implementation. Never include machine paths.
    code = [
        "lab/scene_set.py",
        "lab/scene_bench.py",
        "lab/ranking_baseline.py",
        "lab/ranking_guard.py",
        "lab/solo.py",
        "lab/solo_host.py",
        "lab/expand.py",
        "lab/solo_typo.py",
        "lab/models.py",
        "lab/SHA256SUMS",
        "decoder.py",
        "pipeline.py",
        "predict.py",
        "cassotis.py",
        "echo_dual.py",
    ]
    paths = {name: ROOT.parent / name for name in code}
    paths["lexicon"] = DB
    paths["readings"] = DATA / "char_lm/pinyin_readings.json"
    hashes = {
        name: sha256(path.read_bytes()).hexdigest() for name, path in paths.items()
    }
    prior = json.dumps(
        [sorted(items) for items in history], ensure_ascii=False
    ).encode()
    return {
        "scene_ids": fingerprint(rows),
        "trials": fingerprint(trials),
        "hashes": hashes,
        "history": sha256(prior).hexdigest(),
        "split_policy": POLICY,
        "counts": dict(Counter(r.partition for r in rows)),
        "keystrokes": len(trials),
        "vocabulary": dict(Counter(t.lexicon for t in trials if t.case.form == "full")),
    }


def rank_labels(example, candidates):
    allowed = {example.case.target}
    result = []
    for more in ((), example.equivalents, example.intents):
        allowed.update(more)
        result.append(next((i for i, w in enumerate(candidates, 1) if w in allowed), 0))
    return tuple(result)


def summarize(pairs):
    if not pairs:
        return {"n": 0}
    counts = Counter()
    for ex, hit in pairs:
        for label, position in zip(
            LABELS, rank_labels(ex, hit["candidates"]), strict=True
        ):
            for k in (1, 6, 18):
                counts[label + str(k)] += int(0 < position <= k)
    stats = summary(
        [dict(r, rank=r.get("rank", 0), first=r.get("first", "")) for _, r in pairs]
    )
    return dict(
        counts, n=stats["n"], median_ms=stats["median_ms"], p95_ms=stats["p95_ms"]
    )


def changes(old, new, k):
    pairs = [
        (0 < a["rank"] <= k, 0 < b["rank"] <= k) for a, b in zip(old, new, strict=True)
    ]
    return pairs.count((False, True)), pairs.count((True, False))


def verify_run(trials, run, version, variant):
    if (
        run["manifest"] != version
        or run["variant"] != variant
        or len(run["results"]) != len(trials)
    ):
        raise ValueError("Results from a different experiment or incomplete run")
    for t, hit in zip(trials, run["results"], strict=True):
        order = hit["candidates"]
        if (
            hit.get("trial_id") != fingerprint([t])
            or not isinstance(order, list)
            or len(order) > 18
            or not all(isinstance(w, str) and w for w in order)
            or hit["first"] != (order[0] if order else "")
            or hit["rank"] != rank_labels(t, order)[0]
            or not math.isfinite(hit["ms"])
            or hit["ms"] < 0
        ):
            raise ValueError(f"Malformed result for {t.case.group}")


def evaluate(trials, variant):
    # Match check_offline's Python-level isolation. No user profile, learning or TSF.
    import socket

    socket.gethostname = lambda: "synthetic-eval"
    blocked = []

    def deny(event, args):
        if event.startswith("socket.") or event in (
            "http.client.connect",
            "urllib.Request",
        ):
            blocked.append(event)
            raise PermissionError("Offline synthetic replay")

    sys.addaudithook(deny)
    for k in list(os.environ):
        if k.upper().startswith("ECHO_"):
            del os.environ[k]
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(LOCALAPPDATA=tmp, APPDATA=tmp)
        dual = variant in ("dual", "dual_split")
        if not dual:
            os.environ["ProgramW6432"] = str(Path(tmp) / "empty")
        with (
            patch("lab.expand.splits", trial_splits)
            if variant in ("split", "dual_split")
            else nullcontext()
        ):
            results = measure(
                "dual" if dual else "solo",
                [t.case for t in trials],
                guard=variant == "guard",
                keep_candidates=True,
            )
    if blocked:
        raise RuntimeError(f"Unexpected network calls: {sorted(set(blocked))}")
    for trial, row in zip(trials, results, strict=True):
        row["trial_id"] = fingerprint([trial])
    return results


def sections(trials):
    for i, t in enumerate(trials):
        c = t.case
        buckets = ["all", c.form, c.category, t.lexicon, "right" if c.after else "left"]
        if t.equivalents:
            buckets.append("equivalent_available")
        if t.intents:
            buckets.append("other_intent")
        if c.form == "mixed":
            buckets.append("contrast" if c.group[0] in "ZCS" else "other_mixed")
            if c.key.endswith(("zh", "ch", "sh")):
                buckets.append("mixed_tail")
        yield i, buckets


def report(trials, runs):
    by = {}
    for i, buckets in sections(trials):
        for key in buckets:
            by.setdefault(key, []).append(i)
    results = {}
    for key, ids in by.items():
        metrics = {}
        for name, rows in runs.items():
            values = summarize([(trials[i], rows[i]) for i in ids])
            reference = "dual" if name == "dual_split" else "base"
            values["relative_to"] = reference
            for k in (1, 6, 18):
                gain, loss = changes(
                    [runs[reference][i] for i in ids], [rows[i] for i in ids], k
                )
                values[f"gains{k}"], values[f"losses{k}"] = gain, loss
            metrics[name] = values
        results[key] = metrics
    return results


def write_table(path, trials, runs):
    with path.open("x", encoding="utf-8-sig", newline="") as f:
        out = csv.writer(f)
        out.writerow(
            [
                "组号",
                "语境",
                "前文",
                "目标",
                "后文",
                "拼法",
                "拼音",
                "整词覆盖",
                "可接受近义词",
                "其他合理意图",
            ]
            + [
                name + suffix
                for name in VARIANTS.values()
                for suffix in (
                    "首选",
                    "准确名次",
                    "含近义名次",
                    "含其他意图名次",
                    "耗时毫秒",
                )
            ]
        )
        for i, t in enumerate(trials):
            c = t.case
            row = [
                c.group,
                c.category,
                c.before,
                c.target,
                c.after,
                FORMS[c.form],
                c.key,
                LEXICON[t.lexicon],
                "、".join(t.equivalents),
                "、".join(t.intents),
            ]
            for entries in runs.values():
                hit = entries[i]
                row.extend(
                    [
                        hit["first"],
                        *[n or "未进前18" for n in rank_labels(t, hit["candidates"])],
                        round(hit["ms"], 3),
                    ]
                )
            out.writerow(row)


def save(path, obj):
    with path.open("x", encoding="utf8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=("freeze", *VARIANTS, "report"))
    p.add_argument("directory", type=Path)
    args = p.parse_args()
    rows, trials, old = load()
    stamp = manifest(rows, trials, old)
    directory = args.directory
    frozen = directory / "manifest.json"
    if args.action == "freeze":
        directory.mkdir(exist_ok=False, parents=True)
        save(frozen, stamp)
        print(
            stamp["counts"], stamp["keystrokes"], stamp["vocabulary"], stamp["trials"]
        )
        return
    if json.loads(frozen.read_text("utf8")) != stamp:
        p.error("Data or code changed after freeze. Use a new directory.")
    version = sha256(frozen.read_bytes()).hexdigest()
    if args.action == "report":
        runs = {}
        for name in VARIANTS:
            run = json.loads((directory / (name + ".json")).read_text("utf8"))
            verify_run(trials, run, version, name)
            runs[name] = run["results"]
        stats = report(trials, runs)
        write_table(directory / "cases.csv", trials, runs)
        save(directory / "summary.json", stats)
        for label in ("all", "mixed", "contrast", "missing"):
            if label in stats:
                print(
                    label,
                    [
                        (
                            k,
                            s["n"],
                            s["strict1"],
                            s["strict6"],
                            s["equivalent1"],
                            s["intent1"],
                            s["gains1"],
                            s["losses1"],
                        )
                        for k, s in stats[label].items()
                    ],
                )
        return
    dest = directory / (args.action + ".json")
    if dest.exists():
        p.error("Refusing to overwrite earlier results")
    data = evaluate(trials, args.action)
    run = {"manifest": version, "variant": args.action, "results": data}
    verify_run(trials, run, version, args.action)
    save(dest, run)
    print(args.action, summary(data))


if __name__ == "__main__":
    main()
