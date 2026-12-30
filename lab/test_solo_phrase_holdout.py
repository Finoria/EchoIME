import unittest
from unittest.mock import Mock, patch

from lab.solo_phrase_holdout import filtered, holdout


class HoldoutTests(unittest.TestCase):
    def test_disjoint_keys_and_text(self):
        db = Mock()
        db.execute.return_value = [("gk",), ("cr",)]
        entries = [("公开", ["gong", "kai"], 1), ("承认", ["cheng", "ren"], 1)]
        with (
            patch("lab.solo_phrase_holdout.suffix_pool", return_value=["cr"]),
            patch("lab.solo_phrase_holdout.rows", return_value=entries),
        ):
            result = holdout(db, [("phrase", "wgk", "你公开")])
        self.assertIn(("phrase", "wogk", "我公开"), result)
        self.assertFalse(
            any(k == "wgk" or k.endswith("cr") or w == "你公开" for _, k, w in result)
        )

    def test_frozen_batch(self):
        model = Mock()
        batch = ("你可靠", "你开口", "你看看")
        model.score.return_value = dict(zip(batch, [-18, -18.01, -15]))
        self.assertEqual(filtered(model, batch), ("你可靠", "你看看"))
        model.score.assert_called_once_with("", list(batch))
        self.assertEqual(filtered(model, ()), ())
        model.score.assert_called_once()
