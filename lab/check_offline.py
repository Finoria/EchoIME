"""Offline regressions with Python networking denied before Echo imports.

Only the disposable Python worker is instrumented. This is not a firewall or
traffic capture for Windows, native libraries, or child executables.
"""

import argparse
import os
import runpy
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STANDALONE = ("solo", "solo_wake", "solo_trial", "solo_adapt")
CASES = (
    "ollama",
    "core",
    "distribution",
    "extensions",
    "context",
    "learn",
    "trained",
    "private",
    "exclude",
    *STANDALONE,
)


def check_modules(case):
    import unittest

    if case == "visits":
        # A focused rerun, already covered by the full core suite.
        names = (
            "test_broker.BrokerTests",
            "test_center.CenterTests.test_management_round_trip_during_confirmation",
            "test_learning.LearningTests.test_guard_cannot_commit_the_enclosing_receipt",
        )
    else:
        folder = {"core": ROOT, "distribution": ROOT / "distribution",
                  "extensions": ROOT / "lab"}[case]
        sys.path.insert(0, str(folder))
        # test_setup_window is a separate packaged UI driver. The four
        # standalone suites set process state before importing the engine.
        excluded = {"test_setup_window", *("test_" + name for name in STANDALONE)}
        names = [p.stem for p in sorted(folder.glob("test_*.py"))
                 if p.stem not in excluded]
    suite = unittest.defaultTestLoader.loadTestsFromNames(names)
    result = unittest.TextTestRunner(verbosity=1).run(suite)
    if not result.wasSuccessful() or result.skipped or not result.testsRun:
        raise RuntimeError(f"Incomplete suite: {case}, skipped: {len(result.skipped)}")


def exercise(case):
    import socket

    # ONNX Runtime calls platform.system(), which asks for the local computer
    # name too. Supply a synthetic label, keeping DNS and socket creation denied.
    socket.gethostname = lambda: "echo-test"
    blocked = []

    def deny(event, args):
        if event == "http.client.connect":
            # Keep only a yes/no check for the fixed local service, never input.
            local = args[1:3] == ("127.0.0.1", 11434)
            blocked.append("ollama" if local else "unexpected-http")
        elif event.startswith("socket.") or event == "urllib.Request":
            blocked.append(event)
        else:
            return
        raise PermissionError("Offline regression: networking disabled")

    sys.addaudithook(deny)
    # Confirm the hook fires before a socket exists. No remote address is used.
    try:
        with socket.socket():
            raise RuntimeError("Socket guard inactive")
    except PermissionError:
        if blocked != ["socket.__new__"]:
            raise
    blocked.clear()

    sys.path.insert(0, str(ROOT))
    if case == "ollama":
        from drama import chat

        try:
            chat("合成测试", {"角色": "示例"}, 8, 1)
        except ValueError as error:
            if "本机 Qwen 请求失败" not in str(error) or blocked != ["ollama"]:
                raise
        else:
            raise RuntimeError("Expected offline role generation to stop")
        blocked.clear()
    elif case in ("core", "distribution", "extensions", "visits"):
        check_modules(case)
    elif case in STANDALONE or case == "name_keys":
        os.environ["ECHO_TEST_SOLO_SOURCE"] = "1"
        sys.argv = [case, "-q"]
        suite = case
        if case == "name_keys":
            # Extra diagnostic run. Keep the normal uninstrumented trial in CASES.
            suite = "solo_trial"
            os.environ["ECHO_TEST_NAME_KEYS"] = "1"
            sys.argv.append("TrialTests.test_local_native")
        try:
            runpy.run_module("lab.test_" + suite, run_name="__main__", alter_sys=True)
        except SystemExit as error:
            if error.code != 0:
                raise
        else:
            raise RuntimeError("Standalone suite did not run")
    else:
        sys.argv = ["smoke_native.py", "--dual", "--from-source", "--" + case]
        import smoke_native

        smoke_native.main()
    if blocked:
        raise RuntimeError(f"Unexpected network attempts: {sorted(set(blocked))}")
    print(f"PASS offline {case}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=(*CASES, "visits", "name_keys"))
    args = parser.parse_args()
    if args.case:
        # Also isolate direct single-case runs.
        with tempfile.TemporaryDirectory() as tmp:
            for key in list(os.environ):
                if key.upper().startswith("ECHO_"):
                    del os.environ[key]
            os.environ.update(LOCALAPPDATA=tmp, APPDATA=tmp)
            if not __debug__:
                raise RuntimeError("Keep assertions enabled")
            exercise(args.case)
        return

    bins = ROOT / "native/diagnostics/solo"
    missing = [f"{arch}/{name}" for arch in ("x64", "x86")
               for name in ("EchoTIP.dll", "ContextSmoke.exe", "Smoke.exe")
               if not (bins / arch / name).is_file()]
    if missing:
        raise RuntimeError(f"Missing {missing}. Build native/build.ps1 -SoloFromSource first.")
    failures = []
    for case in CASES:
        proc = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-X",
                "utf8",
                str(Path(__file__).resolve()),
                "--case",
                case,
            ],
            cwd=ROOT,
            # The Tk-heavy core suite alone can take over 220 s under load.
            # Keep each individual input, model and client timeout unchanged.
            timeout=360 if case == "core" else 180,
            check=False,
        )
        if proc.returncode:
            failures.append(case)
    if failures:
        raise RuntimeError(f"Failed offline checks: {failures}")
    print(f"PASS {len(CASES)} offline checks")


if __name__ == "__main__":
    main()
