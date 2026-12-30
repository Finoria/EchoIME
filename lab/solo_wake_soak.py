"""Exercise isolated event-driven input with synthetic clients only."""

import argparse
import os
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch

from lab.build_solo import DATA


def soak(host):
    from statistics import quantiles

    from lab.solo_wake_bench import TestClient

    keys = ("wojt", "shu", "shi", "nihao")
    prefixes = dict(zip(keys, ("其实", "请看这本", "现在", "大家都说"), strict=True))
    clients = {}
    timings = []
    try:
        expected = {}
        for i, key in enumerate(keys):
            client = clients[i] = TestClient(host, f"test{i}.exe")
            _, _, words = client.receive(*client.send(i + 1, key, prefixes[key]))
            expected[key] = client.label, words
        if len({label for label, _ in expected.values()}) != 4:
            raise RuntimeError("indistinguishable fixtures")
        for i in range(256):
            if i % 16 == 0:
                slot = i // 16 % 4
                clients.pop(slot).close()
                clients[slot] = TestClient(host, f"test{slot}.exe")
            pending = []
            for j in range(4):
                client = clients[j]
                key = keys[(i + j) % 4]
                request = client.send(i + 100, key, prefixes[key])
                label, words = expected[key]
                if i % 2:
                    pending.append((client, request, label))
                else:
                    _, ms, actual = client.receive(*request, label)
                    if actual != words:
                        raise RuntimeError(f"candidate drift {i} {key}")
                    timings.append(ms)
            # Every pipe reuses the same sequence number. A preempted request
            # can end on the dictionary list, but must keep its own label.
            for client, request, label in reversed(pending):
                client.receive(*request, label)
        print(
            "PASS 512 sequential, 512 overlapping, 16 reconnects, sequential final p95 ms",
            round(quantiles(timings, n=100)[94], 2),
        )
    finally:
        for client in clients.values():
            client.close()


def run(root, args):
    if args.dual:
        from broker import Host

        host = Host(Path(root) / "test.db")
        host.policy.update(False, [], True)
    else:
        from lab.solo_host import BASE, SoloHost
        from lab.solo_trial import configure

        if BASE is not None:
            raise RuntimeError("requires independent engine")
        host = SoloHost(":memory:")
        configure(host, (), False, False, False, False)
    from lab.solo_wake import Wake

    host.transport = Wake()
    host.start()
    try:
        if not host.ready.wait(15) or host.error:
            raise RuntimeError(host.error or "startup timeout")
        host.set_context(True)
        if args.dual:
            from contextlib import closing

            from lab.solo_wake_bench import TestClient

            with closing(TestClient(host)) as client:
                for i in range(60):
                    client.receive(*client.send(800 + i, "shu", "我在看一本"))
                    if host.engine.fast is not None or host.engine.disabled:
                        break
                if host.engine.fast is None:
                    raise RuntimeError(("dual warmup failed", host.engine.disabled))
        if args.native:
            for arch in ("x64", "x86"):
                exe = (
                    args.native.resolve()
                    / arch
                    / ("ContextSmoke.exe" if args.dual else "Smoke.exe")
                )
                env = {k: v for k, v in os.environ.items() if not k.startswith("ECHO_")}
                print(arch, flush=True)
                subprocess.run(
                    [exe],
                    cwd=exe.parent,
                    env=dict(env, ECHO_WAKE_REPLAY="1"),
                    timeout=35,
                    check=True,
                )
        else:
            soak(host)
        if host.error:
            raise RuntimeError(host.error)
        if args.dual and (host.engine.disabled is not None or host.engine.fast is None):
            raise RuntimeError("dual model unavailable")
    finally:
        host.shutdown()
    if (
        host.worker.is_alive()
        or host.transport.listener.is_alive()
        or host.transport.clients
    ):
        raise RuntimeError("incomplete shutdown")
    print("PASS shutdown", "dual" if args.dual else "solo")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dual", action="store_true")
    parser.add_argument("--native", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as root:
        env = {"LOCALAPPDATA": root}
        if not args.dual:
            env["ProgramW6432"] = str(DATA / "empty-program-files")
        with patch.dict(os.environ, env):
            run(root, args)


if __name__ == "__main__":
    main()
