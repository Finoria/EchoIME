"""Cross-process clock trace of the third synthetic key during cold startup."""

import os
import tempfile
from collections import Counter, defaultdict
from contextlib import closing
from hashlib import sha256
from importlib.machinery import ExtensionFileLoader
from itertools import pairwise
from pathlib import Path
from queue import Queue
from statistics import median
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import patch

from lab import solo_phrase_paced as paced
from lab import solo_phrase_staged as staged
from lab.build_solo import DATA
from lab.solo_phrase_background import require
from lab.solo_phrase_cache import build
from lab.solo_phrase_index import encode, version

SEQ = "01012"
STEPS = ("send", "enqueue", "dequeue", "query", "built", "show", "receive")


def trace_service(control, path, digest, mode):
    import echo_dual
    from lab import solo, solo_host

    marks = {}

    def timed(name, fn):
        def measured(*args, **kwargs):
            marks[name] = perf_counter()
            result = fn(*args, **kwargs)
            marks[name + "_end"] = perf_counter()
            return result

        return measured

    def extension(name, fn):
        def measure(loader, *args, **kwargs):
            if loader.name.startswith("onnxruntime."):
                return timed(loader.name + "." + name, fn)(loader, *args, **kwargs)
            return fn(loader, *args, **kwargs)

        return measure

    keys = echo_dual.Keys

    def checked(*args, **kwargs):
        # Original verified_model reaches this constructor only after all hashes.
        marks["verified"] = perf_counter()
        import numpy  # noqa: F401 - preserve model import order
        import onnxruntime as ort

        marks["imports_ready"] = perf_counter()
        with patch.object(
            ort, "InferenceSession", timed("session", ort.InferenceSession)
        ):
            return keys(*args, **kwargs)

    class Events(Queue):
        def put(self, item, *args, **kwargs):
            if item and item[1] == SEQ:
                marks["enqueue"] = perf_counter()
            return super().put(item, *args, **kwargs)

        def get(self, *args, **kwargs):
            item = super().get(*args, **kwargs)
            if item and item[1] == SEQ:
                marks["dequeue"] = perf_counter()
            return item

    class Probe(solo_host.SoloHost):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.events = Events()

        def build_query(self, lex, memory, project, raw, before, **kwargs):
            target = raw == "nbc" and "query" not in marks
            if target:
                marks["query"] = perf_counter()
            q = super().build_query(lex, memory, project, raw, before, **kwargs)
            if target:
                marks["built"] = perf_counter()
            return q

        def show(self, h, seq, stage, label, words, parts=()):
            if seq == SEQ and stage == "D":
                marks["show"] = perf_counter()
            return super().show(h, seq, stage, label, words, parts)

    def send(message):
        control.send(message if len(message) == 2 else (message, marks))

    with (
        patch.object(
            ExtensionFileLoader,
            "create_module",
            extension("create", ExtensionFileLoader.create_module),
        ),
        patch.object(
            ExtensionFileLoader,
            "exec_module",
            extension("exec", ExtensionFileLoader.exec_module),
        ),
        patch.object(solo_host, "SoloHost", Probe),
        patch.object(staged, "import_module", timed("runtime", staged.import_module)),
        patch.object(staged, "load", timed("index", staged.load)),
        patch.object(solo, "verified_model", timed("verify", solo.verified_model)),
        patch.object(echo_dual, "Keys", checked),
    ):
        staged.serve(
            SimpleNamespace(send=send, poll=control.poll, recv=control.recv),
            path,
            digest,
            mode,
        )


def describe(marks):
    origin = marks["send"]
    timeline = {k: round((v - origin) * 1000, 3) for k, v in marks.items()}
    spans = {b: round((marks[b] - marks[a]) * 1000, 3) for a, b in pairwise(STEPS)}
    require(min(spans.values()) >= 0, "nonmonotonic trace")
    return timeline, spans


def sample(path, digest, gap):
    stamps = {}

    class Client(paced.TestClient):
        def send(self, *args, **kwargs):
            seq, at = super().send(*args, **kwargs)
            if seq == SEQ:
                stamps["send"] = at
                stamps["write_done"] = perf_counter()
            return seq, at

        def read_frame(self):
            at, fields = super().read_frame()
            if fields[0] == SEQ and fields[1].startswith("D"):
                stamps["receive"] = at
            return at, fields

    with patch.object(paced, "TestClient", Client):
        results, (detail, marks) = paced.replay(
            path, digest, "staged", gap, service_target=trace_service
        )
    require(detail[0] == SEQ, "unexpected first final")
    timeline, spans = describe({**marks, **stamps})
    return tuple(words for _, words in results), timeline, spans


def main(folder):
    from lab.solo import Solo
    from lab.solo_host import BASE

    require(BASE is None, "expected independent engine")
    with closing(Solo()) as engine:
        raw = encode(build(engine, True), version())
    path = folder / "index.json"
    path.write_bytes(raw)
    digest = sha256(raw).digest()
    reference = None
    timings = defaultdict(list)
    slow = Counter()
    for i in range(6):
        gaps = (55, 60, 65, 70, 75)
        for gap in gaps[i % 5 :] + gaps[: i % 5]:
            with (
                tempfile.TemporaryDirectory() as local,
                patch.dict(os.environ, {"LOCALAPPDATA": local}),
            ):
                words, t, s = sample(path, digest, gap)
            if reference is None:
                reference = words
            require(words == reference and words[0] == words[-1], "changed final order")
            timings[gap].append(t["receive"])
            if t["receive"] > 20:
                slow[max(s, key=s.get)] += 1
            print(i, gap, t["receive"], s, t, flush=True)
    for gap, values in sorted(timings.items()):
        print("summary", gap, "median/max", median(values), max(values))
    print(
        "PASS",
        sum(map(len, timings.values())),
        "dominant segment for replies over 20ms",
        dict(slow),
    )


if __name__ == "__main__":
    with (
        tempfile.TemporaryDirectory() as temp,
        patch.dict(
            os.environ,
            {"LOCALAPPDATA": temp, "ProgramW6432": str(DATA / "empty-program-files")},
        ),
    ):
        main(Path(temp))
