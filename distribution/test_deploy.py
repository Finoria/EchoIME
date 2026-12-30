"""Synthetic installation failure tests, no registry or application processes."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import deploy


class Installation(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.app = self.root / "app"
        self.src = self.root / "src"

    def fixture(self, folder, mark, content):
        names = ["runtime/python.exe", "runtime/pythonw.exe", "broker.py"]
        if mark == deploy.SOLO:
            names.extend(
                [
                    "Trial.cmd",
                    "Start.cmd",
                    "solo_entry.py",
                    "dictionary/base_dict/solo.db",
                ]
            )
        else:
            names.append("Host.cmd")
        for name in names:
            path = folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        (folder / mark).write_text(json.dumps(deploy.listing(folder, mark)), "ascii")

    def test_failed_swap_restores_previous(self):
        original = Path.rename

        def interrupted(path, target):
            if path.name == "new":
                raise PermissionError("simulated locked directory")
            return original(path, target)

        for mark in (deploy.MARK, deploy.SOLO):
            with self.subTest(mark=mark):
                self.fixture(self.app, mark, b"old")
                self.fixture(self.src, mark, b"new")
                with (
                    patch.object(Path, "rename", interrupted),
                    patch.object(deploy, "check"),self.assertRaises(PermissionError)
                ):
                    deploy.deploy(self.src, self.root, "install", mark)
                self.assertEqual((self.app / "broker.py").read_bytes(), b"old")
                self.assertFalse((self.root / "previous").exists())
                deploy.deploy(self.src, self.root, "remove", mark)
                deploy.remove_owned(self.src, deploy.verify(self.src, mark), mark)

    def test_interrupted_upgrade_requires_explicit_restore(self):
        previous = self.root / "previous"
        self.fixture(previous, deploy.SOLO, b"old")
        self.fixture(self.src, deploy.SOLO, b"new")
        with patch.object(deploy, "check") as check:
            for action in ("install", "remove"):
                with self.assertRaises(ValueError):
                    deploy.deploy(self.src, self.root, action, deploy.SOLO)
            with self.assertRaises(ValueError):
                deploy.deploy(self.src, self.root, "restore", deploy.MARK)
            foreign = previous / "notes.txt"
            foreign.write_bytes(b"keep")
            with self.assertRaises(ValueError):
                deploy.deploy(self.src, self.root, "restore", deploy.SOLO)
            self.assertEqual(foreign.read_bytes(), b"keep")
            foreign.unlink()
            deploy.deploy(self.src, self.root, "restore", deploy.SOLO)
            check.assert_not_called()
        self.assertEqual((self.app / "broker.py").read_bytes(), b"old")
        self.assertFalse(previous.exists())

    def test_first_install_failure_leaves_no_active_app(self):
        self.fixture(self.src, deploy.MARK, b"new")
        with patch.object(
            deploy, "check", side_effect=[None, None, RuntimeError("final path")]
        ), self.assertRaisesRegex(RuntimeError, "Final check failed"):
            deploy.deploy(self.src, self.root, "install")
        self.assertFalse(self.app.exists())
        self.assertFalse((self.root / "previous").exists())
        failed, = self.root.glob("failed-*/app")
        self.assertEqual(deploy.verify(failed), deploy.verify(self.src))
        with patch.object(deploy, "check"):
            deploy.deploy(self.src, self.root, "install")
        self.assertEqual(deploy.verify(self.app), deploy.verify(self.src))

    def test_restore_refuses_busy_backup(self):
        previous = self.root / "previous"
        self.fixture(previous, deploy.MARK, b"old")
        with patch.object(deploy, "check_unused", side_effect=RuntimeError("busy")):
            with self.assertRaisesRegex(RuntimeError, "busy"):
                deploy.deploy(self.src, self.root, "restore")
        self.assertFalse(self.app.exists())
        deploy.verify(previous)

    def test_existing_app_is_never_overwritten_by_restore(self):
        previous = self.root / "previous"
        self.fixture(self.app, deploy.MARK, b"live")
        self.fixture(previous, deploy.MARK, b"old")
        with self.assertRaises(ValueError):
            deploy.deploy(self.src, self.root, "restore")
        self.assertEqual((self.app / "broker.py").read_bytes(), b"live")
        self.assertEqual((previous / "broker.py").read_bytes(), b"old")

    def test_final_folder_failure_retains_new_files_and_old_app(self):
        def check(path, mark):
            if path == self.app:
                (path / "extra.txt").write_bytes(b"keep")
                raise RuntimeError("synthetic failure")

        data = self.root / "data" / "memory.db"
        data.parent.mkdir()
        data.write_bytes(b"sentinel")
        for mark in (deploy.MARK, deploy.SOLO):
            with self.subTest(mark=mark):
                self.fixture(self.app, mark, b"old")
                self.fixture(self.src, mark, b"new")
                with patch.object(deploy, "check", check), self.assertRaisesRegex(
                    RuntimeError, "Final check failed"
                ):
                    deploy.deploy(self.src, self.root, "install", mark)
                self.assertEqual(data.read_bytes(), b"sentinel")
                self.assertEqual((self.app / "broker.py").read_bytes(), b"old")
                self.assertFalse((self.root / "previous").exists())
                backups = list(self.root.glob("failed-*/app/extra.txt"))
                self.assertEqual(len(backups), 1 if mark == deploy.MARK else 2)
                self.assertTrue(all(p.read_bytes() == b"keep" for p in backups))
                for path in (self.app, self.src):
                    deploy.remove_owned(path, deploy.verify(path, mark), mark)

    def test_wrong_edition_cannot_remove(self):
        self.fixture(self.app, deploy.MARK, b"dual")
        with self.assertRaises(ValueError):
            deploy.deploy(self.src, self.root, "remove", deploy.SOLO)
        self.assertEqual((self.app / "broker.py").read_bytes(), b"dual")

    def test_changed_payload_before_upgrade(self):
        self.fixture(self.app, deploy.SOLO, b"old")
        self.fixture(self.src, deploy.SOLO, b"new")
        (self.src / "Trial.cmd").write_bytes(b"corrupt")
        with self.assertRaises(ValueError):
            deploy.deploy(self.src, self.root, "install", deploy.SOLO)
        self.assertEqual((self.app / "Trial.cmd").read_bytes(), b"old")


if __name__ == "__main__":
    unittest.main()
