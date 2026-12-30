"""Check r155 baselines, r156 alternate searches and every stop decision."""

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

from lab import checkpoint_report as old
from lab import scene_bench as bench
from lab import scout_report as prior
from lab import stride_gate as gate
from lab import stride_loss as loss
from lab import stride_sample as timing
from lab import stride_six as six
from lab import stride_trace as trace
from lab.initial_bench import digest
from lab.long_bench import target
from lab.scene_set import ROOT

runner = gate.runner
replay = gate.replay
worker = gate.worker
NAMES = {
    "review": "只补原 8 个",
    "extra": "上轮另加 4 个",
    "reach": "多看开头",
    "lean": "多看开头，限常用字",
    "auto": "按需加 4 个",
}
FULL = ("reach", "lean", "auto")
FOCUS = ("发给谁的", "功能说明", "修过了", "带一杯", "发布区")
CAUSE = {
    "branch": "第二个字排在第 5 名之后",
    "width": "两字开头排在第 48 名之后",
    "missing": "缺少独立读音",
}


def matched(a, b):
    old.match_replay(a, b)
    if any(x.get("decision") != y.get("decision") for x, y in zip(a, b, strict=True)):
        raise ValueError("Replay evidence changed")


def align(runs, rule):
    for a, b, c, d, e in zip(*(runs[k] for k in NAMES), strict=True):
        for name, r in (("extra", b), ("reach", c), ("lean", d), ("auto", e)):
            if a["trial_id"] != r["trial_id"] or old.prior.route(
                "review", a
            ) != old.prior.route(name, r):
                raise ValueError("Changed route or input")
            if not a["reason"].startswith("run/"):
                matched([a], [r])
                continue
            before = list(a["best"].items())
            now = list(r["best"].items())
            if (
                now[: len(before)] != before
                or len(now) > len(before) + worker.scout.SLOTS
            ):
                raise ValueError("Initial proposals displaced")
        if a["reason"].startswith("run/"):
            if (
                c["decision"] != d["decision"]
                or c["decision"]["signal"] != e["decision"]["signal"]
            ):
                raise ValueError("Inconsistent pre-search evidence")
            stop = rule(c["decision"]["signal"])
            if stop != e["decision"]["skip"]:
                raise ValueError("Gate mismatch")
            old.match_replay([a if stop else b], [e])


def subsets(ts, labels, runs, second):
    split = len(ts) - runner.NEW
    fresh = list(range(split, len(ts)))
    ids = {
        "all": list(range(len(ts))),
        "old": list(range(split)),
        "fresh": fresh,
        "three": fresh[:192],
        "four": fresh[192:],
        "pairs": list(range(347, 475)),
        "watch": [i for i, t in enumerate(ts) if t.case.target in FOCUS],
        "second": [i for i, r in enumerate(runs["review"]) if r["trial_id"] in second],
        "stop": [
            i for i, r in enumerate(runs["auto"]) if r.get("decision", {}).get("skip")
        ],
        "active": [
            i
            for i, r in enumerate(runs["auto"])
            if "decision" in r and not r["decision"]["skip"]
        ],
    }
    for g in runner.GROUPS:
        ids[g] = [
            i
            for i, label in zip(fresh, labels[-runner.NEW :], strict=True)
            if label == g
        ]
    if (
        split != 1307
        or len(ids["second"]) != 96
        or len(ids["watch"]) != 5
        or not all(ids.values())
    ):
        raise ValueError("Unexpected group size")
    return ids


def verify(directory, history, choice):
    data = runner.dataset()
    version = runner.verify_inputs(directory, data)
    path = directory / "gate.json"
    frozen = gate.calibrate(directory, history, data)
    if choice not in NAMES or json.loads(path.read_text("utf8")) != frozen:
        raise ValueError("Stop policy changed")
    rule = gate.rule(frozen)
    policy = digest(path)
    previous = history / "r155/compare"
    audit, _ = prior.verify(previous, history, "extra")
    files = {"gate.json": policy, "policy.json": frozen["policy"]}
    ts = runner.inputs(data, "forward")

    def original(name):
        f = previous / name
        if digest(f) != audit["files"][name]:
            raise ValueError("r155 run changed")
        return json.loads(f.read_text("utf8"))["results"]

    def read(plan, mode):
        f = directory / f"{plan}-{mode}.json"
        record = json.loads(f.read_text("utf8"))
        if mode == "sample":
            timing.verify(ts, record, plan, policy, rule)
        elif plan in runner.PLANS:
            runner.validate(runner.inputs(data, mode), record, version, plan, mode)
        elif plan == "auto":
            replay.validate(runner.inputs(data, mode), record, policy, plan, mode, rule)
        else:
            replay.validate(
                runner.inputs(data, mode), record, frozen["policy"], plan, mode
            )
        files[f.name] = digest(f)
        return record["results"]

    runs = {
        "review": json.loads(
            (history / "r154/compare/review-forward.json").read_text("utf8")
        )["results"]
        + original("review-fresh.json")
        + read("review", "fresh"),
        "extra": original("extra-forward.json") + read("extra", "fresh"),
    }
    for plan in (*worker.PLANS, "auto"):
        runs[plan] = read(plan, "forward")
    align(runs, rule)
    second = trace.verify(directory, history)
    files["second.json"] = digest(directory / "second.json")
    ids = subsets(ts, data[2], runs, second)
    checks = {}
    for plan in worker.PLANS:
        checks[plan] = loss.verify(
            directory, history, plan, second, runs["extra"], runs[plan]
        )
        files[f"{plan}-loss.json"] = digest(directory / f"{plan}-loss.json")
    subset = six.selected(ts, runs["extra"], runs["reach"], second)
    pilot = six.validate(
        directory, subset, json.loads((directory / "six.json").read_text("utf8"))
    )
    files["six.json"] = digest(directory / "six.json")
    ids["pilot"] = [i for i, r in enumerate(runs["extra"]) if r["trial_id"] in pilot]
    controls = {
        r["trial_id"]: r
        for r in original("extra-live.json") + read("review", "controls")
    }
    reverse, live, samples = {}, {}, {}
    for plan in FULL:
        backward = read(plan, "reverse")
        matched(runs[plan], backward)
        reverse[plan] = bench.summary(backward)
        rows = read(plan, "live")
        stream = list(zip(runner.inputs(data, "live"), rows, strict=True))
        other = [r for t, r in stream if not target(t)]
        if len(rows) - len(ts) != len(other) or any(
            r["reason"] != "bypass" for r in other
        ):
            raise ValueError("Control affected")
        matched([controls[r["trial_id"]] for r in other], other)
        matched(runs[plan], [r for t, r in stream if target(t)])
        live[plan] = {**bench.summary(rows), "untouched": len(other)}
    for plan in timing.PLANS:
        rows = read(plan, "sample")
        matched(runs["extra" if plan == "memo" else plan][timing.SAMPLE], rows)
        samples[plan] = bench.summary(rows)
    summary = {
        "manifest": version,
        "files": files,
        "previous": audit["manifest"],
        "selected": choice,
        "reverse": reverse,
        "live": live,
        "sample": samples,
        "choice": frozen["choice"],
        "grid": frozen["grid"],
        "second": dict(Counter(d["cause"] for d in second.values())),
        "diagnosis": {
            k: dict(Counter(entries[j]["stage"] for j in second))
            for k, entries in checks.items()
        },
        "pilot": {
            "baseline": bench.summary([r for _, r in subset]),
            "six": bench.summary(list(pilot.values())),
        },
        "groups": {g: old.metrics(ts, runs, ix, g == "pairs") for g, ix in ids.items()},
        "stops": {
            g: sum(bool(runs["auto"][i].get("decision", {}).get("skip")) for i in ix)
            for g, ix in ids.items()
        },
    }
    source = {
        s.split()[1]: s.split()[-1]
        for f in (
            "spoken_fresh",
            "select_fresh",
            "checkpoint_fresh",
            "scout_fresh",
            "stride_fresh",
        )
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
            item["before"] = replay.baseline.earlier(r)
            item["was"] = bench.rank_labels(t, item["before"])[0]
            hits[name] = item
        note = ""
        if key in second:
            s = second[key]
            if s["cause"] == "width":
                note = f"上轮「{c.target[:2]}」在两字开头里排第 {s['pair']}，只留前 48 个。"
            elif s["cause"] == "branch":
                note = f"上轮在「{c.target[0]}」后面，「{c.target[1]}」排第 {s['second']}，只试前 5 个。"
            else:
                note = "旧字音表里缺少独立读音。"
        for plan, info in checks.items():
            if key in info:
                item = info[key]
                hits[plan]["info"] = loss.LABELS[item["stage"]]
                if item["place"]:
                    hits[plan]["info"] += f" · 补词排第 {item['place']} 位"
        if key in pilot:
            hits["reach"]["six"] = pilot[key]["rank"]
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
                "stage": second.get(key, {}).get("cause", ""),
                "decision": runs["auto"][i].get("decision"),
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
            "stops": report["stops"],
            "choice": report["choice"],
            "stages": CAUSE,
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
                "第二字诊断",
                "放宽开头诊断",
                "限常用字诊断",
                "定向加到六个位置后名次",
                "原候选最高分",
                "每字领先",
                "按需逐字检索",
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
            decision = row["decision"]
            line.append(CAUSE.get(row["stage"], ""))
            line.extend(row["hits"][p].get("info", "") for p in worker.PLANS)
            line.append(row["hits"]["reach"].get("six", ""))
            line.extend((decision or {}).get("signal") or ("", ""))
            line.append(
                "不适用" if decision is None else "跳过" if decision["skip"] else "执行"
            )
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
    parser.add_argument("choice", choices=tuple(NAMES))
    parser.add_argument("output", type=Path)
    a = parser.parse_args()
    summary, rows = verify(a.directory, a.history, a.choice)
    export(summary, rows, a.output)
    print("PASS", summary["live"], summary["reverse"])
