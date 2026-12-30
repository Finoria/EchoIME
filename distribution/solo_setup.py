"""Build a user-local Solo setup archive. Never invoke registration during tests."""

import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from build import HERE, ROOT, batch, copy, stage_native
from deploy import SOLO, digest, listing
from portable import build, regression
from solo_inventory import audit, extract_checked, verify_preview


def assemble(out, *, preview=False):
    out.mkdir()
    batch(
        out / "Echo.cmd",
        r'if not exist "%~dp0files\payload\runtime\pythonw.exe" (echo Please extract the entire ZIP first. & pause & exit /b 1)'
        + "\n"
        + r'start "" "%~dp0files\payload\runtime\pythonw.exe" -I -B -X utf8 "%~dp0files\setup_ui.py"',
    )
    copy(HERE / "SETUP-SOLO.txt", out / "使用说明.txt")
    out = out / "files"
    copy(HERE / "setup_ui.py", out / "setup_ui.py")
    build(out / "payload")
    stage_native(out, preview=preview)
    copy(HERE / "deploy.py", out / "deploy.py")


def exercise(package, full=False, *, preview=False, reference):
    with TemporaryDirectory() as temp:
        home = Path(temp)
        src = home / "解压 测试" / "Echo-Solo-Setup"
        extract_checked(package, src, reference)
        assert [p.name for p in src.glob("*.cmd")] == ["Echo.cmd"]
        src = src / "files"
        local = home / "用户 测试"
        env = dict(
            os.environ,
            LOCALAPPDATA=str(local),
            APPDATA=str(home / "roaming"),
            PYTHONPATH="ignored",
            PYTHONHOME="ignored",
        )
        root = local / "EchoIME-Solo"
        app = root / "app"
        sentinels = [
            local / "EchoIME/SoloTrial/projects.db",
            local / "EchoIME-Preview/data/memory.db",
        ]
        for path in sentinels:
            path.parent.mkdir(parents=True)
            path.write_bytes(b"synthetic")

        def invoke(name, refused=False):
            if name not in ("Setup", "Remove", "Check"):
                raise ValueError(name)
            r = subprocess.run(
                [
                    src / "payload/runtime/python.exe",
                    "-I",
                    "-B",
                    "-X",
                    "utf8",
                    src / "deploy.py",
                    {"Setup": "install", "Remove": "remove", "Check": "check"}[name],
                    "--solo",
                ],
                cwd=src,
                env=env,
                input=b" ",
                capture_output=True,
                timeout=150,
                check=False,
            )
            if refused:
                if not r.returncode or b"Unexpected or changed files" not in r.stderr:
                    raise RuntimeError(r.stderr)
            elif r.returncode:
                raise RuntimeError((r.stdout, r.stderr))
            print(name, "refused" if refused else "OK", flush=True)

        def window(mode):
            subprocess.run(
                [
                    src / "payload/runtime/python.exe",
                    "-I",
                    "-B",
                    "-X",
                    "utf8",
                    HERE / "test_setup_window.py",
                    src,
                    mode,
                    local,
                ],
                cwd=home,
                env=env,
                check=True,
                timeout=180,
            )

        window("install")
        assert (app / "Trial.cmd").is_file()
        invoke("Setup")
        # A valid older app must be replaced, with sibling data untouched.
        (app / "Start.cmd").write_bytes(b"older version")
        (app / SOLO).write_text(json.dumps(listing(app, SOLO)), encoding="ascii")
        invoke("Setup")
        assert (app / "Start.cmd").read_bytes() == (
            src / "payload/Start.cmd"
        ).read_bytes()
        if full:
            if preview:
                env["ECHO_TEST_SOLO_SOURCE"] = "1"
                for arch in ("x64", "x86"):
                    client = ROOT / "native/diagnostics/solo" / arch / "EchoTIP.dll"
                    verify_preview(arch, client.read_bytes())
                    verify_preview(
                        arch, (src / "native/bin" / arch / "EchoTIP.dll").read_bytes()
                    )
            regression(app, home, env)
        foreign = app / "unknown.txt"
        foreign.write_bytes(b"keep")
        invoke("Setup", True)
        invoke("Remove", True)
        assert foreign.read_bytes() == b"keep"
        foreign.unlink()
        window("remove")
        invoke("Remove")
        assert not app.exists() and not (root / "previous").exists()
        assert all(p.read_bytes() == b"synthetic" for p in sentinels)
        print(
            "PASS repeat install, upgrade, ownership guard, removal and separate data",
            flush=True,
        )


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    target = Path(sys.argv[1]).resolve()
    flags = sys.argv[2:]
    if set(flags) - {"--preview", "--test"}:
        raise ValueError("unknown build option")
    preview = "--preview" in flags
    if sys.version_info[:2] != (3, 12) or Path(sys.prefix).resolve() != ROOT / ".venv":
        raise RuntimeError("Use project Python")
    if "--test" in flags:
        audit(target, preview=preview)
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "Echo-Solo-Setup"
            assemble(out, preview=preview)
            exercise(target, full=True, preview=preview, reference=out)
    else:
        if target.exists():
            raise RuntimeError("Use project Python and a new target")
        with TemporaryDirectory(dir=target.parent) as tmp:
            out = Path(tmp) / "Echo-Solo-Setup"
            assemble(out, preview=preview)
            archive = out.with_suffix(".zip")
            with ZipFile(archive, "x", ZIP_DEFLATED, compresslevel=3) as z:
                for p in sorted(out.rglob("*")):
                    if p.is_file():
                        z.write(p, p.relative_to(tmp).as_posix())
            report = audit(archive, preview=preview)
            print("PASS package inventory", report["payload_verified"], flush=True)
            exercise(archive, full=True, preview=preview, reference=out)
            archive.rename(target)
        print(target, digest(target))
