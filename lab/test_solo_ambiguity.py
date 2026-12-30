"""Small deterministic fixtures for the offline ambiguity comparison."""

import sqlite3
import unittest

from lab.solo_ambiguity import preserve_boundary, targets, transition


class AmbiguityTests(unittest.TestCase):
    def test_dictionary_selection(self):
        rows = [
            ("为家庭", ["wei", "jia", "ting"], 5),
            ("我今天", ["wo", "jin", "tian"], 8),
            ("五件套", ["wu", "jian", "tao"], 9),
            ("我今天", ["wo", "jin", "tian"], 1),
            ("我昨天", ["wo", "zuo", "tian"], 10),
        ]
        self.assertEqual(
            list(targets(rows, {"jt"}, {"wojt"})),
            [("whole", "wjt", "五件套"), ("whole", "wjt", "我今天")],
        )

    def test_phrase_not_double_counted(self):
        rows = [("分享", ["fen", "xiang"], 7), ("他分享", ["ta", "fen", "xiang"], 9)]
        result = list(targets(rows, {"fx"}, {"wfx"}))
        self.assertIn(("whole", "tafx", "他分享"), result)
        self.assertNotIn(("phrase", "tafx", "他分享"), result)
        self.assertIn(("phrase", "tafx", "她分享"), result)
        self.assertFalse(any(key == "wfx" for _, key, _ in result))

    def test_transitions(self):
        old = list("甲乙丙丁戊己庚")
        new = [old[-1], *old[:-1]]
        for word, expected in zip(
            "甲己庚辛", ("retained", "lost", "gained", "missed"), strict=True
        ):
            self.assertEqual(transition(old, new, word, 6), expected)
        self.assertEqual(transition(old, new, "甲", 1), "lost")

    def test_sixth_slot(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE dict_base(text TEXT)")
        db.execute("INSERT INTO dict_base VALUES('己')")
        words = tuple("甲乙丙丁戊己庚")
        table = {
            "kept": (words, 5, False),
            "skip": (words, 6, True),
            "other": (words[::-1], 6, True),
        }
        self.assertEqual(set(preserve_boundary(db, table)), {"kept", "other"})
        self.assertEqual(len(table), 3)


if __name__ == "__main__":
    unittest.main()
