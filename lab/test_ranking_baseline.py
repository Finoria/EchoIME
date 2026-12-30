"""The paired report cannot silently lose a miss or mismatch a fixture."""
import unittest

from lab.ranking_baseline import (
    cases, compare, contrasts, corpus, digest, original_splits, summary, trial_splits
)


class RankingBaselineTests(unittest.TestCase):
    pair = ("pilot huoch 乘坐 火车 huo.che 回家",
            "pilot huoch 他打开了 火柴盒 huo.chai.he -")

    def test_short_word_controls(self):
        controls = contrasts("short")
        self.assertEqual(108, len(controls))
        self.assertEqual(36, len({r.target for r in controls}))
        self.assertTrue(all(len(r.target) == 2 for r in controls))
        self.assertFalse({r.key for r in controls if r.form == "mixed"}
                         & {r.key for r in contrasts("reserve") if r.form == "mixed"})
        with self.assertRaises(ValueError):
            contrasts("short", [self.pair[1].replace("pilot", "short")])
        with self.assertRaises(ValueError):
            contrasts("short", [self.pair[0].replace("pilot", "reserve"),
                                self.pair[1].replace("pilot", "reserve"),
                                "short huoch 海上的 货船 huo.chuan 很大"])

    def test_guard_preserves_old_order_even_when_scores_change(self):
        from lab.ranking_guard import insert_best

        original = ["店长", "店主", "店址", "店中", "店这", "电站", "点缀"]
        extras = ["三字甲", "三字乙", "三字丙"]
        for margin, pos in ((0, 1), (0.7, 1), (1.25, 0), (-5, 6)):
            scores = {"店长": 0, "三字乙": margin, "三字甲": -6, "三字丙": -7}
            result = insert_best(original, extras, scores)
            self.assertEqual(result[pos], "三字乙")
            self.assertEqual([w for w in result if w in original], original)
            self.assertEqual(len(set(result)), len(result))
            self.assertLessEqual(len(set(result[:6]) & set(extras)), 1)
        self.assertEqual(len(original), 7)

    def test_guard_excludes_personal_and_corrected_requests(self):
        from lab.ranking_guard import challenge
        from types import SimpleNamespace

        for changes in (dict(weights={"顾": 1}), dict(tails={"顾": "先生"}),
                        dict(label="纠错 · 测试"), dict(canonical={"顾": "gu"})):
            q = SimpleNamespace(**(dict(weights={}, tails={}, label="拼音", canonical={}) | changes))
            self.assertEqual(challenge(None, "chush", "上文", "", q, ["出示"], {}), ["出示"])

    def test_existing_prefix_anchors_its_own_extension(self):
        from lab.ranking_guard import insert_best

        original = ["火柴", "到场", "到车", "到成", "倒出", "导出", "下页"]
        for extra, gap, expected in (("火柴盒", -2, 1), ("导出后", 0.2, 6), ("火柴盒", 2, 0)):
            result = insert_best(original, [extra], {"火柴": 0, extra: gap})
            self.assertEqual(result.index(extra), expected)
            self.assertEqual([w for w in result if w != extra], original)

    def test_guard_admits_only_missing_candidates_with_a_valid_segmentation(self):
        from lab.ranking_guard import extra_words
        from types import SimpleNamespace
        from unittest.mock import Mock

        pool = SimpleNamespace(
            lex=SimpleNamespace(decoder=SimpleNamespace(syllables={"huo"})),
            lookup_paths=Mock(return_value=("火柴盒", "火柴红")),
        )
        self.assertEqual(extra_words(pool, "huoch", ["火柴盒"]), ["火柴红"])
        pool.lookup_paths.assert_called_once_with([("huo", "c", "h")])
        pool.lookup_paths.reset_mock()
        for key in ("huoc'h", "huo'ch", "huochaihe", "hch", "huoc", "zh"):
            self.assertEqual(extra_words(pool, key, []), [])
        self.assertEqual(extra_words(pool, "huoch", ["甲"]*192), [])
        pool.lookup_paths.assert_not_called()

    def test_whole_pairs_stay_in_one_partition(self):
        pilot, reserve = contrasts("pilot"), contrasts("reserve")
        self.assertEqual((len(pilot), len(reserve)), (72, 36))
        self.assertTrue({r.target for r in pilot}.isdisjoint(r.target for r in reserve))
        self.assertTrue({r.key for r in pilot if r.form == "mixed"}.isdisjoint(
            r.key for r in reserve if r.form == "mixed"))
        rows = contrasts("pilot", self.pair)
        self.assertEqual([r.key for r in rows],
                         ["huoche", "hc", "huoch", "huochaihe", "hch", "huoch"])
        self.assertEqual(rows[0].after, "回家")
        self.assertEqual(rows[-1].after, "")

    def test_broken_or_leaking_pair_refused(self):
        a, b = self.pair
        for lines in ([a], [a, b, a], [a, b.replace("pilot", "reserve")],
                      [a, b.replace("chai", "mai")], [a, b.replace("火柴盒", "火柴")],
                      [a, b.replace("他打开了", "乘坐").replace(" -", " 回家")]):
            with self.subTest(lines=lines), self.assertRaises(ValueError):
                contrasts("pilot", lines)

    def test_both_sides_must_hit_and_trials_cannot_mix(self):
        rows = contrasts("pilot", self.pair)
        data = {backend: dict(backend=backend, dataset=digest(rows),
                results=[dict(first="候选", rank=n, ms=1) for n in ranks])
                for backend, ranks in [("solo", (1, 1, 6, 1, 1, 1)),
                                       ("dual", (1, 1, 1, 1, 1, 0))]}
        report = compare(rows, data)["mixed_pairs"]
        self.assertEqual(report["n"], 1)
        self.assertEqual(report["solo"], dict(both_top1=0, both_top6=1, both_top18=1))
        self.assertEqual(report["dual"]["both_top18"], 0)
        data["solo"]["split_trial"] = True
        with self.assertRaises(ValueError):
            compare(rows, data)

    def test_trial_preserves_original_paths_and_boundaries(self):
        vocab = {"chu", "huo", "dian", "hu", "a"}
        for head, tail in (("chu", "sh"), ("huo", "ch"), ("dian", "zh")):
            key = head + tail
            old = original_splits(key, vocab)
            self.assertIn((head, tail), old)
            self.assertEqual(trial_splits(key, vocab), old + [(head, *tail)])
            self.assertEqual(original_splits(key, vocab), old)
        for key in ("chus'h", "chu'sh", "csh", "chushihua", "x1zh", "huochh", "azh"):
            self.assertEqual(trial_splits(key, vocab), original_splits(key, vocab))

    def test_roles_and_right_context(self):
        row = "生活 现在去 西安 xi'an xa xi'a 玩"
        rows = list(cases([("fresh", [row])]))
        self.assertEqual([r.key for r in rows], ["xi'an", "xa", "xi'a"])
        self.assertEqual({r.after for r in rows}, {"玩"})
        self.assertEqual({r.group for r in rows}, {"fresh:1"})
        with self.assertRaises(ValueError):
            list(cases([("fresh", [row, row])]))
        with self.assertRaises(ValueError):
            list(cases([("cases", [row])]))

    def test_malformed_rows(self):
        for example in ("", "生活 现在去 北京 beijing bj bj", "生活 现在去 北京 bei# bj beij"):
            with self.subTest(example=example), self.assertRaises(ValueError):
                list(cases([("cases", [example])]))

    def test_empty_is_a_miss_and_sixth_counts(self):
        report = summary([
            {"rank": n, "first": "候选" if n else "", "ms": n}
            for n in (0, 1, 6, 7, 18)
        ])
        self.assertEqual(report, dict(n=5, top1=1, top6=2, top18=4,
                                      empty=1, median_ms=6, p95_ms=18))

    def test_paired_wins_and_dataset_guard(self):
        rows = corpus()[:3]
        runs = {
            engine: dict(
                backend=engine, dataset=digest(rows),
                results=[dict(rank=n, first="词", ms=1) for n in ranks],
            )
            for engine, ranks in (("dual", [1, 1, 2]), ("solo", [2, 1, 1]))
        }
        report = compare(rows, runs)["groups"]
        self.assertEqual(report["all"]["dual_only"], 1)
        self.assertEqual(report["all"]["solo_only"], 1)
        self.assertEqual(report["mixed"]["solo_only"], 1)
        self.assertEqual(report["initial"]["solo_only"], 0)
        with self.assertRaises(ValueError):
            compare(rows[::-1], runs)
        runs["solo"]["results"].pop()
        with self.assertRaises(ValueError):
            compare(rows, runs)
