"""Synthetic persona and version checks. Never load user profiles."""

import json
import tempfile
import tkinter as tk
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

import expression as ex
import voice
from center import Center
from memory import Memory
from predict import Predictor
from spaces import Directory


class Fake:
    def score(self, before, words):
        return {"好": -0.2, "号": -4}

    def close(self):
        pass


class Tests(unittest.TestCase):
    def setUp(self):
        self.mem = Memory()
        self.addCleanup(self.mem.close)
        self.db = self.mem.db
        self.base = voice.preset("轻快同伴")
        self.role = voice.preset("好奇搭档")
        ex.save(self.db, "A", self.base)

    def test_mix(self):
        for n in (0, 10, 40, 60, 90, 100):
            voice.apply(self.db, "A", self.role, n)
            p = ex.load(self.db, "A")
            self.assertEqual(p.tail("", "好"), "呀！" if n < 50 else "啊～")
            self.assertEqual(voice.valid(asdict(p)), p)
            self.assertEqual(voice.components(self.db, "A")[0], self.base)
        voice.apply(self.db, "A", self.role, 0)
        self.assertEqual(ex.load(self.db, "A"), self.base)
        self.assertIsNone(voice.components(self.db, "A")[1])

    def test_versions(self):
        ex.toggle(self.db, "A", False)
        voice.apply(self.db, "A", self.role, 70)
        version = voice.versions(self.db, "A")[0][0]
        with self.assertRaises(ValueError):
            voice.restore(self.db, "B", version)
        voice.restore(self.db, "A", version)
        self.assertIsNone(ex.load(self.db, "A"))
        self.assertEqual(ex.load(self.db, "A", include_disabled=True), self.base)
        voice.restore(self.db, "A", voice.versions(self.db, "A")[0][0])
        self.assertEqual(voice.components(self.db, "A"), (self.base, self.role, 70))
        for n in range(11, 25):
            voice.apply(self.db, "A", self.role, n)
        self.assertEqual(len(voice.versions(self.db, "A")), 10)
        ex.erase(self.db, "A")
        self.assertFalse(voice.versions(self.db, "A"))
        self.assertFalse(self.db.execute("select * from echo_mix").fetchall())

    def test_remove(self):
        book = Directory(self.mem)
        k = book.add("A", "甲")
        ex.save(self.db, k, self.base)
        voice.apply(self.db, k, self.role, 45)
        book.remove("A", k)
        self.assertFalse(voice.versions(self.db, k))
        self.assertIsNone(voice.state(self.db, k))
        self.assertEqual(ex.load(self.db, "A"), self.base)

    def test_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "example.json"
            voice.write(dest, self.role)
            self.assertEqual(voice.read(dest), self.role)
            with self.assertRaises(FileExistsError):
                voice.write(dest, self.base)
            data = json.loads(dest.read_text(encoding="utf8"))
            self.assertEqual(set(data), {"format", "profile"})
            for extra in [
                {"name": "不允许"},
                {"starts": {"隐私": 2}},
                {"lines": True},
                {"marks": {"！": -1}},
                {"options": ["句式", "拒绝"]},
            ]:
                dest.write_text(
                    json.dumps({**data, "profile": {**data["profile"], **extra}}),
                    encoding="utf8",
                )
                with self.assertRaises(ValueError):
                    voice.read(dest)
            for raw in ['{"format":0,"format":1}', "x" * 33000]:
                dest.write_text(raw, encoding="utf8")
                with self.assertRaises(ValueError):
                    voice.read(dest)

    def test_order(self):
        p = Predictor(Fake)
        self.addCleanup(p.close)
        for style, extra in [(self.base, "呀！"), (self.role, "啊～")]:
            p.submit("", ["号", "好"], {}, profile=style)
            p.pending.result(3)
            order, parts, _ = p.poll()
            self.assertEqual(order, ["好", "号"])
            self.assertEqual(parts, ("好", extra))

    def test_style_changes_only_touch_the_active_scope(self):
        from spaces import Route, learning_epoch, prediction_epoch

        contact = Directory(self.mem).add("A", "对象")
        project = Route("A")
        person = Route("A", contact)

        def stamp(route):
            return prediction_epoch(self.db, route, style=True)

        initial = stamp(project)
        training = learning_epoch(self.db, "A")
        plain = prediction_epoch(self.db, project)
        ex.save(self.db, contact, self.role)
        self.assertEqual(stamp(project), initial)
        private = stamp(person)
        ex.toggle(self.db, "A", True)
        self.assertEqual(stamp(project), initial)
        ex.toggle(self.db, "A", False)
        ex.toggle(self.db, "A", True)
        self.assertNotEqual(stamp(project), initial)
        self.assertEqual(stamp(person), private)
        self.assertEqual(learning_epoch(self.db, "A"), training)
        self.assertEqual(prediction_epoch(self.db, project), plain)
        ex.erase(self.db, contact)
        self.assertNotEqual(stamp(person), private)

    def test_pausing_style_removes_only_preview_suffix(self):
        root = tk.Tk()
        root.withdraw()
        app = Center(root, ":memory:")
        try:
            ex.save(app.mem.db, app.route.target, self.base)
            app.clear()
            app.commit("好", ["呀！"])
            dialog = app.expression_settings()
            dialog.pause()
            self.assertFalse(app.tails)
            app.tab()
            self.assertEqual(app.result.get(), "好")
            dialog.close()
        finally:
            root.update_idletasks()
            app.close()

    def style_windows(self, *, blank=False):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = tk.Tk()
        root.withdraw()
        path = Path(folder.name) / "test.db"
        app = Center(root, path)
        self.addCleanup(app.close)
        self.addCleanup(root.update_idletasks)
        other = Memory(path)
        self.addCleanup(other.close)
        if blank:
            app.project.set(app.book.create("空项目"))
            app.change_project()
        else:
            ex.save(other.db, "试用", self.base)
        parent = app.expression_settings()
        self.addCleanup(parent.close)
        return parent, other

    def test_parallel_style_replacement_blocks_erase_and_pause(self):
        parent, other = self.style_windows()

        def replace(*_args, **_kw):
            ex.save(other.db, parent.scope, self.role)
            return True

        with patch("expression_ui.messagebox.askyesno", side_effect=replace):
            parent.erase()
        self.assertEqual(ex.load(other.db, parent.scope), self.role)
        parent.pause()
        self.assertEqual(ex.load(other.db, parent.scope), self.role)
        self.assertEqual(len(voice.versions(other.db, parent.scope)), 1)
        self.assertFalse(parent.db.in_transaction)

    def test_parallel_style_removal_cannot_be_undone_by_stale_save(self):
        parent, other = self.style_windows()
        parent.flags["标点"].set(False)

        def erase(*_args, **_kw):
            ex.erase(other.db, parent.scope)
            return True

        with patch("expression_ui.messagebox.askyesno", side_effect=erase):
            parent.save()
        self.assertIsNone(voice.state(other.db, parent.scope))
        self.assertFalse(voice.versions(other.db, parent.scope))

    def test_mix_confirmation_rechecks_after_pause_and_resume(self):
        parent, other = self.style_windows()
        dialog = parent.voices()
        self.addCleanup(dialog.close)
        dialog.name.set("好奇搭档")
        dialog.choose()
        dialog.ratio.set(90)

        def toggle(*_args, **_kw):
            ex.toggle(other.db, parent.scope, False)
            ex.toggle(other.db, parent.scope, True)
            return True

        with patch("voice_ui.messagebox.askyesno", side_effect=toggle):
            dialog.apply()
        self.assertEqual(ex.load(other.db, parent.scope), self.base)
        self.assertFalse(voice.versions(other.db, parent.scope))

    def test_empty_project_recreated_during_confirmation(self):
        parent, other = self.style_windows(blank=True)
        dialog = parent.voices()
        self.addCleanup(dialog.close)

        def recreate(*_args, **_kw):
            book = Directory(other)
            book.delete_project(parent.scope, book.deletion_preview(parent.scope))
            book.create(parent.scope)
            return True

        with patch("voice_ui.messagebox.askyesno", side_effect=recreate) as ask:
            dialog.use_base()
            ask.assert_called_once()
        self.assertIsNone(voice.state(other.db, parent.scope))

    def test_failed_mix_does_not_change_saved_version(self):
        parent, other = self.style_windows()

        def interrupted():
            voice.apply(parent.db, parent.scope, self.role, 80)
            raise ValueError("模拟写入失败")

        self.assertFalse(parent.apply_checked(parent.revision, interrupted))
        self.assertEqual(ex.load(other.db, parent.scope), self.base)
        self.assertFalse(voice.versions(other.db, parent.scope))

    def test_style_export_rechecks_before_writing(self):
        parent, other = self.style_windows()
        dialog = parent.voices()
        self.addCleanup(dialog.close)

        def choose(**_kw):
            ex.erase(other.db, parent.scope)
            return "unused.json"

        with (
            patch("voice_ui.messagebox.askyesno", return_value=True),
            patch("voice_ui.filedialog.asksaveasfilename", side_effect=choose),
            patch("voice_ui.voice.write") as write,
        ):
            dialog.export()
            write.assert_not_called()

    def test_ui(self):
        root = tk.Tk()
        root.withdraw()
        app = Center(root, ":memory:")
        try:
            app.open(4)
            parent = app.expression_settings()
            dlg = parent.voices()
            root.update_idletasks()
            self.assertLessEqual(dlg.w.winfo_reqheight(), root.winfo_screenheight())
            with patch("voice_ui.messagebox.askyesno", return_value=True):
                dlg.use_base()
                dlg.name.set("好奇搭档")
                dlg.choose()
                dlg.ratio.set(80)
                dlg.preview()
                dlg.apply()
                self.assertEqual(voice.components(dlg.db, dlg.scope)[2], 80)
                old = dlg.log.get_children()[0]
                parent.flags["标点"].set(False)
                parent.save()
                self.assertEqual(voice.components(dlg.db, dlg.scope)[2], 80)
                self.assertNotIn("标点", ex.load(dlg.db, dlg.scope).options)
                dlg.log.selection_set(old)
                dlg.restore()
                self.assertEqual(ex.load(dlg.db, dlg.scope), self.base)
            dlg.close()
            parent.close()
        finally:
            root.update_idletasks()
            app.close()
