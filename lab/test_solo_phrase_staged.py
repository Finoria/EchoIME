import unittest
from unittest.mock import Mock, patch

from lab.solo_phrase_staged import Staged


class StagedTests(unittest.TestCase):
    def setUp(self):
        self.host = Mock(ai=True)
        self.host.policy.private = False
        self.send = self.host.show
        self.send.return_value = True
        self.executor = Mock()
        self.state = Staged(self.host, self.executor, "fixture", b"digest")

    def show(self, stage="F", words=("词",)):
        return self.host.show(1, "0101", stage, "ci", words)

    def test_one_shot_order(self):
        self.show()
        self.executor.submit.assert_not_called()
        self.host.build_query()
        self.host.build_query()
        self.executor.submit.assert_called_once()
        self.show("D")
        self.show("R")
        self.show(words=())
        self.send.return_value = False
        self.assertFalse(self.show())
        self.executor.submit.assert_called_once()
        self.send.return_value = True
        self.show()
        self.show()
        self.assertEqual(self.executor.submit.call_count, 2)
        self.assertEqual(self.state.trigger, "0101")

    def test_revocation_before_final(self):
        self.host.build_query()
        self.host.policy.private = True
        self.show()
        self.assertIsNone(self.state.loader)
        self.executor.submit.assert_called_once()

    def test_basic_does_no_work(self):
        for ai, private in [(False, False), (True, True)]:
            self.host.ai = ai
            self.host.policy.private = private
            self.host.build_query()
            self.show()
        self.executor.submit.assert_not_called()

    def test_rejected_index_is_not_published_as_valid(self):
        self.host.build_query()
        self.show()
        publish = self.executor.submit.call_args.args[0]
        with (
            patch("lab.solo_phrase_staged.version", return_value=["fixture"]),
            patch("lab.solo_phrase_staged.load", return_value=None) as loader,
        ):
            publish()
            loader.assert_called_once_with("fixture", b"digest", ["fixture"])
        self.assertIsNone(self.state.index.result(timeout=0))
