"""Foreground executable lookup. No hooks or document access."""

import ctypes as c
from ctypes import wintypes as w
from pathlib import Path


def app_path(hwnd=None):
    user = c.WinDLL("user32", use_last_error=True)
    core = c.WinDLL("kernel32", use_last_error=True)
    user.GetForegroundWindow.restype = w.HWND
    user.GetWindowThreadProcessId.argtypes = [w.HWND, c.POINTER(w.DWORD)]
    core.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    core.OpenProcess.restype = w.HANDLE
    core.QueryFullProcessImageNameW.argtypes = [
        w.HANDLE,
        w.DWORD,
        w.LPWSTR,
        c.POINTER(w.DWORD),
    ]
    core.CloseHandle.argtypes = [w.HANDLE]
    window = hwnd if hwnd is not None else user.GetForegroundWindow()
    pid = w.DWORD()
    if not window or not user.GetWindowThreadProcessId(window, c.byref(pid)):
        raise OSError("找不到活动窗口")
    handle = core.OpenProcess(0x1000, False, pid)
    if not handle:
        raise c.WinError(c.get_last_error())
    try:
        name = c.create_unicode_buffer(32768)
        length = w.DWORD(len(name))
        if not core.QueryFullProcessImageNameW(handle, 0, name, c.byref(length)):
            raise c.WinError(c.get_last_error())
        return Path(name.value)
    finally:
        core.CloseHandle(handle)


def app_name(hwnd=None):
    return app_path(hwnd).name


def foreground():
    f = c.windll.user32.GetForegroundWindow
    f.restype = w.HWND
    return f()
