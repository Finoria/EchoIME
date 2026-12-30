"""Validate the paced replay report with deterministic response times."""

import unittest

from lab.solo_paced import describe


class ReplayTest(unittest.TestCase):
    def test_cutoff(self):
        for ms, word, position in ((100, "我今天", 1), (100.001, "为家庭", 2)):
            with self.subTest(ms=ms):
                result = describe(
                    [
                        (8, "D", ["为家庭", "我今天"]),
                        (ms, "R", ["我今天"]),
                        (140, "F", ["我今天"]),
                    ],
                    0,
                    "我今天",
                )
                self.assertEqual((result["at100"], result["slot100"]), (word, position))
                self.assertEqual(result["slotFinal"], 1)

    def test_missing_or_below_first_page(self):
        result = describe(
            [(105, "D", ["我想要"]), (125, "F", list("一二三四五六") + ["我需要"])],
            0,
            "我需要",
        )
        self.assertIsNone(result["at100"])
        self.assertIsNone(result["slot100"])
        self.assertEqual(result["slotFinal"], 7)

    def test_invalid(self):
        for frames in (
            [],
            [(2, "D", ["你"])],
            [(2, "F", ["你"])],
            [(2, "D", [""]), (3, "F", ["你"])],
        ):
            with self.assertRaises(RuntimeError):
                describe(frames, 0, "你")


if __name__ == "__main__":
    unittest.main()
