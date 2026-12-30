import unittest
from types import SimpleNamespace
from unittest.mock import patch

from lab.solo_phrase_pairs import fixtures, missing_reason, stage


class PairTests(unittest.TestCase):
    def test_spelling(self):
        readings = {"登": ["deng"], "录": ["lu"], "电": ["dian"], "缆": ["lan"]}
        row = "dl 登录 电缆"
        with patch("lab.solo_phrase_pairs.PAIRS", row):
            self.assertEqual(list(fixtures(readings)), [("dl", "登录", "电缆")])
        for bad in (row + "\n" + row, "dy 登录 电缆", "dl 登录 登录"):
            with (
                patch("lab.solo_phrase_pairs.PAIRS", bad),
                self.assertRaises(ValueError),
            ):
                list(fixtures(readings))

    def test_stage(self):
        for target, expected in zip("甲乙丙丁", ["base", "missing", "cut", "kept"]):
            self.assertEqual(stage(target, ["甲"], ["丙", "丁"], ["丁"]), expected)

    def test_missing(self):
        decoder = SimpleNamespace(
            syllables=set(),
            terms=lambda t: [("你", 1)] if len(t) == 1 else [("登录", 1)],
        )
        engine = SimpleNamespace(lex=SimpleNamespace(decoder=decoder), homophones={})
        q = SimpleNamespace(words=["你电缆"], weights={})
        for word, reason in [
            ("你电缆", "ranked_out"),
            ("她登录", "head"),
            ("你道路", "suffix"),
            ("你登录", "cap"),
        ]:
            self.assertEqual(
                missing_reason(engine, "ndl", q, list(range(18)), word), reason
            )
        self.assertEqual(missing_reason(engine, "ndl", q, [], "你登录"), "guard")
