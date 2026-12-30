"""Verify the r151 counterfactual pairs and interleaved guard coverage."""

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

from lab import long_report as prior
from lab import phrase_bench as runner
from lab import phrase_probe as probe
from lab import phrase_vote as vote
from lab import scene_bench as bench
from lab.initial_bench import digest
from lab.initial_report import same_order
from lab.pair_report import pairs

NAMES = {
    "base": "原候选",
    "wide": "上轮各自留位",
    "length": "按字数分开",
    "lead": "原词领先时跳过",
    "agree": "同批复评",
    "both": "跳过并复评",
    "vote": "双模型保护首位",
}
WATCH = ("钥匙串", "候车室", "金丝猴", "心跳包")
PAIR_GROUPS = ("new", "pair3", "pair4", "listed", "authored")


def check_order(a, b):
    remain = [w for w in b["candidates"] if w not in b["best"]]
    if (
        len(b["candidates"]) < len(a["candidates"])
        or a["candidates"][: len(remain)] != remain
        or not set(a["candidates"]).isdisjoint(b["best"])
    ):
        raise ValueError("Original candidate changed")


def replay(a, b):
    same_order(a, b)
    for x, y in zip(a, b, strict=True):
        if (
            x["reason"] != y["reason"]
            or x["offered"] != y["offered"]
            or list(x["best"].items()) != list(y["best"].items())
        ):
            raise ValueError("Unexpected routing change")


def alignment(trials, runs):
    for i, t in enumerate(trials):
        a, w, l, s, f, b = (runs[k][i] for k in runner.PLANS)
        for r in (w, l, s, f, b):
            check_order(a, r)
        v = runs["vote"][i]
        check_order(a, v)
        if v["reason"] == "partial":
            replay([s], [v])
        else:
            if list(v["best"].items()) != list(l["best"].items()):
                raise ValueError("Agreement must retain every supplemental word")
            if v["reason"] == "keep":
                first = a["first"]
                if (
                    first not in l["candidates"]
                    or first == l["first"]
                    or v["candidates"]
                    != [first] + [w for w in l["candidates"] if w != first]
                ):
                    raise ValueError("Protection must only restore the original winner")
            else:
                same_order([l], [v])
        if len(t.case.key) == 4:
            for r in (s, f, b):
                replay([l], [r])
            continue
        if f["offered"] != len(l["best"]) or list(f["best"].items()) != [
            (key, tag) for key, tag in l["best"].items() if key in f["best"]
        ]:
            raise ValueError("Filtered proposal not in original batch")
        if s["reason"] in ("lead", "partial"):
            replay([s], [b])
            same_order([a], [s])
        else:
            replay([l], [s])
            replay([f], [b])


def groups(trials):
    n = len(trials)
    start = n - runner.NEW
    return {
        "all": list(range(n)),
        "new": list(range(start, n)),
        "pair3": list(range(start, start + 64)),
        "pair4": list(range(start + 64, n)),
        "listed": [i for i in range(start, n) if (i - start) % 64 < 48],
        "authored": [i for i in range(start, n) if (i - start) % 64 >= 48],
        "old": list(range(start)),
        "three": [i for i, t in enumerate(trials) if len(t.case.key) == 3],
        "four": [i for i, t in enumerate(trials) if len(t.case.key) == 4],
        "watch": [i for i, t in enumerate(trials) if t.case.target in WATCH],
    }


def metrics(trials, runs, ids, paired):
    out = {}
    xs = [trials[i] for i in ids]
    for k, records in runs.items():
        rows = [records[i] for i in ids]
        v = bench.summarize(list(zip(xs, rows, strict=True)))
        if paired:
            v.update(pairs(xs, rows))
        for ref in ("base", "wide"):
            base = [runs[ref][i] for i in ids]
            for n in (1, 6, 18):
                v[f"{ref}_gain{n}"], v[f"{ref}_loss{n}"] = bench.changes(base, rows, n)
            v[ref + "_off"] = sum(
                a["first"] != r["first"] and r["rank"] != 1
                for a, r in zip(base, rows, strict=True)
            )
        v["reasons"] = dict(Counter(r["reason"] for r in rows))
        v["extra"] = sum(len(r["best"]) for r in rows)
        v["filtered"] = sum(r["offered"] - len(r["best"]) for r in rows)
        out[k] = v
    return out


def verify(directory, history):
    stamp = directory / "manifest.json"
    data = runner.dataset()
    if runner.freeze(data) != json.loads(stamp.read_text("utf8")):
        raise ValueError("Frozen inputs changed")
    version = digest(stamp)
    selected = "vote"
    vote_file = directory / "vote.json"
    if vote.stamp(directory, data) != json.loads(vote_file.read_text("utf8")):
        raise ValueError("Changed second-round inputs")
    files = {vote_file.name: digest(vote_file)}

    def read(k, mode):
        path = directory / f"{k}-{mode}.json"
        run = json.loads(path.read_text("utf8"))
        if k == "vote":
            vote.validate(runner.inputs(data, mode), run, digest(vote_file), mode)
        else:
            runner.validate(runner.inputs(data, mode), run, version, k, mode)
        files[path.name] = digest(path)
        return run["results"]

    ts = runner.inputs(data, "forward")
    runs = {k: read(k, "forward") for k in NAMES}
    alignment(ts, runs)
    ids = groups(ts)
    stages = probe.verify(directory, runs["length"][-runner.NEW :])
    files["probe.json"] = digest(directory / "probe.json")
    previous = history / "r150/compare"
    audit, _ = prior.verify(previous, history)

    def reference(name):
        path = previous / name
        if digest(path) != audit["files"][name]:
            raise ValueError("Earlier comparison changed")
        return json.loads(path.read_text("utf8"))["results"]

    end = len(ids["old"])
    same_order(reference("base-forward.json"), runs["base"][:end])
    same_order(reference("slots/wide-forward.json"), runs["wide"][:end])
    short = reference("slots/split-forward.json")
    long = reference("guard-forward.json")
    expected = [
        s if len(t.case.key) == 3 else l
        for t, s, l in zip(ts[:end], short, long, strict=True)
    ]
    same_order(expected, runs["length"][:end])
    if len(ids["watch"]) != len(WATCH):
        raise ValueError("Expected watched regressions")
    reverse = {k: read(k, "reverse") for k in ("base", "wide", selected)}
    for k, measured in reverse.items():
        replay(runs[k], measured)
    controls = read("base", "controls")
    previous_live = reference("guard-live.json")
    lookup = {r["trial_id"]: r for r in previous_live + controls}
    live = read(selected, "live")
    live_inputs = runner.inputs(data, "live")
    outside = [
        r for t, r in zip(live_inputs, live, strict=True) if not runner.old.target(t)
    ]
    same_order([lookup[r["trial_id"]] for r in outside], outside)
    if any(r["reason"] != "bypass" for r in outside):
        raise ValueError("Unexpected changes on control route")
    replay(
        runs[selected],
        [r for t, r in zip(live_inputs, live, strict=True) if runner.old.target(t)],
    )
    report = {
        "version": version,
        "prior": audit["manifest"],
        "files": files,
        "selected": selected,
        "stages": dict(Counter(stages)),
        "missing_stages": dict(
            Counter(
                stage
                for stage, hit in zip(
                    stages, runs["length"][-runner.NEW :], strict=True
                )
                if not hit["rank"]
            )
        ),
        "live": len(live),
        "untouched": len(outside),
        "controls": len(data[3]),
        "groups": {
            g: metrics(ts, runs, idx, g in PAIR_GROUPS) for g, idx in ids.items()
        },
        "reverse": metrics(ts, reverse, ids["all"], False),
    }
    rows = []
    for i, t in enumerate(ts):
        c = t.case
        rows.append(
            {
                "id": c.group,
                "left": c.before,
                "key": c.key,
                "target": c.target,
                "stage": probe.STAGES[stages[i - end]] if i >= end else "",
                "other": ts[end + ((i - end) ^ 1)].case.group if i >= end else "",
                "sets": [g for g, idx in ids.items() if i in idx],
                "hits": {
                    k: {
                        f: lst[i][f]
                        for f in (
                            "ms",
                            "rank",
                            "candidates",
                            "reason",
                            "offered",
                            "best",
                        )
                    }
                    for k, lst in runs.items()
                },
            }
        )
    return report, rows


def export(report, rows, dest):
    payload = json.dumps(
        {
            "groups": report["groups"],
            "selected": report["selected"],
            "names": NAMES,
            "rows": rows,
        },
        ensure_ascii=False,
        separators=(",", ":"),
    ).replace("<", r"\u003c")
    html = Path(__file__).with_suffix(".html").read_text("utf8")
    if html.count("/*DATA*/") != 1:
        raise ValueError("Missing template slot")
    dest.mkdir(parents=True, exist_ok=False)
    bench.save(dest / "summary.json", report)
    (dest / "index.html").write_text(html.replace("/*DATA*/", payload), encoding="utf8")
    with (dest / "cases.csv").open("x", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            ["题号", "对应题", "前文", "简拼", "目标", "按字数分开时的目标来源"]
            + [
                name + suffix
                for name in NAMES.values()
                for suffix in ("名次", "首页", "处理方式", "新增候选", "耗时毫秒")
            ]
        )
        for r in rows:
            line = [r[f] for f in ("id", "other", "left", "key", "target", "stage")]
            for h in r["hits"].values():
                line.extend(
                    [
                        h["rank"],
                        " / ".join(h["candidates"][:6]),
                        h["reason"],
                        " / ".join(h["best"]),
                        round(h["ms"], 2),
                    ]
                )
            writer.writerow(line)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument("history", type=Path)
    p.add_argument("output", type=Path)
    args = p.parse_args()
    report, rows = verify(args.directory, args.history)
    export(report, rows, args.output)
    for g, variants in report["groups"].items():
        print(
            g,
            [
                (k, x["strict1"], x["strict6"], x.get("both1"))
                for k, x in variants.items()
            ],
        )
