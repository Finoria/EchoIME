"""Exercise synthetic space commits with the isolated TSF harness. No live profile."""

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from queue import Queue
from unittest.mock import patch

from bench import resident
from broker import Host
from memory import Memory


class Audit(Queue):
    blocked = False
    leaks = 0
    contexts = 0

    def put(self, item, *args, **kwargs):
        if item is None:
            return super().put(item, *args, **kwargs)
        _, seq, _, py, before = item
        if seq and self.blocked and (before or py.startswith(("~", "!", "#"))):
            self.leaks += 1
        if before and "\n" in before:
            self.contexts += 1
        return super().put(item, *args, **kwargs)


def main():
    rapid = "--immediate" in sys.argv
    if rapid and "--diagnose" not in sys.argv:
        raise ValueError("--immediate requires --diagnose")
    with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, LOCALAPPDATA=tmp):
        path = Path(tmp) / "test.db"
        m = Memory(path)
        m.learn("试用", "linxiyao", "林熙遥")
        m.adjust(("试用", "linxiyao", "林熙遥"), pin=True)
        m.close()
        audit = Audit()
        host = Host(path)
        host.events = audit
        host.set_context(True)
        host.start()
        failures = []
        try:
            if not host.ready.wait(8) or host.error:
                raise RuntimeError(host.error)
            for mode in ("context", "private", "exclude"):
                basic = mode != "context"
                audit.blocked = basic
                host.policy.update(
                    mode == "private", ["smoke.exe"] if mode == "exclude" else [], True
                )
                env = dict(os.environ, ECHO_SPACE_STRESS="1")
                for flag in (
                    "ECHO_BASIC_TEST",
                    "ECHO_TEST_MODIFIER",
                    "ECHO_IMMEDIATE_SPACE",
                ):
                    env.pop(flag, None)
                if rapid:
                    env.update(ECHO_TEST_MODIFIER="N", ECHO_IMMEDIATE_SPACE="1")
                if basic:
                    env["ECHO_BASIC_TEST"] = "1"
                for arch in ("x64", "x86"):
                    exe = (
                        Path(__file__).resolve().parent
                        / "native"
                        / ("diagnostics" if "--diagnose" in sys.argv else "bin")
                        / arch
                        / "Smoke.exe"
                    )
                    audit.contexts = 0
                    host.activity.pending.clear()
                    start = time.perf_counter()
                    cpu = time.process_time()
                    print(mode, arch, flush=True)
                    run = subprocess.run(
                        [str(exe)],
                        check=False,
                        env=env,
                        cwd=exe.parent,
                        timeout=55,
                        stdout=subprocess.PIPE,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                    )
                    print(run.stdout, flush=True)
                    if "--diagnose" in sys.argv:
                        probes, sep, actual = run.stdout.partition(
                            "END simulated refusals"
                        )
                        assert sep and all(
                            f"reason={x} " in probes
                            for x in ("ctrl", "shift", "no-composition")
                        ), "diagnostic probe failed"
                        assert "SPACE total=100" in actual
                        if rapid:
                            assert "TEST synthetic modifiers only" in probes
                            assert "TEST immediate space" in actual
                            assert "TEST modifier corrections=0" in actual
                    if "--dual" in sys.argv and not basic:
                        assert host.engine.fast is not None and not host.engine.disabled

                    elapsed = time.perf_counter() - start
                    print(
                        f"seconds {elapsed:.2f} CPU {time.process_time() - cpu:.3f}s resident {resident():.1f} MiB",
                        flush=True,
                    )
                    assert not host.error and not audit.leaks, (host.error, audit.leaks)
                    if run.returncode:
                        failures.append((mode, arch))
                        continue
                    counts = sum(x[1] for x in host.activity.pending.values())
                    assert counts == (0 if basic else 100), counts
                    assert bool(audit.contexts) != basic
                if basic:
                    assert not host.engine.cache.rows
            started = time.perf_counter()
            cpu = time.process_time()
            time.sleep(10)
            used = time.process_time() - cpu
            elapsed = time.perf_counter() - started
            print(
                f"idle {elapsed:.2f}s CPU {used:.4f}s logical CPUs {os.cpu_count()} resident {resident():.1f} MiB"
            )
            if failures:
                raise RuntimeError(failures)
        finally:
            host.shutdown()


if __name__ == "__main__":
    main()
