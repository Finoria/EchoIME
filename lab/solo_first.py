"""Exercise first-page choices and segmented continuations in the diagnostic client."""

import argparse
import os
import subprocess
import tempfile
import time
from pathlib import Path
from queue import Queue
from unittest.mock import patch

from lab.build_solo import DATA


class Receipts(Queue):
    def __init__(self):
        super().__init__()
        self.selected = []

    def put(self, item, *args, **kwargs):
        if item and item[1] and item[3].startswith("!"):
            self.selected.append((item[1], item[3]))
        return super().put(item, *args, **kwargs)


def run(
    arch,
    mouse=False,
    tails=False,
    space=False,
    pages=False,
    edits=False,
    wake=False,
    punctuation=False,
    tab=False,
):
    from lab.solo_host import BASE, SoloHost
    from lab.solo_trial import configure

    assert BASE is None
    space = space or punctuation or tab
    exe = (
        Path(__file__).resolve().parents[1]
        / "native/diagnostics/digits"
        / arch
        / "Smoke.exe"
    )
    host = SoloHost(":memory:")
    if wake:
        from lab.solo_wake import Wake

        host.transport = Wake()
    host.events = audit = Receipts()
    configure(host, (), False, True, False, False, expressions=True)
    show = host.show
    frames = []

    def controlled(h, seq, stage, label, words, parts=()):
        if edits:
            if label == "shu":
                if stage == "R":
                    return True
                words = (
                    ["书", "树"] if len(frames) != 16 or stage == "D" else ["书", "鼠"]
                )
                sent = show(h, seq, stage, label, words)
                if stage == "D":
                    frames.append(seq)
                    time.sleep(0.23)
                return sent
            if not label and stage == "F" and words and words[0] == "书":
                time.sleep(0.22)
                return show(h, seq, stage, label, words, ("书", "架"))
            return show(h, seq, stage, label, words, parts)
        if tails:
            if label == "shu" and stage == "F":
                frames.append(seq)
                sent = show(h, seq, stage, label, ["书", "鼠"], ("书", "架", "上"))
                if len(frames) == 6:
                    time.sleep(0.55)
                    configure(host, (), True, False, False, False)
                return sent
            if not label and stage == "F" and words and words[0].endswith("上"):
                return show(h, seq, stage, label, words, (words[0], "面"))
            return show(h, seq, stage, label, words, parts)
        if label != "shu":
            return show(h, seq, stage, label, words, parts)
        if stage == "R":
            return True
        provisional = stage == "D"
        words = ["书", "鼠" if provisional else "树", "数"]
        if space:
            words = ["鼠" if provisional else "树", "书"]
        if pages:
            words = list("书鼠树数术属叔舒")
            if not provisional and len(frames) == 4:
                words.extend("述输殊署疏束")
        if mouse:
            words.extend(["术", "属", "述", "叔", "舒" if provisional else "输"])
            if not provisional:
                # Change hit boxes independently of the character at slot two.
                words[0] = "数据结构示例"
                words[6] = "输入候选示例"
        parts = ("树", "林") if tab and not provisional else ()
        sent = show(h, seq, stage, label, words, parts)
        if provisional:
            frames.append(seq)
            time.sleep(0.25)
            if len(frames) == (9 if pages else 5):
                configure(host, (), True, False, False, False)
        return sent

    host.show = controlled
    host.start()
    try:
        if not host.ready.wait(10) or host.error:
            raise RuntimeError(host.error or "timeout")
        env = {k: v for k, v in os.environ.items() if not k.startswith("ECHO_")}
        if edits:
            env["ECHO_EDIT_REPLAY"] = "1"
        else:
            env["ECHO_TAIL_REPLAY" if tails else "ECHO_FIRST_REPLAY"] = "1"
        if pages:
            env["ECHO_PENDING_PAGES"] = "1"
        if space:
            env["ECHO_FIRST_SPACE"] = "1"
        if tab:
            env["ECHO_FIRST_TAB"] = "1"
        if punctuation:
            env["ECHO_FIRST_PUNCT"] = "1"
        if mouse:
            env["ECHO_FIRST_MOUSE"] = "1"
        result = subprocess.run(
            [str(exe)],
            cwd=exe.parent,
            env=env,
            check=False,
            capture_output=True,
            encoding="utf8",
            errors="replace",
            timeout=30,
        )
        codes = ["!F1", "!D7", "!D1", "!D7"] if mouse else ["!F1", "!D1", "!D1", "!D1"]
        if pages:
            codes = ["!F6", "!F7", "!F6", "!F13", "!D7", "!D6", "!D6"]
        if space:
            codes = ["!F0", "!D0", "!D0", "!D0"]
        if tails:
            codes = ["!F0"] * 4
        expected = list(zip(frames, codes))
        if edits:
            # Layout-only control, ten deliberate commits, then the fresh query.
            expected = [(seq, "!F0") for seq in frames[4:15]]
            expected.extend((seq, "!F1") for seq in frames[16:])
        count = 17 if edits else 9 if pages else 6 if tails else 5
        print(arch, result.stdout, result.stderr, flush=True)
        print(
            "FIRST frames",
            len(frames),
            "receipt stages",
            [code for _, code in audit.selected],
            "match",
            audit.selected == expected,
            flush=True,
        )
        return (
            result.returncode == 0
            and len(frames) == count
            and (not edits or "STALE fresh composition OK" in result.stdout)
            and len(set(frames)) == len(frames)
            and audit.selected == expected
            and host.policy.private != edits
            and not host.activity.sessions
            and not host.error
            and not host.learn_error
            and "clean unload OK" in result.stdout
        )
    finally:
        host.shutdown()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--mouse", action="store_true")
    modes.add_argument("--tails", action="store_true")
    modes.add_argument("--space", action="store_true")
    modes.add_argument("--tab", action="store_true")
    modes.add_argument("--punctuation", action="store_true")
    modes.add_argument("--pages", action="store_true")
    modes.add_argument("--edits", action="store_true")
    parser.add_argument("--wake", action="store_true")
    args = parser.parse_args()
    failures = []
    for arch in ("x64", "x86"):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(
                os.environ,
                {
                    "LOCALAPPDATA": tmp,
                    "ProgramW6432": str(DATA / "empty-program-files"),
                },
            ),
        ):
            if not run(
                arch,
                mouse=args.mouse,
                tails=args.tails,
                space=args.space,
                tab=args.tab,
                punctuation=args.punctuation,
                pages=args.pages,
                edits=args.edits,
                wake=args.wake,
            ):
                failures.append(arch)
    if failures:
        raise RuntimeError(failures)
    print(
        "PASS external edits and focus cancellation"
        if args.edits
        else "PASS continuations, receipts and privacy"
        if args.tails
        else "PASS pending pages, receipts and privacy"
        if args.pages
        else "PASS first page, receipts and privacy"
    )
