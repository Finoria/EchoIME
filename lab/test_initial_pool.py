"""Check the experimental gate, bounded expansion and frozen evaluation."""

import sqlite3
import unittest
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import Mock

from lab import initial_pool as pool
from lab.initial_bench import dataset, validate
from lab.initial_protect import append_best
from lab.initial_report import page, same_order
from lab.initial_right import rerank
from lab.scene_bench import fingerprint
from lab.scene_set import parse, trials_for


class InitialTests(unittest.TestCase):
    def setUp(self):
        self.q = SimpleNamespace(words=["快递"], weights={}, tails={})
        self.dec = SimpleNamespace(syllables={"hm", "kuai", "an"})

    def test_anchored_list_never_evicts_or_mutates_prior_finalists(self):
        old = [str(i) for i in range(21)]
        fresh = ["新", "鲜", "词", "条", "组", "候", "选"]
        values = dict.fromkeys(fresh, -2)
        weights = {"8": 1.7}
        result, adjusted = append_best(old, weights, fresh, 140, values)
        self.assertEqual(result, old + fresh[:3])
        self.assertEqual(adjusted["8"], 1.7)
        self.assertEqual(weights, {"8": 1.7})
        self.assertAlmostEqual(adjusted["新"] - 0.18 * 21, -pool.penalty(140, True))
        full = [str(i) for i in range(24)]
        self.assertEqual(append_best(full, {}, fresh, 300, values), (full, {}))
        for duplicate in ([old[3]], ["词", "词"]):
            with self.assertRaises(ValueError):
                append_best(old, {}, duplicate, 100, dict.fromkeys(duplicate, 0))
        for bad in ({}, dict(values, 新=float("nan"))):
            with self.assertRaises(ValueError):
                append_best(old, {}, fresh, 100, bad)

    def test_old_median_preserves_relative_order_when_a_score_is_clipped(self):
        def rank(words, weights, scores):
            return sorted(words, key=lambda w: scores[w] + weights[w], reverse=True)

        words = ["甲", "乙", "丙", "丁"]
        priors = dict.fromkeys(words, 0.0)
        scores = dict(zip(words, (-4.0, -2.0, -10.0, -10.0)))
        joint = [-4.0, -6.0, -10.0, -10.0]
        changed, current = rerank(rank, words, priors, scores, joint, 4)
        fixed, base = rerank(rank, words, priors, scores, joint, 2)
        self.assertEqual((base, current), (0.0, 0.0))
        self.assertEqual(changed, fixed)
        # The supplementary candidates both have much weaker continuations.
        joint[-2:] = [-19.0, -19.0]
        shifted, new = rerank(rank, words, priors, scores, joint, 4)
        restored, center = rerank(rank, words, priors, scores, joint, 2)
        self.assertEqual((new, center), (-4.0, 0.0))
        self.assertEqual((shifted[0], restored[0]), ("甲", "乙"))
        self.assertEqual(priors, dict.fromkeys(words, 0.0))
        with self.assertRaises(ValueError):
            rerank(rank, words, priors, scores, joint, 1)

    def test_controls_require_inactive_path_and_the_complete_order(self):
        row = {"active": False, "trial_id": "trial", "candidates": ["甲", "乙", "丙"]}
        same_order([row], [row], controls=True)
        for diff in (
            {"active": True},
            {"trial_id": "unrelated"},
            {"candidates": ["甲", "丙", "乙"]},
        ):
            with self.assertRaises(ValueError):
                same_order([row], [dict(row, **diff)], controls=True)
        with self.assertRaises(ValueError):
            same_order([row], [])

    def test_html_treats_embedded_samples_as_data(self):
        fragment = "</script><img src=x>"
        html = page([[fragment]], {"groups": {}, "resources": {}})
        self.assertNotIn(fragment, html)
        self.assertNotIn("@DATA@", html)
        self.assertIn(r"\u003c/script>", html)

    def test_exclude_complete_syllables_boundaries_and_vowel_mix(self):
        def allowed(key):
            return pool.eligible(key, "快帮我拿", self.q, self.dec)

        self.assertTrue(allowed("kd"))
        self.assertTrue(allowed("gch"))
        self.assertTrue(allowed("xxxyyy"))
        for key in [
            "",
            "k",
            "hm",
            "sh",
            "zh",
            "ch",
            "an",
            "k'd",
            "k a",
            "kuai",
            "kuaid",
            "k3",
            "kdddsss",
        ]:
            self.assertFalse(allowed(key), key)

    def test_skip_empty_scoped_weighted_or_styled_queries_before_expanding(self):
        origin = Mock(return_value=(["原词"], {}))
        exp = SimpleNamespace(lex=SimpleNamespace(decoder=self.dec), extra=Mock())
        for ctx, attr in [
            (" ", None),
            ("拿", "weights"),
            ("拿", "tails"),
            ("拿", "words"),
        ]:
            q = SimpleNamespace(**vars(self.q))
            if attr:
                setattr(q, attr, [] if attr == "words" else {"快递": 1})
            result, info = pool.choose(
                origin, "wide", None, exp, None, "kd", ctx, q, guard=True
            )
            self.assertEqual(result, (["原词"], {}))
            self.assertIsNone(info)
            self.assertIs(origin.call_args.args[0], exp)
            self.assertTrue(origin.call_args.kwargs["guard"])
        exp.extra.assert_not_called()

    def test_index_windows_use_word_reading_and_deterministic_offset(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.executescript("""
                CREATE TABLE dict_jianpin(jianpin TEXT,word_id INTEGER,weight INTEGER);
                CREATE TABLE dict_base(id INTEGER PRIMARY KEY,text TEXT,pinyin TEXT);
            """)
            rows = [
                ("长大", "chang'da"),
                ("重担", "zhongdan"),
                ("长大", "zhangda"),
                ("重叠", "chongdie"),
            ]
            for i, (w, p) in enumerate(rows):
                db.execute("INSERT INTO dict_base VALUES (?,?,?)", (i, w, p))
                db.execute("INSERT INTO dict_jianpin VALUES ('cd',?,?)", (i, 20))
            readings = {
                "长": ["chang", "zhang"],
                "大": ["da"],
                "重": ["chong", "zhong"],
                "担": ["dan"],
                "叠": ["die"],
            }
            self.assertEqual(pool.lookup(db, readings, "cd", 0), ["长大", "重叠"])
            self.assertEqual(pool.lookup(db, readings, "cd", 1), ["重叠"])
            self.assertEqual(pool.lookup(db, readings, "zd", 0), [])

    def test_no_duplicates_or_replacement_and_balanced_cap(self):
        self.assertEqual(
            pool.merge(["甲"], ["甲", "乙", "丁"], ["丙", "乙", "戊"], 3),
            ("丙", "乙", "丁"),
        )
        self.assertEqual(pool.merge([], [], ["甲", "甲", "乙"]), ("甲", "乙"))
        self.assertEqual(len(pool.merge([], list(range(1, 600)), [])), pool.WINDOW)

    def test_extra_shortlist_preserves_all_existing_weights_and_order(self):
        page = list("一二三四五六七八九十甲乙丙丁戊己庚辛")
        weights = {"一": 2, "辛": -1}
        words = page + ["词组", "词", "平", "方", "根", "号", "尾"]
        scores = dict.fromkeys(words, -9.0)
        scores.update({"词组": -2, "词": -1.5})
        result, w = pool.widen(page, weights, words, scores)
        self.assertEqual(result[:18], page)
        self.assertEqual(result[18:20], ["词组", "词"])
        self.assertEqual(len(result), 24)
        self.assertNotIn("尾", result)
        self.assertEqual(len(page), 18)
        self.assertEqual((w["一"], w["辛"]), (2, -1))
        self.assertNotIn("词组", weights)
        self.assertAlmostEqual(w["词组"] - 0.18 * 18, -pool.penalty(18, True))
        for bad in ({"一": 1}, dict(scores, 词=float("inf"))):
            with self.assertRaises(ValueError):
                pool.widen(page, weights, words, bad)

    def test_no_second_model_call_for_extra_shortlist(self):
        words = list("一二三四五六七八九十甲乙丙丁戊己庚辛壬癸")
        exp = SimpleNamespace(
            lex=SimpleNamespace(decoder=self.dec), extra=lambda _: words
        )
        fast = Mock()
        fast.score.side_effect = lambda _, candidates: dict.fromkeys(candidates, -1.0)

        def select(view, scorer, key, ctx, q):
            proposed = [*q.words, *view.extra(key)]
            scorer.score(ctx, proposed)
            return proposed[:18], {}

        picked, info = pool.choose(select, "extra", None, exp, fast, "kd", "收", self.q)
        self.assertEqual(len(picked[0]), 21)
        self.assertEqual(info[0], ())
        fast.score.assert_called_once()
        fast.score.return_value = {}
        fast.score.side_effect = None
        with self.assertRaises(ValueError):
            pool.choose(select, "extra", None, exp, fast, "kd", "收", self.q)

    def test_dataset_preserves_original_reserved_partition(self):
        rows, trials, groups, controls, _ = dataset()
        self.assertEqual(sum(s.partition == "hold" for s in rows), 36)
        self.assertEqual(
            [groups.count(k) for k in ("r145", "r146", "older")], [252, 96, 272]
        )
        self.assertEqual((len(trials), len(controls)), (620, 1240))
        hidden = {s.primary.word for s in rows if s.partition == "hold"}
        self.assertTrue(all(t.case.target not in hidden for t in trials + controls))
        self.assertTrue(all(t.case.form == "initial" for t in trials))
        self.assertTrue(all(t.case.form != "initial" for t in controls))

    def test_invalid_stage_or_stale_result_rejected(self):
        ex = trials_for(parse("run D999 这束 鲜花/xian.hua -"), "word")[1]
        hit = {
            "first": "鲜花",
            "rank": 1,
            "trial_id": fingerprint([ex]),
            "ms": 1,
            "candidates": ["鲜花"],
            "active": True,
            "passed": True,
            "available": True,
            "new_match": False,
            "added": 0,
        }
        run = {"manifest": "fixed", "variant": "dual", "results": [hit]}
        validate([ex], run, "fixed", "dual")
        for diff in (
            {"passed": False},
            {"available": False},
            {"added": 1},
            {"trial_id": "bad"},
        ):
            with self.assertRaises(ValueError):
                validate([ex], dict(run, results=[dict(hit, **diff)]), "fixed", "dual")
