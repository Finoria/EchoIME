"""Explicit local style preview. Changes only on confirmation."""

import sqlite3
import tkinter as tk
from dataclasses import replace
from tkinter import filedialog, messagebox, simpledialog

import expression
import voice
from center import BLUE, MUTED, WHITE, action, band, rule, txt
from spaces import style_revision


class ExpressionDialog:
    def __init__(self, app):
        self.app = app
        self.db = app.mem.db
        self.route = app.route
        self.scope = self.route.target
        self.name = (
            self.route.project
            + " / "
            + (app.person.get() if self.route.space else "项目通用")
        )
        self.job = None
        self.future = None
        self.pending = None
        w = self.w = tk.Toplevel(app.r, bg=WHITE, padx=24, pady=19)
        w.title("Echo · 我的表达风格")
        w.transient(app.r)
        w.resizable(False, False)
        txt(w, "我的表达风格", 22, bold=True).pack(anchor="w")
        txt(w, "仅用于  " + self.name, 14, BLUE, True, wraplength=650).pack(
            anchor="w", pady=(5, 7)
        )
        txt(
            w,
            "只分析所选导出文件中标为本人的消息。请先移除代发、引用和粘贴的他人文字。\n只保存固定表达的计数和长度统计，不保存聊天原句、文件名或 QQ 号码。",
            13,
            MUTED,
        ).pack(anchor="w")
        row = band(w, (14, 12))
        action(row, "选 Agent 会话", lambda: self.start(False)).pack(side="left")
        action(row, "选 QQ 记录", lambda: self.start(True)).pack(side="left", padx=7)
        action(row, "查看示例", self.demo).pack(side="left")
        action(row, "风格包与角色", self.voices, True).pack(side="left", padx=7)
        self.discard = action(row, "取消预览", self.reset)
        self.discard.pack(side="right")
        self.status = txt(w, "", 14, BLUE, True, wraplength=650)
        self.status.pack(anchor="w", pady=(0, 9))
        self.flags = {}
        self.details = {}
        for k in expression.OPTIONS:
            rule(w)
            row = band(w, 8)
            flag = self.flags[k] = tk.BooleanVar(w)
            tk.Checkbutton(
                row,
                text=k,
                variable=flag,
                command=self.preview,
                bg=WHITE,
                activebackground=WHITE,
                font=("Microsoft YaHei UI", -14, "bold"),
                highlightthickness=0,
            ).pack(side="left")
            self.details[k] = txt(row, "", 14, MUTED, wraplength=540)
            self.details[k].pack(side="left", padx=(16, 0))
        rule(w)
        self.example = txt(w, "", 14, BLUE, wraplength=640)
        self.example.pack(anchor="w", pady=(12, 8))
        txt(
            w,
            "常用表达至少出现两次才建议补全。括号内为建议追加的文字，按 Tab 接受。\n短句偏好只会将「均衡」缩短为「精简」。本功能独立于自动记词和个人训练。",
            13,
            MUTED,
        ).pack(anchor="w")
        row = band(w, (18, 0))
        self.toggle = action(row, "暂停", self.pause)
        self.toggle.pack(side="left")
        self.remove = action(row, "清除风格", self.erase, danger=True)
        self.remove.pack(side="left", padx=7)
        self.apply = action(row, "应用到当前范围", self.save, True)
        self.apply.pack(side="right")
        action(row, "关闭", self.close).pack(side="right", padx=8)
        w.protocol("WM_DELETE_WINDOW", self.close)
        w.bind("<Escape>", lambda _: self.close())
        self.reset()
        w.grab_set()

    def voices(self):
        if self.future or self.is_demo or self.pending is not self.saved:
            self.status.config(text="请先完成或取消当前预览")
            return None
        from voice_ui import VoiceDialog

        return VoiceDialog(self)

    def reset(self):
        if self.future:
            return
        self.revision = style_revision(self.db, self.scope)
        self.saved = expression.load(self.db, self.scope, include_disabled=True)
        self.enabled = bool(expression.load(self.db, self.scope))
        self.show(self.saved, False)
        mix = self.db.execute(
            "SELECT ratio FROM echo_mix WHERE scope=?", (self.scope,)
        ).fetchone()
        if mix:
            self.status.config(
                text=("使用中" if self.enabled else "已暂停")
                + f" · 角色比例 {mix[0]}% · 只改开关会保留混合设置"
            )
            self.apply.config(state="disabled")

    def demo(self):
        if self.future:
            return
        data = "我觉得可行\n我觉得不错\n我觉得可以\n好呀！\n好呀！\n继续吧。\n继续吧。"
        self.show(expression.summarize([data]), demo=True)
        self.status.config(text="合成示例 · 可切换下方选项查看效果，不会写入")

    def show(self, profile, preview=True, demo=False):
        self.is_demo = demo
        self.pending = profile
        state = (
            "待确认 · 未写入" if preview else ("使用中" if self.enabled else "已暂停")
        )
        self.status.config(
            text=f"{state}    ·    {profile.lines} 行中文"
            if profile
            else "还没有风格。选择导出文件后，先在本机预览。"
        )
        self.toggle.config(
            text="暂停使用" if self.enabled else "恢复使用",
            state="normal" if self.saved and not preview else "disabled",
        )
        self.remove.config(state="normal" if self.saved and not preview else "disabled")
        self.discard.config(state="normal" if preview else "disabled")
        for k, var in self.flags.items():
            var.set(bool(profile and k in profile.options))
            label = "—"
            if profile:
                if k == "长度":
                    label = f"参考长度 {profile.length} 字，至少 5 行且参考长度不超过 8 字时偏好短补全"
                else:
                    counts = {
                        "句式": profile.starts,
                        "语气": profile.particles,
                        "标点": profile.marks,
                    }[k]
                    label = (
                        "    ".join(
                            f"{text} {n / profile.lines:.1%}"
                            for text, n in list(counts.items())[:6]
                        )
                        or "没有匹配的固定表达"
                    )
            self.details[k].config(text=label)
        self.preview()

    def selected(self):
        return replace(
            self.pending, options=tuple(k for k, v in self.flags.items() if v.get())
        )

    def preview(self):
        p = self.selected() if self.pending else None
        self.apply.config(
            state="normal"
            if p and p.options and not self.future and not self.is_demo
            else "disabled"
        )
        examples = []
        if p:
            for phrase in [*p.starts, *p.endings, *p.pairs]:
                for i in range(min(2, len(phrase) - 1), 0, -1):
                    head = phrase[:i]
                    tail = p.tail("", head)
                    if tail:
                        examples.append(head + "（" + tail + "）")
                        break
        line = (
            "    ".join(list(dict.fromkeys(examples))[:4]) or "暂未匹配可补全的固定表达"
        )
        if p and p.mode("均衡") == "精简":
            line += "    ·    缩短补全"
        self.example.config(text="试打示例    " + line if p else "示例将在分析后显示")

    def start(self, qq):
        if self.future:
            return
        me = None
        if qq:
            me = simpledialog.askstring(
                "匹配本人", "输入自己的 QQ 号码，仅用于本次匹配", parent=self.w
            )
            if not me:
                return
            me = me.strip()
        paths = filedialog.askopenfilenames(
            parent=self.w,
            filetypes=[
                ("QQ 导出", "*.txt *.json *.jsonl")
                if qq
                else ("Agent 导出", "*.json *.jsonl")
            ],
        )
        if not paths:
            return
        self.show(None, True)
        self.discard.config(state="disabled")
        self.status.config(text="正在本机分析…")
        self.future = self.app.docs.pool.submit(expression.analyze, paths, me)
        self.job = self.w.after(80, self.finish)

    def finish(self):
        if not self.future.done():
            self.job = self.w.after(80, self.finish)
            return
        f, self.future = self.future, None
        try:
            profile = f.result()
        except (
            ValueError,
            OSError,
            TypeError,
            AttributeError,
            KeyError,
            OverflowError,
            RecursionError,
        ) as exc:
            self.reset()
            text = (
                str(exc)
                if type(exc) in (ValueError, OverflowError)
                else "请检查文件编码、格式和本人身份"
            )
            messagebox.showwarning("未应用风格", text[:100], parent=self.w)
            return
        self.show(profile)

    def valid(self):
        if self.route.target != self.app.route.target or (
            self.route.space
            and self.scope not in self.app.book.people(self.route.project).values()
        ):
            self.status.config(text="范围已变化，请重新打开窗口")
            return False
        if self.revision != style_revision(self.db, self.scope):
            self.status.config(text="风格已变化，请重新打开窗口核对。")
            return False
        return True

    def apply_checked(self, revision, operation):
        # Acquire the write lock only after confirmation, including version restore.
        if self.db.in_transaction:
            self.status.config(text="其他更改尚未完成，请稍后再试。")
            return False
        try:
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                if revision != self.revision or not self.valid():
                    self.status.config(
                        text="范围或风格已变化，未写入。请重新打开窗口核对。"
                    )
                    return False
                operation()
        except (ValueError, sqlite3.Error):
            self.status.config(text="未保存，请重新打开窗口核对。")
            return False
        self.changed()
        return True

    def changed(self):
        a = self.app
        if a.engine:
            a.engine.purge()
        if a.host:
            a.host.configure_learning(
                a.learn.get(), a.ai.get() and not a.private.get() and a.names.get()
            )
        a.sync()
        a.preview_current()
        self.reset()

    def save(self):
        if self.future or self.is_demo or not self.pending or not self.valid():
            return
        revision = self.revision
        p = self.selected()
        if p.options and messagebox.askyesno(
            "应用表达风格",
            f"将「{'、'.join(p.options)}」应用到「{self.name}」？\\n将替换并启用此范围的风格。保存四项统计，只有勾选项会参与补全。不会导入原文或词条。",
            parent=self.w,
            default="no",
        ):

            def save_profile():
                old = voice.state(self.db, self.scope)
                if self.pending is self.saved and old and old[3]:
                    voice.install(self.db, self.scope, (voice.encode(p), 1, *old[2:]))
                else:
                    expression.save(self.db, self.scope, p)

            self.apply_checked(revision, save_profile)

    def pause(self):
        self.apply_checked(
            self.revision,
            lambda: expression.toggle(self.db, self.scope, not self.enabled),
        )

    def erase(self):
        revision = self.revision
        if self.valid() and messagebox.askyesno(
            "清除风格",
            f"删除「{self.name}」的表达统计、角色混合和全部历史版本？词库和训练数据不变。",
            parent=self.w,
            default="no",
        ):
            self.apply_checked(revision, lambda: expression.erase(self.db, self.scope))

    def close(self):
        if self.job:
            self.w.after_cancel(self.job)
        if self.future:
            self.future.cancel()
        self.w.destroy()
