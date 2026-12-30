"""Backport only the caret fix to daily 0.9.0; leave preview selection logic out."""

import difflib
from pathlib import Path

HERE = Path(__file__).resolve().parent
REV = "67e073b219e4b447f3639b3a304236010c956a5e"
OUT = HERE / "diagnostics/focus/src"


def original(name):
    return (HERE / "base_090" / name).read_bytes()


def backport(old):
    location = "// Read bounded clones"
    if old.count(location) != 1:
        raise ValueError("Missing selection helpers")
    src = old.replace(location, '#include "composition_caret.h"\n\n' + location)
    for marker, extra in (
        ("    bool allow=false,readContext=false;", "\n    CompositionCaret caret;"),
        (
            "        allow=true;\n        if(insert.empty()){",
            "\n            caret={CompositionCaret::position(s),hwnd?hwnd:GetFocus()};",
        ),
        ("    wstring raw,history,accepted;", "\n    CompositionCaret caret;"),
        ("    void reset(bool all=true){", "\n        caret={};"),
        ("        anchor=task->rect;", "\n        caret=task->caret;"),
    ):
        if src.count(marker) != 1:
            raise ValueError(marker)
        src = src.replace(marker, marker + extra)
    source = (HERE / "tip.cpp").read_text(encoding="utf8")
    marker = "    HRESULT STDMETHODCALLTYPE OnEndEdit("
    start = source.index(marker)
    callback = source[start : source.index("\n};", start)]
    src = (
        src[: src.index(marker)]
        + callback
        + src[src.index("\n};", src.index(marker)) :]
    )
    return src


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for file in ("common.h", "echo.def", "popup.inc", "register.inc"):
        (OUT / file).write_bytes(original(file))
    old = original("tip.cpp").decode().replace("\r\n", "\n")
    new = backport(old)
    (OUT / "tip.cpp").write_text(new, encoding="utf8", newline="\n")
    (OUT / "composition_caret.h").write_bytes(
        (HERE / "composition_caret.h").read_bytes()
    )
    diff = difflib.unified_diff(
        old.splitlines(True), new.splitlines(True), "0.9.0/tip.cpp", "0.9.0.1/tip.cpp"
    )
    (OUT / "changes.diff").write_text("".join(diff), encoding="utf8", newline="\n")


if __name__ == "__main__":
    main()
