"""Synchronize synthetic TSF input with ongoing Solo model startup."""

import ctypes
import os
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

from lab.solo_phrase_background import require
from lab.solo_space_warmup import parse, run


def counter(name="QueryPerformanceCounter"):
    value = ctypes.c_longlong()
    require(getattr(ctypes.windll.kernel32, name)(ctypes.byref(value)), "clock")
    return value.value


def decode(output, delay, start, ready, freq):
    lines = output.splitlines()
    (audit,) = [line for line in lines if line.startswith("AUDIT ")]
    outcome, space = parse(audit, delay)
    (clock,) = [line for line in lines if line.startswith("DY CLOCK ")]
    first, last, pick = map(int, clock.split()[2:])
    require(
        start <= first <= last <= pick and ready >= start and freq > 0, "clock order"
    )
    paints = []
    for line in lines:
        if line.startswith("DY PAINT "):
            _, _, at, code, stage = line.split()
            if int(at) <= pick:
                require(
                    code in ("1", "2") and stage in ("D", "R", "F"), "unknown paint"
                )
                paints.append((int(at), ("movie" if code == "1" else "print"), stage))
    painted = "none"
    if paints:
        _, painted, stage = paints[-1]
        require(painted == outcome, "committed a different word than painted")
        painted += "-" + stage

    def ms(t):
        return round(t * 1000 / freq, 2)

    return (
        outcome,
        painted,
        ms(first - start),
        ms(ready - start),
        ms(pick - ready),
        ms(pick - last),
        ms(paints[0][0] - last) if paints else None,
        space,
    )


def trial(arch, lag, delay):
    from lab.solo_host import BASE, SoloHost
    from lab.solo_trial import configure

    require(BASE is None and arch in ("x86", "x64"), "unexpected host")
    exe = (
        Path(__file__).resolve().parents[1]
        / "native/diagnostics/digits"
        / arch
        / "Smoke.exe"
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("ECHO_")}
    env.update(
        ECHO_TEST_MODIFIER="N", ECHO_TRACE_DY=str(lag), ECHO_AUDIT_SPACE=str(delay)
    )
    host = SoloHost(":memory:")
    configure(host, (), False, True, False, False)
    host.start()
    try:
        require(
            host.ready.wait(10)
            and not host.error
            and host.ai
            and not host.policy.private
            and host.context,
            "startup",
        )
        freq = counter("QueryPerformanceFrequency")
        with subprocess.Popen(
            [str(exe)],
            cwd=exe.parent,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf8",
            errors="replace",
        ) as proc:
            try:
                for line in proc.stdout:
                    if line.strip() == "DY READY":
                        break
                else:
                    raise RuntimeError("missing handshake")
                require(
                    host.engine.model is None and "onnxruntime" not in sys.modules,
                    "already warm",
                )
                marks = []
                factory = host.engine.factory

                def timed():
                    model = factory()
                    marks.append(counter())
                    return model

                host.engine.factory = timed
                start = counter()
                warm = host.engine.warmup()
                output, _ = proc.communicate("\n", timeout=12)
                require(
                    proc.returncode == 0 and "clean unload OK" in output, output[-500:]
                )
                require(warm.result(5) and len(marks) == 1, "warmup")
                return decode(output, delay, start, marks[0], freq)
            finally:
                if proc.poll() is None:
                    proc.kill()
    finally:
        host.shutdown()
        require(not host.worker.is_alive() and not host.error, "shutdown")


def main():
    groups = defaultdict(list)
    print(
        "arch lag delay result painted first ready pick-minus-ready wait first-paint Space"
    )
    for i in range(2):
        for lag in (0, 150, 250, 450) if not i else (450, 250, 150, 0):
            for delay in (0, 90):
                for arch in ("x86", "x64") if not i else ("x64", "x86"):
                    row = run((arch, lag, delay), probe=trial)
                    groups[lag, delay].append(row)
                    print(arch, lag, delay, *row, flush=True)
    for key, rows in groups.items():
        print(
            key,
            dict(Counter((r[0], r[1]) for r in rows)),
            "median Space",
            round(median(r[-1] for r in rows), 2),
        )
    print("PASS", sum(map(len, groups.values())))


if __name__ == "__main__":
    main()
