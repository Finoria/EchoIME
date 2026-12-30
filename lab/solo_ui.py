"""Scratch input for the standalone experiment. Nothing is persisted."""

import tkinter as tk
from time import perf_counter

from mini import raw_entry

INK = "#193244"
TEAL = "#00695e"
BG = "#f0f5f7"
MUTE = "#506c78"
FONT = "Microsoft YaHei UI"


class Preview:
    def __init__(self, root, engine):
        self.root = root
        self.engine = engine
        self.words = []
        self.page = 0
        self.job = None
        self.tail = []
        self.raw = tk.StringVar(root)
        self.text = tk.StringVar(root)
        self.busy = False
        self.span = None
        root.title("Echo 回声拼音   /   独立试打")
        root.configure(bg=BG, padx=24, pady=18)
        root.geometry("880x510")
        root.minsize(820, 490)

        def bar(color=BG, pad=0):
            frame = tk.Frame(root, bg=color)
            frame.pack(fill="x", pady=pad)
            return frame

        def label(parent, text, color=MUTE, size=14):
            item = tk.Label(
                parent, text=text, font=(FONT, -size), bg=parent["bg"], fg=color
            )
            item.pack(side="left")
            return item

        def button(frame, name, fn, primary=False):
            return tk.Button(
                frame,
                text=name,
                command=fn,
                relief="flat",
                bd=0,
                cursor="hand2",
                font=(FONT, -15),
                bg=TEAL if primary else "white",
                fg="white" if primary else INK,
                padx=10,
                pady=6,
            )

        row = bar()
        label(row, "Echo   /   独立试打", INK, 22)
        label(row, "     雾凇词库   +   水杉 8M", TEAL)
        button(row, "清空文字", self.clear).pack(side="right")
        self.manager = None
        self.manage_button = button(row, "本次词库", self.manage)
        self.manage_button.pack(side="right", padx=8)
        self.auto = tk.BooleanVar(root, value=engine.session.auto)
        tk.Checkbutton(
            row,
            variable=self.auto,
            command=self.toggle,
            text="自动记词",
            bg=BG,
            activebackground=BG,
            fg=TEAL,
            font=(FONT, -15),
        ).pack(side="right")
        row = bar(pad=(16, 6))
        label(row, "上文与结果    点击定位或选中文字，再到下方输入拼音")
        self.output = tk.Entry(
            root, textvariable=self.text, relief="flat", font=(FONT, -20), fg=INK
        )
        self.output.configure(exportselection=False)
        self.output.pack(fill="x", ipady=9)
        for event in ("<ButtonRelease-1>", "<KeyRelease>", "<FocusOut>"):
            self.output.bind(event, self.locate)
        row = bar(pad=(16, 8))
        label(row, "拼音   ", INK, 16)
        self.entry = tk.Entry(
            row,
            textvariable=self.raw,
            width=24,
            relief="flat",
            font=("Consolas", -20),
            fg=TEAL,
        )
        self.entry.pack(side="left", ipady=5)
        raw_entry(self.entry)
        self.info = label(row, "")
        button(row, "逐字选 F2", self.compose).pack(side="right", padx=(6, 0))
        button(row, "〉", lambda: self.turn(1)).pack(side="right")
        button(row, "〈", lambda: self.turn(-1)).pack(side="right", padx=4)
        row = bar()
        self.slots = []
        for i in range(6):
            row.columnconfigure(i, weight=1, uniform="candidate")
            b = button(row, "", lambda i=i: self.pick(i), not i)
            b.grid(row=0, column=i, sticky="ew", padx=(0, 4))
            self.slots.append(b)
        self.follow = button(bar(pad=(10, 12)), "", self.tab)
        self.follow.pack(fill="x")
        row = bar()
        label(row, "空格选词     1–6 直选     ← → 翻页     Tab 逐段接受     Esc 取消")
        self.head_button = button(row, "筛首字 F4", self.heads)
        self.head_button.pack(side="right")
        self.technical = tk.BooleanVar(root, value=engine.technical)
        self.tech_button = tk.Checkbutton(
            row,
            text="技术词优先",
            variable=self.technical,
            command=self.toggle_technical,
            bg=BG,
            activebackground=BG,
            fg=TEAL,
            font=(FONT, -15),
        )
        self.tech_button.pack(side="right", padx=8)
        self.original = None
        self.tip = label(
            bar(pad=(10, 0)),
            "选中姓名后点「本次词库」可指定读音。开启自动记词后，重复逐字输入可记住姓名。",
            TEAL,
        )
        label(
            bar(pad=(6, 0)),
            "请切到英文状态试打。记忆只在此窗口内有效，关闭即清空。不会修改系统输入法。",
        )
        self.raw.trace_add("write", self.changed)
        self.text.trace_add("write", self.edited)
        for key, fn in [
            ("space", lambda: self.pick(0)),
            ("Tab", self.tab),
            ("Left", lambda: self.turn(-1)),
            ("Right", lambda: self.turn(1)),
            ("Escape", self.cancel),
            ("F2", self.compose),
            ("F4", self.heads),
        ]:
            self.entry.bind("<" + key + ">", lambda e, fn=fn: (fn(), "break")[1])
        for i in range(6):
            self.entry.bind(str(i + 1), lambda e, i=i: (self.pick(i), "break")[1])
        self.entry.bind("<BackSpace>", self.back)
        self.clear()

    def heads(self):
        from lab.solo_compose import Compose

        if self.original is not None:
            self.restore()
        elif any(len(w) > 1 for w in self.words):
            return Compose(self, heads=True)

    def narrow(self, ch):
        self.stop()
        self.original = (self.words, self.page)
        self.words = [w for w in self.words if len(w) > 1 and w.startswith(ch)]
        self.page = 0
        self.tail = []
        self.draw()

    def restore(self):
        self.words, self.page = self.original
        self.original = None
        self.draw()
        self.entry.focus_set()

    def compose(self):
        from lab.solo_compose import Compose

        self.engine.session.break_chain()
        self.stop()
        return Compose(self)

    def manage(self):
        if self.manager and self.manager.winfo_exists():
            self.manager.lift()
            return
        self.locate()
        a, b = self.span
        name = self.text.get()[a:b]
        self.engine.session.break_chain()
        self.manager = TermDialog(self, name if 2 <= len(name) <= 8 else "")

    def toggle_technical(self):
        self.engine.technical = self.technical.get()
        self.changed()
        self.tip.configure(
            text="技术词优先已开启。试试上文「这个项目需要安装」，再输入 yl。"
            if self.engine.technical
            else "技术词优先已关闭，已恢复普通排序。"
        )
        self.entry.focus_set()

    def toggle(self):
        self.engine.session.enable(self.auto.get())
        self.tip.configure(
            text="在「姓名：」后逐字选两遍，仅在姓名类标签后优先。F2 可手动记到整个试打窗口。"
            if self.auto.get()
            else "已停止自动记词。已记词仍可用，点「本次词库」可删除。"
        )

    def refresh_terms(self):
        session = self.engine.session
        session.prune()
        self.manage_button.configure(text=f"本次词库 · {len(session.entries)}")

    def edited(self, *args):
        if not self.busy:
            self.engine.session.break_chain()
            self.span = None
            self.changed()

    def locate(self, event=None):
        self.engine.session.break_chain()
        text = self.text.get()

        def offset(which):
            i = self.output.index(which)
            if self.output.index("end") == len(text):
                return i
            # Tk 8.6 on Windows counts UTF-16 units for supplementary characters.
            return len(text.encode("utf-16-le")[: 2 * i].decode("utf-16-le", "ignore"))

        if self.output.selection_present():
            self.span = (offset("sel.first"), offset("sel.last"))
        else:
            pos = offset("insert")
            self.span = (pos, pos)
        self.changed()

    def context(self):
        text = self.text.get()
        a, b = self.span or (len(text), len(text))
        return text[:a], text[b:]

    def back(self, event):
        if not self.raw.get():
            self.engine.session.break_chain()
            left, right = self.context()
            if not self.span or self.span[0] == self.span[1]:
                left = left[:-1]
            self.tail = []
            self.replace(left, right)
            return "break"

    def stop(self):
        if self.job is not None:
            self.root.after_cancel(self.job)
            self.job = None

    def clear(self):
        self.text.set("")
        self.cancel()

    def cancel(self):
        if self.original is not None:
            self.restore()
            return
        self.engine.session.break_chain()
        self.raw.set("")
        self.entry.focus_set()

    def changed(self, *args):
        if self.busy:
            return
        self.stop()
        self.original = None
        self.words = []
        self.tail = []
        self.page = 0
        key = self.raw.get().lower()
        self.refresh_terms()
        self.info.configure(text="    试试 wojt、nihao 或 xiexie")
        if key:
            start = perf_counter()
            try:
                if len(key) > 48:
                    raise ValueError
                left, right = self.context()
                self.words, _ = self.engine.lookup(
                    key, left[-64:], right[:12], all_pages=True
                )
                self.elapsed = (perf_counter() - start) * 1000
                if not self.words:
                    self.info.configure(text="    暂无候选")
            except ValueError:
                self.info.configure(text="    请使用英文拼音，最长 48 位")
            if self.words and not right:
                self.job = self.root.after(125, self.suggest)
        self.draw()

    def suggest(self):
        self.job = None
        self.tail = list(self.engine.complete(self.context()[0][-64:], self.words[0]))[
            1:
        ]
        self.draw()

    def draw(self):
        self.head_button.configure(
            text="恢复全部 F4" if self.original else "筛首字 F4",
            state="normal" if any(len(w) > 1 for w in self.words) else "disabled",
        )
        if self.words:
            self.info.configure(
                text=f"    第 {self.page + 1}/{(len(self.words) + 5) // 6} 页   ·   {len(self.words)} 个候选   ·   {self.elapsed:.1f} ms"
            )
        for i, b in enumerate(self.slots):
            pos = 6 * self.page + i
            word = self.words[pos] if pos < len(self.words) else ""
            b.configure(
                text=f"{i + 1}  {word}" if word else " ",
                state="normal" if word else "disabled",
            )
        parts = self.words[:1] + self.tail
        if self.page:
            parts = []
        self.follow.configure(
            text="Tab      " + "    ｜    ".join(parts) if parts else "暂无补全",
            state="normal" if parts else "disabled",
        )

    def turn(self, delta):
        if 0 <= (self.page + delta) * 6 < len(self.words):
            self.page += delta
            self.draw()
        self.entry.focus_set()

    def insert(self, word):
        left, right = self.context()
        self.replace(left + word, right)

    def replace(self, left, right):
        self.busy = True
        self.text.set(left + right)
        self.span = (len(left), len(left))
        self.output.selection_clear()
        self.output.icursor(self.output.tk.call("string", "length", left))
        self.raw.set("")
        self.busy = False
        self.original = None
        self.words = []
        self.page = 0
        self.output.xview("insert")
        self.info.configure(text="    可继续输入")
        self.draw()
        self.entry.focus_set()

    def pick(self, i):
        pos = self.page * 6 + i
        if pos >= len(self.words):
            return
        self.stop()
        word = self.words[pos]
        session = self.engine.session
        left, right = self.context()
        if self.span and self.span[0] != self.span[1]:
            session.break_chain()
        old = set(session.entries)
        rank = self.original[0].index(word) if self.original else pos
        session.choose(word, self.raw.get(), rank, left, right)
        learned = [v for k, v in session.entries.items() if k not in old]
        if learned:
            item = learned[-1]
            self.tip.configure(
                text=f"{'仅姓名栏记住' if item.field_only else '已记住'}  {item.word}   ·   {' '.join(item.sounds)}     可在「本次词库」删除"
            )
        self.refresh_terms()
        if right:
            self.tail = []
        elif pos or not self.tail:
            self.tail = list(self.engine.complete(left[-64:], word))[1:]
        self.insert(word)

    def tab(self):
        if self.words:
            self.pick(0)
        elif self.tail:
            self.engine.session.break_chain()
            self.insert(self.tail.pop(0))


class TermDialog(tk.Toplevel):
    def __init__(self, app, selected):
        super().__init__(app.root)
        self.app = app
        self.session = app.engine.session
        self.title("Echo · 本次词库")
        self.transient(app.root)
        self.configure(bg=BG, padx=20, pady=16)
        self.protocol("WM_DELETE_WINDOW", self.finish)
        self.bind("<Escape>", lambda e: self.finish())

        def caption(text):
            tk.Label(self, text=text, font=(FONT, -15), fg=INK, bg=BG).pack(
                anchor="w", pady=5
            )

        caption("姓名或词语　·　2 至 8 个字")
        self.name = tk.StringVar(self, value=selected)
        self.word = tk.Entry(
            self, textvariable=self.name, font=(FONT, -18), width=42, relief="flat"
        )
        self.word.pack(fill="x", ipady=5)
        caption("全拼　·　例如 gu xing lan，多音字请确认读音")
        row = tk.Frame(self, bg=BG)
        row.pack(fill="x")
        self.py = tk.Entry(row, font=("Consolas", -17), relief="flat")
        self.py.pack(side="left", fill="x", expand=True, ipady=5)
        raw_entry(self.py)

        def action(parent, text, fn):
            return tk.Button(
                parent,
                text=text,
                command=fn,
                bg=TEAL,
                fg="white",
                font=(FONT, -14),
                relief="flat",
                padx=12,
                pady=4,
            )

        action(row, "记住", self.add).pack(side="right", padx=(8, 0))
        self.py.bind("<Return>", lambda e: self.add())
        self.note = tk.Label(self, text="", fg=TEAL, font=(FONT, -14), bg=BG)
        self.note.pack(anchor="w", pady=6)
        self.rows = tk.Listbox(
            self,
            font=(FONT, -16),
            height=8,
            exportselection=False,
            relief="flat",
            selectbackground=TEAL,
        )
        self.rows.pack(fill="both", expand=True)
        caption("自动记词两小时未使用会过期。关闭试打窗口清空全部。")
        row = tk.Frame(self, bg=BG)
        row.pack(fill="x")
        action(row, "删除所选", self.drop).pack(side="left")
        action(row, "忘记全部", self.reset).pack(side="left", padx=8)
        action(row, "返回试打", self.finish).pack(side="right")
        self.name.trace_add("write", self.fill)
        self.refresh()
        self.fill()
        self.grab_set()
        (self.py if selected else self.word).focus_set()

    def fill(self, *args):
        name = self.name.get().strip()
        self.py.delete(0, "end")
        self.note.configure(text="仅本次有效，不写入正式词库。", fg=TEAL)
        if not 2 <= len(name) <= 8:
            return
        options = [self.session.readings.get(ch, ()) for ch in name]
        if not all(options):
            self.note.configure(text="字音表未收录此词中的部分字。", fg="#a04421")
        elif all(len(v) == 1 for v in options):
            self.py.insert(0, " ".join(v[0] for v in options))
        else:
            self.note.configure(
                text="可选读音　" + "  ".join("/".join(v) for v in options),
                wraplength=470,
            )

    def refresh(self):
        self.app.refresh_terms()
        self.items = list(reversed(self.session.entries.values()))
        self.rows.delete(0, "end")
        for v in self.items:
            self.rows.insert(
                "end",
                f"  {v.word}     {' '.join(v.sounds)}     ·   {('仅姓名栏' if v.field_only else v.source)}",
            )

    def add(self):
        try:
            self.session.add(self.name.get().strip(), self.py.get())
        except ValueError as error:
            self.note.configure(text=str(error), fg="#a04421")
            return
        self.refresh()
        self.note.configure(text="已记住，可返回试打全拼、简拼或混拼。", fg=TEAL)

    def drop(self):
        if not self.rows.curselection():
            self.note.configure(text="请先选中要删除的词。")
            return
        self.session.forget(self.items[self.rows.curselection()[0]].key)
        self.refresh()
        self.note.configure(text="已删除此词及对应简拼、混拼。", fg=TEAL)

    def reset(self):
        from tkinter import messagebox

        if messagebox.askyesno(
            "忘记全部", "清除这个窗口记下的所有词和待确认记录？", parent=self
        ):
            self.session.forget()
            self.refresh()
            self.note.configure(text="已清除本次记忆。", fg=TEAL)

    def finish(self):
        self.destroy()
        self.app.tip.configure(text="本次词库已更新。可继续输入全拼、简拼或混拼。")
        self.app.changed()
        self.app.entry.focus_set()


def run(factory):
    engine = factory()
    try:
        root = tk.Tk()
        Preview(root, engine)
        root.mainloop()
    finally:
        engine.close()
