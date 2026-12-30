import unittest

from lab.solo_space_audit import classify


class AuditTests(unittest.TestCase):
    def test_fix_and_regression(self):
        self.assertEqual(classify("打印", "电影", "电影"), "fix")
        self.assertEqual(classify("电影", "打印", "电影"), "loss")

    def test_change_between_misses(self):
        self.assertEqual(classify("打印", "定义", "电影"), "other")

    def test_unchanged(self):
        self.assertEqual(classify("电影", "电影", "电影"), "hit")
        self.assertEqual(classify("打印", "打印", "电影"), "miss")
