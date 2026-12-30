"""Matched before/after comparisons with independent validation of the r154 policy."""

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

from lab import checkpoint_misses as misses
from lab import checkpoint_report as old
from lab import scene_bench as bench
from lab import scout_bench as runner
from lab import scout_misses as diagnosis
from lab import scout_replay as followup
from lab import scout_sample as timing
from lab import scout_worker as worker
from lab.initial_bench import digest
from lab.long_bench import target
from lab.scene_set import ROOT
from lab.select_worker import TAGS

NAMES = {
    "strict": "按需 0.85",
    "review": "按需＋复核",
    "swap": "保留 4 个，竞争余位",
    "extra": "原 8 个，另加 4 个",
}
WATCH = ("有点偏咸", "添个小点")


def align(runs):
    for strict, base, swap, extra in zip(*(runs[p] for p in NAMES), strict=True):
        old.replay([strict], [old.before(base)])
        for name, r in (("extra", extra), ("swap", swap)):
            if base["trial_id"] != r["trial_id"] or old.prior.route(
                "review", base
            ) != old.prior.route(name, r):
                raise ValueError("Unmatched route")
            if not base["reason"].startswith("run/"):
                old.match_replay([base], [r])
                continue
            main = [(w, v) for w, v in base["best"].items() if v not in TAGS]
            if [(w, v) for w, v in r["best"].items() if v not in TAGS] != main:
                raise ValueError("Changed initial shortlist")
            a = [(w, v) for w, v in base["best"].items() if v in TAGS]
            b = [(w, v) for w, v in r["best"].items() if v in TAGS]
            if name == "extra":
                if b[: len(a)] != a or len(b) > len(a) + worker.SLOTS:
                    raise ValueError("Original proposals displaced")
            else:
                keep = min(len(a), worker.tails.LIMIT - worker.SLOTS)
                if (
                    b[:keep] != a[:keep]
                    or len(b) > worker.tails.LIMIT
                    or len(b) < len(a)
                ):
                    raise ValueError("Protected slots changed")
                survivors = [p for p in a if p[0] in r["best"]]
                if b[: len(survivors)] != survivors:
                    raise ValueError("Reordered original proposals")
                # The larger pool takes the same new proposals first.
                added = [p for p in b if p[0] not in base["best"]]
                expanded = [
                    p for p in extra["best"].items() if p[0] not in base["best"]
                ]
                if added[: worker.SLOTS] != expanded[: min(worker.SLOTS, len(added))]:
                    raise ValueError("Inconsistent selection")


def subsets(ts, labels, runs, stages):
    n = len(ts)
    split = n - runner.NEW
    fresh = list(range(split, n))
    ids = {
        "all": list(range(n)),
        "fresh": fresh,
        "old": list(range(split)),
        "three": fresh[:160],
        "four": fresh[160:],
        "pairs": list(range(347, 475)),
        "watch": [i for i, t in enumerate(ts) if t.case.target in WATCH],
        "skipped": [
            i for i, x in enumerate(runs["review"]) if x["reason"].startswith("skip/")
        ],
        "heads": [
            i
            for i, x in enumerate(runs["review"])
            if stages.get(x["trial_id"], {}).get("review") in ("absent", "head")
        ],
        "tails": [
            i
            for i, x in enumerate(runs["review"])
            if stages.get(x["trial_id"], {}).get("review") == "suffix"
        ],
    }
    for g in runner.GROUPS:
        ids[g] = [
            i
            for i, label in zip(fresh, labels[-runner.NEW :], strict=True)
            if label == g
        ]
    if split != 987 or len(ids["watch"]) != len(WATCH) or not all(ids.values()):
        raise ValueError("Unexpected sample split")
    return ids


def verify(directory, history, choice):
    data = runner.dataset()
    version = runner.verify_inputs(directory, data)
    path = directory / "policy.json"
    if choice not in worker.PLANS or json.loads(
        path.read_text("utf8")
    ) != followup.stamp(directory, data):
        raise ValueError("Changed proposal worker")
    policy = digest(path)
    files = {}
    previous = history / "r154/compare"
    audit, _ = old.verify(previous, history, "review")

    def original(name):
        f = previous / name
        if audit["files"][name] != digest(f):
            raise ValueError("Previous replay changed")
        return json.loads(f.read_text("utf8"))["results"]

    ts = runner.inputs(data, "forward")

    def read(plan, mode):
        f = directory / f"{plan}-{mode}.json"
        record = json.loads(f.read_text("utf8"))
        if mode == "sample":
            timing.verify(directory, ts, record, plan)
        elif plan in worker.PLANS:
            followup.validate(runner.inputs(data, mode), record, policy, plan, mode)
        else:
            runner.validate(runner.inputs(data, mode), record, version, plan, mode)
        files[f.name] = digest(f)
        return record["results"]

    old_strict = old.probe.joined(previous, history, "strict")
    old.replay(
        old_strict,
        [
            r
            for r, t in zip(
                original("strict-live.json"),
                runner.prior.inputs(runner.prior.dataset(), "live"),
                strict=True,
            )
            if target(t)
        ],
    )
    runs = {
        "strict": old_strict + read("strict", "fresh"),
        "review": original("review-forward.json") + read("review", "fresh"),
    }
    for plan in worker.PLANS:
        runs[plan] = read(plan, "forward")
    align(runs)
    stages = diagnosis.verify(directory, history, runs["review"], runs["extra"])
    files["misses.json"] = digest(directory / "misses.json")
    ids = subsets(ts, data[2], runs, stages)
    controls = {
        r["trial_id"]: r
        for r in original("review-live.json") + read("review", "controls")
    }
    reverse, live, samples = {}, {}, {}
    for plan in worker.PLANS:
        backward = read(plan, "reverse")
        old.match_replay(runs[plan], backward)
        reverse[plan] = bench.summary(backward)
        rows = read(plan, "live")
        stream = list(zip(runner.inputs(data, "live"), rows, strict=True))
        unscoped = [r for t, r in stream if not target(t)]
        if len(rows) - len(ts) != len(unscoped) or any(
            r["reason"] != "bypass" for r in unscoped
        ):
            raise ValueError("Non-target intervention")
        old.match_replay([controls[r["trial_id"]] for r in unscoped], unscoped)
        old.match_replay(runs[plan], [r for t, r in stream if target(t)])
        live[plan] = {**bench.summary(rows), "untouched": len(unscoped)}
    for plan in timing.PLANS:
        sample = read(plan, "sample")
        old.match_replay(runs[plan][timing.SAMPLE], sample)
        samples[plan] = bench.summary(sample)
    report = {
        "manifest": version,
        "policy": policy,
        "previous": audit["manifest"],
        "files": files,
        "selected": choice,
        "sample": samples,
        "reverse": reverse,
        "live": live,
        "groups": {g: old.metrics(ts, runs, ix, g == "pairs") for g, ix in ids.items()},
        "misses": {
            plan: {
                name: dict(
                    Counter(
                        stages[runs[plan][i]["trial_id"]][plan]
                        for i in ix
                        if not runs[plan][i]["rank"]
                    )
                )
                for name, ix in ids.items()
            }
            for plan in ("review", "extra")
        },
    }
    source = {
        s.split()[1]: s.split()[-1]
        for f in ("spoken_fresh", "select_fresh", "checkpoint_fresh", "scout_fresh")
        for s in (ROOT / (f + ".txt")).read_text("utf8").splitlines()
    }
    records = []
    for i, t in enumerate(ts):
        c = t.case
        key = runs["review"][i]["trial_id"]
        hidden = source.get(c.group, "-")
        hits = {}
        for name in NAMES:
            r = runs[name][i]
            item = {k: r[k] for k in ("rank", "candidates", "best", "ms")}
            item["route"] = old.prior.route(name, r)
            item["new"] = [w for w in r["best"] if w not in runs["review"][i]["best"]]
            if name != "strict":
                item["before"] = followup.baseline.earlier(r)
                item["was"] = bench.rank_labels(t, item["before"])[0]
            hits[name] = item
        stage = stages.get(key, {})
        note = (
            "加 4 个位置时，逐字检索补到了目标词。"
            if c.target in hits["extra"]["new"]
            else ""
        )
        if c.target in hits["review"]["best"] and c.target not in hits["swap"]["best"]:
            note += "竞争余位时，目标词被挤出了补查名单。"
        records.append(
            {
                "id": c.group,
                "key": c.key,
                "left": c.before,
                "target": c.target,
                "hidden": "" if hidden == "-" else hidden,
                "sets": [name for name, ix in ids.items() if i in ix],
                "hits": hits,
                "note": note,
                "stage": stage.get("review", ""),
                "expanded": stage.get("extra", ""),
            }
        )
    return report, records


def export(report, rows, dest):
    page = Path(__file__).with_suffix(".html").read_text("utf8")
    if page.count("/*DATA*/") != 1:
        raise ValueError("Missing dataset marker")
    payload = json.dumps(
        {
            "groups": report["groups"],
            "selected": report["selected"],
            "misses": report["misses"],
            "stages": {"review": misses.LABELS, "extra": diagnosis.STAGES},
            "sample": report["sample"],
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
                "目标",
                "未交给模型的后文",
                "说明",
                "按需复核漏词阶段",
                "加四个位置后漏词阶段",
            ]
            + [
                name + s
                for name in NAMES.values()
                for s in ("名次", "前六", "补查", "复核前名次", "回放毫秒", "新增补词")
            ]
        )
        routes = {
            "run": "补查",
            "skip": "置信度高，跳过",
            "off": "不适用",
            "none": "不补词尾",
        }
        for row in rows:
            line = [row[k] for k in ("id", "left", "key", "target", "hidden", "note")]
            line.append(misses.LABELS.get(row["stage"], ""))
            line.append(diagnosis.STAGES.get(row["expanded"], ""))
            for name in NAMES:
                h = row["hits"][name]
                line.extend(
                    [
                        h["rank"],
                        " / ".join(h["candidates"][:6]),
                        routes[h["route"]],
                        h.get("was", ""),
                        h["ms"],
                        " / ".join(h["new"]),
                    ]
                )
            writer.writerow(line)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("history", type=Path)
    parser.add_argument("choice", choices=worker.PLANS)
    parser.add_argument("output", type=Path)
    a = parser.parse_args()
    summary, rows = verify(a.directory, a.history, a.choice)
    export(summary, rows, a.output)
    print("PASS", summary["live"], summary["reverse"])
