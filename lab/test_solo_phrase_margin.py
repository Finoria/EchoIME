import unittest

from lab.solo_phrase_margin import variants


class MarginTests(unittest.TestCase):
    def setUp(self):
        self.priors = {"他": -4, "她": -6}

    def test_empty(self):
        self.assertFalse(any(variants([], {}, self.priors).values()))

    def test_stable_ties_and_source_order(self):
        batch = ["你保存", "你保持", "你变成", "你本次"]
        scores = dict(zip(batch, [-16, -16, -14, -19]))
        result = variants(batch, scores, self.priors)
        self.assertEqual(result["top1"], ("你变成",))
        self.assertEqual(result["top2"], ("你保存", "你变成"))
        self.assertEqual(result["gap2"], tuple(batch[:3]))
        self.assertEqual(result["fixed_or_close"], tuple(batch[:3]))

    def test_no_forced_weak_option(self):
        scores = {"我客票": -22, "我开票": -20}
        result = variants(list(scores), scores, self.priors)
        self.assertFalse(result["bounded"])
        self.assertEqual(result["fixed_or_best"], ("我开票",))

    def test_shared_prior_changes_only_ta(self):
        scores = {"你保存": -19, "她保存": -20, "他保存": -18, "她厨房": -21}
        result = variants(list(scores), scores, self.priors)
        self.assertEqual(result["shared"], ("她保存", "他保存"))
        self.assertEqual(result["fixed"], ("他保存",))
        self.assertEqual(result["bounded"], ("你保存", "他保存"))
