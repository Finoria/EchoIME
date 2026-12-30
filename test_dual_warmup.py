"""The new dual preheat setting is opt-in, cancellable and independent of Qwen."""

import sys
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch

from broker import Residency
from center import Center
from echo_dual import Background
from predict import DUAL_WARM
from test_prediction import Fake


def drain(engine):
    engine.pool.submit(lambda: None).result(3)
    engine.loader.submit(lambda: None).result(3)


class Preload(unittest.TestCase):
    def pair(self, fast, writer=Fake):
        engine = Background(fast, factory=writer)
        engine.enable_async_load()
        self.addCleanup(engine.close)
        return engine

    def test_on_demand_and_legacy_modes_do_not_start_fast(self):
        fast, writer = Mock(), Mock(side_effect=Fake)
        engine = self.pair(fast, writer)
        control = Residency()
        control.update(engine, DUAL_WARM, False, 1)
        control.update(engine, "按需加载", True, 2)
        drain(engine)
        writer.assert_not_called()
        control.update(engine, "启动预热", True, 3)
        drain(engine)
        fast.assert_not_called()
        for t in (4, 5, 6):
            control.update(engine, DUAL_WARM, True, t)
        drain(engine)
        writer.assert_called_once()
        fast.assert_called_once()
        self.assertEqual(engine.warm_state(), "ready")
        self.assertFalse(engine.model.scored or engine.model.calls)
        self.assertFalse(engine.cache.rows)
        self.assertTrue(engine.pool.submit(engine._ready).result(2))
        self.assertIs(engine.fast, fast.return_value)
        fast.assert_called_once()
        control.update(engine, DUAL_WARM, False, 7)
        drain(engine)
        fast.return_value.close.assert_called_once()
        self.assertIsNone(engine.model)

    def test_disable_while_loading_does_not_wait_or_adopt_late_model(self):
        release, started = Event(), Event()
        late = Mock()

        def load():
            started.set()
            release.wait(5)
            return late

        engine = self.pair(load)
        self.addCleanup(release.set)
        control = Residency()
        control.update(engine, DUAL_WARM, True, 1)
        self.assertTrue(started.wait(2))
        self.assertEqual(engine.warm_state(), "loading")
        self.assertFalse(engine.pool.submit(engine._ready).result(2))
        control.update(engine, DUAL_WARM, False, 2)
        engine.pool.submit(lambda: None).result(2)
        self.assertIsNone(engine.loading)
        self.assertIsNone(engine.model)
        release.set()
        drain(engine)
        late.close.assert_called_once()
        self.assertIsNone(engine.fast)

    def test_failed_preheat_never_claims_ready(self):
        for failed in ("fast", "writer"):
            with self.subTest(backend=failed):
                broken = Mock(side_effect=RuntimeError("synthetic unavailable"))
                engine = self.pair(
                    broken if failed == "fast" else Mock(),
                    broken if failed == "writer" else Fake,
                )
                engine.warmup_dual()
                drain(engine)
                self.assertEqual(engine.warm_state(), "failed")
                if failed == "fast":
                    self.assertIsNotNone(engine.model)

    def test_preview_preheats_only_on_request_and_preserves_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.db"
            fast = Mock(side_effect=lambda: Mock())
            engine = self.pair(fast)
            with (
                patch.object(sys, "argv", ["center.py", "--dual"]),
                patch("center.make_engine", return_value=engine) as make,
            ):
                root = tk.Tk()
                root.withdraw()
                a = Center(root, path)
                try:
                    self.assertIn(DUAL_WARM, a.load_choice["values"])
                    self.assertEqual(a.load_mode.get(), "按需加载")
                    make.assert_not_called()
                    a.load_mode.set(DUAL_WARM)
                    a.change_load_mode()
                    drain(engine)
                    make.assert_called_once()
                    a.warm_label(engine)
                    self.assertIn("已就绪", a.status["text"])
                    a.sync()
                    fast.assert_called_once()
                    a.private.set(True)
                    a.apply_policy()
                    drain(engine)
                    self.assertFalse(a.preview_warm)
                    self.assertIsNone(engine.model)
                    a.ai.set(False)
                    a.save()
                    a.private.set(False)
                    a.apply_policy()
                    drain(engine)
                    fast.assert_called_once()
                    a.ai.set(True)
                    a.save()
                    drain(engine)
                    self.assertEqual(fast.call_count, 2)
                    a.last_lookup = time.monotonic() - 60
                    a.lex = Mock()
                    root.after_cancel(a.timer)
                    a.refresh()
                    self.assertIsNone(a.lex)
                    self.assertIs(a.engine, engine)
                    self.assertEqual(engine.warm_state(), "ready")
                finally:
                    a.engine = None
                    root.update_idletasks()
                    a.close()
            with patch.object(sys, "argv", ["center.py"]):
                root = tk.Tk()
                root.withdraw()
                a = Center(root, path)
                try:
                    self.assertNotIn(DUAL_WARM, a.load_choice["values"])
                    self.assertEqual(a.load_mode.get(), "启动预热")
                    a.save()
                    self.assertEqual(a.book.config()["load_mode"], DUAL_WARM)
                    a.load_mode.set("按需加载")
                    a.change_load_mode()
                    self.assertEqual(a.book.config()["load_mode"], "按需加载")
                finally:
                    root.update_idletasks()
                    a.close()


if __name__ == "__main__":
    unittest.main()
