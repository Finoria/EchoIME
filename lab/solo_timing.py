"""Measure actual synthetic Space commits with native/build.ps1 -SoloSmoke."""

import os
import subprocess
import sys
import tempfile
from pathlib import Path
from statistics import median
from unittest.mock import patch

from lab.build_solo import DATA


def check_order(engine):
    from lab.solo import HERE
    from predict import fingerprint

    total = reused = 0
    try:
        for name in ("daily22", "holdout22", "check22"):
            rows = (HERE / (name + ".txt")).read_text("utf8").splitlines()
            for row in rows[10:30] if name == "daily22" else rows[:20]:
                key, _ = row.split()
                engine.prefix = None
                expected = engine.lookup(key, "")[0]
                engine.prefix = None
                for n in range(1, len(key)):
                    engine.lookup(key[:n], "")
                if engine.prefix and engine.prefix[0] == fingerprint(key[:-1]):
                    reused += 1
                assert engine.lookup(key, "")[0] == expected, key
                total += 1
        print("equal orders", total, "prior beam available", reused)
    finally:
        engine.close()


def main():
    os.environ["ProgramW6432"] = str(DATA / "empty-program-files")
    from lab.solo import Solo
    from lab.solo_host import BASE, SoloHost, SoloPredictor
    from lab.solo_trial import configure

    class Reference(Solo):
        def sentences(self, key):
            self.prefix = None
            self.interrupted = lambda: False
            return super().sentences(key)

    class ReferenceHost(SoloHost):
        def open_predictor(self):
            engine = SoloPredictor()
            engine.factory = Reference
            return engine

    assert BASE is None
    if "--verify" in sys.argv:
        return check_order(Solo())
    with (
        tempfile.TemporaryDirectory() as folder,
        patch.dict(os.environ, LOCALAPPDATA=folder),
    ):
        reference = "--reference" in sys.argv
        print("reference" if reference else "optimized")
        host = (ReferenceHost if reference else SoloHost)(":memory:")
        configure(host, (), False, False, False, False)
        host.start()
        try:
            assert host.ready.wait(8) and not host.error, host.error
            for arch in ("x64", "x86"):
                exe = (
                    Path(__file__).resolve().parents[1]
                    / "native/diagnostics/solo"
                    / arch
                    / "Smoke.exe"
                )
                run = subprocess.run(
                    [str(exe)],
                    cwd=exe.parent,
                    env=dict(os.environ, ECHO_SOLO_TIMING="1"),
                    timeout=45,
                    stdout=subprocess.PIPE,
                    check=True,
                )
                rows = [
                    list(map(float, line.split()[1:]))
                    for line in run.stdout.splitlines()
                    if line.startswith(b"TIMING ")
                ]
                assert len(rows) == 32 and not host.error, (run.stdout, host.error)
                assert all(r[5] and r[6] for r in rows), rows
                for group in (rows[:16], rows[16:]):
                    print(
                        arch,
                        "gap",
                        int(group[0][1]),
                        "target",
                        int(sum(r[7] for r in group)),
                        "inserted",
                        int(sum(r[6] for r in group)),
                        "accepted",
                        int(sum(r[5] for r in group)),
                        "space ms",
                        median(r[4] for r in group),
                    )
                    for delay in (15, 20, 25, 30):
                        part = [r for r in group if r[2] == delay]
                        print(
                            delay,
                            round(median(r[3] for r in part), 1),
                            int(sum(r[7] for r in part)),
                        )
        finally:
            host.shutdown()


if __name__ == "__main__":
    main()
