"""Manual program binding and review-before-import in the trial window."""

import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Event
from tkinter import filedialog, messagebox, simpledialog

from cassotis import Dictionary
from extract import scan
from lab.build_solo import DB
from lab.solo_projects import BG, FONT, TEAL, button


def preview(path, stop):
    docs, _, errors = scan(
        [path], {}, lambda *_: None, stop.is_set, dictionary=lambda: Dictionary(DB)
    )
    if stop.is_set():
        return None
    if errors:
        raise ValueError(errors[0])
    if not docs:
        raise ValueError("没有可处理的文件")
    doc = docs[0]
    return replace(doc, terms=[t for t in doc.terms if not t[2] and t[3] != "口癖"])


class Sheet(tk.Toplevel):
    def __init__(self, panel, name):
        super().__init__(panel)
        self.panel = panel
        self.title(f"{name} · {panel.project}")
        self.transient(panel)
        self.configure(bg=BG, padx=18, pady=14)
        self.grab_set()
        self.bind("<Escape>", lambda e: self.destroy())

    def row(self):
        bar = tk.Frame(self, bg=BG)
        bar.pack(fill="x", pady=5)
        return bar

    def label(self, text):
        label = tk.Label(
            self,
            text=text,
            font=(FONT, -14),
            justify="left",
            wraplength=560,
            bg=BG,
            fg=TEAL,
        )
        label.pack(anchor="w", pady=5)
        return label

    def listing(self, height):
        row = self.row()
        box = tk.Listbox(
            row,
            width=60,
            height=height,
            exportselection=False,
            relief="flat",
            font=(FONT, -15),
            selectbackground=TEAL,
        )
        scroll = tk.Scrollbar(row, command=box.yview)
        box.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        box.pack(fill="x", expand=True)
        return box

    def send(self, op, *args):
        self.panel.send(op, *args)
        self.destroy()


class Apps(Sheet):
    def __init__(self, panel):
        super().__init__(panel, "软件绑定")
        self.label(
            "指定进程名后，该软件输入时优先使用此项目。其他软件仍用手选项目。不会读取窗口标题或聊天内容。"
        )
        self.bindings = panel.host.bindings
        self.box = self.listing(6)
        for app in self.bindings:
            self.box.insert("end", app)
        row = self.row()
        button(row, "绑定程序", self.add, True).pack(side="left")
        button(row, "解除所选绑定", self.remove).pack(side="left", padx=8)
        button(row, "返回", self.destroy).pack(side="right")

    def add(self):
        name = simpledialog.askstring(
            "绑定到 " + self.panel.project, "程序文件名，例如 Code.exe", parent=self
        )
        if name:
            self.send("bind", name)

    def remove(self):
        if self.box.curselection():
            self.send("unbind", self.bindings[self.box.curselection()[0]])


class Sources(Sheet):
    def __init__(self, panel):
        super().__init__(panel, "文档学习")
        self.stop = Event()
        self.pool = ThreadPoolExecutor(1, thread_name_prefix="echo-trial-document")
        self.timer = None
        self.doc = None
        self.view = panel.host.document_view
        self.docs = self.view.rows
        self.label("已学习的项目文档。撤销只移除这份文档提供的词，不删除原文件。")
        self.box = self.listing(4)
        for _, name, _, _, count in self.docs:
            self.box.insert("end", f"{name}    ·    {count} 条")
        row = self.row()
        self.pick = button(row, "选择本地文档", self.browse, True)
        self.pick.pack(side="left")
        button(row, "撤销所选文档", self.remove).pack(side="left", padx=8)
        self.note = self.label(
            "支持 TXT、Markdown 和 DOCX。只提取通用词，确认前不写入。"
        )
        self.terms = self.listing(9)
        self.terms.configure(selectmode="multiple")
        self.label(
            "只导入选中行。保存文件名、校验摘要、分类计数和所选词条，不保存整篇原文。再次导入同一路径将替换旧词。"
        )
        row = self.row()
        button(row, "全选", lambda: self.terms.selection_set(0, "end")).pack(
            side="left"
        )
        button(row, "取消全选", lambda: self.terms.selection_clear(0, "end")).pack(
            side="left", padx=6
        )
        button(row, "关闭", self.destroy).pack(side="right")
        self.commit = button(row, "导入所选词", self.apply, True)
        self.commit.pack(side="right", padx=6)
        self.commit.configure(state="disabled")

    def browse(self):
        path = filedialog.askopenfilename(
            parent=self, filetypes=[("本地文档", "*.txt *.md *.markdown *.docx")]
        )
        if path:
            self.start(Path(path))

    def start(self, path):
        self.doc = None
        self.terms.delete(0, "end")
        self.pick.configure(state="disabled")
        self.commit.configure(state="disabled")
        self.note.configure(text="正在本机提取…")
        self.job = self.pool.submit(preview, path, self.stop)
        self.timer = self.after(30, self.finish)

    def finish(self):
        self.timer = None
        if not self.job.done():
            self.timer = self.after(30, self.finish)
            return
        self.pick.configure(state="normal")
        if self.job.exception():
            self.note.configure(text=str(self.job.exception()))
            return
        self.doc = self.job.result()
        if not self.doc:
            return
        for py, w, _, kind, n in self.doc.terms:
            self.terms.insert("end", f"{w}    {py}    ·    {kind}    ·    {n} 次")
        self.note.configure(
            text=f"{self.doc.name}    ·    {len(self.doc.terms)} 条待选，请核对拼音。"
            + (f" 已过滤 {self.doc.filtered} 行。" if self.doc.filtered else "")
        )
        if self.doc.terms:
            self.commit.configure(state="normal")

    def apply(self):
        selected = self.terms.curselection()
        if not self.doc or not selected:
            self.note.configure(text="请先选择要学习的词。")
            return
        chosen = replace(self.doc, terms=[self.doc.terms[i] for i in selected])
        if self.view.saved and not messagebox.askyesno(
            "导入文档",
            "更改词库会清除当前项目已保存的排序模型，继续吗？",
            parent=self,
            default="no",
        ):
            return
        if any(d[0] == chosen.key for d in self.docs) and not messagebox.askyesno(
            "更新文档", "替换这份文档原有的全部词条？", parent=self, default="no"
        ):
            return
        self.send("import", chosen, self.view)

    def remove(self):
        if self.box.curselection():
            key, name, *_ = self.docs[self.box.curselection()[0]]
            if messagebox.askyesno(
                "撤销文档",
                f"撤销「{name}」的学习结果？同时清除本项目已保存模型。",
                parent=self,
                default="no",
            ):
                self.send("remove_doc", key, self.view)

    def destroy(self):
        self.stop.set()
        if self.timer:
            self.after_cancel(self.timer)
        self.pool.shutdown(wait=False, cancel_futures=True)
        super().destroy()
