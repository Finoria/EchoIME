"""Synthetic queue-to-response timing. No Windows hooks, client pipe or user database."""

import math
import sys
from pathlib import Path
from queue import Queue
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter, process_time, sleep
from unittest.mock import patch

from bench import resident
from broker import IDLE_SECONDS, Host, Residency


def run(host, outputs):
    seq = 0
    base = []
    ordered = []
    done = []

    def send(key, context):
        nonlocal seq
        seq += 1
        start = perf_counter()
        number = f"010{seq}"
        host.events.put((1, number, f"{host.policy.version}|bench.exe", key, context))
        return start, number

    def finish(start, number):
        d = r = None
        while True:
            stamp, n, stage, words = outputs.get(timeout=10)
            if n != number:
                continue
            ms = (stamp - start) * 1000
            if stage == "D":
                d = ms
            elif stage == "R":
                r = ms
            elif stage == "F":
                assert d is not None and words
                return d, r or ms, ms, words

    if "--warm" in sys.argv:
        start = perf_counter()
        while host.engine.model is None:
            if perf_counter() - start > 10:
                raise TimeoutError("preload")
            sleep(0.002)
        print(
            "preload after ready ms",
            round(1000 * (perf_counter() - start), 2),
            "MiB",
            resident(),
        )
    cold = finish(*send("yiyi", "这件事很有"))
    print("First request ms", cold[:3], flush=True)
    if "--dual" in sys.argv:
        if host.engine.loading is not None:
            host.engine.loading.result(timeout=15)
        finish(*send("yiyi", "这件事很有"))
        assert host.engine.fast and not host.engine.disabled
    if "--suspend" in sys.argv:
        from weakref import ref

        engine = host.engine
        for reason in ("ai-off", "private", "ai-off"):
            handles = [ref(engine.model)]
            if "--dual" in sys.argv:
                handles.extend([ref(engine.fast), ref(engine.fast.session)])
            loaded = resident()
            start = perf_counter()
            if reason == "private":
                host.policy.update(True, [], False)
            else:
                host.ai = False
            while any(handle() is not None for handle in handles):
                if perf_counter() - start > 8:
                    raise TimeoutError(
                        (reason, host.error, [bool(h()) for h in handles])
                    )
                sleep(0.02)
            elapsed = perf_counter() - start
            _, number = send("wojt", "")
            _, n, stage, words = outputs.get(timeout=5)
            assert (n, stage, words[0]) == (number, "F", "我今天")
            assert engine.model is None and getattr(engine, "fast", None) is None
            print(
                reason,
                "loaded/off MiB",
                loaded,
                resident(),
                "seconds",
                round(elapsed, 3),
                flush=True,
            )
            if reason == "private":
                host.policy.update(False, [], False)
            else:
                host.ai = True
            finish(*send("yiyi", "这件事很有"))
            if "--dual" in sys.argv:
                engine.loader.submit(lambda: None).result(15)
                finish(*send("yiyi", "这件事很有"))
                assert engine.fast and not engine.disabled
            assert engine.model is not None and not host.error
        print("PASS release, dictionary fallback and reload")
        return
    seq_start = seq
    cpu = process_time()
    begin = perf_counter()
    hits = top6 = 0
    for line in (
        Path(__file__)
        .with_name("lab")
        .joinpath("holdout.txt")
        .read_text(encoding="utf8")
        .splitlines()
    ):
        _, ctx, gold, *keys = line.split()
        for key in keys:
            for i in range(1, len(key) + 1):
                start, number = send(key[:i], ctx)
                if i < len(key):
                    sleep(max(0, 0.035 - (perf_counter() - start)))
            d, r, f, words = finish(start, number)
            base.append(d)
            ordered.append(r)
            done.append(f)
            hits += words[0] == gold
            top6 += gold in words[:6]
    print(
        "requests",
        seq - seq_start,
        "cases",
        len(base),
        "top1",
        hits,
        "top6",
        top6,
        "seconds",
        round(perf_counter() - begin, 3),
        "CPU",
        round(process_time() - cpu, 3),
        "MiB",
        resident(),
    )
    for label, values in zip(
        ["dictionary", "rank", "final"], [base, ordered, done], strict=True
    ):
        print(
            label,
            "median / p95 / max ms",
            *[
                round(v, 2)
                for v in (
                    median(values),
                    sorted(values)[math.ceil(0.95 * len(values)) - 1],
                    max(values),
                )
            ],
        )
    assert not host.error and not getattr(host.engine, "disabled", None)
    if "--idle" in sys.argv:
        # Advance only the idle policy clock. Use the real serial inference worker.
        engine = host.engine
        control = Residency()
        control.update(engine, "空闲释放", True, engine.last_submit + IDLE_SECONDS)
        engine.pool.submit(lambda: None).result(5)
        assert engine.model is None
        print("after simulated idle MiB", resident())
        reload = finish(*send("yiyi", "这件事很有"))
        assert engine.model is not None and reload[3][0] == cold[3][0]
        print("reload ms", reload[:3], "MiB", resident())


def main():
    outputs = Queue()

    def emit(h, n, stage, label, words, parts=()):
        outputs.put((perf_counter(), n, stage[0], words))
        return True

    with (
        TemporaryDirectory() as tmp,
        patch("broker.endpoint", return_value=Path(tmp) / "unused"),
        patch("broker.reply", new=emit),
    ):
        h = Host(Path(tmp) / "temp.db")
        if "--warm" in sys.argv:
            h.load_mode = "启动预热"
        h.listen = h.ready.set
        h.start()
        try:
            assert h.ready.wait(5)
            run(h, outputs)
        finally:
            h.shutdown()


if __name__ == "__main__":
    main()
