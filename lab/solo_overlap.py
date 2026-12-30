"""Compare parallel and sequential first-use loading in disposable Solo hosts."""

import json
import os
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from statistics import median
from threading import Event
from threading import enumerate as threads
from unittest.mock import patch

from lab.build_solo import DATA


def sample(mode, gap):
    from bench import resident
    from lab import solo
    from lab.solo_host import BASE, SoloHost
    from lab.solo_trial import configure
    from lab.solo_wake_bench import TestClient

    if mode not in ("serial", "parallel"):
        raise ValueError(mode)
    if BASE is not None:
        raise RuntimeError("independent engine required")
    started = Event()
    marks = {}

    def load():
        started.set()
        t = time.perf_counter()
        if mode == "serial":
            result = solo.Solo()
        else:
            # Keep both SQLite connections on the predictor thread. Only
            # the verified model is prepared by a short-lived helper.
            with ThreadPoolExecutor(1, thread_name_prefix="solo-prepare") as pool:
                model = pool.submit(solo.verified_model)
                with patch.object(solo, "verified_model", model.result):
                    result = solo.Solo()
        marks["load"] = time.perf_counter() - t
        return result

    class Probe(SoloHost):
        def open_predictor(self):
            engine = super().open_predictor()
            engine.factory = load
            return engine

    host = Probe(":memory:")
    configure(host, (), False, False, False, False)
    host.start()
    try:
        if not host.ready.wait(10) or host.error or started.is_set():
            raise RuntimeError(host.error or "unexpected startup")
        with closing(TestClient(host)) as client:
            first = []
            answers = []
            sent = {}
            when = 0.0
            for i, key in enumerate(("w", "wo", "woj", "wojt")):
                if i:
                    time.sleep(max(0, when + gap / 1000 - time.perf_counter()))
                seq, when = client.send(i + 1, key)
                sent[seq] = when
                while True:
                    at, fields = client.read_frame()
                    if len(fields) != 5 or fields[0] not in sent:
                        raise RuntimeError("invalid frame")
                    if fields[0] != seq:
                        continue
                    stage = fields[1][0]
                    if stage == "D":
                        if i == 3 and fields[3].split("\t")[0] != "我今天":
                            raise RuntimeError("unexpected provisional choice")
                        first.append(at - when)
                        if i < 3:
                            break
                    if stage in ("R", "F"):
                        marks.setdefault("rank", at - when)
                        marks.setdefault("total", at - next(iter(sent.values())))
                    if stage == "F":
                        if fields[3].split("\t")[0] != "我今天":
                            raise RuntimeError("missing final choice")
                        answers.append(fields[3:])
                        break
                if gap < 0:
                    if not started.wait(2):
                        raise RuntimeError("model did not start")
                    break
            if gap >= 0:
                if len(first) != 4 or not answers:
                    raise RuntimeError("missing provisional or final frame")
                marks.update(
                    first=first[0],
                    slowest=max(first),
                    last=first[-1],
                    typing=when - next(iter(sent.values())),
                )
                for i, key in enumerate(
                    ("nijt", "shi", "wjt", "shurufa", "woxiangquchaoshi"), 10
                ):
                    answers.append(client.exchange(i, key)[2])
                rss = resident()
    finally:
        t = time.perf_counter()
        host.shutdown()
        marks["shutdown"] = time.perf_counter() - t
    if (
        host.worker.is_alive()
        or host.error
        or any(t.name.startswith(("solo-prepare", "local-lm")) for t in threads())
    ):
        raise RuntimeError(host.error or "incomplete shutdown")
    row = {k: round(v * 1000, 2) for k, v in marks.items()}
    if gap >= 0:
        row.update(rss=rss, answers=answers)
    return row


def compare():
    for gap in (-1, 35, 65, 110):
        expected = None
        groups = {"serial": [], "parallel": []}
        for i in range(2 if gap < 0 else 6):
            for mode in groups if not i % 2 else reversed(groups):
                raw = subprocess.check_output(
                    [
                        sys.executable,
                        "-E",
                        "-s",
                        "-B",
                        "-X",
                        "utf8",
                        "-m",
                        "lab.solo_overlap",
                        mode,
                        str(gap),
                    ],
                    timeout=25,
                )
                row = json.loads(raw)
                answers = row.pop("answers", None)
                if expected is None:
                    expected = answers
                if answers != expected:
                    raise RuntimeError("different results")
                groups[mode].append(row)
                print(gap, mode, row, flush=True)
        for mode, rows in groups.items():
            print(
                "median",
                gap,
                mode,
                {k: round(median(r[k] for r in rows), 2) for k in rows[0]},
                flush=True,
            )
    print("PASS matching choices and clean shutdown")


if __name__ == "__main__":
    if len(sys.argv) == 1:
        compare()
    else:
        with (
            tempfile.TemporaryDirectory() as temp,
            patch.dict(
                os.environ,
                {
                    "LOCALAPPDATA": temp,
                    "ProgramW6432": str(DATA / "empty-program-files"),
                },
            ),
        ):
            print(json.dumps(sample(sys.argv[1], int(sys.argv[2]))))
