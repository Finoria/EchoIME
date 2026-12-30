"""Local Solo setup window. Only explicit actions can install, register or launch."""

import os
import subprocess
import sys
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tkinter import messagebox, ttk

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import deploy

BG = "#edf3ef"
INK = "#153239"
TEAL = "#00685d"
MUTED = "#496369"
PALE = "#e1efea"
FONT = "Microsoft YaHei UI"
BUSY = {
    "restore": "正在核对并恢复上次安装…",
    "scan": "正在检查安装状态…",
    "check": "正在校验文件并测试拼音、模型和续写…",
    "install": "正在校验、复制并试运行，完成前请勿关闭窗口…",
    "remove": "正在核对并卸载独立版应用…",
    "register": "请确认 Windows 管理员提示，正在等待注册结果…",
    "preview": "正在打开试打窗口…",
    "trial": "正在检查并启动系统试用…",
}
DONE = {
    "restore": "已恢复上一版应用。未启动服务，词库和注册保持不变。",
    "scan": "可先试打，输入 wojt 后按空格，试试「我今天」。",
    "check": "安装包自检通过。拼音、续写和本地模型工作正常。",
    "install": "应用已安装。可试打，也可以设置系统输入。",
    "remove": "应用已卸载。共享输入组件和用户词库已保留。",
    "register": "已完成注册检查。请手动启动系统试用。",
    "preview": "已请求打开试打窗口。按 Tab 可以逐段补全。",
    "trial": "请在试用窗口选择词库。其他 Echo 正在运行时不会接管。",
}


class Backend:
    def __init__(self):
        self.src = HERE / "payload"
        self.app = Path(os.environ["LOCALAPPDATA"]) / "EchoIME-Solo/app"
        self.shell = (
            Path(os.environ["SystemRoot"])
            / "System32/WindowsPowerShell/v1.0/powershell.exe"
        )

    def native(self, action):
        if action not in ("Probe", "Install"):
            raise ValueError(action)
        args = [
            self.shell,
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            HERE / "native/setup.ps1",
            "-Action",
            action,
        ]
        if action == "Install":
            args.append("-FreshOnly")
        return subprocess.run(
            args,
            cwd=HERE,
            # Do not inherit PowerShell 7 modules in Windows PowerShell 5.1.
            env=dict(os.environ, PSModulePath=str(self.shell.parent / "Modules")),
            capture_output=True,
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=15 if action == "Probe" else None,
        )

    def scan(self):
        state = "missing"
        previous = self.app.parent / "previous"
        if previous.exists() or previous.is_symlink() or previous.is_junction():
            try:
                deploy.regular(self.app.parent)
                deploy.regular(self.app)
                deploy.verify(previous, deploy.SOLO)
                state = "damaged" if self.app.exists() else "recoverable"
            except (ValueError, OSError):
                state = "damaged"
        elif self.app.exists() or self.app.is_symlink() or self.app.is_junction():
            try:
                deploy.regular(self.app.parent)
                files = deploy.verify(self.app, deploy.SOLO)
                state = (
                    "current"
                    if files == deploy.verify(self.src, deploy.SOLO)
                    else "different"
                )
            except (ValueError, OSError):
                state = "damaged"
        try:
            result = self.native("Probe")
            if not result.returncode:
                for kind in ("Shared", "Fresh", "Conflict"):
                    if b"Echo registration: " + kind.encode() in result.stdout:
                        return state, kind
        except (OSError, subprocess.TimeoutExpired):
            pass
        return state, "Unknown"

    def perform(self, action):
        if action == "scan":
            return
        if action in ("check", "install", "remove", "restore"):
            result = subprocess.run(
                [
                    self.src / "runtime/python.exe",
                    "-I",
                    "-B",
                    "-X",
                    "utf8",
                    HERE / "deploy.py",
                    action,
                    "--solo",
                ],
                cwd=HERE,
                check=False,
                capture_output=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            if result.returncode:
                if b"Final check failed" in result.stderr:
                    raise RuntimeError("安装后检查失败，已撤回新版。副本保留在安装目录的 failed- 文件夹。")
                if (
                    b"Close Echo" in result.stderr
                    or b"PermissionError" in result.stderr
                ):
                    raise RuntimeError("请先退出独立版和试打窗口，检查目录权限后重试。")
                if b"Unexpected or changed" in result.stderr:
                    raise RuntimeError(
                        "检测到额外或改动过的文件。请先备份，再检查目录。"
                    )
                raise RuntimeError(
                    "操作未完成。请检查剩余空间，并将整个安装包重新解压到空目录。"
                )
            return
        if action == "preview":
            folder = self.src
        elif action in ("trial", "register"):
            installed, component = self.scan()
            if installed != "current":
                raise RuntimeError("应用状态已变化，请重新检查安装。")
            if action == "register":
                if component != "Fresh" or self.native("Install").returncode:
                    raise RuntimeError("注册取消或未成功。仍可使用独立试打。")
                return
            if component != "Shared":
                raise RuntimeError("未检测到匹配的系统组件。请刷新状态。")
            folder = self.app
        else:
            raise ValueError(action)
        subprocess.Popen(
            [
                folder / "runtime/pythonw.exe",
                "-I",
                "-B",
                "-X",
                "utf8",
                folder / "solo_entry.py",
                action,
            ],
            cwd=folder,
        )


class Setup:
    def __init__(self, root, backend):
        self.root = root
        self.backend = backend
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.busy = False
        self.state = "missing"
        self.component = "Unknown"
        self.buttons = {}
        root.title("Echo 回声拼音 · 独立版安装助手")
        root.configure(bg=BG)
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self.close)
        body = tk.Frame(root, bg=BG, padx=28, pady=22)
        body.pack()
        header = tk.Frame(body, bg=BG)
        header.pack(fill="x")
        self.label(header, "ECHO    /    回声拼音", 15, TEAL, True).pack(side="left")
        self.label(header, "Windows x64    ·    本机预览", 13, MUTED).pack(side="right")
        self.label(body, "独立版安装助手", 28, INK, True).pack(anchor="w", pady=(12, 4))
        self.label(
            body,
            "离线拼音与续写   ·   雾凇词库 + 水杉 8M   ·   保留现有输入法",
            14,
            MUTED,
        ).pack(anchor="w", pady=(0, 16))
        self.row(
            body,
            "独立试打",
            "无需安装。只在试打窗口输入，不接管系统。",
            "preview",
            "立即试打",
        )
        self.app_note = self.row(
            body, "安装应用", "正在检查本机版本…", "install", "安装应用"
        )
        self.system_note = self.row(
            body, "系统输入", "正在检查 Windows 组件…", "trial", "启动试用"
        )
        self.progress = ttk.Progressbar(body, mode="indeterminate", length=590)
        self.progress.pack(fill="x", pady=(12, 8))
        self.status = self.label(body, "", 14, TEAL)
        self.status.configure(wraplength=586, height=2, justify="left", anchor="w")
        self.status.pack(fill="x")
        footer = tk.Frame(body, bg=BG)
        footer.pack(fill="x", pady=(8, 0))
        for key, title in (
            ("check", "安装包自检"),
            ("scan", "刷新状态"),
            ("remove", "卸载应用"),
        ):
            self.button(footer, key, title, False).pack(
                side="right" if key == "remove" else "left", padx=3
            )
        self.start("scan")

    def label(self, parent, text, size, color, bold=False):
        return tk.Label(
            parent,
            text=text,
            font=(FONT, -size, "bold" if bold else "normal"),
            bg=parent["bg"],
            fg=color,
            bd=0,
            padx=0,
            pady=0,
        )

    def button(self, parent, key, title, primary):
        b = tk.Button(
            parent,
            text=title,
            width=10,
            font=(FONT, -14),
            relief="flat",
            bd=0,
            bg=TEAL if primary else PALE,
            fg="white" if primary else INK,
            activebackground="#b7ddd3",
            activeforeground=INK,
            disabledforeground="#87aaa4" if primary else "#748b88",
            cursor="hand2",
            pady=8,
            command=lambda: self.start(key),
        )
        self.buttons[key] = b
        return b

    def row(self, parent, title, note, key, action):
        box = tk.Frame(parent, bg="white", padx=18, pady=12)
        box.pack(fill="x", pady=3)
        self.button(box, key, action, True).pack(side="right", padx=(10, 0))
        self.label(box, title, 17, INK, True).pack(anchor="w")
        label = self.label(box, note, 14, MUTED)
        label.configure(height=2, wraplength=410, justify="left", anchor="w")
        label.pack(anchor="w", pady=(4, 0))
        return label

    def refresh(self):
        current = self.state == "current"
        app, desc = {
            "recoverable": ("恢复上一版", "更新中断，已找到完整的上一版。可先恢复，再更新。"),
            "missing": ("安装应用", "安装到当前用户目录，不需要管理员权限。"),
            "current": ("已安装", "已安装此版本。卸载时保留共享组件和词库。"),
            "different": ("更换版本", "已安装其他版本。可用此包替换，请先退出独立版。"),
            "damaged": ("需检查", "文件不完整或有额外文件。请先备份并检查安装目录。"),
        }[self.state]
        self.app_note.config(text=desc)
        self.buttons["install"].config(text=app)
        system, detail = {
            "Shared": (
                "启动试用",
                "已检测到共享组件。每次默认无痕，不继承旧软件排除。",
            ),
            "Fresh": ("注册组件", "首次使用需管理员确认。注册后可在其他软件输入。"),
            "Conflict": ("暂不可用", "现有组件版本不同或注册不完整。已保留原配置。"),
            "Unknown": ("暂不可用", "无法确认系统组件。请刷新状态，仍可独立试打。"),
        }[self.component]
        self.system_note.config(
            text=detail
            if current
            else "安装此版本后可设置系统输入。默认无痕，不继承旧软件排除。"
        )
        self.buttons["trial"].config(text=system if current else "请先安装")
        enabled = {"scan", "preview", "check"}
        if self.state in ("missing", "different", "recoverable"):
            enabled.add("install")
        if self.state in ("current", "different"):
            enabled.add("remove")
        if current and self.component in ("Shared", "Fresh"):
            enabled.add("trial")
        for key, b in self.buttons.items():
            b.config(state="normal" if key in enabled else "disabled")

    def start(self, key):
        if self.busy:
            return
        if key == "trial" and self.component == "Fresh":
            key = "register"
        if key == "install" and self.state == "recoverable":
            key = "restore"
        warning = {
            "restore": "恢复上次更新前的应用？不会启动服务、修改词库或注册输入法。",
            "register": "将为 Windows 注册共享输入组件，系统会请求管理员权限。卸载应用时会保留共享组件。继续吗？",
            "remove": "请先退出独立版。只卸载应用，保留词库、共享组件和其他 Echo 版本。继续吗？",
        }.get(key)
        if key == "install" and self.state == "different":
            warning = "当前版本与安装包不同，替换后可能回到旧版。确认使用本包版本吗？"
        if warning and not messagebox.askyesno(
            "Echo 回声拼音", warning, parent=self.root, default="no"
        ):
            return
        self.busy = True
        for b in self.buttons.values():
            b.config(state="disabled")
        self.status.config(text=BUSY[key], fg=TEAL)
        self.progress.start(12)
        future = self.pool.submit(self.work, key)
        self.root.after(60, self.poll, key, future)

    def work(self, key):
        error = ""
        try:
            self.backend.perform(key)
        except RuntimeError as exc:
            error = str(exc)
        except (OSError, subprocess.SubprocessError):
            error = "操作未完成。请检查安装文件和访问权限。"
        return self.backend.scan(), error

    def poll(self, key, future):
        if not future.done():
            self.root.after(60, self.poll, key, future)
            return
        self.progress.stop()
        self.busy = False
        try:
            (self.state, self.component), error = future.result()
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
            self.state, self.component = "damaged", "Unknown"
            error = "无法确认当前状态。请检查文件后刷新。"
        self.status.config(text=error or DONE[key], fg="#99371f" if error else TEAL)
        self.refresh()

    def close(self):
        if self.busy:
            self.root.bell()
            return
        self.pool.shutdown(wait=False)
        self.root.destroy()


if __name__ == "__main__":
    window = tk.Tk()
    Setup(window, Backend())
    window.mainloop()
