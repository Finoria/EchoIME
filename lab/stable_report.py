"""Compare frozen live-ranker trials and check the prior counterfactual."""

import argparse
import csv
import json
from pathlib import Path

from lab import initial_report as earlier
from lab import scene_bench as bench
from lab import stable_bench as runner
from lab.initial_bench import digest
from lab.stable_initial import POLICIES

MODELS = {name: p.label for name, p in POLICIES.items()}
BATCH = {"seen": "旧题", "pairs": "同键对照", "phrases": "新短语"}
VIEW = {
    "version": "R147",
    "plan": "two",
    "title": "简拼补几个词，才够用？",
    "table": "五种方案对比",
    "added": "实际补词的例句",
    "footer": "所有例句均为合成样本。旧题已用于开发，新题由同一作者编写。表中列出正序结果。除上轮保留名单方案外，其余方案还做了倒序回放。原版采用日用双模型的空白配置。实验未安装。",
    "notes": {
        "protect": "保留上轮的做法，最多补 6 个词，右侧文字的评分基准会随补词改变。",
        "fixed": "最多补 6 个词。只用原名单计算右侧文字的评分基准，让原候选保持相对顺序。",
        "two": "最多补 2 个词，用原名单计算评分基准，减少交给言泉的候选。",
        "demand": "最多补 2 个词。如果水杉给第一名的分数比第二名高出至少 1.25，就跳过补词。",
    },
}


def load_run(directory, stamp, plan, trials, controls=False, reverse=False):
    path = directory / runner.run_id(plan, controls, reverse)
    run = json.loads(path.read_text("utf8"))
    if run["reverse"] is not reverse:
        raise ValueError("Incorrect replay direction")
    runner.validate(trials, run, stamp, plan, controls)
    return run


def check_history(previous, trials, runs):
    prior_trials, _, originals, _, _ = earlier.verified(previous / "compare")
    n = len(prior_trials)
    if trials[:n] != prior_trials:
        raise ValueError("Prior queries have changed")
    for k in ("dual", "protect"):
        earlier.same_order(originals[k]["results"], runs[k]["results"][:n])
    audit = json.loads((previous / "right.json").read_text("utf8"))
    if audit["source"] != digest(Path(__file__).with_name("initial_right.py")) or audit[
        "followup"
    ] != digest(previous / "compare/followup.json"):
        raise ValueError("Prior diagnostic snapshot changed")
    right = [
        h
        for t, h in zip(trials[:n], runs["fixed"]["results"][:n], strict=True)
        if t.case.after
    ]
    for expected, actual in zip(audit["cases"], right, strict=True):
        if any(expected[k] != actual[k] for k in ("trial_id", "rank", "first")):
            raise ValueError("Live inference disagrees with the right-context replay")
    return len(right)


def check_variants(trials, runs):
    for i, t in enumerate(trials):
        a, p, f, b, d = (runs[name]["results"][i] for name in MODELS)
        if len({r["original"] for r in (a, p, f, b, d)}) != 1:
            raise ValueError("Original shortlist size changed")
        if p["added"] != f["added"] or b["added"] != min(2, f["added"]):
            raise ValueError("Candidate budgets differ unexpectedly")
        if not t.case.after or not f["added"]:
            earlier.same_order([p], [f])
        if f["added"] <= 2:
            earlier.same_order([f], [b])
        if d["state"] == "lead":
            earlier.same_order([a], [d])
        else:
            earlier.same_order([b], [d])
        for hit in (p, f, b, d):
            if not hit["added"]:
                earlier.same_order([a], [hit])


def stats(trials, baseline, results):
    scores = bench.summarize(list(zip(trials, results, strict=True)))
    for k in (1, 6, 18):
        scores[f"gains{k}"], scores[f"losses{k}"] = bench.changes(baseline, results, k)
    scores["augmented"] = sum(bool(x["added"]) for x in results)
    scores["added_words"] = sum(x["added"] for x in results)
    scores["skipped_lead"] = sum(x["state"] == "lead" for x in results)
    return scores


def pair_counts(trials, results):
    pairs = {}
    for t, hit in zip(trials, results, strict=True):
        pairs.setdefault(t.case.key, []).append(hit["rank"])
    if any(len(values) != 2 for values in pairs.values()):
        raise ValueError("Expected two uses of every comparison key")
    return {
        "pairs": len(pairs),
        **{
            f"both{k}": sum(
                all(0 < v <= k for v in values) for values in pairs.values()
            )
            for k in (1, 6)
        },
    }


def groups(trials, labels, runs):
    out = {}
    sets = {
        "all": list(range(len(trials))),
        **{g: [i for i, k in enumerate(labels) if k == g] for g in BATCH},
        "new": [i for i, k in enumerate(labels) if k != "seen"],
        "right": [i for i, t in enumerate(trials) if t.case.after],
        "left": [i for i, t in enumerate(trials) if not t.case.after],
    }
    for key, indices in sets.items():
        examples = [trials[i] for i in indices]
        base = [runs["dual"]["results"][i] for i in indices]
        out[key] = {
            name: stats(examples, base, [run["results"][i] for i in indices])
            for name, run in runs.items()
        }
        if key == "pairs":
            for name, run in runs.items():
                out[key][name].update(
                    pair_counts(examples, [run["results"][i] for i in indices])
                )
    return out


def verified(directory, previous):
    data = runner.dataset()
    path = directory / "manifest.json"
    if runner.freeze(data) != json.loads(path.read_text("utf8")):
        raise ValueError("Frozen data or code changed")
    stamp = digest(path)
    _, trials, labels, controls, _ = data
    labels = [k if k in BATCH else "seen" for k in labels]
    runs = {k: load_run(directory, stamp, k, trials) for k in MODELS}
    check_variants(trials, runs)
    old_right = check_history(previous, trials, runs)
    a, b = [
        load_run(directory, stamp, k, controls, controls=True) for k in ("dual", "two")
    ]
    earlier.same_order(a["results"], b["results"])
    repeats = {
        k: load_run(directory, stamp, k, trials, reverse=True)
        for k in MODELS
        if k != "protect"
    }
    for k, repeated in repeats.items():
        original = runs[k]["results"]
        earlier.same_order(original, repeated["results"])
        for left, right in zip(original, repeated["results"], strict=True):
            if any(
                left[field] != right[field] for field in ("original", "added", "state")
            ):
                raise ValueError("Selection changed in reverse replay")
    report = {
        "manifest": stamp,
        "right_reference": old_right,
        "control_queries": len(controls),
        "groups": groups(trials, labels, runs),
        "reverse": groups(trials, labels, repeats),
        "resources": {
            k: dict(v["usage"], sampled_mib=v["usage"]["mib"]) for k, v in runs.items()
        },
        "reverse_resources": {k: v["usage"] for k, v in repeats.items()},
    }
    return trials, labels, runs, report


def examples(trials, labels, runs):
    rows = []
    for i, (t, label) in enumerate(zip(trials, labels, strict=True)):
        items = []
        for name in MODELS:
            h = runs[name]["results"][i]
            pos = f"第 {h['rank']} 名" if h["rank"] else "未进前 18"
            note = {
                "lead": "领先跳过",
                "original": "原名单",
                "empty": "无新词",
                "bypass": "沿用原版",
                "append": f"追加 {h['added']} 个词",
            }[h["state"]]
            items.append([h["rank"], h["candidates"][:6], pos, bool(h["added"]), note])
        c = t.case
        rows.append([label, c.key, c.before, c.target, c.after, items])
    return rows


def save(directory, previous, output):
    trials, labels, runs, report = verified(directory, previous)
    rows = examples(trials, labels, runs)
    html = earlier.page(rows, report, labels=BATCH, models=MODELS, view=VIEW)
    output.mkdir(exist_ok=False, parents=True)
    bench.save(output / "summary.json", report)
    with (output / "cases.csv").open("x", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            ["批次", "简拼", "前文", "目标", "后文"]
            + [
                name + suffix
                for name in MODELS.values()
                for suffix in ("首选", "名次", "处理", "前六", "毫秒")
            ]
        )
        for i, (label, key, left, target, right, items) in enumerate(rows):
            line = [BATCH[label], key, left, target, right]
            for name, (_, words, pos, _, note) in zip(MODELS, items, strict=True):
                line.extend(
                    [
                        words[0] if words else "",
                        pos,
                        note,
                        "、".join(words),
                        round(runs[name]["results"][i]["ms"], 3),
                    ]
                )
            writer.writerow(line)
    (output / "index.html").write_text(html, "utf8")
    print(
        "PASS",
        len(rows),
        "initials,",
        report["control_queries"],
        "controls,",
        report["right_reference"],
        "right-context predictions",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("previous", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    save(args.directory, args.previous, args.output)
