"""Cold Solo ranking with synthetic input. One fresh interpreter per sample."""

import importlib
import json
import os
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path
from statistics import median
from threading import Event
from unittest.mock import patch

from lab.build_solo import DATA


def measure(warm, delay, *, compare=False):
    import echo_dual
    from bench import resident
    from lab import solo
    from lab.solo_host import BASE, SoloHost
    from lab.solo_trial import configure
    from lab.solo_wake_bench import TestClient

    if BASE is not None:
        raise RuntimeError("requires independent engine")
    marks = {}

    def timed(name, fn):
        def call(*args, **kwargs):
            start = time.perf_counter()
            result = fn(*args, **kwargs)
            marks[name] = round((time.perf_counter() - start) * 1000, 2)
            return result

        return call

    keys = echo_dual.Keys

    def profile_keys(*args, **kwargs):
        # verified_model calls Keys only after all three local hashes match.
        if "numpy" in sys.modules or "onnxruntime" in sys.modules:
            raise RuntimeError("expected a fresh model process")
        timed("numpy", importlib.import_module)("numpy")
        ort = timed("ort", importlib.import_module)("onnxruntime")
        with patch.object(
            ort, "InferenceSession", timed("session", ort.InferenceSession)
        ):
            return keys(*args, **kwargs)

    class Probe(SoloHost):
        def open_predictor(self):
            engine = super().open_predictor()
            engine.factory = timed("init", engine.factory)
            return engine

    host = Probe(":memory:")
    configure(host, (), False, False, False, False)
    if warm:
        host.load_mode = "启动预热"
    with (
        patch.object(solo, "verified_model", timed("model", solo.verified_model)),
        patch.object(echo_dual, "Keys", timed("keys", profile_keys)),
    ):
        host.start()
        try:
            if not host.ready.wait(10) or host.error:
                raise RuntimeError(host.error or "startup timeout")
            with closing(TestClient(host)) as client:
                time.sleep(delay)
                marks["rss"] = resident()
                frames = []
                _, _, words = client.receive(*client.send(1, "wojt"), frames=frames)
                if (
                    not frames
                    or frames[0][0] != "D"
                    or frames[0][2] != "我今天"
                    or words.split("\t")[0] != "我今天"
                ):
                    raise RuntimeError(frames)
                marks["first"] = frames[0][1]
                marks["top"] = frames[0][2]
                marks["ranked"] = next(ms for stage, ms, _ in frames if stage in "RF")
                marks["final"] = frames[-1][1]
                marks["repeat"] = round(client.exchange(2, "wojt")[1], 2)
                marks["loaded"] = resident()
                marks["verify"] = round(marks["model"] - marks["keys"], 2)
                if compare:
                    marks["outputs"] = [words]
                    for i, py in enumerate(
                        (
                            "nihao",
                            "shi",
                            "wjt",
                            "wozt",
                            "nijt",
                            "wojintian",
                            "shurufa",
                            "woxiangquchaoshi",
                        ),
                        3,
                    ):
                        marks["outputs"].append(client.exchange(i, py)[2])
        finally:
            host.shutdown()
    if host.error or host.worker.is_alive():
        raise RuntimeError(host.error or "shutdown")
    return marks


def replay(native):
    from lab.solo_host import BASE, SoloHost
    from lab.solo_trial import configure

    if BASE is not None:
        raise RuntimeError("requires independent engine")
    host = SoloHost(":memory:")
    configure(host, (), False, False, False, False)
    gate = Event()
    host.start()
    try:
        if not host.ready.wait(10) or host.error:
            raise RuntimeError(host.error or "startup timeout")
        blocked = host.engine.pool.submit(gate.wait, 45)
        for arch in ("x64", "x86"):
            exe = native / arch / "Smoke.exe"
            env = {k: v for k, v in os.environ.items() if not k.startswith("ECHO_")}
            print(arch, flush=True)
            result = subprocess.run(
                [exe],
                check=False,
                env=dict(env, ECHO_COLD_REPLAY="1"),
                cwd=exe.parent,
                capture_output=True,
                encoding="utf8",
                timeout=18,
            )
            print(result.stdout, result.stderr, flush=True)
            if (
                result.returncode
                or "PASS provisional" not in result.stdout
                or blocked.done()
                or host.engine.model is not None
            ):
                raise RuntimeError("provisional input test failed")
    finally:
        gate.set()
        host.shutdown()
    if host.error or host.worker.is_alive():
        raise RuntimeError(host.error or "shutdown")


def compare(threads):
    conditions = (
        ("default", "single") if threads else ((0, 0), (1, 0), (1, 1.5), (0, 1.5))
    )
    groups = {key: [] for key in conditions}
    expected = None
    for cycle in range(12 if threads else 3):
        for key in reversed(conditions) if cycle % 2 else conditions:
            env = os.environ.copy()
            if threads:
                env.pop("OPENBLAS_NUM_THREADS", None)
                if key == "single":
                    env["OPENBLAS_NUM_THREADS"] = "1"
                args = ["--sample", key]
            else:
                args = list(map(str, key))
            raw = subprocess.check_output(
                [
                    sys.executable,
                    "-E",
                    "-s",
                    "-B",
                    "-X",
                    "utf8",
                    "-m",
                    "lab.solo_cold",
                    *args,
                ],
                timeout=30,
                env=env,
            )
            row = json.loads(raw)
            if threads:
                outputs = row.pop("outputs")
                if expected is None:
                    expected = outputs
                if outputs != expected:
                    raise RuntimeError("different final lists")
            print(key, row, flush=True)
            groups[key].append(row)
    for key, values in groups.items():
        print(
            "median",
            key,
            {
                k: round(median(row[k] for row in values), 2)
                for k in values[0]
                if k != "top"
            },
        )
    if not threads:
        return
    for field in ("numpy", "ranked", "first", "loaded"):
        wins = sum(
            b[field] < a[field]
            for a, b in zip(groups["default"], groups["single"], strict=True)
        )
        print(field, "single lower", wins, "of", len(groups["single"]))
    print("PASS identical final lists", len(expected))


def main():
    if len(sys.argv) == 3:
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
            if sys.argv[1] == "--native":
                replay(Path(sys.argv[2]).resolve())
                return
            if sys.argv[1] == "--sample":
                single = sys.argv[2] == "single"
                if os.getenv("OPENBLAS_NUM_THREADS") != ("1" if single else None):
                    raise RuntimeError("unexpected BLAS configuration")
                print(json.dumps(measure(False, 0, compare=True)))
                return
            print(json.dumps(measure(bool(int(sys.argv[1])), float(sys.argv[2]))))
        return
    if sys.argv[1:] == ["--threads"]:
        compare(True)
        return
    if len(sys.argv) != 1:
        raise SystemExit(
            "usage: python -m lab.solo_cold [--native DIRECTORY | --threads]"
        )
    compare(False)


if __name__ == "__main__":
    main()
