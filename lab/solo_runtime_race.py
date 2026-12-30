"""Race disposable SoloHost warmup against synthetic pipe traffic."""

import os
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from importlib import import_module
from multiprocessing import get_context
from statistics import median
from threading import Event
from time import perf_counter, sleep
from types import SimpleNamespace
from unittest.mock import patch

from lab.build_solo import DATA
from lab.solo_phrase_background import require
from lab.solo_runtime_probe import schedule
from lab.solo_wake_bench import TestClient


def receive(pipe):
    require(pipe.poll(10), "control timeout")
    return pipe.recv()


def wait_for(condition):
    limit = perf_counter() + 4
    while not condition():
        require(perf_counter() < limit, "broker timeout")
        sleep(0.002)


def serve(pipe, mode):
    from lab.solo_host import BASE, SoloHost
    from lab.solo_trial import configure

    require(BASE is None, "unexpected engine")
    host = SoloHost(":memory:")
    configure(host, (), False, False, False, False)
    release = Event()
    gated = mode in ("private", "disconnect")

    def load(name):
        pipe.send(perf_counter())
        module = import_module(name)
        if gated:
            require(release.wait(6), "gate timeout")
        return module

    host.start()
    try:
        require(host.ready.wait(10) and not host.error, "startup")
        pipe.send((host.name, host.policy.version))
        require(receive(pipe) == "start", "start")
        task = schedule(host, load)
        if gated:
            require(receive(pipe) == "queued", "queue")
            wait_for(lambda: host.engine.pending is not None)
            pending = host.engine.pending
            require(not pending.done(), "not queued")
            if mode == "private":
                configure(host, (), True, False, False, False)
            else:
                pipe.send("close")
            wait_for(pending.cancelled)
            release.set()
            require(task.result(5) == "loaded", "warmup")
            host.engine.pool.submit(lambda: None).result(5)
            require(host.engine.model is None, "cancelled request initialized model")
            pipe.send(host.policy.version)
        if mode != "shutdown":
            require(receive(pipe) == "done", "client")
            require(task.result(5) == "loaded", "warmup")
            if mode == "private":
                require(host.engine.model is None, "private inference")
        else:
            require(receive(pipe) == "stop", "stop")
    finally:
        release.set()
        start = perf_counter()
        host.shutdown()
    require(not host.worker.is_alive() and not host.error, "shutdown")
    require(task.result(5) == "loaded", "unfinished import")
    pipe.send((perf_counter() - start) * 1000)


def check_frame(fields, current):
    require(
        len(fields) == 5 and fields[0] in ("01010", "01011", "01012", "01013"),
        "bad sequence",
    )
    seq = int(fields[0][-2:])
    require(seq >= current, "superseded frame")
    require(fields[1] and fields[1][0] in "DRF" and fields[3], "bad response")
    return seq


def burst(client, start, correct):
    def read():
        frames = []
        current = 9
        while True:
            at, fields = client.read_frame()
            current = check_frame(fields, current)
            frames.append((current, fields[1][0], at))
            if current == 13 and fields[1].startswith("F"):
                return frames, fields[3:]

    with ThreadPoolExecutor(1) as executor:
        future = executor.submit(read)
        times = {}
        spellings = ("w", "wo", "woj", "wo") if correct else ("w", "wo", "woj", "wojt")
        for i, key in enumerate(spellings, 10):
            sleep(max(0, start + (i - 10) * 0.035 - perf_counter()))
            _, times[i] = client.send(i, key)
        frames, result = future.result(6)
    require([i for i, s, _ in frames if s == "D"] == list(times), "missing provisional")
    delays = [(at - times[i]) * 1000 for i, s, at in frames if s == "D"]
    require(
        result[0].split("\t")[0] == ("我" if correct else "我今天"), "wrong ranking"
    )
    client.exchange(14, "nihao")
    return (*delays, (frames[-1][2] - times[13]) * 1000), result


def exercise(pipe, mode):
    name, revision = receive(pipe)
    endpoint = SimpleNamespace(
        name=name, policy=SimpleNamespace(version=revision), error=None
    )
    metrics = ()
    result = None
    with closing(TestClient(endpoint)) as client:
        pipe.send("start")
        start = receive(pipe)
        if mode in ("burst", "backspace"):
            metrics, result = burst(client, start, mode == "backspace")
        elif mode == "shutdown":
            pipe.send("stop")
        else:
            seq, _ = client.send(10, "wojt")
            _, fields = client.read_frame()
            require(fields[0] == seq and fields[1].startswith("D"), "first provisional")
            pipe.send("queued")
            if mode == "private":
                endpoint.policy.version = receive(pipe)
                require(endpoint.policy.version != revision, "policy revision")
                for i, key in enumerate(("nihao", "wojt"), 11):
                    seq, _ = client.send(i, key)
                    _, fields = client.read_frame()
                    require(
                        fields[0] == seq
                        and fields[1].startswith("F:")
                        and fields[3]
                        and not fields[4],
                        "private response",
                    )
            else:
                require(receive(pipe) == "close", "disconnect")
    if mode == "disconnect":
        require(receive(pipe) == revision, "revision")
        with closing(TestClient(endpoint)) as fresh:
            fresh.exchange(20, "nihao")
    if mode != "shutdown":
        pipe.send("done")
    return (*metrics, receive(pipe)), result


def run(mode, *, service=serve, client=exercise):
    ctx = get_context("spawn")
    parent, other = ctx.Pipe()
    with parent, other:
        child = ctx.Process(target=service, args=(other, mode))
        child.start()
        other.close()
        try:
            data = client(parent, mode)
            child.join(6)
            require(child.exitcode == 0, "host exit")
            return data
        finally:
            if child.is_alive():
                child.terminate()
                child.join(3)


def main():
    for mode in ("burst", "backspace", "private", "disconnect", "shutdown"):
        rows = []
        expected = None
        for i in range(5):
            metrics, result = run(mode)
            if i == 0:
                expected = result
            require(result == expected, "candidate drift")
            rows.append(metrics)
            print(mode, i, *[round(x, 2) for x in metrics], flush=True)
        print(
            "PASS",
            mode,
            "median",
            *[round(median(c), 2) for c in zip(*rows)],
            "max shutdown",
            round(max(row[-1] for row in rows), 2),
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
