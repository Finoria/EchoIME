"""Inspect verified initial spelling comparisons in a self-contained report."""

import argparse
import csv
import json
from pathlib import Path

from lab import initial_bench as runner
from lab import initial_protect as followup
from lab import scene_bench as bench
from lab.initial_pool import PLANS

MODELS = {**PLANS, followup.NAME: "保留原名单再补词"}
BATCH = {"r145": "上轮语境", "r146": "本轮新题", "older": "早期回归"}


def same_order(original, replay, *, controls=False):
    for left, right in zip(original, replay, strict=True):
        if controls and (left["active"] or right["active"]):
            raise ValueError("Unexpected control intervention")
        if (
            left["trial_id"] != right["trial_id"]
            or left["candidates"] != right["candidates"]
        ):
            raise ValueError("Candidate order changed during replay")


def verified(directory):
    data = runner.dataset()
    stamp = followup.check_reference(directory, data)
    path = directory / "followup.json"
    if json.loads(path.read_text("utf8")) != stamp:
        raise ValueError("Follow-up changed")
    version = runner.digest(path)
    _, trials, labels, controls, _ = data

    def read(name, check=False):
        suffix = "-controls.json" if check else ".json"
        run = json.loads((directory / (name + suffix)).read_text("utf8"))
        ref = version if name in (followup.NAME, "repeat") else stamp["reference"]
        key = "dual" if name == "repeat" else name
        runner.validate(controls if check else trials, run, ref, key)
        return run

    control = read("dual", True)["results"]
    for key in ("wide", followup.NAME):
        same_order(control, read(key, True)["results"], controls=True)
    runs = {key: read(key) for key in MODELS}
    second = read("repeat")
    same_order(runs["dual"]["results"], second["results"])
    for key, run in runs.items():
        for old, hit in zip(runs["dual"]["results"], run["results"], strict=True):
            if old["active"] != hit["active"]:
                raise ValueError("Inconsistent eligibility")
            if not old["active"]:
                same_order([old], [hit])
            if key == followup.NAME and old["passed"] and not hit["passed"]:
                raise ValueError("Lost original finalist")
            if hit["pool"] != old["pool"] + hit["added"]:
                raise ValueError("Non-additive candidate change")
    return trials, labels, runs, second, len(control)


def stats(trials, reference, results):
    values = bench.summarize(list(zip(trials, results, strict=True)))
    for k in (1, 6, 18):
        values[f"gains{k}"], values[f"losses{k}"] = bench.changes(reference, results, k)
    for key in ("available", "passed", "new_match", "active"):
        values[key] = sum(row[key] for row in results)
    values["changed_first"] = sum(
        a["first"] != b["first"] for a, b in zip(reference, results, strict=True)
    )
    return values


def summary(trials, labels, runs, second, n_controls):
    reference = runs["dual"]["results"]
    by_group = {}
    groups = {
        "all": list(range(len(trials))),
        **{key: [i for i, s in enumerate(labels) if s == key] for key in BATCH},
        "right": [i for i, t in enumerate(trials) if t.case.after],
        "left": [i for i, t in enumerate(trials) if not t.case.after],
        "long": [i for i, t in enumerate(trials) if len(t.case.target) >= 3],
        "short": [i for i, t in enumerate(trials) if len(t.case.target) == 2],
    }
    for group, ids in groups.items():
        by_group[group] = {
            k: stats(
                [trials[i] for i in ids],
                [reference[i] for i in ids],
                [run["results"][i] for i in ids],
            )
            for k, run in runs.items()
        }
    return {
        "groups": by_group,
        "resources": {k: run["usage"] for k, run in runs.items()},
        "controls_per_engine": n_controls,
        "repeat": dict(stats(trials, reference, second["results"]), **second["usage"]),
    }


def stage(hit):
    if hit["rank"]:
        return "第" + str(hit["rank"]) + "名"
    if not hit["available"]:
        return "查词未找到"
    return "未进前18" if hit["passed"] else "快筛未通过"


def page_rows(trials, labels, runs):
    rows = []
    for i, (t, label) in enumerate(zip(trials, labels, strict=True)):
        case = t.case
        scores = []
        for key in MODELS:
            hit = runs[key]["results"][i]
            scores.append(
                [hit["rank"], hit["candidates"][:6], stage(hit), hit["new_match"]]
            )
        rows.append([label, case.key, case.before, case.target, case.after, scores])
    return rows


def write_csv(dest, rows):
    with dest.open("x", encoding="utf-8-sig", newline="") as f:
        out = csv.writer(f)
        out.writerow(
            ["批次", "拼音", "前文", "目标", "后文"]
            + [
                name + col
                for name in MODELS.values()
                for col in ("首选", "目标名次或阶段", "补到目标", "前六")
            ]
        )
        for batch, key, before, target, after, items in rows:
            row = [BATCH[batch], key, before, target, after]
            for _, words, stage_name, found in items:
                row.extend(
                    [
                        words[0] if words else "",
                        stage_name,
                        int(found),
                        "、".join(words),
                    ]
                )
            out.writerow(row)


def page(rows, report, *, labels=BATCH, models=MODELS, view=None):
    payload = json.dumps(
        {
            "labels": labels,
            "plans": models,
            "view": view or {},
            "rows": rows,
            "stats": report["groups"],
            "memory": report["resources"],
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )
    html = Path(__file__).with_suffix(".html").read_text("utf8")
    if html.count("@DATA@") != 1:
        raise ValueError("Expected one data slot")
    return html.replace("@DATA@", payload.replace("<", r"\u003c"))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument("output", type=Path)
    args = p.parse_args()
    data = verified(args.directory)
    report = summary(*data)
    rows = page_rows(*data[:3])
    html = page(rows, report)
    args.output.mkdir(exist_ok=False, parents=True)
    bench.save(args.output / "summary.json", report)
    write_csv(args.output / "cases.csv", rows)
    (args.output / "index.html").write_text(html, encoding="utf8")
    print("PASS", len(rows), "initial spellings and", data[-1], "controls")
