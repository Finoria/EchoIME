"""Compare callback latency and ranks against the frozen foreground run."""

import csv
import time

from background import Background
from cascade import HERE, Dictionary, Memory, query, samples, summary


def replay():
    p = Background()
    lex = Dictionary()
    mem = Memory()

    def submit(ctx, key):
        q = query(lex, mem, "A", key, ctx)
        p.submit_query(key, ctx, q)

    try:
        with (HERE / "comparison.csv").open(encoding="utf-8-sig") as f:
            frozen = [
                x
                for x in csv.DictReader(f)
                if x["model"] == "cascade" and x["dataset"] == "holdout.txt"
            ]
        cases = list(samples(HERE / "holdout.txt"))
        submit("我需要", "ys")
        p.pending.result(5)
        p.poll()
        for delay in (0, 0.035):
            calls = []
            early = []
            final = []
            hits = 0
            for (ctx, word, _, key), ref in zip(cases, frozen, strict=True):
                p.purge().result(5)
                for i in range(1 if delay else len(key), len(key) + 1):
                    start = time.perf_counter()
                    submit(ctx, key[:i])
                    calls.append((time.perf_counter() - start) * 1000)
                    if i < len(key):
                        time.sleep(max(0, delay - calls[-1] / 1000))
                while not p.pending.done() and not p.poll_order():
                    time.sleep(0.00025)
                early.append(1000 * (time.perf_counter() - start))
                p.pending.result(5)
                ranked, parts, status = p.poll()
                final.append(1000 * (time.perf_counter() - start))
                assert (
                    parts[0] == ranked[0] == ref["winner"] and "实时预测" in status
                ), (key, ranked, ref)
                hits += ranked[0] == word
            assert p.disabled is None
            print(
                delay,
                len(calls),
                summary(calls),
                summary(early),
                summary(final),
                hits,
                flush=True,
            )
        for key in ["changl", "cl", "bj"]:
            submit("把这个变量设为" if key != "bj" else "他的手指扣住了", key)
            p.pending.result(5)
            ranked = p.poll()[0]
            print(key, ranked[:6])
            if key == "changl":
                assert "常量" in ranked
        for ctx, key, word in [
            ("这朵花真", "da", "大"),
            ("给我", "fa", "发"),
            ("你说的", "ma", "吗"),
            ("他是我的", "ba", "爸"),
            ("我喜欢喝", "cha", "茶"),
            ("你说得", "dui", "对"),
            ("这件事是他", "de", "的"),
            ("我正在", "kan", "看"),
            ("他在", "na", "哪"),
            ("这本书真", "hao", "好"),
        ]:
            submit(ctx, key)
            p.pending.result(5)
            ranked = p.poll()[0]
            assert word in ranked[:6], (word, ranked)
            print(
                key, word, ranked[:3], ranked.index(word) + 1 if word in ranked else 0
            )
    finally:
        p.close()
        lex.close()
        mem.close()


if __name__ == "__main__":
    replay()
