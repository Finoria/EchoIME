"""Full pinyin to a one-off term, with explicit confirmation before learning."""

import re
import tkinter as tk

from mini import raw_entry

TEAL = "#00695e"
BG = "#f0f5f7"
FONT = "Microsoft YaHei UI"


def split_options(raw, syllables):
    key = raw.strip().lower().replace("ü", "v").replace(" ", "'")
    if len(key) > 48 or not re.fullmatch("[a-z]+(?:'[a-z]+)*", key):
        return ()
    best = {0: ((),)}
    for end in range(1, len(key) + 1):
        if key[end - 1] == "'":
            if end - 1 in best:
                best[end] = best[end - 1]
            continue
        choices = [
            path + (key[i:end],)
            for i in range(max(0, end - 6), end)
            if i in best and key[i:end] in syllables
            for path in best[i]
            if len(path) < 8
        ]
        if choices:
            best[end] = tuple(
                sorted(
                    choices,
                    key=lambda parts: (len(parts), tuple(-len(p) for p in parts)),
                )[:8]
            )
    return best.get(len(key), ())


def split_full(raw, syllables):
    options = split_options(raw, syllables)
    return options[0] if options else ()


class Compose(tk.Toplevel):
    def __init__(self, app, *, heads=False):
        self.heads = heads
        super().__init__(app.root)
        self.app = app
        self.engine = app.engine
        self.title("Echo · 按首字筛选" if heads else "Echo · 逐字选")
        self.transient(app.root)
        self.configure(bg=BG, padx=18, pady=15)
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        self.bind("<Escape>", lambda e: self.cancel())
        self.bind("<Prior>", lambda e: self.turn(-1))
        self.bind("<Next>", lambda e: self.turn(1))
        self.bind("<MouseWheel>", lambda e: self.turn(-1 if e.delta > 0 else 1))

        def row():
            bar = tk.Frame(self, bg=BG)
            bar.pack(fill="x", pady=4)
            return bar

        def button(parent, txt, fn, primary=False):
            return tk.Button(
                parent,
                text=txt,
                command=fn,
                bg=TEAL if primary else "white",
                fg="white" if primary else TEAL,
                font=(FONT, -15),
                relief="flat",
                padx=10,
                pady=5,
            )

        tk.Label(
            row(),
            text="点选首字筛选候选，也可输入首字拼音缩小范围。不会直接上屏。"
            if heads
            else "全拼有多种分法时按 F3 切换，也可用空格指定，如 xi an。",
            font=(FONT, -15),
            bg=BG,
        ).pack(side="left")
        bar = row()
        self.key = tk.StringVar(self, value="" if heads else app.raw.get())
        self.input = tk.Entry(
            bar, textvariable=self.key, font=("Consolas", -18), relief="flat"
        )
        self.input.pack(side="left", fill="x", expand=True, ipady=5)
        raw_entry(self.input)
        self.input.bind("<Return>", self.enter)
        if not heads:
            self.input.bind(
                "<Control-Return>", lambda e: (self.commit(True), "break")[1]
            )
            self.input.bind("<Control-BackSpace>", lambda e: (self.undo(), "break")[1])
        for i, digit in enumerate("1234567890"):
            self.input.bind(
                digit, lambda e, i=i: (self.pick(10 * self.active + i), "break")[1]
            )
        self.input.bind("<Up>", lambda e: (self.move(-1), "break")[1])
        self.input.bind("<Down>", lambda e: (self.move(1), "break")[1])
        if not heads:
            button(bar, "重新分音", self.start).pack(side="right", padx=(8, 0))
        self.alternate = button(bar, "换分音 F3", self.cycle)
        if not heads:
            self.alternate.pack(side="right", padx=(6, 0))
            self.input.bind("<F3>", self.cycle)
        self.prompt = tk.Label(
            row(), text="", font=(FONT, -17), fg=TEAL, bg=BG, wraplength=510
        )
        self.prompt.pack(side="left")
        bar = row()
        self.slots = []
        for i, digit in enumerate("1234567890"):
            tk.Label(bar, text=digit, font=("Consolas", -14), bg=BG, fg=TEAL).grid(
                row=0, column=i
            )
        for i in range(40):
            b = tk.Button(
                bar,
                width=3,
                font=(FONT, -20),
                bg="white",
                relief="flat",
                command=lambda i=i: self.pick(i),
            )
            b.grid(row=1 + i // 10, column=i % 10, padx=2, pady=2)
            self.slots.append(b)
        bar = row()
        self.prev = button(bar, "上一页", lambda: self.turn(-1))
        self.prev.pack(side="left")
        self.next = button(bar, "下一页", lambda: self.turn(1))
        self.next.pack(side="left", padx=5)
        self.back = button(bar, "重选上一字", self.undo)
        self.back.pack(side="right")
        bar = row()
        button(bar, "取消", self.cancel).pack(side="left")
        self.save = button(bar, "上屏并记住", lambda: self.commit(True), True)
        if not heads:
            self.save.pack(side="right")
        self.once = button(bar, "仅上屏", lambda: self.commit(False))
        if heads:
            self.back.pack_forget()
        else:
            self.once.pack(side="right", padx=8)
        tk.Label(
            row(),
            text="↑ ↓ 换行　数字选字　滚轮翻页　Esc 取消"
            if heads
            else "↑ ↓ 换行　数字选字　Ctrl+退格 重选　回车上屏　Ctrl+回车并记住",
            bg=BG,
            fg=TEAL,
            font=(FONT, -14),
        ).pack(side="left")
        self.updating = False
        if heads:
            chars = list(dict.fromkeys(w[0] for w in app.words if len(w) > 1))
            scores = self.engine.model.score(app.context()[0][-64:], chars)
            self.all_heads = sorted(chars, key=scores.get, reverse=True)
            self.key.trace_add("write", self.filter_heads)
            self.filter_heads()
        else:
            self.key.trace_add("write", self.invalidate)
            self.start()
        self.grab_set()
        self.input.focus_set()

    def filter_heads(self, *args):
        key = self.key.get().strip().lower().replace("ü", "v")
        readings = self.engine.lex.decoder.readings
        self.options = [
            ch
            for ch in self.all_heads
            if not key or any(sy.startswith(key) for sy in readings.get(ch, ()))
        ]
        self.msg = (
            f"选首字　·　{len(self.options)} 个"
            if self.options
            else "没有匹配的首字，可退格修改"
        )
        self.page = self.active = 0
        self.turn(0)

    def enter(self, event=None):
        if self.heads:
            self.pick(10 * self.active)
            return "break"
        if self.parts and len(self.chosen) == len(self.parts):
            self.commit(False)
        elif not self.parts:
            self.start()
        else:
            self.pick(10 * self.active)
        return "break"

    def move(self, delta):
        if 0 <= self.active + delta < 4 and self.page * 40 + (
            self.active + delta
        ) * 10 < len(self.options):
            self.active += delta
            self.turn(0)

    def invalidate(self, *args):
        if self.updating:
            return
        self.variants = ()
        self.parts = ()
        self.chosen = ""
        self.draw()

    def start(self):
        self.variants = split_options(self.key.get(), self.engine.homophones)
        self.index = 0
        self.apply_split()

    def cycle(self, event=None):
        if len(self.variants) > 1:
            self.index = (self.index + 1) % len(self.variants)
            self.apply_split()
        return "break"

    def apply_split(self):
        parts = self.variants[self.index] if self.variants else ()
        prefix = ""
        for i, ch in enumerate(getattr(self, "chosen", "")):
            if i >= len(parts) or self.parts[i] != parts[i]:
                break
            prefix += ch
        if parts:
            self.updating = True
            try:
                self.key.set(" ".join(parts))
            finally:
                self.updating = False
        self.chosen = prefix
        self.parts = parts
        self.draw()

    def draw(self):
        multi = len(self.variants) > 1
        self.alternate.configure(
            text=f"换分音 F3  {self.index + 1}/{len(self.variants)}"
            if multi
            else "换分音 F3",
            state="normal" if multi else "disabled",
        )
        self.page = 0
        self.active = 0
        self.options = []
        if not self.parts:
            msg = "请填写 1–8 个音节的全拼，按回车分音。"
        elif len(self.chosen) == len(self.parts):
            msg = "已选好　" + self.chosen
        else:
            sy = self.parts[len(self.chosen)]
            ctx = (self.app.context()[0] + self.chosen)[-64:]
            words, _ = self.engine.lookup(sy, ctx, all_pages=True)
            valid = set(self.engine.homophones[sy])
            self.options = [w for w in words if w in valid]
            msg = f"{self.chosen}　选第 {len(self.chosen) + 1} 字　{sy}"
        self.msg = msg
        self.turn(0)
        ready = self.parts and len(self.chosen) == len(self.parts)
        self.once.configure(state="normal" if ready else "disabled")
        self.save.configure(
            state="normal" if ready and len(self.parts) > 1 else "disabled"
        )
        self.back.configure(state="normal" if self.chosen else "disabled")

    def turn(self, delta):
        if 0 <= (self.page + delta) * 40 < len(self.options):
            self.page += delta
            if delta:
                self.active = 0
        pages = (len(self.options) + 39) // 40
        self.prompt.configure(
            text=self.msg + (f"　·　{self.page + 1}/{pages} 页" if pages else "")
        )
        self.prev.configure(state="normal" if self.page else "disabled")
        self.next.configure(state="normal" if self.page + 1 < pages else "disabled")
        for i, b in enumerate(self.slots):
            j = self.page * 40 + i
            b.configure(
                text=self.options[j] if j < len(self.options) else "",
                bg="#cef0e4"
                if i // 10 == self.active and j < len(self.options)
                else "white",
                state="normal" if j < len(self.options) else "disabled",
            )

    def pick(self, i):
        j = self.page * 40 + i
        if j < len(self.options):
            if self.heads:
                self.app.narrow(self.options[j])
                self.cancel()
                return
            self.chosen += self.options[j]
            self.draw()

    def undo(self):
        self.chosen = self.chosen[:-1]
        self.draw()

    def cancel(self):
        self.destroy()
        self.app.entry.focus_set()

    def commit(self, remember):
        if not self.parts or len(self.chosen) != len(self.parts):
            return
        if remember:
            try:
                self.engine.session.add(self.chosen, " ".join(self.parts))
            except ValueError as error:
                self.prompt.configure(text=str(error))
                return
            self.app.tip.configure(
                text=f"已记住 {self.chosen}　·　{' '.join(self.parts)}　可在「本次词库」删除"
            )
            self.app.refresh_terms()
        self.app.tail = []
        self.app.insert(self.chosen)
        self.cancel()
