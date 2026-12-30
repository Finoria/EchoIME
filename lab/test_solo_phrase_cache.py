import unittest
from collections import Counter
from itertools import combinations
from unittest.mock import Mock

from lab.solo_phrase_cache import combine, lookup
from lab.solo_phrase_pool import fill


class CacheTests(unittest.TestCase):
    def test_wide_prefix_suffices(self):
        words = list("甲乙丙丁戊己庚辛")
        scores = dict(zip(words, [-16, -11, -13, -14, -14, -12, -17, -15]))
        cached = fill([], words, scores, -16)
        for n in range(5):
            for base in combinations([*words, "外"], n):
                self.assertEqual(combine(base, cached), fill(base, words, scores, -16))

    def test_empty_hit_distinct_from_missing(self):
        model = Mock()
        table = {(False, ("你保存",)): ()}
        stats = Counter()
        self.assertEqual(lookup(table, model, ["你保存"], False, stats), ())
        self.assertEqual(lookup(table, model, [], True, stats), ())
        model.score.assert_not_called()
        self.assertEqual(stats, {"base_hit": 1})

    def test_stage_and_order_miss_do_not_populate(self):
        words = ["你保存", "你保持"]
        table = {(False, tuple(words)): tuple(words)}
        model = Mock()
        model.score.return_value = dict(zip(words, [-17, -15]))
        stats = Counter()
        self.assertEqual(lookup(table, model, words, True, stats), ("你保持",))
        self.assertEqual(
            lookup(table, model, words[::-1], False, stats), tuple(words[::-1])
        )
        self.assertEqual(stats, {"base_miss": 1, "wide_miss": 1})
        self.assertEqual(len(table), 1)
        self.assertEqual(model.score.call_count, 2)
