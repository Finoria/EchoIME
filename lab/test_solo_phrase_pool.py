import unittest
from types import SimpleNamespace

from lab.solo_phrase_pool import fill, pool, select
from lab.solo_rescue import additions


class PoolTests(unittest.TestCase):
    def test_expansion_bounds(self):
        decoder = SimpleNamespace(
            syllables=set(),
            terms=lambda t: (
                [("他", 1), ("她", 1)]
                if len(t) == 1
                else [(str(i), 1) for i in range(20)]
            ),
        )
        q = SimpleNamespace(words=[], weights={})
        wide = additions(decoder, "tbc", q, depth=18, cap=36)
        self.assertEqual(len(wide), 36)
        self.assertEqual(wide[:4], additions(decoder, "tbc", q))
        self.assertEqual(wide[-2:], ["他17", "她17"])
        for depth, cap in ((0, 4), (19, 4), (10, 0), (10, 37)):
            with self.assertRaises(ValueError):
                additions(decoder, "tbc", q, depth=depth, cap=cap)
        engine = SimpleNamespace(lex=SimpleNamespace(decoder=decoder), homophones={})
        self.assertNotIn("他0", pool(engine, "tbc", q, wide[:18], 18, 36))
        self.assertFalse(pool(engine, "tbc", q, wide[:17], 18, 36))

    def test_score_cap_and_order(self):
        words = list("甲乙丙丁戊己")
        scores = dict(zip(words, [-15, -16, -17, -18, -18, -15]))
        self.assertEqual(select(words, scores, relax=True), list("甲乙丙己"))
        self.assertEqual(fill(["丁"], words, scores, -16), list("丁甲己乙"))
        self.assertEqual(fill(words[:4], words, {}, -18), words[:4])

    def test_floor(self):
        self.assertEqual(select([], {}, relax=True), [])
        scores = {"甲": -18.5, "乙": -19.1}
        self.assertEqual(select(list(scores), scores, relax=True), ["甲"])
        self.assertFalse(select(list(scores), scores, relax=False))
