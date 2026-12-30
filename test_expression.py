"""Use only fabricated, temporary exports and profiles."""

import json
import tempfile
import tkinter as tk
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import expression as ex
from center import Center
from echo_dual import Background
from layers import Layers
from memory import Memory
from pipeline import Query
from predict import Predictor
from spaces import Directory, Route

LINES = [
    "我觉得星河不错",
    "我觉得可以",
    "好呀！",
    "好呀！",
    "好呀！",
    "密码六位",
    "引用 你好",
    "我的私人称呼",
]


class Fake:
    def close(self):
        pass


class Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "private.json"
        self.path.write_text(
            json.dumps(
                [{"role": "user", "content": s} for s in LINES]
                + [
                    {"role": "assistant", "content": "请帮我做"},
                    {
                        "role": "user",
                        "author": {"role": "assistant"},
                        "content": "请帮我看",
                    },
                ]
            ),
            encoding="utf8",
        )
        self.profile = ex.analyze([self.path])
        self.mem = Memory()
        self.addCleanup(self.mem.close)

    def test_extract(self):
        p = self.profile
        self.assertEqual(p.lines, 6)
        self.assertEqual(p.starts, {"我觉得": 2})
        self.assertEqual(p.particles, {"呀": 3})
        self.assertEqual(p.marks, {"！": 3})
        self.assertEqual(p.tail("", "我"), "觉得")
        self.assertEqual(p.tail("我", "觉"), "得")
        self.assertEqual(p.tail("", "好"), "呀！")
        self.assertEqual(p.tail("先做好", "好"), "")
        self.assertEqual(p.mode("均衡"), "精简")
        self.assertEqual(p.mode("积极"), "积极")
        p = replace(p, options=("语气",))
        self.assertEqual(p.tail("", "好"), "呀")
        self.assertFalse(p.tail("", "我"))
        self.assertEqual(p.mode("均衡"), "均衡")
        self.assertFalse(ex.load(self.mem.db, "A"))

    def test_qq(self):
        data = [{"user_id": 12345, "text": s} for s in LINES]
        data.extend(
            [
                {"user_id": 99999, "text": "麻烦你帮忙"},
                {"user_id": 12345, "sender_id": 99999, "text": "能否"},
            ]
        )
        self.path.write_text(json.dumps(data), encoding="utf8")
        self.assertEqual(ex.analyze([self.path], "12345"), self.profile)
        with self.assertRaises(ValueError):
            ex.analyze([self.path], "77777")

    def test_codex(self):
        path = self.path.with_suffix(".jsonl")
        content = "\n".join(
            json.dumps(
                {"type": "event_msg", "payload": {"type": "user_message", "message": s}}
            )
            for s in LINES
        )
        path.write_text(content, encoding="utf8")
        self.assertEqual(ex.analyze([self.path, path]), self.profile)

    def test_scope(self):
        book = Directory(self.mem)
        key = book.add("A", "对象")
        db = self.mem.db
        ex.save(db, key, self.profile)
        self.assertFalse(ex.active(db, Route("B", key)))
        self.assertFalse(ex.active(db, Route("A")))
        self.assertEqual(ex.active(db, Route("A", key)), self.profile)
        for s in ["私人称呼", "星河", "private.json", "密码"]:
            self.assertNotIn(
                s, str(db.execute("select * from echo_expression").fetchall())
            )
        Layers(contact=False).save(db, "A", False)
        self.assertIsNone(ex.active(db, Route("A", key)))
        ex.toggle(db, key, False)
        self.assertIsNone(ex.load(db, key))
        self.assertEqual(ex.load(db, key, include_disabled=True), self.profile)
        book.remove("A", key)
        self.assertIsNone(ex.load(db, key, include_disabled=True))

    def test_worker(self):
        for engine in (Predictor(Fake), Background(Fake, factory=Fake)):
            self.addCleanup(engine.close)
            for after, tails, expected in [
                ("", {}, ("好", "呀！")),
                ("已有", {}, ("好",)),
                ("", {"好": "极了"}, ("好", "极了")),
            ]:
                q = Query("hao", "hao", ["好"], {}, tails)
                engine.submit_query("hao", "", q, after=after, profile=self.profile)
                engine.pending.result(3)
                self.assertEqual(engine.poll()[1], expected)

    def test_dialog(self):
        root = tk.Tk()
        root.withdraw()
        app = Center(root, ":memory:")
        try:
            app.open(4)
            d = app.expression_settings()
            d.demo()
            self.assertIn("呀", d.example.cget("text"))
            self.assertEqual(str(d.apply["state"]), "disabled")
            d.reset()
            with patch(
                "expression_ui.filedialog.askopenfilenames",
                return_value=(str(self.path),),
            ):
                d.start(False)
            d.future.result(5)
            d.w.after_cancel(d.job)
            d.finish()
            self.assertEqual(d.pending, self.profile)
            root.update_idletasks()
            self.assertLessEqual(d.w.winfo_reqheight(), root.winfo_screenheight())
            self.assertIn("呀", d.example.cget("text"))
            with patch("expression_ui.messagebox.askyesno", return_value=False):
                d.save()
            self.assertIsNone(ex.load(d.db, d.scope))
            with patch("expression_ui.messagebox.askyesno", return_value=True):
                d.save()
                self.assertTrue(d.enabled)
                d.pause()
                self.assertFalse(d.enabled)
                d.pause()
                d.erase()
                self.assertIsNone(d.saved)
            d.close()
        finally:
            root.update_idletasks()
            app.close()
