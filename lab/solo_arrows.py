"""Isolated Solo arrow replay. Verify each visible page and final synthetic text."""

import argparse
import os
import subprocess
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from lab.build_solo import DATA


def run(arch, *, learn=False, fast=False, immediate=False, delayed=False):
    from lab.solo_host import BASE, SoloHost
    from lab.solo_trial import configure

    if BASE is not None:
        raise RuntimeError("requires independent engine")
    root = Path(__file__).resolve().parents[1]
    exe = root / "native/diagnostics/digits" / arch / "Smoke.exe"
    host = SoloHost(
        Path(os.environ["LOCALAPPDATA"]) / "deep.db" if learn else ":memory:"
    )
    configure(host, (), False, True, learn, False)
    if delayed:
        show = host.show

        def stagger(h, seq, stage, label, words, parts=()):
            # Force a disagreement between dictionary and ranked page two.
            # Page six is deliberately absent from the dictionary frame.
            if stage == "D" and label == "shu" and len(words) > 9:
                words = list(words)
                words[8] = "书"
            sent = show(h, seq, stage, label, words, parts)
            if stage == "D" and label in ("shu", "yu"):
                time.sleep(0.25)
            return sent

        host.show = stagger
    host.start()
    try:
        if not host.ready.wait(10) or host.error:
            raise RuntimeError(host.error or "startup timeout")
        env = {k: v for k, v in os.environ.items() if not k.startswith("ECHO_")}
        env["ECHO_SOLO_DEEP" if learn else "ECHO_ARROW_STRESS"] = "1"
        if immediate:
            env["ECHO_ARROW_IMMEDIATE"] = "1"
        if delayed:
            env["ECHO_ARROW_DELAY"] = "1"
        if fast:
            env["ECHO_ARROW_FAST"] = "1"
        result = subprocess.run(
            [str(exe)],
            check=False,
            env=env,
            cwd=exe.parent,
            timeout=75,
            capture_output=True,
            encoding="utf8",
            errors="replace",
        )
        print(arch, result.stdout, result.stderr, flush=True)
        if (
            result.returncode
            or host.error
            or host.learn_error
            or "paging and password exclusion OK" not in result.stdout
            or "clean unload OK" not in result.stdout
        ):
            return False
        if learn:
            rows = host.request("list", "试用").result(3)[2]
            return (
                "Solo page six, learned full, initial and mixed spelling OK"
                in result.stdout
                and {(item.word, item.py) for item in rows} == {("舒予", "shuyu")}
            )
        probes, sep, real = result.stdout.partition("END arrow controls")
        if immediate:
            return (
                bool(sep)
                and f"IMMEDIATE delayed={int(delayed)} " in real
                and "wrong=0 late=0" in real
                and (
                    not delayed
                    or all(
                        f"IMMEDIATE painted selection backlog={ms} OK" in real
                        for ms in (0, 320)
                    )
                )
            )
        return (
            bool(sep)
            and "direction=left reason=no-composition" in probes
            and "direction=right reason=ctrl" in probes
            and (
                all(
                    f"FAST delay={delay} pairs=8 refused=0 missed=0 wrong=0" in real
                    for delay in (0, 8, 35, 90)
                )
                and "FAST reversal, spelling change and escape OK" in real
                if fast
                else "ARROW rounds=32 verified=320 " in real
            )
        )
    finally:
        host.shutdown()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--fast", action="store_true")
    modes.add_argument("--immediate", action="store_true")
    args = parser.parse_args()
    failures = []
    for arch in ("x64", "x86"):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(
                os.environ,
                {
                    "LOCALAPPDATA": tmp,
                    "ProgramW6432": str(DATA / "empty-program-files"),
                },
            ),
        ):
            if args.immediate:
                for delayed in (False, True):
                    if not run(arch, immediate=True, delayed=delayed):
                        failures.append((arch, "delayed" if delayed else "immediate"))
            else:
                for learn in (False,) if args.fast else (False, True):
                    if not run(arch, learn=learn, fast=args.fast):
                        failures.append((arch, learn))
    if failures:
        raise RuntimeError(failures)
    if args.immediate:
        print("PASS immediate digits and delayed replies")
    elif args.fast:
        print("PASS 64 fast pairs")
    else:
        print("PASS 640 arrow transitions, 64 deep selections and both name replays")
