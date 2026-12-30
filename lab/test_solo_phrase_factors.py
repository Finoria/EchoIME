import sys
import unittest
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from lab import solo_phrase_factors as factors


class FactorTests(unittest.TestCase):
    def test_positions_balanced(self):
        orders = [factors.order(i) for i in range(8)]
        for sequence in orders:
            self.assertCountEqual(sequence, factors.MODES)
        for position in zip(*orders):
            self.assertEqual(Counter(position), dict.fromkeys(factors.MODES, 2))

    def run_mock(self, replay):
        modules = {
            "lab.solo": SimpleNamespace(Solo=Mock()),
            "lab.solo_host": SimpleNamespace(BASE=None),
        }
        with (
            patch.dict(sys.modules, modules),
            patch.object(factors, "version", return_value=["fixture"]),
            patch.object(factors, "build", return_value={}),
            patch.object(factors, "replay", replay),
            patch.object(Path, "write_bytes"),
            patch("builtins.print"),
        ):
            factors.main(Path("."))

    def test_comparison_matrix(self):
        replay = Mock(return_value=([((1, 2, 3, 0), "same")] * 3, (0, 0)))
        self.run_mock(replay)
        pairs = Counter(
            (call.args[2][0], call.args[3]) for call in replay.call_args_list
        )
        self.assertEqual(
            pairs, {(m, gap): 8 for m in factors.MODES for gap in (35, 65)}
        )
        self.assertTrue(
            all(
                call.kwargs["service_target"] is factors.serve
                for call in replay.call_args_list
            )
        )

    def test_reject_changed_order(self):
        result = [((1, 2, 3, 0), "same")] * 3
        replay = Mock(
            side_effect=[
                (result, (0, 0)),
                ([result[0], ((1, 2, 3, 0), "changed"), result[2]], (0, 0)),
            ]
        )
        with self.assertRaisesRegex(RuntimeError, "changed order"):
            self.run_mock(replay)
