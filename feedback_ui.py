"""Opt-in feedback UI. Only the local lab's most recent accepted span is eligible."""

import time
import tkinter as tk
from tkinter import messagebox, ttk

from extract import dialogue
from feedback import THRESHOLD, WINDOW, Observation, Profile, Signal


class EditPanel:
    def __init__(self, app, page, button, label, row, paper, muted):
        self.app = app
        self.data = app.mem.feedback
        self.enabled = tk.BooleanVar(value=False)
        self.draft = None
        self.draft_epoch = None
        self.timer = None
        self.hint = ""
        self.profile = Profile()
        self.quiet_turn = {}
        self.quiet = False
        self.shown = False
        self.last = None
        bar = row(page)

        def toggle(parent):
            return tk.Checkbutton(
                parent,
                text="学习改写与采纳",
                variable=self.enabled,
                bg=paper,
                font=("Microsoft YaHei UI", 10),
                fg="#096956",
            )

        toggle(bar).pack(side="left")
        button(bar, "确认修改", lambda: self.finish(True)).pack(side="left", padx=4)
        button(bar, "撤销反馈", self.undo).pack(side="left", padx=2)
        self.alt = button(bar, "", self.use_hint, True)
        self.badge = label(bar, "默认关闭 · 仅试打框", 9, muted)
        self.badge.pack(side="right")
        pane = tk.Frame(app.tabs, bg=paper, padx=18, pady=12)
        app.tabs.add(pane, text="修改反馈")
        top = row(pane)
        toggle(top).pack(side="left")
        self.count = label(top, "", 10, muted)
        self.count.pack(side="right")
        label(
            pane,
            "选词后在上方结果框改写，20 秒内点「确认修改」或输入下一组拼音。三次一致反馈才启用。",
            10,
            muted,
        ).pack(fill="x")
        label(
            pane,
            "记录本项目的角色、时间、行为和必要的短词对，不保存上文。保留 30 天，每项目至多 400 条。",
            10,
            muted,
        ).pack(fill="x")
        box = row(pane)
        box.pack_configure(fill="both", expand=True)
        cols = ["时间", "角色", "行为", "原词", "改为", "续写"]
        self.tree = ttk.Treeview(
            box, columns=cols, show="headings", selectmode="browse", height=9
        )
        for title, width in zip(cols, [115, 95, 86, 150, 150, 62]):
            self.tree.heading(title, text=title)
            self.tree.column(title, width=width, minwidth=45)
        scroll = ttk.Scrollbar(box, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.tree.pack(fill="both", expand=True)
        self.detail = label(pane, "选中一行查看影响。删除后重新计算偏好。", 10, muted)
        self.detail.pack(fill="x", pady=6)
        self.tree.bind("<<TreeviewSelect>>", self.describe)
        ops = row(pane)
        for text, fn in [
            ("试打「我认为」", self.example),
            ("撤销选中反馈", self.remove),
            ("清空本项目反馈", self.clear),
        ]:
            button(ops, text, fn).pack(side="left", padx=3)
        label(
            pane,
            "学习开关同时控制反馈的记录和使用。只想试改写时，试打页的普通选词学习可保持关闭。",
            9,
            muted,
        ).pack(fill="x")
        self.enabled.trace_add("write", self.toggled)

    def project(self):
        return self.app.project.get().strip()

    def scope(self):
        return self.project(), dialogue(self.app.before.get())[0]

    def example(self):
        self.app.tabs.select(0)
        self.app.example("", "worenwei", False)
        self.app.r.after_idle(self.app.box.focus_set)

    def toggled(self, *_):
        self.discard()
        self.profile = Profile()
        self.quiet_turn.clear()
        self.app.changed()
        self.app.message(
            "仅学习本窗口的短词纠正和行为计数，保留 30 天。可在「修改反馈」逐条删除。"
            if self.enabled.get()
            else "已停用修改反馈。已有记录保留，可在「修改反馈」清除。"
        )

    def discard(self):
        if self.timer is not None:
            self.app.r.after_cancel(self.timer)
            self.timer = None
        self.draft = None
        self.draft_epoch = None
        self.badge.config(
            text="等待选词" if self.enabled.get() else "默认关闭 · 仅试打框"
        )

    def edit(self):
        if not self.draft:
            return
        remaining = self.draft.span(self.app.before.get())
        if remaining is None:
            self.discard()
            return
        # An intermediate keystroke must not make a later deletion look immediate.
        if remaining == "":
            if self.draft.edit_time is None:
                self.draft.edit_time = time.monotonic()
        else:
            self.draft.edit_time = None
        self.badge.config(text="改好后确认，或继续输拼音")

    def commit(self, chunk, chosen, uid, source):
        a = self.app
        if not self.enabled.get() or a.demo:
            return
        if chosen:
            self.discard()
            if not source:
                return
            p, r = self.scope()
            self.draft_epoch = a.preview_epoch
            self.draft = Observation.begin(
                p,
                r,
                source[0],
                [chosen, *source[1]],
                a.before.get(),
                chunk,
                self.shown,
                time.monotonic(),
                uid,
            )
        elif self.draft:
            self.draft.accepted += chunk
            self.draft.when = time.monotonic()
            if self.timer is not None:
                a.r.after_cancel(self.timer)
        if self.draft:
            self.badge.config(text="可修改刚选的文字 · 20 秒")
            self.timer = a.r.after(int(WINDOW * 1000), self.timeout)

    def timeout(self):
        self.timer = None
        if self.draft and self.draft.span(self.app.before.get()) == self.draft.accepted:
            self.finish(stable=True)
        else:
            self.discard()

    def finish(self, explicit=False, stable=False):
        d = self.draft
        epoch = self.draft_epoch
        self.discard()
        if not d or not self.enabled.get():
            if explicit:
                self.app.message("请开启改写学习，选词后在 20 秒内修改并确认。")
            return
        result = self.app.before.get()
        now = d.when + WINDOW if stable else time.monotonic()
        signal, rollback = d.assess(result, now)
        if not signal and explicit:
            proposed, undo = d.assess(result, now, explicit=True)
            if proposed and messagebox.askyesno(
                "确认是同义措辞吗？",
                f"「{proposed.old}」→「{proposed.new}」\n只有表达方式不同、原意相近时才建议记录。",
            ):
                signal, rollback = proposed, undo
        if signal:
            if not self.save(d.project, d.role, signal, epoch):
                return
            if rollback and d.learned:
                self.app.mem.revoke(uid=d.learned)
                if self.app.last == d.learned:
                    self.app.last = None
        elif explicit:
            self.app.message("没有记录。改动超出识别范围、已超时或未确认同义关系。")

    def save(self, p, r, signal, epoch):
        uid = self.data.add(p, r, signal, expected=epoch)
        if uid is None:
            self.app.message("记忆已变化，未保存旧反馈。")
            return False
        self.last = (p, uid)
        if signal.old:
            key = (signal.kind, signal.py, signal.old, signal.new)
            count = self.data.profile(p, r).net(key)
            status = (
                f"一致反馈 {count}/{THRESHOLD}" if count < THRESHOLD else "下次试打生效"
            )
            self.app.message(
                f"{signal.kind} · {signal.old}"
                + (" → " + signal.new if signal.new else "")
                + " · "
                + status
            )
        else:
            self.app.message(f"已记录{signal.kind}，只计行为，不保存上文。")

        return True

    def skip(self):
        a = self.app
        if not self.enabled.get() or a.demo or a.offset:
            return
        if self.shown and a.order:
            self.save(*self.scope(), Signal("跳过", tail=1), a.preview_epoch)
        elif (
            self.draft
            and not a.order
            and a.steps.parts
            and self.draft.accepted == self.draft.first
            and self.draft.span(a.before.get()) == self.draft.first
            and time.monotonic() - self.draft.when <= WINDOW
        ):
            # First Tab committed only the candidate. Esc rejects the visible tail.
            self.save(
                self.draft.project,
                self.draft.role,
                Signal("跳过", tail=1),
                self.draft_epoch,
            )
            self.discard()

    def prepare(self, py, words, weights):
        p, r = self.scope()
        self.profile = self.data.profile(p, r) if self.enabled.get() else Profile()
        return self.profile.adjust(py, words, weights)

    def filter(self, parts):
        self.quiet = False
        if not self.enabled.get():
            return parts
        if self.profile.quiet and self.app.mode.get() == "自适应" and len(parts) > 1:
            key = self.scope()
            i = self.quiet_turn.get(key, 0)
            self.quiet_turn[key] = i + 1
            self.quiet = i % 3 != 2
            if self.quiet:
                return parts[:1]
        return parts

    def show_hint(self, py, parts):
        self.hint = ""
        self.alt.pack_forget()
        self.shown = False
        if self.app.demo or not self.enabled.get() or not parts or not py:
            return
        self.shown = len(parts) > 1
        self.hint = self.profile.alternative(py, parts)
        if self.hint:
            self.alt.config(text="习惯说法 · " + self.hint)
            self.alt.pack(side="left", padx=3)

    def use_hint(self):
        if not self.hint or not self.app.preview_current():
            return
        text = self.hint
        self.app.commit(text, (), "")
        self.app.message("已按你的选择追加习惯说法，不改变原拼音的候选。")

    def refresh(self):
        self.tree.delete(*self.tree.get_children())
        rows = self.data.rows(self.project())
        self.by_id = {x[0]: x for x in rows}
        for uid, role, kind, _, a, b, tail, t in rows:
            self.tree.insert(
                "",
                "end",
                iid=uid,
                values=(
                    time.strftime("%m-%d %H:%M:%S", time.localtime(t)),
                    role or "通用",
                    kind,
                    a,
                    b,
                    "截短" if kind == "截短" else ("—", "未采用", "采用")[tail],
                ),
            )
        shown = [x[6] for x in rows if x[6]]
        self.count.config(
            text=f"本项目 {len(rows)} 条  ·  采纳续写 {shown.count(2)} / {len(shown)}"
        )
        self.detail.config(text="选中一行查看影响。删除后重新计算偏好。")

    def describe(self, *_):
        selected = self.tree.selection()
        if not selected:
            return
        _, r, k, py, a, b, _, _ = self.by_id[selected[0]]
        profile = self.data.profile(self.project(), r)
        info = "仅主动跳过、采纳续写和截短参与自适应"
        if a:
            n = profile.net((k, py, a, b))
            info = f"{py} · 正向次数减反向次数为 {n} · " + (
                "达到阈值" if n >= THRESHOLD else "未达到阈值"
            )
        self.detail.config(
            text=info + ("  ·  该角色会减少续写" if profile.quiet else "")
        )

    def undo(self):
        if not self.last or self.last[0] != self.project():
            return self.app.message("本次运行没有可撤销的当前项目反馈。")
        self.data.remove(*self.last)
        self.last = None
        self.app.changed()
        self.app.message("已撤销最近一次反馈。手动词库和会话长度样本独立管理。")

    def remove(self):
        if self.tree.selection():
            uid = self.tree.selection()[0]
            self.data.remove(self.project(), uid)
            if self.last == (self.project(), uid):
                self.last = None
            self.refresh()

    def clear(self):
        if messagebox.askyesno(
            "清空修改反馈",
            f"清空「{self.project()}」所有角色的修改反馈？文档与手选词不变。",
        ):
            self.data.remove(self.project())
            self.last = None
            self.quiet_turn.clear()
            self.refresh()
