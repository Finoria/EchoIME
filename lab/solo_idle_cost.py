"""Measure the cost of connected but silent local clients, without live input."""

import argparse
import ctypes as c
import os
import tempfile
import time
from contextlib import ExitStack
from ctypes import wintypes as w
from unittest.mock import patch

from lab.build_solo import DATA


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--wake", action="store_true")
    args = parser.parse_args()
    with (
        tempfile.TemporaryDirectory() as temp,
        patch.dict(
            os.environ,
            {"LOCALAPPDATA": temp, "ProgramW6432": str(DATA / "empty-program-files")},
        ),
    ):
        from bench import resident
        from broker import P, api, close, k
        from lab.solo_host import BASE, SoloHost

        if BASE is not None:
            raise RuntimeError("requires isolated Solo")
        connect = api(
            k,
            "CreateFileW",
            w.HANDLE,
            w.LPCWSTR,
            w.DWORD,
            w.DWORD,
            P,
            w.DWORD,
            w.DWORD,
            w.HANDLE,
        )
        cycles = api(k, "QueryProcessCycleTime", w.BOOL, w.HANDLE, P)

        def counter():
            value = c.c_ulonglong()
            if not cycles(P(-1), c.byref(value)):
                raise c.WinError(c.get_last_error())
            return value.value

        host = SoloHost(":memory:")
        if args.wake:
            from lab.solo_wake import Wake

            host.transport = Wake()
        # Count real server-side readers, not just successful client opens.
        readers = set()
        reader = host.reader

        def tracked(h):
            readers.add(h)
            try:
                reader(h)
            finally:
                readers.discard(h)

        host.reader = tracked
        host.start()
        try:
            if not host.ready.wait(10) or host.error:
                raise RuntimeError(host.error or "startup timeout")
            for count in (0, 1, 4, 4, 1, 0):
                with ExitStack() as stack:
                    for _ in range(count):
                        deadline = time.monotonic() + 2
                        while True:
                            h = connect(
                                host.name, 0xC0000000, 0, None, 3, 0x110000, None
                            )
                            if h != P(-1).value:
                                stack.callback(close, h)
                                break
                            if time.monotonic() > deadline:
                                raise c.WinError(c.get_last_error())
                            time.sleep(0.01)
                    time.sleep(0.5)
                    if len(readers) != count:
                        raise RuntimeError("unexpected connected reader count")
                    active = readers.copy()
                    start = time.perf_counter()
                    cpu = time.process_time()
                    before = counter()
                    time.sleep(5)
                    elapsed = time.perf_counter() - start
                    used = time.process_time() - cpu
                    million = (counter() - before) / 1e6
                    if active != readers:
                        raise RuntimeError("connections changed while sampling")
                    if host.error:
                        raise RuntimeError(host.error)
                    print(
                        f"clients={count} seconds={elapsed:.3f} core_pct={used * 100 / elapsed:.3f} Mcycles_s={million / elapsed:.3f} rss_MiB={resident()}",
                        flush=True,
                    )
        finally:
            host.shutdown()


if __name__ == "__main__":
    main()
