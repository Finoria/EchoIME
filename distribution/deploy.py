"""Local current-user installation, never register or remove the shared TSF profile."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

MARK = "Echo-0.19.manifest"


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def regular(path):
    if path.is_symlink() or path.is_junction():
        raise ValueError(f"Unexpected link: {path}")


SOLO = "Solo.manifest"


def listing(base, mark=MARK):
    regular(base)
    result = {}
    for path in base.rglob("*"):
        regular(path)
        if path.is_file() and path != base / mark:
            result[path.relative_to(base).as_posix()] = digest(path)
    return result


def verify(base, mark=MARK):
    regular(base / mark)
    files = listing(base, mark)
    required = {"broker.py", "runtime/python.exe", "runtime/pythonw.exe"}
    if mark == SOLO:
        required.update(
            {"Trial.cmd", "Start.cmd", "solo_entry.py", "dictionary/base_dict/solo.db"}
        )
    else:
        required.add("Host.cmd")
    if not required <= files.keys() or files != json.loads(
        (base / mark).read_text("utf8")
    ):
        raise ValueError(
            "Unexpected or changed files. Original folder retained: " + str(base)
        )
    return files


def check(base, mark=MARK):
    args = [base / "solo_entry.py", "check"] if mark == SOLO else [base / "check.py"]
    subprocess.run(
        [base / "runtime/python.exe", "-I", "-B", "-X", "utf8", *args],
        cwd=base,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        check=True,
    )


def remove_owned(folder, expected, mark=MARK):
    # Only remove files matched by the verified manifest, never adjacent user data.
    if verify(folder, mark) != expected:
        raise ValueError("Folder changed during setup")
    for rel in expected:
        (folder / rel).unlink()
    (folder / mark).unlink()
    for p in sorted(folder.rglob("*"), key=lambda x: len(x.parts), reverse=True):
        if p.is_dir():
            p.rmdir()
    folder.rmdir()


def check_unused(app):
    # Windows denies write access to an executable mapped by a running process.
    for exe in ("python.exe", "pythonw.exe"):
        try:
            with (app / "runtime" / exe).open("r+b"):
                pass
        except OSError as error:
            raise RuntimeError(
                "Close Echo preview and its windows before modifying the app."
            ) from error


def deploy(src, root, action, mark=MARK):
    regular(root)
    app = root / "app"
    if action == "check":
        verify(src, mark)
        check(src, mark)
        return
    regular(app)
    previous = root / "previous"
    regular(previous)
    if action == "restore":
        # Never execute a recovered tree or replace a live app.
        if app.exists() or not previous.is_dir():
            raise ValueError("Restore requires a missing app and a previous folder")
        verify(previous, mark)
        check_unused(previous)
        previous.rename(app)
        print("Previous app restored:", app)
        return
    if previous.exists():
        raise ValueError("Previous folder exists. Restore or inspect it before modifying the app.")
    old = verify(app, mark) if app.exists() else None
    if action == "remove":
        if old:
            check_unused(app)
            remove_owned(app, old, mark)
        print(
            "Echo preview app removed. User data and shared Windows input components retained."
        )
        return
    if action != "install":
        raise ValueError("Unknown command")
    files = verify(src, mark)
    check(src, mark)
    if old == files:
        print("Already installed:", app)
        return
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root, prefix="staging-") as tmp:
        stage = Path(tmp) / "new"
        shutil.copytree(src, stage)
        if verify(stage, mark) != files:
            raise ValueError("Copy verification failed")
        check(stage, mark)
        if old:
            check_unused(app)
            app.rename(previous)
        try:
            stage.rename(app)
        except OSError:
            if old:
                previous.rename(app)
            raise
        try:
            if verify(app, mark) != files:
                raise ValueError("Installed files changed")
            check(app, mark)
        except Exception as error:
            # The final path may contain new files. Keep them out of temp cleanup.
            failed = Path(tempfile.mkdtemp(dir=root, prefix="failed-")) / "app"
            app.rename(failed)
            if old:
                previous.rename(app)
            raise RuntimeError(f"Final check failed. Failed copy retained: {failed}") from error
        if old:
            remove_owned(previous, old, mark)
    print("Installed:", app)


if __name__ == "__main__":
    base = Path(__file__).resolve().parent
    solo = sys.argv[2:] == ["--solo"]
    deploy(
        base / "payload",
        Path(os.environ["LOCALAPPDATA"])
        / ("EchoIME-Solo" if solo else "EchoIME-Preview"),
        sys.argv[1],
        SOLO if solo else MARK,
    )
