"""Isolated preselection followed by Echo's actual prediction worker."""

import csv
import time

from compare import HERE, Dictionary, Expansion, load, samples
from dual import summary

from echo_dual import select
from memory import Memory
from pipeline import query
from predict import Predictor


def main():
    lex = Dictionary()
    exp = Expansion(lex)
    fast = load("8m")
    mem = Memory()
    p = Predictor()

    def submit(key, ctx, project="A", after=""):
        q = query(lex, mem, project, key, ctx)
        words, weights = select(exp, fast, key, ctx, q)
        p.submit(ctx, words, weights, tails=q.tails, after=after)
        return words

    def finish():
        p.pending.result(timeout=5)
        ranked, parts, status = p.poll()
        assert parts[0] == ranked[0] and "不可用" not in status
        return ranked, parts, status

    try:
        # Check exact agreement with the standalone cascade.
        with (HERE / "comparison.csv").open(encoding="utf-8-sig") as f:
            expected = [
                r
                for r in csv.DictReader(f)
                if r["dataset"] == "holdout.txt" and r["model"] == "cascade"
            ]
        cases = list(samples(HERE / "holdout.txt"))
        submit("cs", "请先执行")
        finish()
        for delay in [0, 0.035]:
            first = []
            final = []
            for (ctx, gold, form, key), row in zip(cases, expected, strict=True):
                p.purge()
                if delay:
                    for i in range(1, len(key)):
                        t = time.perf_counter()
                        submit(key[:i], ctx)
                        time.sleep(max(0, delay - (time.perf_counter() - t)))
                t = time.perf_counter()
                submit(key, ctx)
                while not p.pending.done() and not p.poll_order():
                    time.sleep(0.00025)
                first.append((time.perf_counter() - t) * 1000)
                ranked, parts, status = finish()
                final.append((time.perf_counter() - t) * 1000)
                assert "实时预测" in status and ranked[0] == row["winner"], (
                    key,
                    ranked[0],
                    row,
                )
            print(
                "interval",
                delay,
                "cases",
                len(first),
                "early",
                summary(first),
                "final",
                summary(final),
                flush=True,
            )

        for full, name, keys in [
            ("linxiyao", "林熙遥", ["linxiyao", "lxy", "linxy"]),
            ("guxinglan", "顾星澜", ["guxinglan", "gxl", "guxlan"]),
        ]:
            for _ in range(3):
                mem.learn("A", full, name)
            for key in keys:
                ctx = "这位同学叫"
                assert name in submit(key, ctx)
                assert finish()[0][0] == name
                assert name not in submit(key, ctx, "B")
                finish()
        for key in ("ys", "yaos", "sh", "fa", "xi'a"):
            words = submit(key, "我拿起了", after="打开门")
            ranked, parts, status = finish()
            assert (
                set(words) == set(ranked)
                and parts == (ranked[0],)
                and status == "光标前后文排序"
            )
        q = query(lex, mem, "A", "ys", "")
        assert select(exp, None, "ys", "", q) == (q.words, q.weights)

        class Failure:
            def score(self, *args):
                raise RuntimeError("synthetic failure")

        assert len(exp.extra("ys")) > 18
        assert select(exp, Failure(), "ys", "我拿起了", q) == (q.words, q.weights)
        print("PASS memory, isolation, right context, empty context, fast failure")
    finally:
        p.close()
        mem.close()
        fast.close()
        lex.close()


if __name__ == "__main__":
    main()
