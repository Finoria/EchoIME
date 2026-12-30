"""Synthetic tests for r154 ranking, prefix diagnostics and replay isolation."""

import unittest
from collections import Counter
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from lab import checkpoint_bench as bench
from lab import checkpoint_misses as misses
from lab import checkpoint_probe as probe
from lab import checkpoint_replay as replay
from lab import checkpoint_report as report
from lab import checkpoint_worker as w
from pipeline import Query
from predict import Superseded, rank


class FollowTests(unittest.TestCase):
    def setUp(self):
        self.stop = Event()
        self.tokens = list("一二三四五六七八九十甲乙丙丁戊己庚辛壬癸")
        self.fast = Mock(vocab={v: i for i, v in enumerate(self.tokens)})

    def test_first_letter_outside_plain_cut_is_rescued(self):
        rest = [v + "字" for v in self.tokens]
        last = rest[-1]

        def score(ctx, words):
            if len(words[0]) == 1:
                return {
                    x: (10 if x == last else -50 if len(x) > 1 else -2) for x in words
                }
            self.assertIn("第" + last, words)
            self.assertIn("第一字", words)
            return {x: (0 if x == "第" + last else -i - 1) for i, x in enumerate(words)}

        self.fast.score.side_effect = score
        with patch.object(
            w.beam, "step", return_value=-np.arange(len(rest)).reshape(1, -1)
        ):
            result = w.follow(self.fast, "前", ["第"], rest, [], [], self.stop)
        self.assertEqual(next(iter(result)), "第" + last)
        self.assertEqual(len(result), 5)
        self.assertEqual(self.fast.score.call_count, 2)

    def test_ambiguous_fifth_choice_only_rechecks_one_head(self):
        rest = [v + "字" for v in self.tokens[:6]]

        def score(ctx, words):
            if ctx == "前第":
                return {x: i for i, x in enumerate(words)}
            if len(words[0]) == 1:
                return dict.fromkeys(words, 0)
            return {x: (-4.1 if x == "第六字" else -i) for i, x in enumerate(words)}

        self.fast.score.side_effect = score
        with patch.object(w.beam, "step", return_value=np.ones((2, 6))):
            result = w.follow(self.fast, "前", ["第", "后"], rest, [], [], self.stop)
        self.assertEqual(
            [r.args[0] for r in self.fast.score.call_args_list], ["前", "前", "前第"]
        )
        self.assertIn("第六字", result)
        self.assertNotIn("后六字", result)

    def test_complete_dictionary_and_independent_readings_keep_provenance(self):
        self.fast.score.side_effect = lambda c, words: dict.fromkeys(words, 0)
        with (
            patch.object(w.beam, "step", return_value=np.ones((1, 2))),
            patch.object(
                w.tails, "character_tails", return_value={"大": ["一甲", "一乙"]}
            ),
        ):
            result = w.follow(
                self.fast, "前", ["大"], ["一甲", "二乙"], ["一"], ["乙"], self.stop
            )
        self.assertEqual(
            result,
            {
                "大一甲": ("suffix", "大"),
                "大二乙": ("suffix", "大"),
                "大一乙": ("chars", "大"),
            },
        )
        self.assertNotIn("大二甲", result)

    def test_single_letter_fallback_works_when_no_pairs_exist(self):
        with patch.object(w.tails, "character_tails", return_value={"小": ["雨点"]}):
            result = w.follow(self.fast, "前", ["小"], [], ["雨"], ["点"], self.stop)
        self.assertEqual(result, {"小雨点": ("chars", "小")})
        self.fast.score.assert_not_called()

    def test_long_input_uses_the_old_boundary(self):
        with patch.object(w.tails, "extend", return_value={}) as old:
            w.extend(self.fast, None, None, "hgd", "左" * 61, set(), self.stop)
            old.assert_called_once()
        with patch.object(w.beam, "fragments") as fragments:
            for key in ["ha", "x'k", "hgdqz", "aag", "1ss"]:
                self.assertEqual(
                    w.extend(self.fast, None, None, key, "前", set(), self.stop), {}
                )
            fragments.assert_not_called()

    def test_cancel_between_gather_and_full_scoring(self):
        self.fast.score.side_effect = lambda c, words: dict.fromkeys(words, 0)
        with (
            patch.object(w.beam, "step", side_effect=lambda *args: self.stop.set()),
            self.assertRaises(Superseded),
        ):
            w.follow(self.fast, "前", ["小"], ["一号"], [], [], self.stop)
        self.assertEqual(self.fast.score.call_count, 1)

    def test_invalid_proxy_score_is_not_a_valid_candidate(self):
        for output in ({"一": 1}, {"一": 1, "一号": float("inf")}):
            self.fast.score.return_value = output
            with self.assertRaises(ValueError):
                w.follow(self.fast, "前", ["小"], ["一号"], [], [], self.stop)


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.stop = Event()
        self.fast = Mock()
        self.words = ["坐客车", "坐快车"]
        self.kinds = dict(zip(self.words, ["suffix", "1+2"], strict=True))
        self.prior = {"坐快车": 0.18}
        self.raw = {"坐客车": -9, "坐快车": -9.3}
        self.fast.score.return_value = {"坐客车": -8, "坐快车": -7}

    def adjust(self):
        return w.review(
            self.fast, "前", self.words, self.prior, self.raw, self.kinds, self.stop
        )

    def test_only_switch_when_second_model_disagrees(self):
        self.assertEqual(rank(self.words, self.adjust(), self.raw), self.words[::-1])
        self.assertEqual(self.prior, {"坐快车": 0.18})
        self.fast.score.return_value["坐快车"] = -7.9
        self.assertEqual(self.adjust(), self.prior)
        self.fast.score.return_value["坐快车"] = -12
        self.assertEqual(self.adjust(), self.prior)

    def test_strong_lead_gets_no_second_call(self):
        self.raw["坐快车"] = -10
        self.assertEqual(self.adjust(), self.prior)
        self.fast.score.assert_not_called()

    def test_does_not_challenge_a_tied_previous_word(self):
        self.words.insert(0, "早开车")
        self.raw["早开车"] = -9
        self.prior = {"坐客车": 0.18, "坐快车": 0.36}
        self.assertEqual(self.adjust(), self.prior)
        self.fast.score.assert_not_called()

    def test_full_and_free_character_options_are_not_reordered(self):
        for a, b in [("suffix", "whole"), ("chars", "1+2"), ("whole", "1+2")]:
            self.kinds = dict(zip(self.words, [a, b], strict=True))
            self.assertEqual(self.adjust(), self.prior)
        self.fast.score.assert_not_called()

    def test_floor_is_bounded_and_keeps_the_first_six(self):
        words = list("甲乙丙丁戊己庚辛壬")
        raw = dict.fromkeys(words, -100)
        raw["辛"] = -5.95
        old = rank(words, {}, raw)
        changes = w.review(self.fast, "左", words, {}, raw, {}, self.stop)
        new = rank(words, changes, raw)
        self.assertEqual(new[:6], old[:6])
        self.assertEqual(new[6], "辛")
        self.assertEqual(set(changes), {"庚", "壬"})
        self.assertEqual(changes["庚"], -0.54)

    def test_bad_quick_score_and_cancel(self):
        self.fast.score.return_value = {}
        with self.assertRaises(ValueError):
            self.adjust()
        self.stop.set()
        with self.assertRaises(Superseded):
            self.adjust()


class ScopeTests(unittest.TestCase):
    def setUp(self):
        self.w = w.Worker("guided")
        self.addCleanup(self.w.close)
        self.w.source = Mock()
        self.w.expansion = SimpleNamespace(lex=Mock(), extra=Mock())
        self.q = Query("zlj", "", ["张老师", "走楼梯"], {}, {})

    def test_private_and_scoped_paths_are_not_intercepted(self):
        with (
            patch("lab.stable_initial.StableInitial._run") as ordinary,
            patch.object(w, "extend") as probe_lookup,
            patch.object(w, "review") as check,
        ):
            for kwargs in ({"after": "后"}, {"capture": {}}, {"profile": object()}):
                self.w.submit_query("zlj", "前", self.q, **kwargs)
                self.w.pending.result(timeout=5)
            for weights, tails in [({"张老师": 1}, {}), ({}, {"走楼梯": "上去"})]:
                self.q.weights, self.q.tails = weights, tails
                self.w.submit_query("zlj", "前", self.q)
                self.w.pending.result(timeout=5)
            self.assertEqual(ordinary.call_count, 5)
            probe_lookup.assert_not_called()
            check.assert_not_called()
            self.w.source.assert_not_called()

    def test_backend_error_falls_back_without_masking_cancellation(self):
        base = (self.q.words, {})
        with (
            patch.object(w.EndWorker, "_shortlist", return_value=base),
            patch.object(w.vote, "fast_choice", side_effect=ValueError),
        ):
            self.assertEqual(self.w._shortlist("zlj", "合成", self.q, Event()), base)
        stop = Event()
        stop.set()
        with (
            patch.object(w.EndWorker, "_shortlist", return_value=base),
            self.assertRaises(Superseded),
        ):
            self.w._shortlist("zlj", "合成", self.q, stop)
        self.assertEqual(self.w.failures, 1)


class CheckpointTests(unittest.TestCase):
    def test_missed_word_is_attributed_to_furthest_step(self):
        trace = {"heads": set(), "tested": set(), "pool": set(), "final": set()}
        self.assertEqual(misses.classify("买雨衣", trace), "absent")
        trace["heads"].update(["买", "买雨"])
        self.assertEqual(misses.classify("买雨衣", trace), "head")
        trace["tested"].add("买雨")
        self.assertEqual(misses.classify("买雨衣", trace), "suffix")
        trace["pool"].add("买雨衣")
        self.assertEqual(misses.classify("买雨衣", trace), "budget")
        trace["final"].add("买雨衣")
        self.assertEqual(misses.classify("买雨衣", trace), "rank")

    def test_independent_replay_also_checks_pre_review_order(self):
        row = {
            "trial_id": "id",
            "candidates": ["甲", "乙"],
            "reason": "run/search",
            "best": {},
            "offered": 0,
        }
        report.match_replay([row], [{**row, "before": row["candidates"]}])
        with self.assertRaises(ValueError):
            report.match_replay([row], [{**row, "before": ["乙", "甲"]}])

    def test_no_hidden_continuations_in_input(self):
        lines = (bench.ROOT / "checkpoint_fresh.txt").read_text("utf8").splitlines()
        rows, labels = bench.scenes(lines)
        self.assertEqual(Counter(labels), dict.fromkeys(bench.GROUPS, 64))
        self.assertTrue(all(not r.after for r in rows))
        changed = [
            s if s.endswith(" -") else s.rsplit(" ", 1)[0] + " 新后文" for s in lines
        ]
        self.assertEqual(bench.scenes(changed), (rows, labels))
        for bad in [
            lines[::-1],
            lines[:-1],
            lines[:-1] + [lines[-1].rsplit(" ", 1)[0] + " -"],
        ]:
            with self.assertRaises(ValueError):
                bench.scenes(bad)

    def test_classification_prefers_latest_reached_stage(self):
        event = {
            "order": [],
            "tested": set(),
            "pool": set(),
            "prefixes": {"买": ["衣", "雨"]},
        }
        self.assertEqual(probe.classify("买雨衣", event), ("prefix", 2))
        event["tested"].add("买雨")
        self.assertEqual(probe.classify("买雨衣", event), ("tail", 2))
        event["pool"].add("买雨衣")
        self.assertEqual(probe.classify("买雨衣", event), ("budget", 2))
        event["order"].append("买雨衣")
        self.assertEqual(probe.classify("买雨衣", event), ("score", 2))

    def test_report_rejects_switching_branches_or_changing_original_order(self):
        base = {
            "trial_id": "key",
            "candidates": ["甲", "乙"],
            "best": {},
            "offered": 0,
            "reason": "search",
        }
        updated = {**base, "reason": "run/search"}
        runs = {
            name: [base.copy() if name in ("duel", "tail") else updated.copy()]
            for name in report.NAMES
        }
        report.align(runs)
        runs["guided"][0]["reason"] = "skip/search"
        with self.assertRaises(ValueError):
            report.align(runs)
        runs["guided"][0]["reason"] = "run/search"
        runs["review"][0]["before"] = ["乙", "甲"]
        with self.assertRaises(ValueError):
            report.align(runs)

    def test_replay_must_verify_used_scores(self):
        a = {
            "trial_id": "id",
            "reason": "run/search",
            "candidates": ["甲", "乙"],
            "best": {},
            "offered": 0,
            "verified": ["乙", "甲"],
            "before": ["甲", "乙"],
        }
        run = {"results": [a], "mode": "forward"}
        with (
            patch.object(replay, "verify_run"),
            patch.object(replay, "validate_routes"),
            self.assertRaises(ValueError),
        ):
            replay.validate([None], run, "id", "guided", "forward")
