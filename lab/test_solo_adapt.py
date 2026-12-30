"""Only synthetic inputs, with a disposable local dictionary and no live endpoint."""

import os
import sqlite3
import subprocess
import tempfile
import time
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from lab.build_solo import DATA

if __name__ == "__main__":
    os.environ["ProgramW6432"] = str(DATA / "empty-program-files")

from lab import solo_saved
from lab.solo import Solo
from lab.solo_adapt import SessionPace, TrialLearning
from lab.solo_host import BASE, SoloHost
from lab.solo_trial import configure
from memory import Memory
from pipeline import Query, query

WORDS = ["意义", "异议"]
CTX = ["这件事的", "提出了"]


@unittest.skipUnless(__name__ == "__main__", "requires isolated runner")
class AdaptTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNone(BASE)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        env = patch.dict(os.environ, {"LOCALAPPDATA": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.path = self.folder / "projects.db"
        self.now = 1000
        self.mem = Memory(self.path, lambda: self.now)
        self.addCleanup(self.mem.close)
        self.learn = TrialLearning(self.mem, clock=lambda: self.now, gate=lambda: "")
        self.addCleanup(self.learn.stop)

    def sample(self, i, p="试用"):
        self.now += 1
        q = Query("yiyi", "yi yi", WORDS, {}, {})
        self.learn.begin(1, str(i), "app.exe", p, q, CTX[i % 2])
        self.learn.shown(1, str(i), "F", WORDS)
        self.learn.receive(1, str(i), "app.exe", "!F" + str(i % 2))

    def test_revoked_receipt_rolls_back_both_stores_and_name_evidence(self):
        learn = self.learn
        learn.configure(True, True)
        q = Query("yiyi", "yi yi", WORDS, {}, {})
        scope = "试用"
        allowed = True
        original = learn._accept

        def revoke(*args):
            nonlocal allowed
            original(*args)
            allowed = False

        def choose(n):
            self.now += 2
            seq = str(n)
            learn.begin(1, seq, "app.exe", scope, q, "")
            learn.shown(1, seq, "F", WORDS)
            learn.receive(1, seq, "app.exe", "!F1", still_allowed=lambda: allowed)

        choose(1)
        evidence = learn.terms.seen.copy()
        self.assertTrue(evidence)
        with patch.object(learn, "_accept", revoke):
            choose(2)
        self.assertEqual(learn.receipts, 1)
        self.assertEqual(learn.terms.seen, evidence)
        self.assertNotIn(1, learn.terms.last)
        self.assertEqual(learn.store.info(scope)[0], 1)
        self.assertFalse(self.mem.items(scope))
        self.assertFalse(self.mem.db.in_transaction)
        self.assertFalse(learn.store.db.in_transaction)
        allowed = True
        choose(3)
        self.assertEqual(learn.store.info(scope)[0], 2)
        self.assertTrue(self.mem.items(scope))

    def test_trial_join_filter(self):
        host = SoloHost(":memory:")
        from broker import close

        self.addCleanup(close, host.context_event)
        self.addCleanup(host.policy.view.close)
        lex = host.open_dictionary()
        self.addCleanup(lex.close)
        configure(host, (), False, False, True, False)
        learn = host.open_learning(self.mem)
        learn.clock = lambda: self.now
        self.addCleanup(learn.stop)
        learn.configure(False, True)
        for word, keys in [
            ("谢谢大家", "xie xie da jia"),
            ("明天再说", "ming tian zai shuo"),
            ("林熙遥", "lin xi yao"),
            ("王国强", "wang guo qiang"),
            ("黄河清", "huang he qing"),
            ("张开", "zhangkai"),
        ]:
            for _ in range(2):
                learn.forget_connection(1)
                before = ""
                for i, py in enumerate(keys.split()):
                    chosen = word if " " not in keys else word[i]
                    self.now += 2
                    q = Query(py, py, ["某", chosen], {}, {})
                    seq = str(self.now)
                    learn.begin(1, seq, "test.exe", "试用", q, before)
                    learn.shown(1, seq, "F", q.words)
                    learn.receive(1, seq, "test.exe", "!F1")
                    before += chosen
        saved = {x.word for x in self.mem.items("试用")}
        self.assertTrue({"林熙遥", "张开", "王国强", "黄河清"} <= saved, saved)
        self.assertFalse(
            saved
            & {"谢谢", "谢大", "谢谢大", "谢谢大家", "明天再", "明天再说", "天再说"},
            saved,
        )

    def test_trial_names_without_fragments(self):
        from lab.solo_host import DB, BasicDictionary

        lex = BasicDictionary(DB)
        self.addCleanup(lex.close)
        learn = self.learn
        learn.strengths = lex.strengths
        learn.configure(False, True)

        def spell(word, keys, *, repeat=2, continuous=False):
            before = ""
            for _ in range(repeat):
                if not continuous:
                    learn.forget_connection(1)
                    before = ""
                for ch, py in zip(word, keys.split(), strict=True):
                    self.now += 2
                    q = Query(py, py, ["某", ch], {}, {})
                    seq = str(self.now)
                    learn.begin(1, seq, "test.exe", "试用", q, before)
                    learn.shown(1, seq, "F", q.words)
                    learn.receive(1, seq, "test.exe", "!F1")
                    before += ch

        def saved():
            return {(i.word, i.py) for i in self.mem.items("试用")}

        spell("林熙遥", "lin xi yao", repeat=1)
        self.assertFalse(saved())
        spell("林熙遥", "lin xi yao", repeat=1)
        spell("舒予", "shu yu", continuous=True)
        spell("欧阳若曦", "ou yang ruo xi", continuous=True)
        spell("顾星澜的", "gu xing lan de")
        spell("林小林", "lin xiao lin", continuous=True)
        spell("上官明月", "shang guan ming yue")
        spell("周末好", "zhou mo hao")
        spell("先吃饭吧", "xian chi fan ba")
        spell("马上回来", "ma shang hui lai")
        for text, syllables in [
            ("周五见", "zhou wu jian"),
            ("周日早", "zhou ri zao"),
            ("等车中", "deng che zhong"),
            ("高铁站", "gao tie zhan"),
            ("明早开会", "ming zao kai hui"),
        ]:
            spell(text, syllables, repeat=3)
        spell("周一鸣", "zhou yi ming")
        spell("高铁成", "gao tie cheng")
        spell("张海中", "zhang hai zhong")
        expected = {
            ("林熙遥", "linxiyao"),
            ("周一鸣", "zhouyiming"),
            ("高铁成", "gaotiecheng"),
            ("张海中", "zhanghaizhong"),
            ("舒予", "shuyu"),
            ("林小林", "linxiaolin"),
            ("上官明月", "shangguanmingyue"),
            ("欧阳若曦", "ouyangruoxi"),
            ("顾星澜", "guxinglan"),
        }
        self.assertEqual(saved(), expected)
        # A short name confirmed independently survives later extensions.
        spell("林熙", "lin xi")
        expected.add(("林熙", "linxi"))
        self.assertEqual(saved(), expected)
        self.mem.learn("试用", "guxing", "顾星", "试用手动")
        expected.add(("顾星", "guxing"))
        learn.configure(False, True)
        spell("顾星澜", "gu xing lan")
        self.assertEqual(saved(), expected)

    def test_worker_sentence_receipt(self):
        from lab.solo_typo import SoloQuery

        s = self.learn
        s.configure(True, True)
        q = SoloQuery(
            "woxianghebeiafei",
            "wo xiang he bei a fei",
            ["我想河北啊飞", "我想河北啊非"],
            {},
            {},
            repairs=("我想河北咖啡",),
            sentence=True,
        )
        s.begin(1, "1", "app.exe", "试用", q, "")
        s.shown(1, "1", "F", [q.words[0], "我想喝杯咖啡", q.words[1]])
        s.receive(1, "1", "app.exe", "!F1")
        self.assertEqual(s.receipts, 0)
        self.assertFalse(s.store.info("试用")[0])
        self.assertFalse(self.mem.items("试用"))

    def test_contextual_typo_receipt(self):
        from lab.solo_typo import SoloQuery

        s = self.learn
        s.configure(True, True)
        q = SoloQuery(
            "dianci",
            "dian ci",
            ["电磁", "点此"],
            {},
            {},
            repairs=("电池",),
            contextual=True,
        )
        s.begin(1, "1", "app.exe", "试用", q, "需要更换")
        s.shown(1, "1", "R", ["电磁", "电池", "点此"])
        s.receive(1, "1", "app.exe", "!R1")
        self.assertEqual(s.receipts, 0)
        self.assertFalse(s.store.info("试用")[0])
        self.assertFalse(self.mem.items("试用"))

    def test_typo_receipt(self):
        from lab.solo_typo import SoloQuery

        s = self.learn
        s.configure(True, True)
        q = SoloQuery(
            "beijng", "bei j n g", ["被纪念馆", "被就能够"], {}, {}, repairs=("北京",)
        )
        for i in range(3):
            seq = str(i)
            s.begin(1, seq, "app.exe", "试用", q, "")
            s.shown(1, seq, "F", [*q.words, "北京"])
            s.receive(1, seq, "app.exe", "!F2")
        self.assertFalse(s.store.info("试用")[0])
        self.assertFalse(self.mem.items("试用"))
        s.begin(1, "4", "app.exe", "试用", q, "")
        s.shown(1, "4", "F", [*q.words, "北京"])
        s.receive(1, "4", "app.exe", "!F0")
        self.assertEqual(s.store.info("试用")[0], 1)
        q.label = "纠错 · bei jing"
        self.assertIsNone(s.begin(1, "5", "app.exe", "试用", q, ""))

    def test_fit_and_clear(self):
        s = self.learn
        self.sample(0)
        self.assertEqual(s.store.info("试用")[0], 0)
        self.mem.learn("试用", "guxinglan", "顾星澜")
        s.configure(True, False)
        for i in range(40):
            self.sample(i)
        self.assertEqual(s.store.info("试用")[0], 40)
        self.assertFalse(s.store.db.execute("pragma database_list").fetchone()[2])
        self.assertFalse(
            self.mem.db.execute(
                "select name from sqlite_master where name in ('choices','personal')"
            ).fetchall()
        )
        s.gate = lambda: "全屏暂停"
        self.assertEqual(s.tick("试用"), "全屏暂停")
        self.assertIsNone(s.worker)
        s.gate = lambda: ""
        self.now += 5
        s.tick("试用")
        s.worker.join(6)
        s.tick("试用")
        n, rev, active, report = s.store.info("试用")
        self.assertEqual((n, rev), (40, 1))
        self.assertTrue(active, report)
        self.assertEqual(report["new"], report["n"])
        self.assertEqual(s.store.apply("其他", "yiyi", CTX[1], WORDS, {}), {})
        weights = s.store.apply("试用", "yiyi", CTX[1], WORDS, {})
        self.assertGreater(weights["异议"], weights["意义"])
        s.configure(False, False)
        self.assertEqual(s.store.info("试用"), (0, 0, False, {}))
        self.assertEqual(self.mem.items()[0].word, "顾星澜")
        self.assertNotIn(b"yiyi", self.path.read_bytes())

    def fitted(self):
        s = self.learn
        s.configure(True, False)
        for i in range(40):
            self.sample(i)
        s.tick("试用")
        s.worker.join(6)
        s.tick("试用")
        self.assertTrue(s.store.info("试用")[2])
        return s

    def test_model_progress(self):
        from lab.solo_projects import evaluation_text

        s = self.learn
        self.assertFalse(s.model_info("试用").enabled)
        s.configure(True, False)
        for i in range(31):
            self.sample(i)
        self.assertEqual(s.model_info("试用").remaining, 1)
        self.sample(31)
        self.assertEqual(s.model_info("试用").remaining, 0)
        self.assertEqual(s.model_info("其他").remaining, 32)
        s.tick("试用")
        s.worker.join(6)
        s.tick("试用")
        info = s.model_info("试用")
        self.assertEqual(info.remaining, 8)
        self.assertTrue(info.active)
        self.assertIsNone(info.rollback_rev)
        self.assertIn("12/12", evaluation_text(info.report))
        self.assertIn("未替换", evaluation_text(dict(info.report, promote=False)))
        with self.assertRaises(ValueError):
            s.rollback_model("试用", None)
        self.sample(32)
        self.assertEqual(s.model_info("试用").remaining, 7)

    def check_model_revocation(self, op, statement, *, private):
        from threading import Event

        from broker import close

        host = SoloHost(self.path)
        self.addCleanup(host.policy.view.close)
        self.addCleanup(close, host.context_event)
        host.activity = SessionPace()
        configure(host, (), False, False, False, False, train=True)
        s = self.fitted()
        scope = host.route.target
        solo_saved.transfer(s, scope, save=True)
        disk, live = self.mem.db, s.store.db
        saved = disk.execute("SELECT payload FROM solo_models").fetchone()
        self.sample(0)
        self.assertTrue(
            s.store.publish(s.store.snapshot(scope), {"a" * 24: 0.2}, {"promote": True})
        )
        active = s.store.project(scope)
        info = s.model_info(scope)
        args = (host.route, info.rollback_rev) if op == "rollback_model" else ()
        db = disk if op == "save_model" else live
        interrupted = Event()

        def revoke(sql):
            if not interrupted.is_set() and sql.startswith(statement):
                interrupted.set()
                configure(host, (), private, False, False, False, train=False)
                # The worker has not yet seen either switch.
                configure(host, (), False, False, False, False, train=True)

        db.set_trace_callback(revoke)
        try:
            with self.assertRaisesRegex(ValueError, "变化"):
                host.edit_terms(s, op, scope, args, host.policy.version, host.route)
        finally:
            db.set_trace_callback(None)
        self.assertTrue(interrupted.is_set())
        self.assertFalse(disk.in_transaction or live.in_transaction)
        self.assertEqual(
            disk.execute("SELECT payload FROM solo_models").fetchone(), saved
        )
        self.assertEqual(s.store.project(scope), active)
        self.assertEqual(s.model_info(scope), info)
        # A request using the new revision must not reuse old training data
        # before the broker has applied the intervening revocation.
        with self.assertRaisesRegex(ValueError, "授权已变化"):
            host.edit_terms(s, op, scope, args, host.policy.version, host.route)
        host.apply_policy(s)
        self.assertTrue(s.enabled)
        self.assertFalse(s.model_info(scope).active)
        self.assertEqual(s.model_info(scope).samples, 0)
        self.assertEqual(
            disk.execute("SELECT payload FROM solo_models").fetchone(), saved
        )

        host.edit_terms(s, "load_model", scope, (), host.policy.version, host.route)
        self.assertTrue(s.model_info(scope).active)
        self.assertEqual(s.store.project(scope), solo_saved.restore(disk, scope))

    def test_model_revocation_during_save(self):
        self.check_model_revocation(
            "save_model", "INSERT OR REPLACE INTO solo_models", private=True
        )

    def test_model_revocation_during_load(self):
        self.check_model_revocation("load_model", "INSERT INTO personal", private=False)

    def test_model_revocation_during_rollback(self):
        self.check_model_revocation(
            "rollback_model", "UPDATE personal SET rev", private=True
        )

    def test_model_rollback(self):
        from broker import close

        host = SoloHost(":memory:")
        self.addCleanup(host.policy.view.close)
        self.addCleanup(close, host.context_event)
        configure(host, (), False, False, False, False, False, True)
        host.activity = SessionPace()
        s = self.fitted()
        scope = host.route.target
        solo_saved.transfer(s, scope, save=True)
        blob = self.mem.db.execute("SELECT payload FROM solo_models").fetchone()
        for i in range(40):
            self.sample(i)
        job = s.store.snapshot(scope)
        # Simulate a second successful promotion to exercise the real backup.
        self.assertTrue(s.store.publish(job, {"x": 0.1}, {"promote": True}))

        def run(action, *args):
            return host.edit_terms(
                s, action, scope, args, host.policy.version, host.route
            )

        info = run("model_info")
        self.assertIsNotNone(info.rollback_rev)
        with self.assertRaises(ValueError):
            run("rollback_model", host.route, info.rollback_rev - 1)
        with self.assertRaises(ValueError):
            run("rollback_model", replace(host.route, space="其他"), info.rollback_rev)
        stale = s.store.snapshot(scope)
        result = run("rollback_model", host.route, info.rollback_rev)
        self.assertIsNone(result.rollback_rev)
        self.assertEqual(result.samples, 40)
        self.assertEqual(result.report, {"rollback": "手动"})
        self.assertEqual(s.store.project(scope)[1], job.old)
        self.assertFalse(s.store.publish(stale, {"x": 1}, {"promote": True}))
        self.assertEqual(
            blob, self.mem.db.execute("SELECT payload FROM solo_models").fetchone()
        )
        with self.assertRaises(ValueError):
            run("rollback_model", host.route, info.rollback_rev)
        configure(host, (), True, False, False, False)
        with self.assertRaises(ValueError):
            run("model_info")

    def test_transfer_failure_preserves_live_and_saved_state(self):
        s = self.fitted()
        scope = "试用"
        disk, live = self.mem.db, s.store.db
        solo_saved.transfer(s, scope, save=True)
        saved = solo_saved.restore(disk, scope)
        for i in range(10):
            self.sample(i)
        self.sample(11, "其他")
        job = s.store.snapshot(scope)
        self.assertTrue(s.store.publish(job, {"a" * 24: 0.1}, {"promote": True}))
        active = s.store.project(scope)
        self.assertNotEqual(active, saved)
        self.assertIsNotNone(s.model_info(scope).rollback_rev)

        def snapshot():
            return (
                live.execute("SELECT * FROM choices ORDER BY id").fetchall(),
                live.execute("SELECT * FROM personal ORDER BY p").fetchall(),
                disk.execute("SELECT * FROM solo_models ORDER BY scope").fetchall(),
            )

        original = snapshot()
        for db, table, save in (
            (disk, "solo_models", True),
            (live, "personal", False),
            (live, "personal", True),
        ):
            with self.subTest(table=table, save=save):
                db.execute(
                    f"CREATE TEMP TRIGGER fail_transfer BEFORE INSERT ON {table} "
                    "BEGIN SELECT RAISE(ABORT,'synthetic failure'); END"
                )
                try:
                    with self.assertRaisesRegex(
                        sqlite3.IntegrityError, "synthetic failure"
                    ):
                        solo_saved.transfer(s, scope, save=save)
                finally:
                    db.execute("DROP TRIGGER fail_transfer")
                self.assertFalse(disk.in_transaction or live.in_transaction)
                self.assertEqual(snapshot(), original)
                self.assertEqual(s.store.project(scope), active)
                self.assertEqual(solo_saved.restore(disk, scope), saved)

        def fail_commit(action, arg, *_):
            if action == sqlite3.SQLITE_TRANSACTION and arg == "COMMIT":
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        disk.set_authorizer(fail_commit)
        try:
            with self.assertRaises(sqlite3.DatabaseError):
                solo_saved.transfer(s, scope, save=True)
        finally:
            disk.set_authorizer(None)
        self.assertFalse(disk.in_transaction or live.in_transaction)
        self.assertEqual(snapshot(), original)

        disk.execute("BEGIN")
        try:
            with self.assertRaisesRegex(ValueError, "正在更新"):
                solo_saved.transfer(s, scope, save=True)
            self.assertTrue(disk.in_transaction)
        finally:
            disk.rollback()
        self.assertEqual(snapshot(), original)
        solo_saved.transfer(s, scope, save=True)
        self.assertEqual(solo_saved.restore(disk, scope), active)
        self.assertEqual(s.store.info(scope)[0], 0)
        self.assertIsNone(s.model_info(scope).rollback_rev)
        self.sample(12)
        solo_saved.transfer(s, scope, save=False)
        self.assertEqual(s.store.project(scope), active)
        self.assertEqual(s.store.info(scope)[0], 0)
        self.assertEqual(s.store.info("其他")[0], 1)

    def test_model_restart(self):
        s = self.fitted()
        self.assertFalse(solo_saved.exists(self.mem.db, "试用"))
        expected = s.store.apply("试用", "yiyi", CTX[1], WORDS, {})
        salt, weights = s.store.project("试用")
        solo_saved.transfer(s, "试用", save=True)
        self.assertEqual(s.store.info("试用")[0], 0)
        self.assertEqual(s.store.apply("试用", "yiyi", CTX[1], WORDS, {}), expected)
        s.configure(False, False)
        self.assertFalse(s.store.project("试用")[1])
        other = Memory(self.path)
        self.addCleanup(other.close)
        new = TrialLearning(other)
        self.addCleanup(new.stop)
        with self.assertRaises(ValueError):
            solo_saved.transfer(new, "试用", save=False)
        new.configure(True, False)
        self.assertEqual(new.store.info("试用")[0:3], (0, 0, False))
        solo_saved.transfer(new, "试用", save=False)
        self.assertEqual(new.store.apply("试用", "yiyi", CTX[1], WORDS, {}), expected)
        self.assertEqual(new.store.apply("其他", "yiyi", CTX[1], WORDS, {}), {})
        self.assertEqual(new.store.info("试用")[0], 0)
        blob = other.db.execute("select payload from solo_models").fetchone()[0]
        for secret in (
            salt.hex().encode(),
            next(iter(weights)).encode(),
            b"yiyi",
            "意义".encode(),
        ):
            self.assertNotIn(secret, blob)
        self.assertFalse(
            other.db.execute(
                "select 1 from sqlite_master where name in ('choices','personal')"
            ).fetchone()
        )
        solo_saved.forget(other.db, "试用")
        self.assertFalse(solo_saved.exists(other.db, "试用"))

    def test_model_ui(self):
        import gc
        import tkinter as tk

        from lab.solo_trial import Trial

        s = self.fitted()
        solo_saved.transfer(s, "试用", save=True)
        s.configure(False, False)
        # Collect Tk callback cycles on the UI thread before the next broker starts.
        self.addCleanup(gc.collect)
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        host = SoloHost(self.path)
        configure(host, (), False, False, False, False)
        host.start()
        self.addCleanup(host.shutdown)
        self.assertTrue(host.ready.wait(8))
        ui = Trial(root, host, False, ())
        ui.controls[5].invoke()
        ui.open_projects()
        panel = ui.panel

        def settle(panel=panel):
            deadline = time.monotonic() + 4
            while panel.pending and time.monotonic() < deadline:
                root.update()
                time.sleep(0.02)
            self.assertIsNone(panel.pending)

        settle()
        self.assertTrue(host.saved_model)
        with patch("lab.solo_projects.messagebox.askyesno", return_value=False):
            panel.reset_learning()
            self.assertIsNone(panel.pending)
        with patch("lab.solo_projects.messagebox.askyesno", return_value=True):
            panel.load_model.invoke()
            settle()
            self.assertIn("已载入", panel.note["text"])
            view = panel.open_model()
            settle(view)
            self.assertIn("已启用", view.state_line["text"])
            self.assertIn("32", view.progress["text"])
            self.assertEqual(str(view.rollback["state"]), "disabled")
            view.refresh.invoke()
            settle(view)
            view.destroy()
            panel.model_action(True)
            settle()
            self.assertIn("已保存", panel.note["text"])
            panel.reset_learning()
            settle()
            self.assertFalse(host.saved_model)
            self.assertFalse(solo_saved.exists(self.mem.db, "试用"))
        panel.destroy()

    def test_invalid_snapshot(self):
        s = self.fitted()
        solo_saved.transfer(s, "试用", save=True)
        with self.mem.db as db:
            db.execute("insert into solo_models select '其他',payload from solo_models")
            db.execute("update solo_models set payload=x'0001' where scope='试用'")
        self.sample(41)
        for scope in ("试用", "其他", "不存在"):
            with self.assertRaises(ValueError):
                solo_saved.transfer(s, scope, save=False)
        self.assertEqual(s.store.info("试用")[0], 1)
        self.assertTrue(s.store.info("试用")[2])

    def test_no_implicit_save(self):
        mem = Memory()
        self.addCleanup(mem.close)
        s = TrialLearning(mem)
        self.addCleanup(s.stop)
        s.configure(True, False)
        for save in (True, False):
            with self.assertRaises(ValueError):
                solo_saved.transfer(s, "试用", save=save)
        self.learn.configure(True, False)
        with self.assertRaises(ValueError):
            solo_saved.transfer(self.learn, "试用", save=True)
        self.assertFalse(solo_saved.exists(self.mem.db, "试用"))

    def test_cancel_during_fit(self):
        s = self.learn
        s.configure(True, False)
        for i in range(40):
            self.sample(i)
        s.tick("试用")
        s.configure(False, False)
        s.configure(True, False)
        s.worker.join(6)
        s.tick("试用")
        self.assertEqual(s.store.info("试用"), (0, 0, False, {}))

    def test_snapshot_is_frozen_and_stale_publish_is_rejected(self):
        s = self.learn
        s.configure(True, False)
        for i in range(40):
            self.sample(i)
        load = s.prepare_fit("试用")
        self.sample(40)
        job = load()
        self.assertEqual(len(job.rows), 40)
        self.assertFalse(s.store.publish(job, {}, {"promote": True}))
        self.assertEqual(s.store.info("试用")[0], 41)
        self.assertFalse(s.store.info("试用")[2])

    def test_snapshot_concurrent_input_expiry_and_disable(self):
        from threading import Event, get_ident

        from adapt import Store

        s = self.learn
        s.configure(True, False)
        for i in range(40):
            self.sample(i)
        decoding = Event()
        threads = []
        decode = Store.decode_snapshot

        def hold_decoder(*args):
            threads.append(get_ident())
            decoding.set()
            s.abort.wait(4)
            return decode(*args)

        with patch.object(Store, "decode_snapshot", hold_decoder):
            s.tick("试用")
            self.assertTrue(decoding.wait(3))
            self.assertNotEqual(threads, [get_ident()])
            self.sample(40)
            self.assertEqual(s.store.info("试用")[0], 41)
            self.now += 30 * 86400 - 1
            s.tick("试用")
            self.assertEqual(s.store.info("试用")[0], 1)
            self.assertTrue(s.worker.is_alive())
            s.configure(False, False)
        self.assertFalse(s.worker.is_alive())
        self.assertIsNone(s.finished)
        self.assertEqual(s.store.info("试用"), (0, 0, False, {}))
        self.assertFalse(s.store.db.execute("SELECT 1 FROM choices").fetchone())

    def test_scoped_pace(self):
        a = SessionPace()
        for i in range(6):
            a.begin_scope(1, str(i), "A", "editor.exe")
            for code in ("#O", "#O", "#0,3,0", "#0,3,0"):
                a.record_scope(1, str(i), code, "editor.exe")
        self.assertEqual(len(a.history["A"]), 6)
        self.assertTrue(a.pace("A", True).defer)
        self.assertFalse(a.pace("A", False).defer)
        self.assertEqual(a.pace("B"), "均衡")
        for i in range(6, 14):
            a.begin_scope(1, str(i), "A", "editor.exe")
            for code in ("#O", "#0,3,0", "#2,2,2", "#2,2,2"):
                a.record_scope(1, str(i), code, "editor.exe")
        self.assertEqual(a.pace("A").mode, "积极")
        self.assertEqual(len(a.history["A"]), 8)
        self.assertFalse(a.pending)
        a.discard("A")
        self.assertFalse(a.history or a.sessions)

    def offer_parts(
        self, a, seq, *codes, scope="A", parts=("我今天", "也是", "这样的")
    ):
        a.begin_scope(1, seq, scope, "editor.exe")
        shown = a.segments(1, seq, parts)
        for code in ("#O", *codes):
            a.record_scope(1, seq, code, "editor.exe")
        return shown

    def test_segment_preference_and_recovery(self):
        a = SessionPace()
        for i in range(3):
            self.assertEqual(len(self.offer_parts(a, str(i), "#0,3,0", "#2,2,2")), 3)
        self.assertEqual(len(self.offer_parts(a, "b", scope="B")), 3)
        self.assertEqual(
            len(self.offer_parts(a, "single", parts=("保存", "到手机上"))), 2
        )
        for i in range(2):
            self.assertEqual(
                self.offer_parts(a, "short" + str(i), "#2,2,2"), ("我今天", "也是")
            )
        self.assertEqual(len(self.offer_parts(a, "probe", "#2,2,2", "#2,3,3")), 3)
        self.assertEqual(len(a.history["A"]), 6)
        self.assertTrue(a.history["A"][-1].full)
        self.assertEqual(len(self.offer_parts(a, "back")), 3)
        self.assertNotIn("也是", repr(a.sessions))
        self.assertNotIn("这样的", repr(a.history))
        a.discard()
        self.assertFalse(a.sessions or a.history)

    def test_alternating_lengths_keep_both(self):
        a = SessionPace()
        for i in range(24):
            codes = ("#2,2,2", "#2,3,3") if i % 2 else ("#2,2,2",)
            self.assertEqual(len(self.offer_parts(a, str(i), *codes)), 3)

    def test_single_segment_does_not_delay_probe(self):
        a = SessionPace()
        for i in range(3):
            self.offer_parts(a, str(i), "#2,2,2")
        for i in range(2):
            self.assertEqual(len(self.offer_parts(a, "short" + str(i), "#2,2,2")), 2)
            self.offer_parts(a, "single" + str(i), "#2,1,1", parts=("到了", "吗"))
        self.assertEqual(len(self.offer_parts(a, "probe")), 3)

    def test_segment_signal_guards(self):
        a = SessionPace()
        for i in range(10):
            self.offer_parts(a, str(i))
            a.record_scope(1, str(i), "#2,2,2", "wrong.exe")
            a.record_scope(1, "stale", "#2,2,2", "editor.exe")
            a.record_scope(1, str(i), "#2,3,3", "editor.exe")
            a.record_scope(1, str(i), "#1,2,0", "editor.exe")
        self.assertFalse(a.history)
        for i in range(10):
            self.assertEqual(len(self.offer_parts(a, str(i), "#0,8,5")), 3)
        self.assertTrue(all(v.full for v in a.history["A"]))
        self.assertEqual(len(a.history["A"]), 8)
        a.discard("A")
        for i in range(3):
            self.offer_parts(a, str(i), "#2,2,2")
        for parts in [
            ("我", "喜欢", "AI"),
            ("今天", "天气", "很好！"),
            ("甲", "乙", "丙丁戊己庚辛壬癸"),
        ]:
            self.assertEqual(self.offer_parts(a, "other", parts=parts), parts)

    def test_host_adaptive_delivery(self):
        from broker import close

        host = SoloHost(":memory:")
        self.addCleanup(host.policy.view.close)
        self.addCleanup(close, host.context_event)
        host.activity = SessionPace()
        configure(host, (), False, False, False, False, True, False)
        host.apply_policy(self.learn)
        parts = ("我今天", "也是", "这样")
        with patch("broker.reply", return_value=True) as send:
            for i in range(4):
                seq = "010" + str(i)
                host.begin_activity(1, seq, host.route, "editor.exe")
                host.show(1, seq, "F", "", ["我今天"], parts)
                self.assertEqual(send.call_args.args[-1], parts if i < 3 else parts[:2])
                for code in ("#O", "#0,3,0", "#2,2,2"):
                    host.record_activity(1, seq, code, "editor.exe")
            self.assertEqual(host.pace_status, "优先一段")
            configure(host, (), True, False, False, False, True, False)
            host.apply_policy(self.learn)
            self.assertFalse(host.activity.history or host.activity.sessions)
            host.show(1, seq, "F", "", ["我今天"], parts)
            self.assertEqual(send.call_args.args[-1], parts)
        self.assertFalse(self.learn.enabled)

    def test_invalid_activity(self):
        a = SessionPace()
        a.begin_scope(1, "1", "A", "editor.exe")
        for seq, app, code in [
            ("1", "editor.exe", "#0,2,0"),
            ("1", "editor.exe", "#O"),
            ("2", "editor.exe", "#2,2,2"),
            ("1", "other.exe", "#2,2,2"),
            ("1", "editor.exe", "#0,1,3"),
        ]:
            a.record_scope(1, seq, code, app)
        self.assertFalse(a.history)

    def test_real_ranker(self):
        self.replay(CTX)

    def test_context_tag_boundaries(self):
        from adapt import features

        salt = b"synthetic"

        def tags(ctx, key=salt):
            return features(key, "yiyi", ctx, "意义", extended=True)

        self.assertEqual(tags("还有"), features(salt, "yiyi", "还有", "意义"))
        self.assertEqual(tags("活动还有"), tags("这次活动还有"))
        self.assertEqual(tags("活动还有")[1][0], tags("代表还有")[1][0])
        self.assertNotEqual(tags("活动还有")[1][1], tags("代表还有")[1][1])
        self.assertNotEqual(tags("活动还有"), tags("活动还有", b"other"))

    def test_shared_ending(self):
        self.replay(["活动还有", "代表还有"])

    def replay(self, contexts):
        model = Solo()
        self.addCleanup(model.close)
        s = self.learn
        s.configure(True, False)

        def rank(p, ctx):
            q = query(model.lex, self.mem, p, "yiyi", ctx)
            weights = s.store.apply(p, "yiyi", ctx, q.words, q.weights)
            return model.rank_candidates(
                "yiyi", ctx, "", q=replace(q, weights=weights)
            )[0][0]

        self.assertEqual([rank("试用", c) for c in contexts], ["意义", "意义"])
        for i in range(80):
            ctx = contexts[i % 2]
            q = query(model.lex, self.mem, "试用", "yiyi", ctx)
            req = s.begin(1, str(i), "tester.exe", "试用", q, ctx)
            words, sc = model.rank_candidates("yiyi", ctx, "", q=q)
            req.logits.update(sc)
            s.shown(1, str(i), "F", words)
            s.receive(1, str(i), "tester.exe", "!F" + str(words.index(WORDS[i % 2])))
            self.now += 1
        s.tick("试用")
        s.worker.join(6)
        s.tick("试用")
        self.assertEqual([rank("试用", c) for c in contexts], WORDS)
        self.assertEqual(rank("其他", contexts[1]), "意义")
        if contexts[0][-2:] == contexts[1][-2:]:
            from adapt import evaluate

            # Replay exactly the same scores and choices with only the old two-character tag.
            rows = s.store.snapshot("试用").rows
            for row, _ in rows:
                for candidate in row:
                    candidate[1] = candidate[1][0]
            _, prior = evaluate(rows, {})
            report = s.store.info("试用")[3]
            self.assertFalse(prior["promote"])
            self.assertEqual((prior["new"], report["new"], report["n"]), (11, 22, 22))
            self.assertEqual(rank("试用", "这次" + contexts[0]), "意义")
            self.assertEqual(rank("试用", "其他" + contexts[1]), "异议")
            self.assertEqual(rank("试用", "明天还有"), "意义")
        self.assertEqual(
            s.store.apply("试用", "hc", "浏览器的", ["缓存", "好处"], {}), {}
        )
        self.assertEqual(
            s.store.apply("试用", "hc", "浏览器的", ["缓存"], {"缓存": 2}), {"缓存": 2}
        )
        for (sample,) in s.store.db.execute("select sample from choices"):
            for raw in [*contexts, *WORDS]:
                self.assertNotIn(raw, sample)
        s.configure(False, False)
        self.assertEqual(rank("试用", contexts[1]), "意义")

    def test_independent_switches_and_reset(self):
        host = SoloHost(":memory:")
        host.trial_names = False
        host.learning = self.learn
        host.activity = SessionPace()
        self.addCleanup(host.policy.view.close)
        from broker import close

        self.addCleanup(close, host.context_event)

        def set_modes(adaptive, training):
            configure(host, (), False, False, False, False, adaptive, training)
            host.apply_policy(self.learn)

        set_modes(False, True)
        self.sample(0)
        self.sample(1, "其他")
        set_modes(True, True)
        for i in range(6):
            host.begin_activity(1, str(i), host.route, "a.exe")
            for code in ("#O", "#0,3,0"):
                host.record_activity(1, str(i), code, "a.exe")
        self.assertTrue(host.pace("试用", None, True).defer)
        self.assertEqual(host.pace("其他", None, True), "均衡")
        self.mem.learn("试用", "guxinglan", "顾星澜")
        host.edit_terms(
            self.learn, "reset_learning", "试用", (), host.policy.version, host.route
        )
        self.assertEqual(host.pace("试用", None, True), "均衡")
        self.assertEqual(self.learn.store.info("试用")[0], 0)
        self.assertEqual(self.learn.store.info("其他")[0], 1)
        self.assertEqual(len(self.mem.items()), 1)
        set_modes(False, True)
        self.assertEqual(self.learn.store.info("其他")[0], 1)
        set_modes(True, False)
        self.assertEqual(self.learn.store.info("其他")[0], 0)

    def test_rapid_scope_and_privacy_cycles(self):
        from broker import close

        host = SoloHost(":memory:")
        self.addCleanup(host.policy.view.close)
        self.addCleanup(close, host.context_event)
        learn = self.learn
        host.learning = learn
        host.activity = SessionPace()
        app = "chat.exe"

        def settings(private=False, excluded=()):
            configure(host, excluded, private, False, True, False, True, True, True)

        def edit(action, *args):
            host.edit_terms(
                learn, action, host.route.project, args, host.policy.version, host.route
            )

        settings()
        host.apply_policy(learn)
        edit("create", "写作")
        edit("new_person", "甲", app)
        person = host.route.target
        host.readings = {"雷": ["lei"], "鸣": ["ming"]}
        self.assertEqual(host.route.resolve(self.mem.lib, app).target, person)
        self.assertEqual(host.route.resolve(self.mem.lib, "other.exe").target, "写作")
        for n in range(24):
            seq = str(n)
            scope = host.route.target
            self.assertEqual(scope, person)
            edit("add_field", "雷鸣", "lei ming")
            self.assertEqual(len(learn.field_names), 1)
            self.sample(n, scope)
            self.assertEqual(learn.store.info(scope)[0], 1)
            host.begin_activity(1, seq, host.route, app)
            host.activity.candidate(1, seq, "F", ["谢谢您"])
            host.record_activity(1, seq, "#O", app)
            host.record_activity(1, seq, "#0,3,0", app)
            host.record_selection(1, seq, "!F0", app)
            self.assertIn(scope, host.activity.preferences)
            self.assertIn(scope, host.activity.history)
            host.begin_activity(2, seq, host.route, app)
            host.activity.candidate(2, seq, "F", ["谢谢您"])
            host.record_activity(2, seq, "#O", app)
            learn.begin(
                2, seq, app, scope, Query("yiyi", "yi yi", WORDS, {}, {}), "提出了"
            )
            learn.shown(2, seq, "F", WORDS)
            self.assertIn(2, learn.requests)
            for i in range(5):
                self.offer_parts(host.activity, f"{seq}-{i}", "#0,3,0", scope=scope)
            self.assertTrue(host.pace(scope, None, True).defer)
            self.assertEqual(host.pace_status, "选词后提示")
            edit("switch", "试用")
            self.assertEqual(host.pace_status, "均衡")
            self.assertIsNone(host.last_scope)
            self.assertFalse(host.activity.sessions or learn.requests)
            host.record_activity(2, seq, "#0,3,0", app)
            host.record_selection(2, seq, "!F0", app)
            learn.receive(2, seq, app, "!F1")
            self.assertEqual(learn.store.info(scope)[0], 1)
            self.assertEqual(learn.store.info("试用")[0], 0)
            self.assertEqual(set(host.activity.preferences), {scope})
            self.assertEqual(len(host.activity.history[scope]), 6)
            self.assertEqual(host.pace("试用", None, True), "均衡")
            settings(excluded=(app,))
            host.apply_policy(learn)
            self.assertTrue(host.policy.blocked(app))
            edit("switch", "写作")
            with self.assertRaises(ValueError):
                edit("person", "甲")
            # Consent revoked and restored before the worker sees either event.
            settings(private=True)
            settings()
            host.apply_policy(learn)
            self.assertFalse(host.activity.history or host.activity.preferences)
            self.assertFalse(learn.terms.last or learn.requests or learn.field_names)
            self.assertEqual(learn.store.info(scope)[0], 0)
            edit("person", "甲")

    def test_expression_scope_and_reversal(self):
        from lab.solo_adapt import EXPRESSIONS, ModelParts

        a = SessionPace()
        for group, (prefix, endings) in enumerate(EXPRESSIONS):
            original = ModelParts((prefix, endings[0]))
            for n, ending in enumerate([endings[-1]] * 3 + [endings[0]] * 3):
                seq = str(n)
                a.begin_scope(1, seq, "A", "chat.exe")
                word = prefix + ending
                for stage in "DRF":
                    a.candidate(1, seq, stage, [word])
                a.chosen(1, seq, "#O", "chat.exe")
                for _ in range(2):
                    a.chosen(1, seq, f"#0,{len(word)},0", "chat.exe")
                    a.selected(1, seq, "!F0", "chat.exe")
                expected = endings[-1] if n == 2 else endings[0]
                self.assertEqual(a.personalize(1, seq, original), (prefix, expected))
                self.assertEqual(a.personalize(1, seq, tuple(original)), original)
                a.begin_scope(2, seq, "B", "chat.exe")
                self.assertEqual(a.personalize(2, seq, original), original)
            self.assertEqual(a.preferences["A"][group][0], 3)
        a.discard("A")
        self.assertFalse(a.preferences or a.sessions)

    def test_expression_numeric_only(self):
        a = SessionPace()
        for i, (words, code) in enumerate(
            [
                (["自创词语"], "#0,4,0"),
                (["谢谢您", "谢谢你"], "#1,3,0"),
                (["谢谢您"], "#1,3,0"),
                (["谢谢您"], "#0,4,1"),
                (["谢谢您"], "#2,3,3"),
                (["谢谢您"], "#0,1,0"),
            ]
        ):
            seq = str(i)
            a.begin_scope(1, seq, "A", "a.exe")
            a.candidate(1, seq, "F", words)
            self.assertNotIn(words[0], repr(a.sessions))
            a.chosen(1, "other", "#0,3,0", "a.exe")
            a.chosen(1, seq, "#0,3,0", "b.exe")
            a.chosen(1, seq, code, "a.exe")
            a.selected(1, seq, "!F0", "a.exe")
        self.assertFalse(a.preferences)

    def test_expression_pages_and_stage_changes(self):
        a = SessionPace()
        for stage, slot in [("D", 1), ("R", 6), ("F", 17)]:
            a.begin_scope(1, stage, "A", "chat.exe")
            for key in "DRF":
                words = ["自创词"] * 18
                words[slot] = "谢谢您" if key == stage else "谢谢你"
                a.candidate(1, stage, key, words)
            self.assertNotIn("谢谢", repr(a.sessions))
            a.chosen(1, stage, "#1,3,0", "chat.exe")
            a.selected(1, stage, f"!{stage}{slot}", "CHAT.EXE")
        self.assertEqual(a.preferences, {"A": {0: [0, 3]}})

    def test_expression_unpaired_receipts(self):
        a = SessionPace()
        for code in ("!R1", "!F0", "!F18", "!F01", "!F-1", "!F1x", "!F2", "!F1"):
            a.begin_scope(1, "a", "A", "a.exe")
            a.candidate(1, "a", "F", ["谢谢您"] * 2 + ["麻烦您了"] * 17)
            if code != "!F1":
                a.chosen(1, "a", "#1,3,0", "a.exe")
            a.selected(1, "a", code, "a.exe")
            a.chosen(1, "a", "#1,3,0", "a.exe")
            a.selected(1, "a", "!F1", "a.exe")
        a.begin_scope(1, "b", "B", "a.exe")
        a.candidate(1, "b", "F", ["谢谢您"])
        a.chosen(1, "b", "#0,3,0", "a.exe")
        a.selected(1, "a", "!F0", "a.exe")
        a.selected(1, "b", "!F0", "b.exe")
        a.forget(1)
        a.selected(1, "b", "!F0", "a.exe")
        self.assertFalse(a.preferences)

    def test_expression_switches(self):
        from broker import close

        host = SoloHost(":memory:")
        self.addCleanup(host.policy.view.close)
        self.addCleanup(close, host.context_event)
        host.activity = SessionPace()

        def toggle(on, adaptive=False, private=False):
            configure(host, (), private, False, False, False, adaptive, False, on)

        toggle(True)
        host.apply_policy(self.learn)
        for i in range(3):
            host.begin_activity(1, str(i), host.route, "chat.exe")
            host.activity.candidate(1, str(i), "F", ["谢谢您"])
            host.record_activity(1, str(i), "#0,3,0", "chat.exe")
            host.record_selection(1, str(i), "!F0", "chat.exe")
        self.assertFalse(host.activity.history)
        toggle(True, True)
        host.apply_policy(self.learn)
        toggle(True)
        host.apply_policy(self.learn)
        self.assertTrue(host.activity.preferences)
        toggle(False)
        toggle(True)
        host.apply_policy(self.learn)
        self.assertFalse(host.activity.preferences)
        host.activity.preferences["试用"] = {0: [0, 3]}
        toggle(True, private=True)
        host.apply_policy(self.learn)
        self.assertFalse(
            host.expressions or host.activity.preferences or host.policy.stats
        )

    def test_deep_receipt_boundaries(self):
        learn = self.learn
        learn.readings = {"予": ["yu"]}
        learn.configure(True, True)

        def pick(seq, ch, index):
            q = Query("yu", "yu", ["于", "雨"], {}, {})
            learn.begin(1, seq, "test.exe", "试用", q, "舒")
            learn.shown(1, seq, "F", ["于"] * index + [ch])
            learn.receive(1, seq, "test.exe", f"!F{index}")

        pick("1", "错", 31)
        pick("2", "予", 60)
        self.assertNotIn(1, learn.terms.last)
        pick("3", "予", 59)
        self.assertEqual(learn.terms.last[1][3], [("yu", "予", 59)])
        self.assertEqual(learn.store.info("试用")[0], 0)
        learn.configure(True, False)
        pick("4", "予", 31)
        self.assertNotIn(1, learn.terms.last)
        self.assertEqual(learn.store.info("试用")[0], 0)

    def test_unscored_fourth_page_phrases(self):
        learn = self.learn
        learn.configure(True, True)
        words = [f"候选{i}" for i in range(18)]
        extra = ["你保存", "你补充", "你报错", "你编程"]
        for stage in ("R", "F"):
            for index in range(18, 22):
                seq = stage + str(index)
                q = Query("nbc", "nbc", words, {}, {})
                learn.begin(1, seq, "test.exe", "试用", q, "舒")
                learn.shown(1, seq, stage, words + extra)
                learn.receive(1, seq, "test.exe", f"!{stage}{index}")
                self.assertNotIn(1, learn.terms.last)
                self.assertEqual(learn.store.info("试用")[0], 0)

    def test_deep_clients(self):
        for arch in ("x64", "x86"):
            path = self.folder / (arch + ".db")
            host = SoloHost(path)
            configure(host, (), False, True, True, False)
            host.start()
            try:
                self.assertTrue(host.ready.wait(8))
                self.assertFalse(host.error)
                exe = (
                    Path(__file__).resolve().parents[1]
                    / "native/diagnostics/solo"
                    / arch
                    / "Smoke.exe"
                )
                subprocess.run(
                    [str(exe)],
                    cwd=exe.parent,
                    env=dict(os.environ, ECHO_SOLO_DEEP="1"),
                    check=True,
                    timeout=25,
                )
                rows = host.request("list", "试用").result(3)[2]
                self.assertEqual({(x.word, x.py) for x in rows}, {("舒予", "shuyu")})
            finally:
                host.shutdown()

    def test_expression_clients(self):
        for arch in ("x64", "x86"):
            path = self.folder / (arch + ".db")
            host = SoloHost(path)
            configure(host, (), False, False, False, False, expressions=True)
            host.start()
            try:
                self.assertTrue(host.ready.wait(8))
                self.assertFalse(host.error)
                exe = (
                    Path(__file__).resolve().parents[1]
                    / "native/diagnostics/solo"
                    / arch
                    / "Smoke.exe"
                )
                subprocess.run(
                    [str(exe)],
                    cwd=exe.parent,
                    env=dict(os.environ, ECHO_SOLO_EXPRESSIONS="1"),
                    check=True,
                    timeout=35,
                )
                self.assertEqual(
                    host.activity.preferences["试用"], {0: [0, 3], 5: [3, 0]}
                )
                self.assertFalse(host.activity.history or host.activity.pending)
                self.assertFalse(host.learning.enabled)
            finally:
                host.shutdown()
            self.assertFalse(host.activity.preferences)
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(
                    db.execute("select count(*) from events").fetchone()[0], 0
                )

    def test_segment_clients(self):
        for arch in ("x64", "x86"):
            host = SoloHost(self.folder / (arch + ".db"))
            configure(host, (), False, False, False, False, True, False)
            host.start()
            try:
                self.assertTrue(host.ready.wait(8))
                self.assertFalse(host.error)
                exe = (
                    Path(__file__).resolve().parents[1]
                    / "native/diagnostics/solo"
                    / arch
                    / "Smoke.exe"
                )
                subprocess.run(
                    [str(exe)],
                    cwd=exe.parent,
                    env=dict(os.environ, ECHO_SOLO_SEGMENTS="1"),
                    check=True,
                    timeout=20,
                )
                history = host.activity.history["试用"]
                self.assertEqual([v.partial for v in history], [True] * 3 + [False] * 4)
                self.assertEqual(
                    [v.shortened for v in history],
                    [False] * 3 + [True] * 2 + [False] * 2,
                )
                self.assertEqual([v.full for v in history], [False] * 5 + [True] * 2)
            finally:
                host.shutdown()
            self.assertFalse(host.activity.history)

    def test_real_clients(self):
        path = self.folder / "other.db"
        host = SoloHost(path)
        configure(host, (), False, False, False, False, True, True)
        host.start()
        try:
            self.assertTrue(host.ready.wait(8))
            self.assertFalse(host.error)
            for arch in ("x64", "x86"):
                exe = (
                    Path(__file__).resolve().parents[1]
                    / "native"
                    / "diagnostics"
                    / "solo"
                    / arch
                    / "Smoke.exe"
                )
                subprocess.run([str(exe)], cwd=exe.parent, timeout=24, check=True)
            self.assertGreater(host.learning.receipts, 0)
            self.assertTrue(any(x.accepted for x in host.activity.history["试用"]))
            self.assertFalse(host.activity.pending)
            configure(host, (), False, False, False, False, False, False)
            configure(host, (), False, False, False, False, True, True)
            host.request("list", "试用").result(3)
            self.assertFalse(host.activity.history)
            configure(host, (), True, False, False, False, True, True)
            deadline = time.monotonic() + 2
            while host.learning.enabled and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertFalse(host.learning.enabled or host.adaptive or host.trial_train)
        finally:
            host.shutdown()
        db = sqlite3.connect(path)
        try:
            tables = {r[0] for r in db.execute("select name from sqlite_master")}
            self.assertFalse(tables & {"choices", "personal", "echo_daily"})
            self.assertEqual(db.execute("select count(*) from events").fetchone()[0], 0)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
