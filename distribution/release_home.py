"""Installed Solo launcher. Only a button click may change TSF registration."""
import os
import subprocess
import sys
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tkinter import messagebox, ttk

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import component_status
import solo_entry


def native(action):
    if action not in ("Install", "Remove"):
        raise ValueError(action)
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    return subprocess.run(
        [shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
         "-File", ROOT / "native/setup.ps1", "-Action", action],
        cwd=ROOT, env=dict(os.environ, PSModulePath=str(shell.parent / "Modules")),
        creationflags=subprocess.CREATE_NO_WINDOW, capture_output=True,
    ).returncode


def owned():
    marker = Path(os.environ["ProgramW6432"]) / "EchoIME/0.9.0.1/Solo-r168.marker"
    return marker.is_file() and marker.read_bytes() == b"EchoIME-Solo-r168"


def remove_component():
    if not owned() or component_status.probe(ROOT) != "Shared":
        return True
    answer = messagebox.askyesnocancel(
        "卸载 Echo 回声拼音",
        "同时移除此版本注册的 Windows 输入组件吗？需要管理员确认。\n\n"
        "如果其他 Echo 版本也在使用，请选「否」保留组件。\n"
        "选「是」前，请先切到其他输入法，退出 Echo。已打开的应用可能需要重启。",
        default="no",
    )
    if answer is None:
        return False
    if answer and native("Remove"):
        messagebox.showerror("Echo", "移除取消或未完成。已保留应用，请检查系统组件状态。")
        return False
    return True


def launch(mode):
    if mode not in ("preview", "trial"):
        raise ValueError(mode)
    subprocess.Popen([ROOT / "runtime/pythonw.exe", "-I", "-B", "-X", "utf8",
                      ROOT / "solo_entry.py", mode], cwd=ROOT)


class Home:
    def __init__(self, root):
        self.root = root
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.busy = False
        root.title("Echo 回声拼音 · 独立版")
        root.iconbitmap(str(ROOT / "icons/echo.ico"))
        root.configure(bg="#edf3ef", padx=28, pady=22)
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self.close)

        def label(parent, text, size, color="#18383b", bold=False):
            widget = tk.Label(parent, text=text, bg=parent["bg"], fg=color,
                              font=("Microsoft YaHei UI", -size, "bold" if bold else "normal"),
                              wraplength=480, justify="left", anchor="w")
            widget.pack(fill="x", pady=2)
            return widget

        def row(title, note, caption, command):
            card = tk.Frame(root, bg="white", padx=16, pady=14)
            card.pack(fill="x", pady=5)
            button = tk.Button(card, text=caption, command=command, relief="flat",
                               font=("Microsoft YaHei UI", -15), bg="#00685d",
                               fg="white", activebackground="#b7ddd3", width=11, pady=8)
            button.pack(side="right", padx=(16, 0))
            label(card, title, 18, bold=True)
            tip = label(card, note, 14, "#496369")
            tip.configure(wraplength=345, height=2)
            return button, tip

        label(root, "ECHO    /    独立版    r168 Beta 1", 14, "#00685d")
        label(root, "回声拼音", 28, bold=True)
        self.preview, _ = row("先试一句", "输入 wojt 后按空格，试试「我今天」。\n试打窗口关闭后清空本次记忆。", "打开试打", lambda: self.run("preview"))
        self.system, self.tip = row("在其他软件里输入", "正在检查 Windows 输入组件…", "检查中", self.system_click)
        label(root, "系统输入每次默认无痕。要用续写，请在启动后手动关闭无痕。", 14)
        self.progress = ttk.Progressbar(root, mode="indeterminate", length=510)
        self.progress.pack(fill="x", pady=9)
        self.status = label(root, "", 14, "#00685d")
        self.status.configure(height=2)
        bottom = tk.Frame(root, bg=root["bg"])
        bottom.pack(fill="x")
        self.refresh = tk.Button(bottom, text="刷新状态", command=lambda: self.run("scan"))
        self.refresh.pack(side="left")
        tk.Button(bottom, text="使用说明", command=lambda: os.startfile(ROOT / "使用说明.txt")).pack(side="right")
        self.run("scan")

    def close(self):
        if self.busy:
            self.root.bell()
            return
        self.pool.shutdown(wait=False)
        self.root.destroy()

    def system_click(self):
        if self.state == "Fresh":
            if not messagebox.askyesno("启用系统输入", "将为 Windows 注册 Echo 组件，需要管理员确认。"
                                       "不会更改默认输入法。注册完成后，请点击「启动输入」。", default="no"):
                return
            self.run("register")
        elif self.state == "Shared":
            self.run("trial")

    @staticmethod
    def work(action):
        solo_entry.verify()
        if action == "preview":
            launch(action)
            return None, "已请求打开试打窗口。按 Tab 逐段接受补全。"
        state = component_status.probe(ROOT)
        if action == "register" and state == "Fresh":
            code = native("Install")
            state = component_status.probe(ROOT)
            if code or state != "Shared":
                return state, "注册取消或未完成。仍可试打，请检查 Windows 权限。"
            return state, "注册成功。点击「启动输入」，选择词库后按 Win + 空格。"
        if action == "trial" and state == "Shared":
            launch(action)
            return state, "请在新窗口选择词库。已有 Echo 运行时，请先正常退出旧版。"
        return state, "可随时打开试打窗口。关闭此页不会关闭已启动的输入服务。"

    def run(self, action):
        if self.busy:
            return
        self.busy = True
        for button in (self.preview, self.system, self.refresh):
            button.config(state="disabled")
        self.status.config(text="请确认 Windows 管理员提示…" if action == "register" else "正在核对文件…")
        self.progress.start(12)
        self.poll(self.pool.submit(self.work, action))

    def poll(self, job):
        if not job.done():
            self.root.after(60, self.poll, job)
            return
        self.progress.stop()
        self.busy = False
        self.refresh.config(state="normal")
        try:
            state, text = job.result()
        except Exception:
            self.status.config(text="文件检查或启动失败。请关闭 Echo，核对安装包后重新安装。")
            return
        self.state = state or self.state
        title, info = {
            "Fresh": ("注册组件", "首次使用需要管理员确认。注册后，再点击「启动输入」。"),
            "Shared": ("启动输入", "启动后选择临时或本地词库，再按 Win + 空格切换到 Echo。"),
            "Conflict": ("暂不可用", "已有其他版本或注册不完整。保留原配置，可用独立试打。"),
            "Unknown": ("暂不可用", "无法确认系统组件，请刷新状态。仍可使用试打窗口。"),
        }[self.state]
        self.tip.config(text=info)
        self.preview.config(state="normal")
        self.system.config(text=title, state="normal" if self.state in ("Fresh", "Shared") else "disabled")
        self.status.config(text=text)


if __name__ == "__main__":
    for name in ("TCL_LIBRARY", "TK_LIBRARY"):
        os.environ.pop(name, None)
    if sys.argv[1:] == ["--verify-only"]:
        solo_entry.verify()
        sys.exit(0)
    if sys.argv[1:] == ["--remove-component"]:
        solo_entry.verify()
        sys.exit(0 if remove_component() else 1)
    root = tk.Tk()
    Home(root)
    root.mainloop()
