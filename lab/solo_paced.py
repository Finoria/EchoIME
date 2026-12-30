"""Synthetic first-use keys on a clock independent of the Solo service."""

import multiprocessing as mp
import os
import tempfile
import time
from contextlib import closing
from statistics import median
from types import SimpleNamespace
from unittest.mock import patch

from lab.build_solo import DATA
from lab.solo_wake_bench import TestClient

# Fixed intended phrases, not a usage distribution.
CASES = {
    "wojt": "我今天",
    "nijt": "你今天",
    "wjt": "我今天",
    "womt": "我明天",
    "nimt": "你明天",
    "wozt": "我昨天",
    "woxz": "我现在",
    "woms": "我们是",
    "nims": "你没事",
    "wozd": "我知道",
    "nizd": "你知道",
    "wobzd": "我不知道",
    "wojx": "我就想",
    "nizn": "你在哪",
    "woxy": "我需要",
    "woxq": "我想去",
    "nihao": "你好",
    "xiexie": "谢谢",
    "shurf": "输入法",
    "jint": "今天",
}


def serve(control, table=None):
    from lab.solo_host import BASE, SoloHost
    from lab.solo_trial import configure

    if BASE is not None:
        raise RuntimeError("expected independent engine")
    if table is not None:
        from lab.solo_preorder import promote

        class Trial(SoloHost):
            def provisional_order(self, raw, before, after, words, weights):
                order = super().provisional_order(raw, before, after, words, weights)
                return promote(
                    table,
                    raw,
                    order,
                    before=before,
                    after=after,
                    weights=weights,
                    enabled=self.ai
                    and not self.policy.private
                    and not self.technical
                    and self.engine.model is None,
                )

        host = Trial(":memory:")
    else:
        host = SoloHost(":memory:")
    configure(host, (), False, False, False, False)
    host.start()
    try:
        if not host.ready.wait(10) or host.error or host.engine.model is not None:
            raise RuntimeError(host.error or "unexpected startup")
        control.send((host.name, host.policy.version))
        if (
            not control.poll(30)
            or control.recv() != "stop"
            or host.engine.model is None
        ):
            raise RuntimeError("missing stop or model")
    finally:
        host.shutdown()
    if host.worker.is_alive() or host.error:
        raise RuntimeError(host.error or "unclean shutdown")


def collect(client, key, gap, base):
    # Do not wait for a prefix response. Only the final key is timed for
    # replies, so the earlier packets can be drained immediately after it.
    sent = {}
    start = time.perf_counter()
    for i in range(len(key)):
        time.sleep(max(0, start + i * gap / 1000 - time.perf_counter()))
        seq, at = client.send(base + i, key[: i + 1])
        sent[seq] = at
    drift = (at - next(iter(sent.values()))) * 1000 - (len(key) - 1) * gap
    frames = []
    while True:
        now, fields = client.read_frame()
        if len(fields) != 5 or fields[0] not in sent:
            raise RuntimeError("unexpected reply")
        if fields[0] != seq:
            continue
        stage = fields[1][0]
        frames.append(((now - at) * 1000, stage, fields[3].split("\t")))
        if stage == "F":
            break
    return describe(frames, drift, CASES[key])


def describe(frames, drift, target):
    # These are the latest received lists, not a claim about paint timing.
    if (
        not frames
        or frames[0][1] != "D"
        or frames[-1][1] != "F"
        or not all(words and words[0] for _, _, words in frames)
    ):
        raise RuntimeError("incomplete response")
    ranked = next(ms for ms, stage, _ in frames if stage in ("R", "F"))
    at100 = next((words for ms, _, words in reversed(frames) if ms <= 100), None)

    def position(words):
        return words.index(target) + 1 if words and target in words else None

    return {
        "drift": round(drift, 2),
        "first": round(frames[0][0], 2),
        "rank": round(ranked, 2),
        "provisional": frames[0][2][0],
        "at100": at100[0] if at100 else None,
        "final": frames[-1][2][0],
        "slot100": position(at100),
        "slotFinal": position(frames[-1][2]),
    }


def replay(key, gap, table=None):
    parent, child = mp.Pipe()
    with parent, child:
        service = mp.Process(target=serve, args=(child, table), daemon=True)
        service.start()
        try:
            child.close()
            if not parent.poll(15):
                raise RuntimeError("startup timeout")
            name, version = parent.recv()
            endpoint = SimpleNamespace(
                name=name, policy=SimpleNamespace(version=version), error=None
            )
            with closing(TestClient(endpoint)) as client:
                cold = collect(client, key, gap, 1)
                warm = collect(client, key, gap, 101)
            parent.send("stop")
            service.join(8)
            if service.exitcode != 0:
                raise RuntimeError("service shutdown")
            return cold, warm
        finally:
            if service.is_alive():
                service.terminate()
                service.join(5)


def main(table=None):
    for gap in (35, 65):
        rows = []
        for key, target in CASES.items():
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
                pair = replay(key, gap, table)
            print(gap, key, target, *pair, flush=True)
            rows.append((target, pair))
        for i, name in enumerate(("cold", "warm")):
            results = [pair[i] for _, pair in rows]
            timing = {
                k: round(median(r[k] for r in results), 2)
                for k in ("drift", "first", "rank")
            }
            hits = {
                k: sum(pair[i][k] == target for target, pair in rows)
                for k in ("provisional", "at100", "final")
            }
            for field in ("slot100", "slotFinal"):
                hits[field] = sum(
                    r[field] is not None and r[field] <= 6 for r in results
                )
            risk = [
                key
                for key, (target, pair) in zip(CASES, rows, strict=True)
                if pair[i]["at100"] and pair[i]["at100"] != target == pair[i]["final"]
            ]
            print(
                "summary",
                gap,
                name,
                timing,
                hits,
                "risk",
                risk,
                "max_abs_drift",
                max(abs(r["drift"]) for r in results),
                "unavailable",
                sum(r["at100"] is None for r in results),
                flush=True,
            )


if __name__ == "__main__":
    main()
