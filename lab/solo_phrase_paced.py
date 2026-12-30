"""Compare index load schedules with an independently paced synthetic pipe client."""

import os
import tempfile
from collections import Counter, defaultdict
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
from multiprocessing import get_context
from pathlib import Path
from statistics import median
from time import perf_counter, sleep
from types import SimpleNamespace
from unittest.mock import patch

from lab.build_solo import DATA
from lab.solo_phrase_background import attach, require
from lab.solo_phrase_cache import build
from lab.solo_phrase_index import encode, load, version
from lab.solo_wake_bench import TestClient

MODES = ("off", "first", "final")


def serve(control, path, digest, mode):
    from lab.solo_host import BASE, SoloHost
    from lab.solo_trial import configure

    require(BASE is None, "independent engine required")
    host = SoloHost(":memory:")
    configure(host, (), False, False, False, False)
    pending = Future()
    hits = Counter()

    def observe(key, ready, stats, worker):
        hits.update(stats)

    attach(host, pending, observe)
    original = host.build_query
    show = host.show
    triggers = []
    with ThreadPoolExecutor(max_workers=1) as executor:

        def publish():
            start = perf_counter()
            index = load(path, digest, version())
            pending.set_result(index)
            return (perf_counter() - start) * 1000

        def begin(label):
            if not triggers:
                triggers.append((label, executor.submit(publish)))

        def query(*args, **kwargs):
            if mode == "first":
                begin("first")
            return original(*args, **kwargs)

        def display(h, seq, stage, label, words, parts=()):
            sent = show(h, seq, stage, label, words, parts)
            if mode == "final" and sent and stage == "F":
                begin(seq)
            return sent

        host.build_query = query
        host.show = display
        host.start()
        try:
            require(
                host.ready.wait(10) and not host.error and host.engine.model is None,
                "startup",
            )
            control.send((host.name, host.policy.version))
            require(control.poll(20) and control.recv() == "done", "missing client")
            if mode == "off":
                require(not triggers and not hits, "unexpected index")
                control.send(("off", 0, 0))
            else:
                label, task = triggers[0]
                elapsed = task.result(timeout=5)
                require(
                    pending.result() is not None and hits["base_hit"] > 0,
                    "no index hits",
                )
                control.send((label, elapsed, hits["base_hit"]))
        finally:
            host.shutdown()
        require(not host.error and not host.worker.is_alive(), "unclean shutdown")


def collect(client, base, key, gap, reader):
    def drain():
        frames = []
        while True:
            at, fields = client.read_frame()
            require(len(fields) == 5 and fields[0] in ids, "unexpected frame")
            frames.append((fields[0], at, fields[1][0], fields[3]))
            if fields[0] == ids[-1] and fields[1].startswith("F"):
                return frames

    ids = [f"010{base + i}" for i in range(len(key))]
    response = reader.submit(drain)
    times = {}
    for i, seq in enumerate(ids):
        if i:
            sleep(max(0, times[ids[0]] + i * gap / 1000 - perf_counter()))
        actual, at = client.send(base + i, key[: i + 1])
        require(actual == seq, "sequence mismatch")
        times[seq] = at
    return describe(ids, times, response.result(timeout=5), gap)


def describe(ids, times, frames, gap):
    first = {}
    for seq, at, stage, words in frames:
        if stage == "D":
            first[seq] = (at - times[seq]) * 1000
    require(
        set(first) == set(ids) and frames[-1][2] == "F" and frames[-1][0] == ids[-1],
        "missing frames",
    )
    end = frames[-1]
    require(len(end[3].split("\t")) > 18, "missing fourth page")
    return (
        first[ids[0]],
        first[ids[-1]],
        (end[1] - times[ids[-1]]) * 1000,
        (times[ids[-1]] - times[ids[0]]) * 1000 - (len(ids) - 1) * gap,
    ), end[3]


def replay(path, digest, mode, gap, *, service_target=serve):
    ctx = get_context("spawn")
    parent, child = ctx.Pipe()
    with parent, child:
        service = ctx.Process(target=service_target, args=(child, path, digest, mode))
        service.start()
        try:
            child.close()
            require(parent.poll(15), "startup timeout")
            name, revision = parent.recv()
            endpoint = SimpleNamespace(
                name=name, policy=SimpleNamespace(version=revision), error=None
            )
            with (
                closing(TestClient(endpoint)) as client,
                ThreadPoolExecutor(max_workers=1) as reader,
            ):
                results = [
                    collect(client, 10 * i, key, gap, reader)
                    for i, key in enumerate(("nbc", "nbz", "nbc"), 1)
                ]
            parent.send("done")
            require(parent.poll(10), "no timing")
            detail = parent.recv()
            service.join(10)
            require(service.exitcode == 0, "child failed")
            return results, detail
        finally:
            if service.is_alive():
                service.terminate()
                service.join(5)


def main(folder, *, modes=MODES, service_target=serve):
    from lab.solo import Solo
    from lab.solo_host import BASE

    require(BASE is None, "independent model required")
    with closing(Solo()) as engine:
        raw = encode(build(engine, True), version())
    path = folder / "phrases.json"
    path.write_bytes(raw)
    digest = sha256(raw).digest()
    reference = None
    stats = defaultdict(list)
    for i in range(6):
        for gap in (35, 65):
            offset = i % 3
            order = modes[offset:] + modes[:offset]
            for mode in order if i < 3 else order[::-1]:
                with (
                    tempfile.TemporaryDirectory() as local,
                    patch.dict(os.environ, {"LOCALAPPDATA": local}),
                ):
                    results, detail = replay(
                        path, digest, mode, gap, service_target=service_target
                    )
                timings, words = zip(*results)
                if reference is None:
                    reference = words
                require(
                    reference == words and words[0] == words[2], "changed final order"
                )
                values = [v for row in timings for v in row] + [detail[1]]
                stats[gap, mode].append(values)
                print(
                    i,
                    gap,
                    mode,
                    detail[0],
                    detail[2],
                    *[round(v, 2) for v in values],
                    flush=True,
                )
    for key, rows in sorted(stats.items()):
        print("median", key, *[round(median(col), 2) for col in zip(*rows)])
    print("PASS identical ordered results", sum(map(len, stats.values())))


if __name__ == "__main__":
    with (
        tempfile.TemporaryDirectory() as temp,
        patch.dict(
            os.environ,
            {"LOCALAPPDATA": temp, "ProgramW6432": str(DATA / "empty-program-files")},
        ),
    ):
        main(Path(temp))
