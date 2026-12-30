"""Explicitly launched system trial. Never replaces an existing endpoint."""

import os
import sqlite3
import tkinter as tk
from contextlib import closing
from pathlib import Path
from time import monotonic
from tkinter import messagebox

from lab.build_solo import DATA

if __name__ == "__main__":
    os.environ["ProgramW6432"] = str(DATA / "empty-program-files")

from broker import acquire_host, close
from lab.solo_host import SoloHost
from lab.solo_projects import Projects, button, choose_storage
from memory import data_folder


def storage(local=False):
    if not local:
        return ":memory:"
    folder = Path(os.environ["LOCALAPPDATA"]) / "EchoIME" / "SoloTrial"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "projects.db"


def protections(db):
    # Only inherit protective settings. A read failure must not bypass them.
    if not db.exists():
        return False, ()
    with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)) as con:
        settings = dict(
            con.execute(
                "SELECT key,value FROM echo_settings WHERE key IN ('private','excluded')"
            )
        )
    return settings.get("private") == "1", tuple(
        settings.get("excluded", "").splitlines()
    )


def configure(
    host,
    excluded,
    private,
    context,
    names,
    technical,
    adaptive=False,
    train=False,
    expressions=False,
):
    # Publish the revision last. The broker applies learning consent on
    # that revision before it dispatches the first request, never afterward.
    if private:
        host.pause_fields += 1
    host.technical = technical and not private
    host.trial_names = names and not private
    host.set_context(context and not private, defer_policy=True)
    # Preserve revocation even if both toggle events arrive before a worker tick.
    if host.adaptive and (not adaptive or private):
        host.pause_feedback += 1
    if host.trial_train and (not train or private):
        host.pause_training += 1
    if host.expressions and (not expressions or private):
        host.pause_expressions += 1
    host.expressions = expressions and not private
    host.adaptive = adaptive and not private
    host.trial_train = train and not private
    host.policy.update(private, excluded, host.adaptive or host.expressions)


class Trial:
    def __init__(self, root, host, private, excluded):
        self.host = host
        self.excluded = excluded
        self.root = root
        root.title("Echo 回声拼音 · 独立引擎试用")
        bg = "#eff5f6"
        root.configure(bg=bg, padx=24, pady=20)

        def line(text, size=15, color="#40586a"):
            obj = tk.Label(
                root,
                text=text,
                bg=bg,
                fg=color,
                font=("Microsoft YaHei UI", -size),
                justify="left",
                anchor="w",
            )
            obj.pack(fill="x", pady=4)
            return obj

        line("Echo   /   独立引擎试用", 23, "#173548")
        self.status = line("正在启动本机服务…", 16, "#00695e")
        line("按 Win + 空格选择「Echo 回声拼音」，可在其他软件里试打。")
        self.local = host.path != ":memory:"
        line(
            "本地词库 · 词条明文保存。可在项目词库手动保存或载入模型。"
            if self.local
            else "临时词库 · 退出后清空所有试用数据。"
        )
        self.panel = None
        self.project_button = button(root, "项目词库", self.open_projects)
        self.project_button.pack(anchor="w", pady=6)
        self.scope_line = line("软件绑定可覆盖手选项目。切换聊天对象请手动选择。", 14)
        self.update_project()
        line(
            "不继承原版软件排除。下列改动仅本次有效。"
            if packaged()
            else f"沿用 {len(excluded)} 项软件排除。下列改动仅本次有效。"
        )
        self.flags = []
        self.controls = []
        for title in (
            "无痕模式（仅基础拼音）",
            "光标上下文（读取光标附近文字）",
            "自动记词（写入本地试用词库）"
            if self.local
            else "临时自动记词（仅本次试用）",
            "技术词优先",
            "自适应续写（仅本次，按采纳情况调整长度和时机）",
            "个人排序训练（仅本次，空闲时学习选词偏好）",
            "常用表达偏好（仅本次，统计内置说法，如谢谢您）",
        ):
            flag = tk.BooleanVar(root, False)
            control = tk.Checkbutton(
                root,
                text=title,
                variable=flag,
                bg=bg,
                activebackground=bg,
                font=("Microsoft YaHei UI", -15),
                command=self.apply,
            )
            control.pack(anchor="w", pady=3)
            self.flags.append(flag)
            self.controls.append(control)
        line("训练样本仅存内存，含拼音、候选评分及词语和前文末 2 / 4 字的摘要。", 14)
        self.learn_line = line(
            "关闭开关或退出会清空对应内存数据，保留手动保存的模型和词库。", 14
        )
        self.flags[0].set(private)
        self.apply()
        line("返回双模型时，先退出试用，再打开桌面「Echo 回声拼音」。")
        tk.Button(
            root,
            text="退出试用",
            command=root.destroy,
            bg="#00695e",
            fg="white",
            relief="flat",
            font=("Microsoft YaHei UI", -15),
            pady=7,
        ).pack(fill="x", pady=(12, 0))

    def update_project(self):
        route = self.host.route
        suffix = (
            f" / {route.person} · {route.allowed}"
            if getattr(route, "person", "")
            else ""
        )
        self.project_button.configure(
            state="normal"
            if self.host.ready.is_set() and not self.host.policy.private
            else "disabled",
            text="项目词库   ·   " + route.project + suffix
            if not self.host.policy.private
            else "项目词库   ·   无痕中已停用",
        )

        last = self.host.last_scope
        text = "软件绑定可覆盖手选项目。切换聊天对象请手动选择。"
        if self.host.policy.private:
            text = "无痕模式下不使用项目词或对象私有词。"
        elif last and last[3] == self.host.policy.version and monotonic() - last[0] < 5:
            who = route.person if last[2] and last[2] == route.space else "项目通用"
            text = f"最近一次选词范围    {last[1]} / {who}"
        self.scope_line.configure(text=text)

    def open_projects(self):
        if self.host.policy.private or not self.host.ready.is_set():
            return
        if self.panel and self.panel.winfo_exists():
            self.panel.lift()
        else:
            self.panel = Projects(self)

    def apply(self):
        if self.flags[0].get():
            for flag in self.flags[4:]:
                flag.set(False)
        configure(self.host, self.excluded, *(v.get() for v in self.flags))
        private = self.flags[0].get()
        self.learn_line.configure(
            text="关闭开关或退出会清空对应内存数据，保留手动保存的模型和词库。"
        )
        if private and self.panel and self.panel.winfo_exists():
            self.panel.destroy()
        self.update_project()
        for c in self.controls[1:]:
            c.configure(state="disabled" if private else "normal")

    def check(self):
        if self.host.error or self.host.stop.is_set():
            messagebox.showerror(
                "Echo 试用",
                "服务已停止。请重新打开原版 Echo。\n" + self.host.error,
                parent=self.root,
            )
            self.root.destroy()
            return
        if self.host.ready.is_set():
            self.update_project()
            self.status.configure(text="●  已就绪   ·   雾凇词库 + 水杉 8M")
            details = []
            if self.host.expressions:
                details.append(
                    "仅统计主动选中的内置整词，含翻页选词。连续选 3 次可影响 Tab。关闭即清空。"
                )
            if self.host.adaptive:
                details.append("最近一次续写策略 · " + self.host.pace_status)
            if self.host.trial_train:
                details.append(
                    "手选范围 · "
                    + (self.host.learn_error or self.host.learn_status or "等待样本")
                )
            self.learn_line.configure(
                text="\n".join(details)
                if details
                else "关闭开关或退出会清空对应内存数据，保留手动保存的模型和词库。"
            )
        self.root.after(500, self.check)


def packaged():
    return (Path(__file__).resolve().parents[1] / "Solo.manifest").is_file()


def main():
    handle = acquire_host()
    if handle is None:
        messagebox.showinfo(
            "Echo 独立引擎试用",
            "Echo 正在运行，未切换引擎。\n请先切到其他输入法并正常退出当前 Echo，再打开试用入口。",
        )
        return
    try:
        root = tk.Tk()
        mode = choose_storage(root, packaged=packaged())
        if mode == "cancel":
            root.destroy()
            return
        if packaged():
            private, excluded = True, ()
            messagebox.showinfo(
                "Echo 独立版 · 无痕已开启",
                "独立包不会查找旧数据库，也不会继承原版的软件排除规则。\n"
                "本次已开启无痕。需要项目词库或续写时，请在试用窗口手动取消勾选「无痕」。",
                parent=root,
            )
        else:
            private, excluded = protections(data_folder() / "memory.db")
        host = SoloHost(storage(mode == "local"))
        ui = Trial(root, host, private, excluded)
        host.start()
        try:
            root.after(100, ui.check)
            root.mainloop()
        finally:
            host.shutdown()
    finally:
        close(handle)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, sqlite3.Error, ValueError) as exc:
        messagebox.showerror(
            "Echo 独立引擎试用", "无法安全启动试用，请打开原版 Echo。\n" + str(exc)
        )
