"""Isolated native Space trials after three different startup policies."""

import os
import re
import sys
import tempfile
from collections import Counter, defaultdict
from multiprocessing import get_context
from statistics import median
from time import perf_counter
from unittest.mock import patch

from lab.build_solo import DATA
from lab.solo_phrase_background import require
from lab.solo_runtime_probe import schedule
from lab.solo_space_audit import native

MODES = ("cold", "runtime", "model")


def parse(line, delay):
    match = re.fullmatch(
        r"AUDIT ms=([0-9]+) retry=([01]) ranked=([01]) us=([0-9]+)", line
    )
    require(match and int(match[1]) == delay, "missing or mismatched audit")
    retry, ranked, us = map(int, match.groups()[1:])
    return ("retry-" if retry else "") + ("movie" if ranked else "print"), us / 1000


def cases():
    for i in range(3):
        for delay in (0, 90, 500):
            for arch in ("x86", "x64") if i % 2 == 0 else ("x64", "x86"):
                for mode in MODES[i:] + MODES[:i]:
                    yield arch, delay, mode


def trial(arch, delay, mode):
    from bench import resident
    from lab.solo_host import BASE, SoloHost
    from lab.solo_trial import configure

    require(BASE is None and mode in MODES, "unexpected engine or mode")
    host = SoloHost(":memory:")
    configure(host, (), False, True, False, False)
    host.start()
    try:
        require(
            host.ready.wait(10)
            and not host.error
            and host.context
            and host.ai
            and not host.policy.private,
            "startup",
        )
        require(
            host.engine.model is None and "onnxruntime" not in sys.modules,
            "already warm",
        )
        initial = resident()
        start = perf_counter()
        if mode == "runtime":
            require(schedule(host).result(8) == "loaded", "import")
        elif mode == "model":
            require(host.engine.warmup().result(8), "model")
        elapsed = (perf_counter() - start) * 1000
        require(
            ("onnxruntime" in sys.modules) == (mode != "cold")
            and (host.engine.model is not None) == (mode == "model"),
            "wrong preload",
        )
        idle = resident()
        outcome, space = parse(native(arch, delay), delay)
        require(host.engine.model is not None, "missing inference")
        return outcome, space, elapsed, initial, idle, resident()
    finally:
        host.shutdown()
        require(not host.worker.is_alive() and not host.error, "shutdown")


def child(pipe, case, probe):
    with (
        pipe,
        tempfile.TemporaryDirectory() as root,
        patch.dict(
            os.environ,
            {"LOCALAPPDATA": root, "ProgramW6432": str(DATA / "empty-program-files")},
        ),
    ):
        pipe.send(probe(*case))


def run(case, *, probe=trial):
    ctx = get_context("spawn")
    parent, other = ctx.Pipe(False)
    with parent, other:
        process = ctx.Process(target=child, args=(other, case, probe))
        process.start()
        other.close()
        try:
            require(parent.poll(30), "timeout")
            result = parent.recv()
            process.join(8)
            require(process.exitcode == 0, "process exit")
            return result
        finally:
            if process.is_alive():
                process.terminate()
                process.join(3)


def main():
    rows = defaultdict(list)
    for case in cases():
        arch, delay, mode = case
        row = run(case)
        rows[mode].append((delay, *row))
        print(arch, delay, mode, row[0], *[round(x, 3) for x in row[1:]], flush=True)
    for mode, data in rows.items():
        print(
            mode,
            "prep_ms initial_MiB idle_MiB active_MiB",
            *[round(median(c), 2) for c in list(zip(*data))[3:]],
        )
        for delay in (0, 90, 500):
            outcomes, times = zip(*[(r[1], r[2]) for r in data if r[0] == delay])
            print(
                mode,
                delay,
                dict(Counter(outcomes)),
                "space_ms",
                round(median(times), 2),
            )
    print("PASS", sum(map(len, rows.values())), "isolated trials")


if __name__ == "__main__":
    main()
