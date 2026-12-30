"""No access to live profiles or chat records."""

import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from cassotis import Dictionary
from center import Center, TransferDialog
from explain import Trace
from extract import Document
from layers import Layers, clear
from memory import Memory
from pipeline import query
from spaces import Directory, Route
from transfers import apply, available, batches, undo

KEY = ("linxiyao", "林熙遥")
ROLE = ("yiyi", "熠熠")
DOC = ("guxinglan", "顾星澜")


class Transfers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lex = Dictionary()
        cls.addClassCleanup(cls.lex.close)

    def setUp(self):
        self.now = 1000
        m = self.m = Memory(clock=lambda: self.now)
        self.addCleanup(m.close)
        self.db = m.db
        book = Directory(m)
        self.space = book.add("A", "对象")
        book.create("B")
        book.create("C")
        m.learn("A", *KEY)
        m.learn(self.space, "yiyi", "依依")
        m.lib.apply(
            "A",
            [
                Document(
                    "a" * 64,
                    "d",
                    "b" * 64,
                    {},
                    [(*ROLE, "甲", "口癖", 8), (*DOC, "", "人物", 4)],
                )
            ],
        )

    def options(self, py, p="B", space=""):
        return query(self.lex, self.m, p, py, "", space=space).weights

    def test_transfer_evidence(self):
        for mode in ("继承", "合并"):
            batch, _ = apply(self.m, "A", "B", mode, [KEY])
            for py in ("lxy", "linxy", "linxiyao"):
                trace = Trace()
                query(self.lex, self.m, "B", py, "", trace=trace)
                self.assertIn("项目" + mode, trace.sources[KEY[1]])
            undo(self.db, "B", batch)

    def test_boundaries(self):
        self.assertEqual(set(available(self.m, "A")), {KEY, DOC})
        for src, dst, word in [
            (self.space, "B", ("yiyi", "依依")),
            ("A", self.space, KEY),
            ("A", "B", ROLE),
            ("A", "A", KEY),
        ]:
            with self.assertRaises(ValueError):
                apply(self.m, src, dst, "合并", [word])
        self.assertNotIn("依依", self.options("yiyi", space=self.space))
        self.assertIn("依依", self.options("yiyi", "A", self.space))
        with self.assertRaises(ValueError):
            self.m.lib.share("A", *ROLE)
        self.db.execute("INSERT INTO shared VALUES('A','yiyi','熠熠')")
        self.assertNotIn("熠熠", self.options("yiyi"))

    def test_recall_and_expiry(self):
        apply(self.m, "A", "B", "继承", [KEY, DOC])
        for key in ("linxiyao", "lxy", "linxy", "l'xi'y"):
            self.assertIn(KEY[1], self.options(key))
            self.assertNotIn(KEY[1], self.options(key, "C"))
        self.assertIn(DOC[1], self.options("gxl"))
        self.assertEqual(available(self.m, "B"), {})
        self.now += 7201
        self.assertNotIn(KEY[1], self.options("lxy"))
        self.m.lib.remove("A", "a" * 64)
        self.assertFalse(batches(self.db, "B"))
        self.m.learn("A", *KEY)
        self.assertNotIn(KEY[1], self.options("lxy"))

    def test_merge_and_undo(self):
        bid, n = apply(self.m, "A", "B", "合并", [KEY, KEY, DOC])
        self.assertEqual(n, 2)
        self.assertEqual(apply(self.m, "A", "B", "合并", [KEY])[1], 0)
        clear(self.db, Route("A"), "knowledge")
        self.assertIn(KEY[1], self.options("lxy"))
        Layers(False).save(self.db, "B", False)
        self.assertFalse(self.options("lxy"))
        Layers().save(self.db, "B", False)
        self.m.learn("B", *KEY)
        self.m.adjust(("B", *KEY), pin=True)
        prior = self.options("lxy")
        self.assertEqual(undo(self.db, "C", bid), 0)
        self.assertEqual(undo(self.db, "B", bid), 2)
        self.assertEqual(prior, self.options("lxy"))
        self.assertNotIn(DOC[1], self.options("gxl"))

    def test_atomic(self):
        with self.assertRaises(ValueError):
            apply(self.m, "A", "B", "合并", [KEY, ROLE])
        self.assertFalse(batches(self.db, "B"))

    def test_clear_target(self):
        apply(self.m, "A", "B", "合并", [KEY])
        apply(self.m, "A", "C", "继承", [KEY])
        clear(self.db, Route("B"), "knowledge")
        self.assertFalse(batches(self.db, "B"))
        self.assertIn(KEY[1], self.options("lxy", "C"))

    def test_backup_after_project_deletion(self):
        book = Directory(self.m)
        source = book.create("港口试验源")
        private = book.add(source, "私有测试对象")
        self.m.learn(source, *KEY)
        self.m.learn(private, "yiyi", "依依")
        bid, _ = apply(self.m, source, "B", "合并", [KEY])
        book.delete_project(source, book.deletion_preview(source))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "after.json"
            self.m.save(path)
            data = path.read_text("utf8")
            for text in (source, private, "私有测试对象"):
                self.assertNotIn(text, data)
            fresh = Memory(clock=lambda: self.now)
            self.addCleanup(fresh.close)
            fresh.load(path, True)
            self.assertNotIn(source, Directory(fresh).projects())
            self.assertEqual(undo(fresh.db, "B", bid), 1)

    def test_backup(self):
        bid, _ = apply(self.m, "A", "B", "合并", [KEY])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "transfer.json"
            self.m.save(path)
            undo(self.db, "B", bid)
            self.m.load(path)
            self.assertFalse(batches(self.db, "B"))
            self.m.load(path, True)
            self.assertIn(KEY[1], self.options("lxy"))
            self.assertEqual(undo(self.db, "B", bid), 1)

    def test_ui(self):
        with tempfile.TemporaryDirectory() as folder:
            root = tk.Tk()
            root.withdraw()
            app = Center(root, Path(folder) / "smoke.db")
            try:
                app.mem.learn("来源", *KEY)
                app.open(1)
                d = TransferDialog(app)
                d.source.set("来源")
                d.load()
                d.search.set("lin")
                d.tree.selection_set("0")
                root.update_idletasks()
                with patch("center.messagebox.askyesno", return_value=False):
                    d.commit()
                self.assertFalse(d.log.get_children())
                with patch("center.messagebox.askyesno", return_value=True):
                    d.commit()
                    d.inspect()
                    self.assertEqual(len(d.detail.get_children()), 1)
                    d.undo()
                self.assertFalse(d.log.get_children())
                d.w.destroy()
            finally:
                root.update_idletasks()
                app.close()
