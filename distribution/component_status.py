"""Report machine registration separately from dual-model package health."""

import os
import re
import subprocess
from pathlib import Path

MESSAGES = {
    "Shared": "本机注册的 32 位和 64 位组件均与此包匹配。已打开的软件可能仍在使用旧组件。",
    "Fresh": "未发现已有注册。仅安装程序不会启用系统输入组件。",
    "Conflict": "现有组件版本不同或注册不完整。请保留原配置，不能用当前系统输入验证此包的新功能。",
    "Unknown": "未能确认系统组件状态。请勿据此判断新版已生效，也不要重复注册。",
}


def probe(base):
    script = base / "native/setup.ps1"
    shell = (
        Path(os.environ["SystemRoot"])
        / "System32/WindowsPowerShell/v1.0/powershell.exe"
    )
    try:
        result = subprocess.run(
            [
                shell,
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                script,
                "-Action",
                "Probe",
            ],
            cwd=base,
            env=dict(os.environ, PSModulePath=str(shell.parent / "Modules")),
            capture_output=True,
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        return "Unknown"
    if result.returncode:
        return "Unknown"
    for state in ("Shared", "Fresh", "Conflict"):
        if result.stdout.strip() == b"Echo registration: " + state.encode():
            return state
    return "Unknown"


def describe(base):
    data = (base / "native/setup.ps1").read_text(encoding="utf8")
    versions = re.findall(
        r"(?m)^\$version=Join-Path \$root '([0-9]+\.[0-9]+\.[0-9]+)'$", data
    )
    if len(versions) != 1:
        raise ValueError("Cannot identify bundled component version")
    state = probe(base)
    return f"Echo native {versions[0]} / {state}\n{MESSAGES[state]}\n本次只读检查未更改系统注册。"


if __name__ == "__main__":
    print(describe(Path(__file__).resolve().parent))
