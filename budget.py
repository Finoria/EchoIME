"""Local load gate. No foreground window content, screenshots or input history."""

import ctypes as c
import time
from ctypes import wintypes as w


class LastInput(c.Structure):
    _fields_ = [("size", w.UINT), ("tick", w.DWORD)]


class Power(c.Structure):
    _fields_ = [
        ("ac", c.c_ubyte),
        ("battery", c.c_ubyte),
        ("percent", c.c_ubyte),
        ("saver", c.c_ubyte),
        ("remaining", w.DWORD),
        ("full", w.DWORD),
    ]


def reason(idle, ac, saver, busy, load):
    if not ac or saver:
        return "电池或节电模式"
    if busy:
        return "全屏、游戏或演示"
    if load is None or load >= 0.40:
        return "等待 CPU 空闲"
    if idle < 60:
        return "等待空闲 60 秒"
    return ""


class WindowsGate:
    def __init__(self):
        self.last = None
        self.load = None
        self.sampled = -10
        self.kernel = c.WinDLL("kernel32")
        self.shell = c.WinDLL("shell32")
        self.user = c.WinDLL("user32")
        self.kernel.GetTickCount.restype = w.DWORD

    def __call__(self):
        k = self.kernel
        now = time.monotonic()
        li = LastInput(c.sizeof(LastInput), 0)
        ps = Power()
        state = c.c_int()
        if (
            not (
                self.user.GetLastInputInfo(c.byref(li))
                and k.GetSystemPowerStatus(c.byref(ps))
            )
            or self.shell.SHQueryUserNotificationState(c.byref(state)) != 0
        ):
            return "系统状态未知"
        if now - self.sampled > 0.4:
            ts = [c.c_ulonglong() for _ in range(3)]
            if not k.GetSystemTimes(*(c.byref(t) for t in ts)):
                return "系统负载未知"
            idle, system, user = [t.value for t in ts]
            total = system + user
            if self.last and total > self.last[0]:
                self.load = 1 - (idle - self.last[1]) / (total - self.last[0])
            self.last = (total, idle)
            self.sampled = now
        return reason(
            ((k.GetTickCount() - li.tick) & 0xFFFFFFFF) / 1000,
            ps.ac == 1,
            ps.saver != 0,
            state.value in (2, 3, 4, 7),
            self.load,
        )


class Paused(Exception):
    pass


class Throttle:
    """Cooperative budget of 5% of one logical core. Recheck during each sleep."""

    def __init__(self, gate, abort, rate=0.05):
        self.gate = gate
        self.abort = abort
        self.rate = rate
        self.start = time.perf_counter()
        self.work = 0.0
        self.resumed = self.start

    def __call__(self):
        # Thread CPU clocks can tick in 15.6 ms increments on Windows. Count
        # elapsed active time (including any scheduler delay) conservatively.
        while True:
            if self.abort.is_set() or self.gate():
                raise Paused()
            now = time.perf_counter()
            self.work += now - self.resumed
            self.resumed = now
            delay = self.work / self.rate - (now - self.start)
            if delay <= 0.00025:
                return
            self.abort.wait(min(0.1, delay))
            self.resumed = time.perf_counter()
