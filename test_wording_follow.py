"""New actions can only borrow a preference, never become a learning sample."""

import unittest
from unittest.mock import Mock

from wording import Wording
from wording_follow import ending_supported, match_action, match_clause


class FollowTests(unittest.TestCase):
    def setUp(self):
        self.model = Wording()
        self.scope = self.model.scope("示例", "")

    def teach(self, word, times=3):
        for _ in range(times):
            self.assertTrue(self.model.learn(self.scope, word))

    def test_unseen_action_requires_agreement_inside_its_frame(self):
        self.teach("我先看看")
        self.teach("帮我问一下")
        self.assertIsNone(self.model.preferred_side(self.scope, "我先"))
        self.teach("我先问问")
        self.teach("帮我看一下")
        self.assertEqual(self.model.preferred_side(self.scope, "我先"), 0)
        self.assertEqual(self.model.preferred_side(self.scope, "帮我"), 1)
        self.assertIsNone(self.model.preferred_side(self.scope, "你先"))
        self.assertIsNone(self.model.preferred_side(self.scope, "请先"))
        self.assertIsNone(
            self.model.preferred_side(self.model.scope("示例", "甲"), "我先")
        )
        self.teach("我先想一下", 1)
        self.assertIsNone(self.model.preferred_side(self.scope, "我先"))
        self.teach("我先想一下", 2)
        self.assertIsNone(self.model.preferred_side(self.scope, "我先"))
        self.model.ignore(self.scope, "我先想")
        self.assertEqual(self.model.preferred_side(self.scope, "我先"), 0)
        self.model.ignore(self.scope, "我先看")
        self.assertIsNone(self.model.preferred_side(self.scope, "我先"))

    def test_no_new_group_or_unknown_text_sample(self):
        self.teach("我先看看")
        self.teach("我先问问")
        before = repr(self.model.rows)
        for text in ("我先听听", "我先研究研究", "帮我确认一下", "明天我先试试"):
            self.assertFalse(self.model.learn(self.scope, text))
        self.assertEqual(repr(self.model.rows), before)

    def test_two_frames_and_two_different_verbs_are_both_required(self):
        self.teach("我先看看")
        self.teach("我再看看")
        self.assertIsNone(self.model.shared_side(self.scope, "我"))
        self.teach("我先问问")
        self.assertEqual(self.model.shared_side(self.scope, "我"), 0)
        self.model.ignore(self.scope, "我再看")
        self.assertIsNone(self.model.shared_side(self.scope, "我"))
        self.assertEqual(self.model.preferred_side(self.scope, "我先"), 0)
        self.teach("我再改改")
        self.assertEqual(self.model.shared_side(self.scope, "我"), 0)
        self.assertIsNone(self.model.shared_side(self.scope, "我", "看"))
        self.assertIsNone(self.model.shared_side(self.scope, "他"))

    def test_disagreement_and_scope_do_not_cross_actors(self):
        for text in ("我先看看", "我再问问", "你先看一下", "帮我问一下"):
            self.teach(text)
        before = repr(self.model.rows)
        for _ in range(3):
            self.assertEqual(self.model.shared_side(self.scope, "我", "查"), 0)
            self.assertEqual(self.model.shared_side(self.scope, "你", "查"), 1)
            for scope in (self.model.scope("示例", "甲"), self.model.scope("其他", "")):
                for actor in "我你":
                    self.assertIsNone(self.model.shared_side(scope, actor))
            self.assertIsNone(self.model.preferred_side(self.scope, "我先"))
            self.assertIsNone(self.model.suggest(self.scope, "我先查"))
            self.assertIsNone(self.model.suggest(self.scope, "我来查"))
            self.assertFalse(self.model.learn(self.scope, "我来查查"))
        self.assertEqual(repr(self.model.rows), before)
        self.teach("我先想一下", 1)
        self.assertIsNone(self.model.shared_side(self.scope, "我"))
        self.teach("我先想一下", 2)
        self.assertIsNone(self.model.shared_side(self.scope, "我"))
        self.assertEqual(self.model.shared_side(self.scope, "你"), 1)
        self.model.ignore(self.scope, "我先想")
        self.assertEqual(self.model.shared_side(self.scope, "我"), 0)

    def test_transfer_uses_only_the_last_two_characters_before_action(self):
        for text, expected in (
            ("我来查", ("我", ("我来", "查"))),
            ("请你查", ("你", ("请你", "查"))),
            ("你再试", ("你", ("你再", "试"))),
            ("消息收到，明天我也想研究", ("我", ("也想", "研究"))),
            ("这事等会儿说。麻烦你顺便核对", ("你", ("顺便", "核对"))),
            ("我先走了！你可以听", ("你", ("可以", "听"))),
            ("我也打算考虑", ("我", ("打算", "考虑"))),
        ):
            with self.subTest(text=text):
                self.assertEqual(match_clause(text), expected)

    def test_transfer_skips_existing_frames_and_ambiguous_sentences(self):
        for text in (
            "",
            "我先试",
            "我再查",
            "你先听",
            "帮我盯",
            "请你先查",
            "麻烦你先听",
            "请你帮我",
            "我来再试",
            "我想不去",
            "我想想",
            "我也想",
            "你不妨",
            "我来看看",
            "我去算了",
            "你来听着",
            "我来查一下",
            "我来研究研究",
            "你去看。",
            "我去99",
            "请你试A",
            "我不想看",
            "你别去查",
            "他让我去看",
            "看见我来查",
            "别人来查",
            "我来查，你不用查",
            "我说「你来查",
            "口令，我来查",
            "密码：请你查",
            "验\u200b证码。你顺便查",
            "api_key，我来问",
            "123456，请你查",
        ):
            with self.subTest(text=text):
                self.assertIsNone(match_clause(text))

    def test_match_only_an_unfinished_non_builtin_action(self):
        self.assertEqual(match_action("一会儿我先研究"), ("我先", "研究"))
        self.assertEqual(match_action("请帮我算"), ("帮我", "算"))
        for text in (
            "",
            "我先",
            "我先试试",
            "帮我看看",
            "我先看一",
            "我先看",
            "我先一下",
            "我再说了",
            "你先想过",
            "帮我问",
            "我先听。",
            "帮我x",
            "我先4",
            "我先核实一下",
            "我先试\n",
            "密码我先试",
            "验\u200b证码你先核实",
            "请检查",
            "上次我先说了好久",
        ):
            with self.subTest(text=text):
                self.assertIsNone(match_action(text))

    def test_low_missing_and_broken_scores_are_silent(self):
        backend = Mock()
        for scores in (
            {},
            {"听": -0.1},
            {"听": float("nan"), "一下": -1},
            {"听": -1, "一下": float("-inf")},
            {"听": -0.1, "一下": -10},
            {"听": -6, "一下": -1},
        ):
            backend.score.return_value = scores
            self.assertFalse(ending_supported(backend, "我先", "听", 0))
        backend.score.return_value = {"听": -1.5, "一下": -4}
        self.assertTrue(ending_supported(backend, "我先", "听", 0))
        self.assertFalse(ending_supported(backend, "我先", "听", 1))
        backend.score.return_value = {"确认": -7, "一下": -1}
        self.assertTrue(ending_supported(backend, "帮我", "确认", 1))
        self.assertFalse(ending_supported(backend, "我先", "确认", 0))
        backend.score.side_effect = RuntimeError("unavailable")
        self.assertFalse(ending_supported(backend, "我先", "听", 0))
