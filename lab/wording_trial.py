"""Replay only built-in expressions in a temporary Tk preview, using local models.

Run python -m lab.wording_trial --dual. No live TSF, external input or model training.
"""

import os
import sys
import tempfile
import time
import tkinter as tk
from collections import Counter
from itertools import product
from unittest.mock import patch

from center import Center
from wording import PREFIXES, PREVIEW
from wording_ui import ACROSS, KEYS, MORE, SHORTCUTS

ENDINGS = {
    "你": "ni",
    "您": "nin",
    "你了": "nile",
    "您了": "ninle",
    "了": "le",
    "啦": "la",
    "一下": "yixia",
    "看": "kan",
    "问": "wen",
    "查": "cha",
    "找": "zhao",
    "想": "xiang",
    "改": "gai",
}


def exercise_shortcuts(root, app, enter, hit_shortcut):
    """Give each frame two fixed votes, then compare every spelling on/off."""
    fixtures = (
        ("我先", "wo", "xian", False),
        ("帮我", "bang", "wo", True),
        ("你先", "ni", "xian", False),
        ("我再", "wo", "zai", True),
    )
    cases = {}
    for frame, a, b, once in fixtures:
        for verb in "看问查找想改":
            for x, y, z in product(
                (a[0], a), (b[0], b), (ENDINGS[verb][0], ENDINGS[verb])
            ):
                raw = x + y + z
                kind = (
                    "short"
                    if len(raw) == 3
                    else "full"
                    if raw == a + b + ENDINGS[verb]
                    else "mixed"
                )
                prefix = frame + verb
                word = prefix + ("一下" if once else verb)
                assert raw not in cases
                cases[raw] = (prefix, word, kind, verb not in "看问")
    assert len(cases) == 192
    assert {k: row[0] for k, row in cases.items()} == SHORTCUTS
    v = app.wording
    v.model.rows.clear()
    v.open().attributes("-alpha", 0)
    for i, (frame, _, _, once) in enumerate(fixtures, 1):
        v.tabs[i].invoke()
        for verb in "看问":
            for _ in range(3):
                v.buttons[frame + verb + ("一下" if once else verb)].invoke()
    assert not v.short.get()
    v.close()
    counts = Counter()
    baseline = {}
    for key, (prefix, _, kind, _) in cases.items():
        words, _ = baseline[key] = enter(key)
        counts[
            kind,
            "first"
            if prefix == words[0]
            else "later"
            if prefix in words
            else "missing",
        ] += 1
        counts[kind, "default"] += int(bool(v.offered))
    v.open().attributes("-alpha", 0)
    v.short_toggle.invoke()
    root.update()
    assert v.trials[2]["text"] == "wzc"
    v.close()
    for key, (_, word, kind, inferred) in cases.items():
        assert enter(key) == baseline[key], key
        assert (
            v.offered
            and v.offered[1].word == word
            and v.offered[1].inferred == inferred
        ), key
        hit_shortcut()
        assert app.result.get() == word, key
        counts[kind, "shortcut"] += 1
    assert len(v.model.rows[v.scope()]) == 8
    for kind in ("short", "mixed", "full"):
        print(
            kind,
            {
                k: counts[kind, k]
                for k in ("first", "later", "missing", "default", "shortcut")
            },
            flush=True,
        )
    for accept in (app.tab, lambda: app.pick(0)):
        words, _ = enter("wxc")
        assert v.offered[1].word == "我先查查"
        accept()
        assert app.result.get() == words[0]
    print(
        "PASS 192 spellings, Ctrl+Enter, unchanged candidates, ordinary choice and Tab",
        flush=True,
    )


def walk(root, app):
    view = app.wording

    def enter(raw, *, append=False):
        if append:
            app.raw.set(raw)
        else:
            app.try_word(raw)
        end = time.monotonic() + 12
        while app.job or app.poll:
            root.update()
            if time.monotonic() > end:
                raise TimeoutError(raw)
            time.sleep(0.005)
        root.update()
        # A blank preview has no left context. The small reranker is used
        # only after the first confirmed piece in a split phrase.
        assert app.terms and app.engine.model and not app.engine.disabled, raw
        return tuple(app.terms), tuple(app.tails)

    def hit_shortcut():
        # Replay the actual entry binding using a local virtual event. Keyboard
        # events alone may be dropped if a different application has focus.
        script = app.edit.bind("<Control-Return>")
        assert script
        event = "<<ReplayWordingShortcut>>"
        app.edit.tk.call("bind", app.edit, event, script)
        app.edit.event_generate(event)
        root.update()

    def pick_slot(slot):
        for _ in range(slot // 6):
            app.turn(1)
        app.pick(slot % 6)

    baseline = {key: enter(key) for key in KEYS}
    assert not view.enabled.get() and not view.model.rows
    dialog = view.open()
    dialog.attributes("-alpha", 0)
    view.toggle.invoke()
    root.update()
    assert view.enabled.get()
    print("dialog", dialog.winfo_width(), dialog.winfo_height(), flush=True)
    sizes = set()
    for tab in view.tabs:
        tab.invoke()
        root.update()
        sizes.add((dialog.winfo_width(), dialog.winfo_height()))
        controls = [*view.buttons.values(), *view.states, *view.trials, *view.mutes]
        if tab is view.tabs[ACROSS]:
            controls += [view.transfer_toggle, *view.transfer_rows.values()]
            controls += [w for card in view.transfer_cards.values() for w in card]
        if tab is view.tabs[MORE]:
            controls += [view.new_toggle, *(trial for _, trial in view.action_rows)]
        for widget in controls:
            assert (
                widget.winfo_ismapped()
                and widget.winfo_width() >= widget.winfo_reqwidth()
            )
            assert (
                widget.winfo_rootx() + widget.winfo_width()
                <= dialog.winfo_rootx() + dialog.winfo_width()
            )
        assert (
            view.clear_button.winfo_rooty() + view.clear_button.winfo_height()
            <= dialog.winfo_rooty() + dialog.winfo_height()
        )
    print("dialog sizes", sizes, flush=True)
    assert len(sizes) == 1
    view.close()
    hits, missing, first = 0, [], 0
    scope = view.scope()
    first_prefixes = 0
    for group, (prefix, endings) in enumerate(PREVIEW):
        spelling = KEYS[group]
        first_prefixes += int(baseline[spelling][0][0] == prefix)
        for ending in endings:
            word = prefix + ending
            view.model.rows.clear()
            for i in range(3):
                words, _ = enter(spelling + ENDINGS[ending])
                if word not in words:
                    assert i == 0
                    missing.append(word)
                    break
                slot = words.index(word)
                if not i:
                    first += int(slot == 0)
                pick_slot(slot)
                assert app.result.get() == word
                assert bool(view.model.suggest(scope, prefix)) == (i == 2)
            else:
                assert enter(spelling) == baseline[spelling]
                slot = app.terms.index(prefix)
                if slot:
                    assert not view.offered
                    pick_slot(slot)
                    root.update()
                assert view.offered and view.offered[1].word == word
                assert view.quick.winfo_ismapped()
                assert view.quick.winfo_width() >= view.quick.winfo_reqwidth()
                assert (
                    view.quick.winfo_x() >= app.edit.winfo_x() + app.edit.winfo_width()
                )
                if hits % 2:
                    hit_shortcut()
                else:
                    view.quick.invoke()
                assert app.result.get() == word, (word, app.result.get())
                assert sum(view.model.rows[scope][group].scores) == 3
                hits += 1
                print("selected", word, "prefix rank", slot + 1, flush=True)
    print(
        "direct",
        hits,
        "first",
        first,
        "unreachable",
        missing,
        "prefix first",
        first_prefixes,
        flush=True,
    )
    assert not missing and hits == sum(len(row) for _, row in PREVIEW)
    view.model.rows.clear()
    for parts in (
        (("woxian", "我先"), ("kan", "看"), ("kan", "看")),
        (("woxianwen", "我先问"), ("wen", "问")),
        (("bangwo", "帮我"), ("kan", "看"), ("yixia", "一下")),
        (("bangwowen", "帮我问"), ("yixia", "一下")),
    ):
        for _ in range(3):
            for i, (key, text) in enumerate(parts):
                words, _ = enter(key, append=bool(i))
                pick_slot(words.index(text))
            assert app.result.get() == "".join(text for _, text in parts)
    for frame, raw, ending in (("我先", "woxian", "查"), ("帮我", "bangwo", "一下")):
        prefix = frame + "查"
        key = raw + "cha"
        assert enter(key) == baseline[key]
        assert view.offered[1].inferred
        assert view.offered[1].word == prefix + ending
        app.tab()
        assert app.result.get() == prefix
        assert "补「" + ending + "」" in view.quick["text"]
        hit_shortcut()
        assert app.result.get() == prefix + ending
        frames, _ = enter(raw)
        print("confirmed beginning", frame, "rank", frames.index(frame) + 1, flush=True)
        pick_slot(frames.index(frame))
        assert app.result.get() == frame
        verbs, _ = enter("cha", append=True)
        if verbs[0] != "查":
            assert not view.offered
            pick_slot(verbs.index("查"))
        assert view.offered[1].word == prefix + ending
        hit_shortcut()
        assert app.result.get() == prefix + ending
        assert PREFIXES[prefix] not in view.model.rows[scope]
    assert app.engine.fast and not app.engine.disabled
    print(
        "PASS split choices and opposite patterns, unaltered candidates and Tab",
        flush=True,
    )
    exercise_shortcuts(root, app, enter, hit_shortcut)
    view.model.rows.clear()
    for key, word in (("xiexienin", "谢谢您"), ("ganxienin", "感谢您")):
        for _ in range(3):
            assert enter(key)[0][0] == word
            app.tab()
            assert app.result.get() == word
    assert enter("mafan") == baseline["mafan"]
    assert view.offered[1].inferred
    app.tab()
    assert app.result.get() == "麻烦"
    hit_shortcut()
    assert app.result.get() == "麻烦您了"
    assert 2 not in view.model.rows[scope]
    app.book.add(app.route.project, "测试对象")
    app.person.set("测试对象")
    app.sync()
    assert enter("mafan") == baseline["mafan"] and not view.offered
    app.leave_person()
    assert enter("mafan") == baseline["mafan"] and view.offered
    app.private.set(True)
    app.apply_policy()
    assert not view.offered and not view.model.rows and not view.enabled.get()
    print("PASS inferred ending, contact separation, revocation, Tab and Ctrl+Enter")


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
        root.geometry("940x660+0+0")
        try:
            root.update()
            walk(root, app)
        finally:
            root.update_idletasks()
            app.close()


if __name__ == "__main__":
    main()
