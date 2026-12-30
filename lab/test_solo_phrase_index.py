import json
import tempfile
import unittest
from collections import Counter
from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock

from lab.solo_phrase_cache import lookup
from lab.solo_phrase_index import LIMIT, encode, load


class IndexTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "index"
        self.rev = ["test"]
        self.batch = ("你登录", "你打理")

    def read(self, raw):
        self.path.write_bytes(raw)
        return load(self.path, sha256(raw).digest(), self.rev)

    def test_roundtrip(self):
        table = {(False, self.batch): (), (True, self.batch): self.batch[::-1]}
        index = self.read(encode(table, self.rev))
        for key, value in table.items():
            self.assertEqual(index.get(key), value)
        self.assertIsNone(index.get((True, self.batch[::-1])))
        self.assertIsNone(index.get((True, ("你登", "录你打理"))))
        model = Mock()
        self.assertEqual(lookup(index, model, self.batch, False, Counter()), ())
        model.score.assert_not_called()

    def test_changed_or_missing(self):
        raw = encode({(True, self.batch): self.batch}, self.rev)
        digest = sha256(raw).digest()
        self.assertIsNone(load(self.path, digest, self.rev))
        self.path.write_bytes(raw)
        self.assertIsNone(load(self.path, digest, ["old"]))
        self.path.write_bytes(raw + b" ")
        self.assertIsNone(load(self.path, digest, self.rev))
        self.assertIsNone(self.read(b"x" * (LIMIT + 1)))

    def test_reject_whole_index(self):
        first = ["N你登录", "0"]
        for bad in (
            first,
            ["W你打理", "1"],
            ["W你打理", "00"],
            ["W你打", "0"],
            ["X你打理", "0"],
            ["N" + "你打理" * 5, "0"],
            ["W你打理", None],
            None,
        ):
            with self.subTest(bad=bad):
                self.assertIsNone(
                    self.read(json.dumps([self.rev, [first, bad]]).encode())
                )
        self.assertIsNone(self.read(b"not JSON"))

    def test_last_slot_and_fallback(self):
        batch = tuple(f"我{i:02d}" for i in range(36))
        index = self.read(encode({(True, batch): (batch[-1],)}, self.rev))
        self.assertEqual(index.get((True, batch)), (batch[-1],))
        model = Mock()
        model.score.return_value = dict(zip(self.batch, [-17, -15]))
        stats = Counter()
        self.assertEqual(lookup(index, model, self.batch, True, stats), ("你打理",))
        self.assertEqual(stats, {"wide_miss": 1})
        self.assertEqual(len(index.rows), 1)
