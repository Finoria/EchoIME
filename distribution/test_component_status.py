"""Synthetic component probes. No system registration or live user input."""

import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from component_status import describe, probe


class ComponentStatus(unittest.TestCase):
    def test_report_is_read_only_and_distinguishes_versions(self):
        with (
            TemporaryDirectory() as folder,
            patch("component_status.subprocess.run") as run,
        ):
            base = Path(folder)
            (base / "native").mkdir()
            script = base / "native/setup.ps1"
            for version in ("0.9.0", "0.9.2"):
                script.write_text(
                    f"$version=Join-Path $root '{version}'\n", encoding="utf8"
                )
                for state in ("Fresh", "Shared", "Conflict"):
                    run.return_value = subprocess.CompletedProcess(
                        [], 0, f"Echo registration: {state}\r\n".encode()
                    )
                    self.assertIn(f"Echo native {version} / {state}", describe(base))
                    self.assertEqual(
                        run.call_args.args[0][-3:], [script, "-Action", "Probe"]
                    )
                    self.assertEqual(run.call_args.kwargs["timeout"], 15)
            script.write_text("unrecognized", encoding="utf8")
            run.reset_mock()
            with self.assertRaises(ValueError):
                describe(base)
            run.assert_not_called()

    def test_ambiguous_or_failed_probe_never_reports_a_match(self):
        with patch("component_status.subprocess.run") as run:
            for code, text in [
                (0, b""),
                (1, b"Echo registration: Shared"),
                (0, b"Echo registration: SharedX"),
                (0, b"Echo registration: Shared\nEcho registration: Conflict"),
            ]:
                run.return_value = subprocess.CompletedProcess([], code, text)
                self.assertEqual(probe(Path.cwd()), "Unknown")
            for error in (OSError(), subprocess.TimeoutExpired("probe", 15)):
                run.side_effect = error
                self.assertEqual(probe(Path.cwd()), "Unknown")
