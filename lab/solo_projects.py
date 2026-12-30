"""Trial-only storage choice and project vocabulary controls."""

import sqlite3
import time
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

from mini import raw_entry

BG = "#eff5f6"
TEAL = "#00695e"
INK = "#173548"
FONT = "Microsoft YaHei UI"


def button(parent, title, command, primary=False):
    return tk.Button(
        parent,
        text=title,
        command=command,
        font=(FONT, -15),
        padx=12,
        pady=6,
        relief="flat",
        bg=TEAL if primary else "white",
        fg="white" if primary else TEAL,
        cursor="hand2",
    )


def choose_storage(root, *, packaged=False):
    root.title("Echo 回声拼音 · 选择试用词库")
    pane = tk.Frame(root, bg=BG, padx=24, pady=22)
    pane.pack()

    def line(text, size=15):
        tk.Label(
            pane, text=text, justify="left", font=(FONT, -size), bg=BG, fg=INK
        ).pack(anchor="w", pady=6)

    line("本次试用的词库保存在哪里？", 21)
    line("临时词库每次从空白开始，退出后清空。")
    line(
        "本地词库会在本机独立保存项目和词条，下一次选择本地时可继续使用。\n项目名、词语、拼音和使用记录以明文保存，不写入正式词库。"
    )
    line(
        "默认无痕，不读取原版设置或词条，不继承软件排除规则。"
        if packaged
        else "只沿用正式版的无痕和排除设置，不导入正式词条。"
    )
    result = tk.StringVar(root, "")
    actions = tk.Frame(pane, bg=BG)
    actions.pack(fill="x", pady=(14, 0))
    button(actions, "取消", lambda: result.set("cancel")).pack(side="left")
    temp = button(actions, "临时词库（默认）", lambda: result.set("temp"), True)
    temp.pack(side="right")
    button(actions, "使用本地词库", lambda: result.set("local")).pack(
        side="right", padx=10
    )
    root.protocol("WM_DELETE_WINDOW", lambda: result.set("cancel"))
    root.bind("<Escape>", lambda e: result.set("cancel"))
    root.bind("<Return>", lambda e: result.set("temp"))
    temp.focus_set()
    root.wait_variable(result)
    root.unbind("<Escape>")
    root.unbind("<Return>")
    root.protocol("WM_DELETE_WINDOW", root.destroy)
    pane.destroy()
    return result.get()


class Projects(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app.root)
        self.app = app
        self.host = app.host
        self.project = self.host.route.project
        self.displayed_route = None
        self.pending = None
        self.timer = None
        self.rows = []
        self.title("Echo · 试用项目词库")
        self.transient(app.root)
        self.configure(bg=BG, padx=18, pady=15)

        def row():
            frame = tk.Frame(self, bg=BG)
            frame.pack(fill="x", pady=5)
            return frame

        bar = row()
        tk.Label(bar, text="当前项目", font=(FONT, -15), bg=BG, fg=INK).pack(
            side="left"
        )
        self.box = ttk.Combobox(bar, state="readonly", width=23, font=(FONT, -16))
        self.box.pack(side="left", padx=10)
        self.box.set(self.project)
        self.box.bind("<<ComboboxSelected>>", self.switch)
        button(bar, "新建项目", self.create).pack(side="left")
        button(bar, "刷新", lambda: self.send("list")).pack(side="right")
        bar = row()
        tk.Label(bar, text="记忆范围", font=(FONT, -15), bg=BG, fg=INK).pack(
            side="left"
        )
        self.scope = ttk.Combobox(bar, state="readonly", width=23, font=(FONT, -16))
        self.scope.pack(side="left", padx=10)
        self.scope.bind("<<ComboboxSelected>>", self.select_person)
        button(bar, "新建对象", self.add_person).pack(side="left")
        self.remove_person = button(bar, "删除对象", self.drop_person)
        self.remove_person.pack(side="right")
        bar = row()
        self.sources = button(bar, "文档学习", self.open_sources)
        self.sources.pack(side="left")
        self.apps = button(bar, "软件绑定", self.open_apps)
        self.apps.pack(side="left", padx=10)
        self.details = tk.Label(bar, text="", font=(FONT, -13), bg=BG, fg=INK)
        self.details.pack(side="right")
        bar = row()
        button(bar, "个人模型", self.open_model, True).pack(side="left", padx=(0, 8))
        if app.local:
            button(bar, "保存模型", lambda: self.model_action(True)).pack(side="left")
            self.load_model = button(bar, "载入模型", lambda: self.model_action(False))
            self.load_model.pack(side="left", padx=8)
            self.saved = tk.Label(bar, text="", font=(FONT, -13), bg=BG, fg=INK)
            self.saved.pack(side="left")
        self.note = tk.Label(row(), text="", font=(FONT, -14), bg=BG, fg=TEAL)
        self.note.pack(anchor="w")
        body = row()
        self.list = tk.Listbox(
            body,
            font=(FONT, -16),
            height=10,
            width=64,
            exportselection=False,
            relief="flat",
            selectbackground=TEAL,
        )
        scroll = ttk.Scrollbar(body, command=self.list.yview)
        self.list.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.list.pack(side="left", fill="both", expand=True)
        bar = row()
        button(bar, "固定 / 取消固定", lambda: self.selected("pin")).pack(side="left")
        button(bar, "删除所选", lambda: self.selected("forget")).pack(
            side="left", padx=8
        )
        button(bar, "重置偏好", self.reset_learning).pack(side="left")
        button(bar, "清空当前列表", self.clear).pack(side="right")
        tk.Label(
            row(),
            text="填写汉字和全拼。回车或「记住」固定词条。「仅姓名栏」本次有效，需光标上下文。",
            font=(FONT, -14),
            bg=BG,
            fg=INK,
        ).pack(side="left")
        bar = row()
        self.word = tk.Entry(bar, width=14, font=(FONT, -17), relief="flat")
        self.word.pack(side="left", ipady=5)
        self.py = tk.Entry(bar, width=24, font=("Consolas", -17), relief="flat")
        self.py.pack(side="left", padx=8, ipady=5)
        raw_entry(self.py)
        self.py.bind("<Return>", lambda e: self.add())
        button(bar, "记住", self.add, True).pack(side="left")
        self.field_button = button(
            bar,
            "仅姓名栏",
            lambda: self.send(
                "add_field", self.word.get().strip(), self.py.get().strip()
            ),
        )
        self.field_button.pack(side="left", padx=8)
        button(bar, "完成", self.destroy).pack(side="right")
        self.bind("<Escape>", lambda e: self.destroy())
        self.send("list")

    def open_model(self):
        if not self.pending and not self.host.policy.private:
            return ModelPanel(self)

    def open_sources(self):
        if self.pending or self.host.route.space or self.host.document_view is None:
            return
        from lab.solo_sources import Sources

        return Sources(self)

    def open_apps(self):
        if self.pending or self.host.route.space:
            return
        from lab.solo_sources import Apps

        return Apps(self)

    def select_person(self, event=None):
        index = self.scope.current()
        if index >= 0:
            self.scope.current(self.active_index)
            self.send("person", self.names[index])

    def add_person(self):
        if self.pending:
            return
        name = simpledialog.askstring("新建对象", "当前项目中的对象名称", parent=self)
        if name:
            app = simpledialog.askstring(
                "指定软件",
                "只在这个程序内使用对象私有词，例如 QQ.exe。\n同一软件内的聊天对象需要手动切换。",
                parent=self,
            )
            if app:
                self.send("new_person", name, app)

    def confirm(self, action, title, prompt, *args):
        if self.pending or not self.displayed_route:
            return
        # A modal Tk prompt runs a nested event loop. Preserve the scope the
        # user saw through both the dialog and the broker's command queue.
        expected = self.host.policy.version, self.displayed_route
        if self.displayed_route != self.host.route:
            return self.note.configure(text="范围已变化，请刷新后重新确认。")
        if (
            messagebox.askyesno(title, prompt, parent=self, default="no")
            and self.winfo_exists()
        ):
            self.send(action, *args, expected=expected)

    def drop_person(self):
        route = self.displayed_route
        if route and route.space:
            self.confirm(
                "remove_person",
                "删除对象",
                f"删除「{route.person}」、全部私有词和已保存模型？项目通用词保留。",
                route.space,
            )

    def switch(self, event=None):
        target = self.box.get()
        self.box.set(self.project)
        if target != self.project:
            self.send("switch", target)

    def create(self):
        name = simpledialog.askstring("新建项目", "项目名称", parent=self)
        if name:
            self.send("create", name)

    def selected(self, action):
        if not self.list.curselection():
            self.note.configure(text="请先选择一条记录。")
            return
        item = self.rows[self.list.curselection()[0]]
        if item.level == "仅姓名栏":
            if action == "pin":
                self.note.configure(text="仅姓名栏的记录不写入磁盘，无法固定。")
            else:
                self.confirm(
                    "forget_field",
                    "移除姓名",
                    f"从本次姓名栏移除「{item.word}」？其他同名词条不变。",
                    item.key,
                )
            return
        if action == "pin":
            self.send(action, item.key, item.level != "永久")
        else:
            self.confirm(
                action,
                "删除词条",
                f"删除「{self.box.get()} / {self.scope.get()}」中的「{item.word}」及对应拼音记忆？同时清除本范围已保存模型。",
                item.key,
            )

    def model_action(self, save):
        if self.pending:
            return
        if not self.host.trial_train:
            self.note.configure(text="请先在试用窗口开启「个人排序训练」。")
            return
        detail = (
            "仅保存当前生效的权重和摘要密钥，由当前 Windows 账户保护。覆盖上次保存的模型，后续变化不会自动保存。"
            if save
            else "载入上次保存的模型，替换当前未保存的偏好。"
        )
        self.confirm(
            "save_model" if save else "load_model",
            "保存模型" if save else "载入模型",
            f"范围「{self.project} / {self.scope.get()}」\n{detail}\n将清空该范围的本次训练样本和回退记录。继续吗？",
        )

    def reset_learning(self):
        self.confirm(
            "reset_learning",
            "重置偏好",
            f"清除「{self.project} / {self.scope.get()}」的训练样本、内存及已保存的排序模型和续写反馈？词条和文档会保留。",
        )

    def clear(self):
        self.confirm(
            "clear",
            "清空词条",
            f"清空「{self.project} / {self.scope.get()}」的手动和自动记词，包括固定词？同时清除本范围已保存模型。文档与其他范围不变。",
        )

    def add(self):
        self.send("add", self.word.get().strip(), self.py.get().strip())

    def send(self, action, *args, expected=None):
        if self.pending is not None:
            return
        if action == "list":
            self.pending = self.host.request(
                action, self.host.route.project, panel=True
            )
        else:
            expected = expected or (self.host.policy.version, self.displayed_route)
            if (
                expected != (self.host.policy.version, self.host.route)
                or expected[1] != self.displayed_route
            ):
                return self.note.configure(
                    text="范围或隐私设置已变化，请刷新后重新确认。"
                )
            self.pending = self.host.request(
                action, self.project, *args, expected=expected, panel=True
            )
        self.box.configure(state="disabled")
        self.scope.configure(state="disabled")
        self.note.configure(text="正在更新…")
        self.timer = self.after(15, self.receive, action)

    def discard_display(self):
        self.displayed_route = None
        self.rows.clear()
        self.list.delete(0, "end")
        self.word.delete(0, "end")
        self.py.delete(0, "end")
        self.scope.set("")
        self.box.set("")
        self.details.configure(text="")
        if self.app.local:
            self.saved.configure(text="")
            self.load_model.configure(state="disabled")

    def receive(self, action):
        self.timer = None
        if self.host.policy.private:
            self.destroy()
            return
        if (
            not self.pending.done()
            and not self.host.stop.is_set()
            and not self.host.learn_error
        ):
            self.timer = self.after(25, self.receive, action)
            return
        job, self.pending = self.pending, None
        self.box.configure(state="readonly")
        self.scope.configure(state="readonly")
        if not job.done():
            job.cancel()
            self.note.configure(text="词库服务暂时不可用，请重新打开试用窗口。")
            return
        try:
            state, result = job.result()
        except (RuntimeError, ValueError, sqlite3.Error) as exc:
            if self.displayed_route != self.host.route:
                self.discard_display()
            self.note.configure(text=str(exc))
            return
        if (
            state is not self.host.panel_state
            or state.route != self.host.route
            or state.revision != self.host.policy.version
        ):
            self.discard_display()
            self.send("list")
            return
        if self.displayed_route != state.route:
            self.word.delete(0, "end")
            self.py.delete(0, "end")
        self.project, projects, self.rows = result
        self.names = ["", *[n for n, _ in state.people]]
        route = self.displayed_route = state.route
        self.active_index = self.names.index(getattr(route, "person", ""))
        self.scope.configure(
            values=["项目通用", *[f"{n} · {app}" for n, app in state.people]]
        )
        self.scope.current(self.active_index)
        self.remove_person.configure(state="normal" if route.space else "disabled")
        for control in (self.apps, self.sources):
            control.configure(state="disabled" if route.space else "normal")
        self.details.configure(
            text="同一软件换人时，请手动切换对象"
            if route.space
            else f"{state.documents} 份文档   ·   {state.bindings} 个绑定"
        )
        self.box.configure(values=projects)
        self.box.set(self.project)
        self.list.delete(0, "end")
        for item in self.rows:
            if item.level == "仅姓名栏":
                self.list.insert(
                    "end", f"  {item.word}    {item.py}     ·   仅姓名栏 · 本次有效"
                )
                continue
            level = (
                "固定"
                if item.level == "永久"
                else item.level
                + " · "
                + time.strftime("%m-%d %H:%M 到期", time.localtime(item.expires))
            )
            self.list.insert(
                "end",
                f"  {item.word}    {item.py}     ·   {level}    ·   {item.count} 次",
            )
        if action in (
            "add",
            "add_field",
            "switch",
            "person",
            "create",
            "new_person",
            "remove_person",
        ):
            self.word.delete(0, "end")
            self.py.delete(0, "end")
        self.note.configure(
            text=f"共 {len(self.rows)} 条。未固定词会过期，取消固定可能立即移除旧词。"
        )
        if self.app.local:
            self.load_model.configure(state="normal" if state.saved else "disabled")
            self.saved.configure(
                text="已保存 · 重置偏好可删除" if state.saved else "未保存 · 仅当前范围"
            )
        if action == "add_field":
            self.note.configure(
                text="开启光标上下文后，在「姓名：」「联系人：」等标签后输入。进入无痕或退出即清空。"
            )
        if action in ("save_model", "load_model", "reset_learning"):
            self.note.configure(
                text={
                    "save_model": "模型已保存，本次样本已清空。",
                    "load_model": "模型已载入，本次样本已清空。",
                    "reset_learning": "已清除当前范围的偏好和已保存模型。",
                }[action]
            )
        self.app.update_project()

    def destroy(self):
        if self.timer:
            self.after_cancel(self.timer)
        if self.pending:
            self.pending.cancel()
        self.rows.clear()
        self.app.panel = None
        super().destroy()


def evaluation_text(report):
    if "rollback" in report:
        return f"已{report['rollback']}回退。等待下一轮评估。"
    if not report.get("n"):
        return "暂无评估结果。保存或载入模型后，评估记录会清空。"
    n = report["n"]

    def score(key):
        value = report[key]
        return f"{value}/{n}（{value / n:.1%}）"

    result = "新模型已启用" if report["promote"] else "本轮未替换原有排序"
    return (
        f"原有排序    {score('previous')}    →    新模型    {score('new')}\n"
        f"基础排序    {score('base')}         词频对照    {score('memory')}\n"
        f"{result}。本轮使用 {report['train']} 条训练，另留 {n} 条验证。"
    )


class ModelPanel(tk.Toplevel):
    def __init__(self, panel):
        super().__init__(panel)
        self.host = panel.host
        self.route = self.host.route
        self.version = self.host.policy.version
        self.timer = self.pending = self.revision = None
        self.title("Echo · 个人模型")
        self.minsize(560, 1)
        self.transient(panel)
        self.configure(bg=BG, padx=22, pady=18)

        def line(text="", size=15, color=INK):
            label = tk.Label(
                self,
                text=text,
                anchor="w",
                justify="left",
                wraplength=510,
                bg=BG,
                fg=color,
                font=(FONT, -size),
            )
            label.pack(fill="x", pady=4)
            return label

        line(f"{panel.project}  /  {panel.scope.get()}", 15, TEAL)
        self.state_line = line("正在读取…", 22)
        self.progress = line()
        line("最近一轮 · 留出样本首选命中率", 17, TEAL)
        self.result = line()
        self.result.configure(height=3)
        line("验证结果只反映这批样本，不能代表日常打字准确率。", 13)
        line(
            (
                "已手动保存一份。载入或保存请返回项目词库。"
                if self.host.saved_model
                else "尚未手动保存模型。"
                if panel.app.local
                else "临时词库，退出即清空。"
            ),
            14,
        )
        self.hint = line("", 14, TEAL)
        bar = tk.Frame(self, bg=BG)
        bar.pack(fill="x", pady=(12, 0))
        self.rollback = button(bar, "回退上一版", self.confirm)
        self.rollback.pack(side="left")
        self.refresh = button(bar, "刷新", self.fetch)
        self.refresh.pack(side="left", padx=8)
        button(bar, "完成", self.destroy, True).pack(side="right")
        self.bind("<Escape>", lambda e: self.destroy())
        self.grab_set()
        self.fetch()

    def confirm(self):
        if self.revision is not None and messagebox.askyesno(
            "回退个人模型",
            "恢复当前范围在本次运行中的上一版？保留训练样本和磁盘存档。回退后无法再撤销，后续仍会训练。",
            parent=self,
            default="no",
        ):
            self.fetch("rollback_model", self.route, self.revision)

    def valid(self):
        return (
            not self.host.policy.private
            and self.host.route == self.route
            and self.host.policy.version == self.version
        )

    def fetch(self, action="model_info", *args):
        if not self.valid():
            self.destroy()
            return
        self.rollback.configure(state="disabled")
        self.refresh.configure(state="disabled")
        self.pending = self.host.request(action, self.route.project, *args)
        self.timer = self.after(20, self.receive)

    def receive(self):
        self.timer = None
        if not self.valid():
            self.destroy()
            return
        if not self.pending.done():
            if not self.host.stop.is_set() and not self.host.learn_error:
                self.timer = self.after(30, self.receive)
                return
            self.pending.cancel()
        job, self.pending = self.pending, None
        self.refresh.configure(state="normal")
        if not job.done() or job.cancelled():
            self.hint.configure(text="服务暂时不可用。")
            return
        try:
            info = job.result()
        except (RuntimeError, ValueError, sqlite3.Error) as exc:
            self.hint.configure(text=str(exc))
            return
        self.revision = info.rollback_rev
        self.state_line.configure(
            text="个人排序训练已关闭"
            if not info.enabled
            else "个人模型已启用"
            if info.active
            else "正在使用基础排序"
        )
        progress = (
            f"还需 {info.remaining} 条即可评估"
            if info.remaining
            else "已达到评估门槛，等待后台完成"
        )
        self.progress.configure(
            text=f"本次有效样本 {info.samples} 条  ·  {progress}"
            if info.enabled
            else "请在试用主窗口开启个人排序训练。"
        )
        self.result.configure(text=evaluation_text(info.report))
        self.hint.configure(
            text="可回退一次，仅影响当前范围。"
            if self.revision is not None
            else "本次运行暂无可回退的上一版个人模型。"
        )
        if self.revision is not None:
            self.rollback.configure(state="normal")

    def destroy(self):
        if self.timer:
            self.after_cancel(self.timer)
        if self.pending:
            self.pending.cancel()
        super().destroy()
