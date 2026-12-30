"""Regression tests for paired controls, selection, score bounds and report integrity."""

import unittest
from dataclasses import replace
from threading import Event
from unittest.mock import Mock

from lab import pair_bench as bench
from lab import pair_report as report
from lab.expand import penalty
from lab.initial_right import rerank
from lab.pair_rank import relaxed, rescue
from lab.scene_bench import fingerprint
from lab.scene_set import parse, trials_for
from predict import Superseded, rank


class PairTests(unittest.TestCase):
    def setUp(self):
        self.a = parse("run D900 试试 钢笔/gang.bi 书写")
        self.b = parse("run D901 试试 锅巴/guo.ba 的味道")
        self.t = [trials_for(r, "word")[1] for r in (self.a, self.b)]

    def test_opposite_controls(self):
        self.assertEqual(list(bench.contrast([self.a, self.b])), ["right"])
        b = replace(self.b, before="欢迎", after=self.a.after)
        self.assertEqual(list(bench.contrast([self.a, b])), ["left"])
        for change in (
            {"before": "也试试"},
            {"after": ""},
            {"after": "书写"},
            {"partition": "hold"},
            {"primary": self.a.primary},
        ):
            with self.assertRaises(ValueError):
                list(bench.contrast([self.a, replace(self.b, **change)]))
        with self.assertRaises(ValueError):
            list(bench.contrast([self.a]))
        with self.assertRaises(ValueError):
            list(bench.contrast([self.a, self.b] * 2))

    def test_unobservable_right_changes_rejected(self):
        with self.assertRaises(ValueError):
            list(
                bench.contrast(
                    [
                        replace(self.a, after="这几个字好"),
                        replace(self.b, after="这几个字坏"),
                    ]
                )
            )

    def test_holdouts_and_form_alignment(self):
        data = bench.dataset()
        s, t, labels, c, _ = data
        held = {r.group for r in s if r.partition == "hold"}
        self.assertEqual(len(held), 36)
        self.assertEqual((len(t), len(c)), (932, 1864))
        self.assertFalse(held.intersection(e.case.group for e in t + c))
        off = bench.masked(data)
        self.assertEqual(len(off), 96)
        self.assertTrue(all(not e.case.after for e in off))
        self.assertTrue(
            all(e.case.after for e, g in zip(t, labels, strict=True) if g == "right")
        )
        self.assertEqual(sum(bool(e.equivalents) for e in t[-192:]), 5)
        self.assertEqual(sum(bool(e.intents) for e in t[-192:]), 7)

    def test_switch_is_not_accuracy(self):
        a = {"first": "钢笔", "rank": 1, "candidates": ["钢笔", "锅巴"]}
        b = {"first": "广播", "rank": 2, "candidates": ["广播", "锅巴"]}
        result = report.pairs(self.t, [a, b])
        self.assertEqual(
            result, {"pairs": 1, "both1": 0, "both6": 1, "switch": 1, "prefer": 1}
        )
        self.assertEqual(
            report.pairs(
                self.t, [a, dict(b, candidates=["钢笔", "锅巴"], first="钢笔")]
            )["prefer"],
            0,
        )
        with self.assertRaises(ValueError):
            report.pairs(self.t, [a])

    def test_stage_subdivision(self):
        def stage(source, sel, pos):
            return report.stage({"source": source, "selected": sel, "rank": pos})

        self.assertEqual(stage("missing", False, 0), "查词未找到")
        self.assertEqual(stage("supplement", False, 0), "快筛未入选")
        self.assertEqual(stage("original", True, 0), "精排未进首页")
        self.assertEqual(stage("original", True, 6), "首页其余")
        self.assertEqual(stage("original", True, 1), "首选")

    def test_invalid_trace(self):
        t = self.t[0]
        r = {
            "trial_id": fingerprint([t]),
            "candidates": ["钢笔"],
            "rank": 1,
            "first": "钢笔",
            "ms": 1,
            "state": "append",
            "added": 2,
            "original": 18,
            "rescued": 0,
            "picked": False,
            "source": "original",
            "probes": 0,
            "selected": True,
        }

        def check(**kw):
            run = {
                "manifest": "x",
                "variant": "two",
                "mode": "forward",
                "results": [dict(r, **kw)],
            }
            bench.validate([t], run, "x", "two", "forward")

        check()
        for kw in (
            {"source": "missing"},
            {"rescued": 1},
            {"selected": False},
            {"probes": 1},
            {"picked": True},
            {"added": 3},
            {"trial_id": "x"},
            {"rank": 0},
        ):
            with self.assertRaises(ValueError):
                check(**kw)

    def test_blank_mask_must_preserve_preselection(self):
        r = dict.fromkeys(report.TRACE, 0)
        a = dict(
            r,
            candidates=["钢笔", "锅巴"],
            rank=1,
            first="钢笔",
            ms=1,
            state="append",
            selected=True,
        )
        b = dict(a, rank=2)
        self.assertEqual(
            report.check_masked(self.t, [a, b], [a, b])["blank"]["both1"], 0
        )
        with self.assertRaises(ValueError):
            report.check_masked(self.t, [a, b], [a, dict(b, selected=False)])
        with self.assertRaises(ValueError):
            report.check_masked(
                self.t, [a, b], [a, dict(b, candidates=["锅巴", "钢笔"])]
            )


class RescueTests(unittest.TestCase):
    def setUp(self):
        self.words = ["前面", "后面"]
        self.pool = [*self.words, "花瓶", "花盆", "花瓣", "花盘", "红牌", "黄牌"]
        self.fast = Mock()
        self.stop = Event()
        self.priors = {"前面": 0.2}

    def call(self, **kw):
        params = {
            "words": self.words,
            "weights": self.priors,
            "key": "hp",
            "ctx": "我买了",
            "after": "插花用",
            "pool": self.pool,
            "raw": dict.fromkeys(self.pool, -2.0),
            "fast": self.fast,
            "stop": self.stop,
            "use_suffix": True,
        }
        params.update(kw)
        return rescue(**params)

    def test_exact_budget_and_suffix_not_committed(self):
        self.fast.score.side_effect = lambda ctx, words: {
            w: -2 if w.startswith("黄牌") else -10 for w in words
        }
        base, _, n = self.call(use_suffix=False)
        self.fast.score.assert_not_called()
        words, weights, k = self.call()
        self.assertEqual((n, k), (6, 6))
        self.assertEqual(base[:2], words[:2])
        self.assertEqual(len(words), 6)
        self.assertEqual(words[2], "黄牌")
        self.assertNotIn("黄牌", base)
        self.assertTrue(set(words) <= set(self.pool))
        self.assertEqual(self.priors, {"前面": 0.2})
        self.assertEqual(self.words, ["前面", "后面"])
        self.assertAlmostEqual(weights["黄牌"], 0.36 - penalty(7, True))
        self.assertTrue(
            all(x.endswith("插花") for x in self.fast.score.call_args.args[1])
        )

    def test_no_intervention_outside_gate(self):
        for args in (
            {"after": ""},
            {"key": "abc"},
            {"pool": self.words},
            {"words": ["甲"] * 24},
        ):
            self.assertEqual(self.call(**args)[2], 0)
        self.fast.score.assert_not_called()

    def test_score_volume_bound_and_finalist_limit(self):
        pool = ["花" + chr(0x4E00 + i) for i in range(220)]
        self.fast.score.side_effect = lambda ctx, words: dict.fromkeys(words, -1.0)
        words, _, n = self.call(
            pool=pool, words=pool[:23], raw=dict.fromkeys(pool, -1.0)
        )
        self.assertEqual((n, len(words)), (96, 24))
        self.assertEqual(words[:23], pool[:23])
        self.assertEqual(len(self.fast.score.call_args.args[1]), 96)

    def test_nonfinite_partial_duplicate_and_missing(self):
        for params in ({"pool": self.pool * 2}, {"raw": {}}, {"pool": self.pool[1:]}):
            with self.assertRaises(ValueError):
                self.call(**params)
        for bad in (
            {},
            dict.fromkeys([x + "插花" for x in self.pool[2:]], float("nan")),
        ):
            self.fast.score.return_value = bad
            with self.assertRaises(ValueError):
                self.call()

    def test_cancellation_before_and_after(self):
        self.stop.set()
        with self.assertRaises(Superseded):
            self.call()
        self.fast.score.assert_not_called()
        self.stop.clear()
        self.fast.score.side_effect = lambda *_: self.stop.set()
        with self.assertRaises(Superseded):
            self.call()

    def test_relaxed_only_changes_saturated_scores(self):
        words = list("甲乙丙丁戊")
        scores = dict.fromkeys(words, -1.0)
        priors = {"甲": 0.5}
        joint = [-4, -2, -10, -10, -10]
        baseline, median = rerank(rank, words, priors, scores, joint, 5)
        changed, ref = relaxed(rank, words, priors, scores, joint, 5)
        self.assertEqual((baseline[0], changed[0], median, ref), ("甲", "乙", -9, -9))
        mild = [-4, -3, -5, -6, -7]
        self.assertEqual(
            rerank(rank, words, priors, scores, mild, 4),
            relaxed(rank, words, priors, scores, mild, 4),
        )
        self.assertEqual(priors, {"甲": 0.5})
        with self.assertRaises(ValueError):
            relaxed(rank, words, priors, scores, mild, 0)
