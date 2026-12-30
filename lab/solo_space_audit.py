"""Audit provisional-to-ranked changes using only the synthetic holdout."""

import os
import subprocess
import sys
import tempfile
from collections import Counter
from contextlib import closing
from pathlib import Path
from statistics import median
from unittest.mock import patch

from lab.build_solo import DATA
from lab.solo_phrase_background import require
from lab.solo_wake_bench import TestClient


def classify(before, after, target):
    if before == after:
        return "hit" if after == target else "miss"
    if after == target:
        return "fix"
    return "loss" if before == target else "other"


def audit(host):
    rows = (
        Path(__file__).with_name("holdout.txt").read_text(encoding="utf8").splitlines()
    )
    groups = [Counter() for _ in range(3)]
    times = []
    with closing(TestClient(host)) as client:
        for i, row in enumerate(rows):
            _, left, target, *keys = row.split()
            require(len(keys) == 3, "invalid row")
            for j, key in enumerate(keys):
                frames = []
                client.receive(*client.send(100 + i * 3 + j, key, left), frames=frames)
                stages = "".join(x[0] for x in frames)
                require(
                    stages in ("DF", "DRF") and frames[1][2] == frames[-1][2],
                    "unexpected frames",
                )
                first, ranked = frames[0][2], frames[1][2]
                kind = classify(first, ranked, target)
                groups[j][kind] += 1
                times.append(frames[1][1])
                if kind in ("fix", "loss"):
                    print(kind, i, j, key, left, target, first, ranked)
    total = sum(groups, Counter())
    print(
        groups,
        total,
        "D",
        total["hit"] + total["loss"],
        "ranked",
        total["hit"] + total["fix"],
        "median",
        median(times),
        "over48",
        sum(t > 48 for t in times),
    )
    require(len(times) == 96, "wrong sample size")


def native(arch, delay):
    exe = (
        Path(__file__).resolve().parents[1]
        / "native/diagnostics/digits"
        / arch
        / "Smoke.exe"
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("ECHO_")}
    env.update(ECHO_TEST_MODIFIER="N", ECHO_AUDIT_SPACE=str(delay))
    proc = subprocess.run(
        [str(exe)],
        check=False,
        cwd=exe.parent,
        env=env,
        capture_output=True,
        encoding="utf8",
        errors="replace",
        timeout=15,
    )
    lines = [line for line in proc.stdout.splitlines() if line.startswith("AUDIT ")]
    if proc.returncode or len(lines) != 1 or "clean unload OK" not in proc.stdout:
        raise RuntimeError((arch, delay, proc.stdout[-500:]))
    return lines[0]


def main(case=None):
    from lab.solo_host import BASE, SoloHost
    from lab.solo_trial import configure

    require(BASE is None, "unexpected engine")
    host = SoloHost(":memory:")
    configure(host, (), False, True, False, False)
    host.start()
    try:
        require(host.ready.wait(10) and not host.error and host.context, "startup")
        if case:
            print(case[0], native(*case), flush=True)
        else:
            audit(host)
    finally:
        host.shutdown()
    require(not host.error and not host.worker.is_alive(), "shutdown")


if __name__ == "__main__":
    with (
        tempfile.TemporaryDirectory() as temp,
        patch.dict(
            os.environ,
            {"LOCALAPPDATA": temp, "ProgramW6432": str(DATA / "empty-program-files")},
        ),
    ):
        if sys.argv[1:] == ["--native"]:
            for arch in ("x86", "x64"):
                for delay in (0, 90, 500):
                    subprocess.run(
                        [
                            sys.executable,
                            "-E",
                            "-s",
                            "-B",
                            "-X",
                            "utf8",
                            "-m",
                            "lab.solo_space_audit",
                            arch,
                            str(delay),
                        ],
                        check=True,
                        timeout=30,
                    )
        elif (
            len(sys.argv) == 3
            and sys.argv[1] in ("x86", "x64")
            and sys.argv[2] in ("0", "90", "500")
        ):
            main((sys.argv[1], int(sys.argv[2])))
        else:
            require(len(sys.argv) == 1, "expected --native")
            main()
