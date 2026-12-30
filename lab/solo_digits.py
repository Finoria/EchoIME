"""Synthetic isolated digit-key regression. Build with -SoloSmoke -SpaceDiagnostics."""

import argparse
import os
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch

from lab.build_solo import DATA


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rapid", action="store_true")
    rapid = parser.parse_args().rapid
    marker = "ECHO_RAPID_TEST" if rapid else "ECHO_DIGIT_STRESS"
    with (
        tempfile.TemporaryDirectory() as root,
        patch.dict(
            os.environ,
            {
                "LOCALAPPDATA": root,
                "ProgramW6432": str(DATA / "empty-program-files"),
            },
        ),
    ):
        from lab.solo_host import BASE, SoloHost
        from lab.solo_trial import configure

        assert BASE is None
        host = SoloHost(Path(root) / "test.db")
        configure(host, (), False, False, False, False, True, True)
        host.start()
        try:
            if not host.ready.wait(10) or host.error:
                raise RuntimeError(host.error or "startup timeout")
            failures = []
            for arch in ("x86", "x64"):
                exe = (
                    Path(__file__).resolve().parents[1]
                    / "native/diagnostics/digits"
                    / arch
                    / "Smoke.exe"
                )
                print(arch, flush=True)
                env = {k: v for k, v in os.environ.items() if not k.startswith("ECHO_")}
                env[marker] = "1"
                result = subprocess.run(
                    [str(exe)],
                    check=False,
                    cwd=exe.parent,
                    timeout=115,
                    env=env,
                    capture_output=True,
                    encoding="utf8",
                    errors="replace",
                )
                print(result.stdout, result.stderr, flush=True)
                expected = (
                    [
                        f"RAPID mode={mode} delay={delay} total=10 "
                        for delay in (0, 12, 45, 180)
                        for mode in range(3)
                    ]
                    if rapid
                    else ["DIGIT total=48 "]
                )
                if result.returncode or any(
                    result.stdout.count(s) != 1 for s in expected
                ):
                    failures.append(arch)
            if failures:
                raise RuntimeError(failures)
        finally:
            host.shutdown()


if __name__ == "__main__":
    main()
