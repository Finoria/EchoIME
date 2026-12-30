import unittest
from collections import Counter
from itertools import product

from lab.solo_space_warmup import MODES, cases, parse


class SpaceWarmupTests(unittest.TestCase):
    def test_retry_is_not_counted_as_first_try(self):
        for retry, ranked, expected in [
            (0, 1, "movie"),
            (1, 1, "retry-movie"),
            (0, 0, "print"),
            (1, 0, "retry-print"),
        ]:
            line = f"AUDIT ms=0 retry={retry} ranked={ranked} us=14520"
            self.assertEqual(parse(line, 0), (expected, 14.52))

    def test_rejects_wrong_delay_or_old_harness(self):
        for line in (
            "AUDIT ms=90 retry=1 ranked=1 us=3",
            "AUDIT ms=0 retry=1 ranked=1",
            "AUDIT ms=0 retry=2 ranked=1 us=2",
        ):
            with self.assertRaises(RuntimeError):
                parse(line, 0)

    def test_balanced_modes_and_architectures(self):
        rows = list(cases())
        expected = list(product(("x86", "x64"), (0, 90, 500), MODES))
        self.assertEqual(Counter(rows), Counter(expected * 3))
        for offset in range(3):
            self.assertCountEqual(rows[offset::3], expected)
