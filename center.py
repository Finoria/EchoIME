"""Echo for Windows. The service and the interactive preview share these controls."""

import ctypes as c
import math
import sqlite3
import subprocess
import sys
import time
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Queue
from threading import Event
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import ClassVar

import drama
import layers
import transfers
from activity import SCHEMA, Activity, days, executable
from cassotis import Dictionary
from dashboard import Dashboard
from docui import SAMPLE, DocumentPanel, confirm_import
from explain import Trace
from feedback import KINDS, THRESHOLD, Pace, Profile
from history_ui import show_history
from learning import management_stamp
from memory import Memory, field, spelling
from mini import Mini, raw_entry
from pipeline import feedback_for, pacing, query
from predict import DUAL_WARM, LOAD_MODES, make_engine, rank
from scenes import LABELS, Active, Links, Observer
from spaces import Directory, Route, prediction_epoch

WHITE = "#ffffff"
BG = "#f5f7fa"
ACTIVE = "#e6efff"
INK = "#192434"
MUTED = "#56667b"
LINE = "#e1e6ed"
BLUE = "#195dcc"
GREEN = "#11764e"
RED = "#b73939"
FONT = "Microsoft YaHei UI"
ICONS = "Segoe MDL2 Assets"
PAGES = [
    ("\ue765", "输入预览"),
    ("\ue8b7", "项目记忆"),
    ("\ue8e5", "导入文档"),
    ("\ue716", "对话对象"),
    ("\ue9d9", "学习与训练"),
    ("\ue713", "外观与输入"),
    ("\ue9d2", "输入统计"),
    ("\ue72e", "隐私与排除"),
    ("\ue8ab", "会话绑定"),
]
FACES = [FONT, "Microsoft YaHei", "SimSun"]
FONTS = ["微软雅黑 UI", "微软雅黑", "宋体"]
THEMES = ["浅色", "深色", "跟随系统"]
DESCRIPTIONS = [
    "输入拼音查看候选，按 Tab 逐段接受补全。",
    "管理当前项目的词语。切换对话对象后，这些通用词依然可用。",
    "从 TXT、Markdown 和 DOCX 提取词条。确认更新后才会写入当前项目。",
    "手动切换称呼和惯用语。自动识别范围请到「会话绑定」设置。",
    "光标上下文和自动记词会记住上次选择。个人训练只在本次运行中生效。",
    "自适应需在「学习与训练」开启试打反馈。样本不足时使用均衡。",
    "按本地日期汇总，仅保存数字，不记录输入原文、拼音或软件名。无痕和排除项不计入。",
    "排除的软件仍能用基础拼音。设置只影响 Echo，不改变其他软件自身的记录。",
    "仅识别已选程序的会话标题或网站。无痕及排除软件暂停识别。顶部用于手动选择，浮窗显示自动结果。",
]


def app_window(*, preview):
    """Give the two entry points distinct taskbar groups before Tk creates a window."""
    kind = "Preview" if preview else "ControlCenter"
    if sys.platform == "win32":
        try:
            c.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                c.c_wchar_p("EchoIME." + kind)
            )
        except (OSError, AttributeError):
            pass
    return tk.Tk()


def app_logo(window, *, preview):
    """Use the same mark on the taskbar, dialogs, dashboard and settings pages."""
    icons = Path(__file__).resolve().parent / "icons"
    name = "echo-preview" if preview else "echo"
    if sys.platform == "win32":
        icon_file = str(icons / (name + ".ico"))
        try:
            # Set both native icon slots before supplying the default for dialogs.
            window.iconbitmap(icon_file)
            window.iconbitmap(default=icon_file)
        except tk.TclError:
            pass  # Missing artwork must not prevent typing.
    try:
        return tk.PhotoImage(master=window, file=str(icons / (name + ".png")))
    except tk.TclError:
        return None


def box(parent, bg=None, **kw):
    return tk.Frame(parent, bg=bg or parent["bg"], **kw)


def band(parent, outer=0, **kw):
    b = box(parent, **kw)
    b.pack(fill="x", pady=outer)
    return b


def txt(parent, text, size=14, color=INK, bold=False, family=FONT, **kw):
    return tk.Label(
        parent,
        text=text,
        font=(family, -size, "bold" if bold else "normal"),
        bg=parent["bg"],
        fg=color,
        anchor="w",
        bd=0,
        padx=0,
        pady=0,
        justify="left",
        **kw,
    )


def icon(parent, code, size=18, color=BLUE):
    return txt(parent, code, size, color, family=ICONS)


def action(parent, title, command, primary=False, danger=False):
    base = BLUE if primary else BG
    hover = "#134ea7" if primary else ACTIVE
    b = tk.Button(
        parent,
        text=title,
        command=command,
        bg=base,
        fg=WHITE if primary else RED if danger else BLUE,
        activebackground=hover,
        activeforeground=WHITE if primary else BLUE,
        font=(FONT, -14),
        padx=13,
        pady=6,
        relief="flat",
        bd=0,
        cursor="hand2",
    )
    b.bind("<Enter>", lambda e: b.configure(bg=hover))
    b.bind("<Leave>", lambda e: b.configure(bg=base))
    return b


def fieldbox(parent, var, width=15, size=15):
    return tk.Entry(
        parent,
        textvariable=var,
        width=width,
        font=(FONT, -size),
        bd=0,
        bg=WHITE,
        fg=INK,
        relief="flat",
        highlightthickness=1,
        highlightbackground="#c6d0db",
        highlightcolor=BLUE,
        insertbackground=BLUE,
    )


def combo(parent, var, values, width, fn):
    w = ttk.Combobox(
        parent,
        state="readonly",
        textvariable=var,
        values=values,
        width=width,
        font=(FONT, -14),
    )
    w.bind("<<ComboboxSelected>>", lambda e: fn())
    return w


def rule(parent):
    band(parent, bg=LINE, height=1)


def grid(parent, cols):
    f = box(parent, highlightthickness=1, highlightbackground=LINE)
    f.pack(fill="both", expand=True)
    view = ttk.Treeview(
        f, columns=[n for n, _ in cols], show="headings", selectmode="browse", height=4
    )
    for name, w in cols:
        view.heading(name, text=name, anchor="w")
        view.column(name, width=w, minwidth=35)
    scroll = ttk.Scrollbar(f, command=view.yview)
    view.config(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    view.pack(side="left", expand=True, fill="both")
    return view


def option(parent, title, caption, var, fn):
    f = band(parent, 6)
    btn = tk.Checkbutton(
        f,
        text=title,
        variable=var,
        command=fn,
        font=(FONT, -15),
        bg=WHITE,
        activebackground=WHITE,
        fg=INK,
        cursor="hand2",
        bd=0,
        highlightthickness=0,
    )
    btn.pack(anchor="w")
    txt(f, caption, 13, MUTED).pack(anchor="w", padx=24, pady=(3, 0))
    rule(parent)
    return btn


def rowlink(parent, symbol, title, caption, fn):
    f = band(parent)
    icon(f, symbol, 20, BLUE).pack(side="left", padx=(4, 18), pady=10)
    txt(f, title, 15, INK, True).pack(side="left")
    txt(f, caption, 13, MUTED).pack(side="left", padx=22)
    icon(f, "\ue76c", 13, MUTED).pack(side="right", padx=10)

    def tint(bg):
        for w in [f, *f.winfo_children()]:
            w.configure(bg=bg)

    for w in [f, *f.winfo_children()]:
        w.configure(cursor="hand2")
        w.bind("<Button-1>", lambda e: fn())
        w.bind("<Enter>", lambda e: tint(BG))
        w.bind("<Leave>", lambda e: tint(WHITE))
    rule(parent)


def stat():
    ps = c.WinDLL("psapi")
    fields = (c.c_size_t * 10)()
    if ps.GetProcessMemoryInfo(c.c_void_p(-1), c.byref(fields), c.sizeof(fields)):
        return f"{fields[2] / 1048576:.0f} MiB"
    return "—"


class Documents(DocumentPanel):
    def __init__(self, app, page):
        self.app = app
        self.lib = app.mem.lib
        self.pool = ThreadPoolExecutor(1, thread_name_prefix="reader")
        self.future = self.timer = self.detect = self.selected = None
        self.stop = Event()
        self.progress = Queue()
        self.preview = []
        self.target = ""
        bar = band(page)
        for name, fn in [
            ("选文档", self.files),
            ("选文件夹", self.folder),
            ("示例剧本", lambda: self.start([SAMPLE])),
            ("历史记录", lambda: show_history(app)),
        ]:
            action(bar, name, fn).pack(side="left", padx=(0, 7))
        self.apply_button = action(bar, "确认更新", self.apply, True)
        self.apply_button.pack(side="right")
        action(bar, "取消预览", self.invalidate).pack(side="right", padx=7)
        status = band(page, (7, 7))
        action(status, "重新分析所选文档", self.reanalyze).pack(side="right")
        self.skip_button = action(status, "跳过所选文档", self.skip_document)
        self.skip_button.pack(side="right", padx=6)
        self.info = txt(
            status,
            "选择文件后可预览提取结果，已导入的文档列在下方。",
            13,
            MUTED,
            wraplength=495,
        )
        self.info.pack(side="left")
        f = box(page)
        f.pack(fill="both", expand=True)
        a = box(f, width=202)
        a.pack(side="left", fill="y", padx=(0, 12))
        a.pack_propagate(False)
        b = box(f)
        b.pack(side="left", fill="both", expand=True)
        self.files_view = grid(a, [("文档", 128), ("词条", 44)])
        self.files_view.bind("<<TreeviewSelect>>", self.show)
        self.words = grid(
            b, [("词语", 109), ("拼音", 118), ("角色", 74), ("类型", 59), ("次数", 41)]
        )
        self.words.bind("<Double-1>", lambda e: self.try_word())
        self.summary = txt(page, "", 13, MUTED)
        self.summary.pack(fill="x", pady=9)
        bar = band(page, (0, 13))
        for name, fn in [
            ("试打选中词", self.try_word),
            ("预览排除词", self.exclude),
            ("全局共享 / 取消", self.share),
            ("按文档定位项目", self.locate),
        ]:
            action(bar, name, fn).pack(side="left", padx=(0, 6))
        action(bar, "移除文档", self.remove, danger=True).pack(side="right")
        rule(page)
        bar = band(page, (12, 0))
        txt(bar, "说话角色").pack(side="left")
        self.actor = combo(bar, app.role, ["自动识别"], 12, app.sync)
        self.actor.pack(side="left", padx=12)
        txt(bar, "文档口癖", 13, MUTED).pack(side="left")
        action(bar, "对白模拟", app.open_workshop, True).pack(side="right")
        app.cast_state = txt(bar, "未启用", 12, MUTED)
        app.cast_state.pack(side="right", padx=8)
        self.refresh()

    def refresh(self):
        super().refresh()
        choices = ["自动识别", *self.app.book.roles(self.project())]
        self.actor.configure(values=choices)
        if self.app.role.get() not in choices:
            self.app.role.set(choices[0])
            self.app.sync()

    def apply(self):
        n = len(self.preview)
        if super().apply():
            self.info.config(text=f"已更新 {n} 份文档，可从下方选择说话角色。")

    def show(self, *args):
        super().show(*args)
        value = self.summary.cget("text")
        if "   /   " in value:
            self.summary.config(text=value.split("   /   ", 1)[1])

    def route(self, choices):
        if len(choices) == 1:
            self.app.project.set(choices[0])
            self.app.change_project()
        else:
            self.app.message(
                "关联多个项目，请手动选择" if choices else "未找到关联的项目"
            )

    def try_role(self, role, py="yiyi"):
        if not self.ready():
            return
        self.app.role.set(role or "自动识别")
        self.app.sync()
        self.app.try_word(py)


class TransferDialog:
    def __init__(self, app):
        self.app = app
        self.target = app.route.project
        self.mem = app.mem
        self.source = tk.StringVar(app.r)
        self.mode = tk.StringVar(app.r, value="继承")
        self.search = tk.StringVar(app.r)
        self.rows = {}
        w = self.w = tk.Toplevel(app.r, bg=WHITE)
        w.title("项目间选词 · " + self.target)
        w.transient(app.r)
        w.minsize(630, 505)
        body = box(w, padx=22, pady=18)
        body.pack(fill="both", expand=True)
        txt(body, "接收项目  " + self.target, 18, INK, True).pack(anchor="w")
        txt(
            body,
            "仅列出来源项目自身的通用词。不含对象私有词、角色口癖或其他项目传入的词。",
            13,
            MUTED,
        ).pack(anchor="w", pady=(5, 12))
        tabs = self.tabs = ttk.Notebook(body)
        tabs.pack(fill="both", expand=True)
        page = box(tabs, WHITE, padx=12, pady=10)
        history = box(tabs, WHITE, padx=12, pady=10)
        tabs.add(page, text="  选词转入  ")
        tabs.add(history, text="  已接收与撤销  ")
        row = band(page, (0, 10))
        txt(row, "来源项目").pack(side="left")
        choices = [p for p in app.book.projects() if p != self.target]
        combo(row, self.source, choices, 18, self.load).pack(side="left", padx=8)
        fieldbox(row, self.search, 16).pack(side="right", ipady=3)
        txt(row, "词语或拼音  ", 13, MUTED).pack(side="right")
        self.search.trace_add("write", lambda *_: self.render())
        bar = band(page, (0, 8))
        for mode, desc in [
            ("继承", "随源词删除或到期失效"),
            ("合并", "保留独立副本，直到撤销或清空"),
        ]:
            tk.Radiobutton(
                bar,
                text=mode + " · " + desc,
                variable=self.mode,
                value=mode,
                font=(FONT, -13),
                bg=WHITE,
                activebackground=WHITE,
            ).pack(side="left", padx=(0, 12))
        self.tree = grid(
            page, [("词语", 190), ("拼音", 180), ("来源", 92), ("本项目", 90)]
        )
        self.tree.configure(selectmode="extended", height=9)
        self.tree.bind("<<TreeviewSelect>>", lambda _: self.status())
        row = band(page, (10, 0))
        self.note = txt(row, "", 13, MUTED)
        self.note.pack(side="left")
        self.confirm = action(row, "确认选词…", self.commit, True)
        self.confirm.pack(side="right")
        txt(
            history,
            "选中批次查看词语。撤销只移除该批次，不删除本地已有的词。",
            13,
            MUTED,
        ).pack(anchor="w", pady=(0, 8))
        self.log = grid(
            history, [("接收时间", 163), ("来源项目", 194), ("方式", 82), ("词数", 65)]
        )
        self.log.bind("<<TreeviewSelect>>", self.inspect)
        self.detail = grid(history, [("词语", 245), ("拼音", 260)])
        row = band(history, (10, 0))
        self.summary = txt(row, "", 13, MUTED)
        self.summary.pack(side="left")
        action(row, "撤销选中批次", self.undo, danger=True).pack(side="right")
        row = band(body, (10, 0))
        self.hint = txt(row, "", 13, BLUE)
        self.hint.pack(side="left")
        action(row, "关闭", w.destroy).pack(side="right")
        self.local = transfers.available(self.mem, self.target)
        self.reload()
        self.status()
        if not choices:
            self.note.config(text="请先新建另一个项目并添加词条")
        w.bind("<Escape>", lambda _: w.destroy())
        w.grab_set()

    def load(self):
        self.rows = transfers.available(self.mem, self.source.get())
        self.render()

    def render(self):
        self.tree.delete(*self.tree.get_children())
        term = self.search.get().strip().lower()
        self.visible = [k for k in self.rows if term in "".join(k).lower()]
        for i, k in enumerate(self.visible):
            py, w = k
            self.tree.insert(
                "",
                "end",
                iid=str(i),
                values=(w, py, self.rows[k], "已有" if k in self.local else "—"),
            )
        self.status()

    def status(self):
        n = len(self.tree.selection())
        self.confirm.config(state="normal" if 1 <= n <= 500 else "disabled")
        text = (
            "请选择来源项目"
            if not self.source.get()
            else f"共 {len(self.visible)} 条   已选 {n} / 500   Ctrl 或 Shift 多选"
        )
        self.note.config(text=text)

    def commit(self):
        pairs = [self.visible[int(i)] for i in self.tree.selection()]
        source = self.source.get()
        mode = self.mode.get()
        if not pairs:
            return
        sample = "、".join(w for _, w in pairs[:8]) + ("…" if len(pairs) > 8 else "")
        explanation = (
            "来源词失效时同步停止调用。"
            if mode == "继承"
            else "即使来源删除，接收项目仍保留副本。"
        )
        if not messagebox.askyesno(
            "确认" + mode,
            f"{source} → {self.target}\n\n{sample}\n\n{mode} {len(pairs)} 个词？{explanation}不会覆盖同名词的本地权重。",
            parent=self.w,
            default="no",
        ):
            return
        try:
            batch, n = transfers.apply(self.mem, source, self.target, mode, pairs)
        except (ValueError, sqlite3.Error) as exc:
            messagebox.showerror("未转入", str(exc), parent=self.w)
            return
        self.changed(f"已{mode} {n} 条，跳过重复 {len(pairs) - n} 条")
        self.tree.selection_remove(*self.tree.selection())
        self.tabs.select(1)
        if n:
            self.log.selection_set(batch)

    def reload(self):
        self.log.delete(*self.log.get_children())
        self.detail.delete(*self.detail.get_children())
        rows = transfers.batches(self.mem.db, self.target)
        for bid, src, mode, n, stamp in rows:
            self.log.insert(
                "",
                "end",
                iid=bid,
                values=(
                    time.strftime("%Y-%m-%d %H:%M", time.localtime(stamp)),
                    src,
                    mode,
                    n,
                ),
            )
        self.summary.config(text=f"已接收 {len(rows)} 批")

    def inspect(self, *_):
        self.detail.delete(*self.detail.get_children())
        if self.log.selection():
            for py, w in self.mem.db.execute(
                "SELECT py,word FROM echo_transfers WHERE target=? AND batch=? ORDER BY py,word",
                (self.target, self.log.selection()[0]),
            ):
                self.detail.insert("", "end", values=(w, py))

    def undo(self):
        if not self.log.selection():
            return
        bid = self.log.selection()[0]
        _, src, mode, n = self.log.item(bid, "values")
        if messagebox.askyesno(
            "撤销本批次",
            f"撤销从「{src}」{mode}到「{self.target}」的 {n} 个词？保留本地词条和其他批次。",
            parent=self.w,
            default="no",
        ):
            removed = transfers.undo(self.mem.db, self.target, bid)
            self.changed(f"已撤销 {removed} 条")

    def changed(self, text):
        self.reload()
        a = self.app
        if a.engine:
            a.engine.purge()
        if a.host:
            a.host.configure_learning(
                a.learn.get(), a.ai.get() and not a.private.get() and a.names.get()
            )
        a.sync()
        if not layers.Layers.read(self.mem.db, self.target).knowledge:
            text += " · 项目知识已关闭，暂不调用"
        self.hint.config(text=text)


class LayerDialog:
    titles: ClassVar = {
        "knowledge": "项目知识",
        "common": "个人常用词偏好",
        "contact": "对象词库",
        "style": "角色风格",
    }

    def __init__(self, app):
        self.app = app
        self.route = app.route
        self.db = app.mem.db
        p = self.route.project
        current = layers.Layers.read(self.db, p)
        w = self.w = tk.Toplevel(app.r, bg=WHITE)
        w.title("记忆组合 · " + p)
        w.transient(app.r)
        w.resizable(False, False)
        body = box(w, padx=26, pady=20)
        body.pack()
        txt(body, "记忆组合", 22, INK, True).pack(anchor="w")
        txt(body, "当前项目  " + p, 14, BLUE).pack(anchor="w", pady=(4, 16))
        self.people = app.book.people(p)
        self.person = tk.StringVar(
            w,
            value=next(
                (n for n, k in self.people.items() if k == self.route.space), ""
            ),
        )
        self.role = tk.StringVar(w, value=self.route.role)
        self.flags = {}
        self.counts = {}
        self.buttons = {}
        self.pickers = {}
        for key, desc in [
            ("knowledge", "项目词条、通用文档词和其他项目主动共享的词"),
            ("common", "全局开关，与「会话绑定」同步。只共享常用词偏好"),
            ("contact", "按当前对话对象调用专属词条和导入词"),
            ("style", "按说话角色调用文档口癖和续写"),
        ]:
            rule(body)
            line = band(body, (10, 2))
            enabled = app.common.get() if key == "common" else getattr(current, key)
            flag = self.flags[key] = tk.BooleanVar(w, value=enabled)
            tk.Checkbutton(
                line,
                text=self.titles[key],
                variable=flag,
                bg=WHITE,
                activebackground=WHITE,
                fg=INK,
                font=(FONT, -15, "bold"),
                bd=0,
                highlightthickness=0,
            ).pack(side="left")
            b = self.buttons[key] = action(
                line, "清空", lambda k=key: self.erase(k), danger=True
            )
            b.pack(side="right")
            self.counts[key] = txt(line, "", 13, MUTED, width=12)
            self.counts[key].pack(side="right", padx=(14, 0))
            if key in ("contact", "style"):
                var, options = (
                    (self.person, list(self.people))
                    if key == "contact"
                    else (self.role, app.book.roles(p))
                )
                picker = self.pickers[key] = combo(line, var, options, 14, self.refresh)
                picker.pack(side="right")
                txt(line, "清空范围", 12, MUTED).pack(side="right", padx=6)
            txt(body, desc, 13, MUTED).pack(anchor="w", pady=(0, 10))
        rule(body)
        txt(
            body,
            "项目开关只控制调用，自动记词和训练仍由「学习与训练」管理。\n下拉框只选择清空范围，不切换当前会话。清空会立即生效。",
            13,
            MUTED,
        ).pack(anchor="w", pady=(12, 14))
        row = band(body)
        if p != "试用":
            action(row, "删除整个项目", self.delete_project, danger=True).pack(
                side="left"
            )
        action(row, "保存组合", self.save, True).pack(side="right")
        action(row, "取消", w.destroy).pack(side="right", padx=8)
        self.refresh()
        w.bind("<Escape>", lambda _: w.destroy())
        w.grab_set()

    def target(self):
        return Route(
            self.route.project, self.people.get(self.person.get(), ""), self.role.get()
        )

    def refresh(self):
        for key in self.titles:
            try:
                n = layers.count(self.db, self.target(), key)
            except ValueError:
                n = None
            self.counts[key].configure(
                text="请选择范围" if n is None else f"{n} 条记录"
            )
            self.buttons[key].configure(state="normal" if n else "disabled")

    def changed(self):
        a = self.app
        if a.engine:
            a.engine.purge()
        if a.host:
            a.host.share_habits = a.common.get()
            a.host.configure_learning(
                a.learn.get(), a.ai.get() and not a.private.get() and a.names.get()
            )
        a.load_words(False)
        a.load_words(True)
        a.docs.refresh()
        a.sync()
        if not a.raw.get() and not a.demo:
            a.refresh_after_forget()
        self.refresh()

    def save(self):
        prefs = layers.Layers(
            *(self.flags[k].get() for k in ("knowledge", "contact", "style"))
        )
        common = self.flags["common"].get()
        prefs.save(self.db, self.route.project, common)
        self.app.common.set(common)
        self.changed()
        self.w.destroy()
        self.app.message("已保存记忆组合，下次输入生效。")

    def delete_project(self):
        a = self.app
        p = self.route.project
        if a.project.get() != p or p == "试用":
            return
        try:
            preview = a.book.deletion_preview(p)
            _, people, links, copies = preview
            answer = simpledialog.askstring(
                "删除整个项目",
                f"将删除「{p}」和其中 {len(people)} 个对象、{links} 条会话绑定，"
                "包括词库、导入记录、训练数据、风格及反馈。\n"
                f"其他项目的继承词将失效，已合并的 {copies} 条独立副本保留。\n"
                "原文件、外部备份和全局统计保留。自动识别可能重新建档。\n\n"
                "无法撤销。请完整输入项目名称以确认。",
                parent=self.w,
            )
            if answer is None:
                return
            if answer != p or a.project.get() != p:
                return messagebox.showwarning(
                    "未删除", "项目名称不匹配。", parent=self.w
                )
            a.book.delete_project(p, preview)
        except (ValueError, sqlite3.Error) as exc:
            return messagebox.showerror("未删除", str(exc), parent=self.w)
        if a.wording:
            a.wording.model.forget_project(p)
        self.w.destroy()
        a.project.set("试用")
        a.change_project()
        a.projects.configure(values=a.book.projects())
        if a.lex:
            a.lex.clear_input_cache()
        if a.engine:
            a.engine.purge()
        if a.host:
            # Expire painted candidates and outstanding learning receipts without
            # changing any user switch or saving unrelated preferences.
            a.host.policy.update(a.private.get(), a.excluded, a.counting.get())
        a.refresh_binding()
        a.sample()
        a.load_words(False)
        a.load_words(True)
        a.message("已删除项目，已切回试用。")

    def erase(self, key):
        r = self.target()
        name = {
            "knowledge": r.project,
            "common": "所有项目",
            "contact": r.project + " / " + self.person.get(),
            "style": r.project + " / " + r.role,
        }[key]
        detail = {
            "knowledge": "删除本项目手动、自动、固定、文档通用词及接收的所有批次。其他项目继承这些词的记录也将失效，合并副本保留。保留角色口癖、对象词库和其他项目的共享源词。",
            "contact": "删除该对象的手动、自动、固定及历史导入词。保留对象、会话绑定和全局常用词偏好。",
            "style": "只删除此角色的文档口癖。保留通用词、其他角色和改写反馈。",
            "common": "删除所有项目和对象贡献的常用词偏好。保留项目及对象词库。",
        }[key]
        if key in ("knowledge", "contact"):
            detail += (
                "相关拼音的训练样本会随选词记录一起删除，可能重置该范围的排序模型。"
            )
        n = layers.count(self.db, r, key)
        if not n or not messagebox.askyesno(
            "确认清空" + self.titles[key],
            f"{name}  ·  {n} 条记录\n\n{detail}\n\n此操作不可撤销。确认清空？",
            parent=self.w,
            default="no",
            icon="warning",
        ):
            return
        layers.clear(self.db, r, key)
        if self.app.wording and key in ("contact", "knowledge"):
            model = self.app.wording.model
            model.rows.pop(
                model.scope(r.project, r.space if key == "contact" else ""), None
            )
        self.changed()
        self.app.message("已清空" + self.titles[key] + " · " + name)


class FeedbackDialog:
    def __init__(self, app):
        self.app = app
        self.project = app.project.get()
        self.data = app.mem.feedback
        self.example = None
        w = self.window = tk.Toplevel(app.r, bg=WHITE)
        w.transient(app.r)
        w.title("管理改写反馈")
        body = box(w, padx=22, pady=18)
        body.pack(fill="both", expand=True)
        txt(body, "试打反馈  ·  " + self.project, 18, INK, True, wraplength=650).pack(
            anchor="w"
        )
        txt(
            body,
            "最近 30 天的试打记录。仅预估启用反馈并选择自适应后的表现，不会开启采集或训练。",
            13,
            MUTED,
        ).pack(anchor="w", pady=6)
        bar = band(body, (4, 10))
        self.role = tk.StringVar(w)
        self.kind = tk.StringVar(w, "全部类型")
        self.roles = combo(bar, self.role, [], 18, self.filter)
        self.roles.pack(side="left")
        combo(bar, self.kind, ["全部类型", *KINDS], 10, self.filter).pack(
            side="left", padx=8
        )
        action(bar, "刷新", self.refresh).pack(side="right")
        if app.host:
            action(bar, "打开试打窗口", app.lab).pack(side="right", padx=8)
        else:
            action(bar, "载入虚构示例", self.sample).pack(side="right", padx=8)
        self.status = txt(body, "", 14, BLUE)
        self.status.pack(anchor="w", pady=(0, 9))
        self.tree = grid(
            body,
            [("时间", 128), ("类型", 94), ("原词", 148), ("改为", 148), ("续写", 85)],
        )
        self.tree.configure(height=9, selectmode="extended")
        self.tree.bind("<<TreeviewSelect>>", self.describe)
        self.detail = txt(body, "", 14, INK, wraplength=650)
        self.detail.pack(anchor="w", pady=10)
        bar = band(body)
        action(bar, "全选当前列表", self.select_all).pack(side="left")
        self.delete = action(bar, "撤销选中反馈", self.remove, danger=True)
        self.delete.pack(side="left", padx=10)
        action(bar, "关闭", w.destroy).pack(side="right")
        self.refresh()
        w.bind("<Escape>", lambda _: w.destroy())
        w.grab_set()

    def sample(self):
        # Example rows only live in this dialog, never in the preview database.
        self.example = [
            (str(i), "小林", "同音纠正", "yiyi", "意义", "异议", 0, time.time() - i)
            for i in range(3)
        ] + [
            (str(i), "小林", "跳过", "", "", "", 1, time.time() - i)
            for i in range(3, 9)
        ]
        self.role.set("角色 · 小林")
        self.kind.set("全部类型")
        self.refresh()

    def refresh(self):
        self.rows = (
            self.data.rows(self.project) if self.example is None else self.example
        )
        self.options = {"通用": ""}
        self.options.update(
            {
                "角色 · " + role: role
                for role in sorted({r[1] for r in self.rows if r[1]})
            }
        )
        self.roles.configure(values=list(self.options))
        if self.role.get() not in self.options:
            self.role.set(
                "通用"
                if any(not row[1] for row in self.rows) or not self.rows
                else list(self.options)[1]
            )
        self.filter()

    def filter(self):
        self.tree.delete(*self.tree.get_children())
        self.scope = self.options[self.role.get()]
        self.snapshot = [row for row in self.rows if row[1] == self.scope]
        for uid, _, kind, _, old, new, tail, stamp in self.snapshot:
            if self.kind.get() not in ("全部类型", kind):
                continue
            self.tree.insert(
                "",
                "end",
                iid=uid,
                values=(
                    time.strftime("%m-%d %H:%M:%S", time.localtime(stamp)),
                    kind,
                    old or "—",
                    new or "—",
                    "截短" if kind == "截短" else ("—", "未采用", "采用")[tail],
                ),
            )
        prefix = "虚构示例 · " if self.example is not None else ""
        self.status.config(
            text=f"{prefix}项目共 {len(self.rows)} 条    当前范围 {len(self.snapshot)} 条    列表显示 {len(self.tree.get_children())} 条"
        )
        self.describe()

    def select_all(self):
        self.tree.selection_set(self.tree.get_children())
        self.describe()

    @staticmethod
    def mode(profile):
        pace = profile.pace("自适应")
        return pace.mode if isinstance(pace, Pace) else pace

    def describe(self, *_):
        ids = set(self.tree.selection())
        self.delete.config(state="normal" if ids else "disabled")
        before = Profile.from_history(self.snapshot)
        after = Profile.from_history(self.snapshot, ids)
        text = f"自适应策略预估    {self.mode(before)}"
        if ids:
            text += f" → {self.mode(after)}    ·    选中 {len(ids)} 条"
            keys = {row[2:6] for row in self.snapshot if row[0] in ids and row[4]}
            if len(keys) == 1:
                key = keys.pop()
                _, py, old, new = key
                text += f"\n{py}  {old} → {new or '删除'}    净次数 {before.net(key)} → {after.net(key)}，{THRESHOLD} 次起可影响建议"
        elif self.tree.get_children():
            text += "\n按住 Ctrl 可多选。撤销预估会计入该范围内其他类型的记录。"
        else:
            text += "\n当前列表没有记录。"
        self.detail.config(text=text)

    def remove(self):
        ids = set(self.tree.selection())
        if not ids:
            return
        prefix = "虚构示例 · " if self.example is not None else ""
        if not messagebox.askyesno(
            "撤销选中反馈",
            f"{prefix}从「{self.project}」的「{self.role.get()}」移除选中的 {len(ids)} 条试打反馈？\n\n"
            "词库、文档和个人训练样本保留。删除后无法撤销。",
            parent=self.window,
            default="no",
        ):
            return
        if self.example is not None:
            self.example = [row for row in self.example if row[0] not in ids]
        else:
            try:
                self.data.remove_selected(self.project, self.scope, self.snapshot, ids)
            except (ValueError, sqlite3.Error) as ex:
                messagebox.showwarning("未撤销反馈", str(ex), parent=self.window)
            else:
                self.app.refresh_after_forget()
        self.refresh()


class Center:
    def __init__(self, r, path, host=None):
        self.r, self.host = r, host
        self.mem = Memory(path)
        self.book = Directory(self.mem)
        self.closed = False
        self.pending_management = None
        self.lex = None
        self.engine = None
        self.job = None
        self.wording = None
        self.poll = None
        self.preview_stamp = None
        self.project = tk.StringVar(value="试用")
        self.person = tk.StringVar(value="未选择")
        self.role = tk.StringVar(value="自动识别")
        self.route = Route("试用")
        self.map = {}
        self.cfg = self.book.config()
        self.mem.db.execute(SCHEMA)
        self.private = tk.BooleanVar(value=self.cfg.get("private", "0") == "1")
        self.counting = tk.BooleanVar(value=self.cfg.get("counting", "1") == "1")
        self.excluded = set(self.cfg.get("excluded", "").splitlines())
        self.activity = host.activity if host else Activity()
        if host:
            host.policy.update(self.private.get(), self.excluded, self.counting.get())
        self.theme = tk.StringVar(value=self.cfg.get("theme", THEMES[0]))
        self.font = tk.StringVar(value=self.cfg.get("font", FONTS[0]))
        self.size = tk.StringVar(value=self.cfg.get("size", "12"))
        self.mode = tk.StringVar(value=self.cfg.get("mode", "均衡"))
        self.load_modes = LOAD_MODES + ((DUAL_WARM,) if "--dual" in sys.argv else ())
        saved = self.cfg.get("load_mode", LOAD_MODES[0])
        # Opening the fallback must not reset the dual launcher's preference.
        self.fallback_load = saved == DUAL_WARM and DUAL_WARM not in self.load_modes
        self.load_mode = tk.StringVar(value="启动预热" if self.fallback_load else saved)
        self.preview_warm = False
        self.last_lookup = time.monotonic()
        self.ai = tk.BooleanVar(value=self.cfg.get("ai", "1") == "1")
        self.correct = tk.BooleanVar()
        self.learn = tk.BooleanVar()
        self.names = tk.BooleanVar(value=self.cfg.get("names", "0") == "1")
        self.context_enabled = tk.BooleanVar(
            value=self.cfg.get("context_enabled", "0") == "1"
        )
        self.follow = tk.BooleanVar(value=self.cfg.get("follow", "1") == "1")
        self.current = 0
        self.home_active = False
        self.model_label = "双模型" if "--dual" in sys.argv else "单模型"
        self.pages = []
        self.nav = []
        self.note_timer = None
        self.raw = tk.StringVar()
        self.result = tk.StringVar()
        self.terms = []
        self.tails = []
        self.pace_status = ""
        self.trace = Trace()
        self.pending_scores = None
        self.early_choice = None
        self.page = 0
        self.demo = True
        self.busy = False
        r.title("Echo  回声拼音  ·  " + ("控制中心" if host else "界面预览"))
        self.logo = app_logo(r, preview=not host)
        r.configure(bg=WHITE)
        r.minsize(940, 660)
        width, height = 1030, 720
        r.geometry(
            f"{width}x{height}+{max(0, (r.winfo_screenwidth() - width) // 2)}+{max(0, (r.winfo_screenheight() - height) // 2 - 25)}"
        )
        style = ttk.Style(r)
        style.theme_use("clam")
        style.configure(
            "TCombobox",
            padding=(8, 6),
            bordercolor=LINE,
            arrowcolor=MUTED,
            arrowsize=13,
            lightcolor=WHITE,
            darkcolor=WHITE,
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", WHITE)],
            background=[("readonly", WHITE)],
            foreground=[("readonly", INK)],
            selectbackground=[("readonly", WHITE)],
            selectforeground=[("readonly", INK)],
        )
        style.configure(
            "Treeview",
            font=(FONT, -14),
            rowheight=36,
            borderwidth=0,
            foreground=INK,
            fieldbackground=WHITE,
        )
        style.configure(
            "Treeview.Heading",
            font=(FONT, -13),
            padding=(5, 7),
            background=BG,
            foreground=MUTED,
            relief="flat",
        )
        style.map(
            "Treeview",
            background=[("selected", ACTIVE)],
            foreground=[("selected", BLUE)],
        )
        r.option_add("*TCombobox*Listbox.font", (FONT, -14))
        side = self.side = box(r, BG, width=198)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        brand = band(side, (14, 10))
        if self.logo:
            tk.Label(brand, image=self.logo, bg=BG, bd=0).pack(
                side="left", padx=(24, 10)
            )
        txt(brand, "Echo", 25, INK, True, family="Segoe UI").pack(side="left")
        txt(brand, "回声", 13, MUTED).pack(side="left", padx=8, pady=(6, 0))
        self.back = action(side, "←  返回首页    Ctrl + 0", self.show_home)
        self.back.pack(fill="x", padx=13, pady=(0, 6))
        for i, (code, text) in enumerate(PAGES):
            if i in (1, 4):
                txt(side, "记忆管理" if i == 1 else "偏好设置", 12, MUTED).pack(
                    anchor="w", padx=26, pady=(14, 5)
                )
            f = box(side)
            f.pack(fill="x", padx=13, pady=2)
            mark = box(f, width=3, height=23)
            mark.pack(side="left")
            icon(f, code, 17, MUTED).pack(side="left", padx=(12, 13), pady=8)
            txt(f, text, 15).pack(side="left")
            self.nav.append(f)
            for w in [f, *f.winfo_children()]:
                w.configure(cursor="hand2")
                w.bind("<Button-1>", lambda e, n=i: self.open(n))
                w.bind("<Enter>", lambda e, n=i: self.paint_nav(n, True))
                w.bind("<Leave>", lambda e, n=i: self.paint_nav(n))
            r.bind(f"<Control-Key-{i + 1}>", lambda e, n=i: self.open(n))
        bottom = box(side)
        bottom.pack(side="bottom", fill="x", padx=22, pady=13)
        self.status = txt(bottom, "正在启动…" if host else "独立预览模式", 13, GREEN)
        self.status.pack(anchor="w")
        self.version_label = txt(
            bottom,
            "r167 · " + ("日用" if host else "试打") + " · " + self.model_label,
            12,
            MUTED,
            family="Segoe UI",
        )
        self.version_label.pack(anchor="w", pady=(5, 0))
        self.divider = box(r, LINE, width=1)
        self.divider.pack(side="left", fill="y")
        right = self.right = box(r)
        right.pack(side="left", fill="both", expand=True)
        top = self.toolbar = band(right, 0, padx=32, pady=10)
        txt(top, "项目", 14, MUTED).pack(side="left")
        self.projects = combo(
            top, self.project, self.book.projects(), 14, self.change_project
        )
        self.projects.configure(
            postcommand=lambda: self.projects.configure(values=self.book.projects())
        )
        self.projects.pack(side="left", padx=(10, 7))
        action(top, "＋ 新建", self.create_project).pack(side="left")
        txt(top, "对话对象", 14, MUTED).pack(side="left", padx=(25, 10))
        self.people = combo(top, self.person, ["未选择"], 12, self.sync)
        self.people.configure(
            postcommand=lambda: self.people.configure(
                values=["未选择", *self.book.people(self.project.get())]
            )
        )
        self.people.pack(side="left")
        action(top, "管理", lambda: self.open(3)).pack(side="left", padx=8)
        self.role_tag = txt(top, "", 12, BLUE)
        self.role_tag.pack(side="right")
        self.toolbar_rule = band(right, bg=LINE, height=1)
        footer = self.footer = box(right)
        footer.pack(side="bottom", fill="x", padx=32, pady=8)
        self.note = txt(footer, "", 13, MUTED)
        action(
            footer, "最小化" if host else "关闭预览", r.iconify if host else self.close
        ).pack(side="right")
        if host:
            action(footer, "退出服务", self.close).pack(side="right", padx=9)
        self.note.pack(side="left", fill="x", expand=True)
        wrapper = box(right)
        wrapper.pack(fill="both", expand=True, padx=34)
        self.title = txt(wrapper, "", 25, INK, True)
        self.desc = txt(wrapper, "", 14, MUTED)
        for build in [
            self.home,
            lambda page: self.words(page, False),
            self.documents,
            lambda page: self.words(page, True),
            self.training,
            self.appearance,
            self.stats_page,
            self.privacy_page,
            self.scenes_page,
        ]:
            page = box(wrapper)
            self.pages.append(page)
            build(page)
        self.mini = Mini(self, bottom)
        self.dashboard = Dashboard(self, wrapper)
        self.configure_scenes(False)
        self.follow_scene()
        self.policy_note.config(
            text="全局无痕已开启"
            if self.private.get()
            else f"已排除 {len(self.excluded)} 款软件"
        )
        self.collect.config(state="normal" if self.ai.get() else "disabled")
        self.sync()
        self.show_home()
        self.reset()
        self.refresh()
        r.protocol("WM_DELETE_WINDOW", self.close)

    def paint_nav(self, i, hover=False):
        f = self.nav[i]
        on = i == self.current
        bg = ACTIVE if on else "#edf1f6" if hover else BG
        f.configure(bg=bg)
        for j, w in enumerate(f.winfo_children()):
            if not j:
                w.configure(bg=BLUE if on else bg)
            else:
                w.configure(bg=bg, fg=BLUE if on else INK if j == 2 else MUTED)

    def message(self, s=""):
        if self.note_timer:
            self.r.after_cancel(self.note_timer)
        self.note_timer = None
        self.note.config(
            text=s[:50]
            if s
            else (
                "仅本机运行   ·   设置自动保存"
                if self.host
                else "预览使用临时数据，关闭后清空。系统输入法不受影响。"
            ),
            fg=BLUE if s else MUTED,
        )
        if s:
            self.note_timer = self.r.after(5500, self.message)

    def show_home(self):
        self.open(0, home=True)

    def open(self, index, *, home=False):
        # Both layouts share the same live preview, input job and Tab state.
        self.pages[self.current].pack_forget()
        if home != self.home_active:
            self.home_active = home
            if home:
                for widget in (
                    self.side,
                    self.divider,
                    self.toolbar,
                    self.toolbar_rule,
                    self.title,
                    self.desc,
                    self.shortcuts,
                    self.details,
                ):
                    widget.pack_forget()
                self.show_sources.set(False)
                self.source_button.configure(text="查看来源")
                self.dashboard.frame.pack(fill="x")
            else:
                self.dashboard.frame.pack_forget()
                self.side.pack(side="left", fill="y", before=self.right)
                self.divider.pack(side="left", fill="y", before=self.right)
                self.toolbar.pack(fill="x", before=self.footer)
                self.toolbar_rule.pack(fill="x", before=self.footer)
                self.title.pack(anchor="w", pady=(10, 2))
                self.desc.pack(anchor="w", pady=(0, 11))
                self.shortcuts.pack(fill="both", expand=True)
            self.example_status.configure(text=self.preview_caption())
        self.dashboard.refresh()
        self.current = index
        for i in range(len(self.nav)):
            self.paint_nav(i)
        self.title.config(text=PAGES[index][1])
        self.desc.config(text=DESCRIPTIONS[index])
        self.pages[index].pack(fill="both", expand=True)
        self.message()
        if index in (1, 3):
            self.load_words(index == 3)
        if index == 2:
            self.docs.refresh()
        if index == 0:
            self.r.after_idle(self.focus_preview)
        if index == 8:
            self.reload_links()
            if self.last_scene and self.scene_rows.exists(self.last_scene):
                self.scene_rows.selection_set(self.last_scene)
                self.scene_rows.see(self.last_scene)
        if index == 6:
            self.update_stats()
        if index == 5:
            self.sample()

    def focus_preview(self):
        if not self.closed and self.current == 0 and self.r.state() == "normal":
            self.edit.focus_set()

    def change_project(self):
        self.person.set("未选择")
        self.role.set("自动识别")
        self.sync()
        self.docs.refresh()
        self.open(self.current, home=self.home_active)

    def create_project(self):
        name = simpledialog.askstring("新建项目", "项目名称", parent=self.r)
        if name is None:
            return
        try:
            self.project.set(self.book.create(name))
        except ValueError as ex:
            return self.message(str(ex))
        self.change_project()
        self.message("项目已创建，可以添加词条或导入文档。")

    def sync(self):
        p = self.project.get()
        contacts = self.book.people(p)
        self.people.configure(values=["未选择", *contacts])
        if self.person.get() not in contacts:
            self.person.set("未选择")
        role = self.role.get()
        if role == "自动识别":
            role = ""
        self.role_tag.config(text=("角色  " + role[:6]) if role else "")
        old = self.route
        route = Route(p, contacts.get(self.person.get(), ""), role)
        # Keep the visit identity across cosmetic refreshes, not across a
        # switch away and back while a confirmation dialog is open.
        if route != old:
            self.route = route
            if self.wording:
                self.wording.invalidate()
        if old.role != self.route.role and not self.demo and not self.raw.get():
            self.commit("")
        if old.target != self.route.target:
            if getattr(self, "workshop", None):
                self.set_workshop(None)
            if not self.demo:
                self.clear()
            for private, d in self.map.items():
                if private or old.project != p:
                    for key in ("word", "py", "search"):
                        d[key].set("")
        if self.host:
            self.host.route = self.route
            self.host.ai = self.ai.get()
            self.host.follow = self.follow.get()
            self.host.mode = self.mode.get()
            self.host.load_mode = self.load_mode.get()
            self.host.use_feedback = self.correct.get()
            self.host.style = (
                THEMES.index(self.theme.get()),
                int(self.size.get()),
                FONTS.index(self.font.get()),
            )
        if self.current == 3 and True in self.map:
            self.load_words(True)
        self.update_preview_warmup()
        if self.wording:
            self.wording.refresh()
            self.wording.draw()
        if hasattr(self, "dashboard"):
            self.dashboard.refresh(force=True)
        if not self.demo and self.raw.get():
            self.search()
        if self.demo and hasattr(self, "popup"):
            self.reset()

    def documents(self, page):
        self.docs = Documents(self, page)

    def home(self, page):
        canvas = box(
            page, BG, highlightthickness=1, highlightbackground=LINE, padx=23, pady=17
        )
        canvas.pack(fill="x")
        top = band(canvas, (0, 12))
        self.example_status = txt(top, "", 13, MUTED)
        self.example_status.pack(side="left")
        self.show_sources = tk.BooleanVar(value=False)
        self.source_button = action(top, "查看来源", self.toggle_sources, True)
        self.source_button.configure(padx=7, pady=1)
        self.source_button.pack(side="right", padx=(5, 0))
        self.live_button = action(top, "实测 wojt", self.live_example)
        self.live_button.configure(pady=1, padx=7)
        self.live_button.pack(side="right")
        for word, fn in [("重置示例", self.reset), ("清空试打", self.clear)]:
            b = action(top, word, fn)
            b.config(pady=1, padx=7)
            b.pack(side="right")
        line = band(canvas, (0, 15))
        self.edit = fieldbox(line, self.raw, 19, 16)
        raw_entry(self.edit)
        self.edit.pack(side="left", ipady=8)
        icon(line, "\ue72a", 15, MUTED).pack(side="left", padx=13)
        out = txt(line, "", 16)
        out.config(textvariable=self.result)
        # Keep the wording model local to this editor. The broker and other
        # applications never receive its preferences or Ctrl+Enter binding.
        if "--dual" in sys.argv:
            from wording_ui import WordingPreview

            self.wording = WordingPreview(self, line, out)
        out.pack(side="left", expand=True, fill="x")
        self.popup = box(
            canvas,
            WHITE,
            highlightthickness=1,
            highlightbackground="#c9d3df",
            padx=15,
            pady=9,
        )
        self.popup.pack(fill="x")
        self.raw.trace_add("write", self.changed)
        for i in range(6):
            self.edit.bind(
                str(i + 1), lambda e, j=i: None if e.state & 4 else self.pick(j)
            )
        self.edit.bind("<Tab>", self.tab)
        self.edit.bind("<space>", lambda e: self.pick(0))
        self.edit.bind("<Return>", lambda e: self.commit(self.raw.get()))
        self.edit.bind("<Escape>", lambda e: self.commit(""))
        for key, step in [("Left", -1), ("Right", 1), ("Prior", -1), ("Next", 1)]:
            self.edit.bind(
                f"<{key}>",
                lambda e, n=step: (
                    self.turn(n) if self.raw.get() and not e.state & 13 else None
                ),
            )
        self.edit.bind("<minus>", lambda e: self.turn(-1))
        self.edit.bind("<equal>", lambda e: self.turn(1))
        self.details = box(page)
        header = band(self.details, (10, 7))
        self.source_note = txt(header, "", 13, BLUE, True)
        self.source_note.pack(side="left")
        txt(header, "仅本次预览 · 名次变化不代表命中概率", 12, MUTED).pack(side="right")
        self.source_rows = grid(
            self.details, [("候选", 150), ("初排 → 当前", 110), ("匹配来源与评分", 350)]
        )
        style = ttk.Style(self.r)
        style.configure("Evidence.Treeview", font=(FONT, -13), rowheight=23)
        self.source_rows.configure(style="Evidence.Treeview", takefocus=False)
        self.source_rows.tag_configure("first", background=ACTIVE, foreground=BLUE)
        self.source_rows.tag_configure("alt", background=BG)
        self.shortcuts = page = box(page)
        page.pack(fill="both", expand=True)
        txt(page, "常用操作", 16, INK, True).pack(anchor="w", pady=(13, 5))
        for idx, desc in [
            (1, "添加、固定或忘记一个词"),
            (2, "预览提取的词条和角色口癖"),
            (3, "选择对象，切换专属用词"),
        ]:
            code, title = PAGES[idx]
            rowlink(page, code, title, desc, lambda n=idx: self.open(n))

    def toggle_sources(self):
        if self.home_active:
            self.open(0)
        visible = not self.show_sources.get()
        self.show_sources.set(visible)
        self.source_button.configure(text="收起来源" if visible else "查看来源")
        self.details.pack_forget()
        self.shortcuts.pack_forget()
        (self.details if visible else self.shortcuts).pack(fill="both", expand=True)
        self.draw_sources()
        self.edit.focus_set()

    def draw_sources(self):
        table = self.source_rows
        table.delete(*table.get_children())
        self.source_note.config(text="")
        if not self.show_sources.get():
            return
        if self.private.get():
            self.source_note.config(text="无痕模式 · 仅使用基础词库")
            return
        self.source_note.config(
            text=self.trace.summary(self.terms, self.tails, self.page, self.demo)
        )
        for i, row in enumerate(self.trace.rows(self.terms, self.page, self.demo)):
            tag = "first" if not self.page and not i else "alt" if i % 2 else "normal"
            table.insert("", "end", values=row, tags=(tag,))

    def dark(self):
        if self.theme.get() == "跟随系统":
            import winreg

            try:
                with winreg.OpenKey(
                    winreg.HKEY_CURRENT_USER,
                    r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
                ) as k:
                    return not winreg.QueryValueEx(k, "AppsUseLightTheme")[0]
            except OSError:
                return False
        return self.theme.get() == "深色"

    def render(self, frame, label, words, tails, interactive=True):
        for child in frame.winfo_children():
            child.destroy()
        dark = self.dark()
        paper, ink, blue, muted, edge = (
            ("#202329", "#f4f7fc", "#87b5ff", "#b6c0ce", "#414857")
            if dark
            else (WHITE, INK, BLUE, MUTED, LINE)
        )
        frame.configure(bg=paper, highlightbackground=edge if dark else "#c9d3df")
        family = FACES[FONTS.index(self.font.get())]
        size = round(int(self.size.get()) * 4 / 3)
        head = band(frame)
        txt(
            head,
            label or ("继续补全" if tails else "在上方输入拼音"),
            size - 1,
            muted,
            family=family,
        ).pack(side="left")

        def link(parent, name, fn, color=ink, bold=False, sz=size, face=family):
            b = txt(parent, name, sz, color, bold, face)
            if interactive:
                b.configure(cursor="hand2")
                b.bind("<Button-1>", lambda e: fn())
                b.bind("<Enter>", lambda e: b.config(fg=blue))
                b.bind("<Leave>", lambda e: b.config(fg=color))
            return b

        if len(words) > 6:
            for name, fn in [
                ("  〉", lambda: self.turn(1)),
                (f"{self.page + 1} / {math.ceil(len(words) / 6)}", lambda: None),
                ("〈  ", lambda: self.turn(-1)),
            ]:
                link(head, name, fn, muted, False, 12).pack(side="right")
        if words:
            group = band(frame, (8, 9))
            for j, w in enumerate(words[self.page * 6 : self.page * 6 + 6]):
                item = box(group)
                item.pack(side="left", padx=(0, 20))
                select = lambda n=j: self.pick(n)
                link(
                    item,
                    str(j + 1),
                    select,
                    blue if j == 0 else muted,
                    False,
                    size - 2,
                    "Segoe UI",
                ).pack(side="left", padx=(0, 6))
                link(item, w, select, blue if j == 0 else ink, j == 0).pack(side="left")
        if tails and not self.page:
            band(frame, height=1, bg=edge)
            f = band(frame, (9, 1))
            badge = box(
                f, paper, highlightthickness=1, highlightbackground=edge, padx=6, pady=1
            )
            badge.pack(side="left", padx=(0, 15))
            link(
                badge, "Tab", lambda: self.accept(1), blue, True, 13, "Segoe UI"
            ).pack()
            for i, w in enumerate(tails):
                if i:
                    box(f, edge, width=1, height=size).pack(side="left", padx=16)
                link(
                    f, w, lambda n=i + 1: self.accept(n), blue if i == 0 else ink
                ).pack(side="left")

    def reset(self):
        self.cancel()
        if self.wording:
            self.wording.trail = None
        self.trace = Trace(count=3)
        self.busy = True
        self.raw.set("wojt")
        self.result.set("等待选词")
        self.busy = False
        self.demo = True
        self.page = 0
        self.label = "wo j t"
        self.terms = ["我今天", "我几天", "我家庭", "我截图", "我交通", "我叫他"]
        self.tails = (
            ["我今天", "早上", "去了一趟公司"]
            if self.ai.get() and not self.private.get()
            else []
        )
        self.draw()
        if self.current == 0 and self.r.state() == "normal":
            self.edit.focus_set()
        self.edit.selection_range(0, "end")

    def live_example(self):
        # Exercise the normal search path, with the current privacy and AI settings.
        self.clear()
        self.raw.set("wojt")
        self.edit.selection_range(0, "end")
        self.focus_preview()

    def clear(self):
        self.demo = False
        self.commit("")
        self.result.set("")

    def changed(self, *args):
        if self.busy:
            return
        if self.demo:
            self.result.set("")
        self.demo = False
        self.search()

    def cancel(self, *, keep_prediction=False):
        if self.wording:
            self.wording.after_pick = None
            self.wording.extension.cancel()
        for job in [self.job, self.poll]:
            if job:
                self.r.after_cancel(job)
        self.job = self.poll = None
        self.pending_scores = None
        self.early_choice = None
        self.pace_status = ""
        if self.engine and not keep_prediction:
            self.engine.cancel()

    def preview_caption(self):
        if self.demo:
            return "固定示例   ·   按 Tab 接一段" if self.tails else "固定示例"
        if self.wording and self.wording.enabled.get():
            return "本次试打 · 仅统计内置说法"
        return self.pace_status or "本地试打   ·   英文状态输入拼音，不记录选词"

    def draw(self):
        self.draw_sources()
        if self.wording:
            self.wording.draw()
        self.example_status.config(text=self.preview_caption())
        self.render(self.popup, self.label, self.terms, self.tails)

        def bind_wheel(w):
            w.bind("<MouseWheel>", lambda e: self.turn(-1 if e.delta > 0 else 1))
            for child in w.winfo_children():
                bind_wheel(child)

        bind_wheel(self.popup)

    def memory_stamp(self):
        common = self.common.get()
        return (
            self.route,
            common,
            prediction_epoch(self.mem.db, self.route, habits=common, style=True),
        )

    def preview_current(self):
        if self.demo or self.preview_stamp is None:
            return True
        try:
            if self.preview_stamp == self.memory_stamp():
                return True
        except sqlite3.Error:
            pass
        # Never use a stale button index against the refreshed list.
        self.refresh_after_forget()
        return False

    def search(self):
        self.cancel()
        self.preview_stamp = None
        self.trace = Trace()
        self.page = 0
        self.terms = self.tails = []
        self.label = self.raw.get()
        self.draw()
        if self.raw.get():
            self.job = self.r.after(35, self.lookup)

    def lookup(self):
        self.job = None
        self.last_lookup = time.monotonic()
        if not self.lex:
            self.lex = Dictionary()
        try:
            if self.private.get():
                self.label, words = self.lex.basic(self.raw.get())
                self.terms = words[:18]
                self.draw()
                return
            self.preview_stamp = self.memory_stamp()
            fb = feedback_for(
                self.mem, self.route, self.result.get(), self.correct.get()
            )
            q = query(
                self.lex,
                self.mem,
                self.route.project,
                self.raw.get(),
                self.result.get(),
                feedback=fb.adjust if fb else None,
                trace=self.trace,
                space=self.route.space,
                speaker=self.route.role,
                shared_habits=self.common.get(),
            )
        except ValueError:
            self.label = "请切换到英文状态输入拼音"
            self.draw()
            return
        self.label = q.label
        self.terms = rank(q.words, q.weights, {})
        self.trace.initial = tuple(self.terms)
        self.draw()
        if self.ai.get() and q.words:
            if not self.engine:
                self.engine = make_engine()
            mode = pacing(self.mode.get(), fb, self.follow.get())
            profile = drama.choose(self, self.mem.db, self.route, self.result.get())
            if self.mode.get() == "自适应" and not isinstance(profile, drama.Cue):
                state = "均衡" if fb else "均衡 · 试打反馈未启用"
                if isinstance(mode, Pace):
                    state = mode.mode + (
                        " · 选词后再提示"
                        if mode.defer
                        else " · 稍后提示"
                        if mode.delay
                        else " · 即时提示"
                    )
                self.pace_status = "本地试打   ·   自适应   ·   " + state
                self.example_status.config(text=self.pace_status)
            self.pending_scores = {}
            self.engine.submit_query(
                self.raw.get(),
                self.result.get(),
                q,
                mode=mode,
                capture=self.pending_scores,
                profile=profile,
            )
            self.poll = self.r.after(20, self.receive)

    def receive(self, committed=None):
        self.poll = None
        if not self.preview_current():
            return
        if committed is not None and not self.follow.get():
            self.cancel()
            self.preview_stamp = None
            return
        result = self.engine.poll()
        if not result and not self.engine.pending.done():
            early = self.engine.poll_order()
            if committed is None and early:
                # Do not make a ready ranking wait for the actor or ordinary tail.
                self.early_choice = (early[0], self.engine.version)
                if self.terms != early:
                    self.terms = early
                    self.page = min(self.page, (len(early) - 1) // 6)
                    self.draw()
            self.poll = self.r.after(18, lambda: self.receive(committed))
            return
        result = result or self.engine.poll()
        self.early_choice = None
        if result:
            self.terms, parts, status = result
            self.page = min(self.page, max(0, (len(self.terms) - 1) // 6))
            self.trace.status = (
                status if len(parts) > 1 or status == "选词后再续写" else ""
            )
            if self.pending_scores:
                self.trace.mark(
                    (w for w in self.terms if w in self.pending_scores), "言泉评分"
                )
            self.pending_scores = None
            self.tails = list(parts)
            if committed is not None:
                self.terms = []
                self.tails = (
                    self.tails[1:] if self.tails and self.tails[0] == committed else []
                )
            self.trace.count = len(self.tails)
            self.draw()

    def commit(self, s, rest=(), *, keep_prediction=False, chosen=False):
        previous_stamp = self.preview_stamp
        self.preview_stamp = (
            (self.preview_stamp or self.memory_stamp())
            if (rest or keep_prediction) and not self.demo
            else None
        )
        self.trace = (
            Trace(status=self.trace.status, count=self.trace.count) if rest else Trace()
        )
        self.cancel(keep_prediction=keep_prediction)
        if self.wording:
            # Non-candidate commits (including generated tails) end a split choice.
            self.wording.picked(s if chosen else "", previous_stamp)
        if keep_prediction:
            self.poll = self.r.after(18, lambda: self.receive(s))
        self.busy = True
        self.raw.set("")
        self.busy = False
        if self.result.get() == "等待选词":
            self.result.set("")
        self.result.set(self.result.get() + s)
        self.terms = []
        self.label = ""
        self.page = 0
        self.tails = list(rest)
        self.draw()
        if self.wording and chosen:
            self.wording.extension.begin(previous_stamp)
        if self.current == 0 and self.r.state() == "normal":
            self.edit.focus_set()
        return "break"

    def pick(self, i):
        if not self.preview_current():
            return "break"
        pos = i + self.page * 6
        if pos < len(self.terms):
            word = self.terms[pos]
            if self.private.get() or not self.follow.get() or not self.ai.get():
                return self.commit(word, chosen=True)
            if self.tails and self.tails[0] == word:
                return self.commit(word, self.tails[1:], chosen=True)
            if (
                self.poll
                and self.early_choice
                and self.early_choice == (word, self.engine.version)
            ):
                # The displayed top word already has an in-flight continuation.
                # Keep only that exact request. A different choice submits afresh.
                return self.commit(word, keep_prediction=True, chosen=True)
            before = "" if self.result.get() == "等待选词" else self.result.get()
            self.commit(word, chosen=True)
            if not self.demo:
                self.preview_stamp = self.memory_stamp()
                self.last_lookup = time.monotonic()
                if not self.engine:
                    self.engine = make_engine()
                tail = (
                    self.mem.lib.tail(self.route.project, word, before, self.route.role)
                    if layers.Layers.read(self.mem.db, self.route.project).style
                    else ""
                )
                self.engine.submit(
                    before,
                    [word],
                    {},
                    pacing(
                        self.mode.get(),
                        feedback_for(self.mem, self.route, before, self.correct.get()),
                    ),
                    tails={word: tail} if tail else {},
                    profile=drama.choose(self, self.mem.db, self.route, before),
                )
                self.poll = self.r.after(20, lambda: self.receive(word))
        return "break"

    def tab(self, e=None):
        if self.tails and not self.page:
            return self.accept(1)
        if self.terms:
            return self.pick(0)

    def accept(self, n):
        if not self.preview_current():
            return "break"
        chosen = n == 1 and bool(
            self.terms and self.tails and self.tails[0] == self.terms[0]
        )
        return self.commit("".join(self.tails[:n]), self.tails[n:], chosen=chosen)

    def turn(self, n):
        if 0 <= (self.page + n) * 6 < len(self.terms):
            self.page += n
            self.draw()
        return "break"

    def try_word(self, py):
        self.open(0)
        self.clear()
        self.raw.set(py)
        if self.current == 0 and self.r.state() == "normal":
            self.edit.focus_set()

    def words(self, page, private):
        if private:
            actions = band(page, (0, 14))
            action(actions, "＋ 新建对象", self.add_person, True).pack(side="left")
            action(actions, "退出对话", self.leave_person).pack(side="left", padx=7)
            action(actions, "导入历史", lambda: show_history(self)).pack(side="left")
            action(actions, "删除对象", self.drop_person, danger=True).pack(
                side="right"
            )
        f = band(page, (0, 14))
        word = tk.StringVar()
        py = tk.StringVar()
        text = tk.StringVar()
        txt(f, "词语").pack(side="left", padx=(0, 8))
        fieldbox(f, word, 14).pack(side="left", ipady=6)
        txt(f, "拼音").pack(side="left", padx=(18, 8))
        ent = fieldbox(f, py, 17)
        raw_entry(ent)
        ent.pack(side="left", ipady=6)
        add = lambda: self.add_word(private)
        ent.bind("<Return>", lambda e: add())
        action(f, "添加词条", add, True).pack(side="left", padx=8)
        action(f, "添加并固定", lambda: self.add_word(private, True)).pack(side="left")
        bar = band(page, (0, 9))
        action(bar, "记忆组合", lambda: LayerDialog(self)).pack(
            side="left", padx=(0, 10)
        )
        if not private:
            action(bar, "项目间选词", lambda: TransferDialog(self)).pack(
                side="left", padx=(0, 8)
            )
        cap = txt(bar, "", 14, MUTED)
        cap.pack(side="left")
        fieldbox(bar, text, 15, 13).pack(side="right", ipady=4)
        txt(bar, "搜索  ", 13, MUTED).pack(side="right")
        tree = grid(
            page,
            [
                ("词语", 142),
                ("拼音", 160),
                ("次数", 55),
                ("保留时间", 108),
                ("来源", 126),
            ],
        )
        tree.bind("<Double-1>", lambda e: self.word_action(private, "试打"))
        self.map[private] = {
            "word": word,
            "py": py,
            "search": text,
            "tree": tree,
            "cap": cap,
            "rows": [],
        }
        text.trace_add("write", lambda *_: self.load_words(private))
        bar = band(page, (12, 0))
        for title in [
            "试打",
            "固定 / 取消",
            "提高权重",
            "降低权重",
            "来源明细",
            "忘掉",
        ]:
            action(
                bar,
                title,
                lambda k=title: self.word_action(private, k),
                danger=title == "忘掉",
            ).pack(side="left", padx=(0, 7))
        if not private:
            action(bar, "备份与高级管理", self.backup_panel).pack(side="right")
            txt(
                page,
                "文档词条在「导入文档」管理。项目专属词和对象专属词分别保存。",
                13,
                MUTED,
            ).pack(anchor="w", pady=(14, 0))
        else:
            txt(
                page,
                "选择会作用于当前项目的输入。结束聊天请点「退出对话」，或在顶部选择「未选择」。",
                13,
                MUTED,
            ).pack(anchor="w", pady=(14, 0))

    def add_person(self):
        name = simpledialog.askstring("新建对话对象", "对方的称呼或备注", parent=self.r)
        if name is None:
            return
        try:
            self.book.add(self.project.get(), name)
        except ValueError as ex:
            return self.message(str(ex))
        self.person.set(name.strip())
        self.sync()
        self.message("已选择对象。现在添加的专属词只用于这个对象。")

    def leave_person(self):
        self.person.set("未选择")
        self.sync()
        self.message("已退出对话，恢复项目通用词库。")

    def drop_person(self):
        project, space = self.route.project, self.route.space
        if not space:
            return self.message("请先选择对象")
        try:
            stamp = self.book.contact_stamp(project, space)
        except sqlite3.Error:
            return self.message("无法读取对象信息，请稍后重试。")
        if not stamp or stamp[0] != self.person.get() or project != self.project.get():
            self.leave_person()
            self.refresh_binding()
            return self.message("对象信息已变化，请重新确认。")
        name = stamp[0]
        if (
            not messagebox.askyesno(
                "删除对话对象",
                f"删除项目「{project}」中「{name}」的专属词、训练记录、常用词偏好、"
                "表达风格、历史版本和会话绑定？项目通用词保留。此操作无法撤销。",
                parent=self.r,
                default="no",
                icon="warning",
            )
            or self.closed
        ):
            return
        if (self.route.project, self.route.space) != (project, space) or (
            self.project.get(),
            self.person.get(),
        ) != (project, name):
            return self.message("项目或对象已切换，请重新确认。")
        try:
            removed = self.book.remove(project, space, expected=stamp)
        except sqlite3.Error:
            return self.message("删除失败，未提交更改，请稍后重试。")
        if self.wording:
            model = self.wording.model
            model.rows.pop(model.scope(project, space), None)
        # A replacement can have the same display name. Drop the stale ID
        # without selecting its namesake when refreshing the contact list.
        self.leave_person()
        self.refresh_binding()
        if not removed:
            return self.message("对象信息已变化，请重新确认。")
        self.message(f"已删除对话对象「{name}」。")

    def target(self, private):
        return self.route.space if private else self.project.get()

    def load_words(self, private):
        part = self.map[private]
        tree = part["tree"]
        tree.delete(*tree.get_children())
        p = self.target(private)
        if not p:
            part["cap"].config(text="先新建对象，或在顶部选择已有对象")
            part["rows"] = []
            return
        term = part["search"].get().strip().lower()
        rows = part["rows"] = [
            x for x in self.mem.items(p) if term in (x.word + " " + x.py).lower()
        ]
        name = self.person.get() if private else p
        part["cap"].config(
            text=f"{name[:21]}   ·   {len(rows)} 条"
            + ("   ·   添加第一个常用词吧" if not rows and not term else "")
        )
        for i, x in enumerate(rows):
            secs = x.expires - time.time()
            period = (
                "永久"
                if math.isinf(secs)
                else f"{math.ceil(secs / 86400)} 天"
                if secs > 86400
                else f"{max(1, math.ceil(secs / 60))} 分钟"
            )
            tree.insert(
                "",
                "end",
                iid=str(i),
                values=(x.word, x.py, x.count, period, "、".join(x.sources)),
            )

    def add_word(self, private, pin=False):
        p = self.target(private)
        if not p:
            return self.message("请先新建或选择对话对象")
        d = self.map[private]
        try:
            result = self.mem.learn(
                p, spelling(d["py"].get()), field(d["word"].get()), "手动添加"
            )
        except ValueError as ex:
            return self.message(str(ex))
        if pin:
            self.mem.adjust(
                (p, spelling(d["py"].get()), field(d["word"].get())), pin=True
            )
        elif not result:
            return self.message("已忽略重复点击")
        d["word"].set("")
        d["py"].set("")
        d["search"].set("")
        self.load_words(private)
        self.message(
            "已固定。汉字词填全拼后也可用首字母和混拼。"
            if pin
            else "已添加，默认暂存 2 小时。常用词可选中后固定。"
        )

    def word_action(self, private, op):
        d = self.map[private]
        sel = d["tree"].selection()
        if not sel:
            return self.message("请先选择词条")
        x = d["rows"][int(sel[0])]
        if x.project != self.target(private):
            return
        if op == "试打":
            return self.try_word(x.py)
        if op == "来源明细":
            return self.word_sources(private, x)
        if op == "忘掉":
            if not messagebox.askyesno(
                "忘掉词条",
                f"删除「{x.word}」及同拼音的排序样本？\n\n"
                "本范围内尚未记成词的重复次数会归零。基础词库和独立文档中的同名词仍可能出现。",
                parent=self.r,
                default="no",
            ):
                return
            self.mem.forget(x.key)
            self.refresh_after_forget()
        elif op == "固定 / 取消":
            self.mem.adjust(x.key, pin=x.level != "永久")
        else:
            self.mem.adjust(x.key, 1 if op == "提高权重" else -1)
        self.load_words(private)
        self.message("已更新「" + x.word + "」")

    def refresh_after_forget(self):
        if not self.demo:
            if self.raw.get():
                self.search()
            else:
                self.commit("")

    def word_sources(self, private, item):
        history = self.mem.word_history(item.key)
        if not history.events or history.remaining()[2] <= self.mem.clock():
            self.load_words(private)
            return self.message("该词已过期或已移除。")
        w = tk.Toplevel(self.r, bg=WHITE)
        w.title("词条来源明细")
        w.transient(self.r)
        body = box(w, padx=22, pady=18)
        body.pack(fill="both", expand=True)
        scope = self.project.get() + (" / " + self.person.get() if private else "")
        txt(body, f"{item.word}   {item.py}", 19, INK, True, wraplength=555).pack(
            anchor="w"
        )
        txt(body, scope, 13, MUTED, wraplength=555).pack(anchor="w", pady=(3, 10))

        def stamp(t):
            return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t))

        def summary(source=None):
            n, level, end = history.remaining(source)
            if not n:
                return "没有其他来源，此词将从当前词表移除。", True
            if end <= self.mem.clock():
                return "剩余记录已超过新的保留期限，此词将从当前词表移除。", True
            expiry = "已固定" if math.isinf(end) else f"{stamp(end)} 到期"
            return f"{n} 次 · {level} · {expiry}", False

        txt(body, "当前  " + summary()[0], 14, BLUE).pack(anchor="w", pady=(0, 10))
        rows = grid(body, [("来源", 245), ("次数", 65), ("最近记录时间", 208)])
        sources = history.sources()
        names = list(sources)
        for i, (name, (count, last)) in enumerate(sources.items()):
            rows.insert("", "end", iid=str(i), values=(name, count, stamp(last)))
        detail = txt(body, "", 14, INK, wraplength=555)
        detail.pack(anchor="w", pady=10)
        txt(
            body,
            "只处理当前词条。固定状态会保留到最后一个来源被移除。文档和其他词条不受影响。",
            13,
            MUTED,
            wraplength=555,
        ).pack(anchor="w")
        bar = band(body, (14, 0))

        def selected():
            ids = rows.selection()
            return names[int(ids[0])] if ids else None

        def describe(*_):
            name = selected()
            remove.config(state="normal" if name else "disabled")
            detail.config(
                text=f"撤销「{name}」后  " + summary(name)[0]
                if name
                else "选择来源可预览撤销结果。"
            )

        def revoke():
            name = selected()
            if not name:
                return
            after, gone = summary(name)
            if not messagebox.askyesno(
                "撤销这个词的来源",
                f"从「{scope}」的「{item.word}」撤销来源「{name}」的 {sources[name][0]} 次记录？\n\n"
                f"撤销后  {after}\n\n本范围同拼音的排序样本会清除，尚未成词的重复次数会重置。此操作无法撤销。",
                parent=w,
                default="no",
            ):
                return
            try:
                if item.project != self.target(private):
                    raise ValueError("目标已变化，请重新选择词条。")
                self.mem.revoke_word_source(history, name, removes_word=gone)
            except (ValueError, sqlite3.Error) as ex:
                messagebox.showwarning("未撤销来源", str(ex), parent=w)
            else:
                self.refresh_after_forget()
                self.message("已撤销「" + item.word + "」的选中来源。")
            w.destroy()
            self.load_words(private)

        remove = action(bar, "撤销选中来源", revoke, danger=True)
        remove.pack(side="left")
        action(bar, "关闭", w.destroy).pack(side="right")
        rows.bind("<<TreeviewSelect>>", describe)
        rows.selection_set("0")
        describe()
        w.bind("<Escape>", lambda _: w.destroy())
        w.grab_set()

    def backup_panel(self):
        if not self.host:
            return self.message("临时预览不读取或导出个人备份。")
        w = tk.Toplevel(self.r, bg=WHITE)
        w.transient(self.r)
        w.title("词库备份与恢复")
        body = box(w, padx=24, pady=20)
        body.pack()
        txt(body, "所有项目的词库备份", 20, INK, True).pack(anchor="w")
        txt(
            body,
            "JSON 明文包含词条、对象、文档索引、反馈和软件绑定。\n"
            "不含训练模型、表达风格、会话绑定、暂停状态或隐私设置。",
            13,
            MUTED,
        ).pack(anchor="w", pady=12)
        row = band(body)
        for title, mode in [
            ("备份到新文件", "save"),
            ("合并导入", "merge"),
            ("覆盖恢复", "restore"),
        ]:
            action(
                row,
                title,
                lambda m=mode: self.backup_action(w, m),
                danger=mode == "restore",
            ).pack(side="left", padx=4)
        action(body, "打开原试打窗口管理记录", self.lab).pack(anchor="w", pady=(14, 0))
        w.grab_set()
        w.bind("<Escape>", lambda _: w.destroy())

    def backup_action(self, w, mode):
        if not self.host:
            return
        try:
            if mode == "save":
                path = filedialog.asksaveasfilename(
                    parent=w,
                    defaultextension=".json",
                    initialfile=time.strftime("echo-%Y%m%d-%H%M%S.json"),
                )
                if not path:
                    return
                self.mem.save(path)
                w.destroy()
                return self.message("已保存明文词库备份。")
            path = filedialog.askopenfilename(
                parent=w, filetypes=[("Echo JSON", "*.json")]
            )
            if not path or not confirm_import(w, self.mem, path, mode == "restore"):
                return
        except (
            OSError,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            OverflowError,
            RecursionError,
            sqlite3.Error,
        ) as exc:
            return messagebox.showerror("未完成，请检查备份文件", str(exc), parent=w)
        w.destroy()
        if mode == "restore":
            self.project.set("试用")
            self.change_project()
        self.projects.configure(values=self.book.projects())
        self.docs.invalidate()
        self.apply_policy()
        self.refresh_binding()
        self.load_words(False)
        self.load_words(True)
        self.sample()
        self.message(
            "已覆盖恢复，切回试用。"
            if mode == "restore"
            else "已合并，不导入跨项目批次。"
        )

    def lab(self):
        if not self.host:
            return self.message("预览已隔离。正式版可打开原试打窗口进行备份和恢复。")
        subprocess.Popen(
            [
                sys.executable,
                "-E",
                "-s",
                "-B",
                str(Path(__file__).with_name("echo.pyw")),
            ]
        )

    def open_workshop(self):
        from drama_ui import Workshop

        return Workshop(self)

    def set_workshop(self, session):
        old = getattr(self, "workshop", None)
        if old:
            old.stop.set()
        self.workshop = session
        if self.wording:
            self.wording.invalidate()
        self.cast_state.config(
            text=("本次 · " + session.choice[:10]) if session else "未启用"
        )
        if self.engine:
            self.engine.purge()
        if self.host:
            self.host.workshop = session
            self.host.configure_learning(
                self.learn.get(),
                self.ai.get() and not self.private.get() and self.names.get(),
            )
        if not self.demo:
            self.clear()

    def expression_settings(self):
        from expression_ui import ExpressionDialog

        return ExpressionDialog(self)

    def training(self, page):
        top = band(page, (0, 6))
        self.scope = txt(top, "", 15, INK, True)
        self.scope.pack(side="left")
        self.usage = txt(top, "", 13, MUTED)
        self.usage.pack(side="right")
        self.context_switch = option(
            page,
            "使用光标前后文",
            "读取本行前 64、后 12 个 UTF-16 单元，仅用于本地预测。敏感输入请关闭。",
            self.context_enabled,
            self.configure,
        )
        self.collect = option(
            page,
            "本次运行训练个人排序模型",
            "记录选词摘要与拼音，保留至多 30 天。每个范围满 32 条后，空闲时尝试训练。",
            self.learn,
            self.configure,
        )
        self.remember = option(
            page,
            "自动记住姓名和专有词",
            "逐字全拼反复选词后，在当前范围明文保存词和拼音。可用首字母、混拼召回。",
            self.names,
            self.configure,
        )
        self.feedback = option(
            page,
            "使用试打窗口的反馈",
            "本次启用同音纠正及自适应续写。只用试打反馈，不读取外部改写。",
            self.correct,
            self.sync,
        )

        f = band(page, (14, 12), bg=BG, padx=16, pady=13)
        self.detail = txt(
            f,
            "等待服务…"
            if self.host
            else "预览模式不采集样本。正式版显示样本数量、训练状态和验证结果。",
            14,
            MUTED,
            wraplength=660,
        )
        self.detail.pack(anchor="w")
        actions = band(page)
        for name, op in [("回退上一版", "rollback"), ("清除学习数据", "clear")]:
            action(
                actions, name, lambda k=op: self.manage(k), danger=op == "clear"
            ).pack(side="left", padx=(0, 9))
        action(actions, "我的表达风格", self.expression_settings, True).pack(
            side="left"
        )
        action(actions, "管理改写反馈", lambda: FeedbackDialog(self)).pack(side="right")

    def scenes_page(self, page):
        self.links = Links(self.book)
        self.auto = tk.BooleanVar(value=self.cfg.get("scene_auto") == "1")
        self.common = tk.BooleanVar(value=self.cfg.get("scene_common") == "1")
        self.sources = {
            k: tk.BooleanVar(value=self.cfg.get("scene_" + k) == "1") for k in LABELS
        }
        self.observer = None
        self.scene_paused = False
        self.detected_scene = None
        self.detected = None
        self.last_scene = None
        bar = band(page, (0, 8))
        for title, var in [
            ("自动切换", self.auto),
            *((LABELS[k], v) for k, v in self.sources.items()),
            ("共享常用词偏好", self.common),
        ]:
            tk.Checkbutton(
                bar,
                text=title,
                font=(FONT, -14),
                variable=var,
                command=self.configure_scenes,
                bg=WHITE,
                activebackground=WHITE,
                fg=INK,
            ).pack(side="left", padx=(0, 14))
        self.scene_state = txt(page, "", 13, BLUE)
        self.scene_state.pack(anchor="w", pady=(0, 8))
        self.scene_rows = grid(
            page,
            [("来源", 86), ("会话标记", 204), ("使用项目", 146), ("使用对象", 180)],
        )
        self.scene_rows.bind("<Double-1>", lambda e: self.inspect_link())
        row = band(page, (10, 6))
        action(row, "绑定到顶部所选记忆", self.bind_link, True).pack(side="left")
        action(row, "查看记忆", self.inspect_link).pack(side="left", padx=6)
        action(row, "解除绑定", self.unlink, danger=True).pack(side="left")
        action(row, "暂停 / 恢复", self.toggle_link).pack(side="left", padx=6)
        action(row, "清空共享偏好", self.clear_common, danger=True).pack(side="right")
        txt(
            page,
            "新会话首次输入时建档。改名后可选中新行，绑定到顶部原有项目与对象。原词条保留。\n同名标题无法可靠区分。暂停后同一标记只用基础拼音，不调用对象记忆。解除绑定会同时取消暂停。",
            12,
            MUTED,
        ).pack(anchor="w")
        self.reload_links()

    def reload_links(self):
        rows = self.scene_rows
        keep = rows.selection()
        rows.delete(*rows.get_children())
        for key, kind, title, p, name in self.links.rows():
            if self.links.paused(key):
                title = ("已暂停 · " if p else "待改绑 · ") + title
            rows.insert(
                "", "end", iid=key, values=(LABELS.get(kind, kind), title, p, name)
            )
        key = keep[0] if keep else self.last_scene
        if key and rows.exists(key):
            rows.selection_set(key)
            rows.see(key)

    def toggle_link(self):
        sel = self.scene_rows.selection()
        if not sel:
            return self.message("请先选择一条会话")
        key = sel[0]
        if self.links.needs_binding(key):
            return self.message("请先选择项目或对象并改绑，再恢复会话记忆。")
        enabled = not self.links.paused(key)
        if not enabled and not messagebox.askyesno(
            "恢复会话记忆",
            "相同标记的会话将重新使用绑定的记忆。确认恢复？",
            parent=self.r,
            default="no",
        ):
            return
        try:
            self.links.pause(key, enabled)
        except ValueError as exc:
            return self.message(str(exc))
        self.refresh_binding()
        self.message(
            "该会话已暂停，仅用基础拼音。" if enabled else "已恢复原有会话绑定。"
        )

    def bind_link(self):
        sel = self.scene_rows.selection()
        if not sel:
            return self.message("先选择一条自动识别的会话")
        try:
            self.links.bind(sel[0], self.route)
        except ValueError as ex:
            return self.message(str(ex))
        self.refresh_binding()
        self.message(
            "已改绑，仍处于暂停状态。"
            if self.links.paused(sel[0])
            else "已改绑。下次输入时使用所选记忆，原有词条仍在原对象。"
        )

    def inspect_link(self):
        sel = self.scene_rows.selection()
        if not sel:
            return self.message("请先选中会话")
        _, _, p, n = self.scene_rows.item(sel[0], "values")
        if not p:
            return self.message("此会话仍暂停，请先选择项目或对象并改绑。")
        self.project.set(p)
        self.change_project()
        self.person.set("未选择" if n == "项目通用" else n)
        self.sync()
        self.open(3 if self.route.space else 1)

    def unlink(self):
        sel = self.scene_rows.selection()
        if not sel:
            return self.message("请先选中会话")
        self.links.unlink(sel[0])
        self.refresh_binding()
        self.message("已解绑，记忆保留。再次识别并输入时将建立新对象。")

    def refresh_binding(self):
        if self.host:
            self.host.refresh_links += 1
            self.host.active = None
        self.reload_links()
        self.display_scene()

    def clear_common(self):
        if messagebox.askyesno(
            "清空共享偏好",
            "删除各个范围贡献的常用词偏好？个人词库不受影响。",
            parent=self.r,
        ):
            with self.mem.db:
                self.mem.db.execute("DELETE FROM echo_habits")
            self.preview_current()
            self.message("已清空共享偏好")

    def configure_scenes(self, save=True):
        if save:
            for k, var in {
                "auto": self.auto,
                "common": self.common,
                **self.sources,
            }.items():
                self.book.save("scene_" + k, int(var.get()))
            self.preview_current()
        allowed = frozenset(
            k for k, v in self.sources.items() if v.get() and self.auto.get()
        )
        if self.host:
            if allowed and not self.observer:
                self.observer = Observer(self.host.policy)
                self.host.observer = self.observer
            if self.observer:
                self.observer.allowed = allowed
                self.observer.sample = None
            self.host.auto_apps = allowed
            self.host.share_habits = self.common.get()
            self.host.active = None
        self.scene_paused = False
        self.detected_scene = None
        self.detected = None
        self.display_scene()

    def display_scene(self):
        active = None
        sample = None
        if self.observer:
            self.observer.watch()
            sample = self.observer.sample
            if sample and (
                sample[3] != self.host.policy.version
                or time.monotonic() - sample[4] > 1.35
            ):
                sample = None
            if sample and self.host.active and self.host.active.scene == sample[2]:
                active = self.host.active
        paused = bool(sample and self.links.paused(sample[2].key))
        if paused:
            active = None
        if sample and not active and not paused:
            row = self.mem.db.execute(
                "SELECT project,space FROM echo_links WHERE key=?", (sample[2].key,)
            ).fetchone()
            if row:
                active = Active(sample[0], sample[1], sample[2], Route(*row), sample[4])
        if self.private.get():
            text = "无痕中 · 识别已暂停"
        elif not self.auto.get():
            text = "手动模式 · 使用顶部选择和已有程序绑定"
        elif sample:
            text = "已识别 " + sample[2].caption
            if paused:
                text += "  ·  已暂停，仅基础拼音"
            elif active:
                self.last_scene = active.scene.key
                text += "  /  " + active.route.project
                if not self.scene_rows.exists(self.last_scene):
                    self.reload_links()
            else:
                text += "  ·  输入拼音后建档"
        else:
            text = "等待指定软件的前台会话"
            if self.last_scene and self.scene_rows.exists(self.last_scene):
                text += "   ·   最近使用 " + str(
                    self.scene_rows.item(self.last_scene, "values")[1]
                )
        seen = sample[2] if sample else None
        if (
            paused != self.scene_paused
            or seen != self.detected_scene
            or (self.detected is None) != (active is None)
            or (
                active
                and (
                    self.detected.scene != active.scene
                    or self.detected.route != active.route
                )
            )
        ):
            self.scene_paused = paused
            self.detected_scene = seen
            self.detected = active
        self.dashboard.refresh()
        self.scene_state.config(text=text[:68])

    def follow_scene(self):
        if self.closed:
            return
        self.display_scene()
        self.scene_job = self.r.after(300, self.follow_scene)

    def privacy_page(self, page):
        option(
            page,
            "无痕模式",
            "所有软件只用基础拼音，暂停上下文、个人词库、续写、学习与统计。重启后保留。",
            self.private,
            self.apply_policy,
        )
        row = band(page, (18, 6))
        txt(row, "软件排除", 17, INK, True).pack(side="left")
        txt(row, "按进程名匹配，同名软件的所有窗口均使用无痕模式。", 13, MUTED).pack(
            side="left", padx=14
        )
        row = band(page, (4, 12))
        self.app_name = tk.StringVar()
        entry = fieldbox(row, self.app_name, 24)
        entry.pack(side="left", ipady=7)
        raw_entry(entry)
        entry.bind("<Return>", lambda e: self.add_exclusion())
        action(row, "添加", self.add_exclusion, True).pack(side="left", padx=8)
        action(row, "选择 .exe 文件", self.browse_exe).pack(side="left")
        action(row, "移除选中项", self.remove_exclusion, danger=True).pack(side="right")
        txt(
            page,
            "例如 notepad.exe   ·   浏览器会整款排除，无法按单个网站区分。",
            13,
            MUTED,
        ).pack(anchor="w", pady=(0, 9))
        area = band(page)
        self.ex_list = tk.Listbox(
            area,
            height=6,
            bd=0,
            highlightbackground=LINE,
            highlightthickness=1,
            font=(FONT, -15),
            activestyle="none",
            selectbackground=ACTIVE,
            selectforeground=BLUE,
            exportselection=False,
        )
        scroll = ttk.Scrollbar(area, command=self.ex_list.yview)
        self.ex_list.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.ex_list.pack(side="left", fill="x", expand=True)
        self.ex_list.insert("end", *sorted(self.excluded))
        self.policy_note = txt(page, "", 13, BLUE)
        self.policy_note.pack(anchor="w", pady=10)

    def browse_exe(self):
        path = filedialog.askopenfilename(
            parent=self.r, title="选择要排除的软件", filetypes=[("应用程序", "*.exe")]
        )
        if path:
            self.app_name.set(path)
            self.add_exclusion()

    def add_exclusion(self):
        try:
            name = executable(self.app_name.get())
        except ValueError as e:
            self.message(str(e))
            return
        if name in self.excluded:
            self.message("这个软件已在排除列表中")
            return
        if len(self.excluded) >= 60:
            self.message("排除列表已满，请先移除不用的项目")
            return
        self.excluded.add(name)
        self.app_name.set("")
        self.apply_policy()

    def remove_exclusion(self):
        selected = self.ex_list.curselection()
        if not selected:
            self.message("请先选中要移除的软件")
            return
        self.excluded.remove(self.ex_list.get(selected[0]))
        self.apply_policy()

    def apply_policy(self):
        private = self.private.get()
        if self.lex:
            self.lex.clear_input_cache()
        if getattr(self, "workshop", None):
            self.set_workshop(None)
        if self.engine:
            if private:
                self.engine.suspend()
            else:
                self.engine.purge()
        if self.host:
            self.host.policy.update(private, self.excluded, self.counting.get())
        self.update_preview_warmup()
        with self.mem.db:
            self.mem.db.executemany(
                "INSERT OR REPLACE INTO echo_settings VALUES(?,?)",
                [
                    ("private", str(int(private))),
                    ("counting", str(int(self.counting.get()))),
                    ("excluded", "\n".join(sorted(self.excluded))),
                ],
            )
        self.ex_list.delete(0, "end")
        self.ex_list.insert("end", *sorted(self.excluded))
        self.policy_note.config(
            text="全局无痕已开启" if private else f"已排除 {len(self.excluded)} 款软件"
        )
        self.configure_scenes(False)
        self.configure()
        self.update_stats()
        if not self.demo:
            self.clear()
        else:
            self.reset()
        self.message(
            "已保存，下一次输入生效" if self.host else "独立预览，设置仅在本次预览生效"
        )

    def stats_page(self, page):
        bar = band(page, (0, 14))
        self.period = tk.StringVar(value="今天")
        combo(
            bar, self.period, ["今天", "近 7 天", "近 30 天"], 10, self.update_stats
        ).pack(side="left")
        tk.Checkbutton(
            bar,
            text="启用本地统计",
            font=(FONT, -14),
            variable=self.counting,
            command=self.apply_policy,
            bg=WHITE,
            fg=INK,
            activebackground=WHITE,
        ).pack(side="left", padx=14)
        self.stats_state = txt(bar, "", 13, GREEN)
        self.stats_state.pack(side="left")
        action(bar, "清空统计", self.clear_stats, danger=True).pack(side="right")
        self.metrics = []
        for titles in [
            ("输入汉字", "首选率", "选词次数"),
            ("续写采纳率", "采纳 / 展示", "估算节省按键"),
        ]:
            row = band(page, (0, 7))
            for i, title in enumerate(titles):
                row.columnconfigure(i, weight=1, uniform="tile")
                tile = box(row, ACTIVE if not i else BG, padx=16, pady=8)
                tile.grid(row=0, column=i, sticky="ew", padx=(0, 7 if i < 2 else 0))
                txt(tile, title, 13, MUTED).pack(anchor="w")
                value = txt(
                    tile, "—", 24, BLUE if not i else INK, True, family="Segoe UI"
                )
                value.pack(anchor="w")
                self.metrics.append(value)
        txt(page, "每日输入汉字", 15, INK, True).pack(anchor="w", pady=(5, 2))
        self.chart = tk.Canvas(page, height=110, bg=WHITE, highlightthickness=0)
        self.chart.pack(fill="x")
        self.chart.bind("<Configure>", lambda e: self.update_stats())
        txt(
            page,
            "首选率按选择第一个候选词的比例计算。每组续写展示和采纳各计一次，连续 Tab 不重复计次。\n按每个续写汉字原需一个首字母、选词与接受各一次估算。仅统计 Echo 成功上屏，删除不回扣。",
            12,
            MUTED,
        ).pack(anchor="w", pady=(6, 0))

    def clear_stats(self):
        if messagebox.askyesno(
            "清空输入统计",
            "删除所有日期的输入统计？词库和学习数据会保留。",
            parent=self.r,
        ):
            self.activity.clear(self.mem.db)
            self.update_stats()

    def update_stats(self):
        n = {"今天": 1, "近 7 天": 7, "近 30 天": 30}[self.period.get()]
        rows = days(self.mem.db, max(7, n))
        han, choices, first, offers, taken, extra = map(
            sum, zip(*(v for _, v in rows[:n]))
        )

        def rate(x, y):
            return f"{x / y:.1%}" if y else "—"

        for label, value in zip(
            self.metrics,
            [
                f"{han:,}",
                rate(first, choices),
                f"{choices:,}",
                rate(taken, offers),
                f"{taken:,} / {offers:,}",
                f"{extra:,}",
            ],
        ):
            label.config(text=value)
        status = (
            "无痕中 · 已暂停"
            if self.private.get()
            else "统计中"
            if self.counting.get()
            else "已暂停"
        )
        self.stats_state.config(text=status if self.host else "仅预览")
        c = self.chart
        c.delete("all")
        step = max(c.winfo_width(), 300) / len(rows)
        peak = max(1, max(v[0] for _, v in rows))
        for i, (day, v) in enumerate(reversed(rows)):
            x = (i + 0.5) * step
            y = 84 - 61 * v[0] / peak
            color = BLUE if i == len(rows) - 1 else "#8ab5f6"
            half = min(step * 0.33, 26)
            c.create_rectangle(
                x - half, y - 2, x + half, 84, fill=color if v[0] else LINE, outline=""
            )
            if len(rows) == 7 or i % 5 == 0 or i == len(rows) - 1:
                c.create_text(
                    x,
                    99,
                    text="今天" if i == len(rows) - 1 else day[5:].replace("-", "/"),
                    font=(FONT, -11),
                    fill=MUTED,
                )
            if len(rows) == 7 or v[0] == peak:
                c.create_text(
                    x, y - 13, text=str(v[0]), font=("Segoe UI", -12), fill=INK
                )

    def configure(self):
        enabled = self.ai.get() and not self.private.get()
        for control in (self.remember, self.collect, self.context_switch):
            control.config(state="normal" if enabled else "disabled")
        if not enabled:
            self.learn.set(False)
        # Publish revocation before a settings write can block on SQLite.
        if self.host:
            self.host.configure_learning(self.learn.get(), enabled and self.names.get())
            self.host.set_context(enabled and self.context_enabled.get())
        else:
            self.message("独立预览不会开启日常输入学习。")
        # Disabling AI pauses these features without changing saved preferences.
        for key in ("names", "context_enabled"):
            self.book.save(key, int(getattr(self, key).get()))

    def manage(self, op):
        if not self.host:
            return self.message("预览模式没有可管理的训练记录。")
        if self.pending_management:
            return self.message("上一项学习数据操作仍在处理中。")
        visit = self.route
        target = visit.target
        name = self.route.project + (
            " · " + self.person.get() if self.route.space else ""
        )
        try:
            stamp = management_stamp(self.mem.db, target)
        except sqlite3.Error:
            return self.message("无法读取学习状态，请稍后重试。")
        if stamp is None:
            return self.message("对象已变化，请重新确认。")
        msg = (
            "清除该范围的训练样本、个人模型、常用词偏好和自动组词？手动词条和改写反馈会保留。"
            if op == "clear"
            else "恢复上一个模型？没有备份时恢复基础排序。"
        )
        if not messagebox.askyesno(name, msg, parent=self.r) or self.closed:
            return
        if self.route is not visit:
            return self.message("项目或对象已切换，请重新确认。")
        result = self.host.request_management(op, target, stamp)
        self.pending_management = (result, op, target, name)
        self.message("正在处理学习数据…")

    def check_management(self):
        if not self.pending_management:
            return
        result, op, target, name = self.pending_management
        if not result.done() and self.host.stop.is_set():
            result.cancel()
        if not result.done():
            return
        self.pending_management = None
        outcome = "unavailable" if result.cancelled() else result.result()
        action = "清除" if op == "clear" else "回退"
        if outcome == "done":
            done = "已清除学习数据" if op == "clear" else "已回退个人模型"
            if self.route.target == target:
                try:
                    if self.engine:
                        self.engine.purge()
                    if op == "clear":
                        self.load_words(bool(self.route.space))
                    self.refresh_after_forget()
                except sqlite3.Error:
                    return self.message(f"{done}，界面刷新失败，请重新打开。")
            return self.message(f"{done} · {name}")
        self.message(
            {
                "changed": "项目、对象或学习状态已改变，请重新确认。",
                "empty": "没有可回退的个人模型。",
                "unavailable": "学习服务不可用，未执行操作。",
                "failed": f"{action}失败，数据库未提交更改，请重试。",
            }[outcome]
        )

    def appearance(self, page):
        bar = band(page, (0, 8))
        for name, var, choices, w in [
            ("配色", self.theme, THEMES, 9),
            ("字体", self.font, FONTS, 14),
            ("字号", self.size, ["10", "11", "12", "13", "14", "16"], 5),
        ]:
            txt(bar, name).pack(side="left")
            combo(bar, var, choices, w, self.save).pack(side="left", padx=(8, 18))
        stage = band(page, (4, 6), bg=BG, padx=20, pady=9)
        self.look = box(
            stage,
            WHITE,
            padx=14,
            pady=9,
            highlightthickness=1,
            highlightbackground=LINE,
        )
        self.look.pack(fill="x")
        option(
            page,
            "启用本地 AI 排序与补全",
            (
                "双模型预热会提前加载言泉和水杉，增加内存占用。启动预热和空闲释放只管言泉。"
                if DUAL_WARM in self.load_modes
                else "关闭后释放排序与补全模型，保留基础拼音。空闲释放仅在两分钟后卸载言泉。"
            ),
            self.ai,
            self.save,
        )
        row = band(page, (9, 10))
        txt(row, "补全策略").pack(side="left")
        combo(row, self.mode, ["自适应", "精简", "均衡", "积极"], 9, self.save).pack(
            side="left", padx=(12, 18)
        )
        tk.Checkbutton(
            row,
            text="选词后继续预测",
            variable=self.follow,
            command=self.save,
            font=(FONT, -14),
            bg=WHITE,
            activebackground=WHITE,
            fg=INK,
            cursor="hand2",
            bd=0,
        ).pack(side="left")
        self.load_choice = combo(
            row, self.load_mode, self.load_modes, 12, self.change_load_mode
        )
        self.load_choice.pack(side="right")
        txt(row, "模型加载", 13, MUTED).pack(side="right", padx=8)
        rule(page)
        row = band(page, (14, 8))
        self.exe = tk.StringVar()
        txt(row, "软件绑定").pack(side="left")
        fieldbox(row, self.exe, 18).pack(side="left", padx=12, ipady=6)
        for caption, state in [("关联当前项目", True), ("解除", False)]:
            action(row, caption, lambda v=state: self.bind_app(v)).pack(
                side="left", padx=4
            )
        action(row, "恢复默认外观", self.defaults).pack(side="right")
        txt(
            page,
            "填写程序文件名，例如 notepad.exe。自动会话优先，其次是软件绑定，最后是顶部项目。",
            13,
            MUTED,
        ).pack(anchor="w")
        summary = band(page, (5, 0))
        self.bindings = txt(summary, "", 13, BLUE)
        action(summary, "管理全部绑定", self.manage_apps).pack(side="right")
        self.bindings.pack(side="left", fill="x")

    def manage_apps(self):
        w = tk.Toplevel(self.r, bg=WHITE)
        w.transient(self.r)
        w.title("管理全部软件绑定")
        body = box(w, padx=22, pady=18)
        body.pack(fill="both", expand=True)
        txt(body, "软件绑定", 20, INK, True).pack(anchor="w")
        txt(
            body,
            "自动识别会话时优先使用会话绑定。解除软件绑定会保留项目和词条。",
            13,
            MUTED,
        ).pack(anchor="w", pady=8)
        bar = band(body, (0, 10))
        query = tk.StringVar(w)
        txt(bar, "搜索软件或项目").pack(side="left")
        fieldbox(bar, query, 26).pack(side="left", padx=10, ipady=5)
        count = txt(bar, "", 13, BLUE)
        count.pack(side="right")
        rows = grid(body, [("程序文件名", 320), ("关联项目", 270)])
        rows.configure(height=9)
        detail = txt(body, "", 13, MUTED, wraplength=580)
        detail.pack(anchor="w", pady=9)
        actions = band(body)
        entries = {}

        def select(*_):
            ids = rows.selection()
            item = entries.get(ids[0]) if ids else None
            detail.config(text=f"{item[0]} → {item[1]}" if item else "请选择一条绑定")
            move.config(
                state="normal" if item and item[1] != self.project.get() else "disabled"
            )
            remove.config(state="normal" if item else "disabled")

        def refresh(*_):
            rows.delete(*rows.get_children())
            entries.clear()
            term = query.get().strip().casefold()
            for app, project in self.mem.lib.bindings():
                if term in app.casefold() or term in project.casefold():
                    entries[rows.insert("", "end", values=(app, project))] = (
                        app,
                        project,
                    )
            count.config(text=f"共 {len(entries)} 条")
            select()

        def change(on):
            ids = rows.selection()
            if ids and ids[0] in entries:
                app, old = entries[ids[0]]
                if self.update_app(w, app, old, self.project.get() if on else ""):
                    refresh()

        move = action(actions, "改绑到当前项目", lambda: change(True))
        move.pack(side="left")
        remove = action(actions, "解除绑定", lambda: change(False), danger=True)
        remove.pack(side="left", padx=10)
        action(actions, "完成", w.destroy).pack(side="right")
        rows.bind("<<TreeviewSelect>>", select)
        query.trace_add("write", refresh)
        refresh()
        w.bind("<Escape>", lambda _: w.destroy())
        w.grab_set()
        w.focus_set()

    def bind_app(self, state):
        app = self.exe.get().strip().lower()
        old = next(iter(self.mem.lib.resolve(app=app)), "")
        self.update_app(self.r, app, old, self.project.get() if state else "")

    def update_app(self, parent, app, old, target):
        """Request a list refresh after a successful edit or a stale selection."""
        if target == old:
            self.message("已关联当前项目" if old else "该软件尚未绑定项目")
            return
        if old:
            prompt = (
                f"将 {app} 从「{old}」改绑到「{target}」？"
                if target
                else f"解除 {app} 与「{old}」的绑定？项目和词条会保留。"
            )
            if not messagebox.askyesno("调整软件绑定", prompt, parent=parent):
                return
        try:
            self.mem.lib.bind(app, target, expected=old)
        except (ValueError, sqlite3.Error) as ex:
            if parent is self.r:
                self.message(str(ex))
            else:
                messagebox.showwarning("未更新绑定", str(ex), parent=parent)
            return isinstance(ex, ValueError)
        if self.host:
            self.host.binding_changed(app)
        self.sample()
        self.message("已更新绑定")
        return True

    def defaults(self):
        self.theme.set(THEMES[0])
        self.font.set(FONTS[0])
        self.size.set("12")
        self.save()

    def sample(self):
        old = self.page
        self.page = 0
        self.render(
            self.look,
            "wo jin tian",
            ["我今天", "我几天", "我家庭"],
            ["我今天", "早上", "去了一趟公司"] if self.ai.get() else [],
            False,
        )
        self.page = old
        apps = [
            app
            for app, project in self.mem.lib.bindings()
            if project == self.project.get()
        ]
        names = ", ".join(apps)
        if len(names) > 36:
            names = names[:35] + "…"
        self.bindings.config(
            text=f"当前项目已关联 {len(apps)} 个软件   {names}"
            if apps
            else "当前项目未绑定软件"
        )

    def change_load_mode(self):
        self.fallback_load = False
        self.save()

    def update_preview_warmup(self):
        # A running input service owns its models. Only the standalone preview
        # needs its own warm pair, and only on an explicit request.
        if self.host:
            return
        enabled = (
            self.load_mode.get() == DUAL_WARM
            and DUAL_WARM in self.load_modes
            and self.ai.get()
            and not self.private.get()
        )
        if enabled and not self.preview_warm:
            if not self.engine:
                self.engine = make_engine()
            self.engine.warmup_dual()
        self.preview_warm = enabled

    def warm_label(self, engine):
        state = engine.warm_state() if hasattr(engine, "warm_state") else "loading"
        caption, color = {
            "failed": ("双模型预热未完成", RED),
            "loading": ("双模型预热中…", BLUE),
            "ready": ("双模型已就绪", GREEN),
        }[state]
        self.status.configure(text="●  " + caption, fg=color)

    def save(self):
        self.book.save("follow", int(self.follow.get()))
        if (
            not self.follow.get()
            and not self.demo
            and not self.raw.get()
            and (self.tails or self.poll)
        ):
            self.commit("")
        for key in ["theme", "font", "size", "mode", "load_mode", "ai"]:
            if key == "load_mode" and self.fallback_load:
                continue
            value = getattr(self, key).get()
            self.book.save(key, int(value) if key == "ai" else value)
        if not self.ai.get():
            if getattr(self, "workshop", None):
                self.set_workshop(None)
            if self.engine:
                self.cancel()
                self.engine.suspend()
            if self.demo:
                self.reset()
            else:
                self.search()
        if not self.ai.get() or str(self.collect["state"]) == "disabled":
            self.configure()
        self.sync()
        self.sample()
        self.message(
            "已保存。下一次输入时生效。"
            if self.host
            else "外观已更新，仅在本次预览内生效。"
        )

    def refresh(self):
        if self.closed:
            return
        self.scope.config(
            text=self.project.get()[:18]
            + (
                "  /  " + self.person.get()[:18]
                if self.route.space
                else "  /  项目通用"
            )
        )
        if self.host:
            self.check_management()
            text = self.host.learn_error or self.host.learn_status
            if text:
                self.detail.configure(text=text)
            if self.host.error:
                self.status.configure(text="●  服务异常", fg=RED)
            elif self.private.get():
                self.status.configure(text="●  无痕模式", fg=BLUE)
            elif not self.ai.get():
                self.status.configure(text="●  本地 AI 已关闭", fg=BLUE)
            elif getattr(getattr(self.host, "engine", None), "disabled", None):
                self.status.configure(text="●  已回退至言泉", fg=RED)
            elif self.host.ready.is_set() and self.load_mode.get() == DUAL_WARM:
                self.warm_label(self.host.engine)
            elif self.host.ready.is_set():
                self.status.configure(text="●  本地服务运行中", fg=GREEN)
        elif self.preview_warm:
            self.warm_label(self.engine)
        else:
            self.status.configure(text="独立预览模式", fg=GREEN)
        if (
            (self.lex or (self.engine and not self.preview_warm))
            and not self.poll
            and time.monotonic() - self.last_lookup > 20
        ):
            if self.wording:
                self.wording.extension.cancel()
            if self.preview_warm:
                # Keep the requested models, not the preview's input cache.
                self.engine.purge()
            elif self.engine:
                self.engine.close()
                self.engine = None
            if self.lex:
                self.lex.close()
            self.lex = None
        try:
            self.activity.flush(self.mem.db)
        except sqlite3.Error:
            self.message("暂时无法保存统计，下次刷新时重试")
        if self.current == 6:
            self.update_stats()
        if self.current == 4:
            self.usage.configure(text="当前进程内存   " + stat())
        self.dashboard.refresh()
        self.timer = self.r.after(1000, self.refresh)

    def close(self):
        if self.host and not messagebox.askyesno(
            "退出 Echo",
            "退出后系统将无法用 Echo 转换拼音。请先切回其他输入法。\n希望继续输入可取消并最小化窗口。",
            parent=self.r,
        ):
            return
        self.finish()
        self.r.destroy()

    def finish(self):
        if self.closed:
            return
        self.closed = True
        if self.wording:
            self.wording.finish()
        if getattr(self, "workshop", None):
            self.workshop.stop.set()
        self.r.after_cancel(self.timer)
        self.r.after_cancel(self.scene_job)
        if self.observer:
            self.observer.close()
        if self.note_timer:
            self.r.after_cancel(self.note_timer)
        self.cancel()
        self.docs.close()
        if self.engine:
            self.engine.close()
        if self.lex:
            self.lex.close()
        if self.host:
            self.host.shutdown()
        self.activity.flush(self.mem.db)
        self.mem.close()


if __name__ == "__main__":
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        root = app_window(preview=True)
        ui = Center(root, Path(tmp) / "preview.db")
        if "--show-mini" in sys.argv:
            ui.mini.enabled.set(True)
            ui.mini.toggle()
        root.mainloop()
