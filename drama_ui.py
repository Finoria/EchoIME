"""Review speakers and compare new scenes before activating a session."""

import tkinter as tk
from dataclasses import replace
from pathlib import Path
from random import SystemRandom
from threading import Event
from tkinter import filedialog, messagebox, simpledialog, ttk

import actor_review
import drama
from cassotis import Dictionary, Model
from center import BLUE, MUTED, WHITE, action, band, box, combo, fieldbox, grid, txt
from completion import segment
from extract import read_file
from layers import Layers


def compare(actors, scene, opening, stop):
    if stop.is_set():
        return []
    model = Model()
    try:
        lex = Dictionary()
        try:
            if stop.is_set():
                return []
            suffix, logs = model.predict(scene, opening)
            parts = segment(opening, suffix, logs, lex.strengths(suffix))
            out = [(actor_review.BASE, "".join(parts[1:]))]
        finally:
            lex.close()
    finally:
        model.close()
    for name, actor in actors.items():
        if stop.is_set():
            break
        out.append((name, actor.complete(scene, opening, timeout=60)))
    return out


class Workshop:
    def __init__(self, app):
        self.a = app
        self.route = app.route
        self.project = app.route.project
        self.rows = []
        self.parsed_source = ""
        self.actors = {}
        self.stop = Event()
        self.busy = False
        self.job = None
        self.checked = None
        self.original = {}
        self.hidden = []
        self.last = ""
        self.previous = None
        w = self.w = tk.Toplevel(app.r, bg=WHITE, padx=20, pady=15)
        w.title("Echo · 对白模拟")
        w.transient(app.r)
        w.geometry("890x650")
        w.minsize(790, 585)
        title = band(w, (0, 7))
        txt(title, "对白模拟   /   " + self.project[:20], 20, BLUE, True).pack(
            side="left"
        )
        action(title, "停用并清除本次角色", self.disable, danger=True).pack(
            side="right"
        )
        txt(
            w,
            "本地 Qwen 3.5 9B · 仅本次运行。分析会将你确认的台词发送给本机 Ollama。Echo 不写入词库或风格包。",
            13,
            MUTED,
        ).pack(anchor="w")
        bottom = box(w)
        bottom.pack(side="bottom", fill="x", pady=(10, 0))
        action(bottom, "关闭", self.close).pack(side="right")
        self.note = txt(bottom, "", 13, BLUE, wraplength=670)
        self.note.pack(side="left")
        tabs = self.tabs = ttk.Notebook(w)
        tabs.pack(fill="both", expand=True, pady=(10, 0))
        p, q, r = [box(tabs, WHITE, padx=12, pady=10) for _ in range(3)]
        for page, label in zip(
            (p, q, r), ("1   提供对白", "2   校对说话人", "3   对照试写"), strict=True
        ):
            tabs.add(page, text="   " + label + "   ")
        row = band(p, (0, 8))
        action(row, "载入虚构示例", self.demo).pack(side="left")
        action(row, "选择文档…", self.file).pack(side="left", padx=8)
        action(row, "离线盲评 8 句", lambda: actor_review.demo(w)).pack(side="left")
        action(row, "识别说话人 →", self.parse, True).pack(side="right")
        txt(
            p,
            "可粘贴「人名：台词」，每行一句。# 备注、& 动作和 % 独白会跳过。请勿粘贴敏感内容。",
            13,
            MUTED,
        ).pack(anchor="w", pady=(0, 8))
        self.source = tk.Text(
            p,
            font=("Microsoft YaHei UI", -15),
            height=10,
            wrap="word",
            padx=10,
            pady=10,
        )
        self.source.pack(fill="both", expand=True)
        row = band(q, (0, 8))
        action(row, "改归属 / 合并别名", self.assign).pack(side="left")
        action(row, "排除选中行", lambda: self.assign(True)).pack(side="left", padx=7)
        action(row, "只分析选中角色", lambda: self.analyze(True), True).pack(
            side="right"
        )
        action(row, "分析全部", self.analyze).pack(side="right", padx=6)
        self.counts = txt(q, "", 13, MUTED, wraplength=710)
        self.counts.pack(anchor="w", pady=(0, 6))
        self.tree = grid(q, [("说话人", 128), ("对白预览 · Ctrl / Shift 多选", 570)])
        self.tree.configure(selectmode="extended")
        self.tree.bind("<Double-1>", self.inspect)
        txt(
            q,
            "选一行即可分析该角色全部对白。双击查看全文。每人至少 3 句，最多取 24 句，每句前 90 字。",
            13,
            MUTED,
        ).pack(anchor="w", pady=(6, 0))
        row = band(r, (0, 6))
        self.edit_name = tk.StringVar(w)
        self.edit_combo = combo(row, self.edit_name, [], 14, self.switch)
        self.edit_combo.pack(side="left")
        action(row, "还原摘要", self.restore_summary).pack(side="right")
        self.observed = txt(row, "", 13, MUTED, wraplength=450)
        self.observed.pack(side="left", padx=10)
        txt(r, "AI 对说话方式的推测 · 可直接修改，不作为故事设定", 13, BLUE).pack(
            anchor="w"
        )
        self.summary = tk.Text(
            r, height=3, wrap="word", font=("Microsoft YaHei UI", -14)
        )
        self.summary.pack(fill="x", pady=5)
        self.scene = tk.StringVar(w)
        self.opening = tk.StringVar(w)
        for label, var, width in [
            ("新场景", self.scene, 54),
            ("台词开头", self.opening, 20),
        ]:
            row = band(r, 3)
            txt(row, label, 14, width=10).pack(side="left")
            if var == self.opening:
                action(row, "对照试写", self.compare, True).pack(side="right")
                action(row, "匿名试写", lambda: self.compare(True)).pack(
                    side="right", padx=6
                )
            fieldbox(row, var, width).pack(side="left", ipady=4)
        self.results = grid(
            r, [("说话人", 118), ("同一开头下的建议 · 不自动写入", 570)]
        )
        self.results.bind("<Double-1>", self.read_result)
        bar = band(r, (8, 0))
        # Reserve controls before allocating the scrollable result list.
        bar.pack_configure(side="bottom", before=self.results.master)
        txt(bar, "使用角色").pack(side="left")
        self.choice = tk.StringVar(w, value=drama.AUTO)
        self.selector = combo(bar, self.choice, [drama.AUTO], 17, lambda: None)
        self.selector.pack(side="left", padx=8)
        action(bar, "启用本次 Tab 续写", self.enable, True).pack(side="right")
        action(bar, "揭晓身份", self.reveal).pack(side="right", padx=6)
        action(bar, "逐句盲评", self.assess).pack(side="right")
        w.protocol("WM_DELETE_WINDOW", self.close)
        w.bind("<Escape>", lambda _: self.close())
        self.watches = [
            (var, var.trace_add("write", self.invalidate))
            for var in (app.ai, app.private, app.project, app.person)
        ]
        w.bind("<Destroy>", self.disposed, add="+")
        w.grab_set()
        self.say("从虚构示例开始，或选择自己的剧本。")
        old = getattr(app, "workshop", None)
        if old and old.project == self.project:
            self.rows = [(k, line) for k, a in old.actors.items() for line in a.lines]
            self.source.insert(
                "1.0", "\n".join(k + "：" + line for k, line in self.rows)
            )
            self.parsed_source = self.source.get("1.0", "end-1c")
            self.refresh()
            self.scene.set(old.scene)
            self.review(old.actors.copy())
            self.choice.set(old.choice)
            self.previous = old.previous
            if self.previous:
                action(title, "载入上一版", self.restore_previous).pack(
                    side="right", padx=6
                )
            self.say("正在使用本次角色。修改后请重新试写并确认启用。")

    def say(self, msg):
        self.note.config(text=msg)

    def disposed(self, event):
        if event.widget is self.w:
            self.stop.set()
            for var, ident in self.watches:
                var.trace_remove("write", ident)
            self.watches.clear()

    def invalidate(self, *_):
        # The worker only sees its captured Event, never Tk variables. A return
        # to the original settings must not revive already queued requests.
        self.stop.set()
        self.stop = Event()
        self.checked = None
        self.hidden = []
        self.results.delete(*self.results.get_children())
        self.say("设置或范围已变化，原试写已取消。请核对后重新试写。")

    def allowed(self, token=None):
        if self.a.private.get() or not self.a.ai.get():
            self.say("无痕或关闭本地 AI 时暂停分析和试写。仍可校对说话人、离线盲评。")
            return False
        if self.a.route is not self.route or (token is not None and token.is_set()):
            self.say("设置或记忆范围已变化，已取消本次请求。")
            return False
        return True

    def put(self, text):
        self.source.delete("1.0", "end")
        self.source.insert("1.0", text)
        self.rows = []
        self.refresh()

    def demo(self):
        if self.busy:
            return
        self.put(drama.DEMO)
        self.scene.set(drama.SCENE)
        self.opening.set("等一下")
        self.parse()

    def file(self):
        if self.busy:
            return
        path = filedialog.askopenfilename(
            parent=self.w, filetypes=[("剧本文档", "*.txt *.md *.markdown *.docx")]
        )
        if path:
            try:
                self.put(read_file(Path(path)))
                self.scene.set("")
                self.opening.set("")
                self.say("请确认文本后识别说话人。")
            except (OSError, ValueError, KeyError, RuntimeError):
                self.say("无法读取，请检查本地文件或改用粘贴。")

    def parse(self):
        if self.busy:
            return
        try:
            text = self.source.get("1.0", "end-1c")
            self.rows = drama.parse(text)
            self.parsed_source = text
        except ValueError as exc:
            return self.say(str(exc))
        self.refresh()
        self.tabs.select(1)
        self.say("请核对归属。选择所有同一别名的行，改成同一名字即可合并。")

    def refresh(self):
        self.actors = {}
        self.original = {}
        self.hidden = []
        self.edit_name.set("")
        self.edit_combo.configure(values=[])
        self.observed.config(text="")
        self.selector.configure(values=[drama.AUTO])
        self.choice.set(drama.AUTO)
        self.checked = None
        self.last = ""
        self.tree.delete(*self.tree.get_children())
        self.summary.delete("1.0", "end")
        self.results.delete(*self.results.get_children())
        for i, (name, line) in enumerate(self.rows):
            self.tree.insert(
                "", "end", iid=str(i), values=(name or "未归属", line[:90])
            )
        counts = drama.groups(self.rows)
        self.counts.config(
            text=f"未归属 {sum(not k for k, _ in self.rows)} 行    "
            + "   ".join(f"{k} {len(v)} 句" for k, v in list(counts.items())[:8])
        )

    def inspect(self, *_):
        if self.tree.selection():
            k, line = self.rows[int(self.tree.selection()[0])]
            messagebox.showinfo(k or "未归属", line[:600], parent=self.w)

    def assign(self, exclude=False):
        if self.busy:
            return
        ids = set(map(int, self.tree.selection()))
        if not ids:
            return self.say("请先选择行。")
        if exclude:
            self.rows = [v for i, v in enumerate(self.rows) if i not in ids]
        else:
            name = simpledialog.askstring(
                "校对说话人", "填写统一的角色名", parent=self.w
            )
            if not name:
                return
            name = name.strip()
            if (
                not name
                or name == drama.AUTO
                or len(name) > 20
                or not name.isprintable()
            ):
                return self.say("请使用 1 至 20 个可见字符。")
            for i in ids:
                self.rows[i] = (name, self.rows[i][1])
        self.refresh()

    def run(self, fn, done):
        if self.busy or not self.allowed():
            return
        token = self.stop
        self.busy = True
        self.say("本机 Qwen 3.5 9B 正在处理，首次加载可能需要数秒…")
        f = self.a.docs.pool.submit(fn)

        def poll():
            if not f.done():
                self.job = self.w.after(80, poll)
                return
            self.busy = False
            self.job = None
            if not self.allowed(token):
                return
            try:
                done(f.result())
            except (RuntimeError, OSError, ValueError) as exc:
                self.say(str(exc)[:100])

        poll()

    def source_changed(self):
        if self.source.get("1.0", "end-1c") != self.parsed_source:
            self.say("材料已变化，请回到第一步重新识别说话人。")
            return True
        return False

    def analyze(self, selected=False):
        if self.busy or not self.allowed() or self.source_changed():
            return
        data = {k: v for k, v in drama.groups(self.rows).items() if len(v) >= 3}
        if selected:
            names = {self.rows[int(i)][0] for i in self.tree.selection()}
            if not names or not names.issubset(data):
                return self.say("请选中有至少 3 句不同对白的角色，每个角色任选一行。")
            data = {k: v for k, v in data.items() if k in names}
        if drama.AUTO in data or actor_review.BASE in data:
            return self.say("请先用改归属功能更换与系统选项重名的角色。")
        if not 1 <= len(data) <= 6:
            return self.say("请保留 1 至 6 个角色，每人至少 3 句不同对白。")
        token = self.stop
        rows = tuple(self.rows)
        if not messagebox.askyesno(
            "本机分析",
            "仅在本机分析以下角色的对白？\n" + "、".join(data) + "\n不会写入词库。",
            parent=self.w,
            default="no",
        ):
            return
        if not self.allowed(token) or self.source_changed():
            return
        if tuple(self.rows) != rows:
            return self.say("对白归属已变化，请重新确认。")
        self.run(
            lambda: {
                k: drama.analyze(k, v) for k, v in data.items() if not token.is_set()
            },
            self.review,
        )

    def review(self, actors):
        if self.source_changed():
            return
        self.actors = actors
        self.original = {k: v.summary for k, v in actors.items()}
        self.hidden = []
        self.checked = None
        self.last = ""
        self.results.delete(*self.results.get_children())
        self.edit_combo.configure(values=list(actors))
        self.selector.configure(values=[drama.AUTO, *actors])
        self.choice.set(drama.AUTO)
        self.edit_name.set(next(iter(actors)))
        self.switch()
        self.tabs.select(2)
        self.say("逐个核对角色摘要，输入新场景和相同开头后点「对照试写」。")

    def sync(self):
        if self.last in self.actors:
            self.actors[self.last] = replace(
                self.actors[self.last],
                summary=self.summary.get("1.0", "end-1c").strip()[:240],
            )
        return (
            self.scene.get().strip(),
            self.opening.get().strip(),
            tuple((k, a.summary) for k, a in self.actors.items()),
        )

    def switch(self):
        self.sync()
        self.last = self.edit_name.get()
        self.summary.delete("1.0", "end")
        if self.last in self.actors:
            a = self.actors[self.last]
            self.summary.insert("1.0", a.summary)
            self.observed.config(text=a.observations())

    def restore_previous(self):
        if self.busy or not self.previous:
            return
        old = getattr(self.a, "workshop", None)
        if (
            not old
            or old.stop.is_set()
            or old.project != self.project
            or old.actors.keys() != self.actors.keys()
            or any(old.actors[k].lines != v.lines for k, v in self.actors.items())
        ):
            return self.say("对白来源或角色已变化，不能载入上一版。")
        scene, choice, summaries = self.previous
        self.review(
            {k: replace(v, summary=summaries[k]) for k, v in self.actors.items()}
        )
        self.scene.set(scene)
        self.choice.set(choice)
        self.say("已载入上次启用的摘要、场景和角色。重新试写并确认后生效。")

    def restore_summary(self):
        if self.busy or self.last not in self.original:
            return
        self.summary.delete("1.0", "end")
        self.summary.insert("1.0", self.original[self.last])
        self.sync()
        self.hidden = []
        self.checked = None
        self.results.delete(*self.results.get_children())
        self.say("已还原当前角色打开时的摘要。请重新试写。")

    def read_result(self, *_):
        if self.results.selection():
            row = self.results.selection()[0]
            messagebox.showinfo(
                self.results.set(row, "#1"), self.results.set(row, "#2"), parent=self.w
            )

    def blind_ready(self):
        if self.busy or self.source_changed():
            return False
        if not self.hidden:
            self.say("先点匿名试写，再逐句盲评或直接揭晓身份。")
            return False
        if self.sync() != self.checked:
            self.say("输入已变，请重新试写。")
            return False
        return True

    def assess(self):
        if not self.blind_ready():
            return None
        scene, opening, _ = self.checked
        cards = actor_review.group_cards(scene, opening, self.hidden)
        return actor_review.Review(
            self.w,
            cards,
            (actor_review.BASE, *self.actors),
            on_finish=self.reveal,
            missing=sum(not tail.strip() for _, tail in self.hidden),
        )

    def reveal(self):
        if not self.blind_ready():
            return False
        selection = self.results.selection()
        preferred = None
        for item, (name, tail) in zip(
            self.results.get_children(), self.hidden, strict=True
        ):
            self.results.set(item, "#1", name)
            if item in selection and tail.strip():
                preferred = name
        self.hidden = []
        self.say(
            ("所选建议来自「" + preferred + "」。" if preferred else "")
            + "已揭晓，未自动启用角色。"
        )
        return True

    def compare(self, blind=False):
        if self.busy or not self.allowed() or self.source_changed():
            return
        key = self.sync()
        scene, opening, stats = key
        if (
            not stats
            or not all(s for _, s in stats)
            or not 1 <= len(opening) <= 64
            or len(scene) > 280
            or drama.sensitive(scene + opening)
            or any(drama.sensitive(s) for _, s in stats)
        ):
            return self.say(
                "请确认角色摘要，填写 1 至 64 字开头与最多 280 字场景，并移除敏感信息。"
            )
        self.checked = None
        self.hidden = []
        self.results.delete(*self.results.get_children())
        actors = self.actors.copy()

        def done(rows):
            if self.source_changed() or self.sync() != key:
                return self.say("输入已变，请重新试写。")
            self.results.delete(*self.results.get_children())
            if blind:
                SystemRandom().shuffle(rows)
                self.hidden = list(rows)
            for i, (name, tail) in enumerate(rows):
                self.results.insert(
                    "",
                    "end",
                    values=(
                        f"建议 {i + 1}" if blind else name,
                        opening + tail if tail else "本次未给出建议",
                    ),
                )
            if not any(t.strip() for name, t in rows if name in actors):
                self.hidden = []
                return self.say("没有角色给出可用建议，请调整场景后重试。")
            self.checked = key
            if blind:
                return self.say(
                    "点「逐句盲评」分别判断角色和采用意愿，或选一句直接揭晓。评分只留在盲评窗口。"
                )
            self.say("核对台词，再选择要使用的角色。更改场景或分析后需重新试写。")

        token = self.stop
        self.run(lambda: compare(actors, scene, opening, token), done)

    def enable(self):
        if not self.allowed() or self.source_changed():
            return
        if self.hidden:
            return self.say("先揭晓身份，再选择要使用的角色。")
        if self.busy or not self.checked or self.sync() != self.checked:
            return self.say("请先完成当前内容的对照试写。")
        a = self.a
        if (
            a.route.project != self.project
            or a.route.space
            or a.private.get()
            or not a.ai.get()
            or not Layers.read(a.mem.db, self.project).style
        ):
            return self.say(
                "请回到对应项目，退出对象对话和无痕，开启 AI 与记忆组合中的角色风格。"
            )
        choice = self.choice.get()
        token, checked = self.stop, self.checked
        if not messagebox.askyesno(
            "仅本次运行",
            f"在「{self.project}」启用 {choice}？\n将把场景、角色摘要、当前行上文和首选词发给本机 Ollama。手选时此项目下其他软件的输入也可能触发，建议使用台词标签识别。\n原对白只留在本次 Echo 内存，退出服务后清除。",
            parent=self.w,
            default="no",
        ):
            return
        if not self.allowed(token) or self.source_changed():
            return
        if (
            self.checked is not checked
            or self.sync() != checked
            or self.choice.get() != choice
            or not Layers.read(a.mem.db, self.project).style
        ):
            return self.say("试写内容或角色设置已变化，请重新试写并确认。")
        a.set_workshop(
            drama.Session(
                self.project,
                self.actors,
                choice,
                self.scene.get().strip(),
                getattr(a, "workshop", None),
            )
        )
        a.message("已启用对白模拟 · " + choice)
        self.close()

    def disable(self):
        self.a.set_workshop(None)
        self.close()

    def close(self):
        self.stop.set()
        if self.job:
            self.w.after_cancel(self.job)
        self.w.destroy()
