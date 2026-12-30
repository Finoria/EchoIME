import unittest

from lab.solo_phrase_paced import describe


class TimingTests(unittest.TestCase):
    def setUp(self):
        self.ids = ["0101", "0102"]
        self.times = {"0101": 1.0, "0102": 1.036}
        self.words = "\t".join(str(i) for i in range(19))
        self.frames = [
            ("0101", 1.005, "D", "甲"),
            ("0101", 1.016, "F", "甲"),
            ("0102", 1.044, "D", "乙"),
            ("0102", 1.068, "F", self.words),
        ]

    def test_each_key_has_its_own_origin(self):
        metrics, words = describe(self.ids, self.times, self.frames, 35)
        self.assertEqual(words, self.words)
        self.assertEqual([round(v) for v in metrics], [5, 8, 32, 1])

    def test_incomplete_or_wrong_final(self):
        for frames in (
            self.frames[1:],
            self.frames[:-1],
            self.frames + [self.frames[1]],
            self.frames[:-1] + [("0102", 1.068, "F", "乙")],
        ):
            with self.assertRaises(RuntimeError):
                describe(self.ids, self.times, frames, 35)
