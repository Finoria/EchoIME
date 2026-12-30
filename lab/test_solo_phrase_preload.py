import unittest
from collections import Counter

from lab.solo_phrase_preload import DELAYS, delays, schedule


class PreloadTests(unittest.TestCase):
    def test_paired_schedule(self):
        plan = list(schedule(6))
        self.assertEqual(len(plan), 48)
        first = Counter()
        for a, b in zip(plan[::2], plan[1::2], strict=True):
            self.assertEqual(a[:2], b[:2])
            self.assertNotEqual(a[2], b[2])
            first[a[1:]] += 1
        self.assertEqual(
            first, {(delay, mode): 3 for delay in DELAYS for mode in (False, True)}
        )

    def test_middle_key_stall(self):
        sent = {"01010": 1, "01011": 1.070, "01012": 1.140}
        received = {"01010": 1.005, "01011": 1.120, "01012": 1.151}
        self.assertEqual([round(v) for v in delays(sent, received)], [5, 50, 11])
        del received["01011"]
        with self.assertRaisesRegex(RuntimeError, "missing provisional"):
            delays(sent, received)
