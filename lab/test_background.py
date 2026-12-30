"""Run without installing numpy or ORT. Only the read-only base lexicon is used."""

import unittest
from threading import Event, get_ident

from background import Background

from pipeline import Query


class Writer:
    def __init__(self):
        self.contexts = []

    def score(self, ctx, words):
        self.contexts.append(ctx)
        return dict.fromkeys(words, -2)

    def predict(self, ctx, word):
        return "", []

    def close(self):
        pass


class Blocking(Writer):
    def __init__(self):
        super().__init__()
        self.started = Event()
        self.release = Event()

    def score(self, ctx, words):
        self.thread = get_ident()
        self.started.set()
        if not self.release.wait(5):
            raise TimeoutError
        return super().score(ctx, words)


class Tests(unittest.TestCase):
    def setUp(self):
        self.fast = Blocking()
        self.writer = Writer()
        self.p = Background(lambda: self.fast, factory=lambda: self.writer)
        self.addCleanup(self.p.close)
        self.addCleanup(self.fast.release.set)
        self.q = Query("ys", "ys", ["意思", "颜色"], {}, {})

    def block(self):
        self.p.submit_query("ys", "旧内容", self.q)
        self.assertTrue(self.fast.started.wait(3))
        self.assertNotEqual(self.fast.thread, get_ident())

    def test_purge(self):
        self.block()
        done = self.p.purge()
        self.fast.release.set()
        done.result(3)
        self.assertIsNone(self.p.poll())
        self.assertIsNone(self.p.poll_order())
        self.assertFalse(self.p.cache.rows)
        self.assertFalse(self.p.expansion.extra.cache_info().currsize)
        self.assertFalse(self.writer.contexts)

    def test_replace(self):
        self.block()
        self.p.submit_query("ys", "中间", self.q)
        self.p.submit_query("ys", "最新", self.q, after="后文")
        self.fast.release.set()
        self.p.pending.result(4)
        self.assertEqual(set(self.writer.contexts), {"最新"})
        ranked, parts, status = self.p.poll()
        self.assertEqual(parts, (ranked[0],))
        self.assertEqual(status, "光标前后文排序")
        self.assertIsNone(self.p.poll())

    def test_loading_does_not_block_ranking(self):
        started = Event()
        release = Event()
        self.addCleanup(release.set)

        def slow():
            started.set()
            release.wait(5)
            return self.fast

        self.p.fast_factory = slow
        self.p.enable_async_load()
        self.p.submit_query("ys", "我需要", self.q, after="后文")
        self.assertTrue(started.wait(2))
        self.p.pending.result(2)
        self.assertEqual(set(self.p.poll()[0]), set(self.q.words))
        release.set()
        self.p.loading.result(2)
        self.fast.release.set()
        self.p.submit_query("ys", "我需要", self.q, after="后文")
        self.p.pending.result(4)
        self.assertIs(self.p.fast, self.fast)

    def test_missing(self):
        def missing():
            raise ModuleNotFoundError("onnxruntime")

        self.p.fast_factory = missing
        for ctx in ["甲", "乙"]:
            self.p.submit_query("ys", ctx, self.q, after="后文")
            self.p.pending.result(3)
            self.assertEqual(set(self.p.poll()[0]), set(self.q.words))
        self.assertEqual(self.p.disabled, "ModuleNotFoundError")

    def test_reserved(self):
        self.q.words.append("殷珊")
        self.q.weights["殷珊"] = 12
        self.block()
        self.q.words.clear()
        self.q.weights.clear()
        self.fast.release.set()
        self.p.pending.result(3)
        self.assertEqual(self.p.poll()[0][0], "殷珊")


if __name__ == "__main__":
    unittest.main()
