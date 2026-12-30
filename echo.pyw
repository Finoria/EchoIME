"""Window-only Echo IME lab. Does not register a keyboard or monitor other apps."""

import math
import sqlite3
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from cassotis import Dictionary
from completion import MODES, Preferences
from docui import DocumentPanel, confirm_import
from extract import dialogue
from feedback_ui import EditPanel
from memory import Memory, field, spelling
from pipeline import query
from predict import Predictor, Steps, rank
from spaces import Route, prediction_epoch

BG, PAPER, INK, GREEN, MUTED = "#eef3f4", "#ffffff", "#153345", "#096956", "#496577"
FONT = "Microsoft YaHei UI"


def label(parent, text, size=10, color=INK, bold=False, **kw):
    return tk.Label(
        parent,
        text=text,
        font=(FONT, size, "bold" if bold else "normal"),
        fg=color,
        bg=parent["bg"],
        anchor="w",
        **kw,
    )


def button(parent, txt, fn, primary=False):
    return tk.Button(
        parent,
        text=txt,
        command=fn,
        relief="flat",
        bd=0,
        cursor="hand2",
        font=(FONT, 10),
        padx=10,
        pady=5,
        fg="white" if primary else GREEN,
        bg=GREEN if primary else "#e2f2ee",
        activebackground="#cbe6df",
    )


def row(parent):
    f = tk.Frame(parent, bg=parent["bg"])
    f.pack(fill="x", pady=5)
    return f


def entry(parent, var, width=14):
    return tk.Entry(
        parent,
        textvariable=var,
        font=(FONT, 12),
        relief="flat",
        bg="#f2f6f8",
        fg=INK,
        width=width,
        highlightthickness=1,
        highlightbackground="#c4d5db",
        highlightcolor=GREEN,
    )


class App:
    def __init__(self, r, path):
        self.r = r
        self.mem = Memory(path)
        self.dictionary = Dictionary()
        self.engine = Predictor()
        self.pref = Preferences()
        self.mode = tk.StringVar(value=MODES[0])
        self.locked = False
        self.preview_epoch = None
        self.awaiting = None
        self.session = None
        self.poll_id = None
        self.inflight = False
        self.level = "均衡"
        self.steps = Steps()
        self.timer = self.last = None
        self.order = []
        self.offset = 0
        self.reading = ""
        self.project = tk.StringVar(value="试用")
        self.py = tk.StringVar()
        self.before = tk.StringVar()
        self.learn = tk.BooleanVar()
        self.newword = tk.StringVar()
        self.source = tk.StringVar(value="手选")
        self.demo = False
        r.title("Echo IME   /   回声 · 记忆实验室  0.5")
        r.configure(bg=BG)
        r.minsize(870, 710)
        r.geometry("960x740")
        style = ttk.Style(r)
        style.theme_use("clam")
        style.configure("TNotebook", background=BG, borderwidth=0)
        style.configure(
            "TNotebook.Tab", font=(FONT, 11), padding=(18, 8), background=BG
        )
        style.map("TNotebook.Tab", background=[("selected", PAPER)])
        style.configure("Treeview", rowheight=32, font=(FONT, 10))
        style.configure("Treeview.Heading", font=(FONT, 10))
        head = tk.Frame(r, bg=BG)
        head.pack(fill="x", padx=24, pady=14)
        label(head, "Echo    回声", 18, INK, True).pack(side="left")
        label(head, "    05   /   拼音实验室", 10, MUTED).pack(side="left")
        self.combo = ttk.Combobox(
            head,
            textvariable=self.project,
            width=14,
            font=(FONT, 11),
            postcommand=self.projects,
        )
        self.combo.pack(side="right", ipady=3)
        label(head, "项目  ").pack(side="right")
        self.role = tk.StringVar()
        self.role_box = ttk.Combobox(
            head,
            textvariable=self.role,
            width=11,
            state="readonly",
            font=(FONT, 11),
            postcommand=self.role_choices,
        )
        self.role_box.pack(side="right", padx=(0, 14), ipady=3)
        self.role_box.bind("<<ComboboxSelected>>", self.use_role)
        label(head, "试打角色  ").pack(side="right")
        self.tabs = ttk.Notebook(r)
        self.tabs.pack(fill="both", expand=True, padx=24)
        page = tk.Frame(self.tabs, bg=PAPER, padx=20, pady=12)
        manage = tk.Frame(self.tabs, bg=PAPER, padx=16, pady=10)
        self.tabs.add(page, text="试打与补全")
        self.tabs.add(manage, text="个人记忆")
        examples = row(page)
        label(examples, "试一试   ", 10, MUTED).pack(side="left")
        for title, b, p, fixture in [
            ("混拼", "", "wojt", False),
            ("固定演示", "我觉得这个角色的", "dongzuo", True),
            ("实时三段", "请大家按顺序", "yiyi", False),
            ("同音词 ①", "这件事没有任何", "yiyi", False),
            ("同音词 ②", "他对这个方案提出了", "yiyi", False),
            ("改写练习", "", "worenwei", False),
            ("新名字", "今天见到了", "linxiyao", False),
        ]:
            button(
                examples, title, lambda x=b, y=p, z=fixture: self.example(x, y, z)
            ).pack(side="left", padx=3)
        label(page, "上文与结果   ·   可编辑，接受的内容追加到末尾", 10, MUTED).pack(
            fill="x", pady=(8, 3)
        )
        self.text = entry(page, self.before)
        self.text.pack(fill="x", ipady=8)
        inp = row(page)
        label(inp, "拼音   ").pack(side="left")
        self.box = entry(inp, self.py, 20)
        self.box.pack(side="left", ipady=6)
        button(inp, "清空试打", lambda: self.example("", "", False)).pack(side="right")
        self.status = label(inp, "", 10, GREEN)
        self.status.pack(side="left", padx=10)
        self.candidates = row(page)
        self.candidates.configure(height=40)
        self.candidates.pack_propagate(False)
        self.cards = row(page)
        self.cards.configure(height=48)
        self.cards.pack_propagate(False)
        label(
            page,
            "Tab 逐段接受，空格或数字选词，− / = 翻页，Enter 原样输入，Esc 取消。",
            10,
            MUTED,
        ).pack(fill="x")
        tuning = row(page)
        label(tuning, "补全长度  ").pack(side="left")
        options = ttk.Combobox(
            tuning,
            textvariable=self.mode,
            state="readonly",
            width=8,
            values=MODES,
            font=(FONT, 10),
        )
        options.pack(side="left", ipady=3)
        options.bind("<<ComboboxSelected>>", self.remode)
        self.mode_info = label(tuning, "", 9, MUTED)
        self.mode_info.pack(side="left", padx=8)
        button(tuning, "重置偏好", self.reset_preferences).pack(side="right")
        button(tuning, "减少推荐首选词", self.downvote).pack(side="right", padx=5)
        ttk.Separator(page).pack(fill="x", pady=5)
        a = row(page)
        label(a, "配对新词   ").pack(side="left")
        entry(a, self.newword, 15).pack(side="left", ipady=4)
        label(a, "   来源  ").pack(side="left")
        entry(a, self.source, 10).pack(side="left", ipady=4)
        button(a, "记入当前拼音", self.add, True).pack(side="left", padx=8)
        button(a, "撤销上次学习", self.undo).pack(side="right")
        tk.Checkbutton(
            page,
            text="学习选词和本次试打的补全长度偏好（固定演示除外）",
            variable=self.learn,
            bg=PAPER,
            font=(FONT, 10),
            fg=INK,
        ).pack(anchor="w")
        label(
            page,
            "改写学习单独开启。仅记录行为和必要的短词对，保留 30 天。可到「修改反馈」逐条删除。",
            9,
            MUTED,
        ).pack(fill="x")
        label(
            manage,
            "手动选词  /  双击试打。★ 为全局共享，再点可取消。文档记录请到「文档与角色」管理。",
            10,
            MUTED,
        ).pack(fill="x")
        table = tk.Frame(manage, bg=PAPER)
        table.pack(fill="both", expand=True, pady=10)
        cols = ["词语", "拼音", "次数", "等级", "剩余时间", "调权", "来源"]
        self.tree = ttk.Treeview(
            table, columns=cols, show="headings", selectmode="browse"
        )
        for col, width in zip(cols, [150, 118, 50, 58, 90, 50, 165]):
            self.tree.heading(col, text=col)
            self.tree.column(col, width=width, minwidth=40)
        scroll = ttk.Scrollbar(table, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<Double-1>", self.reuse)
        ops = row(manage)
        for title, action in [
            ("提高权重", "up"),
            ("降低权重", "down"),
            ("固定 / 取消固定", "pin"),
            ("忘掉词语", "drop"),
            ("撤销近一小时", "hour"),
            ("清空手选", "project"),
            ("全局共享", "share"),
        ]:
            button(ops, title, lambda act=action: self.action(act)).pack(
                side="left", padx=2
            )
        ops = row(manage)
        entry(ops, self.source, 12).pack(side="left", ipady=5)
        button(ops, "按左侧来源撤销", lambda: self.action("source")).pack(
            side="left", padx=4
        )
        for title, mode in [
            ("恢复全部", "restore"),
            ("合并导入", "merge"),
            ("备份全部", "save"),
        ]:
            button(ops, title, lambda x=mode: self.backup(x)).pack(side="right", padx=3)
        label(
            manage,
            "备份覆盖所有项目，JSON 明文保存，请妥善保管。默认临时 2 小时，3 次记 7 天，10 次记 30 天。",
            9,
            MUTED,
        ).pack(fill="x")
        self.note = label(
            r, "仅限本窗口  ·  不改变系统输入法  ·  请用英文模式键入拼音", 10, MUTED
        )
        self.note.pack(fill="x", padx=25, pady=10)
        self.docs = DocumentPanel(self, button, label, row, entry, PAPER, MUTED)
        self.edits = EditPanel(self, page, button, label, row, PAPER, MUTED)
        self.text.bind("<Return>", lambda e: self.edits.finish(True))
        self.box.bind("<Tab>", self.tab)
        for key, direction in (
            ("<minus>", -1),
            ("<equal>", 1),
            ("<Prior>", -1),
            ("<Next>", 1),
        ):
            self.box.bind(key, lambda e, d=direction: self.page(d))
        self.box.bind("<Return>", self.raw)

        self.box.bind("<space>", lambda e: self.pick(self.offset))
        self.box.bind("<Escape>", self.escape)
        for i in range(1, 7):
            self.box.bind(str(i), lambda e, j=i - 1: self.pick(j + self.offset))
        for var in (self.before, self.project, self.py):
            var.trace_add("write", self.changed)
        self.tabs.bind("<<NotebookTabChanged>>", self.switch)
        self.r.bind("<FocusOut>", self.blur)
        self.r.protocol("WM_DELETE_WINDOW", self.close)
        self.clean_id = self.r.after(60000, self.clean)
        self.r.after_idle(lambda: self.example("我觉得这个角色的", "dongzuo", True))

    def role_choices(self):
        roles = self.mem.db.execute(
            "SELECT DISTINCT CASE WHEN kind='人物' THEN word ELSE role END AS speaker FROM terms WHERE project=? AND (role<>'' OR kind='人物') ORDER BY speaker",
            (self.project.get().strip(),),
        )
        self.role_box.config(values=["通用", *(r[0] for r in roles)])

    def use_role(self, *_):
        role = self.role.get()
        self.tabs.select(0)
        self.example(
            role + "：" if role and role != "通用" else "", self.py.get(), False
        )
        self.r.after_idle(self.box.focus_set)

    def projects(self):
        self.combo.configure(
            values=list(dict.fromkeys(["试用", *self.mem.lib.projects()]))
        )

    def message(self, s):
        self.note.config(text=s)

    def blur(self, event):
        if event.widget == self.r:
            self.r.after_idle(self.check_focus)

    def check_focus(self):
        if self.r.winfo_ismapped() and not self.r.focus_displayof():
            self.cancel()
            self.session = None
            self.engine.cache.clear()
            self.show([], (), "已暂停，编辑拼音以重新预测")

    def remode(self, *_):
        self.changed()
        self.box.focus_set()

    def reset_preferences(self):
        self.pref.reset(self.project.get().strip())
        self.engine.cache.clear()
        self.remode()
        self.message("当前项目的临时降权、长度偏好和推理缓存已清除。")

    def downvote(self):
        if not self.preview_current():
            return "break"
        if not self.order or self.demo:
            return self.message("请先输入拼音，等实时首选词出现。")
        w = self.order[0]
        self.pref.reduce(self.project.get().strip(), spelling(self.py.get()), w)
        self.remode()
        self.message("已在本项目临时降低「" + w + "」的优先级。重置偏好或退出后失效。")

    def length_label(self):
        p = self.project.get().strip()
        self.level = self.pref.mode(p, self.mode.get())
        n = len(self.pref.lengths.get(p, []))
        self.mode_info.config(text=f"当前{self.level} · 会话样本 {n}/16")

    def finish_sample(self):
        if self.session and self.learn.get():
            self.pref.observe(*self.session)
            self.length_label()
        self.session = None

    def escape(self, event=None):
        if not self.preview_current():
            return "break"
        self.finish_sample()
        self.edits.skip()
        self.example(self.before.get(), "", False)
        return "break"

    def switch(self, *_):
        if self.tabs.index("current") != 0:
            self.edits.finish()
        self.changed()

    def example(self, b, p, demo):
        self.edits.finish()
        self.before.set(b)
        self.py.set(p)
        self.demo = demo
        self.newword.set("林夕瑶" if p == "linxiyao" else "")
        self.box.focus_set()
        if demo:
            self.cancel()
            self.show(
                ["动作"], ("动作", "还可以", "再自然一点。"), "固定示例 · 按三次 Tab"
            )
        self.text.xview_moveto(1)

    def cancel(self):
        self.engine.cancel()
        self.inflight = False
        self.awaiting = None
        if self.poll_id is not None:
            self.r.after_cancel(self.poll_id)
            self.poll_id = None
        if self.timer:
            self.r.after_cancel(self.timer)
            self.timer = None

    def changed(self, *args):
        if self.locked:
            return
        if args and args[0] == str(self.project):
            self.edits.discard()
        if args and args[0] == str(self.before):
            self.edits.edit()
        if args and args[0] == str(self.py) and self.py.get():
            self.edits.finish()
            self.finish_sample()
        else:
            self.session = None
        self.cancel()
        self.preview_epoch = None
        self.offset = 0
        self.reading = ""
        self.length_label()
        self.demo = False
        self.role.set(dialogue(self.before.get())[0] or "通用")
        self.show([], (), "")
        if self.tabs.index("current") == 1:
            self.refresh()
        elif self.tabs.index("current") == 2:
            self.docs.refresh()
        elif self.tabs.index("current") == 3:
            self.edits.refresh()
        elif self.py.get():
            self.timer = self.r.after(12, self.search)

    def preview_current(self):
        if self.demo or self.preview_epoch is None:
            return True
        try:
            if (
                prediction_epoch(self.mem.db, Route(self.project.get().strip()))
                == self.preview_epoch
            ):
                return True
        except sqlite3.Error:
            pass
        self.edits.discard()
        self.changed()
        self.message("记忆已变化，旧建议已取消。请重新选词。")
        return False

    def search(self):
        self.timer = None
        before = self.before.get()
        try:
            self.preview_epoch = prediction_epoch(
                self.mem.db, Route(field(self.project.get()))
            )
            q = query(
                self.dictionary,
                self.mem,
                field(self.project.get()),
                self.py.get(),
                before,
                self.pref,
                self.edits.prepare,
            )
        except ValueError as ex:
            self.status.config(text=str(ex))
            return
        self.reading = q.label
        if not q.words:
            self.status.config(text="暂无匹配，可继续输入或配对新词")
            return
        self.show(rank(q.words, q.weights, {}), (), "正在排序…")
        self.inflight = True
        mode = (
            self.edits.profile.pace(self.mode.get(), fallback=self.level)
            if self.edits.enabled.get()
            else self.level
        )
        self.engine.submit(before, q.words, q.weights, mode, q.tails)
        self.poll_id = self.r.after(5, self.poll)

    def page(self, direction):
        if not self.preview_current():
            return "break"
        if self.order:
            new = self.offset + 6 * direction
            if 0 <= new < len(self.order):
                self.offset = new
                self.show(self.order, self.steps.parts, "翻页")
        return "break"

    def raw(self, e=None):
        if self.py.get():
            self.commit(self.py.get(), (), "")
        return "break"

    def poll(self):
        self.poll_id = None
        if not self.preview_current():
            return
        result = self.engine.poll()
        if result:
            self.inflight = False
            words, parts, status = result
            if self.awaiting is not None:
                rest = parts[1:] if self.awaiting == words[0] else ()
                if rest and self.edits.draft:
                    self.edits.draft.offered = True
                self.awaiting = None
                self.show([], rest, "继续 Tab" if rest else "已追加")
            else:
                parts = self.edits.filter(parts)
                if self.edits.quiet:
                    status = "减少打扰 · 切到均衡可恢复"
                self.show(words, parts, status)
            return
        first = self.engine.poll_order()
        if first and self.awaiting is None:
            self.show(first, (), "已排序 · 续写中…")
        if (
            self.inflight
            and self.engine.pending.done()
            and self.engine.pending.exception()
        ):
            self.cancel()
            self.status.config(text="推理失败 · 使用基础候选")
            return
        if self.inflight:
            self.poll_id = self.r.after(8, self.poll)

    def show(self, words, parts, status):
        self.edits.show_hint(
            spelling(self.py.get()) if words and self.py.get() else "", parts
        )
        self.order = words
        self.steps.parts = parts
        if self.offset >= len(words):
            self.offset = 0
        hint = (
            f"{self.offset // 6 + 1}/{(len(words) + 5) // 6} · "
            if len(words) > 6
            else ""
        )
        self.status.config(
            text=(hint + self.reading[:24] + " · " if words and self.reading else "")
            + status
        )
        for frame in (self.candidates, self.cards):
            for child in frame.winfo_children():
                child.destroy()
        for i, w in enumerate(words[self.offset : self.offset + 6]):
            button(
                self.candidates,
                f"{i + 1}  {w}",
                lambda n=i + self.offset: self.pick(n),
                i == 0,
            ).pack(side="left", padx=2)
        for i, part in enumerate(() if self.offset else parts):
            button(
                self.cards,
                ("Tab   " if i == 0 else "＋  ") + part,
                lambda n=i + 1: self.accept(n),
                i == 0,
            ).pack(side="left", padx=2, fill="y")

    def tab(self, e=None):
        if not self.preview_current():
            return "break"
        if self.offset:
            return self.pick(self.offset)
        if self.steps.parts:
            self.accept(1)
            return "break"
        if self.order:
            # Commit only the visible candidate. Keep an in-flight tail iff the prefix agrees.
            self.commit(self.order[0], (), self.order[0], wait=self.inflight)
            return "break"

    def pick(self, i):
        if not self.preview_current():
            return "break"
        if i < len(self.order):
            if (
                i == 0
                and len(self.steps.parts) > 1
                and self.learn.get()
                and not self.demo
            ):
                self.pref.observe(self.project.get().strip(), 1, len(self.steps.parts))
                self.length_label()
            self.commit(self.order[i], (), self.order[i])
        return "break"

    def accept(self, n):
        if not self.preview_current():
            return "break"
        if not self.steps.parts:
            return
        offered = len(self.steps.parts)
        if self.learn.get() and not self.demo:
            if self.order:
                self.session = [self.project.get().strip(), min(n, offered), offered]
            elif self.session:
                self.session[1] += min(n, offered)
        chunk = self.steps.accept(n)
        if not self.steps.parts:
            self.finish_sample()
        self.commit(chunk, self.steps.parts, self.order[0] if self.order else "")

    def record(self, w):
        uid = self.mem.learn(self.project.get(), self.py.get(), w, self.source.get())
        if uid:
            self.last = uid
        self.message("已记住「" + w + "」" if uid else "已忽略重复点击")
        return uid

    def commit(self, chunk, rest, chosen, wait=False):
        uid = None
        if chosen and self.py.get() and self.learn.get() and not self.demo:
            try:
                uid = self.record(chosen)
            except ValueError as ex:
                self.message(str(ex))
        source = (
            (spelling(self.py.get()), self.order) if chosen and self.py.get() else None
        )
        self.edits.commit(chunk, chosen, uid, source)
        if wait:
            self.awaiting = chosen
        else:
            self.cancel()
        self.locked = True
        try:
            self.py.set("")
            self.before.set(self.before.get() + chunk)
        finally:
            self.locked = False
        self.text.xview_moveto(1)
        self.show([], rest, "续写中…" if wait else ("继续 Tab" if rest else "已追加"))
        self.box.focus_set()

    def add(self):
        try:
            self.record(field(self.newword.get()))
            self.changed()
            self.box.focus_set()
        except ValueError as ex:
            self.message(str(ex))

    def undo(self):
        if self.last:
            n = self.mem.revoke(uid=self.last)
            if self.edits.draft and self.edits.draft.learned == self.last:
                self.edits.discard()
            self.last = None
            self.changed()
            self.message("已撤销本次记录" if n else "记录已不存在")
        else:
            self.message("本次运行还没有可撤销的学习")

    def clean(self):
        self.mem.prune()
        if self.tabs.index("current") == 1:
            self.refresh()
        self.clean_id = self.r.after(60000, self.clean)

    def refresh(self):
        self.tree.delete(*self.tree.get_children())
        self.rows = self.mem.items(self.project.get().strip())
        links = self.mem.lib.links(self.project.get().strip())
        for i, x in enumerate(self.rows):
            seconds = x.expires - time.time()
            ttl = (
                "永久"
                if math.isinf(seconds)
                else (
                    f"{seconds / 86400:.1f} 天"
                    if seconds > 86400
                    else f"{max(1, math.ceil(seconds / 60))} 分钟"
                )
            )
            self.tree.insert(
                "",
                "end",
                iid=str(i),
                values=(
                    x.word,
                    x.py,
                    x.count,
                    x.level + (" ★" if (x.py, x.word) in links else ""),
                    ttl,
                    x.bias,
                    "、".join(x.sources),
                ),
            )

    def reuse(self, event):
        if self.tree.selection():
            x = self.rows[int(self.tree.selection()[0])]
            self.tabs.select(0)
            self.example("", x.py, False)

    def action(self, act):
        p = self.project.get().strip()
        if act in ("hour", "project", "source"):
            args = {"project": p}
            if act == "hour":
                args["start"] = time.time() - 3600
            if act == "source":
                args["source"] = self.source.get().strip()
            scope = {
                "hour": "最近一小时",
                "source": "来源「" + self.source.get() + "」",
                "project": "全部手选",
            }[act]
            if messagebox.askyesno("确认撤销", f"删除项目「{p}」中{scope}的记录？"):
                self.message(f"已移除 {self.mem.revoke(**args)} 条学习记录")
        else:
            if not self.tree.selection():
                return self.message("请先选中词语")
            x = self.rows[int(self.tree.selection()[0])]
            if act == "share":
                enabled = self.mem.lib.share(*x.key)
                self.message("已共享此词到所有项目" if enabled else "已取消共享")
            elif act == "drop":
                if messagebox.askyesno("确认删除", f"忘掉「{x.word}」的所有手选来源？"):
                    self.mem.forget(x.key)
            elif act == "pin":
                self.mem.adjust(x.key, pin=x.level != "永久")
            else:
                self.mem.adjust(x.key, delta=1 if act == "up" else -1)
        self.refresh()

    def backup(self, mode):
        try:
            if mode == "save":
                path = filedialog.asksaveasfilename(
                    defaultextension=".json",
                    initialfile=time.strftime("echo-%Y%m%d-%H%M%S.json"),
                )
                if not path:
                    return
                self.mem.save(path)
            else:
                path = filedialog.askopenfilename(filetypes=[("Echo JSON", "*.json")])
                if not path:
                    return
                if not confirm_import(self.r, self.mem, path, mode == "restore"):
                    return
                self.last = None
                self.edits.discard()
                self.edits.last = None
                self.docs.invalidate()
                self.pref = Preferences()
                self.engine.cache.clear()
            self.message(
                "操作完成"
                if mode in ("save", "restore")
                else "合并完成，不导入项目间选词批次"
            )
            self.refresh()
        except (
            OSError,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            OverflowError,
            RecursionError,
            sqlite3.Error,
        ) as ex:
            messagebox.showerror("未完成，请检查文件或使用新文件名", str(ex))

    def close(self):
        self.edits.discard()
        self.cancel()
        self.r.after_cancel(self.clean_id)
        self.docs.close()
        self.engine.close()
        self.dictionary.close()
        self.mem.close()
        self.r.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    from memory import data_folder

    data = data_folder()
    data.mkdir(exist_ok=True)
    app = App(root, data / "memory.db")
    root.mainloop()
