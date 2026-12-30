"""Exercise the extracted setup UI. Never start a real host or register components."""

import os
import sys
import time
import tkinter as tk
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch


def exercise(src, mode, local):
    if (
        local != Path(os.environ["LOCALAPPDATA"])
        or src.parents[2] != local.parent
        or Path(sys.prefix) != src / "payload/runtime"
        or local.name != "用户 测试"
    ):
        raise RuntimeError("Requires isolated package test")
    sys.path.insert(0, str(src))
    import setup_ui as ui

    print("Opening setup window", mode, flush=True)
    root = tk.Tk()
    root.withdraw()
    backend = ui.Backend()

    def probe(action):
        assert action == "Probe"
        return CompletedProcess([], 0, b"Echo registration: Shared")

    if mode == "install":
        result = backend.native("Probe")
        print("Read-only probe", result.returncode, result.stdout[:100], flush=True)
        assert b"Get-FileHash" not in result.stderr
    backend.native = probe
    window = ui.Setup(root, backend)

    def wait():
        deadline = time.monotonic() + 120
        while window.busy:
            root.update()
            if time.monotonic() > deadline:
                raise TimeoutError("window")
            time.sleep(0.02)
        root.update_idletasks()
        assert window.status["fg"] == ui.TEAL, window.status["text"]

    def click(name):
        print("Testing", name, flush=True)
        btn = window.buttons[name]
        assert btn["state"] == "normal", name
        btn.invoke()
        if window.busy:
            assert all(b["state"] == "disabled" for b in window.buttons.values())
        wait()

    wait()
    if mode == "install":
        assert window.state == "missing"
        assert window.buttons["trial"]["state"] == "disabled"
        with patch.object(ui.subprocess, "Popen") as launch:
            click("preview")
            assert launch.call_args.args[0][-1] == "preview"
        click("check")
        assert not backend.app.exists()
        click("install")
        assert window.state == "current"
        with patch.object(ui.subprocess, "Popen") as launch:
            click("trial")
            assert launch.call_args.args[0][-1] == "trial"
        for component in ("Conflict", "Unknown"):
            window.component = component
            window.refresh()
            assert window.buttons["trial"]["state"] == "disabled"
        window.component = "Fresh"
        window.refresh()
        with patch.object(ui.messagebox, "askyesno", return_value=False) as ask:
            click("trial")
            ask.assert_called_once()
            assert window.component == "Fresh"
        previous = backend.app.parent / "previous"
        backend.app.rename(previous)
        click("scan")
        assert window.state == "recoverable"
        assert window.buttons["install"]["text"] == "恢复上一版"
        with patch.object(ui.messagebox, "askyesno", return_value=False):
            click("install")
            assert previous.exists() and not backend.app.exists()
        with patch.object(ui.messagebox, "askyesno", return_value=True):
            click("install")
            assert not previous.exists() and window.state == "current"
        print("PASS interrupted update, cancelled recovery and confirmed restore")
        print(
            "PASS window preview, check, install, simulated launch and component guards"
        )
    elif mode == "remove":
        assert window.state == "current"
        with patch.object(ui.messagebox, "askyesno", return_value=False):
            click("remove")
            assert backend.app.exists()
        with patch.object(ui.messagebox, "askyesno", return_value=True):
            click("remove")
            assert not backend.app.exists() and window.state == "missing"
        print("PASS window uninstall cancelled and confirmed")
    else:
        raise ValueError(mode)
    window.close()


if __name__ == "__main__":
    exercise(Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]))
