"""Verify slot budgets, order invariance and the complete 10,044-key stream."""

import argparse
import csv
import json
from collections import Counter
from pathlib import Path
from statistics import median

from lab import scene_bench as bench
from lab import six_bench as runner
from lab import six_stream as stream
from lab import six_timing as timing
from lab import stride_report as prior
from lab.initial_bench import digest
from lab.long_bench import target
from lab.scene_set import FORMS, ROOT

PLANS = runner.PLANS
CUTS = (1, 6, 18)
WATCH = (*prior.FOCUS, "闻到一", "交过了")
NAMES = {
    "extra": "r155 原范围",
    "four": "放宽开头，加 4 个",
    "six": "放宽开头，加 6 个",
}
FORMS_ZH = {"full": "全拼", "initial": "简拼", "mixed": "混拼"}


def align(four, six):
    for a, b in zip(four, six, strict=True):
        if a["trial_id"] != b["trial_id"] or a.get("decision") != b.get("decision"):
            raise ValueError("Selection inputs changed")
        if not a["reason"].startswith("run/"):
            prior.matched([a], [b])
            continue
        before = list(a["best"].items())
        after = list(b["best"].items())
        if (
            not b["reason"].startswith("run/")
            or after[: len(before)] != before
            or len(after) > len(before) + runner.BUDGET["six"] - runner.BUDGET["four"]
            or any(tag not in ("chars", "suffix") for _, tag in after[len(before) :])
        ):
            raise ValueError("New proposals displaced previous ones")
        if len(before) == len(after):
            prior.matched([a], [b])


def unique(trials):
    seen = set()
    for i in range(0, len(trials), 3):
        group = trials[i : i + 3]
        if (
            tuple(t.case.form for t in group) != tuple(FORMS)
            or len(
                {
                    (t.case.before, t.case.after, t.case.target, t.case.group)
                    for t in group
                }
            )
            != 1
        ):
            raise ValueError("Wrong order of spelling variants")
        for t in group:
            c = t.case
            stamp = (c.before, c.after, c.key)
            if stamp in seen:
                raise ValueError("Repeated request")
            seen.add(stamp)
    return len(seen)


def align_stream(trials, records, original, unchanged):
    directed = []
    controls = []
    for t, r in zip(trials, records, strict=True):
        if target(t):
            directed.append(r)
        else:
            if r["reason"] != "bypass" or r["trial_id"] not in unchanged:
                raise ValueError("Non-target intervention")
            controls.append(r)
    prior.matched(original, directed)
    prior.matched([unchanged[r["trial_id"]] for r in controls], controls)
    return len(controls)


def subsets(ts, labels):
    n = len(ts)
    split = n - runner.NEW
    if split != 1691:
        raise ValueError("Unexpected r156 baseline size")
    fresh = list(range(split, n))
    sets = {
        "target": list(range(n)),
        "fresh": fresh,
        "old": list(range(split)),
        "three": fresh[:192],
        "four": fresh[192:],
        "pairs": list(range(347, 475)),
        "watch": [i for i, t in enumerate(ts) if t.case.target in WATCH],
        "absent": [i for i, t in enumerate(ts) if t.lexicon == "missing"],
        "indexed": [i for i, t in enumerate(ts) if t.lexicon == "word"],
    }
    for name in runner.GROUPS:
        sets[name] = [
            i
            for i, lab in zip(fresh, labels[-runner.NEW :], strict=True)
            if lab == name
        ]
    if len(sets["watch"]) != 7 or not all(sets.values()):
        raise ValueError("Lost tracked cases")
    return sets


def tally(rows):
    return {
        "n": len(rows),
        **{str(k): sum(0 < r["rank"] <= k for r in rows) for k in CUTS},
    }


def paired(a, b):
    changes = [y["ms"] - x["ms"] for x, y in zip(a, b, strict=True)]
    return {
        "median_delta": round(median(changes), 2),
        "faster": sum(v < 0 for v in changes),
        "slower": sum(v > 0 for v in changes),
        "n": len(changes),
    }


def effects(ts, four, six):
    records = []
    for t, a, b in zip(ts, four, six, strict=True):
        more = list(b["best"])[len(a["best"]) :]
        pos = more.index(t.case.target) + 5 if t.case.target in more else 0
        records.append((a, b, more, pos))
    result = {
        "offered": dict(Counter(len(more) for _, _, more, _ in records)),
        "first_changed": sum(a["first"] != b["first"] for a, b, _, _ in records),
        "moved": sum(a["rank"] != b["rank"] for a, b, _, _ in records),
        "page_changed": sum(
            a["candidates"][:6] != b["candidates"][:6] for a, b, _, _ in records
        ),
    }
    for k in (5, 6):
        result[str(k)] = tally([b for _, b, _, p in records if p == k])
    return result


def verify(directory, history):
    data = stream.dataset()
    original, streams = data
    version = runner.verify_inputs(directory, original)
    stream_file = directory / "stream.json"
    timing_file = directory / "timing/manifest.json"
    if json.loads(stream_file.read_text("utf8")) != stream.stamp(
        directory, data
    ) or json.loads(timing_file.read_text("utf8")) != timing.stamp(directory):
        raise ValueError("Stream or timing configuration changed")
    files = {
        "manifest.json": version,
        "stream.json": digest(stream_file),
        "timing/manifest.json": digest(timing_file),
    }
    previous = history / "r156/compare"
    audit, _ = prior.verify(previous, history, "reach")

    def historical(name):
        p = previous / name
        if audit["files"][name] != digest(p):
            raise ValueError("r156 evidence changed")
        return json.loads(p.read_text("utf8"))["results"]

    def read(plan, mode):
        if mode == "back":
            name = f"timing/{plan}-reverse.json"
            ts = streams["sample"]
            fingerprint = files["timing/manifest.json"]
            mode = "reverse"
        else:
            name = f"{plan}-{mode}.json"
            ts = streams[mode] if mode in streams else runner.inputs(original, mode)
            fingerprint = files["stream.json"] if mode in streams else version
        path = directory / name
        record = json.loads(path.read_text("utf8"))
        runner.validate(ts, record, fingerprint, plan, mode)
        files[name] = digest(path)
        return record["results"]

    ts = runner.inputs(original, "forward")
    groups = subsets(ts, original[2])
    extra = (
        json.loads((history / "r155/compare/extra-forward.json").read_text("utf8"))[
            "results"
        ]
        + historical("extra-fresh.json")
        + read("extra", "fresh")
    )
    runs = {
        "extra": extra,
        "four": read("four", "forward"),
        "six": read("six", "forward"),
    }
    prior.matched(historical("reach-forward.json"), runs["four"][: -runner.NEW])
    if [r["trial_id"] for r in extra] != [r["trial_id"] for r in runs["four"]]:
        raise ValueError("Wrong r155 sample")
    align(runs["four"], runs["six"])
    pilot = {r["trial_id"]: r for r in historical("six.json")}
    repeated = [r for r in runs["six"] if r["trial_id"] in pilot]
    if len(pilot) != 104 or len(repeated) != 104:
        raise ValueError("Missing r156 targeted cases")
    prior.matched([pilot[r["trial_id"]] for r in repeated], repeated)
    other = {
        r["trial_id"]: r
        for r in historical("reach-live.json") + read("extra", "controls")
    }
    count = unique(streams["live"])
    if count != 10044:
        raise ValueError("Incomplete live replay")
    live = {}
    reverse = {}
    stable = {}
    for plan in runner.BUDGET:
        back = read(plan, "reverse")
        prior.matched(runs[plan], back)
        reverse[plan] = tally(back)
        live[plan] = read(plan, "live")
        stable[plan] = align_stream(streams["live"], live[plan], runs[plan], other)

    front, backward = {}, {}
    for plan in PLANS:
        front[plan] = read(plan, "sample")
        prior.matched(runs[plan][stream.SAMPLE], front[plan])
        if plan in runner.BUDGET:
            backward[plan] = read(plan, "back")
            prior.matched(front[plan], backward[plan])
    combined = {k: front[k] + backward[k] for k in runner.BUDGET}
    timings = {
        "front": {k: bench.summary(v) for k, v in front.items()},
        "back": {k: bench.summary(v) for k, v in backward.items()},
        "both": {k: bench.summary(v) for k, v in combined.items()},
        "paired": paired(combined["four"], combined["six"]),
    }
    group_stats = {
        k: prior.old.metrics(ts, runs, v, k == "pairs") for k, v in groups.items()
    }
    stream_stats = {
        k: {
            "total": tally(rows),
            **{form: tally(rows[j::3]) for j, form in enumerate(FORMS)},
        }
        for k, rows in live.items()
    }
    summary = {
        "files": files,
        "previous": audit["manifest"],
        "n": count,
        "cases": count // 3,
        "groups": group_stats,
        "reverse": reverse,
        "pilot": len(repeated),
        "controls": stable,
        "timing": timings,
        "live": stream_stats,
        "effects": effects(ts, runs["four"], runs["six"]),
    }
    return summary, records(streams["live"], live, ts, runs, groups)


def records(trials, live, ts, runs, groups):
    hidden = {
        s.split()[1]: s.split()[-1]
        for name in ("spoken", "select", "checkpoint", "scout", "stride", "six")
        for s in (ROOT / (name + "_fresh.txt")).read_text("utf8").splitlines()
    }
    result = []
    selection = {key: set(ids) for key, ids in groups.items()}
    j = 0
    for i, t in enumerate(trials):
        c = t.case
        sets = []
        added = []
        hits = {"four": live["four"][i]}
        if target(t):
            if ts[j] != t or runs["six"][j]["trial_id"] != hits["four"]["trial_id"]:
                raise ValueError("Request order changed")
            hits = {k: runs[k][j] for k in PLANS}
            added = list(hits["six"]["best"])[len(hits["four"]["best"]) :]
            sets = [key for key, ids in selection.items() if j in ids]
            j += 1
        else:
            sets.append("control")
        if i >= len(trials) - 3 * (runner.NEW + stream.ADDITIONAL):
            sets.append("new")
        tail = hidden.get(c.group, "-")
        result.append(
            {
                "id": c.group,
                "i": i,
                "form": c.form,
                "key": c.key,
                "left": c.before,
                "right": c.after,
                "hidden": "" if tail == "-" else tail,
                "target": c.target,
                "sets": sets,
                "added": added,
                "hits": {
                    key: {"rank": r["rank"], "candidates": r["candidates"]}
                    for key, r in hits.items()
                },
            }
        )
    if j != len(ts):
        raise ValueError("Missing matches in full stream")
    return result


def export(report, rows, dest):
    page = Path(__file__).with_suffix(".html").read_text("utf8")
    if page.count("/*DATA*/") != 1 or len(rows) != report["n"]:
        raise ValueError("Missing data or report template")
    payload = json.dumps(
        {"stats": report, "names": NAMES, "forms": FORMS_ZH, "rows": rows},
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    ).replace("<", r"\u003c")
    dest.mkdir(parents=True, exist_ok=False)
    bench.save(dest / "summary.json", report)
    (dest / "index.html").write_text(page.replace("/*DATA*/", payload), encoding="utf8")
    with (dest / "cases.csv").open("x", encoding="utf-8-sig", newline="") as f:
        out = csv.writer(f)
        out.writerow(
            [
                "序号",
                "同一语境",
                "题号",
                "拼法",
                "按键",
                "左文",
                "目标词",
                "右文",
                "未给模型的后文",
                "分组",
                "额外送审",
                *(NAMES[p] + part for p in PLANS for part in ("名次", "候选")),
            ]
        )
        for row in rows:
            result = [
                row["i"] + 1,
                1 + row["i"] // 3,
                row["id"],
                FORMS_ZH[row["form"]],
                row["key"],
                row["left"],
                row["target"],
                row["right"],
                row["hidden"],
                " ".join(row["sets"]),
                " ".join(row["added"]),
            ]
            for plan in PLANS:
                hit = row["hits"].get(plan, row["hits"]["four"])
                result.extend([hit["rank"], " ".join(hit["candidates"])])
            out.writerow(result)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument("history", type=Path)
    p.add_argument("dest", type=Path)
    a = p.parse_args()
    report, rows = verify(a.directory, a.history)
    export(report, rows, a.dest)
    print(
        "Verified",
        report["n"],
        "spelling requests",
        report["controls"],
        report["effects"],
    )
    print(report["live"], report["timing"])


if __name__ == "__main__":
    main()
