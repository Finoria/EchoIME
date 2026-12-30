"""In-memory wording suggestions in the dual controller's preview editor."""

import sqlite3
import tkinter as tk
from itertools import product

from layers import Layers
from wording import (
    EXPRESSIONS,
    FRAMES,
    MAX_LENGTH,
    PART_IDS,
    PARTS,
    PATTERNS,
    PREFIXES,
    PREVIEW,
    SOURCES,
    VERBS,
    Wording,
)
from wording_follow import Followup

INK = "#183634"
TEAL = "#086e64"
WASH = "#e7f4ef"
GRAY = "#536b68"
WHITE = "#ffffff"
FONT = "Microsoft YaHei UI"
SPELLINGS = ("xiexie", "ganxie", "mafan", "xinku", "zhidao", "shoudao", "mingbai")
PAGES = (range(len(EXPRESSIONS)), *PATTERNS)
ACROSS = len(PAGES)
MORE = ACROSS + 1
ROW_TIP = "点偏好看依据。忽略会清掉本行记录并暂停学习和提示。右侧拼音会清空试打框。"
# Demonstration spellings, not a recognition list. The scorer never sees this table.
DEMOS = (
    (("我先研究", "woxianyanjiu"), ("我先算", "woxiansuan")),
    (("帮我听", "bangwoting"), ("帮我算", "bangwosuan")),
    (("你先听", "nixianting"), ("你先算", "nixiansuan")),
    (("我再试", "wozaishi"), ("我再试", "wozaishi")),
)
TRANSFER_DEMOS = {
    "我": ("自己做", "我来查", "wolaicha"),
    "你": ("请对方做", "请你查", "qingnicha"),
}
FRAME_KEYS = (("wo", "xian"), ("bang", "wo"), ("ni", "xian"), ("wo", "zai"))
VERB_KEYS = ("kan", "wen", "cha", "zhao", "xiang", "gai")
SYLLABLES = tuple((*frame, verb) for frame in FRAME_KEYS for verb in VERB_KEYS)
KEYS = SPELLINGS + tuple("".join(row) for row in SYLLABLES)
SHORT_KEYS = SPELLINGS + tuple("".join(s[0] for s in row) for row in SYLLABLES)


def spelling_map():
    """Only complete, unambiguous codes from the closed three-syllable set."""
    matches = {}
    for frame, start in zip(FRAMES, FRAME_KEYS, strict=True):
        for verb, end in zip(VERBS, VERB_KEYS, strict=True):
            for parts in product(*((s[0], s) for s in (*start, end))):
                matches.setdefault("".join(parts), set()).add(frame + verb)
    return {key: next(iter(hits)) for key, hits in matches.items() if len(hits) == 1}


SHORTCUTS = spelling_map()


def button(parent, text, command):
    return tk.Button(
        parent,
        text=text,
        command=command,
        font=(FONT, -14),
        bg=WASH,
        fg=TEAL,
        activebackground="#d1ebe3",
        activeforeground=INK,
        cursor="hand2",
        relief="flat",
        bd=0,
        padx=9,
        pady=3,
    )


def label(parent, text, size=13, color=GRAY, bold=False, **kw):
    return tk.Label(
        parent,
        text=text,
        anchor="w",
        bg=WHITE,
        fg=color,
        font=(FONT, -size, "bold" if bold else "normal"),
        **kw,
    )


class WordingPreview:
    """All learning and display happen on Tk's UI thread, never in the broker."""

    def __init__(self, app, line, output):
        self.app = app
        self.output = output
        self.model = Wording()
        self.enabled = tk.BooleanVar(app.r, False)
        self.short = tk.BooleanVar(app.r, False)
        self.new_actions = tk.BooleanVar(app.r, False)
        self.transfer = tk.BooleanVar(app.r, False)
        self.extension = Followup(self)
        self.window = None
        self.tab = 0
        self.trail = None
        self.after_pick = None
        self.offered = None
        self.menu = button(line, "常用说法", self.open)
        self.menu.pack(side="right", padx=(7, 0))
        self.quick = button(line, "", self.accept)
        self.quick.configure(bg=TEAL, fg=WHITE)
        self.bound = []
        for flag in (app.private, app.ai):
            self.bound.append((flag, flag.trace_add("write", self.privacy)))
        for flag in (app.result, app.follow, self.new_actions, self.transfer):
            self.bound.append((flag, flag.trace_add("write", self.extension.cancel)))
        app.edit.bind("<Control-Return>", self.accept)

    def privacy(self, *_):
        if self.app.private.get() or not self.app.ai.get():
            self.enabled.set(False)
            self.short.set(False)
            self.new_actions.set(False)
            self.transfer.set(False)
            self.model.rows.clear()
            self.invalidate()

    def invalidate(self):
        self.extension.cancel()
        self.close()
        self.tab = 0
        self.trail = self.after_pick = self.offered = None
        self.quick.pack_forget()
        self.menu.configure(text="常用说法 · 开" if self.enabled.get() else "常用说法")

    def finish(self):
        for flag, token in self.bound:
            flag.trace_remove("write", token)
        self.bound.clear()
        self.model.rows.clear()
        self.invalidate()

    def scope(self):
        a = self.app
        r = a.route
        if (
            a.closed
            or a.private.get()
            or not a.ai.get()
            or r.role
            or getattr(a, "workshop", None)
            or a.project.get() != r.project
        ):
            return None
        try:
            allowed = Layers.read(a.mem.db, r.project)
            if not allowed.style or (r.space and not allowed.contact):
                return None
            if r.space:
                if a.book.people(r.project).get(a.person.get()) != r.space:
                    return None
            elif a.person.get() != "未选择":
                return None
        except sqlite3.Error:
            return None
        return self.model.scope(r.project, r.space)

    def prior(self, scope, stamp):
        """Only follow confirmed pieces since the last blank preview."""
        visible = self.app.result.get()
        if not visible:
            return ""
        if self.trail:
            part, visit, version = self.trail
            if visit == scope and version == stamp and PARTS[part] == visible:
                return PARTS[part]
        return None

    def picked(self, word, stamp):
        """Only a fresh, explicit candidate advances an unfinished built-in."""
        a = self.app
        if (
            not self.enabled.get()
            or not word
            or len(word) > MAX_LENGTH
            or a.demo
            or not stamp
            or (a.result.get() and not self.trail)
        ):
            self.trail = None
            return
        scope = self.scope()
        head = self.prior(scope, stamp)
        self.trail = None
        if scope is None or head is None:
            return
        phrase = head + word
        part = PART_IDS.get(phrase)
        if part is not None:
            self.trail = (part, scope, stamp)
            if phrase in PREFIXES and a.follow.get():
                self.after_pick = stamp
        elif self.model.learn(scope, phrase):
            self.refresh()

    def offer(self):
        a = self.app
        if (
            not self.enabled.get()
            or a.demo
            or a.page
            or (a.result.get() and not self.trail)
        ):
            return None
        if a.terms and a.raw.get() and a.preview_stamp:
            word, stamp, entered = a.terms[0], a.preview_stamp, False
            # This alternative is only for Ctrl+Enter. Never substitute a
            # different candidate for space, an explicit choice or Tab.
            if self.short.get() and not a.result.get():
                word = SHORTCUTS.get(a.raw.get().lower(), word)
            if not word or len(word) >= MAX_LENGTH:
                return None
            if not a.result.get() and word not in PREFIXES:
                return None
        elif self.after_pick and not a.raw.get() and a.follow.get():
            stamp = self.after_pick
            word, entered = "", True
        else:
            return None
        scope = self.scope()
        if scope is None:
            return None
        head = self.prior(scope, stamp)
        if head is None:
            return None
        hint = self.model.suggest(scope, head + word)
        if not hint:
            return None
        try:
            if stamp != a.memory_stamp():
                return None
        except sqlite3.Error:
            return None
        return scope, hint, entered, stamp, len(head)

    def draw(self):
        self.offered = self.offer()
        extra = self.extension.suffix()
        if extra:
            caption = f"试补「{extra}」"
        elif self.offered:
            _, hint, _, _, offset = self.offered
            tag = "推测 · " if hint.inferred else ""
            text = "补「" + hint.word[offset:] + "」" if offset else hint.word
            caption = tag + text
        else:
            self.quick.pack_forget()
            return
        self.quick.configure(text=f"{caption}  Ctrl+Enter")
        if not self.quick.winfo_manager():
            self.quick.pack(side="right", before=self.output)

    def accept(self, event=None):
        extra = self.extension.suffix()
        if extra:
            return self.app.commit(extra)
        current = self.offer()
        if current and current == self.offered:
            _, hint, _, _, cut = current
            # Accepting our own recommendation is never new evidence.
            return self.app.commit(hint.word[cut:])
        self.draw()
        return "break"

    def close(self):
        if self.window is not None:
            win, self.window = self.window, None
            win.destroy()

    def open(self):
        if self.window is not None:
            self.window.lift()
            return self.window
        a = self.app
        scope = self.scope()
        if scope is None:
            a.message("常用说法已暂停。请检查无痕、本地 AI、角色模拟及记忆组合。")
            return
        self.visit = a.route
        self.active = scope
        win = self.window = tk.Toplevel(a.r)
        win.title("常用说法 · 本次试打")
        win.configure(bg=WHITE, padx=22, pady=13)
        win.transient(a.r)
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.bind("<Escape>", lambda e: self.close())

        head = tk.Frame(win, bg=WHITE)
        head.pack(fill="x")
        label(head, "常用说法", 22, INK, True).pack(side="left")
        self.requested = tk.BooleanVar(win, self.enabled.get())
        self.toggle = tk.Checkbutton(
            head,
            text="本次试打启用",
            variable=self.requested,
            command=self.switch,
            bg=WHITE,
            fg=TEAL,
            activebackground=WHITE,
            font=(FONT, -15, "bold"),
            cursor="hand2",
            bd=0,
        )
        self.toggle.pack(side="right")
        name = a.person.get() if self.visit.space else "项目通用"
        label(win, f"{self.visit.project[:20]}  /  {name[:20]}", 14, TEAL).pack(
            anchor="w", pady=(2, 12)
        )
        label(
            win, "仅试打框生效。按手选项目和对象统计内置说法，停用、无痕或退出后清空。"
        ).pack(anchor="w")
        label(
            win, "点选或从空白试打框输入。连选 3 次学会一行，两行一致时再推测同组。"
        ).pack(anchor="w")
        nav = tk.Frame(win, bg=WASH, padx=3, pady=3)
        nav.pack(fill="x", pady=(11, 6))
        self.tabs = []
        for i, title in enumerate(
            ("日常表达", *(f + "…" for f in FRAMES), "换个开头", "新动词")
        ):
            tab = button(nav, title, lambda n=i: self.select_tab(n))
            tab.pack(side="left", fill="x", expand=True)
            self.tabs.append(tab)
        self.grid = tk.Frame(win, bg=WHITE)
        self.grid.pack(fill="x", pady=(3, 5))
        self.tip = label(win, ROW_TIP)
        self.tip.pack(anchor="w")
        self.note = label(win, "", 13, TEAL, wraplength=650, justify="left")
        self.note.pack(anchor="w", pady=(5, 8))
        footer = tk.Frame(win, bg=WHITE)
        footer.pack(fill="x")
        self.clear_button = button(footer, "清空当前范围", self.clear)
        self.clear_button.pack(side="left")
        button(footer, "返回试打", self.close).pack(side="right")
        self.select_tab(self.tab)
        return win

    def select_tab(self, page):
        if not self.current():
            self.invalidate()
            return
        self.tab = page
        grid = self.grid
        for i, tab in enumerate(self.tabs):
            tab.configure(
                bg=TEAL if page == i else WASH, fg=WHITE if page == i else TEAL
            )
        for widget in grid.winfo_children():
            widget.destroy()
        self.buttons, self.states, self.trials, self.mutes = {}, [], [], []
        if page in (ACROSS, MORE):
            if page == ACROSS:
                self.transfer_page(grid)
            else:
                self.actions_page(grid)
            self.refresh()
            return
        self.tip.configure(text=ROW_TIP)
        grid.columnconfigure(0, minsize=66)
        grid.columnconfigure(1, weight=1, minsize=265)
        grid.columnconfigure(2, minsize=155)
        grid.columnconfigure(3, minsize=143)
        for col, title in enumerate(
            ("开头", "点一下，选一次", "偏好与依据", "试打", "本行")
        ):
            label(grid, title, 13, GRAY, True).grid(
                row=0, column=col, sticky="w", padx=6, pady=(0, 4)
            )
        for i, group in enumerate(PAGES[page], 1):
            prefix, endings = PREVIEW[group]
            label(grid, prefix, 15, INK, True).grid(row=i, column=0, padx=6, pady=4)
            row = tk.Frame(grid, bg=WHITE)
            row.grid(row=i, column=1, sticky="w", padx=(5, 6))
            for end in endings:
                word = prefix + end
                b = button(row, word, lambda s=word: self.teach(s))
                b.pack(side="left", padx=(0, 4))
                self.buttons[word] = b
            status = button(grid, "", lambda n=group: self.explain(n))
            status.configure(bg=WHITE, anchor="w", padx=1)
            status.grid(row=i, column=2, sticky="ew", padx=6)
            self.states.append(status)
            trial = button(grid, KEYS[group], lambda n=group: self.try_row(n))
            trial.grid(row=i, column=3, sticky="ew", padx=6, pady=2)
            self.trials.append(trial)
            mute = button(grid, "忽略", lambda n=group: self.ignore(n))
            mute.configure(bg=WHITE, fg=GRAY)
            mute.grid(row=i, column=4, sticky="ew", padx=2, pady=2)
            self.mutes.append(mute)
        if page:
            options = tk.Frame(grid, bg=WHITE)
            options.grid(row=7, column=0, columnspan=5, sticky="w", padx=2)
            self.short_toggle = tk.Checkbutton(
                options,
                text="句式简拼",
                variable=self.short,
                command=self.change_short,
                bg=WHITE,
                fg=TEAL,
                activebackground=WHITE,
                cursor="hand2",
                font=(FONT, -14, "bold"),
                bd=0,
            )
            self.short_toggle.pack(side="left")
            self.short_info = label(options, "", 13, TEAL)
            self.short_info.pack(side="left", padx=(10, 0))
        grid.rowconfigure(7, minsize=39)
        self.refresh()

    def follow_page(self, grid, title, flag):
        self.tip.configure(
            text="先选中试打的文字，看到绿色「试补」后按 Ctrl+Enter。试打会清空原来的预览文字。"
        )
        box = tk.Frame(grid, bg=WHITE, width=685, height=302)
        box.grid(row=0, column=0, columnspan=5, rowspan=8, sticky="nsew")
        box.pack_propagate(False)
        toggle = tk.Checkbutton(
            box,
            text=title,
            variable=flag,
            command=self.refresh,
            bg=WHITE,
            fg=TEAL,
            activebackground=WHITE,
            cursor="hand2",
            font=(FONT, -16, "bold"),
            bd=0,
        )
        toggle.pack(anchor="w", pady=(5, 4))
        return box, toggle

    def actions_page(self, grid):
        box, self.new_toggle = self.follow_page(
            grid, "选词后试补新动词", self.new_actions
        )
        label(box, "沿用同一开头的偏好。本机模型只评估末尾 3～4 个字，不记新词。").pack(
            anchor="w"
        )
        label(
            box,
            "先练习两行。例如在「我先…」各点三次「我先看看」「我先问问」，回来试打「我先研究」。",
        ).pack(anchor="w", pady=(2, 9))
        self.action_rows = []
        for i, frame in enumerate(FRAMES):
            band = tk.Frame(box, bg=WHITE)
            band.pack(fill="x", pady=4)
            label(band, frame + "…", 15, INK, True, width=9).pack(
                side="left", padx=(6, 0)
            )
            status = label(band, "", 14, TEAL)
            status.pack(side="left")
            trial = button(band, "试打", lambda n=i: self.try_action(n))
            trial.configure(width=15)
            trial.pack(side="right", padx=(10, 6))
            button(band, "去练习", lambda n=i: self.select_tab(n + 1)).pack(
                side="right"
            )
            self.action_rows.append((status, trial))

    def transfer_page(self, grid):
        box, self.transfer_toggle = self.follow_page(
            grid, "换个开头也试补", self.transfer
        )
        label(
            box,
            "挑一个场景，每行各选 3 次。两行都用叠词，或都用「一下」，就能换个开头试打。",
        ).pack(anchor="w")
        cards = tk.Frame(box, bg=WHITE)
        cards.pack(fill="both", expand=True, pady=(12, 5))
        self.transfer_rows = {}
        self.transfer_cards = {}
        for actor, frames in SOURCES.items():
            title, sample, _ = TRANSFER_DEMOS[actor]
            card = tk.Frame(
                cards,
                bg=WHITE,
                highlightbackground="#d8e5e2",
                highlightthickness=1,
                padx=12,
                pady=9,
            )
            card.pack(
                side="left",
                fill="both",
                expand=True,
                padx=(0, 6) if actor == "我" else (6, 0),
            )
            top = tk.Frame(card, bg=WHITE)
            top.pack(fill="x", pady=(0, 4))
            label(top, title, 16, INK, True).pack(side="left")
            why = button(top, "查看依据", lambda who=actor: self.explain_transfer(who))
            why.configure(bg=WHITE)
            why.pack(side="right")
            for frame, verb in zip(frames, ("看", "问"), strict=True):
                row = tk.Frame(card, bg=WHITE)
                row.pack(fill="x", pady=3)
                prefix = frame + verb
                for end in (verb, "一下"):
                    word = prefix + end
                    b = button(row, word, lambda s=word: self.teach(s))
                    b.pack(side="left", padx=(0, 7))
                    self.buttons[word] = b
                count = label(row, "", 13, GRAY)
                count.pack(side="right", padx=8)
                self.transfer_rows[prefix] = count
            status = label(card, "", 14, TEAL)
            status.pack(anchor="w", pady=(7, 5))
            trial = button(
                card, "试打 · " + sample, lambda who=actor: self.try_transfer(who)
            )
            trial.pack(fill="x")
            self.transfer_cards[actor] = status, trial, why

    def refresh_transfer(self, enabled, message):
        state = "normal" if enabled else "disabled"
        self.transfer_toggle.configure(state=state)
        active = enabled and self.transfer.get() and self.app.follow.get()
        rows = self.model.rows.get(self.active, {})
        for prefix, count in self.transfer_rows.items():
            group = PREFIXES[prefix]
            row = rows.get(group)
            paused = group in rows and row is None
            for index, end in enumerate(PREVIEW[group][1]):
                chosen = row and row.last == index
                self.buttons[prefix + end].configure(
                    bg=TEAL if chosen else WASH,
                    fg=WHITE if chosen else TEAL,
                    state="disabled" if paused else state,
                )
            count.configure(
                text="已忽略"
                if paused
                else "已学会"
                if row and row.confident
                else f"{row.scores[row.last] if row else 0} / 3"
            )
        for actor, (status, trial, why) in self.transfer_cards.items():
            _, sample, _ = TRANSFER_DEMOS[actor]
            side = self.model.shared_side(self.active, actor, sample[-1])
            if side is None:
                hint = "等两个开头的用法一致"
                if self.model.shared_side(self.active, actor) is not None:
                    hint = "已忽略「查」，可换其他动词"
            else:
                hint = "可以试试「" + sample + ("查", "一下")[side] + "」"
            status.configure(text=hint)
            trial.configure(
                state="normal" if active and side is not None else "disabled"
            )
            why.configure(state=state)
        if not enabled:
            message = "先勾选右上角「本次试打启用」。"
        elif not self.app.follow.get():
            message = "请先在「外观与输入」里开启「选词后继续预测」。"
        elif not self.transfer.get():
            message = "勾选「换个开头也试补」后可试打。不需要开启「新动词」。"
        self.note.configure(
            text=message
            or "两个场景分别判断。只借用已有偏好，不记新句。与 Tab 首段相同或把握不足时不提示。"
        )

    def explain_transfer(self, actor):
        if not self.enabled.get() or not self.current():
            return
        rows = self.model.rows.get(self.active, {})
        examples = []
        for frame in SOURCES[actor]:
            for group in PATTERNS[FRAMES.index(frame)]:
                row = rows.get(group)
                if row:
                    prefix, ends = PREVIEW[group]
                    if not row.confident:
                        self.note.configure(
                            text=f"「{prefix}」这一行还没确定。去「{frame}…」继续选，或忽略这一行。"
                        )
                        return
                    examples.append(prefix + ends[row.last])
        side = self.model.shared_side(self.active, actor)
        if side is None:
            text = "需要两个开头、至少两个不同动词。所有已练习的行要用同一种结尾，忽略的行不计。"
        else:
            text = (
                "依据「"
                + "」「".join(examples[:4])
                + "」"
                + ("等" if len(examples) > 4 else "")
                + "，试补"
                + ("叠词", "「一下」")[side]
                + "。"
            )
        self.note.configure(text=text)

    def try_transfer(self, actor):
        _, sample, key = TRANSFER_DEMOS[actor]
        if (
            self.current()
            and self.enabled.get()
            and self.transfer.get()
            and self.app.follow.get()
            and self.model.shared_side(self.active, actor, sample[-1]) is not None
        ):
            self.close()
            self.app.try_word(key)
            self.app.message(
                f"先选「{sample}」，再按 Ctrl+Enter 接受绿色试补。Tab 保留普通续写。"
            )

    def refresh_actions(self, enabled, message):
        self.new_toggle.configure(state="normal" if enabled else "disabled")
        active = enabled and self.new_actions.get() and self.app.follow.get()
        for i, (status, trial) in enumerate(self.action_rows):
            side = self.model.preferred_side(self.active, FRAMES[i])
            if side is None:
                status.configure(text="还没有一致偏好")
                trial.configure(text="需先练习", state="disabled")
            else:
                sample, _ = DEMOS[i][side]
                status.configure(text=("偏好叠词", "偏好「一下」")[side])
                trial.configure(
                    text="试打 · " + sample, state="normal" if active else "disabled"
                )
        if not enabled:
            message = "先勾选右上角「本次试打启用」。"
        elif not self.app.follow.get():
            message = "请先在「外观与输入」里开启「选词后继续预测」。"
        elif not self.new_actions.get():
            message = "勾选「选词后试补新动词」后可试打。只影响本窗口的试打框。"
        self.note.configure(
            text=message or "和 Tab 首段相同、模型把握不足或同组有分歧时，不另提示。"
        )

    def try_action(self, i):
        if not (
            self.current()
            and self.enabled.get()
            and self.new_actions.get()
            and self.app.follow.get()
        ):
            return
        side = self.model.preferred_side(self.active, FRAMES[i])
        if side is not None:
            sample, key = DEMOS[i][side]
            self.close()
            self.app.try_word(key)
            self.app.message(
                f"先选「{sample}」，再按 Ctrl+Enter 接受绿色试补。Tab 保留普通续写。"
            )

    def spelling(self, group):
        return SHORT_KEYS[group] if self.short.get() else KEYS[group]

    def change_short(self):
        if not self.current():
            self.invalidate()
            return
        self.refresh("四组句式共用这个选项。空格、数字与 Tab 仍按原候选输入。")
        self.draw()

    def explain(self, group):
        if not self.enabled.get() or not self.current():
            return
        prefix, endings = PREVIEW[group]
        rows = self.model.rows.get(self.active, {})
        hint = self.model.suggest(self.active, prefix)
        if hint and hint.inferred:
            examples = [
                PREVIEW[g][0] + PREVIEW[g][1][rows[g].last] for g in hint.sources
            ]
            message = "根据「" + "」「".join(examples) + "」推测「" + hint.word + "」。"
        elif rows.get(group):
            row = rows[group]
            word = prefix + endings[row.last]
            message = f"最近选了「{word}」，偏好分 {row.scores[row.last]}。达到 3 分才推荐，改选会暂停旧提示。"
        elif group in rows:
            message = "本行已忽略。点「恢复」后可重新学习或接收同组推测。"
        else:
            message = (
                "至少两行学会同一种用法，且同组没有不确定或相反的选择，才会推测这一行。"
            )
        self.note.configure(text=message)

    def ignore(self, group):
        if self.enabled.get() and self.current():
            self.extension.cancel()
            prefix = PREVIEW[group][0]
            rows = self.model.rows.get(self.active, {})
            paused = group in rows and rows[group] is None
            self.model.ignore(self.active, prefix, not paused)
            self.trail = self.after_pick = None
            self.draw()
            self.refresh(
                ("已恢复" if paused else "已忽略") + "「" + prefix + "」这一行。"
            )

    def current(self):
        return (
            self.window is not None
            and self.visit is self.app.route
            and self.active == self.scope()
        )

    def refresh(self, message=""):
        if self.window is None:
            return
        if not self.current():
            self.invalidate()
            return
        enabled = self.enabled.get()
        groups = self.model.rows.get(self.active, {})
        self.clear_button.configure(state="normal" if enabled else "disabled")
        if self.tab == ACROSS:
            self.refresh_transfer(enabled, message)
            return
        if self.tab == MORE:
            self.refresh_actions(enabled, message)
            return
        if self.tab:
            self.short_toggle.configure(state="normal" if enabled else "disabled")
            frame = FRAMES[self.tab - 1]
            group = PREFIXES[frame + "查"]
            first, second, verb = SYLLABLES[group - len(EXPRESSIONS)]
            example = (
                f"试打 {SHORT_KEYS[group]}、{first + second[0] + verb[0]} 或 {KEYS[group]}，按 Ctrl+Enter 采用绿色建议。"
                if self.short.get()
                else f"可分开选「{frame}」「看」「看」。勾选后，四组句式支持简拼和混拼。"
            )
            self.short_info.configure(text=example)
        for i, group in enumerate(PAGES[self.tab]):
            prefix, endings = PREVIEW[group]
            hint = self.model.suggest(self.active, prefix)
            row = groups.get(group)
            paused = group in groups and row is None
            if paused:
                text = "已忽略"
            elif hint:
                text = ("推测 · " if hint.inferred else "已学 · ") + hint.word
            elif row:
                text = f"{prefix}{endings[row.last]}  {row.scores[row.last]} / 3"
            else:
                text = "暂未确定" if enabled else "未开启"
            state = "normal" if enabled else "disabled"
            self.states[i].configure(text=text, state=state)
            self.mutes[i].configure(text="恢复" if paused else "忽略", state=state)
            active = "disabled" if paused else state
            self.trials[i].configure(state=active, text=self.spelling(group))
            for end in endings:
                self.buttons[prefix + end].configure(state=active)
        self.note.configure(
            text=message
            or (
                "Ctrl+Enter 采用绿色建议，Tab 照常补全。接受推荐不会重复计数。"
                if enabled
                else "勾选「本次试打启用」开始体验。不会在其他软件里统计或替换用词。"
            )
        )

    def switch(self):
        if not self.current():
            self.invalidate()
            return
        self.enabled.set(self.requested.get())
        if not self.enabled.get():
            self.short.set(False)
            self.new_actions.set(False)
            self.transfer.set(False)
            self.model.rows.clear()
        self.menu.configure(text="常用说法 · 开" if self.enabled.get() else "常用说法")
        self.trail = self.after_pick = None
        self.app.draw()
        self.refresh()

    def teach(self, word):
        if self.enabled.get() and self.current():
            if not self.model.learn(self.active, word):
                return
            self.extension.cancel()
            self.refresh("已选「" + word + "」。点右侧拼音按新开头试写。")
            self.draw()

    def clear(self):
        if self.current():
            self.extension.cancel()
            self.model.rows.pop(self.active, None)
            self.trail = self.after_pick = None
            self.draw()
            self.refresh("已清空当前范围，其他项目和对象不受影响。")

    def try_row(self, group):
        if self.enabled.get() and self.current():
            self.close()
            self.app.try_word(self.spelling(group))
            self.app.message(
                "Ctrl+Enter 采用绿色建议，空格和 Tab 仍用原来的首选。"
                if self.short.get() and group >= len(EXPRESSIONS)
                else "首选为对应开头时按 Ctrl+Enter。若它排在后面，请先选中这个词。"
            )
