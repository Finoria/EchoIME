"""Only synthetic choices, synthetic clocks and temporary databases."""

import json
import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

import expression
import layers
import voice
from adapt import Store, evaluate
from budget import Paused, Throttle, reason
from learning import Learning
from memory import Memory
from pipeline import Query
from predict import rank
from spaces import Directory, Route

WORDS = ["意义", "异议"]
CTX = ["这件事的", "提出了"]


class LearningTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "case.db"
        self.now = 1000.0
        self.mem = Memory(self.path, lambda: self.now)
        self.addCleanup(self.mem.close)
        self.session = Learning(self.mem, self.path, lambda: "", lambda: self.now)
        self.addCleanup(self.session.stop)
        self.db = self.session.store

    def test_snapshot_read_only_even_without_query_guard(self):
        self.record(2)
        db = self.session.open_snapshot()
        self.addCleanup(db.close)
        for conn in (self.mem.db, db):
            self.assertEqual(conn.execute("PRAGMA temp_store").fetchone(), (2,))
            self.assertEqual(conn.execute("PRAGMA trusted_schema").fetchone(), (0,))
        self.assertEqual(db.execute("PRAGMA query_only").fetchone(), (1,))
        self.assertEqual(len(Store.snapshot_from(db, "A").rows), 2)
        db.execute("PRAGMA query_only=OFF")
        with self.assertRaisesRegex(sqlite3.OperationalError, "readonly"):
            db.execute("CREATE TABLE should_fail (i INTEGER)")

    def test_missing_training_source_is_not_recreated(self):
        path = self.path.with_name("未创建 #1%.db")
        self.session.db_path = path
        with self.assertRaises(sqlite3.OperationalError):
            self.session.open_snapshot()
        self.assertFalse(path.exists())
        self.assertEqual(list(path.parent.glob("未创建*")), [])

    def record(self, n, p="A", rev=False):
        for i in range(n):
            self.now += 1
            y = i % 2
            self.assertTrue(
                self.db.record(p, "yiyi", CTX[y], WORDS, {}, {}, WORDS[y ^ rev])
            )

    def publish(self):
        self.record(40)
        job = self.db.snapshot("A")
        new, report = evaluate(job.rows, job.old)
        self.assertTrue(report["promote"])
        self.assertTrue(self.db.publish(job, new, report))

    def top(self, p, before):
        weights = self.db.apply(p, "yiyi", before, WORDS, {})
        return rank(WORDS, weights, {})[0]

    def test_context_model_not_frequency(self):
        self.publish()
        self.assertEqual(self.top("A", CTX[1]), "异议")
        self.assertEqual(self.top("A", CTX[0]), "意义")
        self.assertEqual(self.top("B", CTX[1]), "意义")
        count, rev, active, report = self.db.info("A")
        self.assertEqual((count, rev, active), (40, 1, True))
        self.assertEqual(report["new"], report["n"])
        self.assertGreater(report["new"], report["memory"])
        self.assertEqual(self.db.due(), [])
        self.assertTrue(Store(self.mem.db, self.mem.clock).project("A")[1])

    def test_reject_tie_and_unseen_drift(self):
        self.publish()
        self.record(8, rev=True)
        job = self.db.snapshot("A")
        _, report = evaluate(job.rows, job.old)
        self.assertFalse(report["promote"])
        self.assertTrue(self.db.guard("A"))
        self.assertFalse(self.db.info("A")[2])
        self.assertEqual(self.db.info("A")[3], {"rollback": "自动"})

    def test_guard_cannot_commit_the_enclosing_receipt(self):
        self.publish()
        self.record(8, rev=True)
        self.mem.db.execute("BEGIN IMMEDIATE")
        with patch("adapt.hits", side_effect=[0, 1, 8, 1, 8]):
            self.assertTrue(self.db.guard("A"))
        self.mem.db.rollback()
        self.assertTrue(self.db.info("A")[2])

    def test_holdout_not_used_for_fit(self):
        self.record(40)
        rows = self.db.snapshot("A").rows
        a, _ = evaluate(rows, {})
        changed = [
            (r, y ^ 1 if i >= 32 or i % 5 == 4 else y) for i, (r, y) in enumerate(rows)
        ]
        b, report = evaluate(changed, {})
        self.assertEqual(a, b)
        self.assertFalse(report["promote"])

    def test_blanket_frequency_not_promoted(self):
        for _ in range(40):
            self.now += 1
            self.db.record("A", "yiyi", "", WORDS, {}, {}, "异议")
        rows = self.db.snapshot("A").rows
        _, report = evaluate(rows, {})
        self.assertEqual(report["memory"], report["n"])
        self.assertFalse(report["promote"])

    def test_previous_model_retained_and_recoverable(self):
        self.publish()
        self.record(8)
        job = self.db.snapshot("A")
        model, report = evaluate(job.rows, job.old)
        self.assertFalse(report["promote"])
        self.db.publish(job, model, report)
        self.assertEqual(self.db.info("A")[1], 1)
        self.assertTrue(self.db.rollback("A"))
        self.assertEqual(self.top("A", CTX[1]), "意义")
        self.assertFalse(self.db.rollback("A"))

    def test_delete_invalidates_inflight_fit(self):
        self.publish()
        job = self.db.snapshot("A")
        self.db.clear("A", "yiyi")
        self.assertFalse(self.db.publish(job, *evaluate(job.rows, {})))
        self.assertFalse(self.db.info("A")[2])
        self.assertFalse(self.db.info("A")[0])

    def test_forgetting_also_invalidates_model(self):
        self.mem.learn("A", "yiyi", "异议")
        self.publish()
        self.mem.forget(("A", "yiyi", "异议"))
        self.assertEqual(self.db.info("A")[0], 0)
        self.assertEqual(self.top("A", CTX[1]), "意义")

    def test_idle_retention_across_scopes_without_lookup(self):
        import habits
        import transfers
        from feedback import Signal
        from spaces import prediction_epoch

        m = self.mem
        start = self.now
        for p, count in (("临时", 1), ("短期", 3), ("长期", 10), ("固定", 1)):
            for i in range(count):
                m.learn(p, "yiyi", "异议", str(i))
        m.adjust(("固定", "yiyi", "异议"), pin=True)
        m.lib.share("临时", "yiyi", "异议")
        Directory(m).create("目标")
        transfers.apply(m, "临时", "目标", "继承", [("yiyi", "异议")])
        for _ in range(2):
            habits.remember(m, "临时", "yiyi", "异议")
        m.feedback.add("短期", "", Signal("跳过", tail=1))
        self.db.record("临时", "yiyi", CTX[0], WORDS, {}, {}, WORDS[0])
        self.db.record("固定", "yiyi", CTX[0], WORDS, {}, {}, WORDS[0])
        before = prediction_epoch(m.db, Route("临时"))
        self.now = start + 7200
        self.session.tick("其他")
        self.assertFalse(
            m.db.execute("SELECT 1 FROM events WHERE project='临时'").fetchone()
        )
        self.assertFalse(m.lib.links("临时"))
        self.assertFalse(m.db.execute("SELECT 1 FROM echo_transfers").fetchone())
        self.assertNotEqual(before, prediction_epoch(m.db, Route("临时")))
        self.assertEqual(self.db.info("临时")[0], 0)
        self.assertEqual(self.db.info("固定")[0], 1)
        self.now = start + 7 * 86400
        self.session.tick("其他")
        self.assertEqual(
            set(m.db.execute("SELECT DISTINCT project FROM events")),
            {("长期",), ("固定",)},
        )
        self.assertTrue(m.db.execute("SELECT 1 FROM echo_habits").fetchone())
        self.assertTrue(m.db.execute("SELECT 1 FROM feedback").fetchone())
        self.now = start + 30 * 86400
        self.session.tick("其他")
        self.assertEqual(list(m.db.execute("SELECT project FROM events")), [("固定",)])
        for table in ("echo_habits", "feedback", "choices"):
            self.assertFalse(m.db.execute("SELECT 1 FROM " + table).fetchone(), table)

    def test_habit_boundary_before_scheduled_cleanup(self):
        import habits

        for _ in range(2):
            habits.remember(self.mem, "A", "yiyi", "意义")
        self.now += 30 * 86400 - 1
        weights = {}
        habits.boost(self.mem, "yiyi", ["意义"], weights)
        self.assertGreater(weights["意义"], 0)
        self.now += 1
        weights.clear()
        habits.boost(self.mem, "yiyi", ["意义"], weights)
        self.assertFalse(weights)
        habits.remember(self.mem, "A", "yiyi", "意义")
        self.assertEqual(
            self.mem.db.execute("SELECT n FROM echo_habits").fetchone(), (1,)
        )

    def test_reopen_without_training_expires_samples_and_preferences(self):
        import habits

        self.publish()
        habits.remember(self.mem, "A", "yiyi", "意义")
        habits.remember(self.mem, "A", "yiyi", "意义")
        self.now += 30 * 86400
        reopened = Memory(self.path, lambda: self.now)
        self.addCleanup(reopened.close)
        self.assertEqual(self.db.info("A")[0], 0)
        self.assertFalse(self.db.info("A")[2])
        self.assertFalse(reopened.db.execute("SELECT 1 FROM echo_habits").fetchone())
        habits.remember(reopened, "A", "yiyi", "意义")
        self.assertEqual(
            reopened.db.execute("SELECT n FROM echo_habits").fetchone(), (1,)
        )

    def test_expiry_and_restore(self):
        self.publish()
        path = self.path.with_suffix(".json")
        self.mem.save(path)
        self.assertNotIn("choices", json.loads(path.read_text("utf8")))
        self.mem.load(path, replace=True)
        self.assertEqual(self.db.info("A")[0], 0)
        self.record(40)
        self.now += 30 * 86400 + 1
        self.db.prune()
        self.assertEqual(self.db.info("A")[0], 0)

    def test_private_data_minimisation(self):
        self.publish()
        contents = "".join(self.mem.db.iterdump())
        for raw in WORDS + CTX:
            self.assertNotIn(raw, contents)
        for raw in ["hello", "代码123", "13812345678", "这里是一句长句子"]:
            self.assertFalse(self.db.record("A", "s", "", [raw, "是"], {}, {}, raw))

    def choose(
        self, key, label, words, index, before="", app="editor.exe", seq="10", code=None
    ):
        s = self.session
        r = s.begin(1, seq, app, "A", Query(key, label, words, {}, {}), before)
        if r:
            s.shown(1, seq, "F", words)
            s.receive(1, seq, app, code or "!F" + str(index))
        self.now += 1
        return r

    def test_forget_resets_repeat_threshold(self):
        self.session.configure(False, True)
        for _ in range(2):
            self.choose("yiyi", "yi yi", WORDS, 1)
        self.assertTrue(self.mem.items("A"))
        other = Memory(self.path, lambda: self.now)
        self.addCleanup(other.close)
        other.forget(("A", "yiyi", "异议"))
        self.choose("yiyi", "yi yi", WORDS, 1)
        self.assertFalse(self.mem.items("A"))
        self.choose("yiyi", "yi yi", WORDS, 1)
        self.assertTrue(self.mem.items("A"))

    def test_late_receipt_after_project_recreation(self):
        book = Directory(self.mem)
        book.create("A")
        s = self.session
        s.configure(True, True)
        s.share_habits = True
        q = Query("yi", "yi", ["衣", "一"], {}, {})
        self.assertIsNotNone(s.begin(1, "0101", "editor.exe", "A", q, ""))
        s.shown(1, "0101", "F", q.words)
        other = Memory(self.path)
        try:
            second = Directory(other)
            second.delete_project("A", second.deletion_preview("A"))
            second.create("A")
        finally:
            other.close()
        s.receive(1, "0101", "editor.exe", "!F1")
        self.assertEqual(s.receipts, 0)
        self.assertEqual(self.db.info("A")[0], 0)
        self.assertFalse(self.mem.items("A"))
        self.assertIsNotNone(s.begin(1, "0102", "editor.exe", "A", q, ""))
        s.shown(1, "0102", "F", q.words)
        s.receive(1, "0102", "editor.exe", "!F1")
        self.assertEqual(s.receipts, 1)

    def test_late_receipt_after_contact_removal(self):
        book = Directory(self.mem)
        space = book.add("A", "甲")
        s = self.session
        s.configure(True, True)
        s.share_habits = True
        q = Query("yi", "yi", ["衣", "一"], {}, {})
        self.assertIsNotNone(s.begin(1, "0101", "editor.exe", space, q, ""))
        s.shown(1, "0101", "F", q.words)
        self.assertTrue(book.remove("A", space))
        s.receive(1, "0101", "editor.exe", "!F1")
        self.assertEqual(self.db.info(space)[0], 0)
        self.assertFalse(
            self.mem.db.execute(
                "SELECT 1 FROM echo_habits WHERE scope=?", (space,)
            ).fetchone()
        )
        self.assertIsNone(s.begin(1, "0102", "editor.exe", space, q, ""))

    def test_cross_window_forget_only_drops_affected_receipts(self):
        s = self.session
        s.configure(True, True)
        q = Query("yiyi", "yi yi", WORDS, {}, {})
        for h, p in enumerate(("A", "B")):
            self.mem.learn(p, "yiyi", "异议")
            s.begin(h, "10", "editor.exe", p, q, "")
            s.shown(h, "10", "F", WORDS)
        other = Memory(self.path, lambda: self.now)
        self.addCleanup(other.close)
        other.forget(("A", "yiyi", "异议"))
        for h in (0, 1):
            s.receive(h, "10", "editor.exe", "!F1")
        self.assertEqual(self.db.info("A")[0], 0)
        self.assertEqual(self.db.info("B")[0], 1)
        self.assertTrue(self.mem.items("B"))

    def test_source_removal_invalidates_same_scope_pending_learning(self):
        key = ("A", "yiyi", "异议")
        self.mem.learn(*key, "来源一")
        self.mem.learn(*key, "来源二")
        self.publish()
        s = self.session
        s.configure(True, True)
        q = Query("yiyi", "yi yi", WORDS, {}, {})
        for h, p in enumerate(("A", "B")):
            s.begin(h, "10", "editor.exe", p, q, "")
            s.shown(h, "10", "F", WORDS)
        other = Memory(self.path, lambda: self.now)
        self.addCleanup(other.close)
        other.revoke_word_source(other.word_history(key), "来源一", removes_word=False)
        for h in (0, 1):
            s.receive(h, "10", "editor.exe", "!F1")
        self.assertEqual(self.mem.items("A")[0].sources, ("来源二",))
        self.assertEqual(self.db.info("A")[0], 0)
        self.assertEqual(self.db.info("B")[0], 1)

    def test_clear_and_restore_reset_pending_learning(self):
        self.session.configure(True, True)
        self.mem.learn("A", "yiyi", "异议")
        backup = self.path.with_suffix(".json")
        self.mem.save(backup)
        for clear in (
            lambda: layers.clear(self.mem.db, Route("A"), "knowledge"),
            lambda: self.mem.load(backup, replace=True),
        ):
            s = self.session
            s.begin(
                1, "10", "editor.exe", "A", Query("yiyi", "yi yi", WORDS, {}, {}), ""
            )
            s.shown(1, "10", "F", WORDS)
            clear()
            s.receive(1, "10", "editor.exe", "!F1")
            self.assertEqual(self.db.info("A")[0], 0)

    def test_recreate_person_after_restart(self):
        book = Directory(self.mem)
        key = book.add("A", "甲")
        self.mem.learn(key, "yiyi", "异议")
        self.record(40, key)
        expression.save(self.mem.db, key, voice.preset("轻快同伴"))
        voice.apply(self.mem.db, key, voice.preset("好奇搭档"), 40)
        self.assertTrue(book.remove("A", key))
        fresh = Memory(self.path, lambda: self.now)
        self.addCleanup(fresh.close)
        new = Directory(fresh).add("A", "甲")
        self.assertNotEqual(new, key)
        for scope in (key, new):
            self.assertFalse(fresh.items(scope))
            self.assertFalse(voice.versions(fresh.db, scope))
            self.assertIsNone(voice.state(fresh.db, scope))
            self.assertEqual(self.db.info(scope)[0], 0)

    def test_receipt_rolls_back_all_writes_on_failure(self):
        s = self.session
        s.configure(True, True)
        s.share_habits = True
        with (
            patch.object(self.db, "guard", side_effect=RuntimeError("rollback")),
            self.assertRaises(RuntimeError),
        ):
            self.choose("shi", "shi", ["时", "是"], 1)
        self.assertEqual(s.receipts, 0)
        self.assertEqual(self.db.info("A")[0], 0)
        self.assertFalse(self.mem.db.execute("SELECT 1 FROM echo_habits").fetchone())

    def test_receipt_belongs_to_one_frame(self):
        s = self.session
        s.configure(True, False)
        for seq, code in (("0102", "!F0"), ("0103", "!F99")):
            s.begin(
                1, seq, "editor.exe", "A", Query("yiyi", "yi yi", WORDS, {}, {}), ""
            )
            s.shown(1, seq, "F", WORDS)
            s.receive(1, "0101", "editor.exe", "!F1")
            self.assertIn(1, s.requests)
            s.receive(1, seq, "editor.exe", code)
            self.assertNotIn(1, s.requests)
            s.receive(1, seq, "editor.exe", "!F1")
        self.assertEqual(s.receipts, 1)
        self.assertEqual(self.db.info("A")[0], 1)

    def test_sensitive_context_respects_opt_in(self):
        from learning import sensitive_input

        self.assertFalse(sensitive_input("app.exe", "普通\n密码\n", False))
        self.assertTrue(sensitive_input("app.exe", "普通\n密码\n", True))
        self.assertTrue(sensitive_input("Bitwarden.exe", "", False))
        self.assertTrue(sensitive_input("app.exe", "普通\n!", False))
        self.assertFalse(sensitive_input("app.exe", "普通\n你好\n!", True))
        self.assertTrue(sensitive_input("app.exe", "\n验\u200b证\n码", True))
        self.assertFalse(sensitive_input("app.exe", "今天是2026年12月", True))

    def test_sensitive_word_blocks_training_habits_and_phrase_join(self):
        s = self.session
        s.configure(True, True)
        s.share_habits = True
        for _ in range(2):
            self.choose("mima", "mi ma", ["米码", "密码"], 1)
            self.choose("ma", "ma", ["吗", "码"], 1, "密")
            self.choose("yiyi", "yi yi", WORDS, 1, "API_KEY=")
            self.choose("yiyi", "yi yi", WORDS, 1, "授权码")
        self.assertFalse(self.mem.items("A"))
        self.assertFalse(s.terms.last)
        self.assertFalse(s.terms.seen)
        self.assertEqual(s.receipts, 0)
        self.assertEqual(self.db.info("A")[0], 0)

    def test_event_gates(self):
        s = self.session
        self.assertIsNone(self.choose("yiyi", "yi yi", WORDS, 1))
        s.configure(True, False)
        self.assertIsNone(self.choose("yiyi", "yi yi", WORDS, 1, "验证码"))
        self.assertIsNone(self.choose("yiyi", "yi yi", WORDS, 1, app="KeePass.exe"))
        self.assertIsNone(self.choose("yiyi", "纠错 · yi yi", WORDS, 1))
        for code in ["!F18", "!F999", "!R0", "!D0"]:
            self.choose("yiyi", "yi yi", WORDS, 1, code=code)
        self.assertEqual(s.receipts, 0)
        self.choose("yiyi", "yi yi", WORDS, 1)
        s.receive(1, "10", "editor.exe", "!F0")
        self.assertEqual(s.receipts, 1)
        self.assertEqual(self.db.info("A")[0], 1)
        self.assertFalse(self.mem.items())

    def test_expanded_receipt(self):
        s = self.session
        s.configure(True, True)
        for code in ("!F9", "!R1", "!F1", "!F1"):
            q = Query("fa", "fa", ["发", "法"], {}, {})
            s.begin(1, "010", "editor.exe", "A", q, "请给我一个")
            s.shown(1, "010", "F", ["发", "方案"])
            s.receive(1, "010", "editor.exe", code)
            self.now += 2
        self.assertEqual(s.receipts, 2)
        self.assertFalse(self.mem.items())
        self.assertEqual(self.db.info("A")[0], 2)

    def test_clear_learning_is_atomic(self):
        from adapt import AUTO
        from habits import remember

        m = self.mem
        self.publish()
        m.learn("A", "yiyi", "异议", AUTO)
        m.learn("A", "wo", "我")
        m.learn("B", "yiyi", "意义", AUTO)
        m.lib.share("A", "yiyi", "异议")
        for project in ("A", "B"):
            remember(m, project, "yiyi", "异议")
        self.db.record("B", "yiyi", CTX[0], WORDS, {}, {}, WORDS[0])

        def snapshot():
            return {
                name: m.db.execute(
                    "SELECT * FROM " + name + " ORDER BY rowid"
                ).fetchall()
                for name in ("personal", "choices", "echo_habits", "events", "shared")
            }

        original = snapshot()
        for table in ("echo_habits", "events", "shared"):
            with self.subTest(table=table):
                m.db.execute(
                    f"CREATE TEMP TRIGGER fail_clear BEFORE DELETE ON {table} "
                    "BEGIN SELECT RAISE(ABORT,'synthetic failure'); END"
                )
                try:
                    with self.assertRaisesRegex(
                        sqlite3.IntegrityError, "synthetic failure"
                    ):
                        self.session.command("clear", "A")
                finally:
                    m.db.execute("DROP TRIGGER fail_clear")
                self.assertFalse(m.db.in_transaction)
                self.assertEqual(snapshot(), original)
        self.session.command("clear", "A")
        self.assertEqual(self.db.info("A"), (0, 0, False, {}))
        self.assertEqual(self.db.info("B")[0], 1)
        self.assertEqual([x.word for x in m.items("A")], ["我"])
        self.assertEqual([x.word for x in m.items("B")], ["意义"])
        self.assertFalse(m.lib.links("A"))
        self.assertEqual(list(m.db.execute("SELECT scope FROM echo_habits")), [("B",)])

    def test_clear_without_terms_invalidates_old_receipts(self):
        s = self.session
        s.configure(True, True)
        q = Query("yiyi", "yi yi", WORDS, {}, {})
        s.begin(1, "0101", "editor.exe", "A", q, "")
        s.shown(1, "0101", "F", WORDS)
        other = Memory(self.path, lambda: self.now)
        self.addCleanup(other.close)
        second = Learning(other, self.path, lambda: "", lambda: self.now)
        self.addCleanup(second.stop)
        s.begin(2, "0102", "editor.exe", "B", q, "")
        s.shown(2, "0102", "F", WORDS)
        second.command("clear", "A")
        s.receive(1, "0101", "editor.exe", "!F0")
        self.assertEqual(s.receipts, 0)
        self.assertEqual(self.db.info("A")[0], 0)
        s.receive(2, "0102", "editor.exe", "!F0")
        self.assertEqual(self.db.info("B")[0], 1)
        s.begin(1, "0103", "editor.exe", "A", q, "")
        s.shown(1, "0103", "F", WORDS)
        s.receive(1, "0103", "editor.exe", "!F0")
        self.assertEqual(self.db.info("A")[0], 1)

    def test_clear_respects_outer_transaction(self):
        from adapt import AUTO

        self.record(2)
        self.mem.learn("A", "yiyi", "意义", AUTO)
        self.mem.db.execute("BEGIN IMMEDIATE")
        self.session.command("clear", "A")
        self.assertTrue(self.mem.db.in_transaction)
        self.mem.db.rollback()
        self.assertEqual(self.db.info("A")[0], 2)
        self.assertTrue(self.mem.items("A"))

    def test_names_need_two_matches(self):
        self.session.configure(True, True)
        for i in range(2):
            self.choose("lin", "lin", ["临", "林"], 1)
            self.choose("xi", "xi", ["西", "熙"], 1, "林")
            self.choose("yao", "yao", ["要", "遥"], 1, "林熙")
            self.assertEqual(len(self.mem.items("A", "linxiyao")), i)
        self.assertEqual(self.mem.items("A", "linxiyao")[0].word, "林熙遥")
        self.mem.learn("A", "wo", "我")
        self.session.command("clear", "A")
        self.assertEqual([a.word for a in self.mem.items()], ["我"])

    def test_resource_gates(self):
        for case in [
            (10, True, False, False, 0.1),
            (70, False, False, False, 0.1),
            (70, True, True, False, 0.1),
            (70, True, False, True, 0.1),
            (70, True, False, False, 0.8),
            (70, True, False, False, None),
        ]:
            self.assertTrue(reason(*case))
        self.assertFalse(reason(70, True, False, False, 0.1))
        flag = Event()
        flag.set()
        with self.assertRaises(Paused):
            Throttle(lambda: "", flag)()

    def test_background_fit(self):
        self.session.configure(True, False)
        self.record(40)
        self.session.gate = lambda: "游戏"
        self.assertEqual(self.session.tick("A"), "游戏")
        self.assertFalse(self.session.worker)
        self.session.gate = lambda: ""
        self.now += 5
        self.session.tick("A")
        self.session.worker.join(5)
        self.session.tick("A")
        self.assertTrue(self.db.info("A")[2], self.session.status)

    def test_disable_discards_background_result(self):
        self.session.configure(True, False)
        self.record(40)
        self.session.tick("A")
        self.session.configure(False, False)
        self.session.worker.join(5)
        self.session.tick("A")
        self.assertFalse(self.db.info("A")[2])

    def test_minimum_batch(self):
        self.record(31)
        self.assertFalse(self.db.due())
        with self.assertRaises(ValueError):
            evaluate(self.db.snapshot("A").rows, {})

    def test_backup_restores_real_prior_weights(self):
        self.publish()
        before = self.db.project("A")[1]
        for i in range(48):
            self.now += 1
            self.db.record(
                "A",
                "lianxi",
                ["需要", "稍后"][i % 2],
                ["联系", "练习"],
                {},
                {},
                ["练习", "联系"][i % 2],
            )
        job = self.db.snapshot("A")
        candidate, report = evaluate(job.rows, job.old)
        self.assertTrue(report["promote"])
        self.db.publish(job, candidate, report)
        self.assertNotEqual(self.db.project("A")[1], before)
        self.db.rollback("A")
        self.assertEqual(self.db.project("A")[1], before)

    def test_failure_during_fit_interrupts_at_checkpoint(self):
        self.record(40)
        job = self.db.snapshot("A")
        calls = []

        def check():
            calls.append(True)
            if len(calls) == 3:
                raise Paused()

        with self.assertRaises(Paused):
            evaluate(job.rows, {}, check)
        self.assertFalse(self.db.info("A")[2])

    def test_one_spelling_deleted_other_can_retrain(self):
        self.publish()
        for i in range(40):
            self.now += 1
            self.db.record(
                "A",
                "lianxi",
                ["需要", "稍后"][i % 2],
                ["联系", "练习"],
                {},
                {},
                ["练习", "联系"][i % 2],
            )
        self.db.clear("A", "yiyi")
        self.assertEqual(self.db.due(), ["A"])
        job = self.db.snapshot("A")
        self.assertFalse(job.old)
        self.db.publish(job, *evaluate(job.rows, job.old))
        self.assertTrue(self.db.info("A")[2])
        self.assertEqual(self.top("A", CTX[1]), "意义")

    def test_real_clock_throttling(self):
        import time

        budget = Throttle(lambda: "", Event())
        # Count a short chunk of wall time, even below the tick of the OS thread clock.
        time.sleep(0.002)
        budget()
        self.assertGreaterEqual(
            time.perf_counter() - budget.start, budget.work / 0.05 - 0.001
        )
