"""Cross-check conditional routing using independently timed full lookup and skip runs."""

import argparse
import csv
import json
from collections import Counter
from pathlib import Path
from statistics import mean, median

from lab import scene_bench as bench
from lab import select_bench as runner
from lab import select_probe as probe
from lab import select_strict as strict
from lab import spoken_report as previous
from lab.initial_bench import digest
from lab.initial_report import same_order
from lab.long_bench import target
from lab.pair_report import pairs
from lab.phrase_report import replay
from lab.scene_set import ROOT
from lab.select_worker import TAGS

NAMES = {
    "duel": "不补词尾",
    "tail": "逐个补查",
    "gate": "按需逐个查",
    "strict": "按需查 0.85",
    "compact": "合批补查",
    "wide": "合批多查开头",
    "auto": "按需合批多查",
}
WATCH = (*previous.WATCH, "发个消息", "送了我", "检票了", "正在厨房")


def route(plan, row):
    reason = row["reason"]
    if reason in ("partial", "bypass"):
        return "off"
    if plan in runner.PLANS[:2]:
        return "run" if plan == "tail" else "none"
    return reason.split("/")[0]


def align(runs):
    """Each conditional result must equal a full reference trace, including tie order."""
    for record in zip(*(runs[k] for k in runner.PLANS), strict=True):
        results = dict(zip(runner.PLANS, record, strict=True))
        base = results["duel"]
        for r in record[1:]:
            if r["trial_id"] != base["trial_id"] or list(base["best"].items()) != [
                (w, tag) for w, tag in r["best"].items() if tag not in TAGS
            ]:
                raise ValueError("First-stage proposals changed")
            if base["reason"] in ("partial", "bypass"):
                replay([base], [r])
        if route("auto", results["auto"]) != route("gate", results["gate"]):
            raise ValueError("Changed gating decision")
        for plan, full in (("gate", "tail"), ("auto", "wide")):
            r = results[plan]
            choice = full if route(plan, r) == "run" else "duel"
            other = results[choice]
            replay(
                [dict(other, reason=other["reason"].split("/")[-1])],
                [dict(r, reason=r["reason"].split("/")[-1])],
            )


def subsets(ts, labels):
    n = len(ts)
    old = n - runner.NEW
    if old != 603:
        raise ValueError("Changed historical sample")
    new = list(range(old, n))
    ids = {
        "all": list(range(n)),
        "fresh": new,
        "old": list(range(old)),
        "three": new[:64],
        "four": new[64:],
        "pairs": list(range(347, 475)),
        "watch": [i for i, t in enumerate(ts) if t.case.target in WATCH],
    }
    if len(ids["watch"]) != len(WATCH):
        raise ValueError("Missing example")
    for g in ("mid", "end"):
        ids[g] = [
            i for i, label in zip(new, labels[-runner.NEW :], strict=True) if label == g
        ]
    return ids


def metrics(ts, runs, ids, paired=False):
    ref = [ts[i] for i in ids]
    group = {}
    for plan, rows in runs.items():
        seq = [rows[i] for i in ids]
        stats = bench.summarize(list(zip(ref, seq, strict=True)))
        if paired:
            stats.update(pairs(ref, seq))
        stats["paths"] = dict(Counter(route(plan, r) for r in seq))
        stats["mean_ms"] = round(mean(r["ms"] for r in seq), 2)
        baseline = [runs["tail"][i] for i in ids]
        stats["order_changes"] = {
            str(n): sum(
                a["candidates"][:n] != b["candidates"][:n]
                for a, b in zip(baseline, seq, strict=True)
            )
            for n in (1, 6, 18)
        }
        stats["target_moved"] = sum(
            a["rank"] != b["rank"] for a, b in zip(baseline, seq, strict=True)
        )
        stats["paired_ms"] = {}
        for action in stats["paths"]:
            changes = [
                b["ms"] - a["ms"]
                for a, b in zip(baseline, seq, strict=True)
                if route(plan, b) == action
            ]
            stats["paired_ms"][action] = {
                "median": round(median(changes), 2),
                "mean": round(mean(changes), 2),
            }
        stats["extra"] = sum(tag in TAGS for r in seq for tag in r["best"].values())
        stats["rescued"] = sum(
            r["best"].get(t.case.target) in TAGS for t, r in zip(ref, seq, strict=True)
        )
        stats["diff"] = {
            key: {
                str(k): bench.changes([comp[i] for i in ids], seq, k)
                for k in (1, 6, 18)
            }
            for key, comp in runs.items()
        }
        group[plan] = stats
    return group


def simulate(signals, runs, ids):
    """Compose only measured branches. Timings cannot be inferred this way."""
    grid = []
    for margin in probe.LEVELS:
        skip = [probe.skip(signals[i], margin) for i in ids]
        expected = [runs["tail"][i] for i in ids]
        results = [
            runs["duel" if flag else "tail"][i]
            for i, flag in zip(ids, skip, strict=True)
        ]
        if margin == 0.65:
            same_order(results, [runs["gate"][i] for i in ids])
        row = {"margin": margin, "skipped": sum(skip)}
        for n in (1, 6, 18):
            row[f"hit{n}"] = sum(0 < r["rank"] <= n for r in results)
            row[f"gain{n}"], row[f"loss{n}"] = bench.changes(expected, results, n)
        grid.append(row)
    return grid


def check_strict(signals, runs):
    for sample, r, a, b in zip(
        signals, runs["strict"], runs["duel"], runs["tail"], strict=True
    ):
        flag = probe.skip(sample, strict.MARGIN)
        if (route("strict", r) == "skip") != flag:
            raise ValueError("Strict decision disagrees with fast scores")
        ref = a if flag else b
        replay([ref], [dict(r, reason=r["reason"].split("/")[-1])])


def verify(directory, history, choice):
    data = runner.dataset()
    manifest = directory / "manifest.json"
    if runner.freeze(data) != json.loads(manifest.read_text("utf8")):
        raise ValueError("Changed manifest")
    version = digest(manifest)
    files = {}

    def read(plan, mode):
        file = directory / f"{plan}-{mode}.json"
        run = json.loads(file.read_text("utf8"))
        if plan == "strict":
            strict.validate(runner.inputs(data, mode), run, version, mode)
        else:
            runner.validate(runner.inputs(data, mode), run, version, plan, mode)
        files[file.name] = digest(file)
        return run["results"]

    ts = runner.inputs(data, "forward")
    ids = subsets(ts, data[2])
    runs = {k: read(k, "forward") for k in NAMES}
    align(runs)
    parent = history / "r152/compare"
    audit, old_rows = previous.verify(parent, history, "tail")

    def reference(name):
        f = parent / name
        if digest(f) != audit["files"][name]:
            raise ValueError("Previous experiment changed")
        return json.loads(f.read_text("utf8"))["results"]

    for key in ("duel", "tail"):
        replay(reference(key + "-forward.json"), runs[key][: len(ids["old"])])
    if len(old_rows) != len(ids["old"]):
        raise ValueError("Missing previous rows")
    rev = {k: read(k, "reverse") for k in ("tail", choice, "strict")}
    for k, seq in rev.items():
        replay(runs[k], seq)
    signals = probe.verify(directory, ts, runs["gate"])
    check_strict(signals, runs)
    files["signals.json"] = digest(directory / "signals.json")
    controls = read("duel", "controls")
    expected = {r["trial_id"]: r for r in reference("tail-live.json") + controls}
    live = read(choice, "live")
    stream = list(zip(runner.inputs(data, "live"), live, strict=True))
    rest = [r for t, r in stream if not target(t)]
    if len(rest) + len(ts) != len(live) or any(r["reason"] != "bypass" for r in rest):
        raise ValueError("Control lookup changed")
    same_order([expected[r["trial_id"]] for r in rest], rest)
    replay(runs[choice], [r for t, r in stream if target(t)])
    ids["skipped"] = [
        i for i, r in enumerate(runs["auto"]) if route("auto", r) == "skip"
    ]
    ids["safe"] = [
        i for i, r in enumerate(runs["strict"]) if route("strict", r) == "skip"
    ]
    ids["searched"] = [
        i for i, r in enumerate(runs["auto"]) if route("auto", r) == "run"
    ]
    ids["misses"] = [i for i, r in enumerate(runs["tail"]) if not r["rank"]]
    ids["heads"] = [
        i for i, r in enumerate(old_rows) if r["miss"] == previous.probe.LABELS["head"]
    ]
    if len(ids["heads"]) != 38:
        raise ValueError("Unexpected head group")
    report = {
        "manifest": version,
        "prior": audit["manifest"],
        "files": files,
        "selected": choice,
        "controls": len(data[3]),
        "live": bench.summary(live),
        "untouched": len(rest),
        "groups": {g: metrics(ts, runs, ix, g == "pairs") for g, ix in ids.items()},
        "reverse": metrics(ts, rev, ids["all"]),
        "simulation": {g: simulate(signals, runs, ix) for g, ix in ids.items()},
    }
    future = {
        s.split()[1]: s.split()[-1]
        for s in (ROOT / "select_fresh.txt").read_text("utf8").splitlines()
    }
    rows = []
    for i, t in enumerate(ts):
        c = t.case
        old = old_rows[i] if i < len(old_rows) else {}
        hits = {}
        for name, results in runs.items():
            r = results[i]
            hits[name] = {
                key: r[key] for key in ("candidates", "rank", "ms", "best", "reason")
            }
            hits[name]["route"] = route(name, r)
        rows.append(
            {
                "id": c.group,
                "key": c.key,
                "left": c.before,
                "target": c.target,
                "hidden": future[c.group] if i in ids["mid"] else old.get("hidden", ""),
                "previous": old.get("miss", ""),
                "signal": {k: signals[i][k] for k in ("lead", "gap")}
                if signals[i]
                else None,
                "sets": [g for g, ix in ids.items() if i in ix],
                "hits": hits,
            }
        )
    return report, rows


def export(report, rows, dest):
    page = Path(__file__).with_suffix(".html").read_text("utf8")
    if page.count("/*DATA*/") != 1:
        raise ValueError("Missing dataset marker")
    payload = json.dumps(
        {
            "groups": report["groups"],
            "simulation": report["simulation"],
            "selected": report["selected"],
            "names": NAMES,
            "rows": rows,
        },
        ensure_ascii=False,
        separators=(",", ":"),
    ).replace("<", r"\u003c")
    dest.mkdir(parents=True, exist_ok=False)
    bench.save(dest / "summary.json", report)
    (dest / "index.html").write_text(page.replace("/*DATA*/", payload), encoding="utf8")
    with (dest / "cases.csv").open("x", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "题号",
                "前文",
                "简拼",
                "目标词",
                "未提供给模型的后续",
                "上轮漏词阶段",
                "首位每字分",
                "每字领先",
            ]
            + [
                name + suffix
                for name in NAMES.values()
                for suffix in ("名次", "前六", "补查", "动作", "毫秒")
            ]
        )
        routes = {
            "run": "补查",
            "skip": "置信度高，跳过",
            "off": "不适用",
            "none": "仅复核",
        }
        for row in rows:
            line = [
                row[k] for k in ("id", "left", "key", "target", "hidden", "previous")
            ]
            line.extend((row["signal"] or {}).get(k) for k in ("lead", "gap"))
            for name in NAMES:
                r = row["hits"][name]
                line.extend(
                    [
                        r["rank"],
                        " / ".join(r["candidates"][:6]),
                        routes[r["route"]],
                        r["reason"],
                        r["ms"],
                    ]
                )
            writer.writerow(line)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument("history", type=Path)
    p.add_argument("choice", choices=("gate",))
    p.add_argument("output", type=Path)
    a = p.parse_args()
    report, rows = verify(a.directory, a.history, a.choice)
    export(report, rows, a.output)
    print("PASS", report["live"], "unaffected", report["untouched"])
