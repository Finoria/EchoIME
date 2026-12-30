"""Synthetic-only checks for the ten-thousand-request comparison."""

import csv
import tempfile
import unittest
from collections import Counter
from dataclasses import replace
from pathlib import Path
from threading import Event
from unittest.mock import patch

from lab import six_bench as bench
from lab import six_report as report
from lab import six_stream as stream
from lab import six_timing as timing
from lab.scene_set import ROOT, trials_for


def lines(name):
    return (ROOT / (name + ".txt")).read_text("utf8").splitlines()


def fake(token, **fields):
    return {
        "trial_id": token,
        "best": {},
        "offered": 0,
        "reason": "bypass",
        "rank": 0,
        "first": "乙",
        "candidates": ["乙", "甲"],
        **fields,
    }


class LibraryTests(unittest.TestCase):
    def test_group_balance_and_distinct_requests(self):
        fresh, labels = bench.scenes(lines("six_fresh"))
        other = stream.controls(lines("six_controls"))
        for start in (0, 192):
            self.assertEqual(
                Counter(labels[start : start + 192]), dict.fromkeys(bench.GROUPS, 32)
            )
        self.assertEqual(
            Counter((len(r.primary.word), bool(r.after)) for r in other),
            {(2, False): 88, (2, True): 88, (3, True): 88, (4, True): 88},
        )
        ts = [t for r in fresh + other for t in trials_for(r, "missing")]
        self.assertEqual(report.unique(ts), 2208)
        self.assertEqual(sum(report.target(t) for t in ts), 384)

    def test_reserved_or_leaked_text_is_rejected(self):
        original = lines("six_fresh")
        for line in (
            original[0].replace("run ", "hold "),
            original[0][:-3] + "后文 -",
            original[0][:-1] + "123",
        ):
            with self.assertRaises(ValueError):
                bench.scenes([line, *original[1:]])
        with self.assertRaises(ValueError):
            bench.scenes(original[:-1])
        control = lines("six_controls")
        control[88] = control[88].rsplit(" ", 1)[0] + " -"
        with self.assertRaises(ValueError):
            stream.controls(control)

    def test_triplet_order_and_unique_input_not_only_group(self):
        ts = trials_for(bench.scenes(lines("six_fresh"))[0][0], "missing")
        other = [replace(t, case=replace(t.case, group="D9900")) for t in ts]
        for rows in (ts + other, ts[:2], ts[::-1], [ts[0], other[1], ts[2]]):
            with self.assertRaises(ValueError):
                report.unique(rows)

    def test_serial_sample_and_timing_provenance(self):
        self.assertEqual(len(list(range(2075))[stream.SAMPLE]), 130)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            file = path / "stream.json"
            file.write_text("{}", encoding="utf8")
            original = timing.stamp(path)
            file.write_text("[]", encoding="utf8")
            self.assertNotEqual(timing.stamp(path), original)
            self.assertEqual(timing.stamp(path)["timing"], original["timing"])


class BudgetTests(unittest.TestCase):
    def test_six_inherits_tied_first_four_and_no_mutation(self):
        original = {"甲": "whole"}
        found = dict.fromkeys("乙丙丁戊己庚辛", "chars")
        search = bench.worker.scout

        def choose(ts, policy):
            return search.select(None, "前", original, found, Event(), "extra")

        with (
            patch.object(
                search.beam,
                "score",
                return_value=dict.fromkeys("甲乙丙丁戊己庚辛", -1.0),
            ),
            patch.object(bench.replay, "evaluate", side_effect=choose),
        ):
            a = bench.evaluate([], "four")
            b = bench.evaluate([], "six")
        self.assertEqual(list(a), list("甲乙丙丁戊"))
        self.assertEqual(list(b), list("甲乙丙丁戊己庚"))
        self.assertEqual(original, {"甲": "whole"})
        self.assertEqual(search.SLOTS, 4)

    def test_restore_limit_on_worker_or_validator_error(self):
        for fn in ("evaluate", "validate"):
            with (
                patch.object(bench.replay, fn, side_effect=RuntimeError("stop")),
                self.assertRaises(RuntimeError),
            ):
                if fn == "evaluate":
                    bench.evaluate([], "six")
                else:
                    bench.validate([], {"mode": "sample"}, "x", "six", "sample")
            self.assertEqual(bench.worker.scout.SLOTS, 4)

    def test_no_forged_decision_or_replay_order(self):
        with (
            patch.object(bench.prior.replay, "validate"),
            self.assertRaises(ValueError),
        ):
            bench.validate(
                [],
                {"mode": "sample", "results": [{"decision": None}]},
                "x",
                "extra",
                "sample",
            )
        with self.assertRaises(ValueError):
            bench.validate([], {"mode": "live"}, "x", "six", "reverse")

    def test_reverse_runs_in_reverse_and_returns_in_original_order(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(bench, "evaluate", return_value=[2, 1]) as evaluate,
            patch.object(bench, "validate") as validate,
            patch.object(bench.bench, "summary"),
            patch("builtins.print"),
        ):
            bench.execute(Path(tmp), [1, 2], "f", "six", "reverse")
            evaluate.assert_called_once_with([2, 1], "six")
            self.assertEqual(validate.call_args.args[1]["results"], [1, 2])
            with self.assertRaises(FileExistsError):
                bench.execute(Path(tmp), [1, 2], "f", "six", "reverse")
            evaluate.assert_called_once()


class AuditTests(unittest.TestCase):
    def test_only_append_two_new_words(self):
        a = fake(
            "x",
            reason="run/search",
            best={"甲": "whole", "乙": "chars"},
            decision={"skip": False},
        )
        b = {**a, "best": {**a["best"], "丙": "chars", "丁": "suffix"}}
        report.align([a], [b])
        for mutation in (
            {"trial_id": "y"},
            {"reason": "partial"},
            {"decision": None},
            {"best": {"乙": "chars", "甲": "whole"}},
            {"best": {**a["best"], "丙": "whole"}},
            {"best": {**b["best"], "戊": "chars"}},
            {"best": a["best"], "candidates": ["改"]},
        ):
            with self.assertRaises(ValueError):
                report.align([a], [{**b, **mutation}])

    def test_reject_intervening_in_control_stream(self):
        ts = trials_for(bench.scenes(lines("six_fresh"))[0][0], "missing")
        rows = [fake(i) for i in range(3)]
        controls = {0: rows[0], 2: rows[2]}
        self.assertEqual(report.align_stream(ts, rows, [rows[1]], controls), 2)
        for change in (
            {"trial_id": 4},
            {"reason": "run/search"},
            {"candidates": ["甲", "乙"]},
        ):
            with self.assertRaises(ValueError):
                report.align_stream(
                    ts, [{**rows[0], **change}, *rows[1:]], [rows[1]], controls
                )

    def test_cutoffs_use_strict_rank_and_zero_is_absent(self):
        self.assertEqual(
            report.tally([{"rank": n} for n in (0, 1, 6, 7, 18)]),
            {"n": 5, "1": 1, "6": 2, "18": 4},
        )
        self.assertEqual(
            report.paired([{"ms": 9}, {"ms": 10}], [{"ms": 12}, {"ms": 8}]),
            {"n": 2, "median_delta": 0.5, "slower": 1, "faster": 1},
        )
        with self.assertRaises(ValueError):
            report.paired([{"ms": 2}], [])

    def test_export_keeps_hidden_future_separate_and_escapes_html(self):
        entry = bench.scenes(lines("six_fresh"))[0][96]
        ts = trials_for(entry, "missing")
        hits = [fake(i) for i in range(3)]
        plans = {name: [hits[1]] for name in bench.PLANS}
        data = report.records(ts, {"four": hits}, [ts[1]], plans, {"target": [0]})
        self.assertTrue(all(r["hidden"] and not r["right"] for r in data))
        self.assertNotIn("six", data[0]["hits"])
        data[0]["left"] = "</script><b>unsafe</b>"
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "report"
            report.export({"n": 3}, data, dest)
            page = (dest / "index.html").read_text("utf8")
            self.assertNotIn(data[0]["left"], page)
            self.assertNotIn("/*DATA*/", page)
            with (dest / "cases.csv").open(encoding="utf-8-sig", newline="") as f:
                header, *rows = csv.reader(f)
            self.assertEqual(len(header), len(rows[0]))
            self.assertEqual([row[3] for row in rows], ["全拼", "简拼", "混拼"])
            self.assertEqual(rows[0][-2:], rows[0][-4:-2])
            self.assertEqual(rows[0][7:9], ["", data[0]["hidden"]])
            with self.assertRaises(FileExistsError):
                report.export({"n": 3}, data, dest)
