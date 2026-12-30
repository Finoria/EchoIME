import runpy
import time
import tkinter as tk
import unittest as u
from pathlib import Path
from tempfile import TemporaryDirectory

from cassotis import BASE
from memory import DAY, Memory, spelling
from predict import Predictor, Steps, segment


class Tests(u.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "test.db"
        self.now = 100.0
        self.m = Memory(self.path, lambda: self.now)
        self.addCleanup(lambda: self.m.close())
        self.k = ("小说", "linxiyao", "林夕瑶")

    def add(self, source="A", n=1):
        for _ in range(n):
            self.now += 1
            uid = self.m.learn(*self.k, source)
        return uid

    def one(self):
        return self.m.items()[0]

    def test_decay_and_expire(self):
        self.add()
        old = self.one()
        self.now += 3600
        self.assertLess(self.one().score, old.score)
        self.now += 3600
        self.assertEqual(self.m.items(), [])
        self.add()
        self.assertEqual(self.one().count, 1)

    def test_promotions(self):
        self.add(n=3)
        self.assertEqual(self.one().level, "短期")
        self.now += DAY * 6
        self.add(n=7)
        self.assertEqual(self.one().level, "长期")
        self.now += 30 * DAY
        self.assertFalse(self.m.items())

    def test_pin(self):
        self.add()
        self.m.adjust(self.k, delta=3, pin=True)
        self.now += DAY * 300
        self.assertEqual(self.one().level, "永久")
        self.assertEqual(self.one().bias, 3)
        self.m.adjust(self.k, pin=False)
        self.assertFalse(self.m.items())

    def test_sources(self):
        self.add("甲,乙")
        self.add("C", 2)
        self.assertEqual(self.one().level, "短期")
        self.m.revoke(project="小说", source="C")
        self.assertEqual(self.one().sources, ("甲,乙",))
        self.assertEqual(self.one().level, "临时")

    def test_isolation(self):
        self.add()
        self.m.learn("工作", "linxiyao", "林夕瑶")
        self.m.revoke(project="小说")
        self.assertEqual(self.one().project, "工作")
        self.assertEqual(self.m.items("小说"), [])

    def test_word_source_scope_and_pin(self):
        self.add("手动")
        self.add("自动", 2)
        self.m.adjust(self.k, delta=3, pin=True)
        self.m.learn("工作", *self.k[1:], "自动")
        self.m.learn("小说", "yiyi", "意义", "自动")
        self.m.learn("小说", "linxiyao", "林溪瑶", "自动")
        view = self.m.word_history(self.k)
        self.assertEqual(view.sources()["自动"], (2, self.now))
        self.assertEqual(view.remaining("自动"), (1, "永久", float("inf")))
        self.m.revoke_word_source(view, "自动", removes_word=False)
        word = next(i for i in self.m.items() if i.key == self.k)
        self.assertEqual((word.sources, word.level, word.bias), (("手动",), "永久", 3))
        self.assertEqual(len(self.m.items()), 4)
        self.m.revoke_word_source(
            self.m.word_history(self.k), "手动", removes_word=True
        )
        self.assertEqual(len(self.m.items()), 3)
        self.add("手动")
        self.assertEqual(self.m.word_history(self.k).remaining()[1], "临时")

    def test_source_preview_expiry_during_confirmation(self):
        self.add("原始")
        self.add("新增", 2)
        view = self.m.word_history(self.k)
        self.assertEqual(view.remaining()[1], "短期")
        self.assertEqual(view.remaining("新增"), (1, "临时", 7301))
        self.now = 7301
        with self.assertRaises(ValueError):
            self.m.revoke_word_source(view, "新增", removes_word=False)
        self.assertEqual(self.one().count, 3)
        self.m.revoke_word_source(view, "新增", removes_word=True)
        self.assertFalse(self.m.items())

    def test_source_preview_replacement_and_pin_change(self):
        self.add("甲")
        other = Memory(self.path, lambda: self.now)
        self.addCleanup(other.close)
        view = self.m.word_history(self.k)
        other.forget(self.k)
        other.learn(*self.k, "甲")
        with self.assertRaises(ValueError):
            self.m.revoke_word_source(view, "甲", removes_word=True)
        new = self.m.word_history(self.k)
        other.adjust(self.k, pin=True)
        with self.assertRaises(ValueError):
            self.m.revoke_word_source(new, "甲", removes_word=True)
        self.assertEqual(self.one().level, "永久")

    def test_range(self):
        self.add(n=4)
        self.assertEqual(self.m.revoke(start=101, end=104), 3)
        self.assertEqual(self.one().last, 104)
        with self.assertRaises(ValueError):
            self.m.revoke()

    def test_mistake(self):
        uid = self.add()
        self.assertIsNone(self.m.learn(*self.k, "A"))
        self.m.revoke(uid=uid)
        self.assertFalse(self.m.items())

    def test_restart_and_backup(self):
        self.add(n=4)
        self.m.adjust(self.k, delta=2, pin=True)
        expected = self.one()
        self.m.close()
        self.m = Memory(self.path, lambda: self.now)
        self.assertEqual(self.one(), expected)
        dest = self.path.with_suffix(".json")
        self.m.save(dest)
        self.m.forget(self.k)
        self.m.load(dest, replace=True)
        self.m.load(dest)
        self.assertEqual(self.m.items(), [expected])
        dest.write_text('{"version":1,"events":[],"settings":[[]]}')
        with self.assertRaises(ValueError):
            self.m.load(dest, True)
        self.assertEqual(self.one(), expected)

    def test_normalize(self):
        self.assertEqual(spelling("LÜ ' Se"), "lvse")
        for bad in ("", "123", "a;drop"):
            with self.assertRaises(ValueError):
                spelling(bad)
        for k, w in [
            ("yi", "易"),
            ("clive", "CLIVE哥"),
            ("hello", "你好，今天怎么样？"),
        ]:
            self.m.learn("试用", k, w)
            self.assertEqual(self.m.items("试用", k)[0].word, w)

    def test_steps(self):
        a = Steps()
        a.parts = segment("一一", "回答问题吧", [-2, -0.1, -3, -0.1, -5])
        self.assertEqual(a.parts, ("一一", "回答", "问题"))
        self.assertEqual(a.accept(2), "一一回答")
        self.assertEqual(a.accept(), "问题")
        self.assertEqual(a.accept(), "")
        self.assertEqual(segment("异议", "好", [-6]), ("异议",))

    def test_cancel(self):
        def fail():
            raise RuntimeError("offline")

        p = Predictor(fail)
        self.addCleanup(p.close)
        p.submit("", ["甲"], {})
        p.pending.result()
        p.cancel()
        self.assertIsNone(p.poll())
        p.submit("", ["甲", "乙"], {"乙": 2})
        p.pending.result()
        self.assertEqual(p.poll()[0][0], "乙")


class Interface(u.TestCase):
    def test_window(self):
        root = tk.Tk()
        root.withdraw()
        app = runpy.run_path(str(Path(__file__).with_name("echo.pyw")))["App"](
            root, ":memory:"
        )
        self.addCleanup(app.close)

        def wait(check):
            limit = time.monotonic() + 6
            while not check() and time.monotonic() < limit:
                root.update()
                time.sleep(0.01)
            self.assertTrue(check(), app.status.cget("text"))

        wait(lambda: app.demo)
        for tail in ["动作", "动作还可以", "动作还可以再自然一点。"]:
            app.tab()
            self.assertEqual(app.before.get(), "我觉得这个角色的" + tail)
        self.assertIsNone(app.tab())
        self.assertEqual(app.mem.items(), [])
        app.example("", "linxiyao", False)
        app.add()
        wait(lambda: bool(app.steps.parts))
        self.assertEqual(app.order[0], "林夕瑶")
        app.tabs.select(1)
        root.update()
        self.assertEqual(len(app.tree.get_children()), 1)
        app.tabs.select(0)
        root.update()
        app.undo()
        self.assertFalse(app.mem.items())
        if BASE:
            for ctx, word in [
                ("这件事没有任何", "意义"),
                ("他对这个方案提出了", "异议"),
            ]:
                app.example(ctx, "yiyi", False)
                wait(lambda: bool(app.steps.parts))
                self.assertEqual(app.order[0], word)
                self.assertIn("实时预测", app.status.cget("text"))
            app.tab()
            app.py.set("dongzuo")
            self.assertFalse(app.steps.parts)
            wait(lambda: bool(app.steps.parts))
            self.assertEqual(app.order[0], "动作")
        self.assertFalse(app.mem.items())


if __name__ == "__main__":
    u.main()
