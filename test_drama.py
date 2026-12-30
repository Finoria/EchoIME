"""In-memory inputs, no real user documents."""

import tkinter as tk
import unittest
from threading import Event
from unittest.mock import patch

import drama
from center import Center
from predict import Predictor
from spaces import Route


class Fake:
    def score(self, ctx, words):
        return {w: -i for i, w in enumerate(words)}

    def predict(self, ctx, word):
        return "结果", [-1, -1]

    def close(self):
        pass


class Tests(unittest.TestCase):
    def setUp(self):
        self.actor = drama.Actor("甲", ("小心。", "慢一点。", "别着急。"), "简洁")
        self.session = drama.Session("项目", {"甲": self.actor}, drama.AUTO, "测试")
        self.r = Route("项目")
        self.cue = self.session.cue(self.r, "甲：等")

    def test_parse(self):
        rows = drama.parse(
            "# 制作\n& 动作\n% 独白\n甲：时间：下午\n无标签\n旁白：夜晚\n乙：密码123456\n甲：停。"
        )
        self.assertEqual(drama.groups(rows), {"甲": ("时间：下午", "停。")})
        self.assertEqual(sum(not k for k, _ in rows), 2)
        with self.assertRaises(ValueError):
            drama.analyze("甲", ("少",))

    def test_scope(self):
        for r, b in [
            (Route("另一个"), "甲：等"),
            (Route("项目", "对象"), "甲：等"),
            (self.r, "乙：等"),
            (self.r, "等"),
            (self.r, "甲：密码"),
        ]:
            self.assertIsNone(self.session.cue(r, b))
        self.assertEqual(self.cue.prefix, "等")
        self.session.stop.set()
        self.assertFalse(self.cue.generate("一下"))

    def test_manual_role_precedence(self):
        self.assertIsNone(self.session.cue(Route("项目", "", "甲"), "乙：等"))
        self.assertIsNone(self.session.cue(Route("项目", "", "甲"), "没有标签"))
        self.assertIsNotNone(self.session.cue(Route("项目", "", "乙"), "甲：等"))
        manual = drama.Session("项目", {"甲": self.actor}, "甲", "测试")
        self.assertIsNotNone(manual.cue(Route("项目", "", "乙"), "乙：等"))

    def test_rollback_same_material_only(self):
        from dataclasses import replace

        old = drama.Session("试用", {"甲": self.actor}, "甲", "原场景")
        updated = replace(self.actor, summary="新摘要")
        active = drama.Session("试用", {"甲": updated}, drama.AUTO, "新场景", old)
        for actor, project in [
            (updated, "另一项目"),
            (replace(updated, lines=("不同材料",)), "试用"),
        ]:
            self.assertIsNone(
                drama.Session(project, {"甲": actor}, "甲", "新场景", old).previous
            )
        root = tk.Tk()
        root.withdraw()
        app = Center(root, ":memory:")
        try:
            app.set_workshop(active)
            d = app.open_workshop()
            d.restore_previous()
            self.assertEqual(d.scene.get(), "原场景")
            self.assertEqual(d.choice.get(), "甲")
            self.assertEqual(d.actors["甲"].summary, self.actor.summary)
            self.assertFalse(d.checked)
            self.assertEqual(app.workshop.scene, "新场景")
            d.close()
        finally:
            root.update_idletasks()
            app.close()

    def test_guard(self):
        for value in (
            "胡乱说",
            "等一下：角色",
            "等一下\n第二行",
            "等一下密码",
            "等一下慢一点。慢一点。",
        ):
            with patch("drama.chat", return_value=value):
                self.assertFalse(self.cue.generate("一下"))
        with patch("drama.chat", return_value="慢一点。"):
            self.assertFalse(self.actor.complete("新场景", "慢"))

    def test_rank(self):
        p = Predictor(Fake)
        self.addCleanup(p.close)
        for after in ("", "右侧"):
            with patch("drama.chat", return_value="等一下，先敲门。") as chat:
                p.submit("甲：等", ["一下", "以下"], {}, after=after, profile=self.cue)
                p.pending.result(4)
                ranked, parts, _ = p.poll()
                self.assertEqual(ranked, ["一下", "以下"])
                self.assertEqual(parts, ("一下",) if after else ("一下", "，先敲门。"))
                self.assertEqual(chat.call_count, int(not after))

    def test_offline(self):
        p = Predictor(Fake)
        self.addCleanup(p.close)
        with patch(
            "drama.http.client.HTTPConnection.request",
            side_effect=ConnectionRefusedError,
        ):
            p.submit("", ["一下"], {}, profile=self.cue)
            p.pending.result(4)
            ranked, parts, status = p.poll()
            self.assertEqual(ranked, ["一下"])
            self.assertEqual(parts[0], "一下")
            self.assertNotIn("Qwen", status)

    def test_cancel(self):
        entered = Event()
        done = Event()

        def slow(*args):
            entered.set()
            done.wait(3)
            return "等一下，过时。"

        p = Predictor(Fake)
        self.addCleanup(p.close)
        self.addCleanup(done.set)
        with patch("drama.chat", side_effect=slow):
            p.submit("", ["一下"], {}, profile=self.cue)
            self.assertTrue(entered.wait(2))
            p.purge()
            p.submit("", ["新"], {}, after="右侧")
            p.pending.result(1)
            self.assertEqual(p.poll()[0], ["新"])
            done.set()

    def test_select_blind_reveal_and_revert(self):
        root = tk.Tk()
        root.withdraw()
        app = Center(root, ":memory:")
        try:
            d = app.open_workshop()
            d.demo()
            d.tree.selection_set("0", "2")
            d.run = lambda fn, done: done(fn())
            with (
                patch("drama_ui.messagebox.askyesno", return_value=True),
                patch("drama.chat", return_value="短句") as chat,
            ):
                d.analyze(True)
            self.assertEqual(list(d.actors), ["阿澈"])
            self.assertEqual(len(d.actors["阿澈"].lines), 6)
            self.assertEqual(chat.call_count, 1)
            d.summary.insert("end", "修改")
            with patch(
                "drama_ui.compare",
                return_value=[("普通续写", "，别动。"), ("阿澈", "，先确认。")],
            ):
                d.compare(True)
            ids = d.results.get_children()
            self.assertEqual(
                [d.results.set(i, "#1") for i in ids], ["建议 1", "建议 2"]
            )
            d.enable()
            self.assertFalse(getattr(app, "workshop", None))
            d.results.selection_set(ids[0])
            d.reveal()
            self.assertCountEqual(
                [d.results.set(i, "#1") for i in ids], ["普通续写", "阿澈"]
            )
            d.source.insert("end", "改过的原文")
            with patch("drama_ui.messagebox.askyesno") as confirm:
                d.enable()
                d.analyze()
                confirm.assert_not_called()
            d.restore_summary()
            self.assertEqual(d.actors["阿澈"].summary, "短句")
            self.assertFalse(d.checked)
            self.assertFalse(d.results.get_children())
            d.close()
        finally:
            root.update_idletasks()
            app.close()

    def test_window(self):
        root = tk.Tk()
        root.withdraw()
        a = Center(root, ":memory:")
        try:
            a.open(2)
            d = a.open_workshop()
            d.demo()
            self.assertEqual(len(d.rows), 12)
            d.tree.selection_set("0", "2")
            with patch("drama_ui.simpledialog.askstring", return_value="甲"):
                d.assign()
            self.assertEqual(d.rows[2][0], "甲")
            d.tree.selection_set("0")
            d.assign(True)
            self.assertEqual(len(d.rows), 11)
            d.review({"甲": self.actor})
            d.checked = d.sync()
            with patch("drama_ui.messagebox.askyesno", return_value=True):
                d.enable()
            self.assertIsNotNone(a.workshop)
            a.private.set(True)
            a.apply_policy()
            self.assertIsNone(a.workshop)
            self.assertFalse(a.mem.items())
        finally:
            root.update_idletasks()
            a.close()
