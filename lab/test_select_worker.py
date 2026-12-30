"""Offline tests for r153. All strings and scores are synthetic."""

import unittest
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from lab import select_bench as runner
from lab import select_report as report
from lab import select_strict as strict
from lab import select_worker as worker
from pipeline import Query
from predict import Superseded


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.stop = Event()
        self.fast = Mock()
        self.words = ["黄瓜汤", "火锅店", "小"]

    def test_requires_both_a_lead_and_plausibility(self):
        for a, b, skip in [
            (-4, -6, True),
            (-4, -5, False),
            (-14, -19, False),
            (-4, -4, False),
        ]:
            self.fast.score.return_value = dict(
                zip(self.words[:2], [a, b], strict=True)
            )
            self.assertEqual(
                worker.confident(self.fast, "前", 3, self.words, self.stop), skip
            )
            self.fast.score.assert_called_with("前", self.words[:2])

    def test_four_letter_margin_is_per_character(self):
        words = ["今天回家", "今天下雨"]
        self.fast.score.return_value = {words[0]: -4, words[1]: -6}
        self.assertFalse(worker.confident(self.fast, "前", 4, words, self.stop))

    def test_stricter_margin_does_not_change_original_review(self):
        self.fast.score.return_value = {"黄瓜汤": -3, "火锅店": -5.1}
        self.assertTrue(worker.confident(self.fast, "前", 3, self.words, self.stop))
        self.assertFalse(strict.confident(self.fast, "前", 3, self.words, self.stop))
        self.assertEqual(
            worker.vote.fast_choice(self.fast, "前", self.words, self.stop),
            ("review", "黄瓜汤"),
        )
        self.fast.score.return_value = {"黄瓜汤": -3, "火锅店": -6}
        self.assertTrue(strict.confident(self.fast, "前", 3, self.words, self.stop))

    def test_no_decision_from_a_lone_option(self):
        self.assertFalse(
            worker.confident(self.fast, "前", 3, self.words[1:], self.stop)
        )
        self.fast.score.assert_not_called()

    def test_cancel_or_invalid_score(self):
        for bad in ({}, {"黄瓜汤": -2, "火锅店": float("nan")}):
            self.fast.score.return_value = bad
            with self.assertRaises(ValueError):
                worker.confident(self.fast, "前", 3, self.words, self.stop)
        self.stop.set()
        with self.assertRaises(Superseded):
            worker.confident(self.fast, "前", 3, [], self.stop)


class CompositionTests(unittest.TestCase):
    def setUp(self):
        self.stop = Event()
        self.fast = Mock(vocab={ch: i for i, ch in enumerate("打看打球赛水杯子新文书")})

    @staticmethod
    def score(_, left, paths, ids):
        return np.ones((len(paths), len(ids)))

    def follow(self, dictionary, first, last):
        return worker.follow(
            self.fast, "前", ["打", "看"], dictionary, first, last, False, self.stop
        )

    def test_shared_tree_never_crosses_dictionary_readings(self):
        with patch.object(worker.beam, "step", side_effect=self.score) as step:
            out = self.follow(["球赛", "水杯"], [], [])
        self.assertEqual(step.call_count, 2)
        self.assertEqual(set(out), {"打球赛", "看球赛", "打水杯", "看水杯"})
        self.assertEqual(out["打球赛"], ("suffix", "打"))

    def test_only_independent_readings_can_pair_freely(self):
        with patch.object(worker.beam, "step", side_effect=self.score):
            out = self.follow(["球赛", "水杯"], ["球"], ["子", "赛"])
        self.assertIn("打球子", out)
        self.assertNotIn("打水子", out)
        self.assertNotIn("打球杯", out)
        self.assertEqual(out["看球赛"][0], "suffix")
        self.assertEqual(out["看球子"][0], "chars")

    def test_independent_pairs_without_dictionary(self):
        with patch.object(worker.beam, "step", side_effect=self.score):
            self.assertEqual(set(self.follow([], ["文"], ["书"])), {"看文书", "打文书"})
            self.assertEqual(self.follow([], [], ["书"]), {})
            self.assertEqual(self.follow([], ["文"], []), {})

    def test_cancel_between_depths(self):
        def cancel(*args):
            self.stop.set()
            return self.score(*args)

        with (
            patch.object(worker.beam, "step", side_effect=cancel) as step,
            self.assertRaises(Superseded),
        ):
            self.follow(["球赛"], ["水"], ["杯"])
        self.assertEqual(step.call_count, 1)

    def test_slots_are_bounded_and_not_all_from_one_head(self):
        proposal = {
            f"{n}{i}上": ("suffix", str(n)) for n in range(5) for i in range(12)
        }
        self.fast.score.return_value = {w: -i for i, w in enumerate(proposal)}
        best = worker.pack(self.fast, "左", proposal, self.stop)
        self.assertEqual(len(best), 8)
        self.assertEqual([w[0] for w in list(best)[:4]], list("0123"))

    def test_single_character_fallback_excludes_existing_and_unknown_words(self):
        def fragments(lex, other, key):
            return {"kg": ["看球", "看外"], "s": ["赛", "水"], "k": [], "gs": []}.get(
                key, []
            )

        self.fast.score.side_effect = lambda c, x: dict.fromkeys(x, -2)
        with (
            patch.object(worker.beam, "step", side_effect=self.score),
            patch.object(worker.beam, "fragments", side_effect=fragments),
        ):
            result = worker.extend(
                self.fast, None, None, "kgs", "合成", {"看球赛"}, self.stop, True
            )
        self.assertEqual(result, {"看球水": "suffix"})


class InputBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.w = worker.SelectWorker("auto")
        self.addCleanup(self.w.close)
        self.w.source = Mock()
        self.w.expansion = SimpleNamespace(lex=Mock(), extra=Mock())
        self.q = Query("dgs", "", ["灯光师", "打官司"], {}, {})

    def test_unscoped_only(self):
        with (
            patch("lab.stable_initial.StableInitial._run") as normal,
            patch.object(worker, "confident") as decision,
        ):
            for kwargs in ({"after": "后"}, {"capture": {}}, {"profile": object()}):
                self.w.submit_query("dgs", "前", self.q, **kwargs)
                self.w.pending.result(timeout=5)
            for weights, tails in [({"灯光师": 0.1}, {}), ({}, {"打官司": "了"})]:
                self.q.weights, self.q.tails = weights, tails
                self.w.submit_query("dgs", "前", self.q)
                self.w.pending.result(timeout=5)
            self.assertEqual(normal.call_count, 5)
            decision.assert_not_called()
            self.w.source.assert_not_called()

    def run_page(self):
        with (
            patch.object(
                worker.EndWorker, "_shortlist", return_value=(self.q.words, {})
            ),
            patch.object(worker.vote, "fast_choice", return_value=("search", None)),
            patch.object(worker.phrase, "choose", return_value=({}, (), 0, "search")),
        ):
            return self.w._shortlist("dgs", "合成", self.q, Event())

    def test_no_extra_lookup_on_confident_lead(self):
        self.w.phrase_trace = Mock()
        with (
            patch.object(worker, "confident", return_value=True),
            patch.object(worker, "extend") as extra,
        ):
            result = self.run_page()
        self.assertEqual(result, (self.q.words, {}))
        self.assertEqual(self.w.phrase_trace.call_args.args[-1], "skip/search")
        extra.assert_not_called()
        self.w.source.assert_not_called()

    def test_bad_backend_returns_page_but_cancel_propagates(self):
        with (
            patch.object(worker, "confident", return_value=False),
            patch.object(worker, "extend", side_effect=ValueError),
        ):
            self.assertEqual(self.run_page(), (self.q.words, {}))
        with (
            patch.object(worker, "confident", side_effect=Superseded),
            self.assertRaises(Superseded),
        ):
            self.run_page()
        self.assertEqual(self.w.failures, 1)


class ReplayTests(unittest.TestCase):
    def test_followup_rejects_wrong_route_even_with_same_candidate(self):
        r = {
            "trial_id": "id",
            "reason": "search",
            "best": {},
            "offered": 0,
            "candidates": ["甲"],
        }
        runs = {"duel": [r], "tail": [r], "strict": [dict(r, reason="run/search")]}
        report.check_strict([{"lead": -3, "gap": 0.7}], runs)
        with self.assertRaises(ValueError):
            report.check_strict([{"lead": -3, "gap": 1.0}], runs)
        runs["strict"] = [dict(r, reason="skip/search")]
        report.check_strict([{"lead": -3, "gap": 1.0}], runs)

    def test_confidence_replay_uses_only_measured_candidates(self):
        signals = [None, {"lead": -4.6, "gap": 0.65}, {"lead": -4.7, "gap": 4.0}]

        def hit(i, ok):
            return {
                "trial_id": str(i),
                "candidates": ["甲" if ok else "乙"],
                "rank": int(ok),
            }

        runs = {
            "duel": [hit(i, False) for i in range(3)],
            "tail": [hit(i, True) for i in range(3)],
            "gate": [hit(i, i != 1) for i in range(3)],
        }
        grid = report.simulate(signals, runs, range(3))
        self.assertEqual(grid[1]["margin"], 0.65)
        self.assertEqual(
            (grid[1]["skipped"], grid[1]["hit6"], grid[1]["loss6"]), (1, 2, 1)
        )
        self.assertEqual((grid[2]["skipped"], grid[2]["hit1"]), (0, 3))
        runs["gate"][1] = hit(1, True)
        with self.assertRaises(ValueError):
            report.simulate(signals, runs, range(3))

    def test_continuations_stay_outside_queries(self):
        lines = (
            Path(runner.__file__)
            .with_name("select_fresh.txt")
            .read_text("utf8")
            .splitlines()
        )
        fresh, labels = runner.scenes(lines)
        self.assertEqual(labels.count("mid"), 80)
        self.assertTrue(all(not r.after for r in fresh))
        changed = [
            s.rsplit(" ", 1)[0] + " 隐藏" if k == "mid" else s
            for s, k in zip(lines, labels, strict=True)
        ]
        self.assertEqual(runner.scenes(changed), (fresh, labels))
        for bad in (
            lines[1:],
            lines[::-1],
            changed[:-1] + [changed[-1].replace(" 隐藏", " -")],
        ):
            with self.assertRaises(ValueError):
                runner.scenes(bad)

    def test_gate_must_match_independent_full_trace_and_order(self):
        def row(reason):
            return {
                "trial_id": "id",
                "candidates": ["甲", "乙"],
                "best": {},
                "offered": 0,
                "reason": reason,
            }

        runs = {
            name: [row("search" if name in ("duel", "tail") else "run/search")]
            for name in runner.PLANS
        }
        report.align(runs)
        runs["auto"][0]["reason"] = "skip/search"
        with self.assertRaises(ValueError):
            report.align(runs)
        runs["gate"][0]["reason"] = "skip/search"
        report.align(runs)
        runs["auto"][0]["candidates"].reverse()
        with self.assertRaises(ValueError):
            report.align(runs)

    def test_trace_rejects_extra_slots_on_skip(self):
        ts = [
            SimpleNamespace(case=SimpleNamespace(form="initial", key="dgs", after=""))
        ]
        row = {"best": {"打官司": "chars"}, "offered": 1, "reason": "skip/search"}
        with self.assertRaises(ValueError):
            worker.validate_routes(ts, [row], "auto")
        row.update(best={}, offered=0)
        with self.assertRaises(ValueError):
            worker.validate_routes(ts, [row], "wide")
