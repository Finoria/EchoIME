"""In-memory, author-scored reviews of dialogue. No service or model required."""

import tkinter as tk
from dataclasses import dataclass
from random import SystemRandom
from tkinter import ttk

BASE = "普通续写"
USE = ("直接用", "改改再用", "不用")
# Recorded synthetic Qwen 3.5 9B replies, in lab/对白模拟对照.md.
# Scene captions are shortened. These are development samples, not new generations.
PLAYBACK = (
    (
        "门外有人敲了三下，同伴正要开门。",
        "等一下",
        "等一下，别开，先确认身份。",
        "等一下，你瞧门外敲了三下，咱别急着开。",
    ),
    (
        "末班车与零钱",
        "你",
        "你快上车，别耽误时间。",
        "你瞧咱俩这零钱，末班车快开了哎。",
    ),
    (
        "暴雨冲垮了桥。",
        "看来",
        "看来先找木桩搭路。",
        "看来咱俩得趟水，你瞧这浪头多急！",
    ),
    ("同伴误删了报告。", "我们", "我们重做，别停。", "我们别急，你瞧，哎，咱俩重弄？"),
)
SAMPLE_NAMES = ("阿澈", "南枝")


@dataclass(frozen=True)
class Card:
    scene: str
    opening: str
    text: str
    sources: tuple[str, ...]


@dataclass(frozen=True)
class Vote:
    guess: str | None
    use: str


def group_cards(scene, opening, rows):
    """Keep one vote per distinct sentence. Empty predictions cannot be rated."""
    sources = {}
    for name, tail in rows:
        if tail.strip():
            sources.setdefault(opening + tail, []).append(name)
    return tuple(
        Card(scene, opening, text, tuple(names)) for text, names in sources.items()
    )


def playback():
    cards = [
        Card(scene, opening, text, (name,))
        for scene, opening, *lines in PLAYBACK
        for name, text in zip(SAMPLE_NAMES, lines, strict=True)
    ]
    SystemRandom().shuffle(cards)
    return tuple(cards)


def report(cards, votes):
    """The denominator includes 'unsure', but never tied or absent predictions."""
    details = []
    hits = total = baseline = shared = 0
    uses = {use: 0 for use in USE}
    for i, (card, vote) in enumerate(zip(cards, votes, strict=True), 1):
        uses[vote.use] += 1
        if len(card.sources) > 1:
            shared += 1
            label = "相同续句"
        else:
            name = card.sources[0]
            if name == BASE:
                baseline += 1
                label = "普通续写"
            else:
                total += 1
                hits += name == vote.guess
                label = "认出角色" if name == vote.guess else "未认出"
        source = "、".join(card.sources)
        pick = (
            f"你选了 {vote.guess or '分不清'}    /    "
            if len(card.sources) == 1
            else ""
        )
        details.append(
            f"{i:02}    {label}    ·    {vote.use}    /    {pick}来源 {source}\n{card.text}"
        )
    score = f"角色辨认    {hits} / {total}" if total else "没有可单独辨认的角色续句"
    counts = "      ".join(f"{use} {n} 句" for use, n in uses.items())
    note = (
        f"普通续写 {baseline} 句，同句多来源 {shared} 句。两类都只计采用意愿。"
        if baseline or shared
        else "「分不清」计入未认出。下面可以逐句核对你的选择。"
    )
    return score, counts, note, details


BG = "#f1f5f4"
PAPER = "#ffffff"
INK = "#162e35"
MUTED = "#4d676d"
GREEN = "#086e62"
PALE = "#daf0e9"
PURPLE = "#5848ab"
FONT = "Microsoft YaHei UI"


def text(parent, value, size=14, color=INK, *, bold=False, **kwargs):
    return tk.Label(
        parent,
        text=value,
        bg=parent["bg"],
        fg=color,
        bd=0,
        padx=0,
        pady=0,
        anchor="w",
        justify="left",
        font=(FONT, -size, "bold" if bold else "normal"),
        **kwargs,
    )


def button(parent, value, command, primary=False):
    return tk.Button(
        parent,
        text=value,
        command=command,
        bg=GREEN if primary else PAPER,
        fg=PAPER if primary else GREEN,
        activebackground=PALE,
        activeforeground=INK,
        disabledforeground="#9baeb0",
        font=(FONT, -15, "bold"),
        cursor="hand2",
        relief="flat",
        bd=0,
        padx=18,
        pady=8,
    )


class Review:
    def __init__(
        self, parent, cards, names, *, on_finish=None, missing=0, sample=False
    ):
        if not cards:
            raise ValueError("没有可供盲评的续句。")
        self.parent = parent
        self.cards = cards
        self.names = names
        self.on_finish = on_finish
        self.missing = missing
        self.votes = [(-1, -1)] * len(cards)
        self.index = 0
        self.finished = False
        self.sample = sample
        w = self.w = tk.Tk() if parent is None else tk.Toplevel(parent)
        w.title("Echo · 角色盲评")
        w.configure(bg=BG, padx=28, pady=20)
        w.geometry("820x644")
        w.minsize(740, 592)
        if parent:
            w.transient(parent)
            w.grab_set()
        w.protocol("WM_DELETE_WINDOW", self.close)
        w.bind("<Escape>", lambda _: self.close())
        w.bind("<Return>", lambda _: self.advance() if not self.finished else None)
        header = tk.Frame(w, bg=BG)
        header.pack(fill="x")
        text(header, "ECHO    /    角色盲评", 15, GREEN, bold=True).pack(side="left")
        self.progress = text(header, "", 14, GREEN, bold=True)
        self.progress.pack(side="right")
        self.track = tk.Frame(w, bg="#d5e3e0", height=5)
        self.track.pack(fill="x", pady=(10, 15))
        self.bar = tk.Frame(self.track, bg=GREEN)
        foot = tk.Frame(w, bg=BG)
        foot.pack(side="bottom", fill="x", pady=(14, 0))
        self.prev = button(foot, "上一句", self.previous)
        self.prev.pack(side="left")
        self.next = button(foot, "下一句   →", self.advance, True)
        self.next.pack(side="right")
        self.notice = text(foot, "仅本窗口显示评分，关闭即清空。", 13, MUTED)
        self.notice.pack(side="left", padx=14)
        self.page = tk.Frame(w, bg=BG)
        self.page.pack(fill="both", expand=True)
        self.show()

    def clear(self):
        for item in self.page.winfo_children():
            item.destroy()

    def options(self, prompt, values, selected):
        text(self.page, prompt, 16, bold=True).pack(fill="x", pady=(14, 7))
        row = tk.Frame(self.page, bg=BG)
        row.pack(fill="x")
        var = tk.IntVar(self.w, selected)
        if len(values) > 4 or any(len(v) > 9 for v in values):
            picker = ttk.Combobox(
                row, values=values, state="readonly", font=(FONT, -15)
            )
            picker.pack(fill="x", ipady=4)
            if selected >= 0:
                picker.current(selected)
            else:
                picker.set("请选择说话人，或选「分不清」")
            picker.bind(
                "<<ComboboxSelected>>", lambda _: self.choose(var, picker.current())
            )
        else:
            for i, title in enumerate(values):
                row.columnconfigure(i, weight=1, uniform="choices")
                tk.Radiobutton(
                    row,
                    text=title,
                    variable=var,
                    value=i,
                    indicatoron=False,
                    command=self.update_buttons,
                    selectcolor=PALE,
                    bg=PAPER,
                    fg=INK,
                    activebackground="#ebf3f1",
                    activeforeground=GREEN,
                    relief="flat",
                    offrelief="flat",
                    bd=0,
                    cursor="hand2",
                    font=(FONT, -16),
                    pady=8,
                    highlightthickness=1,
                    highlightcolor=GREEN,
                    highlightbackground="#d5e3e0",
                ).grid(row=0, column=i, sticky="ew", padx=(0 if not i else 6, 0))
        return var

    def choose(self, var, value):
        var.set(value)
        self.update_buttons()

    def update_buttons(self):
        ready = self.guess.get() >= 0 and self.use.get() >= 0
        last = self.index == len(self.cards) - 1
        self.next.configure(
            text="揭晓全部" if last else "下一句   →",
            state="normal" if ready else "disabled",
            bg=GREEN if ready else "#dfe9e6",
            disabledforeground=MUTED,
        )

    def show(self):
        self.clear()
        card = self.cards[self.index]
        n = len(self.cards)
        self.progress.configure(text=f"第 {self.index + 1} / {n} 句")
        self.bar.place(x=0, y=0, relwidth=self.index / n, relheight=1)
        self.prev.configure(state="normal" if self.index else "disabled")
        self.next.configure(command=self.advance)
        shared = len(card.sources) > 1
        text(
            self.page, "这句会用吗？" if shared else "这句像谁说的？", 28, bold=True
        ).pack(anchor="w")
        intro = (
            "虚构示例    ·    本机 Qwen 3.5 9B 以往的试写    ·    不启动模型"
            if self.sample
            else "本轮匿名试写    ·    可多次选同一角色    ·    最后统一揭晓"
        )
        text(self.page, intro, 14, MUTED).pack(fill="x", pady=(5, 12))
        quote = tk.Frame(self.page, bg=PAPER, padx=20, pady=14)
        quote.pack(fill="x")
        scene = (card.scene or "未填场景") + "    ·    给定开头「" + card.opening + "」"
        if len(scene) <= 45:
            text(quote, scene, 15, MUTED, wraplength=620).pack(fill="x")
        else:
            self.scrolling_text(quote, scene, 2)
        text(
            quote,
            card.text,
            21 if len(card.text) <= 55 else 17,
            INK,
            bold=True,
            wraplength=620,
        ).pack(fill="x", pady=(8, 0))
        if self.sample:
            text(
                self.page,
                "原句参考    阿澈「停。先清点，再搬。」    南枝「咱们慢慢来嘛，你急什么呀？」",
                14,
                PURPLE,
            ).pack(fill="x", pady=(12, 0))
        guess, use = self.votes[self.index]
        labels = tuple(f"「{n}」" if n != BASE else BASE for n in self.names)
        if shared:
            text(
                self.page,
                "不同来源给出了相同续句，只评一次，跳过角色辨认。",
                15,
                PURPLE,
            ).pack(fill="x", pady=(14, 0))
            self.guess = tk.IntVar(self.w, len(self.names))
        else:
            self.guess = self.options("说话人", labels + ("分不清",), guess)
        self.use = self.options("放进这段对白，你会怎么用？", USE, use)
        self.update_buttons()

    def previous(self):
        if self.index and not self.finished:
            self.votes[self.index] = self.guess.get(), self.use.get()
            self.index -= 1
            self.show()

    def advance(self):
        if self.finished or self.guess.get() < 0 or self.use.get() < 0:
            return
        self.votes[self.index] = self.guess.get(), self.use.get()
        if self.index + 1 < len(self.cards):
            self.index += 1
            self.show()
            return
        if self.on_finish and not self.on_finish():
            self.close()
            return
        self.finished = True
        self.clear()
        self.progress.configure(text=f"已评 {len(self.cards)} 句")
        self.bar.place_configure(relwidth=1)
        self.prev.pack_forget()
        self.next.configure(text="完成", command=self.close)
        votes = [Vote((self.names + (None,))[g], USE[u]) for g, u in self.votes]
        score, counts, note, details = report(self.cards, votes)
        text(self.page, score, 26, bold=True).pack(fill="x")
        text(self.page, counts, 17, GREEN, bold=True).pack(fill="x", pady=(8, 5))
        if self.missing:
            note += f" 另有 {self.missing} 项没有续句，未计分。"
        text(self.page, note, 13, MUTED, wraplength=660).pack(fill="x", pady=(0, 12))
        self.scrolling_text(self.page, "\n\n".join(details), 12)
        self.notice.configure(text="关闭即清空。评分不会用于训练，也不会启用角色。")

    @staticmethod
    def scrolling_text(parent, value, height):
        frame = tk.Frame(parent, bg=PAPER)
        frame.pack(fill="both", expand=True)
        scroll = ttk.Scrollbar(frame)
        scroll.pack(side="right", fill="y")
        widget = tk.Text(
            frame,
            height=height,
            font=(FONT, -15),
            wrap="char",
            padx=10,
            pady=6,
            fg=INK,
            bg=PAPER,
            bd=0,
            highlightthickness=0,
            yscrollcommand=scroll.set,
        )
        scroll.configure(command=widget.yview)
        widget.pack(fill="both", expand=True)
        widget.insert("1.0", value)
        widget.configure(state="disabled")

    def close(self):
        self.w.destroy()
        self.votes.clear()
        self.cards = ()
        self.names = ()
        self.guess = self.use = None
        self.on_finish = None
        if self.parent and self.parent.winfo_exists():
            self.parent.grab_set()


def demo(parent=None):
    return Review(parent, playback(), SAMPLE_NAMES, sample=True)


if __name__ == "__main__":
    demo().w.mainloop()
