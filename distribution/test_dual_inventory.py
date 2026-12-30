"""Synthetic release checks. Never launch a file from a test archive."""

import unittest
import warnings
from email.message import Message
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from build import NATIVE, ROOT, stage_native
from dual_inventory import BASE
from solo_inventory import compare, declared_notices


class DualInventoryTests(unittest.TestCase):
    def test_default_keeps_original_native_pair(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage_native(root)
            for rel in [*NATIVE[:2], "native/setup.ps1"]:
                self.assertEqual((root / rel).read_bytes(), (ROOT / rel).read_bytes())

    def test_preview_rejects_stale_inputs_without_falling_back(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            dll = root / "native/diagnostics/solo/x64/EchoTIP.dll"
            dll.parent.mkdir(parents=True)
            dll.write_bytes(b"stale")
            with (
                patch("build.ROOT", root),
                self.assertRaisesRegex(ValueError, "unreviewed preview DLL"),
            ):
                stage_native(root / "app", preview=True)
            self.assertFalse((root / "app/native/setup.ps1").exists())

    def test_compare_includes_wrapper_and_payload(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "payload").mkdir()
            files = {"Start.cmd": b"first", "payload/main.py": b"input"}
            for name, data in files.items():
                (root / name).write_bytes(data)
            for change in (
                "same",
                "missing",
                "extra",
                "launcher",
                "payload",
                "duplicate",
            ):
                with self.subTest(change=change):
                    stream = BytesIO()
                    with ZipFile(stream, "w") as z:
                        if change != "missing":
                            z.writestr(
                                BASE + "Start.cmd",
                                b"other" if change == "launcher" else b"first",
                            )
                        z.writestr(
                            BASE + "payload/main.py",
                            b"extra" if change == "payload" else b"input",
                        )
                        if change == "extra":
                            z.writestr(BASE + "payload/extra.txt", b"unexpected")
                        if change == "duplicate":
                            with warnings.catch_warnings():
                                warnings.simplefilter("ignore", UserWarning)
                                z.writestr(BASE + "Start.cmd", b"first")
                    with ZipFile(stream) as z:
                        if change == "same":
                            compare(z, root, BASE)
                        else:
                            with self.assertRaises(ValueError):
                                compare(z, root, BASE)

    def test_license_metadata_covers_nested_files(self):
        headers = Message()
        headers["License-File"] = "LICENSE"
        headers["License-File"] = "vendor/COPYING"
        folder = "sample.dist-info/"
        metadata = folder + "METADATA"
        files = [folder + "licenses/" + name for name in ("LICENSE", "vendor/COPYING")]
        self.assertEqual(declared_notices(metadata, headers, files), files)
        with self.assertRaisesRegex(ValueError, "missing declared"):
            declared_notices(metadata, headers, files[:1])
        headers["License-File"] = "../LICENSE"
        with self.assertRaisesRegex(ValueError, "invalid license"):
            declared_notices(metadata, headers, files)
