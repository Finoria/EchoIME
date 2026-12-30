import unittest
from concurrent.futures import Future
from types import SimpleNamespace
from unittest.mock import Mock, patch

from lab.solo_phrase_background import attach, snapshot


class PublicationTests(unittest.TestCase):
    def test_unavailable(self):
        pending = Future()
        pending.result = Mock(side_effect=AssertionError("must not wait"))
        self.assertIsNone(snapshot(pending))
        pending.cancel()
        self.assertIsNone(snapshot(pending))
        failed = Future()
        failed.set_exception(OSError("unreadable"))
        self.assertIsNone(snapshot(failed))
        rejected = Future()
        rejected.set_result(None)
        self.assertIsNone(snapshot(rejected))

    def test_publication_mid_rank(self):
        future = Future()
        index = object()
        old = list(range(18))

        def rank(*args):
            if not future.done():
                future.set_result(index)
            return old

        worker = SimpleNamespace(rank_query=rank, model=SimpleNamespace(homophones={}))
        host = SimpleNamespace(open_predictor=lambda: worker)
        attach(host, future, Mock())
        engine = host.open_predictor()
        with patch(
            "lab.solo_phrase_background.suggest", return_value=([], old)
        ) as suggest:
            for expected in (None, index):
                engine.rank_query("", "", ("nbc", SimpleNamespace(weights={})), None)
                self.assertIs(suggest.call_args.args[4], expected)

    def test_context_and_memory_bypass(self):
        worker = SimpleNamespace(
            rank_query=Mock(return_value=list(range(18))),
            model=SimpleNamespace(homophones={"yu"}),
        )
        host = SimpleNamespace(open_predictor=lambda: worker)
        attach(host, Future(), Mock())
        engine = host.open_predictor()
        with patch("lab.solo_phrase_background.suggest") as suggest:
            for key, left, right, weights in [
                ("nbc", "左", "", {}),
                ("nbc", "", "右", {}),
                ("nbc", "", "", {"词": 1}),
                ("yu", "", "", {}),
            ]:
                engine.rank_query(
                    left, right, (key, SimpleNamespace(weights=weights)), None
                )
            suggest.assert_not_called()
