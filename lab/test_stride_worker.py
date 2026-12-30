"""Tests for r156. Only fabricated scores, candidates and dictionary fragments."""

import unittest
from collections import Counter
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from lab import stride_bench as bench
from lab import stride_gate as gate
from lab import stride_loss as loss
from lab import stride_replay as replay
from lab import stride_report as report
from lab import stride_six as six
from lab import stride_trace as trace
from lab import stride_worker as w
from predict import Superseded


class SearchTests(unittest.TestCase):
    def setUp(self):
        self.stop = Event()
        self.chars = list("甲乙丙丁戊己庚辛壬癸子丑寅卯")
        self.fast = Mock(vocab={ch: i for i, ch in enumerate(self.chars)})
        self.fast.score.side_effect = lambda c, words: dict.fromkeys(words, -1.0)

    def test_seventh_letter_and_intact_pairs_can_enter(self):
        with patch.object(w.beam, "step", return_value=np.zeros((1, 14))):
            heads = w.second(
                self.fast, "前", ["前"], self.chars, ["前甲", "后寅"], self.stop
            )
        self.assertEqual(len(heads), 13)
        self.assertIn("前庚", heads)
        self.assertNotIn("前寅", heads)
        self.assertIn("后寅", heads)

    def test_early_cut_and_stable_ties(self):
        words = [str(i) for i in range(100, 205)]
        self.assertEqual(
            w.second(self.fast, "文", [], [], words, self.stop), words[:96]
        )
        self.assertEqual(w.second(self.fast, "文", [], [], [], self.stop), [])

    def test_stop_while_expanding_second_character(self):
        def later(*args):
            self.stop.set()

        with (
            patch.object(w.beam, "step", side_effect=later),
            self.assertRaises(Superseded),
        ):
            w.second(self.fast, "前", ["字"], self.chars, [], self.stop)
        self.fast.score.assert_not_called()

    def test_truncation_only_affects_independent_letters(self):
        parts = {
            "j": ["甲"],
            "y": ["乙", "寅"],
            "jy": ["甲寅"],
            "b": ["丙", "丁"],
            "yb": [],
        }
        with (
            patch.object(w, "COMMON", 1),
            patch.object(w.beam, "fragments", side_effect=lambda a, b, k: parts[k]),
            patch.object(
                w.beam,
                "step",
                side_effect=lambda m, c, h, ids: np.zeros((len(h), len(ids))),
            ),
        ):
            broad, short = [
                w.find(self.fast, None, None, "jyb", "文", {"甲乙丙"}, self.stop, p)
                for p in w.PLANS
            ]
        self.assertEqual(short, {"甲寅丙": "suffix"})
        self.assertEqual(
            broad, {"甲寅丙": "suffix", "甲寅丁": "suffix", "甲乙丁": "chars"}
        )

    def test_validated_key_and_context(self):
        with patch.object(w.beam, "fragments") as get:
            for key, ctx in (
                ("jy", "文"),
                ("jyb", ""),
                ("jyb", "文" * 61),
                ("jey", "文"),
                ("j'y", "文"),
            ):
                self.assertEqual(
                    w.find(self.fast, None, None, key, ctx, set(), self.stop, "lean"),
                    {},
                )
            get.assert_not_called()
        with self.assertRaises(ValueError):
            w.Search("absent")

    def test_signal_uses_equal_length_and_a_single_ordered_batch(self):
        self.fast.score.side_effect = lambda c, words: {
            w: -3.0 - i for i, w in enumerate(words)
        }
        self.assertIsNone(
            w.evidence(self.fast, "前", {"短", "甲乙丙"}, {}, 3, self.stop)
        )
        self.fast.score.assert_not_called()
        a, b = w.evidence(
            self.fast, "前", {"短", "甲乙丙"}, {"乙丙丁": "chars"}, 3, self.stop
        )
        self.assertEqual(a, -1.0)
        self.assertAlmostEqual(b, 1 / 3)
        self.fast.score.assert_called_once_with("前", sorted(["甲乙丙", "乙丙丁"]))

    def test_cache_is_local_and_cancellation_beats_cache(self):
        args = (self.fast, "文", ["甲", "乙"], self.stop)
        with replay.local_tables():
            w.beam.score(*args)["甲"] = 4
            self.assertEqual(w.beam.score(*args)["甲"], -1.0)
            self.assertEqual(self.fast.score.call_count, 1)
            w.beam.score(self.fast, "文", ["乙", "甲"], self.stop)
            w.beam.score(self.fast, "不同", ["甲", "乙"], self.stop)
            self.assertEqual(self.fast.score.call_count, 3)
            self.stop.set()
            with self.assertRaises(Superseded):
                w.beam.score(*args)
        self.stop.clear()
        with replay.local_tables():
            w.beam.score(*args)
        self.assertEqual(self.fast.score.call_count, 4)

    def test_distinct_databases_not_mixed(self):
        a, b = SimpleNamespace(db=object()), SimpleNamespace(db=object())
        lex = object()
        with patch.object(w.beam, "fragments", side_effect=[("甲",), ("乙",), ("丙",)]):
            with replay.local_tables():
                self.assertEqual(w.beam.fragments(lex, a, "j"), ("甲",))
                self.assertEqual(w.beam.fragments(lex, a, "j"), ("甲",))
                self.assertEqual(w.beam.fragments(lex, b, "j"), ("乙",))
            with replay.local_tables():
                self.assertEqual(w.beam.fragments(lex, a, "j"), ("丙",))


class GateTests(unittest.TestCase):
    def test_skip_needs_two_valid_scores_and_both_thresholds(self):
        rule = gate.StopRule(-3.0, 0.2)
        self.assertFalse(rule(None))
        self.assertTrue(rule((-3.0, 0.2)))
        self.assertFalse(rule((-3.01, 0.2)))
        self.assertFalse(rule((-2.99, 0.199)))

    def test_skip_preserves_existing_proposals(self):
        engine = gate.Gated(gate.StopRule(-3.0, 0.2))
        original = {"甲乙丙": "suffix"}
        with (
            patch.object(w.scout.tails, "extend", return_value=original),
            patch.object(w, "evidence", return_value=(-2.9, 0.4)),
            patch.object(w.scout, "scout") as call,
        ):
            result = engine.extend(None, None, None, "jyb", "前", set(), Event())
            call.assert_not_called()
            self.assertIs(result, original)
            self.assertTrue(engine.decision["skip"])

    def test_search_includes_original_words_in_blocklist(self):
        engine = gate.Gated(gate.StopRule(-3.0, 0.2))
        with (
            patch.object(w.scout.tails, "extend", return_value={"甲乙丙": "suffix"}),
            patch.object(w, "evidence", return_value=None),
            patch.object(w.scout, "scout", return_value={}) as call,
        ):
            engine.extend(None, None, None, "jyb", "前", {"金银币"}, Event())
            self.assertEqual(call.call_args.args[5], {"甲乙丙", "金银币"})
            self.assertFalse(engine.decision["skip"])

    def test_fit_never_trades_a_lost_hit_for_a_gain(self):
        a = [{"trial_id": i, "rank": r} for i, r in enumerate((1, 0, 6))]
        b = [{"trial_id": i, "rank": r} for i, r in enumerate((1, 6, 0))]
        signals = [
            {"trial_id": i, "decision": {"signal": s}}
            for i, s in enumerate(([-2.0, 0.8], [-3.0, 0.1], [-2.0, 0.8]))
        ]
        choice, grid = gate.fit(a, b, signals)
        self.assertEqual(len(grid), 28)
        self.assertEqual(choice["count"], 2)
        self.assertEqual(choice["diff"]["6"], [1, 0])
        with self.assertRaises(ValueError):
            gate.fit(a, b, signals[::-1])

    def test_invalid_evidence_fails_closed(self):
        for signal in ([1, float("nan")], [1, -0.1], [1], ["1", 0], [True, 0]):
            with self.assertRaises(ValueError):
                replay.check_signal(
                    {
                        "reason": "run/search",
                        "decision": {"signal": signal, "skip": False},
                    },
                    None,
                )
        with self.assertRaises(ValueError):
            replay.check_signal({"reason": "partial", "decision": None}, None)
        with self.assertRaises(ValueError):
            replay.check_signal(
                {
                    "reason": "run/search",
                    "decision": {"signal": [-3.0, 0.2], "skip": False},
                },
                gate.StopRule(-3.0, 0.2),
            )

    def test_report_rejects_wrong_branch_and_confidence(self):
        base = {
            "trial_id": 1,
            "reason": "run/search",
            "best": {"甲": "chars"},
            "offered": 1,
            "candidates": ["甲"],
        }
        plus = dict(
            base,
            offered=2,
            best={"甲": "chars", "乙": "chars"},
            candidates=["乙", "甲"],
        )
        expanded = dict(plus, decision={"signal": [-2.0, 0.4], "skip": False})
        final = dict(base, decision={"signal": [-2.0, 0.4], "skip": True})
        runs = {
            "review": [base],
            "extra": [plus],
            "reach": [expanded],
            "lean": [expanded],
            "auto": [final],
        }
        rule = gate.StopRule(-3.0, 0.2)
        report.align(runs, rule)
        for change in (
            {"candidates": ["乙", "甲"]},
            {"decision": {"signal": [-2.1, 0.4], "skip": True}},
            {"best": {"乙": "chars"}},
        ):
            with self.assertRaises(ValueError):
                report.align({**runs, "auto": [{**final, **change}]}, rule)


class DiagnosisTests(unittest.TestCase):
    def test_truncated_alphabet_must_have_verified_full_reading(self):
        e = {
            "initial": set(),
            "choices": [],
            "indexed": set(),
            "levels": {1: set()},
            "letters": {1: {"乙"}},
            "full": {1: {"乙", "丙"}},
        }
        row = {"rank": 0, "best": {}}
        self.assertEqual(loss.classify("甲丙丁", row, e, "lean"), "common")
        self.assertEqual(loss.classify("甲丙丁", row, e, "reach"), "second")
        self.assertEqual(loss.classify("甲戊丁", row, e, "lean"), "second")
        e["indexed"].add("甲丙")
        self.assertEqual(loss.classify("甲丙丁", row, e, "lean"), "second")

    def test_last_stage_distinguishes_filter_from_final_ranking(self):
        event = {"initial": set(), "choices": ["甲乙丙"]}
        row = {"rank": 0, "best": {}}
        self.assertEqual(loss.classify("甲乙丙", row, event, "reach"), "budget")
        row["best"]["甲乙丙"] = "chars"
        self.assertEqual(loss.classify("甲乙丙", row, event, "reach"), "rank")
        row["rank"] = 10
        self.assertEqual(loss.classify("甲乙丙", row, event, "reach"), "retained")

    def test_pilot_requires_existing_order_and_restores_limit(self):
        base = {
            "trial_id": "x",
            "best": {"甲": "suffix", "乙": "chars"},
            "decision": {"skip": False},
        }
        row = dict(base, best={"乙": "chars", "甲": "suffix"})
        record = {"stamp": {}, "results": [row]}
        with (
            patch.object(six, "stamp", return_value={}),
            patch.object(six, "digest", return_value="test"),
            patch.object(six.replay, "validate"),
            self.assertRaises(ValueError),
        ):
            six.validate(bench.ROOT, [(None, base)], record)
        self.assertEqual(w.scout.SLOTS, 4)

    def test_pilot_subset_includes_crossings_not_arbitrary_movements(self):
        old = [{"trial_id": i, "rank": r} for i, r in enumerate((0, 4, 1, 0, 7))]
        new = [{"trial_id": i, "rank": r} for i, r in enumerate((0, 2, 2, 14, 6))]
        subset = six.selected(range(5), old, new, {0})
        self.assertEqual([i for i, r in subset], [0, 2, 3, 4])


class FixtureTests(unittest.TestCase):
    def test_new_groups_and_hidden_text(self):
        lines = (bench.ROOT / "stride_fresh.txt").read_text("utf8").splitlines()
        rows, groups = bench.scenes(lines)
        self.assertEqual(Counter(groups), dict.fromkeys(bench.GROUPS, 64))
        self.assertFalse(any(r.after for r in rows))
        modified = [
            s if s.endswith(" -") else s.rsplit(" ", 1)[0] + " 其他后文" for s in lines
        ]
        self.assertEqual(bench.scenes(modified), (rows, groups))
        for bad in (
            lines[:-1],
            lines[::-1],
            lines[:96] + [lines[96].rsplit(" ", 1)[0] + " -"] + lines[97:],
        ):
            with self.assertRaises(ValueError):
                bench.scenes(bad)

    def test_pruning_diagnostics_distinguish_absent_vs_truncated_pairs(self):
        data = {"first": ["甲"], "letters": {"甲": list("丙丁戊己庚辛乙")}, "pairs": []}
        self.assertEqual(trace.describe("甲乙", data)["cause"], "branch")
        data["pairs"] = ["甲丙"] * 50 + ["甲乙"]
        self.assertEqual(trace.describe("甲乙", data)["cause"], "width")
        data["pairs"] = ["甲乙"]
        with self.assertRaises(ValueError):
            trace.describe("甲乙", data)
