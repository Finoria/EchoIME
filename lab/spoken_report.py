"""Verify r152 changes against the original workers and the live interleaved run."""

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

from lab import phrase_report as prior
from lab import scene_bench as bench
from lab import spoken_bench as runner
from lab import spoken_probe as probe
from lab.initial_bench import digest
from lab.initial_report import same_order
from lab.pair_report import pairs
from lab.scene_set import ROOT

NAMES = {
    "vote": "上轮保护",
    "duel": "仅复核首选",
    "pause": "复核 + 全部判停",
    "tail": "复核 + 补词尾",
    "mix": "复核 + 补词尾 + 判停",
}
TAGS = ("suffix", "chars")
WATCH = (
    "钥匙串",
    "候车室",
    "金丝猴",
    "心跳包",
    "刷卡吗",
    "灵活度",
    "拍个照",
    "交给律师",
)


def align(trials, runs):
    for i, t in enumerate(trials):
        vote, duel, pause, tail, mix = (runs[k][i] for k in runner.PLANS)
        old = list(vote["best"].items())
        for row in (duel, pause, tail, mix):
            keep = [(w, tag) for w, tag in row["best"].items() if tag not in TAGS]
            if old != keep:
                raise ValueError(f"Old additions changed at {t.case.group}")
            if vote["reason"] in ("bypass", "partial"):
                prior.replay([vote], [row])
        if list(tail["best"].items()) != list(mix["best"].items()):
            raise ValueError("Boundary experiment changed inputs")
        if duel["reason"] == "release":
            if vote["reason"] != "keep" or vote["first"] not in duel["candidates"]:
                raise ValueError("Invalid release")
            restored = [vote["first"]] + [
                w for w in duel["candidates"] if w != vote["first"]
            ]
            if restored != vote["candidates"]:
                raise ValueError("Unexpected reordering on release")
        else:
            same_order([vote], [duel])


def subsets(data, trials):
    n = len(trials)
    end = n - runner.NEW
    if end != 475:
        raise ValueError("Unexpected r151 group")
    labels = data[2][-runner.NEW :]
    return {
        "all": list(range(n)),
        "old": list(range(end)),
        "fresh": list(range(end, n)),
        "end": [end + i for i, g in enumerate(labels) if g == "end"],
        "mid": [end + i for i, g in enumerate(labels) if g == "mid"],
        "three": list(range(end, end + 64)),
        "four": list(range(end + 64, n)),
        "pairs": list(range(end - 128, end)),
        "watch": [i for i, t in enumerate(trials) if t.case.target in WATCH],
    }


def metrics(trials, runs, ids, paired=False):
    xs = [trials[i] for i in ids]
    base = [runs["vote"][i] for i in ids]
    group = {}
    for name, records in runs.items():
        rows = [records[i] for i in ids]
        s = bench.summarize(list(zip(xs, rows, strict=True)))
        if paired:
            s.update(pairs(xs, rows))
        for k in (1, 6, 18):
            s[f"gain{k}"], s[f"loss{k}"] = bench.changes(base, rows, k)
        s["new_other"] = sum(
            a["first"] != b["first"] and b["rank"] != 1
            for a, b in zip(base, rows, strict=True)
        )
        s["routes"] = dict(Counter(r["reason"] for r in rows))
        s["extra"] = sum(tag in TAGS for r in rows for tag in r["best"].values())
        s["extra_picked"] = sum(
            r["best"].get(t.case.target) in TAGS for t, r in zip(xs, rows, strict=True)
        )
        group[name] = s
    return group


def verify(directory, history, choice):
    data = runner.dataset()
    manifest = directory / "manifest.json"
    if runner.freeze(data) != json.loads(manifest.read_text("utf8")):
        raise ValueError("Inputs changed")
    version = digest(manifest)
    files = {}

    def read(k, mode):
        path = directory / f"{k}-{mode}.json"
        run = json.loads(path.read_text("utf8"))
        runner.validate(runner.inputs(data, mode), run, version, k, mode)
        files[path.name] = digest(path)
        return run["results"]

    ts = runner.inputs(data, "forward")
    runs = {k: read(k, "forward") for k in runner.PLANS}
    ids = subsets(data, ts)
    if len(ids["watch"]) != len(WATCH):
        raise ValueError("Expected regression cases")
    align(ts, runs)
    stages = probe.verify(directory, runs["tail"])
    files["misses.json"] = digest(directory / "misses.json")
    reference = history / "r151/compare"
    audit, _ = prior.verify(reference, history)

    def original(mode):
        f = reference / f"vote-{mode}.json"
        if audit["files"][f.name] != digest(f):
            raise ValueError("Reference changed")
        return json.loads(f.read_text("utf8"))["results"]

    prior.replay(original("forward"), runs["vote"][: len(ids["old"])])
    rev = {k: read(k, "reverse") for k in ("vote", choice)}
    for k, rows in rev.items():
        prior.replay(runs[k], rows)
    controls = read("vote", "controls")
    expected = {r["trial_id"]: r for r in original("live") + controls}
    live = read(choice, "live")
    seq = list(zip(runner.inputs(data, "live"), live, strict=True))
    other = [r for t, r in seq if not runner.old.old.target(t)]
    if len(other) != len(live) - len(ts) or any(r["reason"] != "bypass" for r in other):
        raise ValueError("Unexpected intervention")
    same_order([expected[r["trial_id"]] for r in other], other)
    prior.replay(runs[choice], [r for t, r in seq if runner.old.old.target(t)])
    report = {
        "manifest": version,
        "prior": audit["version"],
        "files": files,
        "selected": choice,
        "live": len(live),
        "untouched": len(other),
        "misses": dict(Counter(stages.values())),
        "controls": len(data[3]),
        "groups": {g: metrics(ts, runs, idx, g == "pairs") for g, idx in ids.items()},
        "reverse": metrics(ts, rev, ids["all"]),
    }
    rest = {
        s.split()[1]: s.split()[-1]
        for s in (ROOT / "spoken_fresh.txt").read_text("utf8").splitlines()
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
                "miss": probe.LABELS.get(stages.get(runs["tail"][i]["trial_id"]), ""),
                "hidden": rest[c.group] if i in ids["mid"] else "",
                "sets": [g for g, idx in ids.items() if i in idx],
                "hits": {
                    k: {
                        f: records[i][f]
                        for f in ("ms", "rank", "candidates", "reason", "best")
                    }
                    for k, records in runs.items()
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
        raise ValueError("Page data slot missing")
    dest.mkdir(parents=True, exist_ok=False)
    bench.save(dest / "summary.json", report)
    (dest / "index.html").write_text(html.replace("/*DATA*/", payload), encoding="utf8")
    with (dest / "cases.csv").open("x", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "题号",
                "前文",
                "简拼",
                "目标",
                "未提供给模型的后续",
                "复核加补词尾漏词阶段",
            ]
            + [
                name + suffix
                for name in NAMES.values()
                for suffix in ("名次", "首页", "处理方式", "新补词尾", "毫秒")
            ]
        )
        for r in rows:
            line = [r[k] for k in ("id", "left", "key", "target", "hidden", "miss")]
            for h in r["hits"].values():
                line.extend(
                    [
                        h["rank"],
                        " / ".join(h["candidates"][:6]),
                        h["reason"],
                        " / ".join(w for w, t in h["best"].items() if t in TAGS),
                        round(h["ms"], 2),
                    ]
                )
            writer.writerow(line)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument("history", type=Path)
    p.add_argument("choice", choices=runner.PLANS[1:])
    p.add_argument("output", type=Path)
    a = p.parse_args()
    report, rows = verify(a.directory, a.history, a.choice)
    export(report, rows, a.output)
    for name, plans in report["groups"].items():
        print(
            name,
            [(k, s["strict1"], s["strict6"], s["strict18"]) for k, s in plans.items()],
        )
