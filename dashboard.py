"""Task home for the desktop controller. No model or independent profile access."""

import tkinter as tk
from dataclasses import dataclass
from tkinter import ttk

FONT = "Microsoft YaHei UI"
WHITE = "#ffffff"
INK = "#163734"
SUB = "#506760"
GREEN = "#096c5c"
DARK = "#0b514b"
LIGHT = "#e2f3ed"
LINE = "#d6e6e1"
WARM = "#fff5e9"


def shorten(value, limit):
    if len(value) <= limit:
        return value
    half = limit // 2
    return value[:half] + "…" + value[-(limit - half - 1) :]


@dataclass(frozen=True)
class View:
    source: str
    scope: str
    hint: str
    issue: str
    title: str
    detail: str
    action: str


def view_for(app, override):
    """Report only observed overrides. A manual selection isn't a live app."""
    project, person = app.project.get(), app.person.get()
    manual = (
        shorten(project, 9)
        + "  ·  "
        + (shorten(person, 8) if person != "未选择" else "项目通用")
    )
    source, scope = "手选记忆" if app.host else "试打使用的记忆", manual
    hint = (
        "软件绑定和自动会话可优先使用其他记忆。"
        if app.host
        else "临时预览，关闭窗口后清空。"
    )
    cause = ""
    if app.private.get():
        cause = "private"
        source, scope, hint = (
            "全局无痕",
            "仅基础拼音",
            "手选范围保留，暂停调用个人记忆。",
        )
    elif app.detected_scene:
        if app.scene_paused:
            cause = "paused"
            source, scope, hint = "当前会话已暂停", "仅基础拼音", "其他会话不受影响。"
        elif not app.detected:
            cause = "pending"
            source, scope, hint = (
                "新会话",
                "等待首次输入",
                "首次输入时尝试建档，暂不调用对象记忆。",
            )
        else:
            route = app.detected.route
            name = "项目通用"
            if route.space:
                name = next(
                    (
                        n
                        for n, k in app.book.people(route.project).items()
                        if k == route.space
                    ),
                    "",
                )
            if name:
                source = "自动会话使用的记忆"
                scope = shorten(route.project, 9) + "  ·  " + shorten(name, 8)
                hint = "会话绑定优先于下方手选。试打使用手选范围。"
            else:
                cause = "pending"
                source, scope, hint = "会话绑定", "对象已变更", "请检查会话绑定。"
    elif override and override.kind == "excluded":
        cause = "excluded"
        source, scope, hint = (
            "最近输入 · 软件已排除",
            "仅基础拼音",
            "排除只影响指定软件。",
        )
    elif override and override.kind == "bound":
        source, scope, hint = (
            "最近输入 · 软件绑定",
            shorten(override.project, 16) + "  ·  项目通用",
            "软件绑定优先于手选。试打使用手选范围。",
        )
    elif app.auto.get():
        hint = (
            "等待指定软件的会话。当前显示手选范围。"
            if app.host
            else "预览不会识别其他软件的会话。"
        )
    if not cause:
        if app.host and app.host.error:
            cause = "error"
        elif not app.ai.get():
            cause = "ai"
        elif not app.follow.get():
            cause = "follow"
        elif app.host and not app.host.ready.is_set():
            cause = "starting"
    entries = {
        "private": (
            "全局无痕已开启",
            "所有软件的续写、识别、学习和统计都已暂停。",
            "查看隐私设置",
        ),
        "paused": (
            "这段会话已暂停",
            "只有当前会话暂停。恢复前，请核对会话和目标记忆。",
            "查看暂停会话",
        ),
        "pending": (
            "会话还没就绪",
            "检查自动切换是否选对了软件，或前往会话绑定查看。",
            "查看会话绑定",
        ),
        "excluded": (
            "最近输入的软件已排除",
            "同名软件的所有窗口只使用基础拼音。",
            "查看排除列表",
        ),
        "error": (
            "本地服务异常",
            "系统输入服务遇到问题。请先检查服务状态。",
            "查看服务设置",
        ),
        "starting": (
            "本地服务启动中",
            "启动完成后会自动刷新。可以先试打固定例句。",
            "检查续写设置",
        ),
        "ai": (
            "本地 AI 已关闭",
            "基础拼音仍可用。打开后恢复本地排序和分段续写。",
            "启用本地 AI",
        ),
        "follow": (
            "选词后不再续写",
            "输入拼音时仍有分段建议。打开后，选词后也会尝试预测。",
            "打开选词后预测",
        ),
        "": (
            "续写已开启",
            "连续按 Tab，每次接一段。没有合适的后文时，Echo 会收起提示。",
            "检查续写设置",
        ),
    }
    return View(source, scope, hint, cause, *entries[cause])


def label(parent, text, size=14, color=INK, bold=False, **kw):
    return tk.Label(
        parent,
        text=text,
        bg=parent["bg"],
        fg=color,
        font=(FONT, -size, "bold" if bold else "normal"),
        anchor="w",
        justify="left",
        padx=0,
        pady=0,
        bd=0,
        **kw,
    )


def button(parent, text, command, primary=False, **kw):
    base, hover = (GREEN, "#07554a") if primary else ("#edf5f2", LIGHT)
    b = tk.Button(
        parent,
        text=text,
        command=command,
        relief="flat",
        bd=0,
        highlightthickness=0,
        bg=base,
        fg=WHITE if primary else GREEN,
        activebackground=hover,
        activeforeground=WHITE if primary else GREEN,
        padx=12,
        pady=6,
        font=(FONT, -14, "bold"),
        cursor="hand2",
        **kw,
    )
    b.bind("<Enter>", lambda _: b.configure(bg=hover))
    b.bind("<Leave>", lambda _: b.configure(bg=base))
    return b


class Dashboard:
    def __init__(self, app, parent):
        self.app = app
        self.frame = tk.Frame(parent, bg=WHITE)
        self.state = self.key = self.dialog = None
        self.header()
        deck = tk.Frame(self.frame, bg=WHITE)
        deck.pack(fill="x")
        deck.columnconfigure(0, weight=11, uniform="panels")
        deck.columnconfigure(1, weight=10, uniform="panels")
        left = tk.Frame(deck, bg=DARK, padx=18, pady=12)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 7))
        self.source = label(left, "", 13, "#c4e7dd")
        self.source.pack(fill="x")
        self.scope = label(left, "", 21, WHITE, True)
        self.scope.pack(fill="x", pady=(2, 0))
        self.hint = label(left, "", 12, "#d1e7df")
        self.hint.pack(fill="x", pady=(3, 9))
        self.selectors(left)
        self.card = tk.Frame(
            deck,
            bg=WHITE,
            padx=18,
            pady=12,
            highlightthickness=1,
            highlightbackground=LINE,
        )
        self.card.grid(row=0, column=1, sticky="nsew", padx=(7, 0))
        self.title = label(self.card, "", 18, INK, True)
        self.title.pack(fill="x")
        self.detail = label(self.card, "", 14, SUB, wraplength=346)
        self.detail.pack(fill="x", pady=(5, 9))
        self.actions = tk.Frame(self.card, bg=WHITE)
        self.actions.pack(side="bottom", fill="x")
        self.main = button(self.actions, "", self.repair, True)
        self.main.pack(side="left")
        self.check = button(self.actions, "检查其他设置", self.inspect)
        self.tiles()
        app.r.bind("<Control-Key-0>", lambda _: app.show_home())

    def header(self):
        top = tk.Frame(self.frame, bg=WHITE)
        top.pack(fill="x", pady=(14, 13))
        if self.app.logo:
            tk.Label(top, image=self.app.logo, bg=WHITE, bd=0).pack(
                side="left", padx=(0, 10)
            )
        label(top, "Echo  回声拼音", 19, INK, True).pack(side="left")
        self.health = label(top, "", 13, SUB)
        self.health.pack(side="left", padx=15)
        self.all = button(top, "全部功能  →", lambda: self.app.open(0), True)
        self.all.pack(side="right")
        self.private = button(top, "开启无痕", self.app.mini.toggle_private)
        self.private.pack(side="right", padx=10)
        self.pin = tk.Checkbutton(
            top,
            text="置顶浮窗",
            variable=self.app.mini.enabled,
            command=self.app.mini.toggle,
            font=(FONT, -14),
            bg=WHITE,
            activebackground=WHITE,
            fg=GREEN,
            cursor="hand2",
        )
        self.pin.pack(side="right", padx=(0, 6))

    def selectors(self, parent):
        row = tk.Frame(parent, bg=DARK)
        row.pack(side="bottom", fill="x")
        row.columnconfigure(0, weight=1, uniform="selector")
        row.columnconfigure(1, weight=1, uniform="selector")
        a = self.app
        self.selects = []
        for i, (caption, var, fn) in enumerate(
            [("手选项目", a.project, a.change_project), ("手选对象", a.person, a.sync)]
        ):
            label(row, caption, 12, "#c4e7dd").grid(
                row=0, column=i, sticky="w", pady=(0, 3)
            )
            widget = ttk.Combobox(
                row, state="readonly", width=9, textvariable=var, font=(FONT, -14)
            )
            widget.grid(row=1, column=i, sticky="ew", padx=(0, 9))
            widget.bind("<<ComboboxSelected>>", lambda e, callback=fn: callback())
            self.selects.append(widget)
        projects, people = self.selects
        projects.configure(
            postcommand=lambda: projects.configure(values=a.book.projects())
        )
        people.configure(
            postcommand=lambda: people.configure(
                values=["未选择", *a.book.people(a.project.get())]
            )
        )
        button(row, "＋ 新建项目", a.create_project).grid(row=1, column=2, sticky="ns")

    def tiles(self):
        parent = tk.Frame(self.frame, bg=WHITE)
        parent.pack(fill="x", pady=(12, 14))
        self.shortcuts = {}
        for col, (index, glyph, title, detail) in enumerate(
            [
                (1, "\ue8b7", "记住一个词", "整个项目都能用"),
                (3, "\ue716", "记住称呼", "只给一个人用"),
                (2, "\ue8e5", "导入文档", "提取词条和对白"),
                (8, "\ue8ab", "自动切换", "跟随聊天对象"),
            ]
        ):
            parent.columnconfigure(col, weight=1, uniform="task")
            tile = tk.Frame(
                parent,
                bg="#f5f9f7",
                padx=12,
                pady=9,
                highlightthickness=1,
                highlightbackground=LINE,
                takefocus=True,
            )
            self.shortcuts[index] = tile
            tile.grid(
                row=0,
                column=col,
                sticky="ew",
                padx=(0 if col == 0 else 5, 0 if col == 3 else 5),
            )
            tk.Label(
                tile,
                text=glyph,
                font=("Segoe MDL2 Assets", -20),
                bg=tile["bg"],
                fg=GREEN,
            ).pack(side="left", padx=(0, 9))
            label(tile, title, 15, INK, True).pack(anchor="w")
            label(tile, detail, 12, SUB).pack(anchor="w")

            def tint(color, t=tile):
                for w in [t, *t.winfo_children()]:
                    w.configure(bg=color)

            for item in [tile, *tile.winfo_children()]:
                item.configure(cursor="hand2")
                item.bind("<Button-1>", lambda e, n=index: self.app.open(n))
                item.bind("<Enter>", lambda e, paint=tint: paint(LIGHT))
                item.bind("<Leave>", lambda e, paint=tint: paint("#f5f9f7"))
            for key in ("<Return>", "<space>"):
                tile.bind(key, lambda e, n=index: self.app.open(n))
            tile.bind(
                "<FocusIn>", lambda e: e.widget.configure(highlightbackground=GREEN)
            )
            tile.bind(
                "<FocusOut>", lambda e: e.widget.configure(highlightbackground=LINE)
            )

    def refresh(self, force=False):
        a = self.app
        override = a.host.recent_override() if a.host else None
        key = (
            override,
            a.project.get(),
            a.person.get(),
            a.role.get(),
            a.private.get(),
            a.auto.get(),
            a.ai.get(),
            a.follow.get(),
            a.scene_paused,
            a.detected_scene,
            a.detected.route if a.detected else None,
            bool(a.host and a.host.error),
            bool(a.host and a.host.ready.is_set()),
            a.status["text"],
            len(a.excluded),
        )
        if not force and key == self.key:
            return
        self.key = key
        state = self.state = view_for(a, override)
        role = (
            ""
            if a.private.get() or not a.route.role
            else "   ·   手选角色  " + shorten(a.route.role, 8)
        )
        self.source.configure(text=state.source + role)
        self.scope.configure(text=state.scope)
        self.hint.configure(text=state.hint)
        self.private.configure(text="退出无痕" if a.private.get() else "开启无痕")
        self.health.configure(
            text=a.status["text"] + "  ·  " + a.model_label, fg=a.status["fg"]
        )
        warn = state.issue not in ("", "starting")
        color = WARM if warn else WHITE
        self.card.configure(bg=color, highlightbackground="#f4d8b7" if warn else LINE)
        self.actions.configure(bg=color)
        self.title.configure(text=state.title, bg=color, fg="#8b451a" if warn else INK)
        self.detail.configure(text=state.detail, bg=color)
        self.main.configure(text=state.action)
        if warn:
            self.check.pack(side="left", padx=7)
        else:
            self.check.pack_forget()
        a.mini.update(state)
        if self.dialog:
            self.update_checks()

    def repair(self):
        a = self.app
        # A stale button must not change the next setting further down the list.
        shown = self.state.issue
        self.refresh()
        if shown != self.state.issue:
            return
        if shown in ("ai", "follow"):
            # Restore only the built-in exercise. Never resubmit user text.
            resume = a.demo and not a.raw.get() and a.result.get() == "我今天"
            getattr(a, shown).set(True)
            a.save()
            if resume and a.demo and a.terms and a.follow.get():
                a.pick(0)
        elif shown in ("private", "excluded"):
            a.open(7)
        elif shown in ("paused", "pending"):
            key = a.detected_scene.key if a.detected_scene else None
            a.open(8)
            if key and a.scene_rows.exists(key):
                a.scene_rows.selection_set(key)
                a.scene_rows.see(key)
        elif shown == "error":
            a.open(5)
        else:
            self.inspect()

    def inspect(self):
        if self.dialog:
            self.dialog.lift()
            return
        win = self.dialog = tk.Toplevel(self.app.r)
        win.title("Echo · 续写检查")
        win.configure(bg=WHITE, padx=22, pady=20)
        win.transient(self.app.r)
        win.resizable(False, False)
        self.check_header = label(win, "", 19, INK, True)
        self.check_header.pack(fill="x")
        label(
            win, "检查当前设置。点右侧按钮前往对应页面，不会自动解除隐私限制。", 13, SUB
        ).pack(anchor="w", pady=(6, 14))
        self.lines = []
        for name, target in [
            ("全局无痕", 7),
            ("软件排除", 7),
            ("会话绑定", 8),
            ("本地 AI 排序与补全", 5),
            ("选词后继续预测", 5),
        ]:
            row = tk.Frame(win, bg=WHITE)
            row.pack(fill="x", pady=4)
            label(row, name, 14, INK).pack(side="left")
            button(row, "查看设置", lambda n=target: self.leave(n)).pack(side="right")
            value = label(row, "", 14, GREEN)
            value.pack(side="right", padx=14)
            self.lines.append(value)
        label(win, "即使已开启，翻页或没有合适后文时也可能不显示续写。", 13, SUB).pack(
            anchor="w", pady=(14, 10)
        )
        button(win, "完成", self.leave, True).pack(side="right")
        win.bind("<Escape>", lambda e: self.leave())
        win.protocol("WM_DELETE_WINDOW", self.leave)
        self.update_checks()
        win.geometry(
            f"+{max(0, self.app.r.winfo_rootx() + 130)}+{max(0, self.app.r.winfo_rooty() + 80)}"
        )
        win.grab_set()
        win.focus_set()

    def update_checks(self):
        a = self.app
        self.check_header.configure(text=self.state.title)
        scene = (
            "无痕中"
            if a.private.get()
            else "已暂停"
            if a.scene_paused
            else "手动"
            if not a.auto.get()
            else "会话已绑定"
            if a.detected
            else "等待会话"
        )
        for line, (value, warn) in zip(
            self.lines,
            [
                ("已开启" if a.private.get() else "未开启", a.private.get()),
                (f"已排除 {len(a.excluded)} 款", bool(a.excluded)),
                (scene, a.scene_paused),
                ("已开启" if a.ai.get() else "已关闭", not a.ai.get()),
                ("已开启" if a.follow.get() else "已关闭", not a.follow.get()),
            ],
            strict=True,
        ):
            line.configure(text=value, fg="#9a491d" if warn else GREEN)

    def leave(self, target=None):
        self.dialog.destroy()
        self.dialog = None
        if target is not None:
            self.app.open(target)
