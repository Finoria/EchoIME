import unittest
from unittest.mock import Mock

from lab.solo_phrase_process import (
    GAPS,
    Remote,
    rank,
    schedule,
    summarize,
    trials,
    validate,
)


class ProcessProbeTests(unittest.TestCase):
    def test_warmup_compares_same_delays_and_rotates_order(self):
        cases = list(trials(6, warmup=True))
        self.assertEqual(len(cases), 72)
        for delay in (0, 150, 300, 500):
            modes = [mode for _, d, mode in cases if d == delay]
            for offset in range(3):
                self.assertCountEqual(
                    modes[offset::3], [False, "runtime", "standby"] * 2
                )
        for i in range(6):
            delays = [d for r, d, m in cases if r == i and m == "runtime"]
            self.assertEqual(
                delays, [500, 300, 150, 0] if i % 2 else [0, 150, 300, 500]
            )

    def test_standby_balanced_positions(self):
        cases = list(trials(6))
        self.assertEqual(len(cases), 36)
        for delay in (0, 500):
            modes = [mode for _, d, mode in cases if d == delay]
            for offset in range(3):
                self.assertCountEqual(modes[offset::3], [False, True, "standby"] * 2)

    def test_standby_activation_waits_for_ready(self):
        worker = Remote.__new__(Remote)
        worker.request = Mock(return_value="ready")
        self.assertIs(worker.activate(), worker)
        worker.request.assert_called_once_with("initialize")
        worker.request.return_value = "idle"
        with self.assertRaisesRegex(RuntimeError, "activation failed"):
            worker.activate()

    def test_balanced_gap_order(self):
        pairs = list(schedule(len(GAPS), GAPS))
        self.assertEqual(len(pairs), 2 * len(GAPS) ** 2)
        for i, first in enumerate(GAPS):
            batch = [(gap, remote) for r, gap, remote in pairs if r == i]
            self.assertEqual(batch[0], (first, bool(i % 2)))
            self.assertCountEqual(
                batch, [(gap, remote) for gap in GAPS for remote in (True, False)]
            )

    def test_per_key_stalls_exclude_final_and_drift(self):
        stats = summarize([(0, 5, 20, 21, 300, -40), (0, 6, 22, 23, 400, 1)])
        self.assertEqual(
            stats[6:], ("maxD", 23, "over20_by_key", 0, 1, 2, "max_abs_drift", 40)
        )

    def test_synthetic_only(self):
        for key in ("n", "nb", "nbc", "nbz"):
            self.assertEqual(validate(key), key)
        for key in ("", "other", "rss", None):
            with self.assertRaisesRegex(RuntimeError, "unexpected spelling"):
                rank(None, key)

    def test_timeout_before_read(self):
        worker = Remote.__new__(Remote)
        worker.pipe = Mock()
        worker.pipe.poll.return_value = False
        with self.assertRaisesRegex(RuntimeError, "helper timeout"):
            worker.receive()
        worker.pipe.recv.assert_not_called()

    def test_failed_exit_is_not_success(self):
        worker = Remote.__new__(Remote)
        worker.pipe = Mock()
        worker.pipe.__enter__ = Mock()
        worker.pipe.__exit__ = Mock(return_value=False)
        worker.process = Mock()
        worker.process.is_alive.return_value = True
        worker.process.exitcode = 1
        with self.assertRaisesRegex(RuntimeError, "helper failed"):
            worker.close()
        worker.process.terminate.assert_called_once()
