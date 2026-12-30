"""Cross-process experiment with a compact dictionary-only selection index."""

import json
import os
import sys
import tempfile
from collections import Counter
from contextlib import closing
from hashlib import sha256
from multiprocessing import get_context
from pathlib import Path
from time import perf_counter_ns
from unittest.mock import patch

from lab.build_solo import DATA
from lab.solo_phrase_cache import build, suggest
from lab.solo_phrase_pool import cases

LIMIT = 2 * 1024 * 1024
SLOTS = "0123456789abcdefghijklmnopqrstuvwxyz"


def version():
    import onnxruntime

    manifest = Path(__file__).with_name("SHA256SUMS").read_bytes()
    return [
        "solo-fourth-v1-bounded-fill16",
        sha256(manifest).hexdigest(),
        onnxruntime.__version__,
    ]


def pack(wide, batch):
    if not 1 <= len(batch) <= (36 if wide else 4) or any(len(w) != 3 for w in batch):
        raise ValueError("expected bounded three-character phrases")
    return ("W" if wide else "N") + "".join(batch)


def encode(table, revision):
    rows = []
    for (wide, batch), words in table.items():
        key = pack(wide, batch)
        indexes = "".join(SLOTS[batch.index(word)] for word in words)
        rows.append((key, indexes))
    return json.dumps(
        [revision, sorted(rows)], ensure_ascii=False, separators=(",", ":")
    ).encode()


class Index:
    def __init__(self, rows):
        self.rows = rows

    def get(self, slot, default=None):
        wide, batch = slot
        try:
            key = pack(wide, batch)
        except ValueError:
            return default
        positions = self.rows.get(key)
        if positions is None:
            return default
        return tuple(batch[SLOTS.index(p)] for p in positions)


def load(path, digest, revision):
    """Require an independently supplied digest. Reject the entire index on error."""
    try:
        with path.open("rb") as stream:
            raw = stream.read(LIMIT + 1)
        if len(raw) > LIMIT or sha256(raw).digest() != digest:
            return None
        stored, rows = json.loads(raw.decode("utf8"))
        if (
            stored != revision
            or not isinstance(rows, list)
            or not 0 < len(rows) <= 8192
        ):
            return None
        table = {}
        for row in rows:
            if not isinstance(row, list) or len(row) != 2:
                return None
            key, positions = row
            if (
                not isinstance(key, str)
                or not isinstance(positions, str)
                or not key
                or key[0] not in "NW"
            ):
                return None
            n, rem = divmod(len(key) - 1, 3)
            if rem or not 1 <= n <= (36 if key[0] == "W" else 4) or key in table:
                return None
            if (
                len(positions) > 4
                or len(set(positions)) != len(positions)
                or any(p not in SLOTS[:n] for p in positions)
            ):
                return None
            table[key] = positions
        return Index(table)
    except (ValueError, TypeError, OSError, RecursionError):
        return None


def replay(path, digest):
    from lab.solo import Solo
    from lab.solo_typo import prepare
    from pipeline import query

    revision = version()
    t = perf_counter_ns()
    index = load(path, digest, revision)
    first = perf_counter_ns() - t
    if index is None:
        raise RuntimeError("index rejected")
    sizes = {id(v): sys.getsizeof(v) for row in index.rows.items() for v in row}
    print(
        "entries",
        len(index.rows),
        "bytes",
        path.stat().st_size,
        "object estimate",
        sys.getsizeof(index.rows) + sum(sizes.values()),
        "first load ms",
        round(first / 1e6, 3),
    )
    damaged = path.with_suffix(".broken")
    damaged.write_bytes(path.read_bytes()[:-1])
    invalid = [
        load(path, digest, ["old"]),
        load(damaged, digest, revision),
        load(path.with_suffix(".missing"), digest, revision),
    ]
    if any(t is not None for t in invalid):
        raise RuntimeError("invalid table accepted")
    stats = Counter()
    times = []
    checked = 0
    with closing(Solo()) as engine:
        for key in sorted(cases(engine)):
            q = prepare(
                engine.lex, key, query(engine.lex, engine.mem, "实验", key, ""), ""
            )
            old = engine.rank_candidates(key, "", "", q=q)[0][:18]
            start = perf_counter_ns()
            result = suggest(engine, key, q, old, index, stats)
            times.append(perf_counter_ns() - start)
            direct = suggest(engine, key, q, old, None, Counter())
            if result != direct:
                raise RuntimeError("cross-process mismatch")
            if checked < 10 and len(result[1]) > 18:
                for fallback in invalid:
                    if suggest(engine, key, q, old, fallback, Counter()) != direct:
                        raise RuntimeError("fallback mismatch")
                checked += 1
    if checked != 10:
        raise RuntimeError("insufficient fallback probes")
    times.sort()
    print(
        "verified",
        len(times),
        dict(stats),
        "us p50/p95/p99/max",
        *[
            round(times[int((len(times) - 1) * p)] / 1000, 1)
            for p in (0.5, 0.95, 0.99, 1)
        ],
        "fallback probes",
        checked * len(invalid),
        flush=True,
    )


def experiment(folder):
    from lab.solo import Solo
    from lab.solo_host import BASE

    if BASE is not None:
        raise RuntimeError("independent model required")
    path = folder / "phrases.json"
    with closing(Solo()) as engine:
        raw = encode(build(engine, True), version())
    path.write_bytes(raw)
    worker = get_context("spawn").Process(
        target=replay, args=(path, sha256(raw).digest())
    )
    worker.start()
    worker.join(90)
    if worker.is_alive():
        worker.terminate()
        worker.join()
        raise TimeoutError("isolated replay timed out")
    if worker.exitcode:
        raise RuntimeError("isolated replay failed")
    print("PASS cross-process phrase index")


if __name__ == "__main__":
    with (
        tempfile.TemporaryDirectory() as temp,
        patch.dict(
            os.environ,
            {"LOCALAPPDATA": temp, "ProgramW6432": str(DATA / "empty-program-files")},
        ),
    ):
        experiment(Path(temp))
