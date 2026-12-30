"""The preview learns closed choices only, never a copy of freeform text."""

import unittest

from wording import EXPRESSION_IDS, EXPRESSIONS, Wording


class PatternTests(unittest.TestCase):
    def setUp(self):
        self.model = Wording()
        self.scope = self.model.scope("测试", "")

    def teach(self, text, count=3):
        for _ in range(count):
            self.assertTrue(self.model.learn(self.scope, text))

    def hint(self, text):
        return self.model.suggest(self.scope, text)

    def test_all_pattern_pairs(self):
        from lab.wording_eval import patterns

        stats = patterns()
        self.assertEqual(len(stats), 5)
        self.assertEqual(set(stats.values()), {480})

    def test_pattern_pinyin_is_exact_and_unique(self):
        from wording import PREVIEW
        from wording_ui import KEYS, SHORT_KEYS, SHORTCUTS

        self.assertEqual(len(SHORTCUTS), 192)
        for index in range(7, len(PREVIEW)):
            prefix = PREVIEW[index][0]
            self.assertEqual(SHORTCUTS[KEYS[index]], prefix)
            self.assertEqual(SHORTCUTS[SHORT_KEYS[index]], prefix)
            self.assertEqual(list(SHORTCUTS.values()).count(prefix), 8)

    def test_same_verb_different_constructions(self):
        self.teach("我先看看")
        self.assertIsNone(self.hint("我先查"))
        self.teach("我先问问")
        self.teach("帮我看一下")
        self.teach("帮我问一下")
        for prefix, expected in (("我先查", "我先查查"), ("帮我查", "帮我查一下")):
            with self.subTest(prefix=prefix):
                hint = self.hint(prefix)
                self.assertEqual(hint.word, expected)
                self.assertTrue(hint.inferred)
                self.assertEqual(len(hint.sources), 2)
        self.assertIsNone(self.hint("你先查"))
        self.assertIsNone(self.hint("我再查"))
        self.assertIsNone(self.hint("谢谢"))
        self.assertIsNone(
            self.model.suggest(self.model.scope("测试", "小林"), "我先查")
        )
        self.assertIsNone(self.model.suggest(self.model.scope("别处", ""), "我先查"))

    def test_conflict_does_not_overrule_a_direct_preference(self):
        self.teach("你先找找")
        self.teach("你先查查")
        self.assertEqual(self.hint("你先想").word, "你先想想")
        self.teach("你先改一下", 1)
        self.assertIsNone(self.hint("你先想"))
        self.assertIsNone(self.hint("你先改"))
        self.teach("你先改一下", 2)
        self.assertEqual(self.hint("你先改").word, "你先改一下")
        self.assertEqual(self.hint("你先找").word, "你先找找")
        self.assertIsNone(self.hint("你先想"))

    def test_only_builtin_strings_and_old_trial_ids_untouched(self):
        self.assertEqual(len(EXPRESSIONS), 7)
        self.assertEqual(len(EXPRESSION_IDS), 15)
        self.assertNotIn("我先看看", EXPRESSION_IDS)
        for word in (
            "你先看",
            "再看看",
            "我先说说",
            "我先看一下！",
            "帮我看下",
            "帮我看看文件",
        ):
            self.assertFalse(self.model.learn(self.scope, word))
        self.assertFalse(self.model.rows)
        self.teach("我先看看")
        self.assertNotIn("看看", repr(self.model.rows))

    def test_ignore_is_local_forgets_and_disallows_votes_and_hints(self):
        self.teach("帮我看看")
        self.teach("帮我想想")
        self.assertEqual(self.hint("帮我问").word, "帮我问问")
        self.model.ignore(self.scope, "帮我问")
        self.assertFalse(self.model.learn(self.scope, "帮我问一下"))
        self.assertIsNone(self.hint("帮我问"))
        self.assertEqual(self.hint("帮我查").word, "帮我查查")
        self.model.ignore(self.scope, "帮我问", False)
        self.assertEqual(self.hint("帮我问").word, "帮我问问")
        self.model.ignore(self.scope, "帮我看")
        self.assertIsNone(self.hint("帮我看"))
        self.assertIsNone(self.hint("帮我查"))
        self.model.ignore(self.scope, "帮我看", False)
        self.assertIsNone(self.hint("帮我看"))
        self.assertFalse(self.hint("帮我想").inferred)
        self.model.forget_project("测试")
        self.assertFalse(self.model.rows)
