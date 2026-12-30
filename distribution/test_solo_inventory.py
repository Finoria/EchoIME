"""Offline regression for the file and version gates."""

import hashlib
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from check_solo_wake import compare_runtime
from solo_inventory import (
    APP,
    PREVIEW,
    check_paths,
    check_versions,
    check_wrapper,
    extract_checked,
    preview_script,
    verify_preview,
)


class InventoryTests(unittest.TestCase):
    def test_solo_comparison_precedes_extraction(self):
        for name in ("Echo-Solo", "Echo-Solo-Setup"):
            with self.subTest(name=name), TemporaryDirectory() as folder:
                tmp = Path(folder)
                reference = tmp / "reference"
                reference.mkdir()
                (reference / "Start.cmd").write_bytes(b"start")
                dest = tmp / "extract" / name
                archive = tmp / "case.zip"
                for content in (b"other", b"start"):
                    with ZipFile(archive, "w") as z:
                        z.writestr(name + "/Start.cmd", content)
                    if content == b"other":
                        with self.assertRaisesRegex(ValueError, "file mismatch"):
                            extract_checked(archive, dest, reference)
                        self.assertFalse(dest.parent.exists())
                    else:
                        extract_checked(archive, dest, reference)
                        self.assertEqual((dest / "Start.cmd").read_bytes(), content)

    def test_preview_is_fresh_only(self):
        script = preview_script().decode("ascii").splitlines()
        self.assertEqual(script[1], "$FreshOnly=$true")
        self.assertIn("$version=Join-Path $root '0.9.2'", script)
        for arch, digest in PREVIEW.items():
            self.assertIn(f"    {arch}='{digest}'", script)

    def test_preview_rejects_unreviewed_binaries(self):
        for arch in PREVIEW:
            with self.subTest(arch=arch), self.assertRaises(ValueError):
                verify_preview(arch, b"unexpected")

    def test_runtime_reference_uses_bytes_and_exact_file_set(self):
        with TemporaryDirectory() as folder:
            app = Path(folder)
            file = "runtime/python.exe"
            manifest = json.dumps({file: hashlib.sha256(b"original").hexdigest()})
            (app / "Solo.manifest").write_text(manifest, encoding="utf8")
            archive = app / "reference.zip"
            for change in ("same", "missing", "extra", "modified"):
                with self.subTest(change=change):
                    with ZipFile(archive, "w") as z:
                        z.writestr(APP + "Solo.manifest", manifest)
                        if change != "missing":
                            z.writestr(
                                APP + file,
                                b"altered" if change == "modified" else b"original",
                            )
                        if change == "extra":
                            z.writestr(APP + "runtime/extra.dll", b"extra")
                    if change == "same":
                        compare_runtime(app, archive)
                    else:
                        with self.assertRaises(ValueError):
                            compare_runtime(app, archive)

    def test_runtime_files(self):
        check_paths([APP + "dictionary/base_dict/solo.db", APP + "runtime/LICENSE.txt"])

    def test_private_artifacts(self):
        for rel in (
            "projects.db",
            "data/memory.db-wal",
            "history.jsonl",
            "trace.LOG",
            "crash.dmp",
            "app.sqlite3",
        ):
            with self.subTest(rel=rel), self.assertRaises(ValueError):
                check_paths([APP + rel])

    def test_unexpected_path(self):
        for rel in ("../src.py", "a:b", "c\\d", "a//b"):
            with self.subTest(rel=rel), self.assertRaises(ValueError):
                check_paths([APP + rel])

    def test_collisions(self):
        with self.assertRaises(ValueError):
            check_paths([APP + "x.py", APP + "X.py"])

    def test_wrapper(self):
        files = [
            "Echo-Solo-Setup/Echo.cmd",
            "Echo-Solo-Setup/使用说明.txt",
            APP + "main.py",
        ]
        check_wrapper(files, ())
        for changed in (files[1:], files + ["Echo-Solo-Setup/extra.cmd"]):
            with self.assertRaises(ValueError):
                check_wrapper(changed, ())

    def test_pins(self):
        self.assertEqual(check_versions("numpy==1", {"numpy": "1"}), {"numpy": "1"})
        for actual in ({"numpy": "2"}, {}, {"numpy": "1", "other": "1"}):
            with self.assertRaises(ValueError):
                check_versions("numpy==1", actual)


if __name__ == "__main__":
    unittest.main()
