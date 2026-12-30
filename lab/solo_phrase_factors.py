"""Separate runtime import and index parsing costs on first input, offline."""

import os
import sys
import tempfile
from collections import defaultdict
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
from importlib import import_module
from pathlib import Path
from statistics import median
from time import perf_counter
from unittest.mock import patch

from lab.build_solo import DATA
from lab.solo_phrase_background import attach, require
from lab.solo_phrase_cache import build
from lab.solo_phrase_index import encode, load, version
from lab.solo_phrase_paced import replay

MODES = ("off", "import", "parse", "both")


def order(i):
    k = i % len(MODES)
    modes = MODES[k:] + MODES[:k]
    return modes if i < len(MODES) else modes[::-1]


def serve(control, path, digest, settings):
    from lab.solo_host import BASE, SoloHost
    from lab.solo_trial import configure

    mode, revision = settings
    require(BASE is None and mode in MODES, "independent engine required")
    host = SoloHost(":memory:")
    configure(host, (), False, False, False, False)
    # All four arms deliberately use the same live scoring path, so differences
    # in the amount of work after model initialization cannot mask contention.
    attach(host, Future(), lambda *_: None)
    original = host.build_query
    tasks = {}
    started = []

    def timed(name):
        start = perf_counter()
        if name == "import":
            require(
                import_module("onnxruntime").__version__ == revision[2],
                "runtime mismatch",
            )
        else:
            require(load(path, digest, revision) is not None, "index rejected")
        return (perf_counter() - start) * 1000

    with ThreadPoolExecutor(max_workers=2) as executor:

        def query(*args, **kwargs):
            if not started:
                started.append(perf_counter())
                for name in ("import", "parse"):
                    if mode in (name, "both"):
                        tasks[name] = executor.submit(timed, name)
            return original(*args, **kwargs)

        host.build_query = query
        host.start()
        try:
            require(
                host.ready.wait(10)
                and not host.error
                and host.engine.model is None
                and "onnxruntime" not in sys.modules,
                "unexpected warm host",
            )
            control.send((host.name, host.policy.version))
            require(control.poll(20) and control.recv() == "done", "missing client")
            elapsed = {name: job.result(timeout=5) for name, job in tasks.items()}
            require(
                host.engine.model is not None and version() == revision,
                "missing verified model or version mismatch",
            )
            control.send((elapsed.get("import", 0), elapsed.get("parse", 0)))
        finally:
            host.shutdown()
        require(not host.error and not host.worker.is_alive(), "shutdown")


def main(folder):
    from lab.solo import Solo
    from lab.solo_host import BASE

    require(BASE is None, "independent model required")
    revision = version()
    with closing(Solo()) as engine:
        raw = encode(build(engine, True), revision)
    path = folder / "phrases.json"
    path.write_bytes(raw)
    digest = sha256(raw).digest()
    stats = defaultdict(list)
    reference = None
    for i in range(8):
        for gap in (35, 65) if i % 2 else (65, 35):
            for mode in order(i):
                with (
                    tempfile.TemporaryDirectory() as local,
                    patch.dict(os.environ, {"LOCALAPPDATA": local}),
                ):
                    results, detail = replay(
                        path, digest, (mode, revision), gap, service_target=serve
                    )
                timings, words = zip(*results)
                if reference is None:
                    reference = words
                require(words == reference and words[0] == words[2], "changed order")
                row = (*timings[0], *detail, timings[1][2], timings[2][2])
                stats[gap, mode].append(row)
                print(i, gap, mode, *[round(v, 2) for v in row], flush=True)
    print(
        "median ms firstD lastD final drift import parse warm2 warm3 / max lastD final / count lastD>20"
    )
    for key, rows in sorted(stats.items()):
        print(
            "summary",
            *key,
            *[round(median(c), 2) for c in zip(*rows)],
            *[round(max(r[j] for r in rows), 2) for j in (1, 2)],
            sum(r[1] > 20 for r in rows),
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
