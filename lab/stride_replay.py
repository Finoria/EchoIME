"""Independent, serial, offline workers. Keep memoized values inside one shortlist."""

import argparse
import json
from contextlib import contextmanager
from math import isfinite
from pathlib import Path
from unittest.mock import patch

from lab import phrase_bench, phrase_worker
from lab import stride_bench as runner
from lab import stride_worker as worker
from lab.initial_bench import digest
from lab.scene_bench import save, summary

beam = worker.beam
previous = runner.replay.previous
baseline = runner.replay.baseline
MODES = ("forward", "reverse", "live")


@contextmanager
def local_tables():
    """The two dictionaries are read-only. Cache only identical ordered score batches."""
    lookup = beam.fragments
    score = beam.score
    parts, values = {}, {}

    def read(lex, other, key):
        tag = (id(lex), id(other.db), key)
        if tag not in parts:
            parts[tag] = lookup(lex, other, key)
        return parts[tag]

    def reuse(model, ctx, words, stop):
        beam.check(stop)
        if not words or any(len(w) > 2 for w in words):
            return score(model, ctx, words, stop)
        tag = (id(model), ctx, tuple(words))
        if tag not in values:
            values[tag] = score(model, ctx, words, stop)
        beam.check(stop)
        return dict(values[tag])

    # Scoped to this lab process, which processes one request at a time.
    with patch.object(beam, "fragments", read), patch.object(beam, "score", reuse):
        yield


def evaluate(ts, search):
    class Observed(baseline.Measured):
        def _shortlist(self, *args):
            search.decision = None
            with local_tables():
                result = super()._shortlist(*args)
            if search.decision is not None:
                self.event["decision"] = search.decision
            return result

    with (
        patch.object(phrase_worker, "PhraseWorker", Observed),
        patch.object(previous, "tails", search),
    ):
        return phrase_bench.evaluate(ts, "review")


def stamp(directory, data):
    return {
        "manifest": runner.verify_inputs(directory, data),
        "worker": digest(Path(worker.__file__)),
        "replay": digest(Path(__file__)),
        "plans": list(worker.PLANS),
    }


def check_signal(r, skip):
    decision = r.get("decision")
    if not r["reason"].startswith("run/"):
        if "decision" in r:
            raise ValueError("Signal outside the original search")
        return
    if not isinstance(decision, dict) or set(decision) != {"signal", "skip"}:
        raise ValueError("Missing search decision")
    signal = decision["signal"]
    if signal is not None and (
        not isinstance(signal, list)
        or len(signal) != 2
        or any(type(x) not in (float, int) or not isfinite(x) for x in signal)
        or signal[1] < 0
    ):
        raise ValueError("Malformed confidence evidence")
    if decision["skip"] is not bool(skip and skip(signal)):
        raise ValueError("Changed decision")


def validate(ts, record, version, plan, mode, skip=None):
    if mode not in MODES:
        raise ValueError("Unexpected replay order")
    limit = worker.scout.tails.LIMIT + worker.scout.SLOTS
    with patch.object(worker.scout.tails, "LIMIT", limit):
        baseline.validate(ts, record, version, plan, mode)
    for r in record["results"]:
        check_signal(r, skip)


def execute(directory, data, version, plan, mode, search):
    path = directory / f"{plan}-{mode}.json"
    if path.exists():
        raise FileExistsError(path)
    ts = runner.inputs(data, mode)
    rows = evaluate(ts[::-1] if mode == "reverse" else ts, search)
    if mode == "reverse":
        rows.reverse()
    record = {"mode": mode, "manifest": version, "variant": plan, "results": rows}
    validate(ts, record, version, plan, mode, search.skip)
    save(path, record)
    print(plan, mode, summary(rows), flush=True)


def run(directory, plan, mode):
    data = runner.dataset()
    policy = directory / "policy.json"
    current = stamp(directory, data)
    if plan == "freeze":
        save(policy, current)
        return
    if json.loads(policy.read_text("utf8")) != current:
        raise ValueError("Changed search")
    execute(directory, data, digest(policy), plan, mode, worker.Search(plan))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("plan", choices=("freeze", *worker.PLANS))
    p.add_argument("directory", type=Path)
    p.add_argument("mode", choices=MODES, nargs="?", default="forward")
    a = p.parse_args()
    run(a.directory, a.plan, a.mode)
