import runpy
import time
import tkinter as tk
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch

from completion import Preferences, boundaries, segment
from feedback import Pace
from predict import Predictor, ShortCache, rank


class Fake:
    def __init__(self):
        self.calls = 0
        self.scored = 0
        self.started = Event()
        self.release = Event()

    def score(self, before, words):
        self.scored += 1
        return {w: (-0.1 if w == "一一" else -5.0) for w in words}

    def predict(self, before, word):
        self.calls += 1
        self.started.set()
        self.release.wait(3)
        if before == "失败":
            raise RuntimeError("续写超时")
        return "回答问题", [-2, -0.1, -3, -0.1]

    def close(self):
        pass


class TextTests(unittest.TestCase):
    def test_known_words(self):
        known = {"不错": 910, "怎样": 900, "怎样的": 810}
        self.assertEqual(boundaries("是不错啊", known), (1, 3, 4))
        self.assertEqual(
            segment("真", "是不错啊", [-1, -2, -0.1, -1], known), ("真", "是不错啊")
        )
        self.assertEqual(
            segment("关系", "是怎样的呢", [-2, -2, -0.1, -0.5, -1], known),
            ("关系", "是怎样的呢"),
        )
        self.assertEqual(
            segment(
                "一一", "回答问题", [-2, -0.1, -3, -0.1], {"回答": 800, "问题": 920}
            ),
            ("一一", "回答", "问题"),
        )

    def test_uncertain_and_repeats(self):
        self.assertEqual(segment("快乐", "哦哦哦", [-3.4, -1, -1]), ("快乐",))
        self.assertEqual(
            segment("问题", "问我哦哦", [-1, -0.3, -1, -0.2]), ("问题", "问我哦")
        )
        self.assertEqual(segment("有", "意义", [-2, -5], {"意义": 900}), ("有",))
        self.assertEqual(segment("有", "意思", [float("nan"), 0]), ("有",))
        self.assertEqual(segment("有", "什么的", [-1, -0.2, -0.3]), ("有", "什么"))

    def test_modes(self):
        self.assertEqual(
            segment("我", "喜欢你", [-3.1, -0.1, -1], mode="精简"), ("我",)
        )
        self.assertEqual(
            segment("我", "喜欢你", [-3.1, -0.1, -1], mode="均衡"), ("我", "喜欢你")
        )
        p = Preferences()
        for _ in range(4):
            p.observe("A", 1, 3)
        self.assertEqual(p.mode("A", "自适应"), "均衡")
        p.observe("A", 1, 3)
        self.assertEqual(p.mode("A", "自适应"), "精简")
        self.assertEqual(p.mode("B", "自适应"), "均衡")
        self.assertEqual(p.mode("A", "积极"), "积极")
        for _ in range(16):
            p.observe("A", 3, 3)
        self.assertEqual(p.mode("A", "自适应"), "积极")
        p.reset("A")
        self.assertEqual(p.mode("A", "自适应"), "均衡")

    def test_downvote(self):
        p = Preferences()
        words = ["意义", "一一"]
        p.reduce("项目", "yiyi", "意义")
        for proj, top in [("项目", "一一"), ("其他", "意义")]:
            self.assertEqual(rank(words, p.apply(proj, "yiyi", words, {}), {})[0], top)
        p.reset("项目")
        self.assertEqual(p.penalties, {})

    def test_expiry(self):
        t = [0.0]
        c = ShortCache(lambda: t[0])
        c.lookup("key", lambda: 1)
        t[0] += 44
        self.assertEqual(c.lookup("key", lambda: 2), 1)
        t[0] += 1
        self.assertEqual(c.lookup("key", lambda: 2), 2)
        c.clear()
        self.assertEqual(c.lookup("key", lambda: 3), 3)
        for i in range(60):
            c.lookup(i, lambda: 1)
        self.assertEqual(len(c.rows), 48)


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.model = Fake()
        self.p = Predictor(lambda: self.model)
        self.addCleanup(self.p.close)
        self.addCleanup(self.model.release.set)

    def test_defer_then_commit(self):
        self.model.release.set()
        self.p.submit("", ["意义", "一一"], {}, Pace("精简", 0.12, True))
        self.p.pending.result(timeout=2)
        words, parts, _ = self.p.poll()
        self.assertEqual(words[0], "一一")
        self.assertEqual(parts, ())
        self.assertEqual(self.model.calls, 0)
        self.p.submit("", ["一一"], {}, Pace("精简", 0.12))
        self.p.pending.result(timeout=2)
        self.assertEqual(self.p.poll()[1], ("一一", "回答"))
        self.assertEqual(self.model.calls, 1)

    def test_pacing_cancels_before_cached_tail(self):
        self.model.release.set()
        self.p.submit("", ["一一"], {})
        self.p.pending.result(timeout=2)
        self.p.poll()
        self.p.submit("", ["一一"], {}, Pace("精简", 2))
        self.assertEqual(self.p.early.get(timeout=1)[1], ["一一"])
        self.p.cancel()
        self.p.pending.result(timeout=1)
        self.assertIsNone(self.p.poll())
        self.assertEqual(self.model.calls, 1)

    def test_purge_while_generating(self):
        self.p.submit("甲", ["意义", "一一"], {})
        self.assertTrue(self.model.started.wait(2))
        self.p.purge()
        self.model.release.set()
        self.p.pending.result(timeout=3)
        self.assertFalse(self.p.cache.rows)
        self.assertIsNone(self.p.poll_order())
        self.assertIsNone(self.p.poll())

    def test_cancel_during_scoring(self):
        started, release = Event(), Event()
        capture = {}

        def score(before, words):
            started.set()
            release.wait(2)
            return {"意义": 1}

        with patch.object(self.model, "score", score):
            self.p.submit("甲", ["意义", "一一"], {}, capture=capture)
            self.assertTrue(started.wait(2))
            self.p.cancel()
            release.set()
            self.p.pending.result(timeout=3)
        self.assertFalse(capture)
        self.assertEqual(self.model.calls, 0)

    def test_idle_expire(self):
        c = ShortCache(lambda: 0)
        c.lookup("k", lambda: 1)
        c.clock = lambda: 46
        c.expire()
        self.assertFalse(c.rows)

    def test_stale(self):
        self.p.submit("甲", ["意义", "一一"], {})
        self.assertTrue(self.model.started.wait(2))
        self.assertEqual(self.p.poll_order()[0], "一一")
        self.p.submit("新", ["动作"], {})
        self.model.release.set()
        self.p.pending.result()
        self.assertEqual(self.p.poll()[0], ["动作"])
        self.assertIsNone(self.p.poll())

    def test_cache_refresh(self):
        self.model.release.set()
        for weights, top in [({}, "一一"), ({}, "一一"), ({"意义": 9}, "意义")]:
            self.p.submit("甲", ["意义", "一一"], weights)
            self.p.pending.result()
            self.assertEqual(self.p.poll()[0][0], top)
        self.assertEqual((self.model.scored, self.model.calls), (1, 2))

    def test_tail_without_generation(self):
        self.p.submit("甲", ["先别"], {}, tails={"先别": "动"})
        self.p.pending.result()
        self.assertEqual(self.p.poll()[1], ("先别", "动"))
        self.assertFalse(self.model.started.is_set())

    def test_timeout_keeps_ranking(self):
        self.model.release.set()
        self.p.submit("失败", ["意义", "一一"], {})
        self.p.pending.result()
        self.assertEqual(self.p.poll()[1], ("一一",))


class WindowTests(unittest.TestCase):
    def setUp(self):
        root = self.r = tk.Tk()
        root.withdraw()
        self.m = Fake()
        self.a = runpy.run_path(str(Path(__file__).with_name("echo.pyw")))["App"](
            root, ":memory:"
        )
        self.a.engine.factory = lambda: self.m
        self.addCleanup(self.a.close)
        self.addCleanup(self.m.release.set)
        self.wait(lambda: self.a.demo)
        self.a.dictionary.lookup = lambda _py: ["意义", "一一"]

    def wait(self, condition):
        deadline = time.monotonic() + 4
        while not condition() and time.monotonic() < deadline:
            self.r.update()
            time.sleep(0.005)
        self.assertTrue(condition())

    def test_forget_while_waiting_for_tail(self):
        a = self.a
        a.learn.set(True)
        a.example("请", "yiyi", False)
        self.wait(lambda: a.order and a.order[0] == "一一" and a.inflight)
        a.tab()
        a.mem.forget(("试用", "yiyi", "一一"))
        self.m.release.set()
        self.wait(lambda: not a.inflight)
        self.assertFalse(a.steps.parts)
        a.tab()
        self.assertEqual(a.before.get(), "请一一")
        self.assertFalse(a.mem.items())

    def test_stale_pick_does_not_relearn_forgotten_word(self):
        a = self.a
        self.m.release.set()
        a.learn.set(True)
        key = ("试用", "yiyi", "意仪")
        a.mem.learn(*key)
        a.example("请", "yiyi", False)
        self.wait(lambda: a.order and not a.inflight)
        pos = a.order.index("意仪")
        a.mem.forget(key)
        a.pick(pos)
        self.assertEqual(a.before.get(), "请")
        self.assertEqual(a.py.get(), "yiyi")
        self.assertFalse(a.mem.items())
        self.wait(lambda: a.order and not a.inflight)
        self.assertNotIn("意仪", a.order)

    def test_early_accept(self):
        a = self.a
        a.example("请", "yiyi", False)
        self.wait(lambda: a.order and a.order[0] == "一一" and a.inflight)
        a.tab()
        self.assertEqual(a.before.get(), "请一一")
        self.m.release.set()
        self.wait(lambda: not a.inflight)
        a.tab()
        a.tab()
        self.assertEqual(a.before.get(), "请一一回答问题")
        self.assertIsNone(a.tab())

    def test_mismatched_early_selection(self):
        a = self.a
        a.example("请", "yiyi", False)
        self.r.after_cancel(a.timer)
        a.search()
        a.tab()
        self.assertEqual(a.before.get(), "请意义")
        self.m.release.set()
        self.wait(lambda: not a.inflight)
        self.assertFalse(a.steps.parts)
        self.assertIsNone(a.tab())

    def test_focus_and_edits(self):
        a = self.a
        self.m.release.set()
        a.example("请", "yiyi", False)
        self.wait(lambda: bool(a.steps.parts))
        a.tab()
        a.before.set("我来写")
        self.assertFalse(a.steps.parts)
        self.assertIsNone(a.tab())
        a.py.set("yiyi")
        self.wait(lambda: bool(a.steps.parts))
        with (
            patch.object(self.r, "winfo_ismapped", return_value=True),
            patch.object(self.r, "focus_displayof", return_value=None),
        ):
            a.check_focus()
        self.assertIsNone(a.tab())
        self.assertFalse(a.engine.cache.rows)

    def test_length_consent(self):
        a = self.a
        self.m.release.set()
        for learn in (False, True):
            a.learn.set(learn)
            a.example("请", "yiyi", False)
            self.wait(lambda: bool(a.steps.parts))
            a.accept(2)
            a.escape()
            self.assertEqual(len(a.pref.lengths.get("试用", [])), int(learn))
        self.assertEqual(a.pref.lengths["试用"], [0.5])
        a.reset_preferences()
        self.assertFalse(a.pref.lengths)
