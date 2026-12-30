"""Opt-in local Qwen 9B integration exercise using synthetic dialogue only."""

import sys
import time
import tkinter as tk
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from center import Center
from drama import DEMO


def wait(root, ready):
    end = time.monotonic() + 120
    while not ready():
        root.update()
        time.sleep(0.01)
        if time.monotonic() > end:
            raise TimeoutError


def main():
    r = tk.Tk()
    r.withdraw()
    a = Center(r, ":memory:")
    try:
        a.open(2)
        d = a.open_workshop()
        d.demo()
        assert d.source.get("1.0", "end-1c") == DEMO
        with patch("drama_ui.messagebox.askyesno", return_value=True):
            d.analyze()
            wait(r, lambda: not d.busy)
            assert len(d.actors) == 2, d.note.cget("text")
            d.compare()
            wait(r, lambda: not d.busy)
            print(
                [d.results.item(k, "values") for k in d.results.get_children()],
                flush=True,
            )
            assert d.checked, d.note.cget("text")
            d.enable()
        a.open(0)
        a.clear()
        a.toggle_sources()
        a.result.set("阿澈：")
        a.raw.set("dengyixia")
        wait(r, lambda: bool(a.tails))
        print(a.terms[:3], a.tails, flush=True)
        assert a.tails[0] == "等一下" and len(a.tails) > 1
        assert "本地 Qwen" in a.source_note.cget("text")
        expected = "阿澈：" + "".join(a.tails)
        a.tab()
        assert a.result.get() == "阿澈：等一下"
        assert "2 / 2" in a.source_note.cget("text")
        a.tab()
        assert a.result.get() == expected
        print("PASS two Tab actions", expected)
        assert not a.mem.items()
        a.set_workshop(None)
    finally:
        r.update_idletasks()
        a.close()


if __name__ == "__main__":
    if "--replay" in sys.argv:
        replies = [
            "指令前置，动作后置。多用短句断言，无称呼与语气词。节奏急促紧凑，以祈使句主导，强调即时执行与秩序控制，风格冷峻直接。",
            "先提议协作，随即用“你瞧”“哎”等词转换视角或提醒节奏。多用“咱俩”“咱们”拉近距离，常以反问缓和语气。断句短促轻快，夹杂口语化感叹，整体呈现随意亲切的对话风格。",
            "等一下，别开，先确认身份。",
            "等一下，你瞧门外敲了三下，咱别急着开。",
            "等一下，别开，先确认身份。",
        ]
        print("Offline playback of synthetic trial")
        with patch("drama.chat", side_effect=replies) as stub:
            main()
            assert stub.call_count == 5
    else:
        main()
