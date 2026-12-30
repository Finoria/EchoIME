"""Replay selected new verbs using temporary local preview settings only."""

import os
import sys
import tempfile
import time
import tkinter as tk
from unittest.mock import patch

from center import Center
from wording import FRAMES
from wording_ui import ACROSS, DEMOS


def walk(root, app):
    view = app.wording
    ext = view.extension
    scope = view.scope()
    timings = []

    def wait():
        deadline = time.monotonic() + 12
        while app.job or app.poll or ext.timer:
            root.update()
            if time.monotonic() > deadline:
                raise TimeoutError("preview idle")
            time.sleep(0.003)
        root.update()

    def open_panel():
        view.open().attributes("-alpha", 0)
        root.update()

    def select(text):
        wait()
        assert text in app.terms, (text, app.terms[:3])
        slot = app.terms.index(text)
        for _ in range(slot // 6):
            app.turn(1)
        start = time.perf_counter()
        app.pick(slot % 6)
        wait()
        if ext.shown:
            timings.append(1000 * (time.perf_counter() - start))
            button = view.quick
            assert button.winfo_ismapped(), (
                text,
                root.state(),
                app.current,
                button.winfo_manager(),
                button.master.winfo_ismapped(),
                button.winfo_geometry(),
            )
            assert button.winfo_width() >= button.winfo_reqwidth()
        assert app.result.get().endswith(text)
        return slot + 1

    def accept():
        mark = "<<ApplyAction>>"
        app.edit.tk.call("bind", app.edit, mark, app.edit.bind("<Control-Return>"))
        app.edit.event_generate(mark)
        root.update()
        assert not ext.shown

    def prepare(side):
        open_panel()
        view.clear_button.invoke()
        for n, frame in enumerate(FRAMES, 1):
            view.tabs[n].invoke()
            for word in "看问":
                for _ in range(3):
                    view.buttons[
                        frame + word + (word if side == 0 else "一下")
                    ].invoke()
        view.tabs[-1].invoke()
        root.update()
        assert all(str(b["state"]) == "normal" for _, b in view.action_rows)

    open_panel()
    assert not view.enabled.get() and not view.new_actions.get()
    view.toggle.invoke()
    view.tabs[-1].invoke()
    view.new_toggle.invoke()
    root.update()
    assert view.new_actions.get()
    assert all(str(b["state"]) == "disabled" for _, b in view.action_rows)
    failures = []
    for side in (0, 1):
        prepare(side)
        before = repr(view.model.rows)
        for i, frame in enumerate(FRAMES):
            open_panel()
            prefix, key = DEMOS[i][side]
            view.action_rows[i][1].invoke()
            assert not view.window and app.raw.get() == key
            rank = select(prefix)
            expected = (prefix[len(frame) :], "一下")[side]
            print(
                "sample",
                prefix,
                "rank",
                rank,
                "Tab",
                app.tails[:1],
                "suggestion",
                ext.suffix(),
                flush=True,
            )
            if ext.suffix() != expected:
                failures.append((prefix, expected))
                continue
            accept()
            assert app.result.get() == prefix + expected
            assert repr(view.model.rows) == before
        assert len(view.model.rows[scope]) == 8
    assert not failures, failures

    # These actions and spellings are not demonstration buttons.
    view.close()
    app.try_word("bangwoshenhe")
    select("帮我审核")
    assert ext.suffix() == "一下"
    accept()
    assert app.result.get() == "帮我审核一下"
    app.try_word("bangwoqueren")
    select("帮我确认")
    assert app.tails[0] == "一下" and not ext.shown
    app.tab()
    assert app.result.get() == "帮我确认一下"

    prepare(0)
    view.close()
    app.try_word("mingtian")
    select("明天")
    app.raw.set("woxianyanjiu")
    select("我先研究")
    print("longer left context", app.result.get(), app.tails, ext.suffix(), flush=True)
    assert ext.suffix() == "研究"
    accept()
    assert app.result.get() == "明天我先研究研究"
    app.try_word("woxian")
    select("我先")
    app.raw.set("ting")
    select("听")
    assert ext.suffix() == "听"
    app.raw.set("le")
    view.accept()
    assert app.result.get() == "我先听"

    # With the legacy option on and the new one off, no cross-frame transfer.
    app.try_word("wolaicha")
    select("我来查")
    assert not ext.shown
    open_panel()
    view.tabs[ACROSS].invoke()
    assert not view.transfer.get()
    view.transfer_toggle.invoke()
    view.close()
    baseline = {}
    for turn, name in enumerate(("示例甲", "示例乙", "示例甲", "示例乙")):
        if turn < 2:
            app.book.add(app.route.project, name)
        app.person.set(name)
        app.sync()
        assert not ext.shown and not app.result.get()
        if turn < 2:
            assert view.scope() not in view.model.rows
            open_panel()
            view.tabs[ACROSS].invoke()
            for text in (
                ("我先看看", "我再问问", "你先看一下", "帮我问一下"),
                ("我先看一下", "我再问一下", "你先看看", "帮我问问"),
            )[turn]:
                for _ in range(3):
                    view.buttons[text].invoke()
        before = repr(view.model.rows)
        for actor, text in (("我", "我来查"), ("你", "请你查")):
            open_panel()
            view.tabs[ACROSS].invoke()
            view.transfer_cards[actor][1].invoke()
            assert not view.window
            wait()
            original = app.terms[:], app.tails[:]
            assert original == baseline.setdefault(actor, original)
            assert select(text) == 1
            suffix = "查" if (turn % 2 == 0) == (actor == "我") else "一下"
            assert ext.suffix() == suffix
            print(name, text, "Tab", app.tails[:1], "extra", suffix, flush=True)
            accept()
            assert app.result.get() == text + suffix
        assert before == repr(view.model.rows)

    # No demo key for these, and no practice choices for their actions.
    app.try_word("woxiangyanjiu")
    select("我想研究")
    assert ext.suffix() == "一下"
    accept()
    assert app.result.get() == "我想研究一下"
    app.try_word("nizaishi")
    select("你再试")
    assert ext.suffix() == "试"
    accept()
    assert app.result.get() == "你再试试"
    assert before == repr(view.model.rows)
    print(
        "PASS new openings, two contacts, opposite styles, non-demo words, no new evidence"
    )
    app.leave_person()
    app.try_word("woxianyanjiu")
    select("我先研究")
    assert ext.shown
    app.private.set(True)
    app.apply_policy()
    assert not ext.shown and not view.new_actions.get() and not view.model.rows
    assert not view.transfer.get()
    print("selection to visible check ms", [round(n, 1) for n in timings])
    print(
        "PASS eight demos, external example, same-Tab suppression, mixed context, cancellation, private"
    )


def main():
    if not __debug__ or sys.argv[1:] != ["--dual"]:
        raise SystemExit("Use --dual with assertions enabled")
    with (
        tempfile.TemporaryDirectory() as tmp,
        patch.dict(os.environ, APPDATA=tmp, LOCALAPPDATA=tmp),
    ):
        root = tk.Tk()
        root.attributes("-alpha", 0)
        app = Center(root, ":memory:")
        try:
            root.geometry("940x660+0+0")
            root.update()
            walk(root, app)
        finally:
            root.update_idletasks()
            app.close()


if __name__ == "__main__":
    main()
