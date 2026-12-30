"""Regression tests for matched initials without reading any personal input."""

import unittest
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

from feedback import Pace
from lab import phrase_bench as bench
from lab import phrase_probe as probe
from lab import phrase_report as report
from lab import phrase_vote as vote
from lab import phrase_worker as worker
from pipeline import Query
from predict import Superseded, rank


class FilterTests(unittest.TestCase):
    def setUp(self):
        self.words = ["灯光师", "打官司", "大公司"]
        self.model = Mock()
        self.stop = Event()

    def test_lead_requires_both_absolute_and_relative_evidence(self):
        for scores, reason in [
            ((-12, -14.1, -15), "lead"),
            ((-12, -13.8, -19), ""),
            ((-16, -21, -25), ""),
        ]:
            self.model.score.return_value = dict(zip(self.words, scores, strict=True))
            self.assertEqual(
                worker.lead_reason(self.model, "前", self.words, self.stop), reason
            )

    def test_short_prefix_does_not_count_as_full_match(self):
        self.assertEqual(
            worker.lead_reason(self.model, "前", ["的", "灯光", "灯光师"], self.stop),
            "partial",
        )
        self.model.score.assert_not_called()

    def test_common_score_scale_preserves_order(self):
        self.model.score.return_value = {
            "灯光师": -12,
            "打官司": -17,
            "大公司": -9,
            "大概是": -10.5,
            "德国式": -11,
            "大锅烧": -7,
        }
        more = ("大概是", "德国式", "大锅烧")
        got = worker.supported(self.model, "前", [*self.words, "的"], more, self.stop)
        self.assertEqual(got, ("大概是", "大锅烧"))
        self.model.score.assert_called_once_with("前", [*self.words, *more])

    def test_lead_skips_the_expensive_source(self):
        self.model.score.return_value = dict(
            zip(self.words, [-8, -14, -16], strict=True)
        )
        source = Mock()
        got = worker.choose(
            self.model, None, source, "dgs", "左", self.words, "both", self.stop
        )
        self.assertEqual(got, ({}, (), 0, "lead"))
        source.assert_not_called()

    def test_four_uses_shared_budget_without_three_letter_penalties(self):
        kinds = {w: "2+2" for w in ("实用工具", "使用工具", "商业格局")}
        with patch.object(
            worker.beam, "propose", return_value=(kinds, tuple(kinds))
        ) as p:
            got = worker.choose(
                self.model, None, Mock(), "sygj", "左", ["实验工具"], "both", self.stop
            )
        self.assertEqual(got, (kinds, tuple(kinds), 3, "search"))
        self.assertEqual(p.call_args.args[-2], "join")
        self.model.score.assert_not_called()

    def test_cancelled_review_does_not_open_source(self):
        source = Mock()

        def cancel(*_):
            self.stop.set()
            return dict.fromkeys(self.words, -9)

        self.model.score.side_effect = cancel
        with self.assertRaises(Superseded):
            worker.choose(
                self.model, None, source, "dgs", "左", self.words, "both", self.stop
            )
        source.assert_not_called()


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.w = worker.PhraseWorker("both")
        self.addCleanup(self.w.close)
        self.w.expansion = SimpleNamespace(lex=Mock(), extra=Mock())
        self.w.source = Mock()
        self.q = Query("dgs", "", ["灯光师", "打官司"], {}, {})

    def test_missing_scores_fall_back_to_unmodified_page(self):
        original = (list(self.q.words), {"灯光师": 0.4})
        self.w.fast = Mock()
        self.w.fast.score.return_value = {"灯光师": -7}
        with patch.object(worker.EndWorker, "_shortlist", return_value=original):
            received = self.w._shortlist("dgs", "合成", self.q, Event())
        self.assertEqual(received, original)
        self.assertEqual(self.w.failures, 1)
        self.w.source.assert_not_called()

    def test_scoped_right_and_learning_paths_avoid_composition(self):
        with (
            patch("lab.stable_initial.StableInitial._run") as base,
            patch.object(worker, "choose") as compose,
        ):
            for kwargs in ({"after": "了"}, {"capture": {}}, {"profile": object()}):
                self.w.submit_query("dgs", "前文", self.q, **kwargs)
                self.w.pending.result(timeout=5)
            self.q.weights = {"灯光师": 1}
            self.w.submit_query("dgs", "前文", self.q)
            self.w.pending.result(timeout=5)
            self.q.weights = {}
            self.q.tails = {"灯光师": "来了"}
            self.w.submit_query("dgs", "前文", self.q)
            self.w.pending.result(timeout=5)
            self.assertEqual(base.call_count, 5)
            compose.assert_not_called()
            self.w.source.assert_not_called()

    def test_cancel_during_review_does_not_publish_stale_result(self):
        entered, release = Event(), Event()
        self.addCleanup(release.set)
        self.w.model = Mock()
        self.w.model.score.side_effect = lambda _, words: dict.fromkeys(words, -4)
        self.w.fast = Mock()
        self.w.expansion.lex.decoder.syllables = set()

        def block(*args):
            entered.set()
            if not release.wait(5):
                raise TimeoutError
            return {}, (), 0, "lead"

        with (
            patch.object(
                worker.EndWorker, "_shortlist", return_value=(self.q.words, {})
            ),
            patch.object(worker, "choose", side_effect=block),
        ):
            self.w.submit_query("dgs", "前文", self.q)
            self.assertTrue(entered.wait(3))
            pending = self.w.pending
            barrier = self.w.suspend()
            release.set()
            pending.result(timeout=5)
            barrier.result(timeout=5)
        self.assertIsNone(self.w.poll())
        self.assertIsNone(self.w.poll_order())
        self.assertIsNone(self.w.fast)
        self.assertEqual(self.w.failures, 0)


class VoteTests(unittest.TestCase):
    def setUp(self):
        self.first = ["灯光师", "打官司"]
        self.words = [*self.first, "大公司", "大概是"]
        self.logits = dict(zip(self.words, [-8, -12, -3, -4], strict=True))
        self.w = vote.VoteWorker()
        self.addCleanup(self.w.close)
        self.w.model = Mock()
        self.w.model.score.return_value = self.logits
        self.w.fast = Mock()
        self.w.expansion = SimpleNamespace(
            lex=SimpleNamespace(decoder=SimpleNamespace(syllables=set())), extra=Mock()
        )

    def test_two_votes_restore_only_original_first(self):
        before = rank(self.words, {}, self.logits)
        prior = {}
        fixed, reason = vote.protect(
            self.first, self.words, prior, self.logits, self.first[0]
        )
        self.assertEqual(reason, "keep")
        self.assertEqual(prior, {})
        self.assertEqual(
            rank(self.words, fixed, self.logits),
            [self.first[0], *[w for w in before if w != self.first[0]]],
        )

    def test_do_not_restore_when_models_disagree(self):
        self.assertEqual(
            vote.protect(self.first, self.words, {}, self.logits, self.first[1]),
            ({}, "review"),
        )

    def test_do_not_boost_existing_lead(self):
        self.logits[self.first[0]] = -1
        self.assertEqual(
            vote.protect(self.first, self.words, {}, self.logits, self.first[0]),
            ({}, "review"),
        )

    def test_shared_scoring_and_cache_clear(self):
        self.w.fast.score.return_value = dict(zip(self.first, [-8, -13], strict=True))
        q = Query("dgs", "", self.first, {}, {})
        extras = {w: "whole" for w in self.words[2:]}
        self.w.phrase_trace = Mock()
        with (
            patch.object(worker.EndWorker, "_shortlist", return_value=(self.first, {})),
            patch.object(
                worker, "choose", return_value=(extras, tuple(extras), 2, "search")
            ),
        ):
            self.w.submit_query("dgs", "合成", q, mode=Pace("均衡", defer=True))
            self.w.pending.result(timeout=5)
        self.w.model.score.assert_called_once_with("合成", self.words)
        self.assertEqual(self.w.poll()[0][0], self.first[0])
        self.w.phrase_trace.assert_called_once_with(extras, tuple(extras), 2, "keep")
        self.assertEqual(q.weights, {})
        self.w.purge().result(timeout=5)
        self.assertFalse(self.w.cache.rows)

    def test_cancelled_final_scoring_does_not_cache(self):
        stop = Event()

        def cancel(*_):
            stop.set()
            return self.logits

        self.w.model.score.side_effect = cancel
        with self.assertRaises(Superseded):
            self.w.final_scores("前文", self.words, stop)
        self.assertFalse(self.w.cache.rows)

    def test_ordinary_trace_is_independent_of_phrase_trace(self):
        ordinary = []
        self.w.observe = lambda state, original, added: ordinary.append(
            (state, original, added)
        )
        self.w.phrase_trace = lambda kinds, best, n, reason: self.fail(
            "unexpected phrase trace"
        )
        with patch("echo_dual.Background._run") as regular:
            self.w.submit_query(
                "deng", "合成", Query("deng", "", ["灯", "等"], {}, {}), after="后文"
            )
            self.w.pending.result(timeout=5)
            regular.assert_called_once()
        self.assertEqual(ordinary, [("bypass", 0, 0)])


class DatasetTests(unittest.TestCase):
    def test_probe_distinguishes_missing_parts_from_filtered_combinations(self):
        fragments = [(2, {"交给"}, {"老师", "律师"})]
        self.assertEqual(probe.classify("交给律师", [], set(), [], fragments), "pruned")
        self.assertEqual(
            probe.classify("交给律师", [], {"交给律师"}, [], fragments), "cut"
        )
        self.assertEqual(probe.classify("交给家人", [], set(), [], fragments), "absent")
        self.assertEqual(
            probe.classify("交给老师", ["交给老师"], set(), [], fragments), "original"
        )
        self.assertEqual(
            probe.classify("交给老师", [], {"交给老师"}, ["交给老师"], fragments),
            "added",
        )

    def test_same_key_and_left_context_are_both_required(self):
        lines = (bench.ROOT / "phrase_pairs.txt").read_text("utf8").splitlines()
        for patch_line in (
            lines[0],
            lines[2],
            lines[1].replace("run ", "hold "),
            lines[1][:-1] + "后",
        ):
            with self.assertRaises(ValueError):
                bench.pairs([lines[0], patch_line, *lines[2:]])

    def test_fresh_and_original_partitions(self):
        data = bench.dataset()
        seen = {r.group for r in data[0] if r.partition == "hold"}
        self.assertEqual(len(seen), 36)
        live = bench.inputs(data, "live")
        self.assertEqual(len(live), 4188)
        self.assertTrue(seen.isdisjoint(t.case.group for t in live))
        trials = bench.inputs(data, "forward")
        self.assertEqual(len(trials), 475)
        ids = report.groups(trials)
        self.assertEqual(len(ids["watch"]), 4)
        self.assertEqual(len(ids["new"]), 128)
        for group in report.PAIR_GROUPS:
            xs = [trials[i].case for i in ids[group]]
            for a, b in zip(xs[::2], xs[1::2], strict=True):
                self.assertEqual(a.key, b.key)
                self.assertNotEqual(a.target, b.target)
                self.assertNotEqual(a.before, b.before)

    def test_held_candidate_order_and_route_are_verified_separately(self):
        a = {
            "candidates": ["甲", "乙"],
            "trial_id": "x",
            "best": {},
            "reason": "partial",
            "offered": 0,
        }
        report.check_order(
            a, dict(a, candidates=["甲", "丙", "乙"], best={"丙": "whole"})
        )
        with self.assertRaises(ValueError):
            report.check_order(a, dict(a, candidates=["乙", "甲"]))
        with self.assertRaises(ValueError):
            report.replay([a], [dict(a, reason="lead")])
