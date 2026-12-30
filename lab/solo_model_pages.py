"""Test post-ranking expansion only in a disposable Solo broker and TSF client."""

import os
import subprocess
import tempfile
from pathlib import Path
from threading import Event
from unittest.mock import patch

from lab.build_solo import DATA
from lab.solo_first import Receipts
from lab.solo_postrank import supplement
from lab.solo_rescue import additions


def expand(model, before, after, query_info, visible):
    key, q = query_info
    if before or after or q.weights or len(visible) != 18 or key in model.homophones:
        return visible
    return supplement(visible, additions(model.lex.decoder, key, q), limit=22)


def run(arch, mode):
    from lab.solo_host import BASE, SoloHost
    from lab.solo_trial import configure

    if BASE is not None:
        raise RuntimeError("independent engine required")
    exe = (
        Path(__file__).resolve().parents[1]
        / "native/diagnostics/digits"
        / arch
        / "Smoke.exe"
    )
    host = SoloHost(":memory:")
    host.events = audit = Receipts()
    basic = mode != "normal"
    configure(
        host,
        ("smoke.exe",) if mode == "excluded" else (),
        mode == "private",
        False,
        False,
        False,
        expressions=True,
    )
    create = host.open_predictor
    show = host.show
    changed = Event()
    ranks = []
    finals = []
    delayed = []
    stale = []
    pending = []

    def predictor():
        worker = create()
        rank = worker.rank_query

        def ranked(before, after, query_info, capture):
            key = query_info[0]
            old = rank(before, after, query_info, capture)
            new = expand(worker.model, before, after, query_info, old)
            if new[: len(old)] != old:
                raise RuntimeError("original choices displaced")
            ranks.append(key)
            # Hold the second NBC result until the broker receives a replacement.
            if key == "nbc" and ranks.count(key) == 2:
                delayed.append(changed.wait(1))
            return new

        worker.rank_query = ranked
        return worker

    def observe(h, seq, stage, label, words, parts=()):
        key = label.replace(" ", "").replace("'", "")
        if key == "nbz" and stage == "D":
            changed.set()
        if key == "nbc" and stage == "D":
            pending.append(seq)
        if len(pending) >= 2 and seq == pending[1] and stage in ("R", "F"):
            stale.append(seq)
        if stage == "F" and key in ("nbc", "nbz", "yu"):
            finals.append((seq, key, len(words)))
        return show(h, seq, stage, label, words, parts)

    host.open_predictor = predictor
    host.show = observe
    host.start()
    try:
        if not host.ready.wait(10) or host.error:
            raise RuntimeError(host.error or "startup timeout")
        env = {k: v for k, v in os.environ.items() if not k.startswith("ECHO_")}
        env["ECHO_MODEL_PAGES"] = "1"
        if basic:
            env["ECHO_BASIC_TEST"] = "1"
        result = subprocess.run(
            [str(exe)],
            check=False,
            cwd=exe.parent,
            env=env,
            capture_output=True,
            encoding="utf8",
            errors="replace",
            timeout=30,
        )
        summary = [(key, n) for _, key, n in finals]
        print(
            arch,
            mode,
            "rank calls",
            len(ranks),
            "finals",
            summary,
            "held",
            delayed,
            "stale",
            len(stale),
            "receipts",
            [code for _, code in audit.selected],
            result.stdout,
            result.stderr,
            flush=True,
        )
        if basic:
            ok = (
                not ranks
                and not pending
                and not finals
                and not audit.selected
                and "Private dictionary only OK" in result.stdout
            )
        else:
            expected = [
                (seq, code)
                for (seq, _, _), code in zip(finals, ["!F19", "!F20", "!F31"])
            ]
            ok = (
                summary == [("nbc", 22), ("nbz", 22), ("yu", 60), ("nbc", 22)]
                and len(set(pending)) == len(pending) == 3
                and delayed == [True]
                and not stale
                and audit.selected == expected
                and "Model page four" in result.stdout
            )
        return (
            ok
            and result.returncode == 0
            and "clean unload OK" in result.stdout
            and not host.error
            and not host.learn_error
            and not host.activity.preferences
            and not host.activity.sessions
        )
    finally:
        host.shutdown()


if __name__ == "__main__":
    failures = []
    for arch in ("x64", "x86"):
        for mode in ("normal", "private", "excluded"):
            with (
                tempfile.TemporaryDirectory() as temp,
                patch.dict(
                    os.environ,
                    {
                        "LOCALAPPDATA": temp,
                        "ProgramW6432": str(DATA / "empty-program-files"),
                    },
                ),
            ):
                if not run(arch, mode):
                    failures.append((arch, mode))
    if failures:
        raise RuntimeError(failures)
    print("PASS model pages and privacy")
