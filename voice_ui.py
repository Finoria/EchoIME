"""Explicit local package preview, mixing and restore."""

import json
import time
import tkinter as tk
from tkinter import filedialog, messagebox

import expression
import voice
from center import BLUE, MUTED, WHITE, action, band, combo, grid, rule, txt


class VoiceDialog:
    def __init__(self, parent):
        self.parent = parent
        self.db = parent.db
        self.scope = parent.scope
        w = self.w = tk.Toplevel(parent.w, bg=WHITE, padx=22, pady=16)
        w.title("Echo · 风格包与角色")
        w.transient(parent.w)
        w.resizable(False, False)
        txt(w, "风格包与角色", 20, bold=True).pack(anchor="w")
        txt(w, "应用范围  " + parent.name, 14, BLUE, True, wraplength=670).pack(
            anchor="w", pady=(4, 10)
        )
        txt(
            w,
            "只影响 Tab 续写。当前范围内持续使用，不按人物名自动切换。文档口癖优先。",
            13,
            MUTED,
        ).pack(anchor="w")
        row = band(w, (12, 6))
        self.name = tk.StringVar(w)
        self.selector = combo(row, self.name, [], 15, self.choose)
        self.selector.pack(side="left")
        action(row, "导入预览", self.import_file).pack(side="left", padx=6)
        action(row, "导出当前风格", self.export).pack(side="right")
        self.ratio = tk.IntVar(w)
        self.scale = tk.Scale(
            w,
            from_=0,
            to=100,
            resolution=1,
            orient="horizontal",
            variable=self.ratio,
            command=lambda _: self.preview(),
            bg=WHITE,
            bd=0,
            highlightthickness=0,
            showvalue=False,
        )
        self.scale.pack(fill="x")
        self.mix = txt(w, "", 14, BLUE, True)
        self.mix.pack(anchor="w", pady=(4, 6))
        self.summary = txt(w, "", 13, MUTED, wraplength=640)
        self.summary.pack(anchor="w")
        self.example = txt(w, "", 14, BLUE, wraplength=640)
        self.example.pack(anchor="w", pady=8)
        row = band(w, (0, 12))
        action(row, "将所选风格设为基础", self.use_base).pack(side="left")
        action(row, "应用当前比例", self.apply, True).pack(side="right")
        rule(w)
        txt(w, "历史版本  ·  保留最近 10 次替换前的设置", 14, bold=True).pack(
            anchor="w", pady=(12, 6)
        )
        self.log = grid(
            w, [("保存时间", 168), ("角色比例", 95), ("状态", 72), ("补全示例", 295)]
        )
        self.log.configure(height=4)
        row = band(w, (10, 0))
        action(row, "恢复选中版本", self.restore).pack(side="left")
        action(row, "关闭", self.close).pack(side="right")
        self.notice = txt(row, "", 13, MUTED)
        self.notice.pack(side="left", padx=8)
        self.imported = None
        self.refresh()
        w.protocol("WM_DELETE_WINDOW", self.close)
        w.bind("<Escape>", lambda _: self.close())
        w.grab_set()

    def refresh(self):
        self.base, self.original, ratio = voice.components(self.db, self.scope)
        choices = list(voice.PRESETS)
        if self.original:
            choices.insert(0, "已应用的角色")
        if self.imported:
            choices.append("导入的风格")
        self.selector.configure(values=choices)
        self.name.set(choices[0])
        self.ratio.set(ratio if self.original else 50 if self.base else 100)
        self.scale.configure(state="normal" if self.base else "disabled")
        self.choose()
        self.log.delete(*self.log.get_children())
        for i, stamp, snapshot in voice.versions(self.db, self.scope):
            data, enabled, _, _, percent = json.loads(snapshot)
            e = voice.valid(json.loads(data))
            self.log.insert(
                "",
                "end",
                iid=str(i),
                values=(
                    time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(stamp)),
                    str(percent or 0) + "%",
                    "启用" if enabled else "暂停",
                    self.examples(e)[:36],
                ),
            )

    def choose(self):
        name = self.name.get()
        if name == "已应用的角色":
            self.role = self.original
        elif name == "导入的风格":
            self.role = self.imported
        else:
            self.role = voice.preset(name)
        self.preview()

    @staticmethod
    def examples(p):
        values = []
        for phrase in [*p.starts, *p.endings, *p.pairs]:
            for size in range(min(2, len(phrase) - 1), 0, -1):
                head = phrase[:size]
                tail = p.tail("", head)
                if tail:
                    values.append(head + "（" + tail + "）")
                    break
        return "   ".join(list(dict.fromkeys(values))[:4]) or "暂无匹配的固定补全"

    def preview(self):
        ratio = self.ratio.get()
        p = voice.blend(self.base, self.role, ratio)
        self.mix.config(
            text=f"基础 {100 - ratio}%    /    角色 {ratio}%"
            + (
                "    ·    请先设定基础风格才能混合"
                if not self.base
                else "    ·    比例表示统计权重"
            )
        )
        self.summary.config(
            text="启用 "
            + "、".join(p.options)
            + f"    ·    行长参考 {p.length} 字    ·    均衡模式下使用{p.mode('均衡')}补全"
        )
        self.example.config(text="预览    " + self.examples(p))

    def import_file(self):
        path = filedialog.askopenfilename(
            parent=self.w, filetypes=[("Echo 风格包", "*.json")]
        )
        if not path:
            return
        try:
            self.imported = voice.read(path)
        except (OSError, ValueError, RecursionError, TypeError, OverflowError):
            messagebox.showwarning(
                "未导入", "风格包无效、过大或包含未允许的字段。", parent=self.w
            )
            return
        self.refresh()
        self.name.set("导入的风格")
        self.ratio.set(100)
        self.choose()
        self.notice.config(text="仅预览，未保存")

    def export(self):
        revision = self.parent.revision
        if not self.parent.valid():
            return self.notice.config(text="范围或风格已变化，请重新打开")
        current = expression.load(self.db, self.scope, include_disabled=True)
        if not current:
            return self.notice.config(text="请先应用或保存一个风格")
        if not messagebox.askyesno(
            "导出当前已保存的风格",
            "导出四项统计和开关，包含未勾选项的统计。不会导出项目名、对象身份、聊天原文、词库或历史版本。文件为明文。",
            parent=self.w,
            default="no",
        ):
            return
        path = filedialog.asksaveasfilename(
            parent=self.w,
            initialfile="Echo-style.json",
            defaultextension=".json",
            filetypes=[("Echo 风格包", "*.json")],
        )
        if path:
            try:
                if revision != self.parent.revision or not self.parent.valid():
                    return self.notice.config(text="范围或风格已变化，未导出。")
                voice.write(path, current)
            except FileExistsError:
                return self.notice.config(text="文件已存在，请另选新文件名")
            except (ValueError, OSError):
                return self.notice.config(text="无法导出，请检查文件或风格数据")
            self.notice.config(text="已导出当前风格")

    def confirm(self, text, fn):
        revision = self.parent.revision
        if not self.parent.valid():
            return self.notice.config(text="范围已变化，请重新打开")
        if not messagebox.askyesno(
            "确认更改",
            self.parent.name + "\n" + text + "\n替换前的风格将保留在历史版本中。",
            parent=self.w,
            default="no",
        ):
            return
        if not self.parent.apply_checked(revision, fn):
            return self.notice.config(text="未应用，请重新打开后核对范围和风格。")
        self.refresh()
        self.notice.config(text="已保存，下次输入生效")

    def apply(self):
        ratio = self.ratio.get()
        self.confirm(
            f"启用「{self.name.get()}」，角色权重 {ratio}%？",
            lambda: voice.apply(self.db, self.scope, self.role, ratio),
        )

    def use_base(self):
        self.confirm(
            f"用「{self.name.get()}」替换基础风格并启用？将取消当前混合。",
            lambda: expression.save(self.db, self.scope, self.role),
        )

    def restore(self):
        selected = self.log.selection()
        if not selected:
            return self.notice.config(text="请先选择历史版本")
        version = int(selected[0])
        self.confirm(
            "恢复选中的风格、混合比例和启用状态？",
            lambda: voice.restore(self.db, self.scope, version),
        )

    def close(self):
        self.w.destroy()
        self.parent.w.grab_set()
