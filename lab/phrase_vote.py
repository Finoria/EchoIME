"""Second round. Keep the original winner only on strong two-model agreement."""

import argparse
import json
from pathlib import Path
from unittest.mock import patch

from lab import long_beam as beam
from lab import long_slots as slots
from lab import phrase_bench as runner
from lab import phrase_worker as worker
from lab.end_worker import EndWorker
from lab.initial_bench import digest
from predict import Superseded, fingerprint, scores


def fast_choice(fast, ctx, page, stop):
    full = [w for w in page if len(w) == 3]
    if len(full) * 2 < len(page):
        return "partial", None
    if len(full) < 2:
        return "search", None
    logits = beam.score(fast, ctx, full, stop)
    a, b = sorted(full, key=logits.get, reverse=True)[:2]
    if logits[a] / 3 >= -4.6 and (logits[a] - logits[b]) / 3 >= worker.GAP:
        return "review", a
    return "search", None


def protect(page, words, weights, logits, leader):
    values = scores(words, weights, logits)
    first = max(page, key=values.get)
    if first != leader or values[first] >= max(values.values()):
        return weights, "review"
    # Lift just one existing word. Leave the score and order of every other
    # candidate untouched. This is a request-local prior, never a learned weight.
    revised = dict(weights)
    revised[first] = (
        weights.get(first, 0.0) + max(values.values()) - values[first] + 1e-6
    )
    return revised, "keep"


class VoteWorker(worker.PhraseWorker):
    def __init__(self, plan="vote", **kwargs):
        if plan != "vote":
            raise ValueError("Unknown vote plan")
        super().__init__("length", **kwargs)

    def final_scores(self, ctx, words, stop):
        # Share the serial predictor's exact cache key and tuple format. No
        # second final-model call at publication, even on the review path.
        beam.check(stop)

        def compute():
            if self.model is None:
                self.model = self.factory()
            values = beam.score(self.model, ctx, words, stop)
            return tuple(values[w] for w in words)

        raw = self.cache.lookup(fingerprint("score", ctx, words), compute)
        beam.check(stop)
        return dict(zip(words, raw, strict=True))

    def _shortlist(self, key, ctx, q, stop):
        if len(key) != 3:
            return super()._shortlist(key, ctx, q, stop)
        page, weights = EndWorker._shortlist(self, key, ctx, q, stop)
        try:
            reason, leader = fast_choice(self.fast, ctx, page, stop)
            if reason == "partial":
                kinds, best, n = {}, (), 0
                words, prior = page, weights
            else:
                kinds, best, n, _ = worker.choose(
                    self.fast,
                    self.expansion.lex,
                    self.source,
                    key,
                    ctx,
                    page,
                    "length",
                    stop,
                )
                words, prior = slots.append(page, weights, kinds, best, "guard")
                if leader and best:
                    logits = self.final_scores(ctx, words, stop)
                    prior, reason = protect(page, words, prior, logits, leader)
        except Superseded:
            raise
        except Exception:  # noqa: BLE001 - optional fast or final review
            self.failures += 1
            return page, weights
        beam.check(stop)
        if self.phrase_trace:
            self.phrase_trace(kinds, best, n, reason)
        return words, prior


def stamp(directory, data):
    f = directory / "manifest.json"
    if runner.freeze(data) != json.loads(f.read_text("utf8")):
        raise ValueError("Frozen inputs changed")
    return {
        "version": digest(f),
        "code": digest(Path(__file__)),
        "reference": digest(directory / "length-forward.json"),
    }


def validate(trials, run, version, mode):
    runner.bench.verify_run(trials, run, version, "vote")
    if mode != run["mode"]:
        raise ValueError("Wrong mode")
    for t, r in zip(trials, run["results"], strict=True):
        reason = r["reason"]
        if (
            reason not in ("bypass", "keep", "partial", "review", "search")
            or not runner.old.target(t)
            and reason != "bypass"
            or reason in ("keep", "partial", "review")
            and len(t.case.key) != 3
            or reason in ("partial", "bypass")
            and r["best"]
            or reason == "keep"
            and (not r["best"] or r["first"] in r["best"])
            or r["offered"] != len(r["best"])
            or r["offered"] > 5
        ):
            raise ValueError(f"Invalid vote trace at {t.case.group}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument("mode", choices=("freeze", "forward", "reverse", "live"))
    a = p.parse_args()
    data = runner.dataset()
    info = stamp(a.directory, data)
    path = a.directory / "vote.json"
    if a.mode == "freeze":
        runner.bench.save(path, info)
        print("Vote trial frozen")
    else:
        if json.loads(path.read_text("utf8")) != info:
            p.error("Vote inputs changed")
        dest = a.directory / f"vote-{a.mode}.json"
        if dest.exists():
            p.error("Use a new output path")
        ts = runner.inputs(data, a.mode)
        reverse = a.mode == "reverse"
        with patch.object(worker, "PhraseWorker", VoteWorker):
            hits = runner.evaluate(ts[::-1] if reverse else ts, "vote")
        if reverse:
            hits.reverse()
        run = {
            "manifest": digest(path),
            "variant": "vote",
            "mode": a.mode,
            "results": hits,
        }
        validate(ts, run, digest(path), a.mode)
        runner.bench.save(dest, run)
        print(a.mode, runner.bench.summary(hits))
