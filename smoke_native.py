"""Windows test. Use --live only after install to switch the test process to Echo."""

import os
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from adapt import Store, evaluate
from broker import Host
from cassotis import Dictionary, Model
from feedback import Signal
from memory import Memory
from predict import rank


def seed_personal_model(mem):
    """A temporary, verifiable change in ranking without any correction rules."""
    timer = [time.time() - 120]
    db = Store(mem.db, lambda: timer[0])
    lex = Dictionary()
    lm = Model()
    try:
        words = lex.lookup("yiyi")
        scores = {b: lm.score(b, words) for b in ("", "这事非常有")}
        for i in range(96):
            timer[0] += 1
            context = list(scores)[i % 2]
            db.record(
                "试用",
                "yiyi",
                context,
                words,
                {},
                scores[context],
                "意义" if i % 2 else "异议",
            )
        job = db.snapshot("试用")
        model, result = evaluate(job.rows, {})
        if not result["promote"] or not db.publish(job, model, result):
            raise RuntimeError("model not accepted")
        top = rank(words, {}, scores[""])[0]
        changed = rank(words, db.apply("试用", "yiyi", "", words, {}), scores[""])[0]
        if (top, changed) != ("意义", "异议"):
            raise RuntimeError("personal model did not change ranking")
        print("personal ranker verified without lab feedback", flush=True)
    finally:
        lex.close()
        lm.close()


def main(host_factory=Host, *, solo_tabs=False):
    with tempfile.TemporaryDirectory() as folder:
        os.environ["LOCALAPPDATA"] = folder
        source = "--from-source" in sys.argv
        focus_fix = "--focus-fix" in sys.argv
        if focus_fix and (source or "--live" in sys.argv or solo_tabs):
            raise ValueError("--focus-fix is only for the isolated daily hotfix")
        if source and ("--live" in sys.argv or solo_tabs):
            raise ValueError("--from-source requires an isolated ordinary harness")
        exe_name = "Live.exe" if "--live" in sys.argv else "Smoke.exe"
        if source:
            exe_name = "ContextSmoke.exe"
        folder_bin = (
            Path(__file__).resolve().parent
            / "native"
            / ("diagnostics/solo" if solo_tabs or source else "bin")
        )
        if focus_fix:
            folder_bin = folder_bin.parent / "diagnostics/focus"
        tools = [folder_bin / a / exe_name for a in ("x64", "x86")]
        db = Path(folder) / "smoke.db"
        mem = Memory(db)
        mem.learn("试用", "linxiyao", "林熙遥")
        mem.adjust(("试用", "linxiyao", "林熙遥"), pin=True)
        context = "--context" in sys.argv
        if context:
            for py, w in zip(("gu", "xing", "lan"), "顾星澜"):
                mem.learn("试用", py, w)
                mem.adjust(("试用", py, w), pin=True)
        trained = "--trained" in sys.argv
        learn = trained or "--learn" in sys.argv
        if trained:
            seed_personal_model(mem)
        else:
            for _ in range(3):
                mem.feedback.add("试用", "", Signal("同音纠正", "yiyi", "意义", "异议"))
        adaptive = "--adaptive" in sys.argv
        if adaptive:
            for _ in range(6):
                mem.feedback.add("试用", "", Signal("跳过", tail=1))
        mem.close()
        host = host_factory(db, use_feedback=not trained)
        if adaptive:
            host.mode = "自适应"
        basic = "--private" in sys.argv or "--exclude" in sys.argv
        host.policy.update(
            "--private" in sys.argv,
            [exe_name.upper()] if "--exclude" in sys.argv else [],
            True,
        )
        if basic:
            os.environ["ECHO_BASIC_TEST"] = "1"
            host.set_context(True)
            host.configure_learning(True, True)
        elif context:
            os.environ["ECHO_CONTEXT_TEST"] = "1"
            host.set_context(True)
            host.configure_learning(False, True)
        elif learn:
            host.configure_learning(True, False)
        from queue import Queue

        class Audit(Queue):
            leaks = 0
            contexts = 0

            def put(self, item, *args, **kw):
                if item is None:
                    return super().put(item, *args, **kw)
                _, seq, _app, py, before = item
                if seq and basic and (before or py.startswith(("~", "!", "#"))):
                    self.leaks += 1
                if before and "\n" in before:
                    self.contexts += 1
                return super().put(item, *args, **kw)

        host.events = Audit()
        host.start()
        try:
            if not host.ready.wait(8) or host.error:
                raise RuntimeError(host.error)
            for exe in tools:
                print(exe.parent.name, flush=True)
                if focus_fix:
                    subprocess.run(
                        [str(exe)],
                        cwd=exe.parent,
                        env=dict(os.environ, ECHO_FIRST_FOCUS="0"),
                        timeout=24,
                        check=True,
                    )
                    if basic and host.events.leaks:
                        raise AssertionError("Unexpected context in restricted mode")
                if context:
                    with sqlite3.connect(db) as temporary:
                        temporary.execute(
                            "DELETE FROM events WHERE source='Echo 自动组词'"
                        )
                    temporary.close()
                host.events.contexts = 0
                host.activity.pending.clear()
                old = host.learning.receipts
                subprocess.run([str(exe)], cwd=exe.parent, timeout=24, check=True)
                time.sleep(0.1)
                print(
                    "receipts",
                    host.learning.receipts - old,
                    "learning status",
                    host.learn_error,
                    flush=True,
                )
                # 11 short commits. No receipt for punctuation alone, tail Tab, raw text, Esc or password.
                counts = list(host.activity.pending.values())
                print("daily totals", counts, flush=True)
                if basic:
                    assert not counts and host.events.leaks == 0
                elif context:
                    assert host.events.contexts > 0
                elif solo_tabs:
                    assert len(counts) == 1
                    han, choices, first, offers, taken, extra = counts[0]
                    assert (
                        choices == 11
                        and first == 7
                        and taken == 2
                        and extra == 8
                        and han == 52
                    ), counts
                elif not context:
                    assert len(counts) == 1
                    han, choices, first, offers, taken, extra = counts[0]
                    assert (
                        choices == 11
                        and first == 10
                        and offers >= taken == 4
                        and extra == 15
                        and han == 52
                    ), counts
                expected = 0 if basic else 14 if context else 11 if learn else 0
                if host.learning.receipts - old != expected or host.learn_error:
                    raise RuntimeError("unexpected number of valid receipts")
            if "--dual" in sys.argv:
                assert host.engine.disabled is None, host.engine.disabled
                if basic:
                    assert host.engine.fast is None
                elif context:
                    assert host.engine.fast is not None
            conn = sqlite3.connect(db)
            rows = conn.execute("SELECT count(*) FROM choices").fetchone()[0]
            if context:
                assert conn.execute(
                    "SELECT count(*) FROM events WHERE py='guxinglan' AND word='顾星澜' AND source='Echo 自动组词'"
                ).fetchone()[0]
            conn.close()
            print("training samples", rows)
            if rows != (96 if trained else 0) + (22 if learn else 0):
                raise RuntimeError("sample consent mismatch")
            if "--live" in sys.argv:
                for exe in tools:
                    editor = exe.with_name("Editor.exe")
                    subprocess.run(
                        [str(editor)], cwd=editor.parent, timeout=15, check=True
                    )
        finally:
            host.shutdown()
        for exe in tools:
            subprocess.run(
                [str(exe), "offline"], cwd=exe.parent, timeout=10, check=True
            )


if __name__ == "__main__":
    main()
