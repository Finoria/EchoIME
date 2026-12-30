import tempfile
import tkinter as tk
import unittest
from pathlib import Path

from center import SAMPLE, Center, app_logo


class CenterTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp_name = tmp.name
        r = tk.Tk()
        r.withdraw()
        self.app = Center(r, Path(tmp.name) / "test.db")
        r.update_idletasks()
        self.addCleanup(self.app.close)
        self.addCleanup(r.update_idletasks)

    def test_daily_and_preview_use_distinct_echo_marks(self):
        preview = self.app.logo
        daily = app_logo(self.app.r, preview=False)
        for mark in (daily, preview):
            self.assertIsNotNone(mark)
            self.assertEqual((mark.width(), mark.height()), (36, 36))
            self.assertTrue(mark.transparency_get(0, 0))
        self.assertNotEqual(daily.get(18, 2), preview.get(18, 2))

    def choose(self, i, n):
        a = self.app
        b = a.mini.buttons[i]
        m = b.nametowidget(b["menu"])
        a.mini.populate(i, m)
        m.invoke(n)

    def select_contact_for_deletion(self):
        a = self.app
        project = a.project.get()
        space = a.book.add(project, "小林")
        a.mem.learn(space, "lin", "林")
        a.person.set("小林")
        a.sync()
        return project, space

    def test_drop_person_switch_preserves_both_people(self):
        from unittest.mock import patch

        a = self.app
        project, space = self.select_contact_for_deletion()
        other = a.book.add(project, "小周")

        def switch(*args, **kwargs):
            a.person.set("小周")
            a.sync()
            return True

        with patch("center.messagebox.askyesno", side_effect=switch):
            a.drop_person()
        self.assertEqual(a.route.space, other)
        self.assertEqual(a.book.people(project), {"小林": space, "小周": other})
        self.assertIn("重新确认", a.note.cget("text"))

    def test_drop_person_same_name_recreated(self):
        from unittest.mock import patch

        a = self.app
        project, space = self.select_contact_for_deletion()

        def replace(*args, **kwargs):
            a.book.remove(project, space)
            a.book.add(project, "小林")
            a.sync()
            return True

        with patch("center.messagebox.askyesno", side_effect=replace):
            a.drop_person()
        new = a.book.people(project)["小林"]
        self.assertNotEqual(new, space)
        self.assertEqual(a.route.space, new)

    def test_drop_person_external_replacement_leaves_stale_contact(self):
        from unittest.mock import patch

        from memory import Memory
        from spaces import Directory

        a = self.app
        project, space = self.select_contact_for_deletion()
        other = Memory(Path(self.tmp_name) / "test.db")
        self.addCleanup(other.close)
        book = Directory(other)

        def replace(*args, **kwargs):
            book.remove(project, space)
            book.add(project, "小林")
            return True

        with patch("center.messagebox.askyesno", side_effect=replace):
            a.drop_person()
        self.assertFalse(a.route.space)
        self.assertNotEqual(a.book.people(project)["小林"], space)
        self.assertIn("重新确认", a.note.cget("text"))

    def test_drop_person_restore_invalidates_confirmation(self):
        from unittest.mock import patch

        a = self.app
        project, space = self.select_contact_for_deletion()
        backup = Path(self.tmp_name) / "contact.json"
        a.mem.save(backup)

        def restore(*args, **kwargs):
            a.mem.load(backup, replace=True)
            return True

        with patch("center.messagebox.askyesno", side_effect=restore):
            a.drop_person()
        self.assertEqual(a.book.people(project)["小林"], space)
        self.assertTrue(a.mem.items(space))
        self.assertIn("重新确认", a.note.cget("text"))

    def test_drop_person_failure_cancel_and_retry(self):
        from unittest.mock import patch

        a = self.app
        project, space = self.select_contact_for_deletion()
        a.mem.learn(project, "wo", "我")
        with patch("center.messagebox.askyesno", return_value=False):
            a.drop_person()
        self.assertEqual(a.route.space, space)
        a.mem.db.execute(
            "CREATE TEMP TRIGGER fail_remove BEFORE DELETE ON events "
            "BEGIN SELECT RAISE(ABORT,'synthetic failure'); END"
        )
        with patch("center.messagebox.askyesno", return_value=True) as confirm:
            a.drop_person()
            self.assertEqual(confirm.call_args.kwargs["default"], "no")
            self.assertEqual(a.route.space, space)
            self.assertEqual(a.book.people(project)["小林"], space)
            self.assertTrue(a.mem.items(space))
            self.assertIn("失败", a.note.cget("text"))
            a.mem.db.execute("DROP TRIGGER fail_remove")
            a.drop_person()
        self.assertFalse(a.route.space)
        self.assertFalse(a.book.people(project))
        self.assertFalse(a.mem.items(space))
        self.assertTrue(a.mem.items(project))
        self.assertIn("已删除", a.note.cget("text"))

    def test_management_rejects_switched_target(self):
        from unittest.mock import Mock, patch

        from adapt import Store
        from spaces import Route

        a = self.app
        Store(a.mem.db, a.mem.clock)
        original = a.route

        def switch(*args, **kwargs):
            a.route = Route("其他项目")
            return True

        for action in ("clear", "rollback"):
            with self.subTest(action=action), patch.object(a, "host", Mock()) as host:
                a.route = original
                with patch("center.messagebox.askyesno", side_effect=switch):
                    a.manage(action)
                host.commands.put.assert_not_called()
                host.request_management.assert_not_called()
                self.assertIn("重新确认", a.note.cget("text"))
        a.route = original

    def test_management_round_trip_during_confirmation(self):
        from unittest.mock import Mock, patch

        from adapt import Store

        a = self.app
        Store(a.mem.db, a.mem.clock)
        a.book.add(a.route.project, "小周")

        def switch(*args, **kwargs):
            for person in ("小周", "未选择"):
                a.person.set(person)
                a.sync()
            return True

        for op in ("clear", "rollback"):
            with patch.object(a, "host", Mock()) as host:
                with patch("center.messagebox.askyesno", side_effect=switch):
                    a.manage(op)
                host.request_management.assert_not_called()
                self.assertIn("重新确认", a.note.cget("text"))

    def test_management_reports_actual_outcome(self):
        from concurrent.futures import Future
        from unittest.mock import Mock, patch

        from adapt import Store

        a = self.app
        Store(a.mem.db, a.mem.clock)
        with (
            patch.object(a, "host", Mock()) as host,
            patch("center.messagebox.askyesno", return_value=True),
        ):
            host.stop.is_set.return_value = False
            for outcome, message in (
                ("failed", "失败"),
                ("changed", "重新确认"),
                ("empty", "没有可回退"),
                ("unavailable", "不可用"),
                ("done", "已清除"),
            ):
                result = host.request_management.return_value = Future()
                a.manage("rollback" if outcome == "empty" else "clear")
                a.check_management()
                self.assertIn("正在处理", a.note.cget("text"))
                result.set_result(outcome)
                a.check_management()
                self.assertIn(message, a.note.cget("text"))
                self.assertIsNone(a.pending_management)

    def test_manage_all_software_bindings(self):
        from tkinter import ttk
        from unittest.mock import Mock, patch

        def children(w):
            for child in w.winfo_children():
                yield child
                yield from children(child)

        a = self.app
        a.open(5)
        lib = a.mem.lib
        a.book.create("另一项目")
        app = "z" * 96 + ".exe"
        lib.bind(app, "另一项目")
        lib.bind("Code.exe", "试用")
        a.manage_apps()
        w = a.r.grab_current()
        controls = list(children(w))
        rows = next(c for c in controls if isinstance(c, ttk.Treeview))
        search = next(c for c in controls if isinstance(c, tk.Entry))
        buttons = {c["text"]: c for c in controls if isinstance(c, tk.Button)}
        self.assertEqual(len(rows.get_children()), 2)
        search.insert(0, "另一")
        (row,) = rows.get_children()
        rows.selection_set(row)
        a.r.update()
        with (
            patch.object(a, "host", Mock()) as host,
            patch("center.messagebox.askyesno", side_effect=[False, True, True, True]),
        ):
            buttons["改绑到当前项目"].invoke()
            self.assertEqual(lib.resolve(app=app), ["另一项目"])
            host.binding_changed.assert_not_called()
            buttons["改绑到当前项目"].invoke()
            self.assertEqual(lib.resolve(app=app), ["试用"])
            self.assertFalse(rows.get_children())
            host.binding_changed.assert_called_once_with(app)
            search.delete(0, "end")
            search.insert(0, "ZZZ")
            rows.selection_set(rows.get_children()[0])
            a.r.update()
            lib.bind(app, "另一项目")
            with patch("center.messagebox.showwarning") as warn:
                buttons["解除绑定"].invoke()
                warn.assert_called_once()
            self.assertEqual(lib.resolve(app=app), ["另一项目"])
            rows.selection_set(rows.get_children()[0])
            a.r.update()
            buttons["解除绑定"].invoke()
            self.assertEqual(lib.bindings(), [("code.exe", "试用")])
            self.assertIn("另一项目", a.book.projects())
            buttons["完成"].invoke()

    def test_backup_panel(self):
        from unittest.mock import MagicMock, patch

        a = self.app
        path = Path(self.tmp_name) / "临时备份.json"
        a.book.create("备份项目")
        a.mem.learn("备份项目", "yiyi", "意义")
        a.private.set(True)
        a.excluded = {"demo.exe"}
        with patch.object(a, "host", MagicMock()) as host:
            a.backup_panel()
            panel = a.r.grab_current()
            self.assertIsNotNone(panel)
            with patch("center.filedialog.asksaveasfilename", return_value=str(path)):
                a.backup_action(panel, "save")
            self.assertTrue(path.is_file())
            a.book.create("后来项目")
            a.backup_panel()
            panel = a.r.grab_current()
            with (
                patch("center.filedialog.askopenfilename", return_value=str(path)),
                patch("docui.messagebox.askyesno", side_effect=[False, True]),
            ):
                a.backup_action(panel, "restore")
                self.assertTrue(panel.winfo_exists())
                self.assertIn("后来项目", a.book.projects())
                a.backup_action(panel, "restore")
            self.assertNotIn("后来项目", a.book.projects())
            self.assertTrue(a.mem.items("备份项目"))
            self.assertEqual(a.route.project, "试用")
            host.policy.update.assert_called_with(True, {"demo.exe"}, a.counting.get())

    def test_switch_off_releases_preview_models_and_saves_preference(self):
        from unittest.mock import Mock

        from echo_dual import Background

        a = self.app
        writer, fast = Mock(), Mock()
        a.engine = Background(lambda: fast, factory=lambda: writer)
        a.engine.warmup().result(2)
        a.engine.pool.submit(a.engine._ready).result(2)
        a.ai.set(False)
        a.save()
        a.engine.pool.submit(lambda: None).result(2)
        writer.close.assert_called_once()
        fast.close.assert_called_once()
        self.assertEqual(a.book.config()["ai"], "0")
        self.assertFalse(a.tails)
        self.assertEqual(a.terms[0], "我今天")

    def test_feedback_dialog_example_and_filter(self):
        from unittest.mock import patch

        from center import FeedbackDialog
        from feedback import Signal

        a = self.app
        a.mem.feedback.add("试用", "", Signal("采纳", tail=2))
        saved = a.mem.feedback.dump()
        dialog = FeedbackDialog(a)
        self.assertEqual(len(dialog.tree.get_children()), 1)
        dialog.sample()
        dialog.kind.set("同音纠正")
        dialog.filter()
        dialog.select_all()
        self.assertEqual(len(dialog.tree.selection()), 3)
        self.assertIn("净次数 3 → 0", dialog.detail["text"])
        self.assertIn("精简 → 精简", dialog.detail["text"])
        with patch("center.messagebox.askyesno", side_effect=[False, True]):
            dialog.remove()
            self.assertEqual(len(dialog.example), 9)
            dialog.remove()
        self.assertEqual(len(dialog.example), 6)
        dialog.kind.set("跳过")
        dialog.filter()
        dialog.select_all()
        self.assertIn("精简 → 均衡", dialog.detail["text"])
        dialog.window.destroy()
        self.assertEqual(a.mem.feedback.dump(), saved)
        self.assertFalse(a.correct.get())

    def test_feedback_dialog_uses_only_selected_scope(self):
        from unittest.mock import patch

        from center import FeedbackDialog
        from feedback import Signal

        a = self.app
        for role in ("", "甲", "乙"):
            a.mem.feedback.add("试用", role, Signal("跳过", tail=1))
        dialog = FeedbackDialog(a)
        dialog.role.set("角色 · 甲")
        dialog.filter()
        dialog.select_all()
        with patch("center.messagebox.askyesno", return_value=True):
            dialog.remove()
        self.assertEqual({row[1] for row in a.mem.feedback.rows("试用")}, {"", "乙"})
        self.assertFalse(dialog.tree.selection())
        dialog.window.destroy()

    def test_adaptive_tab(self):
        from feedback import Signal
        from predict import Predictor
        from test_prediction import Fake

        a = self.app
        a.clear()
        a.mode.set("自适应")
        a.follow.set(True)
        a.correct.set(True)
        for _ in range(6):
            a.mem.feedback.add(a.route.project, "", Signal("跳过", tail=1))
        model = Fake()
        model.release.set()
        a.engine = Predictor(lambda: model)
        a.raw.set("yiyi")
        a.r.after_cancel(a.job)
        a.lookup()
        a.engine.pending.result(timeout=2)
        a.r.after_cancel(a.poll)
        a.receive()
        word = a.terms[0]
        self.assertEqual(a.tails, [])
        self.assertIn("选词后再提示", a.example_status.cget("text"))
        a.tab()
        self.assertEqual(a.result.get(), word)
        a.engine.pending.result(timeout=2)
        a.r.after_cancel(a.poll)
        a.receive(word)
        self.assertEqual(a.tails, ["回答"])
        a.tab()
        self.assertEqual(a.result.get(), word + "回答")
        self.assertEqual(len(a.mem.feedback.dump()), 6)

    def test_role_switch_clears_only_tail(self):
        a = self.app
        a.clear()
        a.toggle_sources()
        a.trace.status = "角色口癖 · 文档补全"
        a.trace.count = 2
        a.commit("先别", ["急"])
        self.assertIn("文档口癖", a.source_note.cget("text"))
        a.role.set("乙")
        a.sync()
        self.assertEqual(a.result.get(), "先别")
        self.assertFalse(a.tails)
        self.assertFalse(a.trace.status)
        self.assertNotIn("文档口癖", a.source_note.cget("text"))

    def test_source_panel(self):
        from predict import Predictor
        from test_prediction import Fake

        a = self.app
        a.toggle_sources()

        def rows():
            return [
                a.source_rows.item(k, "values") for k in a.source_rows.get_children()
            ]

        self.assertEqual(len(rows()), 6)
        self.assertIn("固定示例", rows()[0][2])
        a.tab()
        self.assertIn("2 / 3", a.source_note.cget("text"))
        a.clear()
        a.mem.learn(a.route.project, "yiyi", "意义")
        model = Fake()
        model.release.set()
        a.engine = Predictor(lambda: model)
        a.raw.set("yiyi")
        a.r.after_cancel(a.job)
        a.lookup()
        a.engine.pending.result(timeout=2)
        a.r.after_cancel(a.poll)
        a.receive()
        self.assertEqual([r[0] for r in rows()], a.terms[:6])
        self.assertIn("言泉评分", rows()[0][2])
        self.assertIn("项目词库", a.trace.sources["意义"])
        self.assertIn("言泉短续写", a.source_note.cget("text"))
        self.assertGreater(len(a.terms), 6)
        a.turn(1)
        self.assertEqual([r[0] for r in rows()], a.terms[6:12])
        a.turn(-1)
        expected = "".join(a.tails)
        a.tab()
        self.assertEqual(rows(), [])
        self.assertFalse(a.trace.sources)
        self.assertIn("言泉短续写", a.source_note.cget("text"))
        while a.tails:
            a.tab()
        self.assertEqual(a.result.get(), expected)
        a.private.set(True)
        a.apply_policy()
        self.assertIn("无痕", a.source_note.cget("text"))
        self.assertFalse(rows())
        self.assertFalse(a.trace.initial)

    def test_word_sources_dialog(self):
        from tkinter import ttk
        from unittest.mock import patch

        def widgets(parent):
            for child in parent.winfo_children():
                yield child
                yield from widgets(child)

        a = self.app
        a.book.add("试用", "甲")
        a.person.set("甲")
        a.sync()
        a.clear()
        a.commit("先别", ["急"])
        for private in (False, True):
            key = (a.target(private), "yiyi", "异议")
            a.mem.learn(*key, "来源甲")
            a.mem.learn(*key, "来源乙")
            a.open(3 if private else 1)
            a.map[private]["tree"].selection_set("0")
            a.word_action(private, "来源明细")
            panel = a.r.grab_current()
            rows = next(w for w in widgets(panel) if isinstance(w, ttk.Treeview))
            first = next(
                k for k in rows.get_children() if rows.set(k, "来源") == "来源甲"
            )
            rows.selection_set(first)
            remove = next(
                w
                for w in widgets(panel)
                if isinstance(w, tk.Button) and w["text"] == "撤销选中来源"
            )
            with patch("center.messagebox.askyesno", side_effect=[False, True]):
                remove.invoke()
                self.assertEqual(len(a.mem.word_history(key).events), 2)
                remove.invoke()
            self.assertFalse(panel.winfo_exists())
            self.assertEqual(list(a.mem.word_history(key).sources()), ["来源乙"])
            self.assertFalse(a.tails)
        self.assertEqual(len(a.mem.items()), 2)

    def test_shared_preference_actions_drop_preview_only_after_confirmation(self):
        from unittest.mock import patch

        from habits import remember

        a = self.app
        a.clear()
        a.common.set(True)
        a.configure_scenes()
        remember(a.mem, "来源", "yiyi", "异议")
        a.commit("先别", ["急"])
        with patch("center.messagebox.askyesno", side_effect=[False, True]):
            a.clear_common()
            self.assertEqual(a.tails, ["急"])
            a.clear_common()
        self.assertFalse(a.tails)
        a.commit("", ["急"])
        a.common.set(False)
        a.configure_scenes()
        self.assertFalse(a.tails)
        a.tab()
        self.assertEqual(a.result.get(), "先别")

    def test_external_preference_delete_blocks_preview_click_and_tab(self):
        from habits import remember
        from layers import clear
        from memory import Memory

        a = self.app
        a.clear()
        a.common.set(True)
        other = Memory(Path(self.tmp_name) / "test.db")
        self.addCleanup(other.close)
        for action in (a.tab, lambda: a.accept(1)):
            remember(other, "来源", "yiyi", "异议")
            a.commit("", ["过期建议"])
            clear(other.db, a.route, "common")
            action()
            self.assertEqual(a.result.get(), "")
            self.assertFalse(a.tails)

    def test_deleted_preference_drops_pending_preview_and_keeps_pinyin(self):
        from habits import remember
        from layers import clear
        from predict import Predictor
        from test_prediction import Fake

        a = self.app
        a.clear()
        a.common.set(True)
        remember(a.mem, "来源", "yiyi", "异议")
        model = Fake()
        model.release.set()
        a.engine = Predictor(lambda: model)
        a.raw.set("yiyi")
        a.r.after_cancel(a.job)
        a.lookup()
        a.engine.pending.result(timeout=2)
        a.r.after_cancel(a.poll)
        clear(a.mem.db, a.route, "common")
        a.receive()
        self.assertFalse(a.terms)
        self.assertFalse(a.tails)
        self.assertEqual(a.raw.get(), "yiyi")
        self.assertIsNotNone(a.job)

    def test_preview_digit_after_external_forget_requires_new_selection(self):
        from memory import Memory

        a = self.app
        a.clear()
        a.ai.set(False)
        key = (a.route.project, "yiyi", "意仪")
        a.mem.learn(*key)
        a.raw.set("yiyi")
        a.r.after_cancel(a.job)
        a.lookup()
        self.assertIn("意仪", a.terms)
        other = Memory(Path(self.tmp_name) / "test.db")
        self.addCleanup(other.close)
        other.forget(key)
        a.pick(a.terms.index("意仪"))
        self.assertEqual(a.raw.get(), "yiyi")
        self.assertEqual(a.result.get(), "")
        self.assertFalse(a.terms)
        a.r.after_cancel(a.job)
        a.lookup()
        self.assertNotIn("意仪", a.terms)
        expected = a.terms[0]
        a.pick(0)
        self.assertEqual(a.result.get(), expected)

    def test_forget_discards_preview_tail(self):
        from unittest.mock import patch

        a = self.app
        a.clear()
        a.commit("先别", ["急"])
        a.mem.learn(a.route.project, "yiyi", "异议")
        a.open(1)
        d = a.map[False]
        d["tree"].selection_set("0")
        with patch("center.messagebox.askyesno", return_value=True):
            a.word_action(False, "忘掉")
        self.assertFalse(a.tails)
        self.assertEqual(a.result.get(), "先别")
        self.assertFalse(a.mem.items())

    def test_switch(self):
        a = self.app
        p = a.book.create("脚本")
        a.book.add(p, "甲")
        a.book.add(p, "乙")
        self.choose(0, 1)
        self.assertEqual(a.route.project, p)
        a.open(3)
        for i, name in enumerate(["林溪遥", "林熙瑶"], 1):
            self.choose(1, i)
            self.assertFalse(a.map[True]["rows"])
            a.map[True]["word"].set(name)
            a.map[True]["py"].set("linxiyao")
            a.add_word(True)
            self.assertEqual(a.map[True]["rows"][0].word, name)
        self.choose(1, 1)
        self.assertEqual([x.word for x in a.map[True]["rows"]], ["林溪遥"])
        route = a.route
        a.mem.lib.bind("notepad.exe", "试用")
        self.assertEqual(route.resolve(a.mem.lib, "notepad.exe").target, "试用")
        self.choose(0, 0)
        self.assertEqual(a.route.target, "试用")
        self.assertEqual(a.person.get(), "未选择")
        self.assertTrue(a.book.remove(p, route.space))
        self.assertEqual(route.resolve(a.mem.lib, "").target, p)
        self.assertFalse(a.mem.items(route.space))
        self.assertEqual(len(a.book.people(p)), 1)

    def test_stale_document_preview_reports_conflict(self):
        a = self.app
        a.open(2)
        d = a.docs
        d.start([SAMPLE])
        d.future.result(timeout=10)
        a.r.after_cancel(d.timer)
        d.poll()
        a.mem.lib.apply("试用", d.preview)
        saved = a.mem.lib.dump()
        d.preview[0].terms.pop()
        d.apply()
        self.assertIn("未写入", d.info.cget("text"))
        self.assertFalse(d.preview)
        self.assertEqual(a.mem.lib.dump(), saved)

    def test_reanalyze_excluded_word_without_removing_source(self):
        a = self.app
        a.open(2)
        d = a.docs

        def finish():
            d.future.result(timeout=10)
            a.r.after_cancel(d.timer)
            d.poll()

        d.start([SAMPLE])
        finish()
        idx = next(i for i, row in enumerate(d.entries) if row[1] == "栖雾港")
        d.words.selection_set(str(idx))
        d.exclude()
        d.apply()
        saved = a.mem.lib.dump()
        d.start([SAMPLE])
        finish()
        self.assertFalse(d.preview)
        d.reanalyze()
        finish()
        self.assertIn("新增", d.summary.cget("text"))
        idx = next(i for i, row in enumerate(d.entries) if row[1] == "栖雾港")
        self.assertIn("＋", d.words.item(str(idx), "values")[0])
        d.invalidate()
        self.assertEqual(a.mem.lib.dump(), saved)
        d.reanalyze()
        finish()
        d.apply()
        self.assertIn("栖雾港", a.mem.lib.weights("试用", "qiwugang", ""))
        self.assertEqual(len(a.mem.lib.list("试用")), 1)

    def test_document_removal_preview_and_skip(self):
        from unittest.mock import patch

        from extract import Document

        a = self.app
        a.open(2)
        d = a.docs
        d.start([SAMPLE])
        d.future.result(timeout=10)
        a.r.after_cancel(d.timer)
        d.poll()
        d.apply()
        saved = a.mem.lib.dump()
        d.reanalyze()
        d.future.result(timeout=10)
        a.r.after_cancel(d.timer)
        d.poll()
        idx = next(i for i, row in enumerate(d.entries) if row[1] == "栖雾港")
        d.words.selection_set(str(idx))
        d.exclude()
        removed = next(
            i
            for i in d.words.get_children()
            if d.words.item(i, "values")[0] == "－ 栖雾港"
        )
        d.words.selection_set(removed)
        before = list(d.entries)
        d.exclude()
        self.assertEqual(before, d.entries)
        with patch("docui.messagebox.askyesno", return_value=False) as ask:
            d.apply()
            self.assertIn("移除", ask.call_args.args[1])
        self.assertEqual(saved, a.mem.lib.dump())
        self.assertTrue(d.preview)
        d.preview.append(
            Document("f" * 64, "新稿.md", "e" * 64, {}, [("xing", "星", "", "专名", 2)])
        )
        d.refresh()
        d.skip_document()
        self.assertEqual([doc.name for doc in d.preview], ["新稿.md"])
        with patch("docui.messagebox.askyesno") as confirm:
            d.apply()
            confirm.assert_not_called()
        self.assertFalse(d.preview)
        self.assertIn("栖雾港", a.mem.lib.weights("试用", "qiwugang", ""))
        self.assertIn("星", a.mem.lib.weights("试用", "xing", ""))

    def test_reanalyze_rejects_different_file_before_read(self):
        from unittest.mock import patch

        from extract import Document, file_id

        a = self.app
        path = Path(self.tmp_name) / "原稿.md"
        a.mem.lib.apply("试用", [Document(file_id(path), path.name, "a" * 64, {}, [])])
        a.open(2)
        d = a.docs
        with (
            patch("docui.filedialog.askopenfilename", return_value=str(SAMPLE)),
            patch.object(d.pool, "submit") as submit,
        ):
            d.reanalyze()
            submit.assert_not_called()
        self.assertIn("路径不匹配", d.info.cget("text"))

    def test_docs(self):
        a = self.app
        a.open(2)
        d = a.docs
        d.start([SAMPLE])
        d.future.result(timeout=10)
        a.r.after_cancel(d.timer)
        d.poll()
        self.assertTrue(d.preview)
        d.apply()
        self.assertTrue(a.book.roles("试用"))
        self.assertFalse(a.route.space)

    def test_restart_switches(self):
        # Use the same disk file but new UI instances, including explicit opt-out.
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "prefs.db"
            load_mode = "按需加载"
            prev = (False, False, True)
            for context, names, follow in [
                (True, True, True),
                (False, True, False),
                (True, False, True),
                (False, False, False),
                (False, False, True),
            ]:
                frame = tk.Toplevel(self.app.r)
                frame.withdraw()
                ui = Center(frame, path)
                try:
                    self.assertEqual(
                        (ui.context_enabled.get(), ui.names.get(), ui.follow.get()),
                        prev,
                    )
                    self.assertFalse(ui.learn.get())
                    ui.context_enabled.set(context)
                    ui.names.set(names)
                    ui.learn.set(True)
                    ui.configure()
                    self.assertEqual(ui.load_mode.get(), load_mode)
                    load_mode = "启动预热" if follow else "空闲释放"
                    ui.load_mode.set(load_mode)
                    ui.follow.set(follow)
                    ui.save()
                    ui.ai.set(False)
                    ui.save()
                    ui.ai.set(True)
                    ui.save()
                    prev = context, names, follow
                finally:
                    frame.update_idletasks()
                    ui.close()

    def test_post_commit(self):
        a = self.app
        a.pick(0)
        self.assertEqual(a.result.get(), "我今天")
        self.assertFalse(a.terms)
        self.assertEqual(a.tails, ["早上", "去了一趟公司"])
        a.tab()
        self.assertEqual(a.result.get(), "我今天早上")
        a.commit("")
        self.assertIsNone(a.tab())
        a.reset()
        a.follow.set(False)
        a.pick(0)
        self.assertEqual(a.result.get(), "我今天")
        self.assertFalse(a.tails)

    def test_follow_only_negotiated_for_new_clients(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        from broker import Host

        h = SimpleNamespace(
            learning=None,
            ai=True,
            follow=True,
            style=(0, 12, 0),
            candidate_limit=Host.candidate_limit,
        )
        with patch("broker.reply", return_value=True) as send:
            for seq, enabled, expected in [
                ("081", True, "F:0120"),
                ("091", True, "F*:0120"),
                ("092", False, "F:0120"),
            ]:
                h.follow = enabled
                Host.show(h, 1, seq, "F", "wo", ["我"])
                self.assertEqual(send.call_args.args[2], expected)
            Host.show(h, 1, "091", "F", "yu", ["于"] * 60)
            self.assertEqual(len(send.call_args.args[4]), 18)

    def test_privacy_stats(self):
        a = self.app
        a.open(7)
        a.app_name.set(r"C:\Windows\Notepad.exe")
        a.add_exclusion()
        self.assertEqual(a.book.config()["excluded"], "notepad.exe")
        a.ex_list.selection_set(0)
        a.remove_exclusion()
        self.assertFalse(a.excluded)
        a.names.set(True)
        a.context_enabled.set(True)
        a.learn.set(True)
        a.mini.toggle_private()
        self.assertFalse(a.learn.get())
        self.assertTrue(a.private.get())
        self.assertEqual(a.book.config()["private"], "1")
        self.assertFalse(a.tails)
        a.mini.toggle_private()
        self.assertTrue(a.names.get() and a.context_enabled.get())
        a.open(6)
        a.activity.begin(2, "0101")
        for m in ("#O", "#0,3,0", "#2,2,2"):
            a.activity.record(2, "0101", m)
        a.activity.flush(a.mem.db)
        a.period.set("近 30 天")
        a.update_stats()
        self.assertEqual(
            [x["text"] for x in a.metrics], ["5", "100.0%", "1", "100.0%", "1 / 1", "2"]
        )
        a.counting.set(False)
        a.apply_policy()
        self.assertEqual(a.book.config()["counting"], "0")

    def test_task_home_round_trip_keeps_typing_and_sources(self):
        a = self.app
        self.assertTrue(a.home_active)
        self.assertFalse(a.side.winfo_manager())
        self.assertEqual(a.raw.get(), "wojt")
        self.assertTrue(a.r.bind("<Control-Key-0>"))
        for n in range(9):
            self.assertTrue(a.r.bind(f"<Control-Key-{n + 1}>"))
        a.tab()
        a.dashboard.all.invoke()
        self.assertFalse(a.home_active)
        self.assertEqual(a.side.winfo_manager(), "pack")
        for n in range(9):
            a.open(n)
            self.assertEqual(a.current, n)
        a.back.invoke()
        self.assertEqual(a.result.get(), "我今天")
        self.assertEqual(a.tails, ["早上", "去了一趟公司"])
        a.toggle_sources()
        self.assertFalse(a.home_active)
        self.assertTrue(a.show_sources.get())
        self.assertEqual(a.details.winfo_manager(), "pack")
        a.back.invoke()
        self.assertFalse(a.show_sources.get())
        self.assertFalse(a.shortcuts.winfo_manager())
        self.assertFalse(a.details.winfo_manager())
        a.tab()
        a.tab()
        self.assertEqual(a.result.get(), "我今天早上去了一趟公司")
        a.clear()
        a.raw.set("yiyi")
        job = a.job
        a.open(1)
        a.show_home()
        self.assertEqual(a.raw.get(), "yiyi")
        self.assertEqual(a.job, job)

    def test_home_project_and_object_are_shared_with_full_pages(self):
        a = self.app
        p = a.book.create("花店")
        identity = a.book.add(p, "店长")
        selector, contact = a.dashboard.selects
        selector.set(p)
        a.change_project()
        self.assertTrue(a.home_active)
        self.assertEqual(a.projects.get(), p)
        contact.set("店长")
        a.sync()
        self.assertIn("店长", a.dashboard.state.scope)
        self.assertEqual(a.route.space, identity)
        self.assertIn("店长", a.mini.caption["text"])
        a.open(3)
        self.assertEqual(a.people.get(), "店长")
        a.role.set("花匠")
        a.sync()
        a.show_home()
        self.assertIn("花匠", a.dashboard.source["text"])
        self.choose(0, 0)
        self.assertEqual(a.project.get(), "试用")
        self.assertEqual(a.person.get(), "未选择")
        self.assertEqual(a.role.get(), "自动识别")
        self.assertNotIn("店长", a.dashboard.state.scope)

    def test_live_example_uses_normal_pipeline_and_respects_private(self):
        from unittest.mock import Mock

        a = self.app
        a.dashboard.private.invoke()
        self.assertTrue(a.private.get())
        a.lex = Mock()
        a.lex.basic.return_value = ("wo j t", ["例词"])
        a.live_button.invoke()
        self.assertFalse(a.demo)
        self.assertTrue(a.home_active)
        self.assertFalse(a.terms)
        a.r.after_cancel(a.job)
        a.lookup()
        a.lex.basic.assert_called_once_with("wojt")
        self.assertEqual(a.terms, ["例词"])
        self.assertIsNone(a.engine)
        self.assertFalse(a.tails)
        a.reset()
        self.assertTrue(a.demo)

    def test_home_repair_respects_privacy_and_saved_switches(self):
        a = self.app
        desk = a.dashboard
        a.follow.set(False)
        a.save()
        a.pick(0)
        self.assertEqual(a.tails, [])
        self.assertEqual(desk.state.issue, "follow")
        desk.main.invoke()
        self.assertEqual(a.book.config()["follow"], "1")
        self.assertEqual(a.result.get(), "我今天")
        self.assertEqual(a.tails, ["早上", "去了一趟公司"])
        a.ai.set(False)
        a.save()
        self.assertEqual(desk.state.issue, "ai")
        desk.private.invoke()
        self.assertEqual(desk.state.issue, "private")
        desk.main.invoke()
        self.assertEqual(a.current, 7)
        self.assertTrue(a.private.get())
        self.assertFalse(a.ai.get())
        a.mini.toggle_private()
        a.show_home()
        desk.main.invoke()
        self.assertEqual(a.book.config()["ai"], "1")
        self.assertTrue(a.follow.get() and a.ai.get())
        self.assertFalse(a.learn.get())
        self.assertIsNone(a.engine)

    def test_home_diagnosis_never_bypasses_an_exclusion(self):
        from broker import DisplayOverride
        from dashboard import view_for

        a = self.app
        a.excluded = {"chat.exe"}
        a.apply_policy()
        desk = a.dashboard
        bound = view_for(a, DisplayOverride("bound", "编辑部"))
        self.assertIn("编辑部", bound.scope)
        denied = view_for(a, DisplayOverride("excluded"))
        self.assertEqual(denied.issue, "excluded")
        self.assertNotIn("编辑部", denied.scope)
        desk.inspect()
        self.assertIn("1 款", desk.lines[1]["text"])
        desk.leave(7)
        self.assertEqual(a.current, 7)
        self.assertEqual(a.excluded, {"chat.exe"})
        self.assertIsNone(desk.dialog)
        a.show_home()
        a.ai.set(False)
        a.follow.set(False)
        a.save()
        # Simulate a setting changing between drawing and clicking.
        a.ai.set(True)
        desk.main.invoke()
        self.assertFalse(a.follow.get())

    def test_auto_override_shows_separate_manual_menus(self):
        from scenes import Active, identify
        from spaces import Route

        a = self.app
        a.book.add("试用", "常用对象")
        p = a.book.create("编辑部")
        other = a.book.add(p, "另一个人")
        a.auto.set(True)
        a.detected_scene = identify("qq", "合成标题")
        a.dashboard.refresh()
        self.assertEqual(a.dashboard.state.issue, "pending")
        a.detected = Active("qq.exe", 123, a.detected_scene, Route(p, other), 1)
        a.dashboard.refresh()
        self.assertIn("另一个人", a.dashboard.state.scope)
        self.assertIn("另一个人", a.mini.caption["text"])
        self.assertNotIn("合成标题", a.mini.caption["text"])
        self.assertIn("试用", a.mini.buttons[0]["text"])
        a.scene_paused = True
        a.dashboard.refresh()
        self.assertEqual(a.dashboard.state.issue, "paused")
        self.assertNotIn("另一个人", a.mini.caption["text"])
        self.choose(1, 1)
        self.assertFalse(a.auto.get())
        self.assertEqual(a.person.get(), "常用对象")
        self.assertEqual(a.project.get(), "试用")
        self.assertNotEqual(a.route.space, other)

    def test_expandable_toolbar_stays_on_screen_and_navigates(self):
        a = self.app
        m = a.mini
        m.w.attributes("-alpha", 0)
        a.r.attributes("-alpha", 0)
        a.dashboard.pin.invoke()
        a.r.update()
        m.place(99999, 99999)
        a.r.update()
        origin = (m.w.winfo_x(), m.w.winfo_y())
        initial = m.w.winfo_reqheight()
        m.expand.invoke()
        a.r.update()
        self.assertTrue(m.expanded)
        self.assertGreater(m.w.winfo_reqheight(), initial)
        self.assertLessEqual(
            m.w.winfo_y() + m.w.winfo_height(), m.w.winfo_screenheight()
        )
        m.shortcuts[1].invoke()
        self.assertEqual(a.current, 1)
        m.shortcuts[3].invoke()
        self.assertEqual(a.current, 3)
        m.shortcuts[8].invoke()
        self.assertEqual(a.current, 8)
        m.expand.invoke()
        self.assertFalse(m.expanded)
        a.r.update()
        self.assertEqual((m.w.winfo_x(), m.w.winfo_y()), origin)
        m.hide()
        self.assertFalse(m.enabled.get())
        self.assertFalse(a.closed)
        self.assertEqual(a.book.config()["mini"], "0")

    def test_preview(self):
        a = self.app
        a.tab()
        self.assertEqual(a.result.get(), "我今天")
        a.accept(2)
        self.assertEqual(a.result.get(), "我今天早上去了一趟公司")
        a.mini.enabled.set(True)
        a.mini.toggle()
        a.r.update_idletasks()
        self.assertTrue(a.mini.w.winfo_viewable())
        self.assertTrue(a.mini.w.attributes("-topmost"))
        a.mini.hide()
        self.assertEqual(a.book.config()["mini"], "0")
        with self.assertRaises(ValueError):
            a.book.create(" ~echo.person.fake")
