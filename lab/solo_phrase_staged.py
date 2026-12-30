"""Exercise staged runtime import and verified index use in disposable hosts."""

import os
import sys
import tempfile
from collections import Counter
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import closing
from importlib import import_module
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

from lab.build_solo import DATA
from lab.solo_phrase_background import attach, require
from lab.solo_phrase_index import load, version
from lab.solo_phrase_paced import main
from lab.solo_phrase_paced import serve as baseline
from lab.solo_wake_bench import TestClient


class Staged:
    def __init__(self, host, executor, path, digest):
        self.runtime = None
        self.loader = None
        self.index = Future()
        self.hits = Counter()
        self.trigger = None
        attach(host, self.index, self.observe)
        original = host.build_query
        show = host.show

        def publish():
            start = perf_counter()
            index = load(path, digest, version())
            self.index.set_result(index)
            return (perf_counter() - start) * 1000

        def query(*args, **kwargs):
            if self.runtime is None and host.ai and not host.policy.private:
                self.runtime = executor.submit(import_module, "onnxruntime")
            return original(*args, **kwargs)

        def display(h, seq, stage, label, words, parts=()):
            sent = show(h, seq, stage, label, words, parts)
            if (
                sent
                and stage == "F"
                and words
                and self.runtime is not None
                and self.loader is None
                and host.ai
                and not host.policy.private
            ):
                self.trigger = seq
                self.loader = executor.submit(publish)
            return sent

        host.build_query = query
        host.show = display

    def observe(self, key, ready, stats, worker):
        self.hits.update(stats)


def serve(control, path, digest, mode):
    if mode != "staged":
        return baseline(control, path, digest, mode)
    from lab.solo_host import BASE, SoloHost
    from lab.solo_trial import configure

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
            control.send((host.name, host.policy.version))
            require(control.poll(20) and control.recv() == "done", "missing client")
            state.runtime.result(timeout=5)
            elapsed = state.loader.result(timeout=5)
            require(
                state.index.result() is not None
                and state.hits["base_hit"]
                and state.hits["wide_hit"],
                "index not used",
            )
            control.send((state.trigger, elapsed, state.hits["base_hit"]))
        finally:
            host.shutdown()
        require(not host.error and not host.worker.is_alive(), "unclean shutdown")


def boundaries(folder):
    from lab.solo_host import BASE, SoloHost
    from lab.solo_trial import configure

    require(BASE is None, "independent model required")
    for mode in ("private", "exclude", "cancel"):
        host = SoloHost(":memory:")
        configure(
            host,
            ("cost.exe",) if mode == "exclude" else (),
            mode == "private",
            False,
            False,
            False,
        )
        with ThreadPoolExecutor(max_workers=1) as executor:
            state = Staged(host, executor, folder / "absent", b"")
            host.start()
            try:
                require(host.ready.wait(10) and not host.error, "startup")
                with closing(TestClient(host)) as client:
                    if mode == "cancel":
                        seq, _ = client.send(1, "nbc")
                        _, fields = client.read_frame()
                        require(
                            fields[0] == seq and fields[1].startswith("D"),
                            "missing provisional",
                        )
                        # Empty context cannot satisfy a one-character follow-up.
                        # This supersedes the current query without ranking another.
                        stop, _ = client.send(2, "~1")
                        _, fields = client.read_frame()
                        require(
                            fields[0] == stop
                            and fields[1].startswith("F")
                            and not fields[3],
                            "cancel failed",
                        )
                        host.engine.pool.submit(lambda: None).result(timeout=5)
                        require(state.runtime is not None, "runtime not requested")
                        configure(host, (), True, False, False, False)
                    words = client.exchange(3, "nbc")[2].split("\t")
                    require(
                        words[0] == "南北朝" and len(words) <= 18,
                        "expected basic result",
                    )
                    require(
                        state.loader is None
                        and not state.hits
                        and not state.index.done(),
                        "unexpected index work",
                    )
                    if mode != "cancel":
                        require(
                            state.runtime is None and host.engine.model is None,
                            "unexpected model work",
                        )
            finally:
                host.shutdown()
            require(not host.error and not host.worker.is_alive(), "shutdown")
            print("PASS", mode, flush=True)


if __name__ == "__main__":
    with (
        tempfile.TemporaryDirectory() as temp,
        patch.dict(
            os.environ,
            {"LOCALAPPDATA": temp, "ProgramW6432": str(DATA / "empty-program-files")},
        ),
    ):
        boundaries(Path(temp))
        main(Path(temp), modes=("off", "final", "staged"), service_target=serve)
