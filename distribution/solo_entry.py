"""Entry for the extracted local preview. Run only with the bundled interpreter."""

import ctypes
import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MARK = "Solo.manifest"


def verify():
    expected = json.loads((ROOT / MARK).read_text("utf8"))
    paths = set()
    for path in ROOT.rglob("*"):
        if path.is_symlink() or path.is_junction():
            raise ValueError("Unexpected link")
        if path.is_file() and path != ROOT / MARK:
            name = path.relative_to(ROOT).as_posix()
            with path.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != expected.get(
                    name
                ):
                    raise ValueError("Unexpected or changed file: " + name)
            paths.add(name)
    if paths != set(expected):
        raise ValueError("Missing package files")


def check():
    import tkinter as tk

    from lab.solo import BASE, DB, Solo
    from lab.solo_compose import split_options
    from lab.solo_host import BasicDictionary, SoloPredictor
    from lab.solo_sources import Sources
    from lab.solo_trial import Trial
    from lab.solo_ui import Preview
    from pipeline import query

    if BASE is not None or DB != ROOT / "dictionary/base_dict/solo.db":
        raise RuntimeError("External dictionary")
    if not Sources or not Trial or not BasicDictionary:
        raise RuntimeError("Trial components")
    engine = Solo()
    root = tk.Tk()
    root.withdraw()
    try:
        if not split_options("linxiyao", engine.lex.decoder.syllables):
            raise RuntimeError("Missing syllables")
        if engine.mem.db.execute("pragma database_list").fetchone()[2]:
            raise RuntimeError("Expected an in-memory session")
        app = Preview(root, engine)
        app.raw.set("wojt")
        app.stop()
        app.suggest()
        if app.words[0] != "我今天" or len(app.tail) != 2:
            raise RuntimeError("Conversion or completion")
        expected = "我今天" + "".join(app.tail)
        for _ in range(3):
            app.tab()
        if app.text.get() != expected:
            raise RuntimeError("Tab")
        app.stop()
        predictor = SoloPredictor(lambda: True)
        try:
            ctx = "这个项目需要安装"
            predictor.submit_query(
                "yl", ctx, query(engine.lex, engine.mem, "试用", "yl", ctx)
            )
            predictor.pending.result(15)
            if predictor.poll()[0][0] != "依赖":
                raise RuntimeError("Trial predictor")
        finally:
            predictor.close()
    finally:
        root.destroy()
        engine.close()
    if ctypes.windll.kernel32.GetModuleHandleW("cassotis_pinyin_transformer_ort.dll"):
        raise RuntimeError("External model loaded")
    print("PASS portable GUI, dictionary, 8M, Tab x3 and trial predictor")


def main():
    if Path(sys.prefix).resolve() != ROOT / "runtime" or not sys.flags.isolated:
        raise RuntimeError("Use the supplied launchers")
    os.environ["ProgramW6432"] = str(ROOT / "empty-program-files")
    for name in ("TCL_LIBRARY", "TK_LIBRARY"):
        os.environ.pop(name, None)
    verify()
    sys.path.insert(0, str(ROOT))
    if sys.argv[1:] == ["check"]:
        check()
    elif sys.argv[1:] == ["preview"]:
        from lab.solo import Solo
        from lab.solo_ui import run

        run(Solo)
    elif sys.argv[1:] == ["trial"]:
        from lab.solo_trial import main as trial

        trial()
    else:
        raise ValueError("Unknown launch mode")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        if sys.stderr is not None:
            raise
        ctypes.windll.user32.MessageBoxW(
            None, "启动失败，请重新完整解压。\n" + str(error), "Echo", 16
        )
        raise SystemExit(1)
