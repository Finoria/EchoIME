"""Measure when an import-only warmup competes with synthetic typing."""

import os
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
from importlib import import_module
from pathlib import Path
from statistics import median
from time import perf_counter, sleep
from unittest.mock import patch

from lab import solo_phrase_paced as paced
from lab.build_solo import DATA
from lab.solo_phrase_background import require
from lab.solo_phrase_cache import build
from lab.solo_phrase_index import encode, version
from lab.solo_phrase_staged import Staged

DELAYS = (0, 80, 150, 500)


def serve(control, path, digest, settings):
    from bench import resident
    from lab.solo_host import BASE, SoloHost
    from lab.solo_trial import configure

    preload, delay = settings
    require(BASE is None, "independent engine required")
    host = SoloHost(":memory:")
    configure(host, (), False, False, False, False)
    with ThreadPoolExecutor(max_workers=1) as executor:
        state = Staged(host, executor, path, digest)
        host.start()
        try:
            require(
                host.ready.wait(10)
                and not host.error
                and host.engine.model is None
                and "onnxruntime" not in sys.modules,
                "unexpected startup",
            )
            initial = resident()
            idle = None
            ready = perf_counter()
            if preload:
                state.runtime = executor.submit(import_module, "onnxruntime")
            control.send((host.name, host.policy.version))
            if delay == 500:
                sleep(0.4)
                require(
                    host.engine.model is None and state.loader is None,
                    "premature model/index",
                )
                if preload:
                    require(
                        state.runtime.done() and state.runtime.exception() is None,
                        "runtime not ready at idle sample",
                    )
                else:
                    require(state.runtime is None, "unexpected pre-import")
                idle = resident()
            require(control.poll(20) and control.recv() == "done", "missing client")
            state.runtime.result(timeout=5)
            state.loader.result(timeout=5)
            require(
                state.index.result() is not None
                and state.hits["base_hit"]
                and state.hits["wide_hit"],
                "index not used",
            )
            control.send((ready, initial, idle, resident()))
        finally:
            host.shutdown()
        require(not host.worker.is_alive() and not host.error, "shutdown")


def delays(sent, received):
    ids = ("01010", "01011", "01012")
    require(set(received) == set(ids), "missing provisional reply")
    return tuple((received[seq] - sent[seq]) * 1000 for seq in ids)


def sample(path, digest, preload, delay, *, service_target=serve, gap=70):
    sent = {}
    received = {}

    class Client(paced.TestClient):
        def send(self, i, py, left=None):
            if i == 10 and delay:
                sleep(delay / 1000)
            seq, at = super().send(i, py, left)
            sent[seq] = at
            return seq, at

        def read_frame(self):
            at, fields = super().read_frame()
            if fields[0].startswith("0101") and fields[1].startswith("D"):
                received[fields[0]] = at
            return at, fields

    with patch.object(paced, "TestClient", Client):
        results, detail = paced.replay(
            path, digest, (preload, delay), gap, service_target=service_target
        )
    ready, initial, idle, active = detail
    times, words = zip(*results)
    elapsed = (sent["01010"] - ready) * 1000
    metrics = (
        elapsed,
        *delays(sent, received),
        times[0][2],
        times[0][3],
        initial,
        idle or 0,
        active,
    )
    return metrics, words


def schedule(rounds):
    for i in range(rounds):
        k = i % len(DELAYS)
        for delay in DELAYS[k:] + DELAYS[:k]:
            for preload in (False, True) if i % 2 == 0 else (True, False):
                yield i, delay, preload


def main(folder):
    from lab.solo import Solo
    from lab.solo_host import BASE

    require(BASE is None, "independent model required")
    with closing(Solo()) as engine:
        raw = encode(build(engine, True), version())
    path = folder / "phrases.json"
    path.write_bytes(raw)
    digest = sha256(raw).digest()
    reference = None
    stats = {}
    for i, delay, preload in schedule(6):
        with (
            tempfile.TemporaryDirectory() as local,
            patch.dict(os.environ, {"LOCALAPPDATA": local}),
        ):
            metrics, words = sample(path, digest, preload, delay)
        if reference is None:
            reference = words
        require(reference == words and words[0] == words[-1], "changed final order")
        stats.setdefault((delay, preload), []).append(metrics)
        print(i, delay, preload, *[round(v, 2) for v in metrics], flush=True)
    print("median actualDelay D1 D2 D3 F3 drift initial idle active / maxD countSlow")
    for key, rows in sorted(stats.items()):
        peaks = [max(r[1:4]) for r in rows]
        print(
            "summary",
            *key,
            *[round(median(col), 2) for col in zip(*rows)],
            round(max(peaks), 2),
            sum(v > 20 for v in peaks),
        )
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
