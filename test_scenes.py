import json
import os
import tempfile
import time
import tkinter as tk
import unittest
from contextlib import closing
from pathlib import Path
from queue import Queue
from types import SimpleNamespace
from unittest.mock import patch

from broker import Host
from cassotis import Dictionary
from center import Center
from habits import boost, remember
from history_import import agent_rows, batch, collect, qq_rows
from history_ui import show_history
from memory import Memory
from pipeline import query
from scenes import Active, Links, choose, identify
from spaces import Directory, Route


class Scenes(unittest.TestCase):
    def setUp(self):
        self.mem = Memory()
        self.addCleanup(self.mem.close)
        self.d = Directory(self.mem)
        self.links = Links(self.d)

    def test_visit_changes_only_on_observed_transition(self):
        from scenes import Observer

        titles = iter(["甲", "甲", "甲", "乙", "甲", "甲", "", "甲", "甲"])
        samples = []

        def step(_):
            samples.append(observer.sample)
            return len(samples) == 10

        policy = SimpleNamespace(version=2, private=False, blocked=lambda _: False)
        with patch("scenes.threading.Thread.start"):
            observer = Observer(policy)
        observer.allowed = {"qq"}
        with (
            patch.object(observer.stop, "wait", side_effect=step),
            patch.object(observer, "read", side_effect=lambda *_: next(titles)),
            patch("scenes.foreground", return_value=97),
            patch("scenes.app_path", return_value=Path("QQ.exe")),
        ):
            observer.run()
        self.assertIsNone(samples[1])
        self.assertEqual(samples[2][5], samples[3][5])
        self.assertIsNone(samples[4])
        self.assertIsNone(samples[5])
        self.assertGreater(samples[6][5], samples[3][5])
        self.assertIsNone(samples[7])
        self.assertGreater(samples[9][5], samples[6][5])

    def test_browser(self):
        site = identify("chrome", "https://EXAMPLE.com/user?key=abc#private")
        self.assertEqual(site, identify("chrome", "example.com/home"))
        self.assertNotIn("abc", repr(site))
        for url in (
            "chrome://settings",
            "javascript:alert(1)",
            "https://test:pw@example.com",
            "file:///C:/logs",
            "New Tab",
        ):
            self.assertIsNone(identify("chrome", url))
        for host, path in [
            ("chatgpt.com", "c"),
            ("claude.ai", "chat"),
            ("gemini.google.com", "app"),
        ]:
            prefix = f"https://{host}/{path}/"
            self.assertNotEqual(
                identify("chrome", prefix + "aaaaaa"),
                identify("chrome", prefix + "bbbbbb"),
            )
            self.assertEqual(
                identify("chrome", prefix + "aaaaaa"),
                identify("chrome", prefix + "aaaaaa?utm=s"),
            )

    def test_rebind(self):
        one = identify("qq", "一号")
        two = identify("codex", "我的隐私标题")
        a = self.links.resolve(one, "QQ.exe")
        b = self.links.resolve(two, "ChatGPT.exe")
        self.assertNotIn("隐私标题", str(self.links.rows()))
        self.assertEqual(a, self.links.resolve(one, "qq.exe"))
        self.assertNotEqual(a.target, b.target)
        self.mem.learn(a.target, "yiyi", "异议")
        self.links.bind(one.key, b)
        self.assertEqual(self.links.resolve(one, "qq.exe"), b)
        self.assertTrue(self.mem.items(a.target))
        self.assertFalse(self.mem.items(b.target))
        self.d.remove(b.project, b.target)
        self.assertEqual(self.links.rows(), [])
        self.assertNotEqual(self.links.resolve(one, "qq.exe"), a)

    def test_paused_links_rebind_delete(self):
        scene = identify("qq", "同名")
        other = identify("qq", "另一位")
        original = self.links.resolve(scene, "qq.exe")
        target = self.links.resolve(other, "qq.exe")
        self.links.pause(scene.key, True)
        self.links.bind(scene.key, target)
        with self.assertRaises(ValueError):
            self.links.resolve(scene, "qq.exe")
        self.assertEqual(self.links.resolve(other, "qq.exe"), target)
        self.links.pause(scene.key, False)
        self.assertEqual(self.links.resolve(scene, "qq.exe"), target)
        self.links.pause(scene.key, True)
        self.links.unlink(scene.key)
        self.assertFalse(self.links.paused(scene.key))
        self.assertNotEqual(self.links.resolve(scene, "qq.exe"), original)
        self.links.pause(other.key, True)
        self.d.remove(target.project, target.target)
        self.assertFalse(self.links.paused(other.key))
        with self.assertRaises(ValueError):
            self.links.pause(other.key, True)

    def test_paused_binding_survives_reopen(self):
        scene = identify("codex", "同标题")
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "test.db"
            with closing(Memory(path)) as db:
                links = Links(Directory(db))
                route = links.resolve(scene, "codex.exe")
                links.pause(scene.key, True)
            with closing(Memory(path)) as db:
                links = Links(Directory(db))
                self.assertTrue(links.paused(scene.key))
                links.pause(scene.key, False)
                self.assertEqual(links.resolve(scene, "codex.exe"), route)

    def test_import_ignores_nested_tool_and_forward(self):
        qq = [
            {"sender": "昵称", "sender_id": 12345, "text": "本人"},
            {"sender_id": 12345, "message": {"type": "forward"}, "raw_message": "转发"},
        ]
        self.assertEqual(collect(qq_rows(json.dumps(qq), "12345"))[0], "本人")
        record = {
            "type": "tool_result",
            "messages": [{"role": "user", "content": "非本人"}],
        }
        self.assertEqual(list(agent_rows(json.dumps(record), False)), [])

    def test_segmented_qq_export(self):
        rows = [
            {
                "sender": {"user_id": 12345},
                "message": [
                    {"type": "text", "data": {"text": "本人文字"}},
                    {"type": "reply", "data": {"text": "引用文字"}},
                ],
            },
            {"user_id": 12345, "sender": {"user_id": 33333}, "text": "身份冲突"},
            {"sender": {"user_id": 55555}, "message": "他人消息"},
            {"user_id": 12345, "post_type": "notice", "text": "通知"},
            {
                "user_id": 12345,
                "message": [{"type": "image", "data": {"text": "图片"}}],
                "raw_message": "未过滤原始消息",
            },
        ]
        text = "\n".join(map(json.dumps, rows))
        mine, report = collect(qq_rows(text, "12345", True))
        self.assertEqual(mine, "本人文字")
        self.assertEqual(report["对方"], 1)
        self.assertEqual(collect(qq_rows(json.dumps(rows), "12345"))[0], mine)
        with tempfile.TemporaryDirectory() as tmp:
            from history_import import read_own

            path = Path(tmp) / "messages.jsonl"
            path.write_text(text, encoding="utf8")
            self.assertEqual(read_own(path, "12345", [0])[0], mine)

    def test_chatgpt_current_branch_only(self):
        def node(parent, text, hidden=False):
            return {
                "parent": parent,
                "message": {
                    "author": {"role": "user"},
                    "content": text,
                    "metadata": {"is_visually_hidden_from_conversation": hidden},
                },
            }

        nodes = {
            "new": node("hidden", "修改后的问题"),
            "old": node("first", "废弃的问题"),
            "hidden": node("first", "隐藏的上下文", True),
            "first": node("root", "开场提示"),
            "root": {"parent": None, "message": None},
        }
        chat = {"mapping": nodes, "current_node": "new"}
        for jsonl in (True, False):
            mine, report = collect(agent_rows(json.dumps(chat), jsonl))
            self.assertEqual(mine, "开场提示\n修改后的问题")
            self.assertEqual(report["本人"], 2)
        del chat["current_node"]
        with self.assertRaisesRegex(ValueError, "会话分支"):
            list(agent_rows(json.dumps(chat), False))
        del nodes["old"]
        self.assertEqual(collect(agent_rows(json.dumps(chat), False))[0], mine)

    def test_chatgpt_invalid_path_never_falls_back_to_all_messages(self):
        for key, parent in [
            (None, None),
            ("missing", None),
            ("a", "b"),
            ("a", "missing"),
            ("a", []),
        ]:
            nodes = {
                "a": {"parent": parent},
                "b": {"parent": "a", "message": {"role": "user", "content": "旧版"}},
            }
            chat = {"mapping": nodes, "current_node": key}
            with (
                self.subTest(key=key, parent=parent),
                self.assertRaisesRegex(ValueError, "会话分支"),
            ):
                list(agent_rows(json.dumps(chat), False))

    def test_agent_text_object_and_tool_exclusion(self):
        records = [
            {"role": "user", "content": {"type": "input_text", "text": "手写提示"}},
            {"role": "user", "type": "tool_result", "content": "工具"},
            {"role": "user", "author": {"role": "assistant"}, "content": "冲突"},
            {"role": "user", "content": [{"type": "tool_result", "text": "工具"}]},
        ]
        self.assertEqual(collect(agent_rows(json.dumps(records), False))[0], "手写提示")

    def test_window(self):
        a = Active("qq.exe", 123, identify("qq", "一号"), Route("QQ 会话", "临时"), 10)
        for now, handle, expected in [
            (10, 123, True),
            (12, 123, False),
            (10, 555, False),
        ]:
            route, known = choose(
                Route("原项目", "手选"),
                {"qq"},
                a,
                "QQ.exe",
                self.mem.lib,
                lambda now=now: now,
                lambda handle=handle: handle,
            )
            self.assertEqual(known, expected)
            self.assertEqual(route, a.route if expected else Route("试用"))
        self.assertEqual(
            choose(Route("原项目"), set(), a, "QQ.exe", self.mem.lib)[0],
            Route("原项目"),
        )

    def test_common_only(self):
        for _ in range(3):
            remember(self.mem, "甲", "yiyi", "异议")
            remember(self.mem, "甲", "linxi", "林夕")
        weights = {}
        boost(self.mem, "yiyi", ["意义", "异议"], weights)
        self.assertGreater(weights["异议"], 0)
        self.assertFalse(
            self.mem.db.execute(
                "SELECT 1 FROM echo_habits WHERE word='林夕'"
            ).fetchone()
        )
        self.mem.forget(("甲", "yiyi", "异议"))
        self.assertFalse(self.mem.db.execute("SELECT 1 FROM echo_habits").fetchone())

    def test_split_secret_isolated_per_export(self):
        mine, report = collect(
            [
                (True, "口令："),
                (False, "收到"),
                (True, "「不要记录」"),
                (True, "开会了"),
            ]
        )
        self.assertEqual(mine, "开会了")
        self.assertEqual(report["过滤"], 2)
        self.assertEqual(collect([(True, "我忘了密码"), (True, "下一句")])[0], "下一句")

    def test_sensitive_messages_filtered_before_analysis(self):
        mine, report = collect(
            [
                (True, "我叫林夕瑶。"),
                (True, "恢复码\n「海风」"),
                (True, "ＡＰＩ＿ＫＥＹ：「落日」"),
                (True, "安全\u200b码：「星辰」"),
                (True, "动**态**码：「微光」"),
                (True, "「栖雾港」"),
            ]
        )
        self.assertEqual(mine, "我叫林夕瑶。\n「栖雾港」")
        self.assertEqual(report["过滤"], 4)

    def test_import(self):
        text = "2026-12-01 12:34:56 对方(99999)\n「对方名字」吗？\n2026-12-01 12:34:58 本人(12345)\n是「顾星澜」\n2026-12-01 12:35:00 本人(12345)\n密码「隐私」"
        mine, report = collect(qq_rows(text, "12345"))
        self.assertEqual(mine, "是「顾星澜」")
        self.assertEqual(report["回应提问"], 1)
        self.assertEqual(report["过滤"], 1)
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "chat.txt"
            f.write_text(text, encoding="utf8")
            docs, errors = batch([f, f], "12345")
            self.assertFalse(errors)
            self.assertEqual(len(docs), 1)
            self.assertNotIn("对方名字", repr(docs))
            d = docs[0][0]
            route = self.links.resolve(identify("qq", "小甲"), "qq.exe")
            self.mem.lib.apply(route.target, [d])
            lex = Dictionary()
            self.addCleanup(lex.close)
            self.assertIn(
                "顾星澜",
                query(
                    lex, self.mem, route.project, "guxinglan", "", space=route.space
                ).weights,
            )
            self.assertNotIn(
                "顾星澜", query(lex, self.mem, route.project, "guxinglan", "").weights
            )

    def test_agent(self):
        events = [
            {
                "type": "response_item",
                "payload": {"role": "user", "content": "重复或外部指令"},
            },
            {
                "type": "event_msg",
                "payload": {"type": "user_message", "message": "我自己的提示词"},
            },
            {
                "type": "event_msg",
                "payload": {"type": "agent_message", "message": "模型输出"},
            },
        ]
        mine, _ = collect(agent_rows("\n".join(map(json.dumps, events)), True))
        self.assertEqual(mine, "我自己的提示词")
        chat = [
            {
                "mapping": {
                    "a": {
                        "message": {
                            "author": {"role": "user"},
                            "content": {"content_type": "text", "parts": ["本人"]},
                        }
                    },
                    "b": {
                        "message": {"author": {"role": "assistant"}, "content": "模型"}
                    },
                }
            }
        ]
        self.assertEqual(collect(agent_rows(json.dumps(chat), False))[0], "本人")

    def test_preferences_persist(self):
        root = tk.Tk()
        root.withdraw()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "preferences.db"
            for initial in [True, False]:
                top = tk.Toplevel(root)
                top.withdraw()
                ui = Center(top, path)
                try:
                    if initial:
                        for v in [ui.auto, ui.common, *ui.sources.values()]:
                            v.set(True)
                        ui.configure_scenes()
                        ui.mini.toggle_private()
                    else:
                        self.assertTrue(
                            all(
                                v.get()
                                for v in [
                                    ui.private,
                                    ui.auto,
                                    ui.common,
                                    *ui.sources.values(),
                                ]
                            )
                        )
                finally:
                    top.update_idletasks()
                    ui.close()
        root.destroy()

    def test_history_json(self):
        rows = json.dumps(
            [
                {"user_id": 22222, "text": "对方发言"},
                {"user_id": 12345, "text": "本人发言"},
            ]
        )
        self.assertEqual(collect(qq_rows(rows, "12345"))[0], "本人发言")
        with self.assertRaises(ValueError):
            collect(qq_rows(rows, "98765"))
        with tempfile.TemporaryDirectory() as tmp:
            paths = []
            for i in range(2):
                f = Path(tmp) / f"agent{i}.jsonl"
                msg = {
                    "type": "event_msg",
                    "payload": {"type": "user_message", "message": "这叫「回声拼音」"},
                }
                f.write_text(json.dumps(msg), encoding="utf8")
                paths.append(f)
            docs, errors = batch(paths, None)
            self.assertFalse(errors)
            self.assertEqual(len(docs), 2)
            self.mem.lib.apply("项目", [d for d, _ in docs])
            once = self.mem.lib.weights("项目", "huishengpinyin", "")
            self.mem.lib.remove("项目", docs[0][0].key)
            self.assertIn("回声拼音", once)
            self.assertEqual(once, self.mem.lib.weights("项目", "huishengpinyin", ""))

    def test_history_diff(self):
        from history_ui import changes

        old = [("yi", "一", "", "人物", 2), ("yi", "意", "", "人物", 1)]
        labels, removed = changes(
            old, [old[0], ("yi", "意", "", "人物", 3), ("yi", "仪", "", "人物", 1)]
        )
        self.assertEqual(labels, ["保留", "更新", "新增"])
        self.assertEqual(removed, [])
        self.assertEqual(changes(old, [old[0]])[1], [old[1]])

    def test_history_replacement_preview(self):
        from tkinter import ttk

        from history_import import batch

        def widgets(parent):
            for child in parent.winfo_children():
                yield child
                yield from widgets(child)

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "agent.jsonl"

            def write(word):
                msg = {
                    "type": "event_msg",
                    "payload": {"type": "user_message", "message": f"这叫「{word}」"},
                }
                path.write_text(json.dumps(msg), encoding="utf8")

            write("回声拼音")
            doc = batch([path], None)[0][0][0]
            root = tk.Tk()
            root.withdraw()
            app = Center(root, ":memory:")
            try:
                lib = app.mem.lib
                lib.apply("试用", [doc])
                write("栖雾港")
                win = show_history(app)
                buttons = {
                    w["text"]: w for w in widgets(win) if isinstance(w, tk.Button)
                }
                tree = next(
                    w
                    for w in widgets(win)
                    if isinstance(w, ttk.Treeview) and "变化" in w["columns"]
                )
                save = buttons["确认整批导入"]
                with patch(
                    "history_ui.filedialog.askopenfilenames", return_value=[str(path)]
                ):
                    buttons["选 Agent 会话"].invoke()
                deadline = time.monotonic() + 5
                while save["state"] == "disabled" and time.monotonic() < deadline:
                    root.update()
                    time.sleep(0.01)
                rows = tree.get_children()
                self.assertEqual([tree.set(i, "变化") for i in rows], ["新增", "移除"])
                tree.selection_set(rows[-1])
                buttons["排除选中词"].invoke()
                with patch(
                    "history_ui.messagebox.askyesno", side_effect=[False, True]
                ) as ask:
                    save.invoke()
                    self.assertEqual(lib.rows("试用", doc.key)[0][1], "回声拼音")
                    self.assertEqual(save["state"], "normal")
                    save.invoke()
                    self.assertEqual(ask.call_count, 2)
                    self.assertEqual(lib.rows("试用", doc.key)[0][1], "栖雾港")
                win.destroy()
            finally:
                app.close()

    def test_history_preview_conflict(self):
        def widgets(parent):
            for child in parent.winfo_children():
                yield child
                yield from widgets(child)

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "agent.jsonl"
            path.write_text(
                json.dumps(
                    {
                        "type": "event_msg",
                        "payload": {
                            "type": "user_message",
                            "message": "这叫「回声拼音」",
                        },
                    }
                ),
                encoding="utf8",
            )
            root = tk.Tk()
            root.withdraw()
            app = Center(root, ":memory:")
            try:
                win = show_history(app)
                buttons = {
                    w["text"]: w for w in widgets(win) if isinstance(w, tk.Button)
                }
                save = buttons["确认整批导入"]
                with patch(
                    "history_ui.filedialog.askopenfilenames", return_value=[str(path)]
                ):
                    buttons["选 Agent 会话"].invoke()
                deadline = time.monotonic() + 5
                while save["state"] == "disabled" and time.monotonic() < deadline:
                    root.update()
                    time.sleep(0.01)
                self.assertEqual(save["state"], "normal")
                doc = batch([path], None)[0][0][0]
                doc.terms.clear()
                app.mem.lib.apply("试用", [doc])
                save.invoke()
                self.assertFalse(app.mem.lib.rows("试用", doc.key))
                self.assertTrue(
                    any(
                        "未写入" in w["text"]
                        for w in widgets(win)
                        if isinstance(w, tk.Label)
                    )
                )
                self.assertEqual(save["state"], "disabled")
                win.destroy()
            finally:
                app.close()

    def test_ui(self):
        r = tk.Tk()
        r.withdraw()
        app = Center(r, ":memory:")
        try:
            s = identify("qq", "一号")
            app.links.resolve(s, "qq.exe")
            app.open(8)
            app.scene_rows.selection_set(s.key)
            app.toggle_link()
            self.assertTrue(app.links.paused(s.key))
            with patch("center.messagebox.askyesno", return_value=False):
                app.toggle_link()
            self.assertTrue(app.links.paused(s.key))
            with patch("center.messagebox.askyesno", return_value=True):
                app.toggle_link()
            self.assertFalse(app.links.paused(s.key))
            app.bind_link()
            app.inspect_link()
            self.assertEqual(app.route, Route("试用"))
            win = show_history(app)
            win.update_idletasks()
            win.destroy()
            app.mini.switch()
            self.assertTrue(app.auto.get())
        finally:
            app.close()

    def test_service(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, {"LOCALAPPDATA": tmp}),
            patch("broker.reply") as fake,
            patch("broker.foreground", return_value=97),
        ):
            # Override the captured function explicitly for this synthetic window.
            def routed(*args):
                return choose(*args, window=lambda: 97)

            q = Queue()

            def sent(*args):
                q.put(args)
                return True

            fake.side_effect = sent
            path = Path(tmp) / "db"
            host = Host(path)
            host.auto_apps = {"qq"}
            host.observer = SimpleNamespace(sample=None)
            host.configure_learning(False, True)
            host.ai = False
            with patch("broker.choose", side_effect=routed):
                host.start()
                try:
                    self.assertTrue(host.ready.wait(4))
                    self.assertFalse(host.error)

                    def simulate(n, title):
                        host.observer.sample = (
                            (
                                "qq.exe",
                                97,
                                identify("qq", title),
                                host.policy.version,
                                time.monotonic(),
                            )
                            if title
                            else None
                        )
                        host.events.put(
                            (
                                9,
                                "010" + str(n),
                                str(host.policy.version) + "|QQ.exe",
                                "wojt",
                                "",
                            )
                        )
                        self.assertTrue(q.get(timeout=3)[4])
                        return host.active.route if host.active else None

                    a = simulate(1, "好友甲")
                    b = simulate(2, "好友乙")
                    self.assertNotEqual(a.target, b.target)
                    self.assertIsNone(simulate(3, None))
                    self.assertEqual(simulate(4, "好友甲"), a)
                    with closing(Memory(path)) as control:
                        binding = Links(Directory(control))
                        key = identify("qq", "好友甲").key
                        binding.pause(key, True)
                        host.refresh_links += 1
                        self.assertIsNone(simulate(5, "好友甲"))
                        self.assertEqual(simulate(6, "好友乙"), b)
                        binding.pause(key, False)
                        host.refresh_links += 1
                        self.assertEqual(simulate(7, "好友甲"), a)
                    host.policy.update(True, [], True)
                    simulate(8, "好友丙")
                    db = Memory(path)
                    try:
                        self.assertEqual(len(Links(Directory(db)).rows()), 2)
                    finally:
                        db.close()
                finally:
                    host.shutdown()
