"""Crash only disposable test services while keeping a synthetic TSF client alive."""

import argparse
import multiprocessing as mp
import os
import subprocess
import tempfile
from pathlib import Path
from threading import Timer
from unittest.mock import patch

from lab.build_solo import DATA


def serve(control, wake):
    from lab.solo_host import BASE, SoloHost
    from lab.solo_space import Signals
    from lab.solo_trial import configure
    from lab.solo_wake import Wake

    if BASE is not None:
        raise RuntimeError("requires independent engine")
    host = SoloHost(":memory:")
    host.events = audit = Signals()
    if wake:
        host.transport = Wake()
    configure(host, (), False, True, False, False, True)
    host.start()
    try:
        if not host.ready.wait(10) or host.error:
            raise RuntimeError(host.error or "startup timeout")
        host.request("add", "试用", "林熙遥", "lin xi yao").result(5)
        control.send("ready")
        while True:
            mode = control.recv()
            if mode == "stop":
                break
            audit.blocked = mode != "normal"
            configure(
                host,
                ("smoke.exe",) if mode == "exclude" else (),
                mode == "private",
                True,
                False,
                False,
                True,
            )
            control.send(mode)
    finally:
        host.shutdown()
    if (
        audit.forbidden
        or host.error
        or host.worker.is_alive()
        or (wake and host.transport.clients)
    ):
        raise RuntimeError(("privacy or shutdown failure", audit.forbidden, host.error))
    control.send("stopped")


def replay(exe, wake):
    service = None

    def receive(expected):
        if not parent.poll(15) or parent.recv() != expected:
            raise RuntimeError(expected)

    def start():
        nonlocal service, parent
        parent, child = mp.Pipe()
        service = mp.Process(target=serve, args=(child, wake), daemon=True)
        service.start()
        child.close()
        receive("ready")

    def crash():
        service.terminate()
        service.join(5)
        parent.close()
        if service.is_alive() or not service.exitcode:
            raise RuntimeError("expected abrupt test service exit")

    parent = None
    env = {k: v for k, v in os.environ.items() if not k.startswith("ECHO_")}
    steps = iter(
        (
            "crash-click",
            "restart",
            "crash-timer",
            "recover",
            "private",
            "normal",
            "exclude",
            "normal",
        )
    )
    try:
        start()
        with subprocess.Popen(
            [exe],
            cwd=exe.parent,
            env=dict(env, ECHO_RECONNECT_REPLAY="1"),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf8",
        ) as client:
            watchdog = Timer(60, client.kill)
            watchdog.start()
            try:
                for line in client.stdout:
                    print(line.rstrip(), flush=True)
                    if not line.startswith("STEP "):
                        continue
                    step = line.split()[1]
                    if step != next(steps, None):
                        raise RuntimeError("unexpected step")
                    if step.startswith("crash"):
                        crash()
                    elif step in ("restart", "recover"):
                        start()
                    else:
                        parent.send(step)
                        receive(step)
                    print(file=client.stdin, flush=True)
                if client.wait(5) or next(steps, None):
                    raise RuntimeError("incomplete native replay")
            finally:
                watchdog.cancel()
                if client.poll() is None:
                    client.kill()
        parent.send("stop")
        receive("stopped")
        service.join(5)
        if service.exitcode != 0:
            raise RuntimeError("service shutdown failed")
    finally:
        if service and service.is_alive():
            service.terminate()
            service.join(5)
        if parent:
            parent.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("native", type=Path)
    parser.add_argument("--poll", action="store_true")
    args = parser.parse_args()
    for arch in ("x64", "x86"):
        print(arch, "poll" if args.poll else "wake", flush=True)
        with (
            tempfile.TemporaryDirectory() as root,
            patch.dict(
                os.environ,
                {
                    "LOCALAPPDATA": root,
                    "ProgramW6432": str(DATA / "empty-program-files"),
                },
            ),
        ):
            replay(args.native.resolve() / arch / "Smoke.exe", not args.poll)
    print("PASS both architectures, no blocked metadata")
