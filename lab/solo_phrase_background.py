"""Exercise asynchronous index publication in a temporary pipe host only."""

import os
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from threading import Event
from unittest.mock import patch

from lab.build_solo import DATA
from lab.solo_phrase_cache import build, suggest
from lab.solo_phrase_index import encode, load, version


def snapshot(future):
    # Never wait for the loader or change tables midway through a query.
    if not future.done() or future.cancelled():
        return None
    if future.exception() is not None:
        return None
    return future.result()


def attach(host, future, observe):
    create = host.open_predictor

    def predictor():
        worker = create()
        rank = worker.rank_query

        def ranked(before, after, query_info, capture):
            index = snapshot(future)
            old = rank(before, after, query_info, capture)
            key, q = query_info
            if (
                before
                or after
                or q.weights
                or len(old) != 18
                or key in worker.model.homophones
            ):
                return old
            stats = Counter()
            _, words = suggest(worker.model, key, q, old, index, stats)
            observe(key, index is not None, stats, worker)
            return words

        worker.rank_query = ranked
        return worker

    host.open_predictor = predictor


def require(condition, label):
    if not condition:
        raise RuntimeError(label)


def exercise(path, digest):
    from lab.solo_host import SoloHost
    from lab.solo_trial import configure
    from lab.solo_wake_bench import TestClient

    host = SoloHost(":memory:")
    configure(host, (), False, False, False, False, expressions=True)
    started, release = Event(), Event()
    pauses = [(Event(), Event()) for _ in range(3)]
    ranks = []
    receipts = []
    selection = host.record_selection

    def record(h, seq, code, app):
        if host.wants_selection(h, seq):
            receipts.append((seq, code))
        selection(h, seq, code, app)

    host.record_selection = record

    def delayed_load():
        started.set()
        require(release.wait(15), "loader release timed out")
        return load(path, digest, version())

    workers = []

    def observe(key, ready, stats, worker):
        workers.append(worker)
        ranks.append((key, ready, stats))
        if len(ranks) in (2, 4, 6):
            entered, resume = pauses[len(ranks) // 2 - 1]
            entered.set()
            require(resume.wait(5), "worker release timed out")

    with ThreadPoolExecutor(max_workers=1) as background:
        future = background.submit(delayed_load)
        attach(host, future, observe)
        host.start()
        try:
            require(
                started.wait(2) and host.ready.wait(10) and not host.error,
                "host startup",
            )
            with closing(TestClient(host)) as client:

                def pending(i, key, index):
                    seq, start = client.send(i, key)
                    _, fields = client.read_frame()
                    require(
                        fields[0] == seq and fields[1].startswith("D"),
                        "expected provisional frame",
                    )
                    require(pauses[index][0].wait(3), "worker did not reach barrier")
                    return seq, start

                frames = []
                first, final, words = client.receive(
                    *client.send(1, "nbc"), frames=frames
                )
                require(
                    not future.done()
                    and frames[0][0] == "D"
                    and len(words.split("\t")) >= 20,
                    "first request waited or lacked suggestions",
                )
                seq, start = pending(2, "nbc", 0)
                release.set()
                require(future.result(timeout=3) is not None, "index unavailable")
                pauses[0][1].set()
                require(
                    client.receive(seq, start)[2] == words, "publication changed output"
                )
                require(client.exchange(3, "nbc")[2] == words, "cached order changed")
                client.send(3, "!F19")
                pending(4, "nbz", 1)
                replacement = client.send(5, "nbc")
                _, fields = client.read_frame()
                require(
                    fields[0] == replacement[0] and fields[1].startswith("D"),
                    "stale frame",
                )
                pauses[1][1].set()
                require(client.receive(*replacement)[2] == words, "replacement changed")
                client.send(4, "!F19")
                pending(6, "nbz", 2)
                configure(host, (), True, False, False, False)
                client.send(6, "!F19")
                private = client.exchange(7, "nbc")[2]
                require(
                    private.split("\t")[0] == "南北朝"
                    and len(private.split("\t")) <= 18,
                    "private mode",
                )
                pauses[2][1].set()
                # Drain the serial inference queue before checking for late frames.
                workers[-1].pool.submit(lambda: None).result(timeout=3)
                require(
                    client.exchange(8, "nbc")[2] == private,
                    "late result crossed privacy revision",
                )
                require(
                    [key for key, _, _ in ranks]
                    == ["nbc", "nbc", "nbc", "nbz", "nbc", "nbz"],
                    "unexpected model query",
                )
                require(receipts == [("0103", "!F19")], "selection consent mismatch")
                require(
                    [ready for _, ready, _ in ranks]
                    == [False, False, True, True, True, True],
                    "snapshot mismatch",
                )
                require(
                    all(
                        stats["base_hit"] and stats["wide_hit"]
                        for _, _, stats in ranks[2:]
                    ),
                    "missing cache hits",
                )
                require(
                    not host.activity.sessions
                    and not host.activity.preferences
                    and not host.error
                    and not host.learn_error,
                    "session state",
                )
                print(
                    "first/final ms",
                    round(first, 2),
                    round(final, 2),
                    "ranks",
                    len(ranks),
                    "accepted receipts",
                    receipts,
                )
        finally:
            release.set()
            for _, resume in pauses:
                resume.set()
            host.shutdown()


def main(folder):
    from lab.solo import Solo
    from lab.solo_host import BASE

    require(BASE is None, "independent engine required")
    with closing(Solo()) as engine:
        raw = encode(build(engine, True), version())
    path = folder / "phrases.json"
    path.write_bytes(raw)
    for _ in range(3):
        exercise(path, sha256(raw).digest())
    print("PASS background index publication and privacy")


if __name__ == "__main__":
    with (
        tempfile.TemporaryDirectory() as temp,
        patch.dict(
            os.environ,
            {"LOCALAPPDATA": temp, "ProgramW6432": str(DATA / "empty-program-files")},
        ),
    ):
        main(Path(temp))
