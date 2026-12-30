import unittest

from lab.solo_runtime_stages import describe


class StageTests(unittest.TestCase):
    provisional = ("D", 3, "我今天", "")
    ranked = ("R", 15, "我今天", "")
    final = ("F", 23, "我今天", "我今天\t下午")

    def test_initial_hit(self):
        metrics, result, early = describe(
            [self.provisional, self.ranked, self.final], 14
        )
        self.assertEqual(metrics, (3, 14, 15, 23, 8, 3))
        self.assertTrue(early)
        self.assertEqual(result, self.final[2:])

    def test_initial_miss(self):
        metrics, _, _ = describe([("D", 3, "我觉得", ""), self.ranked, self.final], 14)
        self.assertEqual(metrics[-1], 15)

    def test_combined_frame(self):
        metrics, _, early = describe([self.provisional, self.final], 14)
        self.assertFalse(early)
        self.assertEqual(metrics[2:5], (23, 23, 0))

    def test_invalid_trace(self):
        for frames, rank in (
            ([self.final], 20),
            ([self.provisional, self.final], 24),
            ([self.provisional, ("R", 15, "其他", ""), self.final], 14),
        ):
            with self.assertRaises(RuntimeError):
                describe(frames, rank)
