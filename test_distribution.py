"""Disposable app trees only. Never invoke registration or the installed host."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from distribution import deploy


class DeploymentTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "local"
        self.source = Path(tmp.name) / "package"
        self.app = self.root / "app"
        for path, version in [(self.source, "new"), (self.app, "old")]:
            (path / "runtime").mkdir(parents=True)
            for file in (
                "broker.py",
                "Host.cmd",
                "runtime/python.exe",
                "runtime/pythonw.exe",
            ):
                (path / file).write_text(version)
            (path / deploy.MARK).write_text(json.dumps(deploy.listing(path)))
        self.check = patch.object(deploy, "check")
        self.check.start()
        self.addCleanup(self.check.stop)

    def test_rename_rollback(self):
        rename = Path.rename

        def fail(path, target):
            if path.name == "new":
                raise PermissionError("busy")
            return rename(path, target)

        with patch.object(Path, "rename", new=fail), self.assertRaises(PermissionError):
            deploy.deploy(self.source, self.root, "install")
        self.assertEqual((self.app / "broker.py").read_text(), "old")
        deploy.verify(self.app)

    def test_changed_payload(self):
        (self.source / "broker.py").write_text("invalid")
        with self.assertRaises(ValueError):
            deploy.deploy(self.source, self.root, "install")
        self.assertEqual((self.app / "broker.py").read_text(), "old")

    def test_busy_app(self):
        with patch.object(deploy, "check_unused", side_effect=RuntimeError("busy")):
            for action in ("remove", "install"):
                with self.assertRaises(RuntimeError):
                    deploy.deploy(self.source, self.root, action)
                deploy.verify(self.app)
