import sqlite3
import unittest
from datetime import date, timedelta
from uuid import uuid4

from activity import EMPTY, SCHEMA, Activity, Policy, days, executable


class ActivityTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.execute(SCHEMA)
        self.day = date(2026, 12, 13)
        self.a = Activity(lambda: self.day)
        self.a.begin(1, "0101")

    def send(self, *msgs):
        for m in msgs:
            self.a.record(1, "0101", m)
        self.a.flush(self.db)

    def test_group(self):
        self.send("#O", "#O", "#0,3,0", "#0,3,0")
        self.send("#2,2,2", "#2,4,4")
        self.assertEqual(days(self.db, 1, self.day)[0][1], (9, 1, 1, 1, 1, 6))
        self.a.begin(1, "0101")
        self.send("#O", "#0,6,4")
        self.assertEqual(days(self.db, 1, self.day)[0][1], (15, 2, 2, 2, 2, 10))

    def test_midnight(self):
        self.send("#O", "#1,1,0")
        self.day += timedelta(days=1)
        self.send("#2,3,3")
        self.assertEqual(
            [v for _, v in days(self.db, 3, self.day)],
            [(3, 0, 0, 0, 0, 3), (1, 1, 0, 1, 1, 0), EMPTY],
        )

    def test_reset(self):
        self.send("#1,3,0")
        self.a.record(1, "0101", "#O")
        self.a.clear(self.db)
        self.send("#2,3,3", "#O")
        self.assertEqual(self.db.execute("select * from echo_daily").fetchall(), [])

    def test_ignore(self):
        self.a.record(1, "0102", "#O")
        self.send("#2,2,2", "#0,3,4", "#0,999,0", "#wojt")
        self.a.forget(1)
        self.send("#O")
        self.assertFalse(self.db.execute("select * from echo_daily").fetchall())

    def test_policy(self):
        p = Policy(uuid4().hex)
        self.addCleanup(p.view.close)
        p.update(False, [r"C:\Apps\编辑器.EXE"], True)
        self.assertTrue(p.blocked("编辑器.exe"))
        self.assertFalse(p.blocked("新编辑器.exe"))
        old = p.version
        p.update(True, [], True)
        self.assertTrue(p.blocked("test.exe"))
        self.assertGreater(p.version, old)
        for bad in ["", "*.exe", "foo", "*.com", "test.exe\nfoo.exe"]:
            with self.assertRaises(ValueError):
                executable(bad)
