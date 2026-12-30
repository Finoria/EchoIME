"""Synthetic context and spelling checks. Never read the user's active database."""

import unittest

from cassotis import BASE, Dictionary
from learning import Learning
from memory import Memory
from pipeline import Query, query
from predict import Predictor, rank
from spaces import Directory


@unittest.skipUnless(BASE, "requires the local lexicon")
class Recall(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = Dictionary()
        cls.addClassCleanup(cls.d.close)

    def setUp(self):
        self.now = 1000
        self.mem = Memory(clock=lambda: self.now)
        self.addCleanup(self.mem.close)
        self.session = Learning(self.mem, ":memory:", lambda: "test", lambda: self.now)
        self.addCleanup(self.session.stop)

    def options(self, py, p="A", space=""):
        q = query(self.d, self.mem, p, py, "", space=space)
        return rank(q.words, q.weights, {}), q.weights

    def pick(self, py, w, before, p="A", index=0):
        s = self.session
        words = ["是", w] if index else [w, "是"]
        q = Query(py, py, words, {}, {})
        if s.begin(1, "08", "test.exe", p, q, before):
            s.shown(1, "08", "D", words)
            s.receive(1, "08", "test.exe", "!D" + str(index))
        self.now += 1

    def name(self, p="A", who="林", syllable="lin"):
        self.pick(syllable, who, "", p)
        self.pick("xi", "熙", who, p)
        self.pick("yao", "遥", who + "熙", p)

    def test_first_choices_no_training(self):
        self.name()
        self.assertFalse(self.mem.items())
        self.session.configure(False, True)
        self.name()
        self.assertFalse(self.mem.items())
        self.name()
        for py in ("linxiyao", "lxy", "linxy", "lxiyao", "linxiy", "l'xi'y"):
            self.assertEqual(self.options(py)[0][0], "林熙遥")
        self.assertNotIn("林熙遥", self.options("lxy", "B")[1])
        self.assertEqual(self.session.store.info("A")[0], 0)
        self.assertFalse(self.session.enabled)
        self.assertFalse(self.session.worker)
        q = query(self.d, self.mem, "A", "lxy", "")
        self.session.begin(1, "08", "test.exe", "A", q, "")
        self.session.shown(1, "08", "F", ["林熙遥"])
        self.session.receive(1, "08", "test.exe", "!F0")
        self.assertEqual(self.mem.items("A", "linxiyao")[0].count, 2)
        self.assertFalse(self.mem.items("A", "lxy"))
        self.now += 7201
        self.assertNotIn("林熙遥", self.options("lxy")[1])

    def test_uncommon_name(self):
        self.session.configure(False, True)
        for _ in range(3):
            self.name(who="岑", syllable="cen")
        self.assertEqual(self.options("cxy")[0][0], "岑熙遥")

    def test_contact_and_forget(self):
        space = Directory(self.mem).add("A", "甲")
        key = space, "shanyuean", "单乐安"
        self.mem.learn(*key)
        self.mem.adjust(key, pin=True)
        for py in ("sya", "shya", "shanyan", "shyuea"):
            self.assertEqual(self.options(py, space=space)[0][0], key[2])
        self.assertNotIn(key[2], self.options("sya")[1])
        self.assertNotIn(key[2], self.options("dla", space=space)[1])
        self.mem.forget(key)
        self.assertNotIn(key[2], self.options("sya", space=space)[1])

    def test_boundary_and_sensitive(self):
        self.session.configure(False, True)
        for _ in range(4):
            self.pick("lin", "林", "验证码")
            self.pick("xi", "熙", "林")
            self.pick("yao", "遥", "林熙", "B")
        self.assertFalse(self.mem.items())

    def test_model(self):
        engine = Predictor()
        self.addCleanup(engine.close)
        for before, after, want in [
            ("", "", "是"),
            ("这件", "", "事"),
            ("", "情", "事"),
        ]:
            engine.submit(before, self.d.lookup("shi"), {}, after=after)
            engine.pending.result(timeout=10)
            words, parts, _ = engine.poll()
            self.assertEqual(words[0], want)
            if after:
                self.assertEqual(parts, ("事",))
