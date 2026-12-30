"""Replay a synthetic 22-choice result through isolated Windows TSF clients."""

import os
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch

from lab.build_solo import DATA
from lab.solo_first import Receipts
from lab.solo_postrank import supplement


def run(arch, feedback):
    from lab.solo_host import BASE, SoloHost
    from lab.solo_trial import configure

    if BASE is not None:
        raise RuntimeError("independent engine required")
    exe = (
        Path(__file__).resolve().parents[1]
        / "native/diagnostics/digits"
        / arch
        / "Smoke.exe"
    )
    host = SoloHost(":memory:")
    host.events = audit = Receipts()
    configure(host, (), False, False, False, False, expressions=feedback)
    original = host.show
    frames = []
    base = [f"候选{i}" for i in range(1, 19)]
    extended = supplement(base, ["你保存", "你补充", "你报错", "你编程"], limit=22)

    def controlled(h, seq, stage, label, words, parts=()):
        if label.replace(" ", "").replace("'", "") == "nbc":
            if stage == "F":
                frames.append(seq)
            return original(h, seq, stage, label, base if stage == "D" else extended)
        return original(h, seq, stage, label, words, parts)

    host.show = controlled
    host.start()
    try:
        if not host.ready.wait(10) or host.error:
            raise RuntimeError(host.error or "startup timeout")
        env = {k: v for k, v in os.environ.items() if not k.startswith("ECHO_")}
        env["ECHO_FOURTH_PAGE"] = "1"
        result = subprocess.run(
            [str(exe)],
            check=False,
            cwd=exe.parent,
            env=env,
            capture_output=True,
            encoding="utf8",
            errors="replace",
            timeout=30,
        )
        expected = (
            list(zip(frames, ["!F18", "!F19", "!F20", "!F21", "!F18"]))
            if feedback
            else []
        )
        print(
            arch,
            feedback,
            len(frames),
            [code for _, code in audit.selected],
            result.stdout,
            result.stderr,
            flush=True,
        )
        return (
            result.returncode == 0
            and "Fourth page 19-22" in result.stdout
            and "clean unload OK" in result.stdout
            and len(frames) == len(set(frames)) == 6
            and audit.selected == expected
            and not host.error
            and not host.learn_error
            and not host.trial_train
            and not host.trial_names
            and not host.activity.sessions
            and not host.activity.preferences
        )
    finally:
        host.shutdown()


if __name__ == "__main__":
    failures = []
    for arch in ("x64", "x86"):
        for feedback in (False, True):
            with (
                tempfile.TemporaryDirectory() as temp,
                patch.dict(
                    os.environ,
                    {
                        "LOCALAPPDATA": temp,
                        "ProgramW6432": str(DATA / "empty-program-files"),
                    },
                ),
            ):
                if not run(arch, feedback):
                    failures.append((arch, feedback))
    if failures:
        raise RuntimeError(failures)
    print("PASS fourth page and consent")
