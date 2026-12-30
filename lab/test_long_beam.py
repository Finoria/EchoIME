"""Only synthetic words, isolated ranking workers and in-memory dictionaries."""

import sqlite3
import unittest
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from lab import long_beam as beam
from lab import long_bench as bench
from lab import long_report as report
from lab import long_slots as slots
from lab.long_worker import LongWorker
from pipeline import Query
from predict import Superseded


class CompositionTests(unittest.TestCase):
    def test_reading_and_weight_filter(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("create table dict_base(id integer primary key,text,pinyin,weight)")
        db.executemany(
            "insert into dict_base(text,pinyin,weight) values(?,?,?)",
            [
                ("单", "shan", 2),
                ("单", "shan", 3),
                ("单", "dan", 5),
                ("少", "shao", 1),
                ("长", "shang", 8),
                ("商家", "shangjia", 10),
            ],
        )
        lex = SimpleNamespace(
            db=db,
            decoder=SimpleNamespace(
                readings={
                    "单": ("dan", "shan"),
                    "长": ("zhang", "chang"),
                    "少": ("shao",),
                }
            ),
        )
        self.assertEqual(beam.fragments(lex, None, "s"), ("单",))
        self.assertEqual(beam.fragments(lex, None, "d"), ("单",))
        for key in ("", "aa", "zhg", "s'"):
            with self.assertRaises(ValueError):
                beam.fragments(lex, None, key)

    def test_tree_isolates_siblings_and_collects_each_letter(self):
        model = Mock(vocab={"先": 4, "机": 5, "器": 6, "会": 7})
        model.run.return_value = np.arange(4, dtype=float)
        scores = beam.step(model, "先", ["机器", "机会"], np.array([11, 13]))
        nodes, depths, mask, targets, lookup, steps = model.run.call_args.args
        self.assertEqual(nodes.tolist(), [2, 4, 5, 6, 7])
        self.assertEqual(depths.tolist(), [0, 1, 2, 3, 3])
        self.assertEqual(mask[-1].tolist(), [True, True, True, False, True])
        self.assertEqual(mask[-2].tolist(), [True, True, True, True, False])
        self.assertEqual(targets.ravel().tolist(), [11, 13, 11, 13])
        self.assertEqual(lookup.ravel().tolist(), [3, 3, 4, 4])
        self.assertEqual(steps.tolist(), [1] * 4)
        self.assertEqual(scores.tolist(), [[0, 1], [2, 3]])

    def test_bad_boundary_shape_and_nonfinite_score(self):
        m = Mock(vocab={"甲": 3})
        for bad in (np.array([np.nan]), np.array([0.0, 0.0]), np.array([[0.0]])):
            m.run.return_value = bad
            with self.assertRaises(ValueError):
                beam.step(m, "", ["甲"], [3])
        for bad in ({}, {"甲": float("inf")}, {"甲": 1, "乙": 2}):
            m.score.return_value = bad
            with self.assertRaises(ValueError):
                beam.score(m, "", ["甲"], Event())

    def test_cancel_before_and_after_scoring(self):
        stop = Event()
        model = Mock()
        model.score.side_effect = lambda *_: stop.set()
        with self.assertRaises(Superseded):
            beam.score(model, "", ["甲"], stop)
        with self.assertRaises(Superseded):
            beam.propose(model, None, None, "xyz", "前文", set(), "join", stop)
        model.score.assert_called_once()

    def test_unavailable_vocabulary_is_skipped(self):
        model = Mock(vocab={"单": 2})
        self.assertEqual(beam.combine(model, "", ["单"], ["车"], 1, Event()), [])
        model.score.assert_not_called()
        model.run.assert_not_called()

    def test_skip_unsupported_keys(self):
        with patch.object(beam, "additions") as lookup:
            for k, left in [
                ("ss", "前"),
                ("abc", "前"),
                ("sssss", "前"),
                ("sh'j", "前"),
                ("ssd", " "),
            ]:
                self.assertEqual(
                    beam.propose(None, None, None, k, left, set(), "small", Event()),
                    ({}, ()),
                )
            lookup.assert_not_called()

    def test_complete_rescoring_reserves_whole_and_skips_duplicates(self):
        m = Mock()
        m.score.return_value = {"甲乙丙": -30, "甲乙丁": -1, "甲乙多": -2, "甲乙动": -3}
        with (
            patch.object(beam, "additions", return_value=["甲乙丙"]),
            patch.object(beam, "fragments", return_value=[]),
            patch.object(
                beam,
                "combine",
                return_value=["已有的", "甲乙动", "甲乙多", "甲乙丁", "甲乙丁"],
            ),
        ):
            kinds, best = beam.propose(
                m, None, None, "jyd", "前", {"已有的"}, "small", Event()
            )
        self.assertNotIn("已有的", kinds)
        self.assertEqual(len(kinds), 4)
        self.assertEqual(best, ("甲乙丁", "甲乙多", "甲乙丙"))
        self.assertEqual(kinds["甲乙丁"], "1+2")
        m.score.assert_called_once()

    def test_append_has_bounded_cost_and_no_mutation(self):
        page = [str(i) for i in range(24)]
        prior = {"0": 0.3}
        kinds = {"甲": "whole", "乙": "1+2", "丙": "2+1"}
        new, weights = beam.append(page, prior, kinds, tuple(kinds), "guard")
        self.assertEqual(new[:24], page)
        self.assertEqual(len(new), 27)
        self.assertEqual(prior, {"0": 0.3})
        for i, w in enumerate(kinds, 24):
            self.assertAlmostEqual(weights[w] - 0.18 * i, -1.15 if i == 24 else -1.95)
        for bad in (("甲", "甲"), ("0",), tuple("甲乙丙丁")):
            with self.assertRaises(ValueError):
                beam.append(page, prior, kinds, bad, "guard")

    def test_reserved_slots(self):
        kinds = {w: "whole" for w in "甲乙丙"} | {w: "2+2" for w in "丁戊己"}
        best = slots.split(kinds, tuple("甲乙丙"), tuple("丁甲戊"))
        self.assertEqual(best, tuple("甲乙丙丁戊"))
        self.assertEqual(slots.split(kinds, (), tuple("丁戊己")), tuple("丁戊"))
        words, weights = slots.append([], {}, kinds, best, "guard")
        self.assertEqual(words, list(best))
        self.assertAlmostEqual(weights["戊"] - 0.18 * 4, -1.95)
        with self.assertRaises(ValueError):
            slots.split(kinds, ("丁",), ())


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.w = LongWorker("guard")
        self.addCleanup(self.w.close)
        self.w.source = Mock()
        self.w.expansion = SimpleNamespace(lex=Mock(), extra=Mock())
        self.q = Query("jyc", "", ["加油车", "加油站"], {}, {})

    def test_fallback_is_atomic(self):
        original = (["加油车", "加油站"], {"加油车": 0.2})
        with (
            patch("lab.end_worker.EndWorker._shortlist", return_value=original),
            patch("lab.long_worker.propose", side_effect=ValueError),
        ):
            result = self.w._shortlist("jyc", "前", self.q, Event())
        self.assertEqual(result, original)
        self.assertEqual(self.w.composition_failures, 1)

    def test_cancelled_is_not_a_failure(self):
        with (
            patch("lab.end_worker.EndWorker._shortlist", return_value=([], {})),
            patch("lab.long_worker.propose", side_effect=Superseded),
            self.assertRaises(Superseded),
        ):
            self.w._shortlist("jyc", "前", self.q, Event())
        self.assertEqual(self.w.composition_failures, 0)

    def test_personal_and_right_context_are_not_composed(self):
        with (
            patch("lab.stable_initial.StableInitial._run") as prior,
            patch("lab.long_worker.propose") as propose,
        ):
            for kwargs in ({"after": "字"}, {"capture": {}}, {"profile": object()}):
                self.w.submit_query("jyc", "合成", self.q, **kwargs)
                self.w.pending.result(timeout=5)
            self.q.weights = {"加油车": 1}
            self.w.submit_query("jyc", "合成", self.q)
            self.w.pending.result(timeout=5)
            self.q.weights = {}
            self.q.tails = {"加油车": "在这里"}
            self.w.submit_query("jyc", "合成", self.q)
            self.w.pending.result(timeout=5)
            self.assertEqual(prior.call_count, 5)
            propose.assert_not_called()
        self.w.source.assert_not_called()


class ReplayTests(unittest.TestCase):
    def test_regression_counts_at_each_page_boundary(self):
        watch = {
            "钥匙串": (1, 2),
            "候车室": (1, 2),
            "金丝猴": (5, 7),
            "心跳包": (18, 0),
        }
        trials = [
            t
            for t in bench.inputs(bench.dataset(), "forward")
            if t.case.target in watch
        ]
        self.assertEqual({t.case.target for t in trials}, set(watch))

        def hit(t, rank):
            words = [f"候选{i}" for i in range(18)]
            if rank:
                words[rank - 1] = t.case.target
            return {
                "rank": rank,
                "first": words[0],
                "candidates": words,
                "ms": 1,
                "found": "",
                "best": {},
            }

        rows = {
            k: [hit(t, watch[t.case.target][i]) for t in trials]
            for i, k in enumerate(("base", "trial"))
        }
        results = report.metrics(trials, rows, range(len(trials)))["trial"]
        self.assertEqual([results[f"losses{n}"] for n in (1, 6, 18)], [2, 1, 1])

    def test_holdouts_and_control_coverage(self):
        data = bench.dataset()
        held = {r.group for r in data[0] if r.partition == "hold"}
        self.assertEqual(len(held), 36)
        live = bench.inputs(data, "live")
        self.assertEqual(len(live), 3804)
        self.assertTrue(held.isdisjoint(t.case.group for t in live))
        target = bench.inputs(data, "forward")
        self.assertEqual([t for t in live if bench.target(t)], target)
        self.assertEqual(len(target), 347)
        self.assertEqual(len(bench.inputs(data, "controls")), 256)

    def test_preserve_order_and_detect_changed_trace(self):
        a = {
            "original": 2,
            "existing": False,
            "candidates": ["甲", "乙"],
            "best": {},
            "found": "",
            "pool": 0,
            "trial_id": "a",
        }
        b = dict(a, best={"丁": "whole"}, candidates=["甲", "丁", "乙"])
        report.check_preserved(a, b)
        for x in (
            dict(b, candidates=["乙", "丁", "甲"]),
            dict(b, best={"甲": "whole"}),
            dict(b, original=1),
        ):
            with self.assertRaises(ValueError):
                report.check_preserved(a, x)
        with self.assertRaises(ValueError):
            report.replay([a], [dict(a, pool=2)])
