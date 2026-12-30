"""Isolated cold ranking experiment. Only four synthetic spellings cross the pipe."""

import os
import sys
import tempfile
from collections import Counter
from concurrent.futures import Future
from contextlib import closing
from importlib import import_module
from multiprocessing import get_context
from statistics import median
from time import perf_counter
from unittest.mock import patch

from lab.build_solo import DATA
from lab.solo_phrase_background import require
from lab.solo_phrase_cache import suggest
from lab.solo_phrase_preload import sample


def validate(key):
    require(key in ("n", "nb", "nbc", "nbz"), "unexpected spelling")
    return key


def rank(engine, key):
    validate(key)
    from lab.solo_typo import prepare
    from pipeline import query

    q = prepare(engine.lex, key, query(engine.lex, engine.mem, "实验", key, ""), "")
    old = engine.rank_candidates(key, "", "", q=q)[0][:18]
    return suggest(engine, key, q, old, None, Counter())[1]


def helper(pipe, standby):
    from bench import resident
    from lab.solo_host import BASE, Solo

    require(BASE is None, "unexpected engine")
    with pipe:
        if standby:
            require("onnxruntime" not in sys.modules, "premature runtime")
            pipe.send(("idle", resident()))
            command = pipe.recv()
            if command is None:
                return
            require(command == "initialize", "unexpected wake")
        run_model(pipe, Solo, resident)


def run_model(pipe, factory, resident):
    with closing(factory()) as engine:
        pipe.send("ready")
        while True:
            command = pipe.recv()
            if command is None:
                return
            pipe.send(resident() if command == "rss" else rank(engine, command))


class Remote:
    def __init__(self, standby=False):
        ctx = get_context("spawn")
        self.pipe, other = ctx.Pipe()
        self.process = ctx.Process(target=helper, args=(other, standby), daemon=True)
        with other:
            self.process.start()
        try:
            if standby:
                state, self.idle = self.receive()
                require(state == "idle" and self.idle > 0, "standby failed")
            else:
                require(self.receive() == "ready", "startup")
        except BaseException:
            self.close()
            raise

    def activate(self):
        require(self.request("initialize") == "ready", "activation failed")
        return self

    def receive(self):
        require(self.pipe.poll(5), "helper timeout")
        return self.pipe.recv()

    def request(self, key):
        self.pipe.send(key)
        return self.receive()

    def close(self):
        try:
            with self.pipe:
                if self.process.is_alive():
                    self.pipe.send(None)
        finally:
            self.process.join(3)
            if self.process.is_alive():
                self.process.terminate()
                self.process.join(2)
            require(self.process.exitcode == 0, "helper failed")


def serve(control, path, digest, settings):
    from bench import resident
    from lab.solo_host import BASE, SoloHost
    from lab.solo_trial import configure
    from predict import Predictor

    mode, _ = settings
    standby = mode == "standby"
    preload = mode == "runtime"
    remote = mode is True or standby
    pending = Future()
    require(BASE is None, "unexpected engine")

    class Host(SoloHost):
        def open_predictor(self):
            worker = super().open_predictor()
            if standby:
                worker.factory = lambda: pending.result(timeout=6).activate()
            elif preload:
                factory = worker.factory

                def initialized():
                    pending.result(timeout=6)
                    return factory()

                worker.factory = initialized
            elif remote:
                worker.factory = Remote

            def ranked(before, after, info, capture):
                key = validate(info[0])
                return worker.model.request(key) if remote else rank(worker.model, key)

            worker.rank_query = ranked
            worker.purge = lambda: Predictor.purge(worker)
            worker.continue_word = lambda before, word, mode, interrupt, due: (word,)
            return worker

    host = Host(":memory:")
    configure(host, (), False, False, False, False)
    spare = None
    host.start()
    try:
        require(
            host.ready.wait(10)
            and not host.error
            and host.engine.model is None
            and "onnxruntime" not in sys.modules,
            "startup",
        )
        initial = resident()
        ready = perf_counter()
        control.send((host.name, host.policy.version))
        if standby:
            spare = Remote(standby=True)
            initial += spare.idle
            pending.set_result(spare)
        elif preload:
            runtime = import_module("onnxruntime")
            require(host.engine.model is None, "model before runtime gate")
            initial = resident()
            pending.set_result(runtime)
        require(control.poll(20) and control.recv() == "done", "missing client")
        require(("onnxruntime" in sys.modules) != remote, "runtime location")
        model = host.engine.model
        extra = model.request("rss") if remote else 0
        control.send((ready, initial, extra, resident()))
    finally:
        try:
            host.shutdown()
        finally:
            if spare is not None and spare.process.exitcode is None:
                spare.close()
    require(not host.worker.is_alive() and not host.error, "shutdown")
    if remote:
        require(model.process.exitcode == 0, "helper exit")


GAPS = (35, 50, 70, 100, 140, 180)


def schedule(rounds, gaps):
    for i in range(rounds):
        k = i % len(gaps)
        for gap in gaps[k:] + gaps[:k]:
            for remote in (False, True) if i % 2 == 0 else (True, False):
                yield i, gap, remote


def summarize(data):
    delays = list(zip(*(row[1:4] for row in data)))
    return (
        *[round(median(c), 2) for c in zip(*data)],
        "maxD",
        round(max(map(max, delays)), 2),
        "over20_by_key",
        *[sum(v > 20 for v in column) for column in delays],
        "max_abs_drift",
        round(max(abs(row[5]) for row in data), 2),
    )


def main(rounds=8, gaps=(70,)):
    rows = {}
    expected = None
    for i, gap, remote in schedule(rounds, gaps):
        metrics, words = sample(None, None, remote, 0, service_target=serve, gap=gap)
        if expected is None:
            expected = words
        require(words == expected and words[0] == words[2], "candidate drift")
        row = (*metrics, metrics[-1] + metrics[-2])
        rows.setdefault((gap, remote), []).append(row)
        print(i, gap, remote, *[round(x, 2) for x in row], flush=True)
    print("gap remote ready_to_input D1 D2 D3 F3 drift initial helper host sum")
    for (gap, remote), data in rows.items():
        print(gap, remote, *summarize(data))
    print("PASS", sum(map(len, rows.values())), "identical ordered results")


def trials(rounds, warmup=False):
    modes = (False, "runtime" if warmup else True, "standby")
    delays = (0, 150, 300, 500) if warmup else (0, 500)
    for i in range(rounds):
        k = i % 3
        for delay in delays if i % 2 == 0 else reversed(delays):
            for mode in modes[k:] + modes[:k]:
                yield i, delay, mode


def standby_bench(warmup=False):
    with closing(Remote(standby=True)) as idle:
        print("unused helper MiB", idle.idle)
    require(idle.process.exitcode == 0, "idle shutdown")
    rows = {}
    expected = None
    for i, delay, mode in trials(6, warmup):
        metrics, words = sample(None, None, mode, delay, service_target=serve, gap=100)
        if expected is None:
            expected = words
        require(words == expected and words[0] == words[2], "candidate drift")
        row = (*metrics, metrics[-1] + metrics[-2])
        rows.setdefault((delay, mode), []).append(row)
        print(i, delay, mode, *[round(v, 2) for v in row], flush=True)
    print(
        "delay mode ready_to_input D1 D2 D3 F3 drift initial_plus_idle helper host sum"
    )
    for key, data in rows.items():
        print(*key, *summarize(data))
    print("PASS", sum(map(len, rows.values())), "identical ordered results")


if __name__ == "__main__":
    with (
        tempfile.TemporaryDirectory() as temp,
        patch.dict(
            os.environ,
            {"LOCALAPPDATA": temp, "ProgramW6432": str(DATA / "empty-program-files")},
        ),
    ):
        if sys.argv[1:] in (["--standby"], ["--warmup"]):
            standby_bench(sys.argv[1] == "--warmup")
        elif sys.argv[1:] == ["--sweep"]:
            main(6, GAPS)
        else:
            require(
                not sys.argv[1:],
                "expected --standby, --warmup, --sweep or no arguments",
            )
            main()
