"""Compare cold and preheated dual mode, including TSF Space, in fresh processes.

Use python -m lab.dual_space_warmup --dual. Requires native/diagnostics Smoke.
Never register a DLL or use the active user's dictionary or broker endpoint.
"""

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from statistics import median
from time import perf_counter, sleep

from bench import resident
from bench_space import Audit, Host, Memory
from predict import DUAL_WARM, LOAD_MODES

ROOT = Path(__file__).resolve().parents[1]
MODES = (LOAD_MODES[0], "启动预热", DUAL_WARM)


def wait_ready(engine, mode):
    until = perf_counter() + 20
    while perf_counter() < until:
        if mode == DUAL_WARM:
            state = engine.warm_state()
            if state == "ready":
                return
            if state == "failed":
                raise RuntimeError("dual warmup failed")
        elif mode == "启动预热":
            if engine.model is not None:
                assert engine.fast is engine.loading is None
                return
        else:
            assert engine.model is engine.fast is engine.loading is None
            return
        sleep(0.005)
    raise TimeoutError(mode)


def trial(path, arch, mode):
    memory = Memory(path)
    try:
        memory.learn("试用", "linxiyao", "林熙遥")
        memory.adjust(("试用", "linxiyao", "林熙遥"), pin=True)
    finally:
        memory.close()
    host = Host(path)
    host.events = Audit()
    host.set_context(True)
    host.load_mode = mode
    host.policy.update(False, [], True)
    start = perf_counter()
    host.start()
    try:
        if not host.ready.wait(10) or host.error:
            raise RuntimeError(host.error)
        wait_ready(host.engine, mode)
        ready = round((perf_counter() - start) * 1000)
        rss = round(resident(), 1)
        exe = ROOT / "native" / "diagnostics" / arch / "Smoke.exe"
        env = dict(
            os.environ,
            ECHO_SPACE_STRESS="1",
            ECHO_TEST_MODIFIER="N",
            ECHO_IMMEDIATE_SPACE="1",
        )
        result = subprocess.run(
            [str(exe)],
            cwd=exe.parent,
            env=env,
            check=False,
            timeout=55,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            errors="replace",
        )
        trace = result.stdout
        probes, sep, out = trace.partition("END simulated refusals")
        assert sep and all(
            f"reason={x} " in probes for x in ("ctrl", "shift", "no-composition")
        )
        assert "TEST synthetic modifiers only" in probes
        assert "TEST immediate space" in out and "TEST modifier corrections=0" in out
        info = re.search(r"SPACE total=100 refused=0 missing=(\d+) wrong=0 ", out)
        if not info:
            raise AssertionError(out[-600:])
        missed = [int(s) for s in re.findall(r"no insertion round (\d+)", out)]
        assert len(missed) == int(info[1])
        assert bool(result.returncode) == bool(missed)
        assert not host.error and host.events.contexts and not host.events.leaks
        assert host.engine.fast and not host.engine.disabled
        if not missed:
            assert sum(x[1] for x in host.activity.pending.values()) == 100
        print(ready, rss, len(missed), *missed, flush=True)
    finally:
        host.shutdown()
        assert not host.worker.is_alive() and not host.error


def main():
    if not __debug__:
        raise RuntimeError("Assertions required")
    if len(sys.argv) == 5 and sys.argv[1:3] == ["--dual", "--child"]:
        arch, mode = sys.argv[3:]
        assert arch in ("x64", "x86") and mode in MODES
        with tempfile.TemporaryDirectory() as tmp:
            for key in list(os.environ):
                if key.upper().startswith("ECHO_"):
                    del os.environ[key]
            os.environ.update(LOCALAPPDATA=tmp, APPDATA=tmp)
            trial(Path(tmp) / "test.db", arch, mode)
        return
    if sys.argv[1:] != ["--dual"]:
        raise SystemExit("Run with --dual")
    rows = {mode: [] for mode in MODES}
    cases = [(arch, mode) for arch in ("x64", "x86") for mode in MODES]
    for arch, mode in cases + cases[::-1]:
        raw = subprocess.check_output(
            [
                sys.executable,
                "-E",
                "-s",
                "-B",
                "-X",
                "utf8",
                "-m",
                __spec__.name,
                "--dual",
                "--child",
                arch,
                mode,
            ],
            cwd=ROOT,
            timeout=95,
            text=True,
            encoding="utf8",
        )
        ready, rss, missed, *indexes = raw.split()
        rows[mode].append((int(ready), float(rss), int(missed)))
        print(
            arch,
            mode,
            "startup_ms",
            ready,
            "MiB",
            rss,
            "miss_indexes",
            indexes,
            flush=True,
        )
    for mode, values in rows.items():
        ready, rss, missed = zip(*values)
        print(
            mode,
            "median_ms",
            median(ready),
            "median_MiB",
            median(rss),
            "missing",
            sum(missed),
            "/",
            100 * len(values),
        )


if __name__ == "__main__":
    main()
