"""Find where strict initial matches disappear, without changing model inputs."""

import argparse
import csv
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from lab import scene_bench as bench
from lab.scene_set import load


def stage(pool, selected, rank):
    if rank:
        if not selected or not 1 <= rank <= 18:
            raise ValueError("Final target missing from shortlist or rank invalid")
        return "首选" if rank == 1 else "精排第2至18"
    if selected:
        return "精排后未进前18"
    return "未入精排" if pool else "未入候选池"


def index_position(db, key, target):
    # Same order as Expansion.lookup_paths for the literal initials. Inspect
    # only the target position, without copying any dictionary rows to disk.
    rows = db.execute(
        """SELECT t.text FROM dict_jianpin j JOIN dict_base t ON j.word_id=t.id
           WHERE j.jianpin=? ORDER BY j.weight DESC,j.word_id""",
        (key,),
    )
    try:
        return next((i for i, (word,) in enumerate(rows, 1) if word == target), 0)
    finally:
        rows.close()


def observe(trials):
    # Import the engine only inside scene_bench.evaluate's temporary profile.
    events = []
    measure = bench.measure

    def traced(*args, **kwargs):
        import echo_dual

        select = echo_dual.select

        def record(expansion, fast, key, ctx, q, **params):
            result = select(expansion, fast, key, ctx, q, **params)
            if not events and key == "shijie" and ctx == "早上好":
                return result
            case = trials[len(events)].case
            if (key, ctx) != (case.key, case.before[-64:]):
                raise ValueError("Unexpected query order")
            extra = expansion.extra(key)
            target = case.target
            base = target in q.words
            added = target in extra
            selected = result[0]
            position = None
            if not (base or added):
                position = index_position(expansion.lex.db, key, target)
            events.append(
                (
                    base,
                    added,
                    len(set(q.words).union(extra)),
                    target in selected,
                    len(selected),
                    position,
                )
            )
            return result

        with patch.object(echo_dual, "select", record):
            return measure(*args, **kwargs)

    with patch.object(bench, "measure", traced):
        replay = bench.evaluate(trials, "dual")
    if len(events) != len(trials):
        raise ValueError("Incomplete trace")
    return events, replay


def diagnose(trials, events, replay, dual, solo):
    for t, event, result, ref, other in zip(
        trials, events, replay, dual, solo, strict=True
    ):
        if (
            result["trial_id"] != ref["trial_id"]
            or result["candidates"] != ref["candidates"]
        ):
            raise ValueError("Traced ranking differs from frozen dual results")
        base, added, size, selected, count, position = event
        if selected and not (base or added):
            raise ValueError("Unexpected shortlist item")
        c = t.case
        yield {
            "组号": c.group,
            "拼音": c.key,
            "目标": c.target,
            "所在阶段": stage(base or added, selected, ref["rank"]),
            "原始候选包含": int(base),
            "扩展包含": int(added),
            "合并池大小": size,
            "精排包含": int(selected),
            "精排池大小": count,
            "双模型名次": ref["rank"] or "未进前18",
            "独立原版名次": other["rank"] or "未进前18",
            "未入池时同简拼索引名次": "" if position is None else position or "未找到",
        }


def trace(directory):
    scenes, trials, prior = load()
    frozen = directory / "manifest.json"
    if json.loads(frozen.read_text("utf8")) != bench.manifest(scenes, trials, prior):
        raise ValueError("Corpus, scoring code or engine changed")
    version = sha256(frozen.read_bytes()).hexdigest()
    indices = [i for i, t in enumerate(trials) if t.case.form == "initial"]
    data = {}
    for name in ("base", "dual"):
        run = json.loads((directory / (name + ".json")).read_text("utf8"))
        bench.verify_run(trials, run, version, name)
        data[name] = [run["results"][i] for i in indices]
    subset = [trials[i] for i in indices]
    events, replay = observe(subset)
    return list(diagnose(subset, events, replay, data["dual"], data["base"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Use a new CSV path")
    rows = trace(args.directory)
    with args.output.open("x", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print(Counter(r["所在阶段"] for r in rows))
