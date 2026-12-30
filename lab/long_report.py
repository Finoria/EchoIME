"""Audit long-initial additions, guard coverage and r148 dictionary misses."""

import argparse
import csv
import json
from contextlib import closing
from pathlib import Path

from lab import end_report as previous
from lab import long_bench as runner
from lab import long_slots as slots
from lab import scene_bench as bench
from lab.build_solo import DB
from lab.initial_bench import digest
from lab.initial_report import same_order
from lab.pair_report import pairs
from lab.scene_trace import index_position

NAMES = {
    "base": "上轮基线",
    "whole": "只补整词",
    "small": "窄搜索",
    "join": "宽搜索",
    "guard": "宽搜索 · 降权",
    "narrow": "窄搜索 · 降权",
    "split": "窄搜索 · 各自留位",
    "wide": "宽搜索 · 各自留位",
}
FIELDS = ("original", "existing", "pool", "found", "best")


def replay(ref, measured):
    same_order(ref, measured)
    for a, b in zip(ref, measured, strict=True):
        if any(a[k] != b[k] for k in FIELDS) or list(a["best"]) != list(b["best"]):
            raise ValueError("Different proposals during replay")


def check_preserved(a, b):
    remain = [w for w in b["candidates"] if w not in b["best"]]
    if (
        a["original"] != b["original"]
        or a["existing"] != b["existing"]
        or not set(a["candidates"]).isdisjoint(b["best"])
        or len(b["candidates"]) < len(a["candidates"])
        or remain != a["candidates"][: len(remain)]
    ):
        raise ValueError("Missing, duplicated or reordered original candidate")


def prior_rows(history):
    directory = history / "r149/compare"
    report, _ = previous.verify(directory, history)
    lookup = {}
    for mode in ("forward", "guard", "controls"):
        f = directory / f"lift-{mode}.json"
        if digest(f) != report["files"][f.name]:
            raise ValueError("Reference changed")
        for r in json.loads(f.read_text("utf8"))["results"]:
            lookup[r["trial_id"]] = r
    # r149 verification includes the complete r148 two-forward comparison.
    old = json.loads((history / "r148/compare/two-forward.json").read_text("utf8"))[
        "results"
    ]
    missing = {r["trial_id"] for r in old if r["source"] == "missing"}
    return report["manifest"], lookup, missing


def metrics(trials, runs, ids):
    result = {}
    xs = [trials[i] for i in ids]
    base = [runs["base"][i] for i in ids]
    for k, records in runs.items():
        rows = [records[i] for i in ids]
        s = bench.summarize(list(zip(xs, rows, strict=True)))
        for n in (1, 6, 18):
            s[f"gains{n}"], s[f"losses{n}"] = bench.changes(base, rows, n)
        s.update(
            found=sum(bool(r["found"]) for r in rows),
            selected=sum(
                t.case.target in r["best"] for t, r in zip(xs, rows, strict=True)
            ),
            triggered=sum(bool(r["best"]) for r in rows),
            extra=sum(len(r["best"]) for r in rows),
            changed=sum(
                a["first"] != b["first"] for a, b in zip(base, rows, strict=True)
            ),
            off_target=sum(
                a["first"] != b["first"] and b["rank"] != 1
                for a, b in zip(base, rows, strict=True)
            ),
        )
        result[k] = s
    return result


def verify(directory, history):
    from cassotis import Dictionary

    data = runner.dataset()
    manifest = directory / "manifest.json"
    if runner.freeze(data) != json.loads(manifest.read_text("utf8")):
        raise ValueError("Frozen inputs changed")
    version = digest(manifest)
    hashes = {}
    stamp, sources = slots.reference(directory, data)
    ref = directory / "slots/manifest.json"
    if stamp != json.loads(ref.read_text("utf8")):
        raise ValueError("Second-round inputs changed")
    hashes["slots/manifest.json"] = digest(ref)

    def read(k, mode):
        path = (
            directory / "slots" if k in slots.PLANS else directory
        ) / f"{k}-{mode}.json"
        run = json.loads(path.read_text("utf8"))
        if k in slots.PLANS:
            slots.validate(
                runner.inputs(data, mode), run, digest(ref), k, mode, sources
            )
        else:
            runner.validate(runner.inputs(data, mode), run, version, k, mode)
        hashes[path.relative_to(directory).as_posix()] = digest(path)
        return run["results"]

    trials = runner.inputs(data, "forward")
    old_id, refs, missing = prior_rows(history)
    runs = {k: read(k, "forward") for k in NAMES}
    n = len(trials)
    start = n - 128
    base = runs["base"]
    if len(refs) != 3420 or any(r["trial_id"] in refs for r in base[start:]):
        raise ValueError("Historical sample coverage changed")
    same_order([refs[r["trial_id"]] for r in base[:start]], base[:start])
    for rows in runs.values():
        for a, b in zip(base, rows, strict=True):
            check_preserved(a, b)
    for a, b in zip(runs["join"], runs["guard"], strict=True):
        if any(a[k] != b[k] for k in FIELDS) or list(a["best"]) != list(b["best"]):
            raise ValueError("Weight ablation changed proposals")
    reverse = {
        k: read(k, "reverse") for k in ("base", "small", "guard", "split", "wide")
    }
    for k, rows in reverse.items():
        replay(runs[k], rows)

    controls = read("base", "controls")
    refs.update((r["trial_id"], r) for r in controls)
    live_inputs = runner.inputs(data, "live")
    for k in ("guard", "split", "wide"):
        live = read(k, "live")
        outside = [
            r for t, r in zip(live_inputs, live, strict=True) if not runner.target(t)
        ]
        if len(outside) != len(live) - n or any(
            r["original"] or r["best"] for r in outside
        ):
            raise ValueError("Addition outside long initials")
        same_order([refs[r["trial_id"]] for r in outside], outside)
        replay(
            runs[k],
            [r for t, r in zip(live_inputs, live, strict=True) if runner.target(t)],
        )

    missing_ids = [i for i, r in enumerate(base) if r["trial_id"] in missing]
    if len(missing_ids) != 40 or any(base[i]["rank"] for i in missing_ids):
        raise ValueError("Earlier miss set changed")
    positions = {}
    with closing(Dictionary()) as main, closing(Dictionary(DB)) as side:
        for i in missing_ids:
            c = trials[i].case
            positions[i] = [index_position(x.db, c.key, c.target) for x in (main, side)]
    pair_ids = [
        i
        for i, label in enumerate(
            g for t, g in zip(data[1], data[2], strict=True) if runner.target(t)
        )
        if label == "left"
    ]
    sets = {
        "all": list(range(n)),
        "pairs": pair_ids,
        "new": list(range(start, n)),
        "old": list(range(start)),
        "three": [i for i, t in enumerate(trials) if len(t.case.key) == 3],
        "four": [i for i, t in enumerate(trials) if len(t.case.key) == 4],
        "new3": list(range(start, start + 64)),
        "new4": list(range(start + 64, n)),
        "missing": missing_ids,
        "indexed": [i for i, pos in positions.items() if any(pos)],
        "absent": [i for i, pos in positions.items() if not any(pos)],
    }
    groups = {g: metrics(trials, runs, ids) for g, ids in sets.items()}
    for k, rows in runs.items():
        groups["pairs"][k].update(
            pairs([trials[i] for i in pair_ids], [rows[i] for i in pair_ids])
        )
    report = {
        "manifest": version,
        "files": hashes,
        "previous": old_id,
        "live": len(live),
        "replays": ["guard", "split", "wide"],
        "untouched": len(outside),
        "controls": len(data[3]),
        "groups": groups,
        "reverse": metrics(trials, reverse, sets["all"]),
    }
    entries = []
    for i, t in enumerate(trials):
        c = t.case
        entries.append(
            {
                "id": c.group,
                "target": c.target,
                "left": c.before,
                "key": c.key,
                "sets": [g for g, ids in sets.items() if i in ids],
                "positions": positions.get(i, []),
                "hits": {
                    k: {f: rows[i][f] for f in (*FIELDS, "rank", "candidates", "ms")}
                    for k, rows in runs.items()
                },
            }
        )
    return report, entries


def export(report, entries, dest):
    payload = json.dumps(
        {"groups": report["groups"], "rows": entries, "names": NAMES},
        ensure_ascii=False,
        separators=(",", ":"),
    ).replace("<", r"\u003c")
    page = Path(__file__).with_suffix(".html").read_text("utf8")
    if page.count("/*DATA*/") != 1:
        raise ValueError("Invalid template")
    dest.mkdir(parents=True, exist_ok=False)
    (dest / "index.html").write_text(page.replace("/*DATA*/", payload), encoding="utf8")
    bench.save(dest / "summary.json", report)
    with (dest / "cases.csv").open("x", encoding="utf-8-sig", newline="") as f:
        out = csv.writer(f)
        out.writerow(
            ["题号", "前文", "简拼", "目标", "批次", "主词表位置", "独立词表位置"]
            + [
                name + field
                for name in NAMES.values()
                for field in ("名次", "首页", "目标补查来源", "新增精排词", "毫秒")
            ]
        )
        for e in entries:
            row = [
                e["id"],
                e["left"],
                e["key"],
                e["target"],
                "新增" if "new" in e["sets"] else "旧题",
                *(e["positions"] or ["", ""]),
            ]
            for h in e["hits"].values():
                row.extend(
                    [
                        h["rank"],
                        " / ".join(h["candidates"][:6]),
                        h["found"],
                        " / ".join(h["best"]),
                        round(h["ms"], 2),
                    ]
                )
            out.writerow(row)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument("history", type=Path)
    p.add_argument("dest", type=Path)
    args = p.parse_args()
    result, examples = verify(args.directory, args.history)
    export(result, examples, args.dest)
    for name, group in result["groups"].items():
        print(
            name,
            [(k, r["strict1"], r["strict6"], r["strict18"]) for k, r in group.items()],
        )
