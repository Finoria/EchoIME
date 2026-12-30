"""Synthetic repeated and continuous typing. No user DB or system input events."""

from statistics import median
from time import perf_counter, process_time, sleep

from bench import resident
from cassotis import Dictionary, Model
from predict import Predictor


class Meter(Model):
    calls = 0

    def predict(self, *args):
        self.calls += 1
        return super().predict(*args)


def main():
    lex = Dictionary()
    p = Predictor(Meter)
    try:
        samples = [
            ("今天晚上", "woxiangchifan"),
            ("请大家按顺序", "yiyi"),
            ("我觉得这个角色的", "dongzuo"),
            ("我们明天", "zaishang"),
        ]
        inputs = [
            (ctx, [lex.lookup(py[:i])[:24] for i in range(1, len(py) + 1)])
            for ctx, py in samples
        ]
        p.submit("测试", ["你", "好"], {})
        p.pending.result()
        p.poll()
        for interval in [0.035, 0.09]:
            cpu = process_time()
            calls = p.model.calls
            final = []
            first = []
            hot = []
            for ctx, rows in inputs * 2:
                p.cache.clear()
                for i, words in enumerate(rows):
                    if not words:
                        continue
                    t = perf_counter()
                    p.submit(ctx, words, {})
                    if i + 1 < len(rows):
                        sleep(max(0, interval - (perf_counter() - t)))
                while not p.pending.done() and not p.poll_order():
                    sleep(0.0005)
                first.append(1000 * (perf_counter() - t))
                p.pending.result()
                final.append(1000 * (perf_counter() - t))
                result = p.poll()
                assert result
                t = perf_counter()
                p.submit(ctx, words, {})
                p.pending.result()
                hot.append(1000 * (perf_counter() - t))
                assert p.poll()[:2] == result[:2]
                sleep(0.14)
            print(
                "interval ms",
                round(interval * 1000),
                "rank median ms",
                round(median(first), 2),
                "generations",
                p.model.calls - calls,
                "cpu seconds",
                round(process_time() - cpu, 2),
                "last key median ms",
                round(median(final), 2),
                "repeat ms",
                round(median(hot), 2),
                "MiB",
                resident(),
                flush=True,
            )
    finally:
        p.close()
        lex.close()


if __name__ == "__main__":
    main()
