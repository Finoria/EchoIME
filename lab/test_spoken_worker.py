"""Synthetic coverage for spoken composition and conflict-only review."""

import unittest
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from lab import spoken_bench as bench
from lab import spoken_probe as probe
from lab import spoken_report as report
from lab import spoken_tail as tails
from lab import spoken_worker as worker
from pipeline import Query
from predict import Superseded, rank


class BoundaryTests(unittest.TestCase):
    def setUp(self):
        self.stop = Event()
        self.fast = Mock()
        self.model = Mock()
        self.page = ["水杯子", "随便坐"]
        self.words = [*self.page, "睡不着"]
        self.fast.score.side_effect = lambda _, xs: {
            w: -3 if w == "睡不着" else -8 for w in xs
        }
        self.raw = dict(zip(self.words, [-12, -16, -7], strict=True))
        self.model.score.side_effect = lambda _, xs: {
            w: self.raw[w[:-1]] - 1 for w in xs
        }
        self.prior = {}

    def decision(self, broad=False):
        return worker.adjust(
            self.fast,
            self.model,
            "合成",
            self.page,
            self.words,
            self.prior,
            self.raw,
            self.page[0],
            broad,
            self.stop,
        )

    def test_virtual_question_is_used_but_never_published(self):
        self.model.score.side_effect = lambda _, xs: {
            w: self.raw[w[:-1]] - (1 if w.endswith("？") else 8) for w in xs
        }
        values = worker.ending(self.model, "左", self.words, self.raw, self.stop)
        self.assertEqual(values, dict.fromkeys(self.words, -1))
        self.assertEqual(self.words, ["水杯子", "随便坐", "睡不着"])
        self.assertEqual(self.model.score.call_args.args[0], "左")

    def test_release_requires_joint_comparison(self):
        weights, reason = self.decision()
        self.assertEqual(reason, "release")
        self.assertEqual(rank(self.words, weights, self.raw)[0], "睡不着")
        self.fast.score.assert_called_once_with("合成", ["水杯子", "睡不着"])
        self.assertEqual(self.prior, {})

    def test_old_winner_stays_if_new_phrase_still_open(self):
        self.model.score.side_effect = lambda _, xs: {
            w: self.raw[w[:-1]] - (6 if w.startswith("睡") else 2) for w in xs
        }
        weights, reason = self.decision()
        self.assertEqual(reason, "keep")
        self.assertEqual(rank(self.words, weights, self.raw)[0], self.page[0])
        self.assertEqual(self.prior, {})

    def test_near_tie_and_fast_disagreement(self):
        self.raw["睡不着"] = -10.5
        self.assertEqual(self.decision()[1], "keep")
        self.raw["睡不着"] = -3
        self.fast.score.side_effect = lambda _, xs: {
            w: -9 if w == "睡不着" else -6 for w in xs
        }
        self.assertEqual(self.decision()[1], "keep")

    def test_skip_extra_calls_if_there_is_no_conflict(self):
        self.raw["水杯子"] = -2
        self.assertEqual(self.decision(), ({}, "search"))
        self.fast.score.assert_not_called()
        self.model.score.assert_not_called()

    def test_global_penalty_is_capped(self):
        self.model.score.side_effect = lambda _, xs: {
            w: self.raw[w[:-1]] - 90.0 for w in xs
        }
        weights, _ = self.decision(True)
        self.assertEqual(weights, dict.fromkeys(self.words, -1.8))
        self.assertEqual(self.prior, {})

    def test_partial_and_nonfinite_never_win(self):
        self.model.score.side_effect = None
        for bad in ({}, {"水杯子。": float("inf"), "水杯子？": -5}):
            self.model.score.return_value = bad
            with self.assertRaises(ValueError):
                worker.ending(self.model, "前", self.words[:1], self.raw, self.stop)


class TailTests(unittest.TestCase):
    def setUp(self):
        self.fast = Mock(vocab={c: i for i, c in enumerate("书包水杯桌子只能找值")})
        self.stop = Event()

    def test_two_letter_paths_remain_separate(self):
        def step(fast, ctx, heads, ids):
            if len(heads) == 2:
                return np.array([[1.0, -3.0], [-4.0, 1.0]])
            self.assertEqual(heads, ["找书", "找水", "只水", "只书"])
            return np.array([[2.0, 0.0], [0.0, 1.0], [1.0, 2.0], [0.0, 0.0]])

        with patch.object(tails.beam, "step", side_effect=step):
            choices = tails.character_tails(
                self.fast,
                "前",
                ["找", "只"],
                ["书", "水", "外"],
                ["包", "杯"],
                self.stop,
            )
        self.assertEqual(choices["找"][0], "书包")
        self.assertEqual(choices["只"][0], "水杯")
        self.assertEqual(set(choices["找"]), {"书包", "书杯", "水包", "水杯"})

    def test_cancellation_between_steps(self):
        def stop(*_):
            self.stop.set()
            return np.ones((1, 1))

        with (
            patch.object(tails.beam, "step", side_effect=stop) as infer,
            self.assertRaises(Superseded),
        ):
            tails.character_tails(self.fast, "前", ["找"], ["书"], ["包"], self.stop)
        infer.assert_called_once()

    def test_only_readable_candidates_and_no_duplicate_original(self):
        mapping = {
            "zz": ["桌子", "只值", "桌外"],
            "sb": ["书包", "水杯"],
            "s": ["书", "水"],
            "b": ["包", "杯"],
        }
        self.fast.score.side_effect = lambda _, xs: dict.fromkeys(xs, -1)
        with (
            patch.object(
                tails.beam, "fragments", side_effect=lambda _a, _b, k: mapping[k]
            ),
            patch.object(tails, "character_tails", return_value={"只值": ["书杯"]}),
        ):
            result = tails.extend(
                self.fast, None, None, "zzsb", "前", {"桌子书包"}, self.stop
            )
        self.assertEqual(
            result,
            {
                "桌子水杯": "suffix",
                "只值书包": "suffix",
                "只值水杯": "suffix",
                "只值书杯": "chars",
            },
        )
        self.assertIn(
            "前只值", [call.args[0] for call in self.fast.score.call_args_list]
        )

    def test_partial_or_noninitial_key_skips_lookup(self):
        with patch.object(tails.beam, "fragments") as lookup:
            for key, left in [
                ("xx", "前"),
                ("xiao", "前"),
                ("x'y", "前"),
                ("shjh", " "),
            ]:
                self.assertEqual(
                    tails.extend(self.fast, None, None, key, left, set(), self.stop), {}
                )
            lookup.assert_not_called()

    def test_bounded_and_request_local(self):
        base = [str(i) for i in range(29)]
        weights = {"0": -2}
        new = {str(i + 30): "suffix" for i in range(tails.LIMIT)}
        result, prior = tails.append(base, weights, new)
        self.assertEqual(len(result), 37)
        self.assertEqual(len(base), 29)
        self.assertEqual(weights, {"0": -2})
        self.assertAlmostEqual(prior["30"] - 0.18 * 29, -1.95)
        for more in ({"0": "suffix"}, new | {"extra": "chars"}):
            with self.assertRaises(ValueError):
                tails.append(base, weights, more)


class RoutingTests(unittest.TestCase):
    def setUp(self):
        self.worker = worker.SpokenWorker("mix")
        self.addCleanup(self.worker.close)
        self.worker.expansion = SimpleNamespace(lex=Mock(), extra=Mock())
        self.worker.source = Mock()
        self.q = Query("dgs", "", ["灯光师", "打官司"], {}, {})

    def test_scoped_and_right_context_routes(self):
        with (
            patch("lab.stable_initial.StableInitial._run") as normal,
            patch.object(tails, "extend") as probe,
        ):
            for kwargs in ({"after": "后"}, {"capture": {}}, {"profile": object()}):
                self.worker.submit_query("dgs", "前", self.q, **kwargs)
                self.worker.pending.result(timeout=5)
            self.q.weights = {"灯光师": 0.2}
            self.worker.submit_query("dgs", "前", self.q)
            self.worker.pending.result(timeout=5)
            self.q.weights = {}
            self.q.tails = {"灯光师": "来了"}
            self.worker.submit_query("dgs", "前", self.q)
            self.worker.pending.result(timeout=5)
            self.assertEqual(normal.call_count, 5)
            probe.assert_not_called()
            self.worker.source.assert_not_called()

    def test_errors_recover_whole_original_page(self):
        base = (self.q.words, {})
        with (
            patch.object(worker.EndWorker, "_shortlist", return_value=base),
            patch.object(worker.previous, "fast_choice", return_value=("search", None)),
            patch.object(worker.phrase, "choose", return_value=({}, (), 0, "search")),
            patch.object(tails, "extend", side_effect=ValueError),
        ):
            self.assertEqual(
                self.worker._shortlist("dgs", "合成", self.q, Event()), base
            )
            self.assertEqual(self.worker.failures, 1)

    def test_superseded_stops_without_recovery(self):
        stop = Event()
        stop.set()
        with (
            patch.object(worker.EndWorker, "_shortlist", return_value=([], {})),
            self.assertRaises(Superseded),
        ):
            self.worker._shortlist("dgs", "合成", self.q, stop)
        self.assertEqual(self.worker.failures, 0)


class EvaluationTests(unittest.TestCase):
    def test_diagnostic_reflects_furthest_stage_only(self):
        stats = {
            "available": {"甲", "乙", "丙", "丁"},
            "tested": {"乙", "丙", "丁"},
            "proposal": {"丙词组", "丁词组"},
            "final": {"丁词组"},
        }
        self.assertEqual(
            [probe.classify(w + "词组", stats) for w in "甲乙丙丁戊"],
            ["head", "suffix", "budget", "rank", "absent"],
        )
        self.assertEqual(probe.classify("甲词组", None), "skip")

    def test_holdouts_and_unseen_endings(self):
        data = bench.dataset()
        held = {r.group for r in data[0] if r.partition == "hold"}
        ts = bench.inputs(data, "forward")
        sets = report.subsets(data, ts)
        live = bench.inputs(data, "live")
        self.assertEqual((len(ts), len(live), len(held)), (603, 4572, 36))
        self.assertTrue(held.isdisjoint(t.case.group for t in live))
        self.assertEqual((len(sets["mid"]), len(sets["end"])), (80, 48))
        self.assertTrue(all(not t.case.after for t in live[-384:]))
        self.assertEqual(len(sets["watch"]), 8)

    def test_hidden_ending_may_not_become_right_context(self):
        lines = (bench.ROOT / "spoken_fresh.txt").read_text("utf8").splitlines()
        with self.assertRaises(ValueError):
            bench.scenes([lines[0].replace(" - ", " 明天 "), *lines[1:]])

    def test_release_cannot_reorder_other_words(self):
        original = {
            "trial_id": "test",
            "first": "甲",
            "reason": "keep",
            "best": {"丁": "whole"},
            "candidates": ["甲", "丁", "乙"],
        }
        released = dict(
            original, reason="release", first="丁", candidates=["丁", "甲", "乙"]
        )
        runs = {k: [original] for k in bench.PLANS}
        runs["duel"] = [released]
        report.align([None], runs)
        with self.assertRaises(ValueError):
            runs["duel"] = [dict(released, first="乙", candidates=["乙", "甲", "丁"])]
            report.align([SimpleNamespace(case=SimpleNamespace(group="test"))], runs)
