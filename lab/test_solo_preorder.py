"""Deterministic checks of the offline provisional reorder experiment."""

import unittest

from lab.solo_preorder import promote


class PreorderTests(unittest.TestCase):
    def setUp(self):
        self.words = list("甲乙丙丁戊己庚辛")
        self.table = {"abc": (tuple(self.words), 6, False)}

    def test_only_existing_candidates_move(self):
        result = promote(self.table, "abc", self.words)
        self.assertEqual(result, list("庚甲乙丙丁戊己辛"))
        self.assertEqual(self.words, list("甲乙丙丁戊己庚辛"))

    def test_protected_top(self):
        for slot in range(1, len(self.words)):
            table = {"abc": (tuple(self.words), slot, True)}
            result = promote(table, "abc", self.words)
            self.assertEqual(
                result,
                self.words
                if slot < 6
                else [
                    self.words[0],
                    self.words[slot],
                    *self.words[1:slot],
                    *self.words[slot + 1 :],
                ],
            )

    def test_no_interference(self):
        for kwargs in (
            {"enabled": False},
            {"before": "上文"},
            {"after": "下文"},
            {"weights": {"甲": 0.2}},
        ):
            self.assertIs(promote(self.table, "abc", self.words, **kwargs), self.words)
        self.assertIs(promote(self.table, "unknown", self.words), self.words)
        for altered in (self.words[:-1], self.words[::-1], [*self.words, "壬"]):
            self.assertIs(promote(self.table, "abc", altered), altered)

    def test_invalid_slot(self):
        for slot in (-1, 0, 8):
            self.assertIs(
                promote({"abc": (tuple(self.words), slot, False)}, "abc", self.words),
                self.words,
            )


if __name__ == "__main__":
    unittest.main()
