"""Exercise the independent service with diagnostic-only, isolated TSF clients."""

import argparse
import os
import subprocess
import tempfile
from pathlib import Path
from queue import Queue
from unittest.mock import patch

from lab.build_solo import DATA


class Signals(Queue):
    """Count signals without copying their content into diagnostic output."""

    contexts = 0
    receipts = 0
    forbidden = 0
    blocked = False

    def put(self, item, *args, **kwargs):
        if item is not None:
            _, seq, _, code, before = item
            if seq:
                self.contexts += int("\n" in before)
                self.receipts += int(code.startswith(("#0,", "#1,")))
                if self.blocked and (before or code.startswith(("!", "#", "~"))):
                    self.forbidden += 1
        return super().put(item, *args, **kwargs)


def exercise(host, audit, mode, arch, fixed_keys=False):
    from lab.solo_trial import configure

    blocked = mode != "context"
    audit.contexts = audit.receipts = 0
    audit.blocked = blocked
    configure(
        host,
        ("smoke.exe",) if mode == "exclude" else (),
        mode == "private",
        True,
        False,
        False,
        True,
    )
    exe = (
        Path(__file__).resolve().parents[1]
        / "native/diagnostics/digits"
        / arch
        / "Smoke.exe"
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("ECHO_")}
    env["ECHO_SPACE_STRESS"] = "1"
    if fixed_keys:
        env["ECHO_TEST_MODIFIER"] = "N"
    if blocked:
        env["ECHO_BASIC_TEST"] = "1"
    print(mode, arch, flush=True)
    result = subprocess.run(
        [str(exe)],
        check=False,
        env=env,
        cwd=exe.parent,
        timeout=75,
        capture_output=True,
        encoding="utf8",
        errors="replace",
    )
    print(result.stdout, result.stderr, flush=True)
    probes, sep, real = result.stdout.partition("END simulated refusals")
    print(
        "contexts",
        audit.contexts,
        "commits",
        audit.receipts,
        "forbidden",
        audit.forbidden,
        flush=True,
    )
    if host.error or audit.forbidden:
        raise RuntimeError("unexpected broker error or blocked input metadata")
    return (
        result.returncode == 0
        and sep
        and ("TEST synthetic modifiers only" in probes) == fixed_keys
        and all(
            "reason=" + reason + " " in probes
            for reason in ("ctrl", "shift", "no-composition")
        )
        and "SPACE total=100 refused=0 missing=0 wrong=0" in real
        and "paging and password exclusion OK" in real
        and audit.receipts == (0 if blocked else 100)
        and bool(audit.contexts) != blocked
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--wake", action="store_true")
    parser.add_argument("--fixed-keys", action="store_true")
    args = parser.parse_args()
    with (
        tempfile.TemporaryDirectory() as root,
        patch.dict(
            os.environ,
            {"LOCALAPPDATA": root, "ProgramW6432": str(DATA / "empty-program-files")},
        ),
    ):
        from lab.solo_host import BASE, SoloHost
        from lab.solo_trial import configure

        if BASE is not None:
            raise RuntimeError("requires independent engine")
        host = SoloHost(Path(root) / "test.db")
        if args.wake:
            from lab.solo_wake import Wake

            host.transport = Wake()
        host.events = audit = Signals()
        configure(host, (), False, True, False, False, True)
        host.start()
        try:
            if not host.ready.wait(10) or host.error:
                raise RuntimeError(host.error or "startup timeout")
            host.request("add", "试用", "林熙遥", "lin xi yao").result(5)
            failures = []
            for mode in ("context", "private", "exclude"):
                for arch in ("x64", "x86"):
                    if not exercise(host, audit, mode, arch, args.fixed_keys):
                        failures.append((mode, arch))
            if failures:
                raise RuntimeError(failures)
            print("PASS 600 synthetic commits and privacy checks")
        finally:
            host.shutdown()


if __name__ == "__main__":
    main()
