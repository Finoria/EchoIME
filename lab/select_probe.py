"""Observe fast-score margins on reverse replay. Never feed labels into the worker."""

import argparse
import json
import math
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from lab import select_bench as runner
from lab import select_worker as worker
from lab.initial_bench import digest
from lab.scene_bench import save

# Fixed exploratory grid. No interpolation between ranking results.
LEVELS = (0.35, 0.65, 0.85, 1.0, 1.25, 1.5, 2.0)


def observe(directory):
    events = []
    decide = worker.confident

    def probe(fast, ctx, width, words, stop):
        sample = {"width": width, "lead": None, "gap": None}

        def score(left, batch):
            raw = fast.score(left, batch)
            a, b = sorted(raw.values(), reverse=True)[:2]
            sample.update(lead=a / width, gap=(a - b) / width)
            return raw

        skip = decide(SimpleNamespace(score=score), ctx, width, words, stop)
        events.append((ctx, sample))
        return skip

    with patch.object(worker, "confident", probe):
        runner.run_experiment("gate", directory, "reverse")
    ts = runner.inputs(runner.dataset(), "reverse")
    source = directory / "gate-reverse.json"
    results = json.loads(source.read_text("utf8"))["results"]
    it = iter(reversed(events))
    rows = []
    for t, r in zip(ts, results, strict=True):
        if r["reason"] in ("partial", "bypass"):
            continue
        ctx, sample = next(it)
        if t.case.before[-64:] != ctx or len(t.case.key) != sample["width"]:
            raise ValueError("Reversed samples differ from requests")
        rows.append({"trial_id": r["trial_id"], **sample})
    if next(it, None) is not None:
        raise ValueError("Extra decision")
    save(
        directory / "signals.json",
        {"source": digest(source), "code": digest(Path(__file__)), "rows": rows},
    )


def skip(sample, margin):
    return bool(
        sample
        and sample["lead"] is not None
        and sample["lead"] >= -4.6
        and sample["gap"] >= margin
    )


def verify(directory, trials, results):
    source = directory / "gate-reverse.json"
    run = json.loads((directory / "signals.json").read_text("utf8"))
    if run["source"] != digest(source) or run["code"] != digest(Path(__file__)):
        raise ValueError("Decision trace changed")
    data = iter(run["rows"])
    signals = []
    for t, r in zip(trials, results, strict=True):
        action = r["reason"].split("/")[0]
        if action in ("partial", "bypass"):
            signals.append(None)
            continue
        s = next(data)
        if (
            r["trial_id"] != s["trial_id"]
            or s["width"] != len(t.case.key)
            or (s["gap"] is None) != (s["lead"] is None)
            or s["gap"] is not None
            and (
                not math.isfinite(s["lead"])
                or not math.isfinite(s["gap"])
                or s["gap"] < 0
            )
            or skip(s, 0.65) != (action == "skip")
        ):
            raise ValueError("Invalid decision trace")
        signals.append(s)
    if next(data, None) is not None:
        raise ValueError("Unexpected decision")
    return signals


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    observe(parser.parse_args().directory)
