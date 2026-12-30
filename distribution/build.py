"""Build only from allowlisted files. Run with .venv/Scripts/python.exe."""

import argparse
import json
import shutil
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from deploy import MARK, digest, listing, verify
from solo_inventory import PREVIEW_VERSION, preview_script, verify_preview

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SOURCES = [
    "activity",
    "actor_review",
    "adapt",
    "broker",
    "budget",
    "cassotis",
    "center",
    "completion",
    "dashboard",
    "decoder",
    "docui",
    "drama",
    "drama_ui",
    "echo_dual",
    "explain",
    "expression",
    "expression_ui",
    "extract",
    "feedback",
    "feedback_ui",
    "foreground",
    "habits",
    "history_import",
    "history_ui",
    "layers",
    "learning",
    "library",
    "memory",
    "mini",
    "pipeline",
    "predict",
    "recall",
    "scenes",
    "sensitive",
    "spaces",
    "transfers",
    "voice",
    "voice_ui",
    "wording",
    "wording_follow",
    "wording_ui",
    "lab/expand",
    "lab/models",
]
ICONS = [
    f"icons/{name}.{fmt}" for name in ("echo", "echo-preview") for fmt in ("ico", "png")
]
NATIVE = [
    "native/bin/x64/EchoTIP.dll",
    "native/bin/x86/EchoTIP.dll",
    "native/bin/x64/SceneReader.exe",
    "native/setup.ps1",
]


def copy(src, dst):
    dst.parent.mkdir(exist_ok=True, parents=True)
    shutil.copyfile(src, dst)


def ignored(folder, names):
    return {
        n
        for n in names
        if n
        in {"__pycache__", "tests", "test", "site-packages", "idlelib", "ensurepip"}
        or n.endswith((".pyc", ".pyo"))
    }


def batch(file, lines):
    file.write_text(
        '@echo off\nsetlocal\ncd /d "%~dp0"\n' + lines + "\n",
        encoding="ascii",
        newline="\r\n",
    )


def bundle_runtime(app):
    for line in (app / "lab/SHA256SUMS").read_text().splitlines():
        value, name = line.split()
        if name.startswith("rerank-6x256.") and Path(name).name == name:
            f = Path(".venv/models") / name
            copy(ROOT / f, app / f)
            if digest(app / f) != value:
                raise ValueError(name)
    from echo_dual import verified_model

    meta = verified_model().session.get_modelmeta().custom_metadata_map
    desc = json.loads((app / ".venv/models/rerank-6x256.model.json").read_text("utf8"))
    if (
        not meta.get("attribution")
        or meta["attribution"] != desc["attribution"]
        or meta["license"] != "Apache-2.0"
    ):
        raise ValueError("Model notices")
    py = Path(sys.base_prefix)
    rt = app / "runtime"
    for name in [
        "python.exe",
        "pythonw.exe",
        "python3.dll",
        "python312.dll",
        "vcruntime140.dll",
        "vcruntime140_1.dll",
        "LICENSE.txt",
    ]:
        copy(py / name, rt / name)
    for name in ["DLLs", "Lib", "tcl"]:
        shutil.copytree(py / name, rt / name, ignore=ignored)
    sp = Path("Lib/site-packages")
    packages = ROOT / ".venv" / sp
    for name in [
        "flatbuffers",
        "numpy",
        "numpy.libs",
        "google/protobuf",
        "google/_upb",
        "onnxruntime",
        "packaging",
    ]:
        shutil.copytree(packages / name, rt / sp / name, ignore=ignored)
    for line in (app / "requirements-dual.txt").read_text().splitlines():
        name, version = line.split("==")
        info = f"{name}-{version}.dist-info"
        shutil.copytree(packages / info, rt / sp / info)
    copy(
        packages / "packaging-26.4.dist-info/licenses/LICENSE.APACHE",
        app / "Apache-2.0.txt",
    )


def stage_native(out, *, preview=False):
    for rel in [*NATIVE[:2], "native/setup.ps1"]:
        if not preview:
            copy(ROOT / rel, out / rel)
        elif rel == "native/setup.ps1":
            (out / rel).write_bytes(preview_script())
        else:
            arch = Path(rel).parent.name
            copy(ROOT / "native/diagnostics/solo" / arch / "EchoTIP.dll", out / rel)
            verify_preview(arch, (out / rel).read_bytes())
    for rel in NATIVE[:2]:
        if digest(out / rel).upper() not in (out / "native/setup.ps1").read_text():
            raise ValueError(rel)


def build(out, *, preview=False):
    if sys.version_info[:2] != (3, 12) or Path(sys.prefix).resolve() != ROOT / ".venv":
        raise RuntimeError("Use the project 3.12 virtual environment")
    app = out / "payload"
    for f in [x + ".py" for x in SOURCES] + [
        *ICONS,
        "echo.pyw",
        "示例剧本.md",
        "lab/SHA256SUMS",
        "requirements-dual.txt",
        "native/bin/x64/SceneReader.exe",
    ]:
        copy(ROOT / f, app / f)
    stage_native(app, preview=preview)
    bundle_runtime(app)
    for name in [
        "NOTICE-water.txt",
        "THIRD_PARTY.md",
        "check.py",
        "component_status.py",
    ]:
        copy(HERE / name, app / name)
    batch(
        app / "Host.cmd",
        r'start "" "%~dp0runtime\pythonw.exe" -E -s -B "%~dp0broker.py" --dual',
    )
    batch(
        app / "Fallback.cmd",
        r'start "" "%~dp0runtime\pythonw.exe" -E -s -B "%~dp0broker.py"',
    )
    for cmd, action in [("Register", "Install"), ("Unregister", "Remove")]:
        if preview and action == "Remove":
            continue
        batch(
            app / (cmd + ".cmd"),
            r""""%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0native\setup.ps1" -Action """
            + action
            + "\npause",
        )
    files = listing(app)
    if any(
        Path(p).suffix.lower() in {".db", ".sqlite", ".log", ".pyc", ".pth"}
        or len(p) > 190
        for p in files
    ):
        raise ValueError("Unexpected data or long path")
    (app / MARK).write_text(json.dumps(files, sort_keys=True), encoding="ascii")
    verify(app)
    copy(HERE / "deploy.py", out / "deploy.py")
    guide = HERE / "GUIDE.txt"
    if preview:
        text, marker, _ = guide.read_text(encoding="utf8").partition("\n7. ")
        if not marker:
            raise ValueError("Review preview removal instructions")
        (out / "使用说明.txt").write_text(
            f"输入组件 {PREVIEW_VERSION} 仅供全新环境预览。已有注册不会升级，仍使用原组件。\n"
            + text
            + "\n7. 本包不提供系统组件卸载入口。Remove.cmd 仅移除测试版程序。\n",
            encoding="utf8",
        )
    else:
        copy(guide, out / "使用说明.txt")
    batch(
        out / "Start.cmd",
        r'if not exist "%LOCALAPPDATA%\EchoIME-Preview\app\Host.cmd" (echo Run Setup.cmd first. & pause & exit /b 1)'
        + "\n"
        + r'call "%LOCALAPPDATA%\EchoIME-Preview\app\Host.cmd"',
    )
    for cmd, action in [
        ("Setup", "install"),
        ("Check", "check"),
        ("Remove", "remove"),
        ("Restore", "restore"),
    ]:
        batch(
            out / (cmd + ".cmd"),
            r""""%~dp0payload\runtime\python.exe" -I -B -X utf8 "%~dp0deploy.py" """
            + action
            + "\nif errorlevel 1 (pause & exit /b 1)"
            + (
                '\n"%~dp0payload\\runtime\\python.exe" -I -B -X utf8 "%~dp0payload\\component_status.py"'
                + "\nif errorlevel 1 (pause & exit /b 1)"
                if action == "check"
                else ""
            )
            + "\npause",
        )
    print("Manifest", len(files), "files", flush=True)


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("--preview", action="store_true")
    args = parser.parse_args()
    target = args.archive.resolve()
    with TemporaryDirectory() as tmp:
        out = Path(tmp)
        build(out, preview=args.preview)
        with ZipFile(target, "x", ZIP_DEFLATED, compresslevel=3) as z:
            for p in sorted(out.rglob("*")):
                if p.is_file():
                    z.write(p, "Echo-Preview/" + p.relative_to(out).as_posix())
    print(target, digest(target))
