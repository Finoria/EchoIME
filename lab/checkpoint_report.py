"""Cross-check held-out inputs, diagnostics and two experimental workers."""

import argparse
import csv
import json
from collections import Counter
from pathlib import Path
from statistics import mean

from lab import checkpoint_bench as runner
from lab import checkpoint_misses as misses
from lab import checkpoint_probe as probe
from lab import checkpoint_replay as followup
from lab import checkpoint_worker as worker
from lab import scene_bench as bench
from lab import select_report as prior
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
    "strict": "按需 0.85",
    "compact": "上轮合批",
    "review": "按需＋复核",
    "guided": "新合批＋复核",
}


def before(r):
    return {**r, "candidates": followup.earlier(r)}


def match_replay(a, b):
    replay(a, b)
    same_order([before(x) for x in a], [before(y) for y in b])


def align(runs):
    for entries in zip(*(runs[k] for k in NAMES), strict=True):
        duel, tail, strict, compact, review, guided = entries
        ref = duel if strict["reason"].startswith("skip/") else tail
        replay([ref], [dict(strict, reason=strict["reason"].split("/")[-1])])
        replay([strict], [before(review)])
        for r in (tail, strict, compact, guided):
            if r["trial_id"] != duel["trial_id"] or [
                (w, tag) for w, tag in r["best"].items() if tag not in TAGS
            ] != list(duel["best"].items()):
                raise ValueError("Initial proposals changed")
        if prior.route("guided", guided) != prior.route("strict", strict):
            raise ValueError("Changed threshold decision")
        if not strict["reason"].startswith("run/"):
            match_replay([review], [guided])
        if duel["reason"] in ("bypass", "partial"):
            for r in entries[1:]:
                replay([duel], [r])


def subsets(ts, labels, runs):
    n = len(ts)
    old = n - runner.NEW
    if old != 731:
        raise ValueError("Unexpected previous set")
    fresh = list(range(old, n))
    ids = {
        "all": list(range(n)),
        "fresh": fresh,
        "old": list(range(old)),
        "three": fresh[:128],
        "four": fresh[128:],
        "pairs": list(range(347, 475)),
        "watch": [i for i, t in enumerate(ts) if t.case.target in probe.FOCUS],
        "skipped": [
            i for i, r in enumerate(runs["strict"]) if r["reason"].startswith("skip/")
        ],
        "lost": [
            i
            for i, (x, y) in enumerate(zip(runs["tail"], runs["compact"], strict=True))
            if 0 < x["rank"] <= 6 and not 0 < y["rank"] <= 6
        ],
    }
    for name in runner.GROUPS:
        ids[name] = [
            i
            for i, label in zip(fresh, labels[-runner.NEW :], strict=True)
            if label == name
        ]
    if len(ids["watch"]) != len(probe.FOCUS) or not all(ids.values()):
        raise ValueError("Missing diagnostic sample")
    return ids


def metrics(ts, runs, ids, paired=False):
    group = {}
    refs = [ts[i] for i in ids]
    samples = {k: [seq[i] for i in ids] for k, seq in runs.items()}
    for name, rows in samples.items():
        s = bench.summarize(list(zip(refs, rows, strict=True)))
        if paired:
            s.update(pairs(refs, rows))
        s["paths"] = dict(Counter(prior.route(name, r) for r in rows))
        s["extra"] = sum(tag in TAGS for r in rows for tag in r["best"].values())
        s["mean_ms"] = round(mean(r["ms"] for r in rows), 2)
        s["moved"] = {
            key: sum(a["rank"] != b["rank"] for a, b in zip(base, rows, strict=True))
            for key, base in samples.items()
        }
        s["diff"] = {
            key: {str(n): bench.changes(base, rows, n) for n in (1, 6, 18)}
            for key, base in samples.items()
        }
        s["lists"] = {
            key: sum(
                a["candidates"][:6] != b["candidates"][:6]
                for a, b in zip(base, rows, strict=True)
            )
            for key, base in samples.items()
        }
        if name in worker.PLANS:
            pre = [
                {"rank": bench.rank_labels(t, followup.earlier(r))[0]}
                for t, r in zip(refs, rows, strict=True)
            ]
            s["before"] = {
                str(n): sum(0 < r["rank"] <= n for r in pre) for n in (1, 6, 18)
            }
            s["review_delta"] = {
                str(n): bench.changes(pre, rows, n) for n in (1, 6, 18)
            }
        group[name] = s
    return group


def verify(directory, history, choice):
    data = runner.dataset()
    version = runner.verify_inputs(directory, data)
    path = directory / "policy.json"
    if json.loads(path.read_text("utf8")) != followup.stamp(directory, data):
        raise ValueError("Alternate implementation changed")
    policy = digest(path)
    files = {}
    old = history / "r153/compare"
    audit, _ = prior.verify(old, history, "gate")

    def original(name):
        f = old / name
        if audit["files"][name] != digest(f):
            raise ValueError("Previous round changed")
        return json.loads(f.read_text("utf8"))["results"]

    def read(plan, mode):
        f = directory / f"{plan}-{mode}.json"
        run = json.loads(f.read_text("utf8"))
        ts = runner.inputs(data, mode)
        if plan in worker.PLANS:
            followup.validate(ts, run, policy, plan, mode)
        else:
            runner.validate(ts, run, version, plan, mode)
        files[f.name] = digest(f)
        return run["results"]

    ts = runner.inputs(data, "forward")
    runs = {p: original(p + "-forward.json") + read(p, "fresh") for p in runner.PLANS}
    for p in worker.PLANS:
        runs[p] = read(p, "forward")
    align(runs)
    ids = subsets(ts, data[2], runs)
    details = probe.verify(directory, version, ts, runs)
    stages = misses.verify(directory, runs["review"])
    files["misses.json"] = digest(directory / "misses.json")
    for name in ("trace-compact.json", "trace-tail.json"):
        files[name] = digest(directory / name)
    reverse = {}
    for plan in worker.PLANS:
        backward = read(plan, "reverse")
        match_replay(runs[plan], backward)
        reverse[plan] = bench.summary(backward)
    expected = {
        r["trial_id"]: r for r in original("gate-live.json") + read("duel", "controls")
    }
    live = {}
    for plan in ("strict", *worker.PLANS):
        rows = read(plan, "live")
        stream = list(zip(runner.inputs(data, "live"), rows, strict=True))
        other = [r for t, r in stream if not target(t)]
        if len(rows) - len(ts) != len(other) or any(
            r["reason"] != "bypass" for r in other
        ):
            raise ValueError("Unscoped control affected")
        same_order([expected[r["trial_id"]] for r in other], other)
        match_replay(runs[plan], [r for t, r in stream if target(t)])
        live[plan] = {**bench.summary(rows), "untouched": len(other)}
    summary = {
        "manifest": version,
        "policy": policy,
        "files": files,
        "previous": audit["manifest"],
        "selected": choice,
        "controls": len(data[3]),
        "groups": {g: metrics(ts, runs, ix, g == "pairs") for g, ix in ids.items()},
        "reverse": reverse,
        "live": live,
        "traces": dict(Counter(item["compact"]["stage"] for item in details.values())),
        "misses": {
            name: dict(
                Counter(
                    stages[runs["review"][i]["trial_id"]]
                    for i in ix
                    if runs["review"][i]["trial_id"] in stages
                )
            )
            for name, ix in ids.items()
        },
    }
    source = {
        s.split()[1]: s.split()[-1]
        for f in ("spoken_fresh", "select_fresh", "checkpoint_fresh")
        for s in (ROOT / (f + ".txt")).read_text("utf8").splitlines()
    }
    records = []
    for i, t in enumerate(ts):
        c = t.case
        key = runs["tail"][i]["trial_id"]
        hidden = source.get(c.group, "-")
        sets = [name for name, ix in ids.items() if i in ix]
        hits = {}
        for name in NAMES:
            r = runs[name][i]
            item = {k: r[k] for k in ("rank", "candidates", "best", "ms")}
            item["route"] = prior.route(name, r)
            if name in worker.PLANS:
                item["before"] = followup.earlier(r)
                item["was"] = bench.rank_labels(t, item["before"])[0]
            hits[name] = item
        diagnostic = details.get(key)
        note = ""
        if diagnostic:
            e = diagnostic["compact"]
            if e["stage"] == "prefix":
                note = f"上轮合批时，词尾首字「{c.target[-2]}」排第 {e['initial_rank']}，第二步未计算这个组合。"
            elif e["stage"] == "budget":
                note = "上轮已经拼出目标词，但没有进入最后追加的 8 个位置。"
            elif c.target in probe.FOCUS:
                a = diagnostic["tail"]
                note = f"逐个补查后排在第 {a['rank']} 位。"
                if a["rank"] > 18:
                    note += f"本题有 {a['floor']} 项低分被截到同一分数下限。"
                elif a["rank"] > 1:
                    k = 1 if a["rank"] <= 6 else 6
                    note += (
                        f"与第 {k} 位相差 {a['edges'][str(k)] - a['score']:.3f} 分。"
                    )
        records.append(
            {
                "id": c.group,
                "key": c.key,
                "left": c.before,
                "target": c.target,
                "hidden": "" if hidden == "-" else hidden,
                "sets": sets,
                "hits": hits,
                "note": note,
                "stage": stages.get(key, ""),
            }
        )
    return summary, records


def export(report, rows, dest):
    page = Path(__file__).with_suffix(".html").read_text("utf8")
    if page.count("/*DATA*/") != 1:
        raise ValueError("Missing dataset marker")
    payload = json.dumps(
        {
            "groups": report["groups"],
            "selected": report["selected"],
            "misses": report["misses"],
            "stages": misses.LABELS,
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
            ]
            + [
                name + s
                for name in NAMES.values()
                for s in ("名次", "前六", "补查", "复核前名次", "毫秒")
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
            for name in NAMES:
                h = row["hits"][name]
                line.extend(
                    [
                        h["rank"],
                        " / ".join(h["candidates"][:6]),
                        routes[h["route"]],
                        h.get("was", ""),
                        h["ms"],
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
