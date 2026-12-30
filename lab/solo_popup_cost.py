"""Paired popup overhead benchmark using isolated ordinary DLLs and the same client."""

import argparse
import json
import os
import shutil
import subprocess
import tempfile
import time
from collections import defaultdict
from pathlib import Path
from statistics import median
from threading import Timer
from unittest.mock import patch

from lab.build_solo import DATA


def sample(exe, tag):
    from bench import resident

    env = {k: v for k, v in os.environ.items() if not k.startswith("ECHO_")}
    env["ECHO_POPUP_COST"] = "1"
    rows = {}
    with subprocess.Popen(
        [str(exe)],
        cwd=exe.parent,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf8",
        errors="replace",
    ) as child:
        timeout = Timer(25, child.kill)
        timeout.start()
        try:
            clean = False
            start = None
            for line in child.stdout:
                if line.startswith("BEGIN "):
                    start = (line.split()[1], time.process_time())
                elif line.startswith("COST "):
                    end = time.process_time()
                    _, state, ms, cpu, cycles, rss, private, timers, reads = (
                        line.split()
                    )
                    if not start or state != start[0] or state in rows or int(reads):
                        raise RuntimeError(line)
                    seconds = float(ms) / 1000
                    row = {
                        "client_cpu_pct": float(cpu) / (10 * seconds),
                        "mcycles_s": int(cycles) / 1e6 / seconds,
                        "rss_mib": int(rss) / 2**20,
                        "private_mib": int(private) / 2**20,
                        "timers_s": int(timers) / seconds,
                        "host_cpu_pct": 100 * (end - start[1]) / seconds,
                        "host_rss_mib": resident(),
                    }
                    rows[state] = row
                    print(tag, state, json.dumps(row), flush=True)
                    start = None
                elif "clean unload OK" in line:
                    clean = True
                elif "failed:" in line or "HRESULT=" in line:
                    print(line, flush=True)
            if (
                child.wait()
                or not clean
                or list(rows) != ["waiting", "shown", "hidden"]
            ):
                raise RuntimeError(f"Incomplete probe {tag}")
        finally:
            timeout.cancel()
    return rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("baseline", type=Path)
    parser.add_argument("current", type=Path)
    parser.add_argument("--rounds", type=int, default=3)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("rounds must be positive")
    with (
        tempfile.TemporaryDirectory() as root,
        patch.dict(
            os.environ,
            {"LOCALAPPDATA": root, "ProgramW6432": str(DATA / "empty-program-files")},
        ),
    ):
        from lab.solo_host import BASE, SoloHost
        from lab.solo_trial import configure

        if BASE is not None:
            raise RuntimeError("requires independent engine")
        host = SoloHost(":memory:")
        configure(host, (), False, True, False, False)
        show = host.show

        def controlled(h, seq, stage, label, words, parts=()):
            if label != "shu":
                return show(h, seq, stage, label, words, parts)
            if stage == "R":
                return True
            # Two pages while waiting, three after completion, checked by the client.
            fixed = list("书树数鼠术叔舒属述输殊署疏")
            if stage == "D":
                sent = show(h, seq, stage, label, fixed[:7])
                time.sleep(2.1)
                return sent
            return show(h, seq, stage, label, fixed)

        host.show = controlled
        host.start()
        try:
            if not host.ready.wait(10) or host.error:
                raise RuntimeError(host.error or "startup timeout")
            groups = defaultdict(list)
            versions = {"before": args.baseline, "after": args.current}
            for i in range(args.rounds):
                for j, arch in enumerate(("x64", "x86")):
                    for name in list(versions)[:: (-1 if (i + j) % 2 else 1)]:
                        with tempfile.TemporaryDirectory(dir=root) as stage:
                            exe = Path(stage) / "Smoke.exe"
                            shutil.copyfile(args.current / arch / exe.name, exe)
                            shutil.copyfile(
                                versions[name] / arch / "EchoTIP.dll",
                                exe.with_name("EchoTIP.dll"),
                            )
                            rows = sample(exe, f"{i + 1} {arch} {name}")
                            for state, row in rows.items():
                                groups[arch, name, state].append(row)
            if host.error:
                raise RuntimeError(host.error)
            for key, rows in sorted(groups.items()):
                print(
                    "MEDIAN",
                    *key,
                    json.dumps(
                        {k: round(median(r[k] for r in rows), 4) for k in rows[0]}
                    ),
                )
        finally:
            host.shutdown()


if __name__ == "__main__":
    main()
