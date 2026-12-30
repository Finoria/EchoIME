"""Synthetic message-pipe A/B. No user data, desktop profile or real registration."""

import _winapi as win
import ctypes as c
import math
import os
import tempfile
import time
from collections import defaultdict
from contextlib import closing
from ctypes import wintypes as w
from statistics import median
from unittest.mock import patch

from lab.build_solo import DATA


class TestClient:
    def __init__(self, host, app="cost.exe"):
        self.app = app
        from broker import close, set_mode
        from lab.solo_wake import new_event

        deadline = time.monotonic() + 2
        while True:
            try:
                self.h = win.CreateFile(
                    host.name,
                    0xC0000000,
                    0,
                    0,
                    3,
                    win.FILE_FLAG_OVERLAPPED | 0x110000,
                    0,
                )
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.002)
        if not set_mode(self.h, c.byref(w.DWORD(2)), None, None):
            close(self.h)
            raise c.WinError(c.get_last_error())
        self.stop = new_event(None, True, False, None)
        if not self.stop:
            close(self.h)
            raise c.WinError(c.get_last_error())
        self.host = host

    def close(self):
        win.CloseHandle(self.h)
        win.CloseHandle(self.stop)

    def exchange(self, i, py):
        return self.receive(*self.send(i, py))

    def send(self, i, py, left=None):
        from lab.solo_wake import finish

        seq = f"010{i}"
        context = "" if left is None else f"\n{left}\n"
        msg = f"{seq}\n{self.host.policy.version}|{self.app}\n{py}\n{context}".encode(
            "utf-16-le"
        )
        start = time.perf_counter()
        op, _ = win.WriteFile(self.h, msg, True)
        if finish(op, self.stop, 2000) != (len(msg), 0):
            raise RuntimeError("client write")
        return seq, start

    def read_frame(self):
        from lab.solo_wake import finish

        op, _ = win.ReadFile(self.h, 8192, True)
        n, err = finish(op, self.stop, 3000)
        at = time.perf_counter()
        if err or not n:
            raise RuntimeError(("read", err, self.host.error))
        return at, op.getbuffer().decode("utf-16-le").split("\n")

    def receive(self, seq, start, label=None, *, frames=None):
        first = None
        while True:
            at, fields = self.read_frame()
            elapsed = (at - start) * 1000
            if len(fields) != 5 or fields[0] != seq:
                raise RuntimeError("mismatched sequence")
            if label is not None and fields[2] != label:
                raise RuntimeError("wrong client label")
            if frames is not None:
                frames.append(
                    (fields[1][0], round(elapsed, 2), fields[3].split("\t", 1)[0])
                )
            self.label = fields[2]
            if first is None:
                first = elapsed
            if fields[1].startswith("F"):
                if not fields[3]:
                    raise RuntimeError("empty final")
                return first, elapsed, fields[3]


def run(wake, samples):
    from lab.solo_host import BASE, SoloHost
    from lab.solo_trial import configure
    from lab.solo_wake import Wake

    if BASE is not None:
        raise RuntimeError("requires independent engine")
    host = SoloHost(":memory:")
    if wake:
        host.transport = Wake()
    configure(host, (), False, False, False, False)
    host.start()
    results = []
    try:
        if not host.ready.wait(10) or host.error:
            raise RuntimeError(host.error or "startup timeout")
        with closing(TestClient(host)) as client:
            for i, key in enumerate(("w", "wo", "woj", "wojt")):
                client.exchange(i, key)
            for i in range(20):
                time.sleep(0.25)
                for j, key in enumerate(("w", "wo", "woj", "wojt")):
                    first, final, words = client.exchange(100 + i * 4 + j, key)
                    samples[wake, "continuous" if j else "paused"].append(
                        (first, final)
                    )
                    results.append(words)
        for i in range(20):
            with closing(TestClient(host)) as client:
                first, final, words = client.exchange(500 + i, "wojt")
                samples[wake, "reopened"].append((first, final))
                results.append(words)
        if host.error:
            raise RuntimeError(host.error)
        print("wake" if wake else "poll", len(results), "responses", flush=True)
        return results
    finally:
        host.shutdown()
        if wake and (
            host.transport.clients
            or host.worker.is_alive()
            or host.transport.listener.is_alive()
        ):
            raise RuntimeError("shutdown did not finish")


def main():
    samples = defaultdict(list)
    expected = None
    for wake in (False, True, True, False):
        with (
            tempfile.TemporaryDirectory() as root,
            patch.dict(
                os.environ,
                {
                    "LOCALAPPDATA": root,
                    "ProgramW6432": str(DATA / "empty-program-files"),
                },
            ),
        ):
            rows = run(wake, samples)
            if expected is not None and rows != expected:
                raise RuntimeError("different candidate order")
            expected = rows
    for key, values in sorted(samples.items()):
        print(
            key,
            len(values),
            "first then final median/p95 ms",
            *[
                round(v, 3)
                for group in zip(*values, strict=True)
                for v in (
                    median(group),
                    sorted(group)[math.ceil(len(group) * 0.95) - 1],
                )
            ],
        )
    print("PASS identical final candidate lists")


if __name__ == "__main__":
    main()
