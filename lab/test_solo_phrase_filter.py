import unittest
from unittest.mock import Mock

from lab.solo_phrase_filter import keep, scored


class FilterTests(unittest.TestCase):
    def test_empty_skips_inference(self):
        model = Mock()
        for lift in (False, True):
            self.assertEqual(scored(model, [], lift=lift), {})
        model.score.assert_not_called()

    def test_threshold_keeps_order_and_boundary(self):
        words = ["你保存", "你本次", "你保持"]
        model = Mock()
        model.score.return_value = dict(zip(words, [-18, -18.1, -13]))
        scores = scored(model, words, lift=False)
        model.score.assert_called_once_with("", words)
        self.assertEqual(keep(words, scores, -18), ["你保存", "你保持"])
        self.assertEqual(words, ["你保存", "你本次", "你保持"])

    def test_lift_deduplicates_shared_parts(self):
        words = ["你保存", "你保持", "我保存"]
        model = Mock()
        model.score.return_value = dict(
            zip(words + ["你", "保存", "保持", "我"], [-16, -17, -14, -6, -10, -9, -5])
        )
        self.assertEqual(scored(model, words, lift=True), dict(zip(words, [0, -2, 1])))
        model.score.assert_called_once_with("", words + ["你", "保存", "保持", "我"])
