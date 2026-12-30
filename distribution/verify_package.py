"""Exercise an extracted release with a temporary installation and synthetic data."""

import argparse
import json
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from deploy import MARK, listing
from dual_inventory import audit_archive


def verify_release(package, *, preview=False):
    with TemporaryDirectory() as tmp:
        home = Path(tmp)
        source = home / "解压 测试" / "Echo-Preview"
        root = home / "沙盒" / "EchoIME-Preview"
        env = dict(os.environ, LOCALAPPDATA=str(root.parent), PYTHONPATH="ignored")
        with ZipFile(package) as z:
            report = audit_archive(z, preview=preview)
            print("PASS dual inventory", report["files"], "files", flush=True)
            z.extractall(source.parent)

        def invoke(action, fail=False):
            result = subprocess.run(
                [
                    source / "payload/runtime/python.exe",
                    "-I",
                    "-B",
                    "-X",
                    "utf8",
                    source / "deploy.py",
                    action,
                ],
                env=env,
                cwd=source,
                check=False,
                capture_output=True,
                encoding="utf8",
                timeout=120,
            )
            print(action, result.returncode, result.stdout, flush=True)
            if fail:
                assert (
                    result.returncode and "Unexpected or changed files" in result.stderr
                ), result.stderr
            else:
                assert not result.returncode, result.stderr

        # Exercise the same launcher users see, including the read-only component report.
        result = subprocess.run(
            [
                Path(os.environ["SystemRoot"]) / "System32/cmd.exe",
                "/d",
                "/c",
                "Check.cmd",
            ],
            check=False,
            cwd=source,
            env=env,
            input=b"\r\n",
            capture_output=True,
            timeout=145,
        )
        marker = f"Echo native {report['native_version']} / ".encode()
        assert (
            result.returncode == 0
            and marker in result.stdout
            and b"PASS bundled" in result.stdout
        ), (result.stdout, result.stderr)
        print(
            "PASS Check.cmd", result.stdout.split(marker)[1].splitlines()[0], flush=True
        )
        assert not root.exists()
        invoke("install")
        app = root / "app"
        data = root / "data"
        data.mkdir()
        sentinel = data / "memory.db"
        sentinel.write_bytes(b"synthetic")
        subprocess.run(
            [
                app / "runtime/python.exe",
                "-E",
                "-s",
                "-B",
                "-c",
                "import memory,broker,center,echo_dual; assert memory.data_folder()==memory.Path.cwd().parent/'data'",
            ],
            env=env,
            cwd=app,
            check=True,
        )
        assert "restore" in (source / "Restore.cmd").read_text("ascii")
        app.rename(root / "previous")
        invoke("restore")
        assert app.is_dir() and not (root / "previous").exists()
        assert sentinel.read_bytes() == b"synthetic"
        invoke("install")
        # Simulate a valid older release. The new installer must replace it.
        (app / "Host.cmd").write_text("old release", encoding="ascii")
        (app / MARK).write_text(json.dumps(listing(app)), encoding="ascii")
        invoke("install")
        assert (app / "Host.cmd").read_bytes() == (
            source / "payload/Host.cmd"
        ).read_bytes()
        assert sentinel.read_bytes() == b"synthetic"
        extra = app / "unknown.txt"
        extra.write_text("keep")
        invoke("remove", True)
        assert extra.read_text() == "keep"
        extra.unlink()
        invoke("remove")
        assert not app.exists() and sentinel.read_bytes() == b"synthetic"
        invoke("remove")
        print(
            "PASS offline install, repeat, foreign file guard, removal and data retention"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("--preview", action="store_true")
    args = parser.parse_args()
    verify_release(args.archive, preview=args.preview)
