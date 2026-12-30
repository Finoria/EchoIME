"""Lab only. Run each configuration in its own process, through Echo's worker."""

import json
import subprocess
import sys
import time
from statistics import median

from run import ROOT, Dictionary, load, pool, resident

from predict import Predictor


class Pair:
    def __init__(self, mode):
        self.mode = mode
        self.writer = load("cassotis")
        self.fast = None
        self.fallbacks = 0
        if mode == "dual":
            try:
                self.fast = load("8m")
            except Exception as exc:  # noqa: BLE001 - optional ORT has multiple native exception types
                print("8M disabled:", type(exc).__name__, file=sys.stderr)
                self.fallbacks += 1

    def score(self, ctx, words):
        if self.fast is not None:
            try:
                return self.fast.score(ctx, words)
            except Exception as exc:  # noqa: BLE001 - optional ORT has multiple native exception types
                print("8M disabled:", type(exc).__name__, file=sys.stderr)
                self.fast = None
                self.fallbacks += 1
        return self.writer.score(ctx, words)

    def predict(self, ctx, word):
        return self.writer.predict(ctx, word)

    def close(self):
        self.fast = None
        self.writer.close()


def summary(times):
    return [
        round(median(times), 2),
        round(sorted(times)[int(0.95 * (len(times) - 1) + 0.999)], 2),
    ]


def measure(mode):
    cases = pool()
    lex = Dictionary()
    p = Predictor(lambda: Pair(mode))
    clock = time.perf_counter

    def finish(t):
        while not p.pending.done() and not p.poll_order():
            time.sleep(0.00025)
        early = 1000 * (clock() - t)
        p.pending.result(timeout=4)
        row = p.poll()
        assert row and row[1] and "实时预测" in row[2], row
        return early, 1000 * (clock() - t), row[0], row[1]

    try:
        t = clock()
        p.submit("我有", ["问题", "文体"], {})
        startup = finish(t)[1]
        out = {"mode": mode, "first_full_ms": round(startup, 1), "groups": []}
        for delay in (0, 0.035, 0.09):
            one = []
            two = []
            hits = 0
            responses = []
            firsts = []
            rows = []
            for domain, ctx, gold, form, py, words in cases:
                if delay and form != "full":
                    continue
                frames = (
                    [
                        list(dict.fromkeys(lex.lookup(py[:i])))[:18]
                        for i in range(1, len(py) + 1)
                    ]
                    if delay
                    else [words]
                )
                rows.append((ctx, gold, frames))
            cpu = time.process_time()
            for ctx, gold, frames in rows:
                p.purge()
                for i, words in enumerate(frames):
                    if not words:
                        continue
                    t = clock()
                    p.submit(ctx, words, {})
                    if i + 1 < len(frames):
                        time.sleep(max(0, delay - (clock() - t)))
                a, b, order, parts = finish(t)
                assert parts[0] == order[0] and set(order) == set(frames[-1])
                one.append(a)
                two.append(b)
                hits += order[0] == gold
                responses.append(parts)
                firsts.append(order[0])
            record = {
                "interval": round(delay * 1000),
                "n": len(one),
                "cpu": round(time.process_time() - cpu, 2),
                "rank_ms": summary(one),
                "final_ms": summary(two),
                "hits": hits,
                "offered": sum(len(v) > 1 for v in responses),
                "rss": resident(),
                "fallbacks": p.model.fallbacks,
            }
            print(record, file=sys.stderr, flush=True)
            out["groups"].append(dict(record, parts=responses, first=firsts))
        return out
    finally:
        p.close()
        lex.close()


if __name__ == "__main__":
    if len(sys.argv) > 1:
        print(json.dumps(measure(sys.argv[1])))
    else:
        both = [
            json.loads(
                subprocess.check_output([sys.executable, "-X", "utf8", __file__, mode])
            )
            for mode in ("single", "dual")
        ]
        for a, b in zip(*(r["groups"] for r in both)):
            pairs = [(x, y) for x, y in zip(a["parts"], b["parts"]) if x[0] == y[0]]
            print(
                a["interval"],
                "same top",
                len(pairs),
                "same segments",
                sum(x == y for x, y in pairs),
            )
        (ROOT / "dual.json").write_text(
            json.dumps(both, ensure_ascii=False), encoding="utf8"
        )
