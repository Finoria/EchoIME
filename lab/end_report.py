"""Verified comparison of end-of-sentence ranking and separate r148 replication."""

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

from lab import end_bench as runner
from lab import pair_report as prior
from lab import scene_bench as bench
from lab.initial_bench import digest
from lab.initial_report import same_order
from lab.stable_report import stats

NAMES = {
    "two": "上轮基线",
    "clip": "保留截断",
    "raw": "保留分差",
    "lift": "前文对照 · 4 词",
    "one": "前文对照 · 1 词",
    "relax": "只提上限",
    "joint": "前文再选 + 提上限",
    "joint_tail": "后文再选 + 提上限",
}
LABELS = {
    "all": "句尾全部",
    "new": "句尾新题",
    "old": "句尾旧题",
    "short": "短前文",
    "long": "长前文",
    "same": "全拼相同",
    "different": "只同简拼",
    "other": "其他句尾",
    "inside": "句中新题",
    "cue": "后文有线索",
    "weak": "后文线索弱",
}


def check_preserved(base, row):
    if (
        row["original"] != base["original"]
        or row["added"] != base["added"] + row["rescued"]
    ):
        raise ValueError("Original finalist count changed")
    novel = set(row["novel"])
    if novel.intersection(base["candidates"]):
        raise ValueError("Duplicate original words")
    remaining = [w for w in row["candidates"] if w not in novel]
    if remaining != base["candidates"][: len(remaining)] or len(
        row["candidates"]
    ) < len(base["candidates"]):
        raise ValueError("Baseline order changed")
    if not row["rescued"]:
        same_order([base], [row])


def alignment(runs):
    for ref, clip, raw, lift, one in zip(*(runs[k] for k in runner.PLANS), strict=True):
        for row in (clip, raw, lift, one):
            check_preserved(ref, row)
        if (
            raw["rescued"] != clip["rescued"]
            or raw["rescued"] != lift["rescued"]
            or one["rescued"] != min(1, lift["rescued"])
            or one["probes"] != lift["probes"]
            or (one["picked"] and not lift["picked"])
        ):
            raise ValueError("Mismatched comparison budgets")
        if lift["rescued"] <= 1:
            same_order([lift], [one])


def check_trace(directory, trials, old):
    probe = json.loads((directory / "probe.json").read_text("utf8"))
    expected = [
        r["trial_id"] for r in old if r["source"] != "missing" and not r["selected"]
    ]
    ids = [r["trial_id"] for r in probe["rows"]]
    if (
        ids != expected
        or probe["source"] != digest(Path(__file__).with_name("end_probe.py"))
        or probe["manifest"] != digest(directory.parent / "r148/compare/manifest.json")
        or len(trials) < len(old)
    ):
        raise ValueError("Wrong diagnostic inputs")
    return probe["rows"]


def metrics(trials, labels, runs, inside=False):
    subsets = (
        {"inside", "cue", "weak"} if inside else set(LABELS) - {"inside", "cue", "weak"}
    )
    groups = {}
    for g in LABELS:
        if g not in subsets:
            continue
        ids = [
            i
            for i, label in enumerate(labels)
            if g in ("all", "inside") or label == g or (g == "new" and label != "old")
        ]
        xs = [trials[i] for i in ids]
        base = [runs["two"][i] for i in ids]
        groups[g] = {}
        for name, data in runs.items():
            rows = [data[i] for i in ids]
            result = stats(xs, base, rows)
            result.update(
                recovered=sum(h["picked"] for h in rows),
                triggered=sum(bool(h["rescued"]) for h in rows),
                extra=sum(h["rescued"] for h in rows),
                probed=sum(h["probes"] for h in rows),
                changes=sum(
                    a["first"] != b["first"] for a, b in zip(base, rows, strict=True)
                ),
            )
            if g in ("same", "different"):
                result.update(prior.pairs(xs, rows))
            groups[g][name] = result
    return groups


def verify(directory, history):
    data = runner.dataset()
    manifest = directory / "manifest.json"
    if runner.freeze(data) != json.loads(manifest.read_text("utf8")):
        raise ValueError("Inputs changed")
    stamp = digest(manifest)
    hashes = {}

    def read(k, mode):
        path = directory / f"{k}-{mode}.json"
        run = json.loads(path.read_text("utf8"))
        runner.validate(runner.inputs(data, mode), run, stamp, k, mode)
        hashes[path.name] = digest(path)
        return run["results"]

    trials = runner.inputs(data, "forward")
    middle = runner.inputs(data, "inside")
    labels = [
        g if g in runner.GROUPS else "old"
        for t, g in zip(data[1], data[2], strict=True)
        if not t.case.after
    ]
    inner_labels = [g for g in data[2] if g in ("cue", "weak")]
    runs = {k: read(k, "forward") for k in runner.PLANS}
    inside = {k: read(k, "inside") for k in runner.INSIDE}
    alignment(runs)
    old_trials, _, old_runs, _, old_report = prior.verify(
        history / "r148/compare", history
    )
    ref = old_runs["two"]
    old = [r for r, t in zip(ref, old_trials, strict=True) if not t.case.after]
    suffix = [r for r, t in zip(ref, old_trials, strict=True) if t.case.after]
    if old_trials != data[1][: len(old_trials)] or len(old) != labels.count("old"):
        raise ValueError("Unexpected historical rows")
    same_order(old, runs["two"][: len(old)])
    trace = check_trace(directory.parent, trials, old)
    old_ids = {r["trial_id"]: r for r in trace}
    recovered = {}
    for key, method in (
        ("clip", "clipped"),
        ("raw", "plain"),
        ("lift", "relative"),
        ("one", "relative"),
    ):
        selected = [r for r in runs[key][: len(old)] if r["picked"]]
        if any(r["trial_id"] not in old_ids for r in selected):
            raise ValueError("Unexpected recovered target")
        if key in ("clip", "raw"):
            for row in runs[key][: len(old)]:
                entry = old_ids.get(row["trial_id"])
                if entry and row["picked"] != (
                    entry["positions"][method] <= row["rescued"]
                ):
                    raise ValueError("Prior diagnostic prediction did not reproduce")
        recovered[key] = dict(
            Counter(
                "clipped" if old_ids[r["trial_id"]]["clipped"] else "other"
                for r in selected
            )
        )
    reverse = {k: read(k, "reverse") for k in ("two", "lift", "one")}
    for key, data2 in reverse.items():
        same_order(runs[key], data2)
        for a, b in zip(runs[key], data2, strict=True):
            if any(
                a[k] != b[k]
                for k in (
                    "original",
                    "added",
                    "state",
                    "rescued",
                    "probes",
                    "novel",
                    "picked",
                )
            ):
                raise ValueError("Trace depends on order")
    guard = read("lift", "guard")
    same_order(suffix + inside["two"], guard)
    controls = read("two", "controls")
    same_order(controls, read("lift", "controls"))
    prior_control = json.loads(
        (history / "r148/compare/two-controls.json").read_text("utf8")
    )["results"]
    same_order(prior_control, controls[: len(prior_control)])
    if any(r["state"] != "bypass" for r in controls):
        raise ValueError("Unexpected control intervention")
    report = {
        "manifest": stamp,
        "files": hashes,
        "previous": old_report["manifest"],
        "controls": len(controls),
        "guard": len(guard),
        "legacy": len(old),
        "groups": metrics(trials, labels, runs)
        | metrics(middle, inner_labels, inside, True),
        "reverse": metrics(trials, labels, reverse),
        "probe": dict(Counter("clipped" if r["clipped"] else "other" for r in trace)),
        "recovered": recovered,
    }
    groups = [(trials, labels, runs), (middle, inner_labels, inside)]
    rows = []
    for samples, categories, measured in groups:
        for i, (t, label) in enumerate(zip(samples, categories, strict=True)):
            c = t.case
            stage = prior.stage(old[i]) if label == "old" else ""
            rows.append(
                {
                    "id": c.group,
                    "group": label,
                    "key": c.key,
                    "left": c.before,
                    "target": c.target,
                    "right": c.after,
                    "prior": stage,
                    "hits": {
                        k: {
                            "rank": v[i]["rank"],
                            "words": v[i]["candidates"][:6],
                            "picked": v[i]["picked"],
                            "ms": round(v[i]["ms"], 2),
                        }
                        for k, v in measured.items()
                    },
                }
            )
    return report, rows


def export(report, rows, dest):
    payload = json.dumps(
        {"labels": LABELS, "names": NAMES, "groups": report["groups"], "rows": rows},
        ensure_ascii=False,
        separators=(",", ":"),
    ).replace("<", r"\u003c")
    template = Path(__file__).with_suffix(".html").read_text("utf8")
    if template.count("/*DATA*/") != 1:
        raise ValueError("Template missing data marker")
    dest.mkdir(parents=True, exist_ok=False)
    (dest / "index.html").write_text(
        template.replace("/*DATA*/", payload), encoding="utf8"
    )
    bench.save(dest / "summary.json", report)
    with (dest / "cases.csv").open("x", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            ["编号", "组别", "简拼", "前文", "目标", "后文", "旧题阶段"]
            + [
                name + field
                for name in NAMES.values()
                for field in ("首选", "名次", "前六", "追加命中", "毫秒")
            ]
        )
        for row in rows:
            out = [
                row["id"],
                LABELS[row["group"]],
                row["key"],
                row["left"],
                row["target"],
                row["right"],
                row["prior"],
            ]
            for k in NAMES:
                if k not in row["hits"]:
                    out.extend([""] * 5)
                    continue
                hit = row["hits"][k]
                out.extend(
                    [
                        hit["words"][0] if hit["words"] else "",
                        hit["rank"],
                        "、".join(hit["words"]),
                        int(hit["picked"]),
                        hit["ms"],
                    ]
                )
            writer.writerow(out)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for key in ("directory", "history", "dest"):
        p.add_argument(key, type=Path)
    a = p.parse_args()
    report, rows = verify(a.directory, a.history)
    export(report, rows, a.dest)
    print(
        len(rows),
        "rows",
        report["guard"],
        "right controls",
        report["controls"],
        "other controls",
    )
