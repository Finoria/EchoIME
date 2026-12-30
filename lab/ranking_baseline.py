"""Reproducible ranking of synthetic development examples, never a blind test.

Run each engine in a fresh process with python -m lab.ranking_baseline solo|dual.
The paired comparison reads the two output files. No input service or user database.
"""

import argparse
import json
import math
import os
import re
import statistics
import tempfile
from collections import Counter, defaultdict
from contextlib import ExitStack, closing, nullcontext
from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import Path
from time import perf_counter_ns
from unittest.mock import patch

from lab.expand import splits as original_splits

ROOT = Path(__file__).resolve().parent
FIXTURES = ("cases", "holdout", "fresh", "round6", "round7", "round8")
FORMS = ("full", "initial", "mixed")


@dataclass(frozen=True)
class Case:
    group: str
    category: str
    before: str
    target: str
    after: str
    form: str
    key: str


def cases(sources):
    """Keep all three spellings of a sentence together, including right context."""
    seen = set()
    for name, lines in sources:
        for n, line in enumerate(lines, 1):
            group = f"{name}:{n}"
            fields = line.split()
            if len(fields) != (7 if name == "fresh" else 6):
                raise ValueError(f"{group}: missing or unexpected column")
            category, before, target, *keys = fields[:6]
            after = fields[6] if len(fields) == 7 else ""
            example = before, target, after
            if example in seen:
                raise ValueError(f"{group}: duplicate development example")
            seen.add(example)
            if len(set(keys)) != 3 or any(
                not re.fullmatch("[a-z]+(?:'[a-z]+)*", key) for key in keys
            ):
                raise ValueError(f"{group}: invalid or repeated spelling")
            for form, key in zip(FORMS, keys, strict=True):
                yield Case(group, category, before, target, after, form, key)
    if not seen:
        raise ValueError("Empty corpus")


def corpus():
    return list(cases(
        (name, (ROOT / (name + ".txt")).read_text("utf8").splitlines())
        for name in FIXTURES
    ))


def contrasts(split, lines=None):
    """One mixed spelling, two different segmentations. Keep whole pairs together."""
    if split not in ("pilot", "reserve", "short"):
        raise ValueError("Unknown contrast partition")
    if lines is None:
        lines = (ROOT / "ranking_contrasts.txt").read_text("utf8").splitlines()
        if split == "short":
            lines.extend((ROOT / "ranking_short.txt").read_text("utf8").splitlines())
    old = corpus()
    used = {r.target for r in old}
    contexts = {(r.before, r.after) for r in old}
    sentences = {r.before + r.target + r.after for r in old}
    owners = {r.key: "legacy" for r in old if r.form != "initial"}
    pairs = defaultdict(list)
    result = []
    for n, line in enumerate(lines, 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        part, key, before, target, pinyin, after = line.split()
        after = "" if after == "-" else after
        control = part == "short"
        group = f"short:{n}" if control else f"contrast:{key}:{len(target)}"
        syllables = pinyin.split(".")
        if (part not in ("pilot", "reserve", "short") or len(target) not in (2, 3)
                or (control and len(target) != 2)
                or len(syllables) != len(target)
                or not all(re.fullmatch("[a-z]+", s) for s in syllables)
                or not re.fullmatch("[a-z]+[zcs]h", key)
                or syllables[0] != key[:-2]
                or (len(target) == 2 and not syllables[1].startswith(key[-2:]))
                or (len(target) == 3 and syllables[1][0] + syllables[2][0] != key[-2:])):
            raise ValueError(f"Bad segmentation at line {n}")
        if (target in used or (before, after) in contexts
                or before + target + after in sentences):
            raise ValueError(f"Repeated word or context at line {n}")
        used.add(target)
        contexts.add((before, after))
        sentences.add(before + target + after)
        keys = ("".join(syllables), "".join(s[0] for s in syllables), key)
        # Negative controls reuse pilot spellings, never reserve spellings.
        owner = "pilot" if control else part
        if len(set(keys)) != 3 or any(
                owners.setdefault(k, owner) != owner for k in (keys[0], key)):
            raise ValueError(f"Spelling overlap at line {n}")
        if not control:
            pairs[key].append(len(target))
        if part == split:
            category = key[-2:] + ("整体" if len(target) == 2 else "拆分")
            for form, spelling in zip(FORMS, keys, strict=True):
                result.append(Case(group, category, before, target, after, form, spelling))
    if not result or any(sorted(lengths) != [2, 3] for lengths in pairs.values()):
        raise ValueError("Each mixed spelling must have exactly one pair")
    return result


def digest(rows):
    data = json.dumps([asdict(r) for r in rows], sort_keys=True).encode()
    return sha256(data).hexdigest()


def trial_splits(key, syllables):
    """Lab only: allow e.g. chu+s+h alongside chu+sh, respecting explicit boundaries."""
    paths = original_splits(key, syllables)
    head, tail = key[:-2], key[-2:]
    if tail in ("zh", "ch", "sh") and head in syllables and (head, tail) in paths:
        alternate = (head, *tail)
        if alternate not in paths:
            paths.append(alternate)
    return paths


def measure(backend, rows, *, guard=False, keep_candidates=False):
    # Imports must happen after configuring the isolated process environment.
    from cassotis import Dictionary
    from feedback import Pace
    from memory import Memory
    from pipeline import query

    solo = backend == "solo"
    if solo:
        from lab.solo_host import BASE, DB, BasicDictionary, SoloPredictor
        from lab.solo_typo import prepare

        if BASE is not None:
            raise RuntimeError("Standalone process must not see Cassotis")
    else:
        from echo_dual import Background

    with ExitStack() as stack:
        mem = stack.enter_context(closing(Memory()))
        lex = stack.enter_context(closing(BasicDictionary(DB) if solo else Dictionary()))
        engine = stack.enter_context(closing(SoloPredictor() if solo else Background()))
        if guard:
            if not solo:
                raise ValueError("Margin trial requires the solo engine")
            from lab import ranking_guard
            engine.factory = ranking_guard.factory
        mode = Pace("均衡", defer=True)

        def run(case):
            before, key = case.before, case.key
            start = perf_counter_ns()
            q = query(lex, mem, "合成评测", key, before)
            if solo:
                q = prepare(lex, key, q, before)
            order = []
            if q.words:
                engine.submit_query(key, before, q, after=case.after, mode=mode)
                engine.pending.result(timeout=15)
                result = engine.poll()
                if not result or result[2] not in ("光标前后文排序", "选词后再续写"):
                    raise RuntimeError(f"{case.group}: missing prediction or model fallback")
                if not solo and (engine.disabled or engine.fast is None):
                    raise RuntimeError("Dual model unavailable")
                order = result[0][:18]
            elapsed = (perf_counter_ns() - start) / 1e6
            rank = order.index(case.target) + 1 if case.target in order else 0
            hit = {"rank": rank, "first": order[0] if order else "", "ms": elapsed}
            if keep_candidates:
                hit["candidates"] = list(order)
            return hit

        # Unscored warm-up. Do not feed back choices, even for the warm-up.
        run(Case("warmup", "热身", "早上好", "世界", "", "full", "shijie"))
        return [run(row) for row in rows]


def summary(results):
    times = sorted(r["ms"] for r in results)
    return {
        "n": len(times),
        "top1": sum(r["rank"] == 1 for r in results),
        "top6": sum(1 <= r["rank"] <= 6 for r in results),
        "top18": sum(1 <= r["rank"] <= 18 for r in results),
        "empty": sum(not r["first"] for r in results),
        "median_ms": round(statistics.median(times), 2),
        "p95_ms": round(times[math.ceil(len(times) * 0.95) - 1], 2),
    }


def compare(rows, runs):
    if any(run.get("guard_trial") for run in runs.values()):
        raise ValueError("Compare the standalone margin trial against its own baseline")
    if runs["dual"].get("split_trial", False) != runs["solo"].get("split_trial", False):
        raise ValueError("Cannot compare different segmentation policies")
    for backend in ("dual", "solo"):
        run = runs[backend]
        if (
            run["backend"] != backend or run["dataset"] != digest(rows)
            or len(run["results"]) != len(rows)
        ):
            raise ValueError("Cannot pair results from different datasets or engines")
    pairs = list(zip(rows, runs["dual"]["results"], runs["solo"]["results"], strict=True))
    groups = {"all": pairs}
    for case, dual, solo in pairs:
        for label in (case.form, "category/" + case.category, "right" if case.after else "left"):
            groups.setdefault(label, []).append((case, dual, solo))
    report = {}
    for label, group in groups.items():
        report[label] = {
            "dual": summary([d for _, d, _ in group]),
            "solo": summary([s for _, _, s in group]),
            "dual_only": sum(d["rank"] == 1 != s["rank"] for _, d, s in group),
            "solo_only": sum(s["rank"] == 1 != d["rank"] for _, d, s in group),
        }
    # Repeated targets are valid regression cases, not independent evidence.
    targets = Counter(c.target for c in rows if c.form == "full")
    result = {"dataset": digest(rows), "groups": report,
              "repeated_targets": sum(n > 1 for n in targets.values()),
              "split_trial": runs["dual"].get("split_trial", False)}
    contrasts_by_key = defaultdict(list)
    for case, dual, solo in pairs:
        if case.form == "mixed" and case.group.startswith("contrast:"):
            contrasts_by_key[case.key].append((dual, solo))
    if contrasts_by_key:
        if any(len(pair) != 2 for pair in contrasts_by_key.values()):
            raise ValueError("Incomplete mixed contrast")
        result["mixed_pairs"] = {
            "n": len(contrasts_by_key),
            **{name: {f"both_top{k}": sum(
                all(1 <= run[idx]["rank"] <= k for run in pair)
                for pair in contrasts_by_key.values()
            ) for k in (1, 6, 18)} for idx, name in enumerate(("dual", "solo"))},
        }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backend", choices=("dual", "solo", "compare"))
    parser.add_argument("directory", type=Path, help="New local report directory")
    parser.add_argument("--dataset", choices=("legacy", "pilot", "reserve", "short"), default="legacy")
    variant = parser.add_mutually_exclusive_group()
    variant.add_argument("--split-trial", action="store_true", help="Try both segmentations of zh/ch/sh")
    variant.add_argument("--guard-trial", action="store_true", help="Solo only: require a lead for a new first choice")
    args = parser.parse_args()
    if args.guard_trial and args.backend != "solo":
        parser.error("--guard-trial requires solo")
    out = args.directory
    out.mkdir(parents=True, exist_ok=True)
    dest = out / (args.backend + ".json")
    if dest.exists():
        parser.error("Choose a fresh directory to keep earlier measurements intact")
    rows = corpus() if args.dataset == "legacy" else contrasts(args.dataset)
    if args.backend == "compare":
        report = compare(rows, {
            name: json.loads((out / (name + ".json")).read_text("utf8"))
            for name in ("dual", "solo")
        })
        if report["split_trial"] != args.split_trial:
            parser.error("Pass the same --split-trial setting as the engine runs")
        print(report["groups"]["all"])
        if "mixed_pairs" in report:
            print("mixed", report["groups"]["mixed"])
            print("mixed_pairs", report["mixed_pairs"])
    else:
        with tempfile.TemporaryDirectory() as temp:
            os.environ.update(LOCALAPPDATA=temp, APPDATA=temp)
            if args.backend == "solo":
                os.environ["ProgramW6432"] = str(Path(temp) / "empty")
            # Only affect the isolated measuring process, including its worker threads.
            with (patch("lab.expand.splits", trial_splits) if args.split_trial else nullcontext()):
                results = measure(args.backend, rows, guard=args.guard_trial)
        from lab.ranking_guard import POLICY
        report = {"dataset": digest(rows), "backend": args.backend,
                  "split_trial": args.split_trial, "guard_trial": POLICY if args.guard_trial else False,
                  "results": results}
        print(args.backend, summary(results))
    with dest.open("x", encoding="utf8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
