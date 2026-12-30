"""A single batch always has a fixed destination, independent of foreground changes."""

import sqlite3
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog

from history_import import batch
from library import StaleImport


def changes(old, proposed):
    """Identify terms by reading, word and role, as in the local library."""
    prior = {row[:3]: row[3:] for row in old}
    current = {row[:3] for row in proposed}
    labels = [
        "新增"
        if row[:3] not in prior
        else "更新"
        if prior[row[:3]] != row[3:]
        else "保留"
        for row in proposed
    ]
    return labels, [row for row in old if row[:3] not in current]


def show_history(app):
    from center import BLUE, MUTED, WHITE, action, band, box, grid, txt

    target = app.route.target
    label = (
        app.project.get()
        + " / "
        + (app.person.get() if app.route.space else "项目通用")
    )
    win = tk.Toplevel(app.r)
    win.title("Echo · 导入历史记录")
    win.geometry("840x570")
    win.minsize(780, 510)
    win.transient(app.r)
    win.grab_set()
    win.configure(bg=WHITE, padx=22, pady=18)
    txt(win, "导入到  " + label, 18, BLUE, True).pack(anchor="w")
    txt(
        win,
        "只选同一对象或项目的文件。只从本人消息提词，对方发言只用于本次回复统计。",
        13,
        MUTED,
    ).pack(anchor="w", pady=6)
    txt(
        win,
        "Agent 支持 Codex JSONL、ChatGPT JSON 和带角色的 JSON。QQ 支持带号码的 TXT、JSON、JSONL。",
        13,
        MUTED,
    ).pack(anchor="w")
    tools = band(win, (14, 10))
    status = txt(win, "", 13, MUTED)
    status.pack(anchor="w", pady=(0, 8))
    body = box(win)
    body.pack(fill="both", expand=True)
    panel = box(body, width=250)
    panel.pack(side="left", fill="y", padx=(0, 10))
    panel.pack_propagate(False)
    files = grid(panel, [("文件", 190), ("词条", 42)])
    terms = grid(
        body,
        [
            ("变化", 59),
            ("所选文件的词语", 137),
            ("拼音", 131),
            ("类型", 74),
            ("次数", 54),
        ],
    )
    summary = txt(win, "", 13, MUTED, wraplength=700)
    summary.pack(anchor="w", pady=8)
    footer = band(win)
    pending = {}
    prior = {}
    terms.tag_configure("移除", foreground="#a04123")
    terms.tag_configure("新增", foreground=BLUE)
    list_state = preview_state = None
    running = False
    lib = app.mem.lib

    def selected(*args):
        terms.delete(*terms.get_children())
        keys = files.selection()
        summary.config(text="")
        if not keys:
            return
        key = keys[0]
        if key in pending:
            doc, stats = pending[key]
            labels, removed = changes(prior[key], doc.terms)
            summary.config(
                text="   ".join(f"{k} {v}" for k, v in stats.items())
                + f"    ·    新增 {labels.count('新增')}   更新 {labels.count('更新')}   移除 {len(removed)}"
                + "    ·    只保存词条、来源标识和本人条数"
            )
            rows = doc.terms + removed
            labels.extend(["移除"] * len(removed))
        else:
            rows = lib.rows(target, key)
            labels = ["已存"] * len(rows)
        for i, (py, w, _, kind, n) in enumerate(rows):
            terms.insert(
                "",
                "end",
                iid=str(i),
                values=(labels[i], w, py, kind, n),
                tags=(labels[i],),
            )

    def losses():
        return sum(
            len(changes(prior[k], doc.terms)[1]) for k, (doc, _) in pending.items()
        )

    def refresh(focus=None):
        nonlocal list_state
        files.delete(*files.get_children())
        apply.config(state="normal" if pending and not running else "disabled")
        drop.config(text="从本批排除文件" if pending else "移除所选来源")
        if pending:
            for k, (doc, _) in pending.items():
                marker = "替换" if k in preview_state.known else "新增"
                files.insert(
                    "", "end", iid=k, values=(f"{marker} · {doc.name}", len(doc.terms))
                )
            status.config(
                text=f"待确认 {len(pending)} 份 · 同路径替换旧结果，共移除 {losses()} 条来源词。请核对各文件的变化。"
            )
        else:
            prior.clear()
            list_state = lib.import_state(target)
            for k, title, _, _, n in lib.list(target):
                if title.startswith(("QQ · ", "Agent · ")):
                    files.insert("", "end", iid=k, values=(title, n))
            status.config(text="已导入的记录。请先选文件预览，未确认前不会写入。")
        if files.get_children():
            files.selection_set(focus if focus in pending else files.get_children()[0])
        selected()

    def start(qq):
        nonlocal running, preview_state
        if running or pending:
            return status.config(text="请先等待或取消上次预览")
        me = None
        if qq:
            me = simpledialog.askstring(
                "区分发言人", "本人 QQ 号码（只用于本次匹配，不保存）", parent=win
            )
            if not me:
                return
            me = me.strip()
        paths = filedialog.askopenfilenames(
            parent=win,
            filetypes=[
                ("QQ 导出", "*.txt *.json *.jsonl")
                if qq
                else ("Agent 会话", "*.json *.jsonl")
            ],
        )
        if not paths:
            return
        preview_state = lib.import_state(target)
        running = True
        status.config(text="正在本机提取本人用语…")
        future = app.docs.pool.submit(batch, paths, me)

        def finish():
            nonlocal running
            if not future.done():
                win.after(100, finish)
                return
            running = False
            try:
                docs, errors = future.result()
            except (ValueError, RuntimeError, OSError) as ex:
                status.config(text=str(ex)[:72])
                return
            prior.update(
                {
                    d.key: lib.rows(target, d.key)
                    if d.key in preview_state.known
                    else []
                    for d, _ in docs
                }
            )
            pending.update({d.key: (d, r) for d, r in docs})
            refresh()
            if errors:
                messagebox.showwarning(
                    "部分文件未读取", "\n".join(errors[:8]), parent=win
                )

        win.after(100, finish)

    def discard():
        if not running:
            pending.clear()
            refresh()

    def save():
        if not pending or running:
            return
        if target != app.route.target:
            return status.config(text="目标已变化，请重新打开导入窗口")
        removed = losses()
        if removed and not messagebox.askyesno(
            "确认替换历史词条",
            f"导入到「{label}」的 {len(pending)} 份记录将移除 {removed} 条旧来源词。\n"
            "其他来源和原文件保留。取消可继续核对预览。是否确认整批导入？",
            parent=win,
            default="no",
        ):
            return
        if target != app.route.target:
            return status.config(text="目标已变化，请重新打开导入窗口")
        try:
            lib.apply(target, [d for d, _ in pending.values()], expected=preview_state)
        except StaleImport as ex:
            discard()
            return status.config(text=str(ex))
        except (ValueError, sqlite3.Error) as ex:
            return messagebox.showerror("未保存", str(ex), parent=win)
        discard()
        if not app.route.space:
            app.docs.refresh()
        status.config(text="已保存。可选中来源移除，原文件不受影响。")

    def remove():
        if running or not files.selection():
            return
        k = files.selection()[0]
        if pending:
            pending.pop(k, None)
        elif messagebox.askyesno(
            "移除来源", "移除本文件导入的词条？原文件保留。", parent=win
        ):
            if target != app.route.target:
                return status.config(text="目标已变化，请重新打开导入窗口")
            try:
                lib.remove(target, k, expected=list_state)
            except (StaleImport, sqlite3.Error) as ex:
                refresh()
                return status.config(text=str(ex))
            if not app.route.space:
                app.docs.refresh()
        refresh()

    def skip():
        if not pending or not terms.selection() or not files.selection():
            return
        k = files.selection()[0]
        doc = pending[k][0]
        index = int(terms.selection()[0])
        if index >= len(doc.terms):
            return status.config(
                text="此词已标为移除。若要保留该来源的全部旧词，请点「从本批排除文件」。"
            )
        doc.terms.pop(index)
        if not doc.terms:
            pending.pop(k)
        refresh(k)
        if k not in pending:
            status.config(text="已排除该文件的全部词条，本批不会更新该来源。")

    files.bind("<<TreeviewSelect>>", selected)
    action(tools, "选 Agent 会话", lambda: start(False)).pack(side="left")
    action(tools, "选 QQ 记录", lambda: start(True)).pack(side="left", padx=7)
    apply = action(tools, "确认整批导入", save, True)
    apply.pack(side="right")
    action(tools, "取消预览", discard).pack(side="right", padx=7)
    action(footer, "排除选中词", skip).pack(side="left")
    drop = action(footer, "移除所选来源", remove, danger=True)
    drop.pack(side="left", padx=7)
    action(footer, "关闭", win.destroy).pack(side="right")
    refresh()
    return win
