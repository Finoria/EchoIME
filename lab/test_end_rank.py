"""Sentence-end scoring, replay partitions, and guard tests. Synthetic input only."""

import unittest
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

from feedback import Pace
from lab import end_bench as bench
from lab import end_rank as model
from lab import end_report as report
from lab.end_worker import EndWorker
from lab.scene_bench import fingerprint
from lab.scene_set import parse, trials_for
from pipeline import Query
from predict import Superseded


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.base = ["松鼠", "随时"]
        self.pool = [*self.base, "山水", "石狮", "树梢", "双手", "生疏", "首饰"]
        self.fast = Mock()
        self.stop = Event()

    def choose(self, plan="lift", **kw):
        args = {
            "key": "ss",
            "after": "",
            "words": self.base,
            "pool": self.pool,
            "raw": dict.fromkeys(self.pool, -4.0),
            "fast": self.fast,
            "stop": self.stop,
        }
        args.update(kw)
        return model.extras(plan, **args)

    def test_empty_context_only_for_rejected_words(self):
        batches = []

        def score(left, words):
            # Save the order at call time. The selector then reorders its private list.
            batches.append((left, tuple(words)))
            return {w: -12 if w == "首饰" else -4 for w in words}

        self.fast.score.side_effect = score
        raw, _ = self.choose("raw")
        clip, _ = self.choose("clip")
        self.fast.score.assert_not_called()
        self.assertEqual(clip, raw)
        four, n = self.choose()
        self.assertEqual((len(four), n), (4, 6))
        self.assertEqual(batches, [("", tuple(self.pool[2:]))])
        self.assertNotEqual(four[0], raw[0])
        self.assertEqual(four[0][0], "首饰")
        one, n2 = self.choose("one")
        self.assertEqual((one, n2), (four[:1], n))

    def test_clipping_is_separate_from_neutral_baseline(self):
        raw = dict.fromkeys(self.pool, -40.0)
        raw["生疏"] = -13.0
        a, _ = self.choose("clip", raw=raw)
        b, _ = self.choose("raw", raw=raw)
        self.assertEqual(a[0][0], "山水")
        self.assertEqual(b[0][0], "生疏")
        self.fast.score.assert_not_called()

    def test_maximum_and_probe_limit(self):
        words = ["试" + chr(0x4E00 + i) for i in range(180)]
        self.fast.score.side_effect = lambda _, batch: dict.fromkeys(batch, -3.0)
        result, n = self.choose(
            words=words[:23], pool=words, raw=dict.fromkeys(words, -4.0)
        )
        self.assertEqual((len(result), n), (1, 64))
        self.assertEqual(len(self.fast.score.call_args.args[1]), 64)
        self.assertEqual(result[0][0], words[23])

    def test_non_initial_conditions_no_neutral_scoring(self):
        self.assertEqual(self.choose("two"), ([], 0))
        for kw in (
            {"key": "s"},
            {"key": "s" * 7},
            {"words": self.base[:1]},
            {"after": "后文"},
            {"pool": self.base},
            {"words": list(range(24))},
            {"key": "sss"},
        ):
            self.assertEqual(self.choose(**kw), ([], 0))
        self.fast.score.assert_not_called()

    def test_cancellation_and_invalid_output(self):
        self.stop.set()
        with self.assertRaises(Superseded):
            self.choose()
        self.fast.score.assert_not_called()
        self.stop.clear()
        for invalid in ({}, dict.fromkeys(self.pool[2:], float("inf"))):
            self.fast.score.return_value = invalid
            with self.assertRaises(ValueError):
                self.choose()
        self.fast.score.side_effect = lambda *_: self.stop.set()
        with self.assertRaises(Superseded):
            self.choose()

    def test_reject_nonfinite_or_inconsistent_fast_pass(self):
        for kw in (
            {"raw": {}},
            {"raw": dict.fromkeys(self.pool, float("nan"))},
            {"pool": self.pool * 2},
            {"pool": self.pool[1:]},
        ):
            with self.assertRaises(ValueError):
                self.choose(**kw)
        self.fast.score.assert_not_called()

    def test_append_keeps_original_prior_and_order(self):
        weights = {"松鼠": 0.1}
        words, prior = model.append(self.base, weights, [("双手", 0.9)])
        self.assertEqual(self.base, ["松鼠", "随时"])
        self.assertEqual(words, [*self.base, "双手"])
        self.assertEqual(weights, {"松鼠": 0.1})
        self.assertAlmostEqual(prior["双手"] - 0.18 * 2, -0.9)
        for invalid in ([("随时", 1.0)], [("树梢", 1.0)] * 2):
            with self.assertRaises(ValueError):
                model.append(self.base, weights, invalid)


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.w = EndWorker()
        self.addCleanup(self.w.close)
        self.entered = Event()
        self.release = Event()
        self.addCleanup(self.release.set)
        self.w.model = Mock()
        self.w.model.score.side_effect = lambda _, batch: dict.fromkeys(batch, -2.0)
        self.w.expansion = SimpleNamespace(
            lex=SimpleNamespace(decoder=SimpleNamespace(syllables=set())),
            extra=Mock(return_value=tuple("手" + chr(0x4E01 + i) for i in range(24))),
        )
        self.w.source = Mock()
        self.w.fast = Mock()
        self.w.fast.score.side_effect = self.score
        self.q = Query("ss", "", ["松鼠", "树梢"], {}, {})
        self.mode = Pace("均衡", defer=True)
        self.additions = patch("lab.stable_initial.additions", return_value=())
        self.additions.start()
        self.addCleanup(self.additions.stop)

    def score(self, left, words):
        if not left:
            self.entered.set()
            if not self.release.wait(5):
                raise TimeoutError
        return dict.fromkeys(words, -2.0)

    def blocked(self):
        self.w.submit_query("ss", "合成前文", self.q, mode=self.mode)
        self.assertTrue(self.entered.wait(3))
        return self.w.pending

    def test_superseded_probe_never_reaches_final_model(self):
        stale = self.blocked()
        self.w.submit_query("ss", "另一个请求", self.q, mode=self.mode)
        self.release.set()
        stale.result(timeout=5)
        self.w.pending.result(timeout=5)
        self.assertEqual(self.w.model.score.call_count, 1)
        self.assertEqual(self.w.model.score.call_args.args[0], "另一个请求")
        self.assertEqual(len(self.w.poll()[0]), 22)
        self.assertIsNone(self.w.poll())
        self.assertEqual(self.w.probe_failures, 0)

    def test_suspend_during_probe_releases_all_and_drops_output(self):
        pending = self.blocked()
        side = self.w.side = Mock()
        f = self.w.suspend()
        self.release.set()
        pending.result(timeout=5)
        f.result(timeout=5)
        self.assertIsNone(self.w.poll())
        self.assertIsNone(self.w.poll_order())
        self.assertIsNone(self.w.model)
        self.assertIsNone(self.w.fast)
        self.assertIsNone(self.w.side)
        side.close.assert_called_once()
        self.assertFalse(self.w.cache.rows)

    def test_partial_neutral_output_recovers_original_page(self):
        self.w.fast.score.side_effect = lambda left, batch: (
            dict.fromkeys(batch, -2.0) if left else {}
        )
        self.w.submit_query("ss", "测试", self.q, mode=self.mode)
        self.w.pending.result(timeout=5)
        page = self.w.poll()[0]
        self.assertEqual((len(page), self.w.probe_failures), (18, 1))
        self.assertEqual(page[:2], self.q.words)

    def test_weighted_and_non_initial_paths_skip_new_ranking(self):
        with (
            patch.object(self.w, "_shortlist") as special,
            patch("lab.stable_initial.StableInitial._run") as base,
        ):
            for kwargs in ({"after": "的"}, {"profile": object()}, {"capture": {}}):
                self.w.submit_query("ss", "测试", self.q, **kwargs)
                self.w.pending.result(timeout=5)
            self.q.weights = {"松鼠": 3}
            self.w.submit_query("ss", "测试", self.q)
            self.w.pending.result(timeout=5)
            self.q.weights = {}
            self.q.tails = {"松鼠": "来了"}
            self.w.submit_query("ss", "测试", self.q)
            self.w.pending.result(timeout=5)
            self.assertEqual(base.call_count, 5)
            special.assert_not_called()
        self.w.source.assert_not_called()


class ReplayTests(unittest.TestCase):
    def test_partitions_and_holdouts(self):
        data = bench.dataset()
        held = {r.group for r in data[0] if r.partition == "hold"}
        self.assertEqual(len(held), 36)
        for mode, n in (
            ("forward", 757),
            ("reverse", 757),
            ("guard", 383),
            ("controls", 2280),
            ("inside", 48),
        ):
            trials = bench.inputs(data, mode)
            self.assertEqual(len(trials), n)
            self.assertTrue(held.isdisjoint(t.case.group for t in trials))
        self.assertTrue(all(t.case.after for t in bench.inputs(data, "guard")))
        self.assertTrue(all(not t.case.after for t in bench.inputs(data, "forward")))
        self.assertTrue(
            all(t.case.form != "initial" for t in bench.inputs(data, "controls"))
        )

    def test_new_pair_is_validated(self):
        lines = (bench.ROOT / "end_fresh.txt").read_text("utf8").splitlines()
        lines = [s for s in lines if s and not s.startswith("#")]
        for idx, line in (
            (64, "run D665 试试 书包/shu.bao -"),
            (1, "run D602 前面的字数应该超长 校园/xiao.yuan -"),
            (161, "run D762 试试 牛奶/niu.nai -"),
        ):
            changed = lines.copy()
            changed[idx] = line
            with (
                patch("pathlib.Path.read_text", return_value="\n".join(changed)),
                self.assertRaises(ValueError),
            ):
                bench.fresh_scenes()

    def test_does_not_hide_reordering_or_duplicate(self):
        base = {"original": 2, "added": 0, "trial_id": "a", "candidates": ["甲", "乙"]}
        record = dict(
            base, added=1, rescued=1, novel=["丙"], candidates=["丙", "甲", "乙"]
        )
        report.check_preserved(base, record)
        for kw in (
            {"novel": ["甲"]},
            {"original": 1},
            {"candidates": ["乙", "甲"]},
            {"candidates": ["丙", "乙", "甲"]},
            {"added": 2},
        ):
            with self.assertRaises(ValueError):
                report.check_preserved(base, dict(record, **kw))

    def test_disallow_fake_rescue_and_mixed_runs(self):
        t = trials_for(parse("run D900 试试 书包/shu.bao -"), "word")[1]
        r = {
            "original": 18,
            "state": "append",
            "added": 3,
            "rescued": 1,
            "picked": True,
            "probes": 24,
            "novel": ["书包"],
            "candidates": ["书包"],
            "trial_id": fingerprint([t]),
            "first": "书包",
            "rank": 1,
            "ms": 2,
        }

        def check(**kw):
            record = {
                "manifest": "a",
                "mode": "forward",
                "variant": "one",
                "results": [dict(r, **kw)],
            }
            bench.validate([t], record, "a", "one", "forward")

        check()
        for kw in (
            {"added": 4},
            {"picked": False},
            {"novel": []},
            {"probes": 65},
            {"probes": 0},
            {"rescued": 2},
            {"rank": 2},
            {"trial_id": "stale"},
        ):
            with self.assertRaises(ValueError):
                check(**kw)
