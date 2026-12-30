"""Offline smoke check of the exact packaged files. No host or live profile."""

import sys
from pathlib import Path
from tempfile import TemporaryDirectory

root = Path(__file__).resolve().parent
sys.path.insert(0, str(root))
import tkinter as tk

from cassotis import BASE, Dictionary, Model
from center import Center
from echo_dual import verified_model
from scenes import READER

if not BASE:
    raise SystemExit("Cassotis IME 2.11.0 x64 required. No changes made.")
if not READER.is_file():
    raise SystemExit("Missing SceneReader")
r = tk.Tk()
r.withdraw()
a = Center(r, ":memory:")
try:
    a.tab()
    if a.result.get() != "我今天":
        raise RuntimeError("Tab")
    project = a.book.create("临时检查")
    space = a.book.add(project, "样例")
    a.mem.learn(space, "yiyi", "异议")
    with TemporaryDirectory() as folder:
        backup = Path(folder) / "check.json"
        a.mem.save(backup)
        a.book.delete_project(project, a.book.deletion_preview(project))
        a.mem.load(backup, replace=True)
        if not a.mem.items(space):
            raise RuntimeError("Backup restore")
    a.book.delete_project(project, a.book.deletion_preview(project))
    if project in a.book.projects() or a.mem.items(space):
        raise RuntimeError("Project deletion")
finally:
    r.update_idletasks()
    a.close()
d = Dictionary()
m = Model()
try:
    words = d.lookup("yiyi")
    if (
        not words
        or not m.score("这件事很有", words)
        or not verified_model().score("这件事很有", words)
    ):
        raise RuntimeError("Scoring unavailable")
finally:
    m.close()
    d.close()
print("PASS bundled Python, GUI, dictionary and dual scoring")
