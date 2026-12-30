"""Only in-memory and temporary profiles."""

import sqlite3
import tempfile
import tkinter as tk
import unittest
from itertools import product
from pathlib import Path
from unittest.mock import patch

from center import Center, LayerDialog
from explain import Trace
from extract import Document
from habits import remember
from layers import Layers, clear, count
from memory import Memory
from pipeline import query
from spaces import Directory, Route


class Base:
    def lookup(self, key):
        return ["意义"]

    def description(self, key):
        return key


class LayerTests(unittest.TestCase):
    def setUp(self):
        self.m = m = Memory()
        self.addCleanup(m.close)
        self.db = m.db
        self.book = Directory(m)
        self.route = Route("A", self.book.add("A", "朋友"), "甲")
        self.other = self.book.add("B", "朋友")
        m.learn("A", "yiyi", "一意")
        m.learn(self.route.space, "yiyi", "依依")
        m.learn(self.other, "yiyi", "异议")
        m.learn("B", "yiyi", "译意")
        m.lib.share("B", "yiyi", "译意")
        m.lib.apply(
            "A",
            [
                Document(
                    "a" * 64,
                    "d",
                    "b" * 64,
                    {},
                    [
                        ("yiyi", "伊伊", "", "人物", 2),
                        ("yiyi", "熠熠", "甲", "口癖", 3),
                        ("yiyi", "翼翼", "乙", "口癖", 2),
                        ("yiyifeifan", "意义非凡", "甲", "口癖", 3),
                    ],
                )
            ],
        )
        for _ in range(3):
            remember(m, "A", "yiyi", "意义")

    def test_combinations(self):
        for k, c, s, h in product([True, False], repeat=4):
            prefs = Layers(k, c, s)
            prefs.save(self.db, "A", h)
            result = query(
                Base(),
                self.m,
                "A",
                "yiyi",
                "甲：",
                space=self.route.space,
                shared_habits=h,
            )
            for word, expected in [
                ("一意", k),
                ("伊伊", k),
                ("译意", k),
                ("依依", c),
                ("熠熠", s),
                ("翼翼", False),
                ("异议", False),
                ("意义", h),
            ]:
                self.assertEqual(word in result.weights, expected, (prefs, word))
            self.assertEqual(result.tails, {"意义": "非凡"} if s else {})
            self.assertEqual(Layers.read(self.db, "B"), Layers())

    def test_movement_and_scoring(self):
        trace = Trace(initial=("意义", "一意"))
        trace.mark(["一意", "异议"], "言泉评分")
        rows = list(trace.rows(["一意", "异议", "意义"], 0))
        self.assertEqual(rows[0][1], "2 → 1")
        self.assertEqual(rows[1], ("异议", "新增 → 2", "扩展拼音候选 · 言泉评分"))
        self.assertEqual(rows[2][1], "1 → 3")
        self.assertNotIn("言泉评分", rows[2][2])

    def test_source_evidence(self):
        # Compare at the same instant so memory decay is identical.
        now = self.m.clock()
        self.m.clock = lambda: now
        for k, c, s, h in product([True, False], repeat=4):
            trace = Trace()
            args = {
                "space": self.route.space,
                "shared_habits": h,
                "layers": Layers(k, c, s),
            }
            plain = query(Base(), self.m, "A", "yiyi", "甲：", **args)
            traced = query(Base(), self.m, "A", "yiyi", "甲：", trace=trace, **args)
            self.assertEqual(plain, traced)
            expected = {"意义": {"基础词库"}}
            if k:
                expected.update(
                    {"一意": {"项目词库"}, "伊伊": {"项目文档"}, "译意": {"全局共享"}}
                )
            if c:
                expected["依依"] = {"对象词库"}
            if s:
                expected["熠熠"] = {"角色口癖"}
            if h:
                expected["意义"].add("常用偏好")
            self.assertEqual(trace.sources, expected)

    def test_common_deletion_restart_and_scope_isolation(self):
        from habits import boost
        from spaces import prediction_epoch

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.db"
            route = Route("B")
            mem = Memory(path)
            try:
                source = Directory(mem).add("A", "合成对象")
                for _ in range(3):
                    remember(mem, source, "yiyi", "异议")
                    remember(mem, "B", "yiyi", "意义")
                before = prediction_epoch(mem.db, route)
                shared = prediction_epoch(mem.db, route, habits=True)
                self.assertTrue(Directory(mem).remove("A", source))
                self.assertEqual(before, prediction_epoch(mem.db, route))
                self.assertNotEqual(
                    shared, prediction_epoch(mem.db, route, habits=True)
                )
            finally:
                mem.close()
            for expected in ({"意义"}, set()):
                mem = Memory(path)
                try:
                    weights = {}
                    boost(mem, "yiyi", ["异议", "意义"], weights)
                    self.assertEqual(set(weights), expected)
                    if expected:
                        old = prediction_epoch(mem.db, route, habits=True)
                        clear(mem.db, route, "common")
                        self.assertNotEqual(
                            old, prediction_epoch(mem.db, route, habits=True)
                        )
                finally:
                    mem.close()

    def test_clear(self):
        r = self.route
        self.m.lib.share("A", "yiyi", "伊伊")
        for key, n in [("knowledge", 2), ("style", 2), ("contact", 1), ("common", 1)]:
            self.assertEqual(count(self.db, r, key), n)
            clear(self.db, r, key)
            self.assertEqual(count(self.db, r, key), 0)
        self.assertFalse(self.m.lib.links("A"))
        self.assertTrue(self.m.lib.links("B"))
        self.assertEqual(self.book.roles("A"), ["乙"])
        self.assertTrue(self.m.items(self.other))
        self.assertEqual(self.book.people("A")["朋友"], r.space)

    def test_invalid(self):
        for key in ("style", "contact", "bad"):
            with self.assertRaises(ValueError):
                clear(self.db, Route("A", self.other), key)
        self.assertTrue(self.m.items(self.other))

    def test_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "temp.db"
            a = Memory(path)
            Layers(False, True, False).save(a.db, "A", True)
            a.close()
            b = Memory(path)
            try:
                self.assertEqual(Layers.read(b.db, "A"), Layers(False, True, False))
                self.assertEqual(Directory(b).config()["scene_common"], "1")
            finally:
                b.close()

    def test_delete_project(self):
        import adapt
        import transfers
        from spaces import learning_epoch

        db = self.db
        db.executescript(adapt.SCHEMA)
        Layers(False, True, False).save(db, "A", True)
        with db:
            for p in ("A", self.route.space, "B"):
                db.execute("INSERT INTO personal(p,salt) VALUES(?,randomblob(16))", (p,))
                db.execute("INSERT INTO choices(p,stamp,py,sample) VALUES(?,1,'yi','{}')", (p,))
                db.execute("INSERT INTO echo_expression VALUES(?,'{}',0)", (p,))
                db.execute("INSERT INTO echo_mix VALUES(?,NULL,'{}',1)", (p,))
                db.execute("INSERT INTO echo_versions(scope,stamp,snapshot) VALUES(?,1,'{}')", (p,))
            db.execute("INSERT INTO echo_links VALUES('key','qq','title','A',?)", (self.route.space,))
            db.execute("INSERT INTO echo_paused_links VALUES('key')")
            db.execute("INSERT INTO apps VALUES('demo.exe','A')")
        epoch = learning_epoch(db, "A")
        key = ("yiyi", "一意")
        batch, _ = transfers.apply(self.m, "A", "B", "合并", [key])
        transfers.apply(self.m, "A", "B", "继承", [key])
        transfers.apply(self.m, "B", "A", "合并", [("yiyi", "译意")])
        preview = self.book.deletion_preview("A")
        self.assertEqual(preview[2:], (1, 1))
        self.book.delete_project("A", preview)
        self.assertNotIn("A", self.book.projects())
        self.assertEqual(self.book.people("B"), {"朋友": self.other})
        self.assertEqual(Layers.read(db, "A"), Layers())
        self.assertNotEqual(learning_epoch(db, "A"), epoch)
        self.assertIsNone(learning_epoch(db, self.route.space))
        for table in ("echo_links", "echo_paused_links", "apps", "docs", "terms", "echo_people"):
            expected = int(table == "echo_people")
            self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], expected)
        for table in ("personal", "choices", "echo_expression", "echo_mix", "echo_versions"):
            column = "p" if table in ("personal", "choices") else "scope"
            self.assertEqual(db.execute(f"SELECT {column} FROM {table}").fetchall(), [("B",)])
        self.assertEqual(db.execute("SELECT batch FROM echo_transfers").fetchall(), [(batch,)])
        self.assertNotEqual(transfers.batches(db, "B")[0][1], "A")
        self.book.create("A")
        self.assertFalse(self.m.items("A"))
        self.assertFalse(self.book.people("A"))
        self.assertEqual(transfers.undo(db, "B", batch), 1)

    def test_project_delete_guard_and_rollback(self):
        for p in ("试用", "不存在", self.route.space):
            with self.assertRaises(ValueError):
                self.book.deletion_preview(p)
        preview = self.book.deletion_preview("A")
        self.book.add("A", "新对象")
        with self.assertRaises(ValueError):
            self.book.delete_project("A", preview)
        self.db.execute("""CREATE TRIGGER blocked BEFORE DELETE ON echo_projects
                        BEGIN SELECT RAISE(ABORT,'stop'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.book.delete_project("A", self.book.deletion_preview("A"))
        self.assertEqual(len(self.book.people("A")), 2)
        self.assertTrue(self.m.items(self.route.space))
        self.assertTrue(self.m.lib.list("A"))

    def test_delete_project_dialog(self):
        with tempfile.TemporaryDirectory() as folder:
            root = tk.Tk()
            root.withdraw()
            a = Center(root, Path(folder) / "test.db")
            try:
                a.project.set(a.book.create("样例"))
                a.change_project()
                a.mem.learn("样例", "yiyi", "一意")
                d = LayerDialog(a)
                with patch("center.simpledialog.askstring", side_effect=[None, "别的", "样例"]), patch(
                    "center.messagebox.showwarning"
                ) as warn:
                    d.delete_project()
                    d.delete_project()
                    warn.assert_called_once()
                    self.assertIn("样例", a.book.projects())
                    d.delete_project()
                self.assertEqual(a.route.project, "试用")
                self.assertNotIn("样例", a.book.projects())
            finally:
                root.update_idletasks()
                a.close()

    def test_dialog(self):
        with tempfile.TemporaryDirectory() as folder:
            root = tk.Tk()
            root.withdraw()
            a = Center(root, Path(folder) / "test.db")
            try:
                a.open(1)
                a.mem.learn("试用", "yiyi", "异议")
                d = LayerDialog(a)
                root.update_idletasks()
                self.assertLessEqual(d.w.winfo_reqheight(), root.winfo_screenheight())
                with patch("center.messagebox.askyesno", return_value=False):
                    d.erase("knowledge")
                self.assertTrue(a.mem.items("试用"))
                with patch("center.messagebox.askyesno", return_value=True):
                    d.erase("knowledge")
                self.assertFalse(a.mem.items("试用"))
                d.flags["style"].set(False)
                d.save()
                self.assertFalse(Layers.read(a.mem.db, "试用").style)
            finally:
                root.update_idletasks()
                a.close()
