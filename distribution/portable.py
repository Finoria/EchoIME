"""Local-only portable preview. No installer, TSF registration or live host."""

import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from build import HERE, ICONS, ROOT, SOURCES, batch, bundle_runtime, copy
from deploy import digest, listing
from solo_entry import MARK
from solo_inventory import extract_checked

SOLO = (
    "solo",
    "solo_adapt",
    "solo_compose",
    "solo_domain",
    "solo_host",
    "solo_projects",
    "solo_sources",
    "solo_saved",
    "solo_terms",
    "solo_trial",
    "solo_typo",
    "solo_ui",
)


def build(app, *, wake_experiment=False):
    from lab import build_solo as lex

    for module in [*SOURCES, "bench", *("lab/" + m for m in SOLO)]:
        copy(ROOT / (module + ".py"), app / (module + ".py"))
    if wake_experiment:
        copy(ROOT / "lab/solo_wake.py", app / "lab/solo_wake.py")
    for name in (*ICONS, "lab/SHA256SUMS", "requirements-dual.txt"):
        copy(ROOT / name, app / name)
    for name in ("NOTICE-water.txt", "solo_entry.py"):
        copy(HERE / name, app / name)
    copy(HERE / "SOLO-GUIDE.txt", app / "使用说明.txt")
    bundle_runtime(app)
    (app / "runtime/python312._pth").write_text(
        ".\nDLLs\nLib\nLib/site-packages\n", encoding="ascii"
    )
    lex.build(app / "dictionary", offline=True)
    copy(lex.DATA / "LICENSE", app / "Rime-Ice-LICENSE.txt")
    (app / "Sources.txt").write_text(
        "https://github.com/iDvel/rime-ice/tree/"
        + lex.REV
        + "\n"
        + "\n".join(value + "  " + key for key, value in lex.FILES.items())
        + "\nhttps://github.com/metasequoiaime/chinese-ime-lm/releases/tag/rerank-v2\n",
        encoding="utf8",
    )
    # The runtime needs only two paths. Do not include a downloader or a builder.
    (app / "lab/build_solo.py").write_text(
        'from pathlib import Path\nDATA = Path(__file__).resolve().parents[1] / "dictionary"\n'
        'DB = DATA / "base_dict/solo.db"\n',
        encoding="ascii",
    )
    for name, mode in (("Start", "preview"), ("Trial", "trial"), ("Check", "check")):
        command = (
            r'"%~dp0runtime\pythonw.exe" -I -B -X utf8 "%~dp0solo_entry.py" ' + mode
        )
        batch(
            app / (name + ".cmd"),
            command.replace("pythonw.exe", "python.exe")
            + "\nif errorlevel 1 (pause & exit /b 1)\npause"
            if mode == "check"
            else 'start "" ' + command,
        )
    files = listing(app)
    for rel in files:
        if rel == "dictionary/base_dict/solo.db":
            continue
        if (
            Path(rel).suffix.lower() in {".db", ".sqlite", ".log", ".pyc", ".pth"}
            or len(rel) > 190
        ):
            raise ValueError(rel)
    (app / MARK).write_text(json.dumps(files, sort_keys=True), encoding="ascii")


def regression(app, home, env):
    # Use the repo only for test scripts, fixtures and isolated TSF clients.
    # The app and every imported Python module come from the extracted ZIP.
    for name in ("test_solo", "test_solo_trial", "test_solo_adapt"):
        subprocess.run(
            [
                app / "runtime/python.exe",
                "-I",
                "-B",
                "-X",
                "utf8",
                "-c",
                (
                    "import runpy,sys; sys.path.insert(0,sys.argv.pop(1)); "
                    "sys.argv.pop(0); runpy.run_path(sys.argv[0],run_name='__main__')"
                ),
                app,
                ROOT / "lab" / (name + ".py"),
                "-q",
            ],
            check=True,
            cwd=home,
            env=env,
            timeout=120,
        )


def test_archive(package, full=False, *, reference):
    with TemporaryDirectory() as tmp:
        home = Path(tmp)
        app = home / "解压 测试" / "Echo-Solo"
        extract_checked(package, app, reference)
        env = dict(
            os.environ,
            LOCALAPPDATA=str(home / "local"),
            APPDATA=str(home / "roaming"),
            PYTHONPATH="ignored",
            PYTHONHOME="ignored",
            PATH=os.environ["SystemRoot"] + r"\System32",
        )

        def run():
            return subprocess.run(
                [
                    app / "runtime/python.exe",
                    "-I",
                    "-B",
                    "-X",
                    "utf8",
                    app / "solo_entry.py",
                    "check",
                ],
                check=False,
                cwd=home,
                env=env,
                timeout=60,
                capture_output=True,
                encoding="utf8",
            )

        for _ in range(2):
            result = run()
            if result.returncode or "PASS portable" not in result.stdout:
                raise RuntimeError(result.stdout + result.stderr)
            print(result.stdout.strip())
        if any(home.rglob("memory.db")) or any(home.rglob("projects.db")):
            raise RuntimeError("Unexpected user database")
        if full:
            regression(app, home, env)
        (app / "dictionary/char_lm/pinyin_readings.json").write_bytes(b"{}")
        result = run()
        if not result.returncode or "Unexpected or changed file" not in result.stderr:
            raise RuntimeError("Corruption check failed")
        print("PASS changed dictionary rejected")


if __name__ == "__main__":
    if sys.version_info[:2] != (3, 12) or Path(sys.prefix).resolve() != ROOT / ".venv":
        raise RuntimeError("Use project Python")
    sys.path.insert(0, str(ROOT))
    target = Path(sys.argv[1]).resolve()
    if sys.argv[2:] == ["--test"]:
        with TemporaryDirectory() as tmp:
            app = Path(tmp) / "Echo-Solo"
            build(app)
            test_archive(target, full=True, reference=app)
        raise SystemExit
    if target.exists():
        raise FileExistsError(target)
    with TemporaryDirectory(dir=target.parent) as tmp:
        app = Path(tmp) / "Echo-Solo"
        build(app)
        archive = app.with_suffix(".zip")
        with ZipFile(archive, "x", ZIP_DEFLATED, compresslevel=3) as z:
            for p in sorted(app.rglob("*")):
                if p.is_file():
                    z.write(p, "Echo-Solo/" + p.relative_to(app).as_posix())
        test_archive(archive, reference=app)
        archive.rename(target)
    print(target, digest(target))
