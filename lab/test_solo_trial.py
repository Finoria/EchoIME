"""Run with python -m lab.test_solo_trial. All endpoints and settings isolated."""

import gc
import os
import sqlite3
import subprocess
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from queue import Queue
from threading import Event
from unittest.mock import patch

from lab.build_solo import DATA

if __name__ == "__main__":
    os.environ["ProgramW6432"] = str(DATA / "empty-program-files")

from lab import solo_trial as trial
from lab.solo_host import BASE, DB, BasicDictionary, SoloHost, SoloPredictor
from memory import Memory
from pipeline import query


@unittest.skipUnless(__name__ == "__main__", "isolated runner only")
class TrialTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNone(BASE)
        self.addCleanup(gc.collect)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        env = patch.dict(os.environ, {"LOCALAPPDATA": tmp.name})
        env.start()
        self.addCleanup(env.stop)

    def test_busy(self):
        with (
            patch.object(trial, "acquire_host", return_value=None),
            patch.object(trial.messagebox, "showinfo") as notice,
            patch.object(trial, "protections") as read,
            patch.object(trial, "SoloHost") as create,
        ):
            trial.main()
            notice.assert_called_once()
            read.assert_not_called()
            create.assert_not_called()

    def test_packaged_privacy(self):
        with (
            patch.object(trial, "packaged", return_value=True),
            patch.object(trial, "acquire_host", return_value=1),
            patch.object(trial, "close"),
            patch.object(trial.tk, "Tk"),
            patch.object(trial, "choose_storage", return_value="temp") as choose,
            patch.object(trial.messagebox, "showinfo") as notice,
            patch.object(trial, "protections") as read,
            patch.object(trial, "SoloHost"),
            patch.object(trial, "Trial") as ui,
        ):
            trial.main()
            read.assert_not_called()
            notice.assert_called_once()
            self.assertTrue(choose.call_args.kwargs["packaged"])
            self.assertEqual(ui.call_args.args[2:], (True, ()))

    def test_settings(self):
        path = self.folder / "temp.db"
        self.assertEqual(trial.protections(path), (False, ()))
        db = sqlite3.connect(path)
        db.execute("create table echo_settings(key,value)")
        db.executemany(
            "insert into echo_settings values(?,?)",
            [("private", "1"), ("excluded", "alpha.exe\nbeta.exe"), ("names", "1")],
        )
        db.commit()
        db.close()
        data = path.read_bytes()
        self.assertEqual(trial.protections(path), (True, ("alpha.exe", "beta.exe")))
        self.assertEqual(data, path.read_bytes())

    def test_basic(self):
        lex = BasicDictionary(DB)
        self.addCleanup(lex.close)
        for key, w in [("wojt", "我今天"), ("nijt", "你今天"), ("wozt", "我昨天")]:
            self.assertEqual(lex.basic(key)[1][0], w)
            self.assertEqual(lex.decoder.decode.cache_info().currsize, 0)

    def test_provisional_times(self):
        lex = BasicDictionary(DB)
        self.addCleanup(lex.close)
        host = self.start_trial()
        self.addCleanup(host.shutdown)
        for key, expected in (
            ("wojt", "我今天"),
            ("nijt", "你今天"),
            ("tajt", "他今天"),
            ("wozt", "我昨天"),
            ("tamt", "他每天"),
            ("taxz", "他现在"),
            ("wozq", "我之前"),
            ("nizq", "你之前"),
            ("tazq", "他之前"),
            ("woms", "我们是"),
            ("tams", "他们是"),
            ("niyq", "你邀请"),
            ("wzq", "五子棋"),
            ("njt", "那几天"),
            ("tjt", "太极图"),
        ):
            with self.subTest(key=key):
                words = lex.lookup(key)
                original = list(words)
                order = host.provisional_order(key, "", "", words, {})
                self.assertEqual(order[0], expected)
                self.assertEqual(list(words), original)
                self.assertEqual(order[1:], [w for w in original if w != expected])
        self.assertIsNone(host.engine.model)

    def test_provisional_guards(self):
        host = self.start_trial()
        self.addCleanup(host.shutdown)
        words = ["我集体", "我集团", "我今天"]
        for left, right, weights in (
            ("昨天", "", {}),
            ("", "回来", {}),
            ("", "", {"我集体": 0.1}),
        ):
            self.assertEqual(
                host.provisional_order("wojt", left, right, words, weights), words
            )
        self.assertEqual(
            host.provisional_order("wojt", "", "", words, {"我集团": 12})[0], "我集团"
        )
        host.ai = False
        self.assertEqual(host.provisional_order("wojt", "", "", words, {}), words)

    def test_predict(self):
        lex = BasicDictionary(DB)
        self.addCleanup(lex.close)
        mem = Memory()
        self.addCleanup(mem.close)
        predictor = SoloPredictor(lambda: True)
        self.addCleanup(predictor.close)
        ctx = "这个项目需要安装"
        q = query(lex, mem, "试用", "yl", ctx)
        predictor.submit_query("yl", ctx, q)
        predictor.pending.result(10)
        self.assertEqual(predictor.poll()[0][0], "依赖")
        predictor.submit_query("yl", ctx, q)
        predictor.purge().result(10)
        self.assertIsNone(predictor.poll())
        self.assertIsNone(predictor.poll_order())
        self.assertEqual(predictor.model.more.cache_info().currsize, 0)
        q = query(lex, mem, "试用", "wjtbsb", "")
        predictor.submit_query("wjtbsb", "", q)
        predictor.pending.result(10)
        self.assertIsNotNone(predictor.model.prefix)
        predictor.purge().result(10)
        self.assertIsNone(predictor.model.prefix)
        predictor.unload().result(10)
        self.assertIsNone(predictor.model)

    def test_character_pages(self):
        lex = BasicDictionary(DB)
        self.addCleanup(lex.close)
        mem = Memory()
        self.addCleanup(mem.close)
        predictor = SoloPredictor()
        self.addCleanup(predictor.close)
        for key, left, ch in [
            ("yu", "舒", "予"),
            ("yan", "唐", "砚"),
            ("xi", "欧阳若", "曦"),
            ("sy", "", ""),
        ]:
            q = query(lex, mem, "试用", key, left)
            predictor.submit_query(key, left, q)
            predictor.pending.result(10)
            words = predictor.poll()[0]
            self.assertLessEqual(len(words), 60)
            self.assertEqual(len(words), len(set(words)))
            if ch:
                self.assertIn(ch, words[18:])
                self.assertTrue(
                    all(
                        len(w) == 1 and key in lex.decoder.readings[w]
                        for w in words[18:]
                    )
                )
            else:
                self.assertLessEqual(len(words), 18)

    def start_trial(self, local=False):
        host = SoloHost(trial.storage(local))
        trial.configure(host, (), False, False, False, False)
        host.start()
        self.assertTrue(host.ready.wait(8))
        self.assertFalse(host.error)
        return host

    def test_chooser(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)

        def choose(label):
            def click():
                for child in (
                    root.winfo_children()[0].winfo_children()[-1].winfo_children()
                ):
                    if child.cget("text") == label:
                        child.invoke()
                        return
                root.destroy()

            root.after(10, click)
            return trial.choose_storage(root)

        self.assertEqual(choose("使用本地词库"), "local")
        self.assertEqual(choose("临时词库（默认）"), "temp")
        self.assertEqual(choose("取消"), "cancel")
        self.assertEqual(trial.storage(), ":memory:")
        self.assertFalse((self.folder / "EchoIME" / "SoloTrial").exists())

    def test_storage(self):
        local = self.folder / "EchoIME" / "SoloTrial" / "projects.db"
        for mode in (False, True, False, True):
            host = self.start_trial(mode)
            try:
                _, projects, _ = host.request("list", "试用").result(3)
                if not mode:
                    self.assertEqual(projects, ["试用"])
                if "剧本" not in projects:
                    host.request("create", "试用", "剧本").result(3)
                    host.request("add", "剧本", "顾星澜", "gu xing lan").result(3)
                else:
                    _, _, rows = host.request("switch", "试用", "剧本").result(3)
                    self.assertEqual(
                        [(x.word, x.level) for x in rows], [("顾星澜", "永久")]
                    )
                self.assertEqual(host.path, local if mode else ":memory:")
            finally:
                host.shutdown()
        self.assertTrue(local.exists())

    def test_scope(self):
        host = self.start_trial()
        self.addCleanup(host.shutdown)
        host.request("create", "试用", "甲").result(3)
        _, _, items = host.request("add", "甲", "单乐安", "shan yue an").result(3)
        key = items[0].key
        self.assertEqual(key, ("甲", "shanyuean", "单乐安"))
        with self.assertRaises(ValueError):
            host.request("add", "甲", "单乐安", "sya").result(3)
        _, _, items = host.request("pin", "甲", key, False).result(3)
        self.assertEqual(items[0].level, "临时")
        _, _, items = host.request("create", "甲", "乙").result(3)
        self.assertFalse(items)
        with self.assertRaises(ValueError):
            host.request("forget", "乙", key).result(3)
        host.request("add", "乙", "林熙遥", "linxiyao").result(3)
        host.request("clear", "乙").result(3)
        _, _, items = host.request("switch", "乙", "甲").result(3)
        self.assertEqual(items[0].key, key)
        _, _, items = host.request("forget", "甲", key).result(3)
        self.assertFalse(items)
        trial.configure(host, (), True, False, False, False)
        with self.assertRaises(ValueError):
            host.request("list", "甲").result(3)

    def test_delayed_panel_result_never_mixes_contacts(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        host = self.start_trial()
        self.addCleanup(host.shutdown)
        ui = trial.Trial(root, host, False, ())
        project = host.route.project

        def cmd(op, *args):
            return host.request(op, project, *args).result(5)

        cmd("new_person", "甲", "qq.exe")
        cmd("add", "林熙遥", "lin xi yao")
        cmd("new_person", "乙", "qq.exe")
        cmd("add", "顾星澜", "gu xing lan")
        cmd("person", "甲")
        ui.open_projects()
        panel = ui.panel

        def settle():
            deadline = time.monotonic() + 5
            while panel.pending and time.monotonic() < deadline:
                root.update()
                time.sleep(0.01)
            self.assertIsNone(panel.pending)

        settle()
        self.assertEqual([r.word for r in panel.rows], ["林熙遥"])
        panel.word.insert(0, "甲的未提交词")
        panel.py.insert(0, "jia")
        panel.send("list")
        panel.pending.result(5)
        # The broker finished A but Tk has not consumed its response yet.
        cmd("person", "乙")
        with patch.object(panel.list, "insert", wraps=panel.list.insert) as insert:
            settle()
            self.assertNotIn("林熙遥", str(insert.call_args_list))
        self.assertIn("乙", panel.scope.get())
        self.assertEqual([r.word for r in panel.rows], ["顾星澜"])
        self.assertEqual((panel.word.get(), panel.py.get()), ("", ""))
        panel.send("list")
        panel.pending.result(5)
        cmd("clear")
        settle()
        self.assertFalse(panel.rows)
        self.assertEqual(panel.list.size(), 0)
        cmd("add_field", "雷鸣", "lei ming")
        panel.send("list")
        panel.pending.result(5)
        trial.configure(host, (), True, False, False, False)
        trial.configure(host, (), False, False, False, False)
        with patch.object(panel.list, "insert", wraps=panel.list.insert) as insert:
            settle()
            self.assertNotIn("雷鸣", str(insert.call_args_list))
        self.assertFalse(panel.rows)
        panel.destroy()

    def test_scope_confirmation_blocks_switch_and_policy_change(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        host = self.start_trial(True)
        self.addCleanup(host.shutdown)
        ui = trial.Trial(root, host, False, ())
        ui.controls[5].invoke()
        project = host.route.project

        def cmd(op, *args):
            return host.request(op, project, *args).result(5)

        cmd("new_person", "甲", "qq.exe")
        cmd("add", "林熙遥", "lin xi yao")
        first = host.route.space
        cmd("new_person", "乙", "qq.exe")
        cmd("add", "顾星澜", "gu xing lan")
        second = host.route.space
        cmd("person", "甲")
        db = sqlite3.connect(trial.storage(True))
        self.addCleanup(db.close)
        with db:
            db.execute("CREATE TABLE solo_models(scope TEXT PRIMARY KEY,payload BLOB)")
            db.executemany(
                "INSERT INTO solo_models VALUES(?,?)",
                [(first, b"one"), (second, b"two")],
            )
        ui.open_projects()
        panel = ui.panel

        def settle():
            deadline = time.monotonic() + 5
            while panel.pending and time.monotonic() < deadline:
                root.update()
                time.sleep(0.01)
            self.assertIsNone(panel.pending)

        def switch(*args, **kwargs):
            cmd("person", "乙")
            return True

        def change_policy(*args, **kwargs):
            host.policy.update(False, ["other.exe"], False)
            return True

        settle()
        for action, interrupt in (
            (panel.clear, switch),
            (panel.drop_person, switch),
            (panel.reset_learning, switch),
            (lambda: panel.model_action(True), switch),
            (lambda: panel.model_action(False), switch),
            (panel.clear, change_policy),
        ):
            with self.subTest(action=action, interrupt=interrupt):
                cmd("person", "甲")
                panel.send("list")
                settle()
                with (
                    patch(
                        "lab.solo_projects.messagebox.askyesno", side_effect=interrupt
                    ),
                    patch("lab.solo_saved.transfer") as transfer,
                ):
                    action()
                    settle()
                    transfer.assert_not_called()
                self.assertEqual(
                    db.execute("SELECT count(*) FROM events").fetchone(), (2,)
                )
                self.assertEqual(
                    db.execute("SELECT count(*) FROM solo_models").fetchone(), (2,)
                )
                self.assertIn("变化", panel.note.cget("text"))
        request = host.request

        def switch_before_enqueue(action, *args, **kwargs):
            request("person", project, "乙").result(5)
            return request(action, *args, **kwargs)

        with (
            patch.object(host, "request", switch_before_enqueue),
            patch("lab.solo_projects.messagebox.askyesno", return_value=True),
        ):
            panel.clear()
            settle()
        self.assertIn("变化", panel.note.cget("text"))
        self.assertEqual(db.execute("SELECT count(*) FROM events").fetchone(), (2,))
        self.assertEqual(
            db.execute("SELECT count(*) FROM solo_models").fetchone(), (2,)
        )
        cmd("person", "甲")
        panel.send("list")
        settle()
        with patch("lab.solo_projects.messagebox.askyesno", return_value=True):
            panel.clear()
        settle()
        self.assertEqual(
            db.execute("SELECT project FROM events").fetchall(), [(second,)]
        )
        self.assertEqual(
            db.execute("SELECT scope FROM solo_models").fetchall(), [(second,)]
        )
        panel.destroy()

    def test_project_ui(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        host = self.start_trial()
        self.addCleanup(host.shutdown)
        app = trial.Trial(root, host, False, ())
        app.open_projects()
        panel = app.panel

        def settle():
            deadline = time.monotonic() + 4
            while panel.pending and time.monotonic() < deadline:
                root.update()
                time.sleep(0.01)
            self.assertIsNone(panel.pending)

        settle()
        with patch("lab.solo_projects.simpledialog.askstring", return_value="新建测试"):
            panel.create()
        settle()
        self.assertEqual(host.route.project, "新建测试")
        panel.word.insert(0, "顾星澜")
        panel.py.insert(0, "gu xing lan")
        panel.add()
        settle()
        self.assertEqual(panel.rows[0].word, "顾星澜")
        panel.list.selection_set(0)
        panel.selected("pin")
        settle()
        self.assertEqual(panel.rows[0].level, "临时")
        panel.word.insert(0, "雷鸣")
        panel.py.insert(0, "lei ming")
        panel.field_button.invoke()
        settle()
        self.assertEqual(panel.rows[0].level, "仅姓名栏")
        self.assertIn("仅姓名栏", panel.list.get(0))
        self.assertFalse(panel.word.get())
        panel.list.selection_set(0)
        with patch("lab.solo_projects.messagebox.askyesno", return_value=True):
            panel.selected("forget")
        settle()
        self.assertEqual(len(panel.rows), 1)
        self.assertIn("到期", panel.list.get(0))
        panel.box.set("试用")
        panel.switch()
        settle()
        self.assertFalse(panel.rows)
        app.controls[0].invoke()
        self.assertFalse(panel.winfo_exists())
        self.assertEqual(app.project_button.cget("state"), "disabled")

    def test_local_native(self):
        for arch in ("x64", "x86"):
            host = self.start_trial(True)
            try:
                trial.configure(host, (), False, True, True, False)
                host.request("create", "试用", arch).result(3)
                for k, w in (
                    ("linxiyao", "林熙遥"),
                    ("gu", "顾"),
                    ("xing", "星"),
                    ("lan", "澜"),
                ):
                    host.request("add", arch, w, k).result(3)
                native = Path(__file__).resolve().parents[1] / "native"
                fixture = os.environ.get("ECHO_TEST_NAME_KEYS") == "1"
                env = dict(os.environ, ECHO_CONTEXT_TEST="1")
                if fixture:
                    exe = native / "diagnostics" / arch / "Smoke.exe"
                    self.assertTrue(exe.is_file(), "Run native/build.ps1 -SpaceDiagnostics")
                    env["ECHO_TEST_MODIFIER"] = "N"
                elif os.environ.get("ECHO_TEST_SOLO_SOURCE") == "1":
                    exe = native / "diagnostics/solo" / arch / "ContextSmoke.exe"
                else:
                    exe = native / "bin" / arch / "Smoke.exe"
                proc = subprocess.run(
                    [str(exe)],
                    cwd=exe.parent,
                    env=env,
                    timeout=24,
                    stdout=subprocess.PIPE if fixture else None,
                )
                if fixture:
                    print(arch, proc.stdout.decode("utf8", errors="replace"), flush=True)
                    self.assertIn(b"LETTER test reason=ctrl", proc.stdout)
                    self.assertIn(b"LETTER test reason=shift", proc.stdout)
                    self.assertIn(b"Name modifier isolation OK", proc.stdout)
                    self.assertIn(b"Automatic spelling memory", proc.stdout)
                    self.assertIn(b"clean unload OK", proc.stdout)
                proc.check_returncode()
                self.assertFalse(host.error)
            finally:
                host.shutdown()
            restarted = self.start_trial(True)
            try:
                self.assertEqual(restarted.route.project, "试用")
                self.assertFalse(restarted.request("list", "试用").result(3)[2])
                rows = restarted.request("switch", "试用", arch).result(3)[2]
                self.assertTrue(
                    any(v.word == "顾星澜" and v.py == "guxinglan" for v in rows)
                )
                self.assertFalse(restarted.learning.names)
                self.assertFalse(restarted.learning.enabled)
            finally:
                restarted.shutdown()

    def candidates(self, host, app, key, before=""):
        replies = Queue()

        def record(h, seq, stage, label, words, parts=(), *, limit=18):
            if stage.startswith("F"):
                replies.put(words)
            return True

        with patch("broker.reply", side_effect=record):
            host.events.put(
                (597, "010123", f"{host.policy.version}|{app}", key, before)
            )
            return replies.get(timeout=6)

    def test_field_native(self):
        for arch in ("x64", "x86"):
            host = self.start_trial(True)
            try:
                trial.configure(host, (), False, True, True, False, True, True, True)
                host.request("add_field", "试用", "雷鸣", "lei ming").result(3)
                exe = (
                    Path(__file__).resolve().parents[1]
                    / "native/diagnostics/solo"
                    / arch
                    / "Smoke.exe"
                )
                subprocess.run(
                    [str(exe)],
                    cwd=exe.parent,
                    env=dict(os.environ, ECHO_SOLO_FIELD="1"),
                    check=True,
                    timeout=25,
                )
                self.assertEqual(
                    [x.level for x in host.request("list", "试用").result(3)[2]],
                    ["仅姓名栏"],
                )
            finally:
                host.shutdown()

    def test_field_names(self):
        host = self.start_trial(True)

        def cmd(op, *args):
            return host.request(op, host.route.project, *args).result(4)[2]

        def lookup(key="lm", label="姓名：", app="edit.exe"):
            return self.candidates(host, app, key, "\n" + label + "\n")

        try:
            cmd("create", "临时姓名测试")
            with self.assertRaises(ValueError):
                cmd("add_field", "雷鸣", "lm")
            cmd("add_field", "雷鸣", "lei ming")
            cmd("add_field", "江山", "jiang shan")
            self.assertNotEqual(lookup()[0], "雷鸣")
            trial.configure(host, (), False, True, True, False, False, True)
            for key in ("lm", "leim", "leiming"):
                self.assertEqual(lookup(key)[0], "雷鸣")
                self.assertNotIn(597, host.learning.requests)
            self.assertEqual(lookup("js", "联系人：")[0], "江山")
            for ctx in ("今天", "不是姓名：", "姓名：别的", "备注："):
                self.assertNotEqual(lookup("lm", ctx)[0], "雷鸣")
            cmd("new_person", "甲", "qq.exe")
            cmd("add_field", "林熙遥", "lin xi yao")
            self.assertEqual(lookup("lxy", "姓名：", "qq.exe")[0], "林熙遥")
            self.assertNotIn("林熙遥", lookup("lxy"))
            self.assertNotEqual(lookup("lm", "姓名：", "qq.exe")[0], "雷鸣")
            cmd("remove_person", host.route.space)
            self.assertEqual(len(host.learning.field_names), 2)
            rows = cmd("list")
            self.assertEqual(len(cmd("forget_field", rows[0].key)), 1)
            cmd("switch", "试用")
            self.assertNotEqual(lookup("js")[0], "江山")
            cmd("switch", "临时姓名测试")
            trial.configure(host, (), True, False, False, False)
            trial.configure(host, (), False, True, False, False)
            self.assertFalse(cmd("list"))
            cmd("add_field", "雷鸣", "lei ming")
            cmd("clear")
            self.assertFalse(cmd("list"))
            cmd("add_field", "江山", "jiang shan")
        finally:
            host.shutdown()
        self.assertFalse(host.learning.field_names)
        other = self.start_trial(True)
        self.addCleanup(other.shutdown)
        self.assertFalse(other.request("switch", "试用", "临时姓名测试").result(3)[2])

    def test_vocabulary_transaction_rejects_missing_doc_and_partial_add(self):
        host = self.start_trial(True)
        self.addCleanup(host.shutdown)
        db = sqlite3.connect(trial.storage(True))
        self.addCleanup(db.close)
        project = host.route.project
        with db:
            db.execute("CREATE TABLE solo_models(scope TEXT PRIMARY KEY,payload BLOB)")
            db.execute("INSERT INTO solo_models VALUES(?,?)", (project, b"keep"))
            db.execute(
                "CREATE TRIGGER fail_pin BEFORE INSERT ON settings "
                "BEGIN SELECT RAISE(ABORT,'synthetic failure'); END"
            )
        with self.assertRaisesRegex(ValueError, "文档已移除"):
            host.request("remove_doc", project, "a" * 64).result(5)
        with self.assertRaisesRegex(sqlite3.IntegrityError, "synthetic failure"):
            host.request("add", project, "林熙遥", "lin xi yao").result(5)
        self.assertFalse(db.execute("SELECT 1 FROM events").fetchone())
        self.assertEqual(
            db.execute("SELECT payload FROM solo_models").fetchone(), (b"keep",)
        )
        db.execute("DROP TRIGGER fail_pin")
        host.request("add", project, "林熙遥", "lin xi yao").result(5)
        self.assertEqual(db.execute("SELECT pinned FROM settings").fetchone(), (1,))
        self.assertTrue(host.saved_model)

    def test_vocabulary_transaction_with_saved_model(self):
        from lab.solo_sources import preview

        host = self.start_trial(True)
        self.addCleanup(host.shutdown)
        db = sqlite3.connect(trial.storage(True))
        self.addCleanup(db.close)
        path = self.folder / "sample.md"
        path.write_text("顾星澜：到「云帆港」集合。", encoding="utf8")
        doc = preview(path, Event())
        path.write_text("林熙遥：走吧。", encoding="utf8")
        updated = preview(path, Event())
        db.execute("CREATE TABLE solo_models(scope TEXT PRIMARY KEY,payload BLOB)")

        def cmd(op, *args):
            return host.request(op, host.route.project, *args).result(5)

        def snapshot():
            return {
                table: db.execute("SELECT * FROM " + table).fetchall()
                for table in (
                    "events",
                    "settings",
                    "docs",
                    "terms",
                    "solo_models",
                    "echo_learning_epoch",
                )
            }

        for op in ("forget", "clear", "import", "remove_doc", "reset_learning"):
            with self.subTest(op=op):
                cmd("create", op)
                cmd("import", doc)
                key = cmd("add", "林熙遥", "lin xi yao")[2][0].key
                args = {
                    "forget": (key,),
                    "import": (updated,),
                    "remove_doc": (doc.key,),
                }
                with db:
                    db.execute(
                        "INSERT INTO solo_models VALUES(?,?)", (op, b"synthetic")
                    )
                    db.execute(
                        "CREATE TRIGGER fail_model BEFORE DELETE ON solo_models "
                        "BEGIN SELECT RAISE(ABORT,'synthetic failure'); END"
                    )
                original = snapshot()
                try:
                    with self.assertRaisesRegex(
                        sqlite3.IntegrityError, "synthetic failure"
                    ):
                        cmd(op, *args.get(op, ()))
                finally:
                    db.execute("DROP TRIGGER fail_model")
                self.assertEqual(snapshot(), original)
                cmd(op, *args.get(op, ()))
                rows = snapshot()
                self.assertNotIn(op, dict(rows["solo_models"]))
                self.assertEqual(
                    bool(
                        db.execute(
                            "SELECT 1 FROM events WHERE project=?", (op,)
                        ).fetchone()
                    ),
                    op not in ("forget", "clear"),
                )
                self.assertEqual(len(host.documents), int(op != "remove_doc"))
                if op == "import":
                    self.assertNotEqual(rows["terms"], original["terms"])

    def test_contact_transaction_create_failure(self):
        host = self.start_trial(True)
        self.addCleanup(host.shutdown)
        db = sqlite3.connect(trial.storage(True))
        self.addCleanup(db.close)
        project = host.route.project
        db.execute(
            "CREATE TRIGGER fail_binding BEFORE INSERT ON echo_settings "
            "WHEN NEW.key LIKE 'trial_app:%' "
            "BEGIN SELECT RAISE(ABORT,'synthetic failure'); END"
        )
        with self.assertRaisesRegex(sqlite3.IntegrityError, "synthetic failure"):
            host.request("new_person", project, "甲", "qq.exe").result(5)
        self.assertFalse(host.route.space)
        self.assertFalse(db.execute("SELECT 1 FROM echo_people").fetchone())
        db.execute("DROP TRIGGER fail_binding")
        host.request("new_person", project, "甲", "qq.exe").result(5)
        self.assertEqual(host.people, (("甲", "qq.exe"),))

    def test_contact_transaction_remove_failure(self):
        host = self.start_trial(True)
        self.addCleanup(host.shutdown)
        db = sqlite3.connect(trial.storage(True))
        self.addCleanup(db.close)
        project = host.route.project

        def cmd(op, *args):
            return host.request(op, project, *args).result(5)

        cmd("new_person", "甲", "qq.exe")
        space = host.route.space
        cmd("add", "林熙遥", "lin xi yao")
        with db:
            db.execute("CREATE TABLE solo_models(scope TEXT PRIMARY KEY,payload BLOB)")
            db.executemany(
                "INSERT INTO solo_models VALUES(?,?)",
                [(space, b"synthetic"), (project, b"other")],
            )

        def rows():
            return {
                t: db.execute("SELECT * FROM " + t + " ORDER BY rowid").fetchall()
                for t in ("echo_people", "events", "echo_settings", "solo_models")
            }

        original = rows()
        self.assertTrue(original["events"])
        for table in ("echo_settings", "solo_models"):
            with self.subTest(table=table):
                db.execute(
                    f"CREATE TRIGGER fail_remove BEFORE DELETE ON {table} "
                    "BEGIN SELECT RAISE(ABORT,'synthetic failure'); END"
                )
                try:
                    with self.assertRaisesRegex(
                        sqlite3.IntegrityError, "synthetic failure"
                    ):
                        cmd("remove_person", space)
                finally:
                    db.execute("DROP TRIGGER fail_remove")
                self.assertEqual(host.route.space, space)
                self.assertEqual(rows(), original)
        from lab import solo_saved

        forget = solo_saved.forget

        def change_policy(connection, scope):
            forget(connection, scope)
            host.policy.update(False, ["other.exe"], False)

        with (
            patch.object(solo_saved, "forget", change_policy),
            self.assertRaisesRegex(ValueError, "重新确认"),
        ):
            cmd("remove_person", space)
        self.assertEqual(rows(), original)
        self.assertEqual(host.route.space, space)
        cmd("remove_person", space)
        self.assertFalse(host.route.space)
        remaining = rows()
        self.assertFalse(remaining["echo_people"])
        self.assertFalse(remaining["events"])
        self.assertNotIn("trial_app:" + space, dict(remaining["echo_settings"]))
        self.assertEqual(remaining["solo_models"], [(project, b"other")])

    def test_person_and_program_routing(self):
        host = self.start_trial(True)

        def cmd(action, *args):
            return host.request(action, host.route.project, *args).result(3)

        try:
            cmd("create", "写作")
            cmd("bind", "Editor.exe")
            cmd("add", "林熙遥", "lin xi yao")
            cmd("new_person", "小林", "QQ.exe")
            cmd("add", "顾星澜", "gu xing lan")
            self.assertEqual(self.candidates(host, "QQ.EXE", "gxl")[0], "顾星澜")
            self.assertNotIn("顾星澜", self.candidates(host, "editor.exe", "gxl"))
            self.assertFalse(host.auto_apps)
            self.assertIsNone(host.observer)
            cmd("new_person", "小李", "QQ.exe")
            self.assertNotIn("顾星澜", self.candidates(host, "qq.exe", "gxl"))
            cmd("person", "小林")
            self.assertEqual(self.candidates(host, "qq.exe", "guxl")[0], "顾星澜")
            cmd("switch", "试用")
            self.assertEqual(self.candidates(host, "editor.exe", "lxy")[0], "林熙遥")
            self.assertNotIn("林熙遥", self.candidates(host, "other.exe", "lxy"))
            with self.assertRaises(ValueError):
                cmd("bind", "editor.exe")
            self.assertNotIn("顾星澜", self.candidates(host, "qq.exe", "gxl"))
        finally:
            host.shutdown()
        host = self.start_trial(True)
        self.addCleanup(host.shutdown)
        self.assertEqual(self.candidates(host, "editor.exe", "lxy")[0], "林熙遥")
        cmd("switch", "写作")
        self.assertNotIn("顾星澜", self.candidates(host, "qq.exe", "gxl"))
        cmd("person", "小林")
        self.assertEqual(self.candidates(host, "qq.exe", "gxl")[0], "顾星澜")
        cmd("remove_person", host.route.space)
        self.assertNotIn("顾星澜", self.candidates(host, "qq.exe", "gxl"))
        cmd("unbind", "editor.exe")
        cmd("switch", "试用")
        self.assertNotIn("林熙遥", self.candidates(host, "editor.exe", "lxy"))

    def test_documents(self):
        from lab.solo_sources import preview

        host = self.start_trial()
        self.addCleanup(host.shutdown)
        path = self.folder / "sample.md"
        path.write_text(
            "顾星澜：到「云帆港」集合。\n顾星澜：出发。\n密码：TEST123456",
            encoding="utf8",
        )
        doc = preview(path, Event())
        self.assertIn("顾星澜", [r[1] for r in doc.terms])
        self.assertFalse(any(r[2] or "密码" in r[1] for r in doc.terms))
        self.assertNotIn("顾星澜", self.candidates(host, "test.exe", "gxl"))
        host.request("import", "试用", doc).result(3)
        for key in ("guxinglan", "gxl", "guxl"):
            self.assertIn("顾星澜", self.candidates(host, "test.exe", key)[:6])
        host.request("create", "试用", "乙").result(3)
        self.assertNotIn("顾星澜", self.candidates(host, "test.exe", "gxl"))
        host.request("switch", "乙", "试用").result(3)
        path.write_text("林熙遥：走吧。", encoding="utf8")
        doc = preview(path, Event())
        host.request("import", "试用", doc).result(3)
        self.assertEqual(len(host.documents), 1)
        self.assertNotIn("顾星澜", self.candidates(host, "test.exe", "gxl"))
        self.assertIn("林熙遥", self.candidates(host, "test.exe", "lxy"))
        host.request("remove_doc", "试用", doc.key).result(3)
        self.assertFalse(host.documents)
        self.assertNotIn("林熙遥", self.candidates(host, "test.exe", "lxy"))
        self.assertTrue(path.exists())

    def test_stale_document_window_rejects_same_file_reselection(self):
        from dataclasses import replace

        from lab.solo_sources import preview

        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        host = self.start_trial(True)
        self.addCleanup(host.shutdown)
        ui = trial.Trial(root, host, False, ())
        ui.open_projects()
        panel = ui.panel

        def settle():
            deadline = time.monotonic() + 5
            while panel.pending and time.monotonic() < deadline:
                root.update()
                time.sleep(0.01)
            self.assertIsNone(panel.pending)

        settle()
        path = self.folder / "shared.md"
        path.write_text("顾星澜：今天到「云帆港」集合。", encoding="utf8")
        doc = preview(path, Event())
        self.assertGreaterEqual(len(doc.terms), 2)
        first, second = (replace(doc, terms=[term]) for term in doc.terms[:2])
        project = panel.project
        db = sqlite3.connect(trial.storage(True))
        self.addCleanup(db.close)
        db.execute("CREATE TABLE solo_models(scope TEXT PRIMARY KEY,payload BLOB)")
        for op in ("apply", "remove", "new_model"):
            with self.subTest(op=op):
                host.request("import", project, first).result(5)
                stale = panel.open_sources()
                stale.doc = first
                stale.terms.insert("end", first.terms[0][1])
                stale.terms.selection_set(0)
                stale.box.selection_set(0)
                if op == "new_model":
                    with db:
                        db.execute(
                            "INSERT INTO solo_models VALUES(?,?)", (project, b"keep")
                        )
                    expected = first
                else:
                    host.request("import", project, second).result(5)
                    expected = second
                self.assertEqual(host.documents, stale.docs)
                with patch("lab.solo_sources.messagebox.askyesno", return_value=True):
                    if op == "remove":
                        stale.remove()
                    else:
                        stale.apply()
                settle()
                self.assertEqual(
                    db.execute("SELECT word FROM terms").fetchall(),
                    [(expected.terms[0][1],)],
                )
                self.assertIn("变化", panel.note.cget("text"))
        self.assertEqual(
            db.execute("SELECT payload FROM solo_models").fetchone(), (b"keep",)
        )
        fresh = panel.open_sources()
        self.assertTrue(fresh.view.saved)
        fresh.box.selection_set(0)
        with patch("lab.solo_sources.messagebox.askyesno", return_value=True):
            fresh.remove()
        settle()
        self.assertFalse(host.documents)
        self.assertFalse(db.execute("SELECT 1 FROM solo_models").fetchone())
        panel.destroy()

    def test_sources_ui(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        host = self.start_trial()
        self.addCleanup(host.shutdown)
        ui = trial.Trial(root, host, False, ())
        ui.open_projects()
        p = ui.panel

        def settle(wait=lambda: p.pending):
            deadline = time.monotonic() + 5
            while wait() and time.monotonic() < deadline:
                root.update()
                time.sleep(0.01)
            self.assertFalse(wait())

        settle()
        with patch(
            "lab.solo_projects.simpledialog.askstring", side_effect=["小林", "QQ.exe"]
        ):
            p.add_person()
        settle()
        self.assertEqual(p.scope.current(), 1)
        self.assertIsNone(p.open_sources())
        self.assertIn("小林", ui.project_button.cget("text"))
        p.scope.current(0)
        p.select_person()
        settle()
        apps = p.open_apps()
        with patch(
            "lab.solo_sources.simpledialog.askstring", return_value="Editor.exe"
        ):
            apps.add()
        settle()
        self.assertEqual(host.bindings, ("editor.exe",))
        path = self.folder / "preview.txt"
        path.write_text("顾星澜：今天到「云帆港」集合。", encoding="utf8")
        d = p.open_sources()
        d.start(path)
        d.destroy()
        self.assertFalse(host.documents)
        d = p.open_sources()
        d.start(path)
        settle(lambda: d.timer)
        self.assertFalse(d.terms.curselection())
        self.assertGreaterEqual(d.terms.size(), 2)
        index = next(i for i, t in enumerate(d.doc.terms) if t[1] == "顾星澜")
        d.terms.selection_set(index)
        d.apply()
        settle()
        self.assertEqual(host.documents[0][-1], 1)
        self.assertIn("顾星澜", self.candidates(host, "editor.exe", "gxl"))
        self.assertNotIn("云帆港", self.candidates(host, "editor.exe", "yfg"))
        d = p.open_sources()
        d.box.selection_set(0)
        with patch("lab.solo_sources.messagebox.askyesno", return_value=True):
            d.remove()
        settle()
        self.assertFalse(host.documents)
        self.assertTrue(path.exists())
        p.destroy()

    def test_queued_late_receipts(self):
        host = SoloHost(":memory:")
        host.listen = host.ready.set
        replies = Queue()

        def reply(h, seq, stage, label, words, parts=(), **kwargs):
            if stage.startswith("F"):
                replies.put((h, seq, words))
            return True

        def send(h, seq, code, version=None, app="edit.exe"):
            if version is None:
                version = host.policy.version
            host.events.put((h, seq, f"{version}|{app}", code, ""))

        def frame(h, seq, app="edit.exe"):
            send(h, seq, "yiyi", app=app)
            target, serial, words = replies.get(timeout=8)
            self.assertEqual((target, serial), (h, seq))
            self.assertTrue(words)

        def mode(private=False):
            trial.configure(
                host, ("skip.exe",), private, False, True, False, True, True, True
            )

        intercept = patch("broker.reply", side_effect=reply)
        intercept.start()
        self.addCleanup(intercept.stop)
        mode()
        host.start()
        self.addCleanup(host.shutdown)
        self.assertTrue(host.ready.wait(8))
        self.assertFalse(host.error)
        old = host.policy.version
        frame(1, "01010")
        mode(True)
        mode()
        frame(1, "01011")
        frame(2, "01011")
        # Same serial on independent handles. Older policy and older serial
        # messages must neither count nor consume a fresh request.
        send(1, "01010", "#O", old)
        send(1, "01011", "!F0", old)
        send(2, "01010", "!F0")
        frame(3, "01012", "skip.exe")
        self.assertEqual(host.learning.receipts, 0)
        self.assertEqual(set(host.learning.requests), {1, 2})
        self.assertEqual(set(host.activity.sessions), {1, 2})
        for h in (1, 2):
            send(h, "01011", "#O")
            send(h, "01011", "#0,2,0")
            send(h, "01011", "!F0")
            send(h, "01011", "!F0")
        frame(3, "01013", "skip.exe")
        self.assertEqual(host.learning.receipts, 2)
        self.assertEqual(len(host.activity.history["试用"]), 2)
        frame(1, "01014")
        host.request("create", "试用", "另一项目").result(4)
        send(1, "01014", "!F0")
        send(1, "01014", "#O")
        send(1, "01014", "#0,2,0")
        frame(3, "01015", "skip.exe")
        self.assertEqual(host.learning.receipts, 2)
        self.assertNotIn("另一项目", host.activity.history)
        self.assertFalse(host.activity.sessions or host.learning.requests)
        self.assertFalse(host.error or host.learn_error)

    def test_privacy_and_route(self):
        host = self.start_trial()
        self.addCleanup(host.shutdown)
        trial.configure(host, ("blocked.exe",), False, False, False, False)
        for op, args in (
            ("new_person", ("私有", "blocked.exe")),
            ("bind", ("blocked.exe",)),
        ):
            with self.assertRaises(ValueError):
                host.request(op, "试用", *args).result(3)
        host.request("create", "试用", "B").result(3)
        host.request("bind", "B", "editor.exe").result(3)
        host.request("switch", "B", "试用").result(3)
        host.request("new_person", "试用", "私有", "qq.exe").result(3)
        host.request("add", "试用", "顾星澜", "guxinglan").result(3)
        trial.configure(host, (), True, False, False, False)
        self.assertNotIn("顾星澜", self.candidates(host, "qq.exe", "gxl"))
        trial.configure(host, ("qq.exe",), False, False, False, False)
        self.assertNotIn("顾星澜", self.candidates(host, "qq.exe", "gxl"))
        self.assertNotIn("顾星澜", self.candidates(host, "editor.exe", "gxl"))

    def test_trial(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        host = SoloHost(":memory:")
        self.assertTrue(host.file.is_relative_to(self.folder))
        ui = trial.Trial(root, host, False, ("skip.exe",))
        host.start()
        self.addCleanup(host.shutdown)
        self.assertTrue(host.ready.wait(8))
        self.assertFalse(host.error)
        self.assertTrue(host.policy.blocked("skip.exe"))
        self.assertFalse(host.policy.stats or host.context or host.technical)
        self.assertFalse(host.expressions)
        ui.controls[6].invoke()
        self.assertTrue(host.expressions and host.policy.stats)
        self.assertFalse(host.adaptive or host.trial_train)
        for c in ui.controls[1:4]:
            c.invoke()
        self.assertTrue(host.context and host.technical)
        ui.controls[0].invoke()
        self.assertFalse(
            host.context or host.technical or host.expressions or ui.flags[6].get()
        )
        self.assertTrue(host.policy.private)
        ui.controls[0].invoke()
        for c in ui.controls[1:4]:
            c.invoke()
        for arch in ("x64", "x86"):
            exe = (
                Path(__file__).resolve().parents[1]
                / "native"
                / "diagnostics"
                / "solo"
                / arch
                / "Smoke.exe"
            )
            subprocess.run([str(exe)], cwd=exe.parent, timeout=24, check=True)
        self.assertFalse(host.activity.pending)
        self.assertFalse(host.learning.enabled or host.learning.names)
        self.assertFalse(host.error)


if __name__ == "__main__":
    unittest.main()
