import unittest
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

from lab.solo_runtime_probe import schedule


class RuntimeProbeTests(unittest.TestCase):
    def setUp(self):
        self.engine = SimpleNamespace(model=None, pool=Mock(), interrupt=Event())
        self.host = SimpleNamespace(
            engine=self.engine,
            stop=Event(),
            ai=True,
            policy=SimpleNamespace(private=False, version=1),
        )
        self.loader = Mock()

    def test_no_queue_before_ready_or_after_load(self):
        self.host.engine = None
        self.assertIsNone(schedule(self.host))
        self.host.engine = self.engine
        self.engine.model = object()
        self.assertIsNone(schedule(self.host))
        self.engine.pool.submit.assert_not_called()

    def test_replaced_engine_drops_job(self):
        schedule(self.host, self.loader)
        self.host.engine = None
        self.assertEqual(self.engine.pool.submit.call_args.args[0](), "skipped")
        self.loader.assert_not_called()

    def test_cancelled_predictor_drops_job(self):
        schedule(self.host, self.loader)
        self.engine.interrupt.set()
        self.assertEqual(self.engine.pool.submit.call_args.args[0](), "skipped")
        self.loader.assert_not_called()

    def test_shutdown_race(self):
        def shutdown(task):
            self.host.stop.set()
            raise RuntimeError("closed")

        self.engine.pool.submit.side_effect = shutdown
        self.assertIsNone(schedule(self.host))

    def test_unexpected_pool_error_is_visible(self):
        self.engine.pool.submit.side_effect = RuntimeError("broken")
        with self.assertRaisesRegex(RuntimeError, "broken"):
            schedule(self.host)

    def test_missing_runtime_does_not_load_model(self):
        with patch("lab.solo_runtime_probe.sys", modules={}):
            self.loader.side_effect = OSError("unavailable")
            schedule(self.host, self.loader)
            self.assertEqual(self.engine.pool.submit.call_args.args[0](), "failed")
            self.loader.assert_called_once_with("onnxruntime")
            self.assertIsNone(self.engine.model)
