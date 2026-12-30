"""Synthetic JSON and temporary profiles only."""

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from docui import confirm_import
from memory import Memory
from scenes import Links, identify
from spaces import Directory, Route


class RestoreTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "测试.json"
        self.mem = Memory()
        self.addCleanup(self.mem.close)
        self.book = Directory(self.mem)
        self.book.create("原项目")
        self.mem.learn("原项目", "yiyi", "意义")
        self.links = Links(self.book)
        self.scene = identify("qq", "临时演示")
        self.links.resolve(self.scene, "qq.exe")
        self.links.pause(self.scene.key, True)
        self.book.save("private", 1)
        self.book.save("excluded", "demo.exe")
        m = Memory()
        self.addCleanup(m.close)
        self.space = Directory(m).add("新项目", "甲")
        m.learn(self.space, "yiyi", "依依")
        m.learn("新项目", "yiyi", "异议")
        m.lib.share("新项目", "yiyi", "异议")
        m.save(self.path)
        self.data = json.loads(self.path.read_text("utf8"))

    def write(self, data):
        self.path.write_text(json.dumps(data), "utf8")

    def test_restore_paused(self):
        self.mem.load(self.path, True)
        self.assertEqual(self.book.config(), {"private": "1", "excluded": "demo.exe"})
        self.assertTrue(self.links.paused(self.scene.key))
        self.assertTrue(self.links.needs_binding(self.scene.key))
        with self.assertRaises(ValueError):
            self.links.pause(self.scene.key, False)
        target = Route("新项目", self.space)
        self.links.bind(self.scene.key, target)
        with self.assertRaises(ValueError):
            self.links.resolve(self.scene, "qq.exe")
        self.links.pause(self.scene.key, False)
        self.assertEqual(self.links.resolve(self.scene, "qq.exe"), target)
        self.assertNotIn("原项目", self.book.projects())
        self.assertEqual(self.mem.lib.links("新项目"), {("yiyi", "异议")})

    def test_reject_private_routes_and_unowned_shares(self):
        for field, rows in [
            ("apps", [["demo.exe", self.space]]),
            ("shared", [[self.space, "yiyi", "依依"]]),
            ("shared", [["原项目", "yiyi", "意义"]]),
            ("people", []),
        ]:
            for replace in (True, False):
                with self.subTest(field=field, replace=replace):
                    self.write(
                        dict(
                            self.data,
                            library=dict(self.data["library"], **{field: rows}),
                        )
                    )
                    with self.assertRaises(ValueError):
                        self.mem.load(self.path, replace)
                    self.assertNotIn("新项目", self.book.projects())
                    self.assertFalse(self.mem.lib.links("原项目"))
                    self.assertTrue(self.links.paused(self.scene.key))

    def test_cancel_and_changed_file(self):
        for replace in (True, False):
            with patch("docui.messagebox.askyesno", return_value=False) as ask:
                self.assertFalse(confirm_import(None, self.mem, self.path, replace))
                self.assertEqual(ask.call_args.kwargs["default"], "no")
                self.assertNotIn("新项目", self.book.projects())
        with patch(
            "docui.messagebox.askyesno",
            side_effect=lambda *a, **k: self.write({}) or True,
        ):
            self.assertTrue(confirm_import(None, self.mem, self.path, False))
        self.assertIn("新项目", self.book.projects())
        self.assertIn("原项目", self.book.projects())
        self.assertFalse(self.links.needs_binding(self.scene.key))

    def test_failure_after_removing_bindings_rolls_back(self):
        self.mem.db.execute("""CREATE TRIGGER stop BEFORE INSERT ON echo_people
            BEGIN SELECT RAISE(ABORT, 'abort'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.mem.load(self.path, True)
        self.assertTrue(self.mem.items("原项目"))
        self.assertTrue(self.links.paused(self.scene.key))
        self.assertFalse(self.links.needs_binding(self.scene.key))

    def test_invalid_empty_containers_cannot_clear_local_data(self):
        for value in ({}, "", False):
            self.write({"version": 1, "events": value, "settings": []})
            with self.assertRaises(ValueError):
                self.mem.load(self.path, True)
            self.assertTrue(self.mem.items("原项目"))

    def test_legacy(self):
        self.write({"version": 1, "events": [], "settings": []})
        self.mem.load(self.path, True)
        self.assertFalse(self.mem.items())
        self.assertTrue(self.links.paused(self.scene.key))

    def test_export_transaction(self):
        with patch.object(self.mem.lib, "dump", wraps=self.mem.lib.dump) as dump:
            self.mem.db.execute("BEGIN IMMEDIATE")
            self.mem.save(self.path.with_name("other.json"))
            self.assertTrue(self.mem.db.in_transaction)
            dump.assert_called_once()
            self.mem.db.rollback()
