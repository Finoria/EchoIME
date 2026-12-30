"""Time actual SoloHost candidate and continuation frames from an isolated client."""

import os
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from statistics import median
from time import perf_counter, sleep
from types import SimpleNamespace
from unittest.mock import patch

from lab.build_solo import DATA
from lab.solo_phrase_background import require
from lab.solo_runtime_probe import schedule
from lab.solo_runtime_race import check_frame, receive, run
from lab.solo_wake_bench import TestClient


def serve(pipe, mode):
    from lab.solo_host import BASE, SoloHost
    from lab.solo_trial import configure

    require(BASE is None, "unexpected engine")
    warm, _ = mode
    host = SoloHost(":memory:")
    configure(host, (), False, False, False, False)
    host.start()
    try:
        require(
            host.ready.wait(10) and not host.error and host.engine.model is None,
            "startup",
        )
        marks = {}
        original = host.engine.rank_query

        def ranked(before, after, info, capture):
            result = original(before, after, info, capture)
            if info[0] == "wojt":
                marks["rank"] = perf_counter()
            return result

        host.engine.rank_query = ranked
        pipe.send((host.name, host.policy.version))
        require(receive(pipe) == "start", "start")
        task = schedule(host) if warm else None
        pipe.send(perf_counter())
        require(receive(pipe) == "done", "missing final")
        if warm:
            require(task.result(5) == "loaded", "runtime")
        pipe.send(marks["rank"])
    finally:
        host.shutdown()
    require(not host.worker.is_alive() and not host.error, "shutdown")


def describe(frames, rank):
    stages = "".join(stage for stage, _, _, _ in frames)
    require(stages in ("DF", "DRF"), "invalid stage order")
    _, final, words, parts = frames[-1]
    require(words.split("\t")[0] == "我今天", "wrong ranking")
    _, visible, order, _ = frames[1]
    require(order == words, "rank changed")
    require(0 <= rank <= visible <= final, "invalid clock")
    first = next(
        at for _, at, candidates, _ in frames if candidates.split("\t")[0] == "我今天"
    )
    return (
        (frames[0][1], rank, visible, final, final - visible, first),
        (words, parts),
        stages == "DRF",
    )


def exercise(pipe, mode):
    name, revision = receive(pipe)
    endpoint = SimpleNamespace(
        name=name, policy=SimpleNamespace(version=revision), error=None
    )
    with closing(TestClient(endpoint)) as client, ThreadPoolExecutor(1) as executor:

        def read():
            current = 9
            frames = []
            while True:
                at, fields = client.read_frame()
                current = check_frame(fields, current)
                if current == 13:
                    frames.append((fields[1][0], at, fields[3], fields[4]))
                    if fields[1].startswith("F"):
                        return frames

        reader = executor.submit(read)
        pipe.send("start")
        start = receive(pipe) + mode[1] / 1000
        for i, key in enumerate(("w", "wo", "woj", "wojt")):
            sleep(max(0, start + i * 0.035 - perf_counter()))
            _, last = client.send(10 + i, key)
        frames = reader.result(5)
        pipe.send("done")
        rank = receive(pipe)
    return describe(
        [(s, (t - last) * 1000, w, p) for s, t, w, p in frames], (rank - last) * 1000
    )


def main():
    expected = None
    groups = {}
    for i in range(6):
        for delay in (0, 300) if i % 2 == 0 else (300, 0):
            for warm in (False, True) if i % 2 == 0 else (True, False):
                mode = warm, delay
                metrics, result, early = run(mode, service=serve, client=exercise)
                if expected is None:
                    expected = result
                require(result == expected, "candidate or tail drift")
                groups.setdefault(mode, []).append((*metrics, early))
                print(i, mode, *[round(x, 2) for x in metrics], early, flush=True)
    print("warm delay D rank R_or_F F advance first_correct early_count")
    for mode, rows in groups.items():
        *times, early = zip(*rows)
        print(mode, *[round(median(c), 2) for c in times], sum(early))
    print(
        "PASS",
        sum(map(len, groups.values())),
        "same candidates and parts",
        len(expected[1].split("\t")),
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
