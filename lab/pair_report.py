"""Verify, attribute and display the paired synthetic comparisons offline."""

import argparse
import csv
import json
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

from lab import pair_bench as runner
from lab import pair_joint as joint
from lab import scene_bench as bench
from lab import stable_report as prior
from lab.build_solo import DB
from lab.initial_bench import digest
from lab.initial_report import same_order
from lab.scene_trace import index_position

NAMES = {
    "two": "补 2 词",
    "fixed": "补 6 词",
    "more": "前文再选",
    "tail": "后文再选",
    "relax": "提高加分上限",
    "joint": "前文再选 + 提上限",
    "joint_tail": "后文再选 + 提上限",
}
LABELS = {
    "pairs": "上轮同键",
    "right": "只换后文",
    "left": "只换前文",
    "other": "其余旧题",
}
TRACE = (
    "original",
    "added",
    "state",
    "rescued",
    "probes",
    "source",
    "picked",
    "selected",
)


def stage(row):
    if row["source"] == "missing":
        return "查词未找到"
    if not row["selected"]:
        return "快筛未入选"
    if row["rank"] == 1:
        return "首选"
    if 2 <= row["rank"] <= 6:
        return "首页其余"
    return "精排未进首页"


def pairs(trials, rows):
    if len(trials) != len(rows) or len(rows) % 2:
        raise ValueError("Expected paired trials")
    n = len(rows) // 2
    hits = {"pairs": n, "both1": 0, "both6": 0, "switch": 0, "prefer": 0}

    def prefer(row, other):
        order = row["candidates"]
        return bool(row["rank"]) and (
            other not in order or row["rank"] <= order.index(other)
        )

    for i in range(0, len(rows), 2):
        a, b = trials[i].case, trials[i + 1].case
        if a.key != b.key or a.target == b.target:
            raise ValueError("Misaligned pairs")
        x, y = rows[i : i + 2]
        hits["switch"] += int(x["first"] != y["first"])
        hits["prefer"] += int(prefer(x, b.target) and prefer(y, a.target))
        for k in (1, 6):
            hits[f"both{k}"] += int(0 < x["rank"] <= k and 0 < y["rank"] <= k)
    return hits


def summarize(trials, base, rows, paired):
    out = prior.stats(trials, base, rows)
    if paired:
        out.update(pairs(trials, rows))
    out.update(
        stages=dict(Counter(map(stage, rows))),
        from_rescue=sum(r["picked"] for r in rows),
        rescue_queries=sum(bool(r["rescued"]) for r in rows),
        probed=sum(r["probes"] for r in rows),
    )
    return out


def stats(trials, labels, runs):
    sets = {g: [i for i, label in enumerate(labels) if label == g] for g in LABELS}
    sets["all"] = list(range(len(trials)))
    sets["end"] = [i for i, t in enumerate(trials) if not t.case.after]
    sets["inside"] = [i for i, t in enumerate(trials) if t.case.after]
    sets["new"] = sets["right"] + sets["left"]
    sets["old"] = [i for i, g in enumerate(labels) if g not in ("right", "left")]
    sets["acted"] = [i for i, r in enumerate(runs["tail"]) if r["rescued"]]
    table = {}
    for group, ids in sets.items():
        if not ids:
            raise ValueError("Unexpected empty section")
        table[group] = {
            k: summarize(
                [trials[i] for i in ids],
                [runs["two"][i] for i in ids],
                [results[i] for i in ids],
                group in (*runner.PAIRS, "new"),
            )
            for k, results in runs.items()
        }
    return table


def alignment(trials, runs):
    for i, t in enumerate(trials):
        base, fixed, more, tail, relax = [runs[k][i] for k in runner.PLANS]
        for name, single in joint.FOLLOW.items():
            x, y = runs[name][i], runs[single][i]
            if any(x[k] != y[k] for k in TRACE):
                raise ValueError("Joint comparison changed preselection")
            if not x["rescued"]:
                same_order([relax], [x])
            if not t.case.after or not x["added"]:
                same_order([y], [x])
            if base["added"] and x["rescued"]:
                common = set(relax["candidates"]) & set(x["candidates"])
                if [w for w in relax["candidates"] if w in common] != [
                    w for w in x["candidates"] if w in common
                ]:
                    raise ValueError("Joint rank changed existing candidates")
        if (
            len(
                {(r["original"], r["source"]) for r in (base, fixed, more, tail, relax)}
            )
            != 1
        ):
            raise ValueError("Candidate source changed")
        if base["added"] != min(2, fixed["added"]) or base["added"] != relax["added"]:
            raise ValueError("Unexpected supplement size")
        if base["selected"] != relax["selected"]:
            raise ValueError("Relaxed cap affected selection")
        if not t.case.after or not base["added"]:
            same_order([base], [relax])
        if fixed["added"] <= 2:
            same_order([base], [fixed])
        if (more["probes"], more["rescued"]) != (tail["probes"], tail["rescued"]):
            raise ValueError("Unequal probing budget")
        for row in (more, tail):
            if row["added"] != base["added"] + row["rescued"]:
                raise ValueError("Changed baseline additions")
            if row["selected"] != (base["selected"] or row["picked"]) or (
                base["selected"] and row["picked"]
            ):
                raise ValueError("Lost or duplicate finalist")
            if not row["rescued"]:
                same_order([base], [row])
            # The anchored median must preserve the order of all common words.
            common = set(base["candidates"]) & set(row["candidates"])
            if [w for w in base["candidates"] if w in common] != [
                w for w in row["candidates"] if w in common
            ]:
                raise ValueError("Common ordering changed")
            if (
                base["rank"] == 1
                and row["rank"] != 1
                and row["first"] in base["candidates"]
            ):
                raise ValueError("An old rival overtook the baseline winner")
        if not t.case.after:
            for key in ("more", "tail", "relax", *joint.FOLLOW):
                same_order([base], [runs[key][i]])


def check_masked(trials, base, blank):
    if len(base) != len(blank) or len(base) != len(trials) or len(base) % 2:
        raise ValueError("Masking alignment mismatch")
    for i, (t, b, h) in enumerate(zip(trials, base, blank, strict=True)):
        if not t.case.after or any(b[k] != h[k] for k in TRACE):
            raise ValueError("Unexpected change before final ranking")
        if i % 2 and h["candidates"] != blank[i - 1]["candidates"]:
            raise ValueError("Unequal predictions on identical input")
    return {
        "blank": summarize(trials, blank, blank, True),
        "actual": summarize(trials, blank, base, True),
    }


def positions(trials, labels, hits):
    # Read-only index diagnostics after scoring. Never add a target to the pool.
    from cassotis import BASE

    result = {}
    with (
        closing(
            sqlite3.connect(BASE.as_uri() + "?mode=ro&immutable=1", uri=True)
        ) as main,
        closing(
            sqlite3.connect(DB.as_uri() + "?mode=ro&immutable=1", uri=True)
        ) as side,
    ):
        for t, label, row in zip(trials, labels, hits, strict=True):
            if label in runner.PAIRS and row["source"] == "missing":
                c = t.case
                result[c.group] = [
                    index_position(db, c.key, c.target) for db in (main, side)
                ]
    return result


def verify(directory, previous):
    data = runner.dataset()
    path = directory / "manifest.json"
    if json.loads(path.read_text("utf8")) != runner.freeze(data):
        raise ValueError("Frozen comparison changed")
    stamp = digest(path)
    follow = directory / "followup.json"
    if joint.stamp(directory, data) != json.loads(follow.read_text("utf8")):
        raise ValueError("Follow-up changed")
    joint_version = digest(follow)
    _, trials, labels, controls, _ = data
    labels = [g if g in runner.PAIRS else "other" for g in labels]
    inputs = {}

    def read(plan, mode="forward"):
        path = directory / f"{plan}-{mode}.json"
        run = json.loads(path.read_text("utf8"))
        if plan in joint.FOLLOW:
            joint.validate(runner.inputs(data, mode), run, joint_version, plan, mode)
        else:
            runner.validate(runner.inputs(data, mode), run, stamp, plan, mode)
        inputs[path.name] = digest(path)
        return run["results"]

    runs = {name: read(name) for name in NAMES}
    alignment(trials, runs)
    old, _, prev, _ = prior.verified(previous / "r147/compare", previous / "r146")
    if trials[: len(old)] != old or len(old) != labels.index("right"):
        raise ValueError("History misaligned")
    for plan in ("two", "fixed"):
        same_order(prev[plan]["results"], runs[plan][: len(old)])
    repeat = {k: read(k, "reverse") for k in ("two", "tail", "relax", "joint")}
    for k, rows in repeat.items():
        same_order(runs[k], rows)
        for a, b in zip(runs[k], rows, strict=True):
            if any(a[key] != b[key] for key in TRACE):
                raise ValueError("Changed reverse trace")
    control = read("two", "controls")
    same_order(control, read("tail", "controls"))
    same_order(control, read("joint", "controls"))
    older_control = prior.load_run(
        previous / "r147/compare",
        digest(previous / "r147/compare/manifest.json"),
        "two",
        runner.stable.dataset()[3],
        controls=True,
    )["results"]
    same_order(older_control, control[: len(older_control)])
    ids = [i for i, g in enumerate(labels) if g == "right"]
    blank = read("two", "masked")
    mask = check_masked([trials[i] for i in ids], [runs["two"][i] for i in ids], blank)
    report = {
        "manifest": stamp,
        "followup": joint_version,
        "inputs": inputs,
        "controls": len(controls),
        "groups": stats(trials, labels, runs),
        "reverse": stats(trials, labels, repeat),
        "mask": mask,
        "absent": positions(trials, labels, runs["two"]),
        "comparison": {
            str(k): bench.changes(runs["more"], runs["tail"], k) for k in (1, 6, 18)
        },
    }
    return trials, labels, runs, dict(zip(ids, blank, strict=True)), report


def entry(r):
    return {
        "rank": r["rank"],
        "words": r["candidates"][:6],
        "stage": stage(r),
        "picked": r["picked"],
    }


def export(trials, labels, runs, masked, report, output):
    table = []
    for i, (t, g) in enumerate(zip(trials, labels, strict=True)):
        c = t.case
        row = {
            "label": g,
            "key": c.key,
            "left": c.before,
            "right": c.after,
            "target": c.target,
            "eq": t.equivalents,
            "alt": t.intents,
            "idx": report["absent"].get(c.group),
            "runs": {name: entry(data[i]) for name, data in runs.items()},
        }
        if i in masked:
            row["runs"]["blank"] = entry(masked[i])
        table.append(row)

    payload = json.dumps(
        {
            "names": NAMES,
            "labels": LABELS,
            "rows": table,
            "groups": report["groups"],
            "mask": report["mask"],
        },
        ensure_ascii=False,
        separators=(",", ":"),
    ).replace("<", r"\u003c")
    template = Path(__file__).with_suffix(".html").read_text("utf8")
    if template.count("/*DATA*/") != 1:
        raise ValueError("Missing data slot")
    output.mkdir(exist_ok=False, parents=True)
    (output / "index.html").write_text(
        template.replace("/*DATA*/", payload), encoding="utf8"
    )
    bench.save(output / "summary.json", report)
    with (output / "cases.csv").open("x", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "编号",
                "批次",
                "简拼",
                "前文",
                "目标",
                "后文",
                "近义词",
                "其他意图",
                "来源",
                "言泉索引位次",
                "独立索引位次",
                "去后文首选",
                "去后文名次",
            ]
            + [
                name + field
                for name in NAMES.values()
                for field in ("首选", "名次", "阶段", "前六", "毫秒", "再选命中")
            ]
        )
        for i, (t, row) in enumerate(zip(trials, table, strict=True)):
            c = t.case
            out = [
                c.group,
                LABELS[row["label"]],
                c.key,
                c.before,
                c.target,
                c.after,
                "、".join(t.equivalents),
                "、".join(t.intents),
                runs["two"][i]["source"],
                *(row["idx"] or ["", ""]),
                masked[i]["first"] if i in masked else "",
                masked[i]["rank"] if i in masked else "",
            ]
            for hits in runs.values():
                r = hits[i]
                out.extend(
                    [
                        r["first"],
                        r["rank"],
                        stage(r),
                        "、".join(r["candidates"][:6]),
                        round(r["ms"], 3),
                        int(r["picked"]),
                    ]
                )
            writer.writerow(out)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("directory", "previous", "output"):
        p.add_argument(name, type=Path)
    args = p.parse_args()
    data = verify(args.directory, args.previous)
    export(*data, args.output)
    print(
        "Verified",
        len(data[0]),
        "initial queries and",
        data[-1]["controls"],
        "controls",
    )
