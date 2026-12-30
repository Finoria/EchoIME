import unittest
from types import SimpleNamespace

from lab.solo_rescue import additions, defer


class RescueTests(unittest.TestCase):
    def setUp(self):
        self.q = SimpleNamespace(words=["他保存"], weights={})
        self.decoder = SimpleNamespace(
            syllables={"nin"},
            terms=lambda t: [
                (w, 1)
                for w in ("他她" if len(t) == 1 else ["保存", "保存", "补充", "报错"])
            ],
        )

    def test_bounded_interleaved_unique(self):
        for key in ("tbc", "tabc"):
            self.assertEqual(
                additions(self.decoder, key, self.q),
                ["她保存", "他补充", "她补充", "他报错"],
            )
        self.assertEqual(self.q.words, ["他保存"])

    def test_guard(self):
        for key in ("nin", "tai", "t", "tab'", "xbc", "nbc"):
            self.assertFalse(additions(self.decoder, key, self.q))
        self.q.weights = {"他保存": 2}
        self.assertFalse(additions(self.decoder, "tbc", self.q))

    def test_defer_preserves_others(self):
        ranked = list("aXbcdefYgh")
        self.assertEqual(defer(ranked, ["X", "Y"]), list("abcdefXYgh"))
        self.assertEqual(defer(["X", "a"], ["X"]), ["a", "X"])
        self.assertEqual(defer(ranked, []), ranked)
