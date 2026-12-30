"""Regression cases for both the isolated lab and the Windows broker."""

import unittest

from cassotis import BASE, Dictionary
from feedback import Signal
from memory import Memory
from pipeline import adjusted, query
from predict import rank


@unittest.skipUnless(BASE, "Requires Cassotis 2.11.0")
class DecoderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lex = Dictionary()
        cls.addClassCleanup(cls.lex.close)

    def setUp(self):
        self.mem = Memory()
        self.addCleanup(self.mem.close)

    def test_full_initials_and_mixed(self):
        for key in ("wojintian", "wjt", "wojt", "wjintian"):
            with self.subTest(key=key):
                self.assertEqual(self.lex.lookup(key)[0], "我今天")
        self.assertEqual(self.lex.lookup("nhao")[0], "你好")
        self.assertEqual(self.lex.description("wojt"), "wo j t")

    def test_basic_does_not_keep_spellings(self):
        d = self.lex.decoder
        self.lex.lookup("wojt")
        self.assertTrue(d.decode.cache_info().currsize)
        label, words = self.lex.basic("wojt")
        self.assertEqual((label, words[0]), ("wo j t", "我今天"))
        self.assertFalse(d.decode.cache_info().currsize)
        self.assertFalse(d.terms.cache_info().currsize)
        self.assertFalse(d.initials)

    def test_sentence_beam(self):
        for key, head in [
            ("nihaoshijie", "你好世界"),
            ("wojintianhenkaixin", "我今天很开心"),
            ("wojintianxiangqubeijing", "我今天想去北京"),
        ]:
            with self.subTest(key=key):
                self.assertEqual(self.lex.lookup(key)[0], head)
        self.assertIn("今天天气很好", self.lex.lookup("jttqhh")[:6])

    def test_explicit_boundaries(self):
        for key, word in [
            ("xian", "先"),
            ("xi'an", "西安"),
            ("fan'gan", "反感"),
            ("fang'an", "方案"),
        ]:
            with self.subTest(key=key):
                self.assertEqual(self.lex.lookup(key)[0], word)
        q = query(self.lex, self.mem, "试用", "Xi An", "")
        self.assertEqual(q.words[0], "西安")
        self.assertEqual(q.spelling, "xian")

    def test_transposition_preserves_raw_key(self):
        q = query(self.lex, self.mem, "试用", "nihoa", "")
        self.assertEqual(q.spelling, "nihoa")
        self.assertEqual(q.words[0], "你好")
        self.assertIn("纠错", q.label)
        self.assertNotIn("纠错", self.lex.description("nihao"))

    def test_bounds_and_duplicates(self):
        for k in ("", "'", "abc1", "w" * 97, "n" * 25):
            self.assertFalse(self.lex.lookup(k))
        a = self.lex.lookup("shi")
        self.assertTrue(6 < len(a) <= 18)
        self.assertEqual(len(a), len(set(a)))
        a.clear()
        self.assertTrue(self.lex.lookup("shi"))

    def test_personal_candidate_kept_and_isolated(self):
        key = ("试用", "linxiyao", "林熙遥")
        self.mem.learn(*key)
        self.mem.adjust(key, pin=True)
        a = query(self.lex, self.mem, "试用", "linxiyao", "")
        b = query(self.lex, self.mem, "另一项目", "linxiyao", "")
        self.assertIn(key[2], a.words[:6])
        self.assertEqual(rank(a.words, a.weights, {})[0], key[2])
        self.assertNotIn(key[2], b.weights)
        self.mem.forget(key)
        self.assertNotIn(
            key[2], query(self.lex, self.mem, "试用", "linxiyao", "").weights
        )

    def test_feedback_opt_in(self):
        signal = Signal("同音纠正", "yiyi", "意义", "异议")
        for _ in range(3):
            self.mem.feedback.add("试用", "", signal)
        a = query(self.lex, self.mem, "试用", "yiyi", "")
        b = query(
            self.lex,
            self.mem,
            "试用",
            "yiyi",
            "",
            feedback=adjusted(self.mem, "试用", ""),
        )
        self.assertNotIn("异议", a.weights)
        self.assertGreater(b.weights["异议"], 0)
        self.assertLess(b.weights["意义"], 0)

    def test_dictionary_is_read_only(self):
        self.assertEqual(self.lex.db.execute("PRAGMA query_only").fetchone(), (1,))
        self.assertFalse(self.lex.db.in_transaction)
