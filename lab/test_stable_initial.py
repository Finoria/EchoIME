"""Synthetic checks for fixed calibration, candidate budgets and isolation."""

import unittest
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

from lab import stable_initial as live
from lab.scene_bench import fingerprint
from lab.scene_set import parse, trials_for
from lab.stable_bench import dataset, validate
from lab.stable_report import check_variants, examples, pair_counts, stats
from predict import Superseded, rank


class StableTests(unittest.TestCase):
    def setUp(self):
        self.q = SimpleNamespace(words=["甲", "乙"], weights={}, tails={})
        self.stop = Event()

    def engine(self):
        engine = live.StableInitial(live.POLICIES["fixed"])
        self.addCleanup(engine.close)
        engine.model = Mock()
        return engine

    def test_candidate_budget_and_original_priors(self):
        source = Mock()
        exp = SimpleNamespace(extra=lambda _: (), lex=Mock())
        new = tuple("丙丁戊己庚辛壬")
        for name, limit in (
            ("dual", 0),
            ("protect", 6),
            ("fixed", 6),
            ("two", 2),
            ("demand", 2),
        ):
            model = Mock()
            model.score.return_value = dict.fromkeys(new, -1.0)
            with patch.object(live, "additions", return_value=new):
                words, priors, n, _ = live.extend(
                    live.POLICIES[name],
                    exp,
                    model,
                    source,
                    "cc",
                    "合成",
                    self.q,
                    self.stop,
                )
            self.assertEqual(n, 2)
            self.assertEqual(words, ["甲", "乙", *new[:limit]])
            self.assertEqual(set(priors), set(new[:limit]))
            self.assertEqual(model.score.call_count, int(limit > 0))
        self.assertEqual(self.q.words, ["甲", "乙"])
        self.assertFalse(self.q.weights)

    def test_margin_gate_uses_first_pass_and_skips_dictionary(self):
        exp = SimpleNamespace(
            extra=lambda _: tuple("丙丁戊己庚辛壬癸子丑寅卯辰巳午未申酉戌亥"),
            lex=SimpleNamespace(decoder=SimpleNamespace(syllables=set())),
        )
        model, source = Mock(), Mock()
        model.score.side_effect = lambda _, words: {
            w: (0 if i == 0 else -4) for i, w in enumerate(words)
        }
        words, _, count, state = live.extend(
            live.POLICIES["demand"], exp, model, source, "cc", "合成", self.q, self.stop
        )
        self.assertEqual((count, state), (18, "lead"))
        self.assertEqual(len(words), 18)
        source.assert_not_called()
        model.score.assert_called_once()
        self.assertFalse(live.has_lead(["甲", "乙"], {"甲": -2, "乙": -2}, 1.25))
        self.assertFalse(live.has_lead(["甲", "乙"], {}, 1.25))

    def test_anchor_uses_original_count_even_on_cached_scores(self):
        engine = self.engine()
        words = list("甲乙丙丁")
        priors = {w: 0.18 * i for i, w in enumerate(words)}
        engine.model.score.side_effect = [
            dict(zip(words, (-4.0, -2.0, -6.0, -6.0))),
            dict(zip([w + "后文" for w in words], (-4.0, -6.0, -15.0, -15.0))),
        ]

        def top(count):
            return engine.rank_query(
                "头", "后文", (words, priors, count, self.stop), None
            )[0]

        self.assertEqual((top(2), top(4), top(2)), ("乙", "甲", "乙"))
        self.assertEqual(engine.model.score.call_count, 2)
        self.assertEqual(priors["乙"], 0.18)

    def test_old_relative_ranking_unchanged_when_supplement_wins(self):
        engine = self.engine()
        words = list("甲乙丙")
        values = {"甲": -4.0, "乙": -2.0, "丙": 0.0}
        engine.model.score.side_effect = [
            values,
            {"甲右": -4.0, "乙右": -6.0, "丙右": 0.0},
        ]
        final = engine.rank_query("开头", "右", (words, {}, 2, self.stop), None)
        old, _ = live.rerank(rank, words[:2], {}, values, [-4.0, -6.0], 2)
        self.assertEqual(final[0], "丙")
        self.assertEqual(final[1:], old)

    def test_cancellation_between_model_calls(self):
        engine = self.engine()

        def score(_, words):
            self.stop.set()
            return dict.fromkeys(words, -1.0)

        engine.model.score.side_effect = score
        with self.assertRaises(Superseded):
            engine.rank_query("文", "后", (list("甲乙丙"), {}, 2, self.stop), None)
        engine.model.score.assert_called_once()

    def test_bad_scores_do_not_silently_turn_into_a_success(self):
        engine = self.engine()
        for invalid in ({"甲": 0.0}, {"甲": 0.0, "乙": 0.0, "丙": float("nan")}):
            engine.model.score.return_value = invalid
            with self.assertRaises(RuntimeError):
                engine.rank_query("文", "后", (list("甲乙丙"), {}, 2, self.stop), None)

    def test_old_requests_and_scoped_requests_never_open_side(self):
        engine = self.engine()
        engine.fast = Mock()
        engine.expansion = live.Expansion(
            SimpleNamespace(decoder=SimpleNamespace(syllables=set()))
        )
        engine.source = Mock()

        def run(v, key="cc", ctx="文", capture=None, profile=None):
            engine._run(v, self.stop, key, ctx, self.q, "", "均衡", capture, 0, profile)

        with patch.object(live.Background, "_run") as baseline:
            run(engine.version - 1)
            baseline.assert_not_called()
            run(engine.version, capture={})
            run(engine.version, profile=object())
            run(engine.version, ctx="  ")
            run(engine.version, key="chuang")
            self.q.weights = {"甲": 3}
            run(engine.version)
            self.q.weights = {}
            self.q.tails = {"甲": "乙"}
            run(engine.version)
            self.assertEqual(baseline.call_count, 6)
        engine.source.assert_not_called()

    def test_suspend_clears_cache_and_releases_side_source(self):
        engine = self.engine()
        db = engine.side = Mock()
        engine.cache.lookup(b"key", lambda: (1,))
        engine.suspend().result(timeout=5)
        db.close.assert_called_once()
        self.assertIsNone(engine.side)
        self.assertEqual(len(engine.cache.rows), 0)
        self.assertIsNone(engine.model)

    def test_dataset_keeps_holdout_out_and_binds_pair_keys(self):
        scenes, trials, labels, controls, _ = dataset()
        self.assertEqual((len(trials), len(controls)), (740, 1480))
        held = {s.primary.word for s in scenes if s.partition == "hold"}
        self.assertEqual(len(held), 36)
        self.assertTrue(all(t.case.target not in held for t in trials + controls))
        pairs = [
            t.case.key for t, g in zip(trials, labels, strict=True) if g == "pairs"
        ]
        self.assertEqual(pairs[::2], pairs[1::2])
        self.assertEqual(len(set(pairs)), 24)
        self.assertEqual(
            len({t.case.before + t.case.target + t.case.after for t in trials}), 740
        )

    def test_comparison_rejects_changes_outside_scope(self):
        t = trials_for(parse("run D901 请打开 大门/da.men -"), "word")[1]
        original = {
            "trial_id": fingerprint([t]),
            "candidates": ["大门", "当面"],
            "original": 18,
            "state": "original",
            "added": 0,
        }

        def comparison(**changes):
            return {
                name: {"results": [dict(original, **changes.get(name, {}))]}
                for name in live.POLICIES
            }

        check_variants([t], comparison())
        for mismatch in (
            {"demand": {"state": "lead", "candidates": ["当面", "大门"]}},
            {"two": {"original": 17}},
            {"two": {"added": 2}},
            {
                "protect": {"added": 6},
                "fixed": {"added": 6, "candidates": ["当面", "大门"]},
                "two": {"added": 2},
                "demand": {"added": 2},
            },
        ):
            with self.assertRaises(ValueError):
                check_variants([t], comparison(**mismatch))

    def test_report_separates_rank_movement_and_a_change_in_first_choice(self):
        t = trials_for(parse("run D901 请打开 大门/da.men -"), "word")[1]
        old = {
            "rank": 6,
            "first": "当面",
            "candidates": ["当面", *"甲乙丙丁", "大门"],
            "ms": 5,
        }
        later = dict(
            old,
            rank=7,
            candidates=["当面", *"甲乙丙丁戊", "大门"],
            state="append",
            added=1,
        )
        counts = stats([t], [old], [later])
        self.assertEqual(
            (counts["losses1"], counts["losses6"], counts["losses18"]), (0, 1, 0)
        )
        self.assertEqual(counts["augmented"], 1)
        runs = {name: {"results": [later]} for name in live.POLICIES}
        example = examples([t], ["seen"], runs)[0][5][0]
        self.assertEqual(example[2], "第 7 名")
        self.assertNotIn("大门", example[1])

    def test_pair_success_requires_both_contexts_even_when_rows_are_reordered(self):
        examples = [
            SimpleNamespace(case=SimpleNamespace(key=k))
            for k in ("xy", "ab", "ab", "xy", "cc", "cc")
        ]
        results = [{"rank": r} for r in (1, 1, 1, 6, 1, 0)]
        self.assertEqual(
            pair_counts(examples, results), {"pairs": 3, "both1": 1, "both6": 2}
        )
        with self.assertRaises(ValueError):
            pair_counts(examples[:-1], results[:-1])

    def test_trace_rejects_invalid_experiment_state(self):
        trial = trials_for(parse("run D901 请打开 大门/da.men -"), "word")[1]
        hit = {
            "first": "大门",
            "rank": 1,
            "trial_id": fingerprint([trial]),
            "ms": 1,
            "candidates": ["大门"],
            "added": 2,
            "original": 18,
            "state": "append",
        }

        def verify(controls=False, **diff):
            run = {"manifest": "abc", "variant": "two", "results": [dict(hit, **diff)]}
            validate([trial], run, "abc", "two", controls)

        verify()
        for diff in (
            {"controls": True},
            {"added": 3},
            {"added": 0},
            {"original": 23},
            {"state": "lead", "added": 0},
        ):
            with self.assertRaises(ValueError):
                verify(**diff)
