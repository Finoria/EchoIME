"""Synthetic, model-free checks for the optional expansion layer."""

import unittest

from expand import matches, order, splits

from predict import rank


class Tests(unittest.TestCase):
    def test_boundaries(self):
        self.assertIn(("s", "h"), splits("sh", set()))
        self.assertIn(("f", "a"), splits("fa", {"fa", "a"}))
        self.assertIn(("xi", "a"), splits("xi'a", {"xi", "a", "xia"}))
        self.assertNotIn(("xia",), splits("xi'a", {"xi", "a", "xia"}))
        for key in ("x''a", "a1", "z" * 25, "'xx", "<x>"):
            self.assertFalse(splits(key, set()))

    def test_readings(self):
        readings = {"重": ["zhong", "chong"], "庆": ["qing"]}
        self.assertTrue(matches("重庆", "chongqing", ("ch", "q"), readings))
        self.assertFalse(matches("重庆", "zhongqing", ("ch", "q"), readings))
        self.assertFalse(matches("重庆", "chongqing", ("c", "quan"), readings))
        self.assertFalse(matches("重庆", "chongqing", ("c",), readings))

    def test_original(self):
        words = ["问题", "文体", "物体"]
        scores = dict(zip(words, [-7, -4, -4], strict=True))
        self.assertEqual(order(words, 3, scores), rank(words, {}, scores))

    def test_limit(self):
        words = [str(i) for i in range(210)]
        scores = dict.fromkeys(words, -20)
        scores[words[-1]] = 0
        result = order(words, 18, scores)
        self.assertEqual(len(result), 18)
        self.assertEqual(result[0], words[-1])


if __name__ == "__main__":
    unittest.main()
