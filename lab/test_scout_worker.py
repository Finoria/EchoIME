"""r155 synthetic tests. No real profile, model files or external service needed."""

import unittest
from collections import Counter
from threading import Event
from unittest.mock import Mock, patch

import numpy as np

from lab import scout_bench as bench
from lab import scout_misses as misses
from lab import scout_replay as replay
from lab import scout_report as report
from lab import scout_worker as w
from predict import Superseded


class CharacterSearchTests(unittest.TestCase):
    def setUp(self):
        self.stop = Event()
        self.lex = {
            "g": ["关", "光"],
            "d": ["灯"],
            "s": ["睡"],
            "j": ["觉"],
            "gd": [],
            "sj": [],
            "ds": [],
        }
        self.fast = Mock(vocab={c: i for i, c in enumerate("关光灯睡觉")})
        self.fast.score.side_effect = lambda ctx, words: {
            w: -i for i, w in enumerate(words)
        }

    def run_search(self, key="gdsj", known=None, ctx="请"):
        with (
            patch.object(w.beam, "fragments", side_effect=lambda l, o, k: self.lex[k]),
            patch.object(
                w.beam,
                "step",
                side_effect=lambda m, c, p, ids: np.zeros((len(p), len(ids))),
            ),
        ):
            return w.scout(self.fast, None, None, key, ctx, known or set(), self.stop)

    def test_absent_dictionary_start_can_be_constructed(self):
        self.assertEqual(self.run_search(known={"光灯睡觉"}), {"关灯睡觉": "chars"})
        for call in self.fast.score.call_args_list:
            self.assertEqual(len(set(map(len, call.args[1]))), 1)
            self.assertEqual(call.args[0], "请")

    def test_dictionary_pair_can_reenter_with_no_independent_first(self):
        self.lex.update(g=[], gd=["关灯"], sj=["睡觉"])
        self.assertEqual(self.run_search(), {"关灯睡觉": "suffix"})
        self.lex["gd"] = ["关灯", "光", "关灯睡", "错误"]
        self.assertEqual(self.run_search("gds"), {"关灯睡": "suffix"})

    def test_dictionary_ending_cannot_transfer_unverified_single_reading(self):
        self.lex.update(j=[], sj=["睡觉"])
        self.assertEqual(self.run_search(), {})
        self.lex.update(j=["觉"], sj=["睡觉"])
        self.assertEqual(self.run_search("dsj"), {"灯睡觉": "suffix"})

    def test_long_context_and_non_initials_do_not_use_search(self):
        for k in ("g", "gd", "abc", "gdsjj", "1dg", "d'j"):
            self.assertEqual(self.run_search(k), {})
        for ctx in (" ", "前" * 61):
            self.assertEqual(self.run_search(ctx=ctx), {})
        self.fast.score.assert_not_called()

    def test_cap_and_tie_stability(self):
        words = list(map(str, range(100, 180)))
        self.assertEqual(w.best(self.fast, "文", words + words, self.stop), words[:48])
        with patch.object(w.beam, "step", return_value=np.ones((1, 8))):
            self.fast.vocab.update({c: i for i, c in enumerate("一二三四五六七八")})
            self.assertEqual(
                w.advance(self.fast, "文", ["第"], list("一二三四五六七八"), self.stop),
                ["第" + c for c in "一二三四五"],
            )

    def test_newer_request_interrupts_next_letter(self):
        def interrupt(*args):
            self.stop.set()
            return np.ones((1, 1))

        with (
            patch.object(w.beam, "step", side_effect=interrupt),
            self.assertRaises(Superseded),
        ):
            w.advance(self.fast, "前", ["关"], ["灯"], self.stop)
        with self.assertRaises(Superseded):
            self.run_search()

    def test_partial_scores_rejected(self):
        self.fast.score.side_effect = lambda c, words: {}
        with self.assertRaises(ValueError):
            self.run_search()


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.stop = Event()
        self.fast = Mock()
        self.fast.score.side_effect = lambda c, words: {
            v: i for i, v in enumerate(words)
        }
        self.old = dict.fromkeys("甲乙丙丁戊己庚辛", "suffix")
        self.new = dict.fromkeys("一二三四五六七", "chars")

    def choose(self, plan):
        return w.select(self.fast, "前", self.old, self.new, self.stop, plan)

    def test_four_protected_and_four_shared(self):
        self.assertEqual("".join(self.choose("swap")), "甲乙丙丁七六五四")
        self.assertEqual("".join(self.choose("extra")), "甲乙丙丁戊己庚辛七六五四")
        self.assertEqual(w.tails.LIMIT, 8)

    def test_tied_originals_stay_in_order(self):
        self.fast.score.side_effect = lambda c, words: dict.fromkeys(words, 0)
        self.new = dict.fromkeys(self.new, "suffix")
        self.assertEqual(list(self.choose("swap")), list(self.old))
        self.new = {}
        self.assertEqual(self.choose("extra"), self.old)

    def test_extra_preserves_original_cost_and_guards_duplicates(self):
        extra = self.choose("extra")
        page = ["候选"]
        prior = {"候选": 0.22}
        search = w.Search("extra")
        out, weights = search.append(page, prior, extra)
        old, prev = w.tails.append(page, prior, self.old)
        self.assertEqual(out[: len(old)], old)
        self.assertEqual({v: weights[v] for v in old}, prev)
        self.assertAlmostEqual(weights["七"], 0.18 * len(old) - 2.4)
        self.assertEqual(page, ["候选"])
        self.assertEqual(prior, {"候选": 0.22})
        for bad in (
            extra | {"末": "chars"},
            {**dict(list(extra.items())[:-1]), "候选": "chars"},
        ):
            with self.assertRaises(ValueError):
                search.append(page, prior, bad)
        with self.assertRaises(ValueError):
            w.Search("swap").append(page, prior, extra)

    def test_overlap_and_invalid_plans(self):
        with self.assertRaises(ValueError):
            w.Search("oops")
        self.new["甲"] = "chars"
        with self.assertRaises(ValueError):
            self.choose("swap")

    def test_unchanged_if_no_new_paths(self):
        with (
            patch.object(w.tails, "extend", return_value=self.old),
            patch.object(w, "scout", return_value={}) as find,
        ):
            result = w.Search("swap").extend(
                self.fast, None, None, "hss", "前", {"已知"}, self.stop
            )
            self.assertEqual(result, self.old)
            self.assertEqual(find.call_args.args[-2], set(self.old) | {"已知"})
            self.fast.score.assert_not_called()


class ReplayTests(unittest.TestCase):
    def test_hidden_suffix_only_used_for_display(self):
        lines = (bench.ROOT / "scout_fresh.txt").read_text("utf8").splitlines()
        rows, labels = bench.scenes(lines)
        self.assertEqual(Counter(labels), dict.fromkeys(bench.GROUPS, 64))
        self.assertTrue(all(not r.after for r in rows))
        altered = [
            line if line.endswith(" -") else line.rsplit(" ", 1)[0] + " 新后文"
            for line in lines
        ]
        self.assertEqual(bench.scenes(altered), (rows, labels))
        for i, s in ((96, "-"), (64, "多余后文")):
            bad = lines.copy()
            bad[i] = bad[i].rsplit(" ", 1)[0] + " " + s
            with self.assertRaises(ValueError):
                bench.scenes(bad)
        with self.assertRaises(ValueError):
            bench.scenes(lines[:-1])

    def test_budget_guard_is_restored_even_on_error(self):
        def broken(*args):
            self.assertEqual(w.tails.LIMIT, 12)
            raise ValueError("changed")

        with (
            patch.object(replay.baseline, "validate", side_effect=broken),
            self.assertRaisesRegex(ValueError, "changed"),
        ):
            replay.validate([], {}, "s", "extra", "forward")
        self.assertEqual(w.tails.LIMIT, 8)

    def test_posthoc_explanation_handles_reentry_and_ranking(self):
        event = {"kept": set(), "paths": set(), "found": set()}
        word = "关灯睡觉"

        def stage():
            return misses.classify(word, event)

        self.assertEqual(stage(), "start")
        event["paths"].add("关")
        self.assertEqual(stage(), "second")
        event["paths"] = {"关灯"}
        self.assertEqual(stage(), "third")
        event["paths"].add("关灯睡")
        self.assertEqual(stage(), "last")
        event["found"].add(word)
        self.assertEqual(stage(), "budget")
        event["kept"].add(word)
        self.assertEqual(stage(), "rank")

    def test_report_rejects_candidate_loss_or_changed_policy(self):
        base = {
            "trial_id": "key",
            "best": dict.fromkeys("甲乙丙丁戊己庚辛", "chars"),
            "offered": 8,
            "reason": "run/search",
            "candidates": ["甲"],
        }
        add = {**base, "best": base["best"] | {"一": "chars"}, "offered": 9}
        swap = {**base, "best": dict.fromkeys("甲乙丙丁戊己庚一", "chars")}
        runs = {"strict": [base], "review": [base], "swap": [swap], "extra": [add]}
        report.align(runs)
        for key, change in (
            ("review", {"before": ["乙"]}),
            ("extra", {"best": swap["best"]}),
            ("swap", {"reason": "skip/search"}),
            ("swap", {"best": dict.fromkeys("乙甲丙丁戊己庚一", "chars")}),
        ):
            with self.assertRaises(ValueError):
                report.align({**runs, key: [{**runs[key][0], **change}]})
