"""Disposable SoloHost tests for optional import-only warmup on the inference queue."""

import os
import sys
import tempfile
from contextlib import closing
from importlib import import_module
from multiprocessing import get_context
from threading import Event
from unittest.mock import patch

from lab.build_solo import DATA
from lab.solo_phrase_background import require
from lab.solo_wake_bench import TestClient


def schedule(host, loader=import_module):
    """Cancel via the returned Future before execution. Never construct a model."""
    revision = host.policy.version
    engine = host.engine

    def eligible():
        return (
            not host.stop.is_set()
            and host.ai
            and not host.policy.private
            and host.policy.version == revision
            and host.engine is engine
            and engine is not None
            and engine.model is None
            and not engine.interrupt.is_set()
        )

    def warm():
        if not eligible() or "onnxruntime" in sys.modules:
            return "skipped"
        try:
            loader("onnxruntime")
        except (ImportError, OSError, RuntimeError):
            return "failed"
        return "loaded"

    if not eligible():
        return None
    try:
        return engine.pool.submit(warm)
    except RuntimeError:
        if host.stop.is_set():
            return None
        raise


def responses(host):
    result = []
    with closing(TestClient(host)) as client:
        for i, key in enumerate(("wojt", "nihao", "woxiang", "mingtian", "women")):
            seq, _ = client.send(10 + i, key)
            for _ in range(6):
                _, fields = client.read_frame()
                require(len(fields) == 5 and fields[0] == seq, "unexpected frame")
                if fields[1].startswith("F"):
                    require(fields[3], "empty ranking")
                    result.append((fields[3], fields[4]))
                    break
            else:
                raise RuntimeError("missing final")
    require(any("\t" in parts for _, parts in result), "no continuation")
    return result


def exercise(mode):
    from lab.solo_host import BASE, SoloHost
    from lab.solo_trial import configure

    require(BASE is None, "unexpected engine")
    host = SoloHost(":memory:")
    configure(host, (), mode == "private", False, False, False)
    host.ai = mode != "off"
    gate = Event()
    host.start()
    try:
        require(
            host.ready.wait(10)
            and not host.error
            and host.engine.model is None
            and "onnxruntime" not in sys.modules,
            "startup",
        )
        if mode in ("private", "off"):
            require(schedule(host) is None, "scheduled while disabled")
        elif mode in ("cancel", "revoke", "disable", "stop"):
            host.engine.pool.submit(gate.wait, 5)
            task = schedule(host)
            if mode == "cancel":
                require(task.cancel(), "cancel failed")
            elif mode == "stop":
                host.stop.set()
            elif mode == "revoke":
                for private in (True, False):
                    configure(host, (), private, False, False, False)
            else:
                host.ai = False
            gate.set()
            require(task.cancelled() or task.result(5) == "skipped", "queued import")
        elif mode == "failure":

            def unavailable(name):
                raise ImportError(name)

            require(
                schedule(host, unavailable).result(5) == "failed", "missing failure"
            )
        elif mode in ("warm", "idle"):
            require(schedule(host).result(5) == "loaded", "not loaded")
            require(schedule(host).result(5) == "skipped", "duplicate load")
        else:
            require(mode == "cold", "unknown case")
        require(
            host.engine.model is None
            and ("onnxruntime" in sys.modules) == (mode in ("warm", "idle")),
            "premature initialization",
        )
        if mode in ("cold", "warm", "failure"):
            result = responses(host)
            require(host.engine.model is not None, "no model")
            return result
        return []
    finally:
        gate.set()
        host.shutdown()
        require(not host.worker.is_alive() and not host.error, "host shutdown")


def child(pipe, mode):
    with pipe:
        pipe.send(exercise(mode))


def main():
    ctx = get_context("spawn")
    expected = None
    for mode in (
        "private",
        "off",
        "cancel",
        "revoke",
        "disable",
        "stop",
        "idle",
        "cold",
        "warm",
        "failure",
    ):
        parent, other = ctx.Pipe(False)
        with parent, other:
            process = ctx.Process(target=child, args=(other, mode))
            process.start()
            other.close()
            try:
                require(parent.poll(20), "child timeout")
                result = parent.recv()
                process.join(8)
                require(process.exitcode == 0, "unclean exit")
            finally:
                if process.is_alive():
                    process.terminate()
                    process.join(3)
            if mode == "cold":
                expected = result
            if mode in ("warm", "failure"):
                require(
                    expected and expected == result, "ranking or continuation drift"
                )
            print(
                "PASS",
                mode,
                len(result),
                sum("\t" in parts for _, parts in result),
                flush=True,
            )


if __name__ == "__main__":
    with (
        tempfile.TemporaryDirectory() as temp,
        patch.dict(
            os.environ,
            {"LOCALAPPDATA": temp, "ProgramW6432": str(DATA / "empty-program-files")},
        ),
    ):
        main()
