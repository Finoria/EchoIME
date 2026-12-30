"""Isolated TSF check. Use --replay for synthetic offline responses."""

import argparse
import os
import subprocess
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import drama
from broker import Host
from lab.solo_phrase_background import require


def main(replay=None, early=False, cancel=False):
    lines = drama.groups(drama.parse(drama.DEMO))["阿澈"]
    actor = drama.analyze("阿澈", lines)
    host = Host(":memory:")
    host.set_context(True)
    host.workshop = drama.Session(
        host.route.project, {"阿澈": actor}, drama.AUTO, drama.SCENE
    )
    replies = []
    original = drama.suggest

    def observe(*args):
        tail = original(*args)
        if tail:
            replies.append(tail)
        return tail

    with patch("drama.suggest", observe):
        host.start()
        try:
            require(
                host.ready.wait(10) and not host.error and not host.policy.private,
                "startup",
            )
            for arch in ("x86", "x64"):
                replies.clear()
                if replay is not None:
                    replay.reset_mock()
                exe = (
                    Path(__file__).resolve().parents[1]
                    / "native/diagnostics/digits"
                    / arch
                    / "Smoke.exe"
                )
                env = {k: v for k, v in os.environ.items() if not k.startswith("ECHO_")}
                env.update(ECHO_ACTOR_TABS="1", ECHO_TEST_MODIFIER="N")
                if early:
                    env["ECHO_EARLY_ACTOR_TAB"] = "1"
                if cancel:
                    env["ECHO_ACTOR_CANCEL"] = "1"
                proc = subprocess.run(
                    [str(exe)],
                    cwd=exe.parent,
                    env=env,
                    capture_output=True,
                    timeout=20,
                    check=False,
                    encoding="utf8",
                    errors="replace",
                )
                require(
                    proc.returncode == 0 and "clean unload OK" in proc.stdout,
                    proc.stdout[-450:],
                )
                (line,) = [
                    l for l in proc.stdout.splitlines() if l.startswith("ACTOR suffix ")
                ]
                suffix = b"".join(
                    int(v, 16).to_bytes(2, "little") for v in line.split()[2:]
                ).decode("utf-16-le")
                require(replies[:1] == [suffix], "actor output mismatch")
                if cancel:
                    require(
                        "ACTOR cancelled by selection, text, focus and Escape"
                        in proc.stdout,
                        "rebuild cancellation diagnostics",
                    )
                else:
                    require(len(replies) == 1, "duplicate actor output")
                if early:
                    require(
                        "ACTOR delayed second Tab" in proc.stdout, "rebuild diagnostics"
                    )
                if replay is not None:
                    require(
                        replay.call_count == (5 if cancel else 1),
                        f"unexpected requests {replay.call_count}",
                    )
                    require(
                        suffix == "，别开，先确认身份。", "unexpected synthetic suffix"
                    )
                print(
                    "PASS",
                    arch,
                    "two Tab actions and exact suffix",
                    f"offline calls {replay.call_count}"
                    if replay is not None
                    else "local 9B",
                    flush=True,
                )
        finally:
            host.shutdown()
        require(not host.error and not host.worker.is_alive(), "shutdown")


def synthetic(instruction, data, *args, **kwargs):
    if "已经写好" not in data:
        return "多用短句，先制止再解释。"
    time.sleep(0.45)
    return data["已经写好"] + "，别开，先确认身份。"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dual", action="store_true")
    parser.add_argument("--replay", action="store_true")
    parser.add_argument("--early", action="store_true")
    parser.add_argument("--cancel", action="store_true")
    options = parser.parse_args()
    if options.early and not options.replay:
        parser.error("--early requires --replay")
    if options.cancel and not options.early:
        parser.error("--cancel requires --early")
    with (
        tempfile.TemporaryDirectory() as temp,
        patch.dict(os.environ, {"LOCALAPPDATA": temp, "APPDATA": temp}),
    ):
        if options.replay:
            with (
                patch("drama.chat", side_effect=synthetic) as replay,
                patch(
                    "http.client.HTTPConnection.connect",
                    side_effect=AssertionError("offline"),
                ),
            ):
                main(replay, options.early, options.cancel)
        else:
            main()
