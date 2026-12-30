"""Document preview and project controls for the local desktop lab."""

import json
import sqlite3
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Empty, Queue
from threading import Event
from tkinter import filedialog, messagebox, ttk

from extract import file_id, paths_in, scan
from foreground import app_name
from library import StaleImport
from memory import field


def confirm_import(parent, mem, path, replace):
    # Use the very same validated object after confirmation, even if the
    # file on disk is changed or replaced while the dialog is open.
    data = mem.read_backup(path, replace)
    version = data["version"]
    lib = data.get("library", {}) if version >= 2 else {}
    summary = (
        f"{Path(path).name}  ·  v{version}  ·  所有项目\n"
        f"选词记录 {len(data['events'])} 条，文档 {len(lib.get('docs', []))} 份，"
        f"对象 {len(lib.get('people', []))} 个，反馈 {len(data.get('feedback', [])) if version == 3 else 0} 条。\n"
        f"全局共享 {len(lib.get('shared', []))} 条，软件绑定 {len(lib.get('apps', []))} 个，"
        f"跨项目选词 {len(lib.get('transfers', []))} 条。\n\n"
        "旧备份可能带回已删除的词和对象。无痕和软件排除设置不变。\n"
    )
    if replace:
        contacts = mem.db.execute("SELECT count(*) FROM echo_people").fetchone()[0]
        active = mem.db.execute("SELECT count(*) FROM echo_links").fetchone()[0]
        paused = mem.db.execute("SELECT count(*) FROM echo_paused_links").fetchone()[0]
        summary += (
            f"本地现有 {contacts} 个对象和 {active} 条会话绑定，其中 {paused} 条已暂停。\n"
            "覆盖所有项目、词库、软件绑定、反馈和跨项目选词。"
            "清除当前训练数据、表达风格、常用偏好和会话绑定。"
            "已暂停会话仍暂停，改绑后才能恢复。"
            "备份中缺少的内容也会被清空。此操作无法撤销。"
        )
    else:
        summary += "保留已有词条设置、同路径文档和软件绑定。跳过跨项目选词批次。"
    if not messagebox.askyesno(
        "确认覆盖全部项目" if replace else "确认合并导入",
        summary,
        parent=parent,
        default="no",
        icon="warning",
    ):
        return False
    mem.restore_data(data, replace)
    return True


SAMPLE = Path(__file__).with_name("示例剧本.md")
TYPES = [("中文文档", "*.txt *.md *.markdown *.docx")]


def grid(parent, cols):
    f = ttk.Frame(parent)
    f.pack(fill="both", expand=True)
    view = ttk.Treeview(
        f, columns=[n for n, _ in cols], show="headings", selectmode="browse", height=7
    )
    for name, width in cols:
        view.heading(name, text=name)
        view.column(name, width=width, minwidth=40)
    scroll = ttk.Scrollbar(f, command=view.yview)
    view.config(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    view.pack(side="left", expand=True, fill="both")
    return view


class DocumentPanel:
    def __init__(self, app, button, label, row, entry, paper, muted):
        self.app = app
        self.lib = app.mem.lib
        self.pool = ThreadPoolExecutor(1, thread_name_prefix="reader")
        self.future = None
        self.timer = None
        self.detect = None
        self.stop = Event()
        self.progress = Queue()
        self.preview = []
        self.target = ""
        self.selected = None
        self.entries = []
        self.stats = {}
        self.pending = {}
        page = tk.Frame(app.tabs, bg=paper, padx=16, pady=8)
        app.tabs.add(page, text="文档与角色")
        bar = row(page)
        for title, fn in [
            ("选文档", self.files),
            ("选文件夹", self.folder),
            ("示例剧本", lambda: self.start([SAMPLE])),
            ("按文档定位项目", self.locate),
        ]:
            button(bar, title, fn).pack(side="left", padx=2)
        self.apply_button = button(bar, "确认更新", self.apply, True)
        self.apply_button.pack(side="right")
        button(bar, "取消预览", self.invalidate).pack(side="right", padx=4)
        status = row(page)
        button(status, "重新分析所选文档", self.reanalyze).pack(side="right")
        self.skip_button = button(status, "跳过所选文档", self.skip_document)
        self.skip_button.pack(side="right", padx=4)
        self.info = label(
            status, "选文件后先预览。再次选择同一路径，仅更新有变化的文档。", 10, muted
        )
        self.info.pack(side="left", pady=(2, 6))
        body = row(page)
        body.pack_configure(expand=True, fill="both")
        left = tk.Frame(body, bg=paper, width=253)
        left.pack(side="left", fill="both", padx=(0, 12))
        left.pack_propagate(False)
        right = tk.Frame(body, bg=paper)
        right.pack(side="left", expand=True, fill="both")
        self.files_view = grid(left, [("文档", 168), ("词条", 46)])
        self.files_view.bind("<<TreeviewSelect>>", self.show)
        self.words = grid(
            right,
            [("词语", 110), ("拼音", 113), ("角色", 82), ("类型", 62), ("次数", 42)],
        )
        self.words.bind("<Double-1>", lambda e: self.try_word())
        self.summary = label(page, "", 10, muted)
        self.summary.pack(fill="x")
        bar = row(page)
        for title, fn in [
            ("移除文档", self.remove),
            ("预览排除词", self.exclude),
            ("全局共享 / 取消", self.share),
            ("试打选中词", self.try_word),
            ("林夕瑶 · yiyi", lambda: self.try_role("林夕瑶")),
            ("沈知远 · yiyi", lambda: self.try_role("沈知远")),
        ]:
            button(bar, title, fn).pack(side="left", padx=2)
        ttk.Separator(page).pack(fill="x", pady=6)
        bar = row(page)
        self.exe = tk.StringVar()
        label(bar, "程序名  ").pack(side="left")
        entry(bar, self.exe, 14).pack(side="left", ipady=4, padx=2)
        for title, fn in [
            ("关联本项目", lambda: self.bind(True)),
            ("解除关联", lambda: self.bind(False)),
            ("按名称切换", self.simulate),
            ("3 秒后识别程序", self.capture),
        ]:
            button(bar, title, fn).pack(side="left", padx=2)
        label(
            page,
            "点识别后请切到目标窗口，仅读取一次程序名。★ 为全局共享词。文档词保留到更新或移除。",
            9,
            muted,
        ).pack(fill="x")
        self.refresh()

    def project(self):
        return self.app.project.get().strip()

    def files(self):
        paths = filedialog.askopenfilenames(filetypes=TYPES)
        if paths:
            self.start([Path(p) for p in paths])

    def folder(self):
        name = filedialog.askdirectory()
        if name and messagebox.askyesno(
            "批量预览",
            f"读取所选文件夹及子目录内的 TXT、MD、DOCX？最多 200 份。确认更新前不写入。\n{name}",
        ):
            self.start(paths_in(name))

    def reanalyze(self):
        if not self.ready():
            return
        selection = self.files_view.selection()
        if not selection:
            return self.app.message("请先选择已导入的文档。")
        key = selection[0]
        target = self.project()
        name = self.files_view.item(key, "values")[0]
        if name.startswith(("QQ · ", "Agent · ")):
            return self.app.message("请通过历史记录窗口重新选择聊天导出文件。")
        path = SAMPLE
        if key != file_id(SAMPLE):
            chosen = filedialog.askopenfilename(
                title=f"重新选择原文档 · {name}", filetypes=TYPES, parent=self.app.r
            )
            if not chosen:
                return
            path = Path(chosen)
            if file_id(path) != key:
                return self.info.config(
                    text="文件路径不匹配，未读取。新路径请用「选文档」。"
                )
        if target != self.project() or self.list_state != self.lib.import_state(target):
            self.refresh()
            return self.info.config(text="目标记录已变化，请重新选择文档。")
        self.start([path], recheck=True)

    def start(self, paths, *, recheck=False):
        if self.detect:
            return self.app.message("请先等待程序识别完成")
        if self.future:
            return self.app.message("还在分析上一批，请稍候")
        try:
            self.target = field(self.project())
        except ValueError as ex:
            return self.app.message(str(ex))
        self.preview = []
        self.stop.clear()
        self.progress = Queue()
        self.refresh()
        self.info.config(text="正在本地分析…")
        self.recheck = recheck
        self.preview_state = self.lib.import_state(self.target)
        self.future = self.pool.submit(
            scan,
            paths,
            {} if recheck else self.preview_state.known,
            lambda i, name: self.progress.put((i, name)),
            self.stop.is_set,
        )
        self.timer = self.app.r.after(35, self.poll)

    def poll(self):
        if not self.future:
            return
        if not self.future.done():
            try:
                while True:
                    n, name = self.progress.get_nowait()
                    self.info.config(text=f"正在分析第 {n} 份 · {name[:48]}")
            except Empty:
                pass
            self.timer = self.app.r.after(65, self.poll)
            return
        future = self.future
        self.future = None
        if self.stop.is_set() or self.target != self.project():
            self.invalidate()
            return
        try:
            self.preview, same, errors = future.result()
        except (RuntimeError, OSError, ValueError, sqlite3.Error) as ex:
            self.invalidate()
            self.info.config(text=f"预览失败 · {str(ex)[:64]}")
            return
        self.refresh()
        msg = f"「{self.target}」待更新 {len(self.preview)} 份 · 未变化 {same} 份 · 问题 {len(errors)} 项"
        self.info.config(
            text=msg
            + ("  /  点击确认更新后生效" if self.preview else "  /  已有记录未改动")
        )
        if self.recheck and self.preview:
            self.info.config(
                text="曾排除的词可能再次出现。请检查带 ＋ 的词条后再确认。"
            )
        if errors:
            messagebox.showwarning("以下项目未导入", "\n".join(errors[:10]))

    def invalidate(self):
        self.stop.set()
        self.preview = []
        self.target = ""
        self.refresh()
        self.info.config(text="已退出预览。重新选择原文件即可检查更新。")

    def skip_document(self):
        selected = self.files_view.selection()
        if not self.preview or not selected or selected[0] not in self.pending:
            return
        self.preview = [d for d in self.preview if d.key != selected[0]]
        if not self.preview:
            return self.invalidate()
        self.refresh()
        self.info.config(
            text=f"已跳过所选文档，保留其原记录。待更新 {len(self.preview)} 份。"
        )

    def removed_rows(self, doc, rows):
        proposed = {row[:3] for row in doc.terms}
        return [row for row in rows if row[:3] not in proposed]

    def apply(self):
        if not self.preview or self.target != self.project():
            return
        preview = self.preview
        losses = []
        for doc in preview:
            if doc.key in self.preview_state.known:
                removed = self.removed_rows(doc, self.lib.rows(self.target, doc.key))
                if removed:
                    losses.append((doc.name, len(removed)))
        if losses and not messagebox.askyesno(
            "确认移除文档词条",
            f"本次更新将从 {len(losses)} 份文档移除 {sum(n for _, n in losses)} 条来源记录。其他来源保留。\n"
            + "\n".join(f"{name[:42]} · {n} 条" for name, n in losses[:6])
            + ("\n……" if len(losses) > 6 else "")
            + "\n确认更新？选「否」可返回查看 － 项或跳过所选文档。",
            default=messagebox.NO,
        ):
            return
        if preview is not self.preview or self.target != self.project():
            return False
        try:
            self.lib.apply(self.target, self.preview, expected=self.preview_state)
        except StaleImport as ex:
            self.invalidate()
            self.info.config(text=str(ex))
            return False
        except (ValueError, sqlite3.Error) as ex:
            messagebox.showerror("未保存", str(ex))
            return False
        n = len(self.preview)
        self.preview = []
        self.refresh()
        self.info.config(
            text=f"已更新 {n} 份文档 · 双击右侧词条返回试打，或点击下方示例角色"
        )
        self.app.message("只保存提取的词条、来源标识和统计，不保存完整原文。")
        return True

    def refresh(self):
        if self.target and self.project() != self.target:
            self.stop.set()
            self.target = ""
            self.preview = []
            self.info.config(text="项目已切换，未提交的预览已取消。")
        self.apply_button.config(state="normal" if self.preview else "disabled")
        self.skip_button.config(state="normal" if self.preview else "disabled")
        self.files_view.delete(*self.files_view.get_children())
        self.pending = {d.key: d for d in self.preview}
        self.stats = {}
        self.list_state = self.lib.import_state(self.project())
        current = self.lib.list(self.project())
        self.hashes = {k: h for k, _, h, _, _ in current}
        if self.preview:
            for d in self.preview:
                self.stats[d.key] = dict(d.stats)
                if d.filtered:
                    self.stats[d.key]["过滤行数"] = d.filtered
                marker = "替换" if d.key in self.hashes else "新增"
                self.files_view.insert(
                    "", "end", iid=d.key, values=(marker + " · " + d.name, len(d.terms))
                )
        else:
            for key, name, h, stats, n in current:
                self.stats[key] = json.loads(stats)
                self.files_view.insert("", "end", iid=key, values=(name, n))
        keys = self.files_view.get_children()
        if keys:
            self.files_view.selection_set(
                self.selected if self.selected in keys else keys[0]
            )
        self.show()

    def show(self, *_):
        sel = self.files_view.selection()
        self.words.delete(*self.words.get_children())
        self.entries = []
        if not sel:
            self.summary.config(
                text="还没有文档。可选「示例剧本」体验两名角色的选词差异。"
            )
            return
        k = self.selected = sel[0]
        p = self.project()
        d = self.pending.get(k)
        self.entries = d.terms if d else self.lib.rows(p, k)
        previous = None
        if d and k in self.preview_state.known:
            old = self.lib.rows(p, k)
            previous = {row[:3] for row in old}
            for index, (py, w, role, kind, count) in enumerate(
                self.removed_rows(d, old)
            ):
                self.words.insert(
                    "",
                    "end",
                    iid=f"removed-{index}",
                    values=("－ " + w, py, role or "通用", kind, count),
                )
        links = self.lib.links(p)
        for i, (py, w, r, kind, n) in enumerate(self.entries):
            self.words.insert(
                "",
                "end",
                iid=str(i),
                values=(
                    (
                        "＋ "
                        if previous is not None and (py, w, r) not in previous
                        else ""
                    )
                    + w
                    + (" ★" if (py, w) in links else ""),
                    py,
                    r or "通用",
                    kind,
                    n,
                ),
            )
        summary = " · ".join(f"{name} {count}" for name, count in self.stats[k].items())
        if previous is not None:
            proposed = {row[:3] for row in self.entries}
            summary = (
                f"新增 {len(proposed - previous)} · 移除 {len(previous - proposed)} · "
                + summary
            )
        fp = d.fingerprint if d else self.hashes[k]
        effective = {**self.hashes, **{x.key: x.fingerprint for x in self.preview}}
        if list(effective.values()).count(fp) > 1:
            summary += " · 重复内容，仅计一次"
        if not self.entries:
            summary += " · 0 词，更新将清除该文件旧贡献"
        self.summary.config(text=f"{k[:8]}   /   {summary}")

    def exclude(self):
        if not self.preview or not self.words.selection():
            return self.app.message("仅在确认更新前可排除词，请先选择右侧的一行。")
        if self.files_view.selection() != (self.selected,):
            return self.show()
        item = self.words.selection()[0]
        if item.startswith("removed-"):
            return self.app.message("该条已列为移除。若要保留原记录，请跳过所选文档。")
        _, word, *_ = self.entries[int(item)]
        d = self.pending[self.selected]
        d.terms = [row for row in d.terms if row[1] != word]
        self.refresh()
        self.app.message(
            "已从本次预览的当前文档排除「" + word + "」。重选并重新解析可复原。"
        )

    def ready(self):
        if self.preview or self.future:
            self.app.message("请先确认更新或取消预览")
            return False
        return True

    def remove(self):
        if not self.ready() or not self.files_view.selection():
            return
        target, key, expected = self.project(), self.selected, self.list_state
        if messagebox.askyesno(
            "移除文档", "移除所选文档的学习记录？原文件与其他来源不变。"
        ):
            try:
                if target != self.project():
                    raise StaleImport("项目已变化，未移除文档。")
                self.lib.remove(target, key, expected=expected)
            except (StaleImport, sqlite3.Error) as ex:
                self.refresh()
                self.info.config(text=str(ex))
                return
            self.refresh()
            self.info.config(text="已移除该来源")

    def share(self):
        if not self.ready():
            return
        if not self.words.selection():
            return self.app.message("请先选中右侧词条")
        py, w, role, kind, _ = self.entries[int(self.words.selection()[0])]
        if (role or kind == "口癖") and (py, w) not in self.lib.links(self.project()):
            return self.app.message("角色口癖只能在原项目中使用。")
        try:
            on = self.lib.share(self.project(), py, w)
        except ValueError as exc:
            return self.app.message(str(exc))
        self.show()
        self.app.message(
            "已向所有项目共享这个词，不共享角色上下文" if on else "已取消共享"
        )

    def try_word(self):
        if not self.ready():
            return
        if not self.words.selection():
            return self.app.message("请先选中右侧词条")
        py, _, role, *_ = self.entries[int(self.words.selection()[0])]
        self.try_role(role, py)

    def try_role(self, role, py="yiyi"):
        if not self.ready():
            return
        self.app.tabs.select(0)
        self.app.example(role + "：" if role else "", py, False)
        self.app.r.after_idle(self.app.box.focus_set)

    def route(self, choices):
        if len(choices) == 1:
            self.app.project.set(choices[0])
            self.info.config(
                text="已定位到项目「" + choices[0] + "」 · 可用右上角项目框手动纠正"
            )
        elif choices:
            self.info.config(
                text="同一文档属于多个项目，请从右上角选择：" + "、".join(choices)[:48]
            )
        else:
            self.info.config(text="未找到关联，保持当前项目")

    def locate(self):
        if not self.ready():
            return
        path = filedialog.askopenfilename(filetypes=TYPES)
        if path:
            self.route(self.lib.resolve(key=file_id(path)))

    def bind(self, on):
        try:
            self.lib.bind(self.exe.get(), field(self.project()) if on else "")
        except ValueError as ex:
            return self.app.message(str(ex))
        self.app.message(
            "已关联 · 可输入同一程序名模拟项目切换" if on else "已解除关联"
        )

    def capture(self):
        if self.detect:
            self.app.r.after_cancel(self.detect)
            self.detect = None
            self.app.message("已取消识别")
        elif self.ready():
            self.app.message(
                "请在 3 秒内切换到目标窗口，仅读取这一次程序名。再次点击取消。"
            )
            self.detect = self.app.r.after(3000, self.detect_once)

    def detect_once(self):
        self.detect = None
        if self.future or self.preview:
            return
        try:
            self.exe.set(app_name())
        except OSError as ex:
            self.app.message("无法识别，请手填程序名：" + str(ex)[:48])
            return
        self.app.message("已识别 " + self.exe.get() + " · 未关联时可点击关联本项目")
        self.simulate()

    def simulate(self):
        if self.ready():
            self.route(self.lib.resolve(app=self.exe.get()))

    def close(self):
        self.stop.set()
        for handle in (self.detect, self.timer):
            if handle:
                self.app.r.after_cancel(handle)
        self.pool.shutdown(wait=True, cancel_futures=True)
