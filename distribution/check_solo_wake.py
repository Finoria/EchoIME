"""Build and exercise a disposable Solo payload. Never register or install it."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from build import ROOT, copy
from portable import build
from solo_inventory import APP, check_paths

# Only the test driver and synthetic client live outside the checked payload.
BOOT = """
import runpy,sys
from pathlib import Path
app=Path(sys.argv.pop(1))
tests=Path(sys.argv.pop(1))
if Path(sys.prefix).resolve()!=app/"runtime" or not sys.flags.isolated:
    raise RuntimeError("wrong interpreter")
sys.path.insert(0,str(app))
import lab,solo_entry
solo_entry.verify()
lab.__path__.append(str(tests))
sys.argv.pop(0)
runpy.run_module("lab."+sys.argv[0],run_name="__main__",alter_sys=True)
"""


def compare_runtime(app, reference):
    # Compare actual ZIP bytes, never execute the reference package.
    current = json.loads((app / "Solo.manifest").read_text("utf8"))
    runtime = {k: v for k, v in current.items() if k.startswith("runtime/")}
    previous = {}
    with ZipFile(reference) as archive:
        check_paths(archive.namelist())
        for path in archive.namelist():
            if path.startswith(APP + "runtime/"):
                with archive.open(path) as stream:
                    previous[path[len(APP) :]] = hashlib.file_digest(
                        stream, "sha256"
                    ).hexdigest()
    if not runtime or runtime != previous:
        raise ValueError("reference runtime differs")
    print("PASS matching runtime files", len(runtime), flush=True)


def exercise(home, native, idle, reference):
    app = home / "独立 测试"
    tests = home / "drivers"
    build(app, wake_experiment=True)
    if reference:
        compare_runtime(app, reference)
    for name in (
        "solo_wake_bench",
        "solo_wake_soak",
        "test_solo_wake",
        "solo_idle_cost",
    ):
        copy(ROOT / "lab" / (name + ".py"), tests / (name + ".py"))
    env = {k: v for k, v in os.environ.items() if not k.startswith("ECHO_")}
    env.update(
        LOCALAPPDATA=str(home / "local"),
        APPDATA=str(home / "roaming"),
        ProgramW6432=str(home / "empty"),
        PYTHONHOME="ignored",
        PYTHONPATH="ignored",
        TEMP=str(home),
        TMP=str(home),
    )

    def launch(*args):
        print("RUN", *(args[4:] if args[0] == "-c" else args), flush=True)
        subprocess.run(
            [app / "runtime/python.exe", "-I", "-B", "-X", "utf8", *args],
            env=env,
            cwd=home,
            timeout=150,
            check=True,
        )

    def run(name, *flags):
        launch("-c", BOOT, app, tests, name, *flags)

    launch(app / "solo_entry.py", "check")
    run("test_solo_wake")
    run("solo_wake_soak")
    if native:
        run("solo_wake_soak", "--native", native)
    if idle:
        run("solo_idle_cost")
        run("solo_idle_cost", "--wake")
    launch(app / "solo_entry.py", "check")
    if any(p.name in {"memory.db", "projects.db"} for p in home.rglob("*.db")):
        raise RuntimeError("unexpected persistent user data")
    print("PASS isolated bundled wake runtime")


if __name__ == "__main__":
    if Path(sys.prefix).resolve() != ROOT / ".venv":
        raise RuntimeError("Use project Python")
    parser = argparse.ArgumentParser()
    parser.add_argument("--native", type=Path)
    parser.add_argument("--idle", action="store_true")
    parser.add_argument("--reference", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(ROOT))
    with TemporaryDirectory() as temp:
        exercise(
            Path(temp),
            args.native.resolve() if args.native else None,
            args.idle,
            args.reference,
        )
