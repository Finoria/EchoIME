import json
import runpy
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from cassotis import BASE
from feedback import DAY, LIMIT, RETENTION, Observation, Pace, Signal
from layers import Layers
from memory import Memory
from pipeline import feedback_for, pacing
from predict import rank
from spaces import Route
from test_prediction import Fake


class Observations(unittest.TestCase):
    def obs(self, word="我认为"):
        return Observation.begin(
            "试用", "甲", "worenwei", [word, "其他"], "甲：", word, True, 10
        )

    def test_intent(self):
        d = self.obs()
        self.assertEqual(
            d.assess("甲：我觉得", 11),
            (Signal("措辞", "worenwei", "我认为", "我觉得", 1), True),
        )
        self.assertEqual(d.assess("甲：我认为应该先走", 13)[0].kind, "采纳")
        self.assertEqual(d.assess("乙：我觉得", 11), (None, False))
        self.assertEqual(d.assess("甲：已经完全变了", 11), (None, False))
        self.assertIsNone(d.assess("甲：我觉得", 31)[0])
        self.assertIsNone(d.assess("甲：123456", 11, True)[0])
        self.assertEqual(d.assess("甲：在我看来", 11, True)[0].new, "在我看来")

    def test_deletion_timing(self):
        d = self.obs()
        self.assertEqual(
            d.assess("甲：", 12),
            (Signal("立即删除", "worenwei", "我认为", "", 1), True),
        )
        self.assertIsNone(d.assess("甲：", 14)[0])
        d.edit_time = 11
        self.assertEqual(d.assess("甲：", 16)[0].kind, "立即删除")

    def test_shortening(self):
        d = self.obs()
        d.accepted += "这个方案不错"
        self.assertEqual(d.assess("甲：我认为", 14), (Signal("截短", tail=1), False))
        self.assertEqual(d.assess("甲：我觉得这个方案不错", 14)[0].kind, "措辞")
        self.assertFalse(d.assess("甲：我认为这个方案没用", 14)[0])


class Records(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "local.db"
        self.mem = Memory(self.path, lambda: self.now)
        self.addCleanup(lambda: self.mem.close())
        self.store = self.mem.feedback
        self.sig = Signal("同音纠正", "yiyi", "意义", "异议", 1)
        self.words = ["意义", "异议"]

    def top(self, p="A", r="甲"):
        weights = self.store.profile(p, r).adjust("yiyi", self.words, {})
        return rank(self.words, weights, {})[0]

    def test_remove_selected_matches_preview(self):
        from feedback import Profile
        from spaces import prediction_epoch

        ids = [self.store.add("A", "甲", self.sig) for _ in range(3)]
        self.store.add("A", "乙", self.sig)
        self.store.add("B", "甲", self.sig)
        self.mem.learn("A", "yiyi", "异议")
        before = prediction_epoch(self.mem.db, Route("A"))
        other = prediction_epoch(self.mem.db, Route("B"))
        snapshot = [row for row in self.store.rows("A") if row[1] == "甲"]
        preview = Profile.from_history(snapshot, {ids[0]})
        self.assertEqual(self.top(), "异议")
        self.store.remove_selected("A", "甲", snapshot, [ids[0]])
        self.assertEqual(self.top(), "意义")
        self.assertEqual(self.store.profile("A", "甲").counts, preview.counts)
        self.assertEqual(len(self.store.rows("A")), 3)
        self.assertEqual(len(self.store.rows("B")), 1)
        self.assertTrue(self.mem.items("A"))
        self.assertNotEqual(before, prediction_epoch(self.mem.db, Route("A")))
        self.assertEqual(other, prediction_epoch(self.mem.db, Route("B")))

    def test_reject_stale_and_cross_role_batch(self):
        uid = self.store.add("A", "甲", self.sig)
        snapshot = self.store.rows("A")
        foreign = self.store.add("A", "乙", self.sig)
        with self.assertRaises(ValueError):
            self.store.remove_selected("A", "甲", snapshot, [uid, foreign])
        other = Memory(self.path, lambda: self.now)
        self.addCleanup(other.close)
        other.feedback.add("A", "甲", self.sig)
        with self.assertRaises(ValueError):
            self.store.remove_selected("A", "甲", snapshot, [uid])
        self.assertEqual(len(self.store.rows("A")), 3)

    def test_ignore_ambiguous_negatives(self):
        for _ in range(8):
            for s in (
                Signal("采纳", tail=1),
                self.sig,
                Signal("立即删除", "yi", "一", tail=1),
            ):
                self.store.add("A", "甲", s)
        self.store.add("A", "甲", Signal("跳过", tail=1))
        p = self.store.profile("A", "甲")
        self.assertEqual(p.rates, [False])
        self.assertEqual(p.pace("自适应"), "均衡")

    def test_pace_scope_and_recovery(self):
        for _ in range(6):
            self.store.add("A", "甲", Signal("跳过", tail=1))

        def mode(route, enabled=True, layers=None):
            return pacing(
                "自适应", feedback_for(self.mem, route, "甲：好", enabled, layers), True
            )

        self.assertEqual(mode(Route("A")), Pace("精简", 0.12, True))
        self.assertEqual(mode(Route("A"), False), "均衡")
        self.assertEqual(mode(Route("A"), layers=Layers(style=False)), "均衡")
        self.assertEqual(mode(Route("B")), "均衡")
        self.assertEqual(mode(Route("A", role="乙")), "均衡")
        self.assertEqual(pacing("均衡", self.store.profile("A", "甲"), True), "均衡")
        for _ in range(7):
            self.store.add("A", "甲", Signal("采纳", tail=2))
        self.assertEqual(mode(Route("A")), Pace("积极"))

    def test_trim_undo(self):
        for _ in range(3):
            uid = self.store.add("A", "甲", Signal("截短", tail=2))
        self.assertEqual(
            self.store.profile("A", "甲").pace("自适应"), Pace("精简", 0.08)
        )
        self.store.remove("A", uid)
        self.assertEqual(self.store.profile("A", "甲").pace("自适应"), "均衡")

    def test_three_corrections_then_reversal(self):
        for _ in range(2):
            self.store.add("A", "甲", self.sig)
        self.assertEqual(self.top(), "意义")
        uid = self.store.add("A", "甲", self.sig)
        self.assertEqual(self.top(), "异议")
        self.assertEqual(self.top("B"), "意义")
        self.assertEqual(self.top("A", "乙"), "意义")
        reverse = self.store.add("A", "甲", Signal("同音纠正", "yiyi", "异议", "意义"))
        self.assertEqual(self.top(), "意义")
        self.store.remove("A", reverse)
        self.assertEqual(self.top(), "异议")
        self.store.remove("A", uid)
        self.assertEqual(self.top(), "意义")

    def test_bounded_influence(self):
        for _ in range(15):
            self.store.add("A", "甲", self.sig)
            self.store.add("A", "甲", Signal("立即删除", "yiyi", "意义"))
        weights = self.store.profile("A", "甲").adjust("yiyi", self.words, {})
        self.assertGreaterEqual(weights["意义"], -1.0)
        self.assertLessEqual(weights["异议"], 1.15)
        self.assertEqual(
            rank(self.words, weights, {"意义": -1.85, "异议": -6.92})[0], "意义"
        )

    def test_delete_not_skip(self):
        for _ in range(8):
            self.store.add("A", "甲", Signal("跳过", tail=1))
        self.assertEqual(self.top(), "意义")
        self.assertTrue(self.store.profile("A", "甲").quiet)
        for _ in range(3):
            self.store.add("A", "甲", Signal("立即删除", "yiyi", "意义"))
        self.assertEqual(self.top(), "异议")
        for _ in range(2):
            self.store.add("A", "甲", Signal("采纳", tail=2))
        self.assertFalse(self.store.profile("A", "甲").quiet)

    def test_retention(self):
        for _ in range(LIMIT + 3):
            self.store.add("A", "甲", Signal("采纳"))
        self.assertEqual(len(self.store.rows("A")), LIMIT)
        self.now += RETENTION - DAY
        self.store.add("A", "乙", Signal("采纳"))
        self.now += DAY
        self.store.prune()
        self.assertEqual(len(self.store.dump()), 1)

    def test_restore(self):
        self.store.add("A", "甲", self.sig)
        self.mem.close()
        self.mem = Memory(self.path, lambda: self.now)
        self.store = self.mem.feedback
        expected = self.store.dump()
        self.assertEqual(len(expected), 1)
        f = self.path.with_suffix(".json")
        self.mem.save(f)
        self.store.remove("A")
        self.mem.load(f, True)
        self.mem.load(f)
        self.assertEqual(self.store.dump(), expected)
        data = json.loads(f.read_text(encoding="utf8"))
        data["feedback"][0][5] = "不允许123"
        f.write_text(json.dumps(data), encoding="utf8")
        with self.assertRaises(ValueError):
            self.mem.load(f, True)
        self.assertEqual(self.store.dump(), expected)
        data["version"] = 2
        del data["feedback"]
        f.write_text(json.dumps(data), encoding="utf8")
        self.mem.load(f, True)
        self.assertEqual(self.store.dump(), [])


class Panel(unittest.TestCase):
    def setUp(self):
        r = self.root = tk.Tk()
        r.withdraw()
        self.app = runpy.run_path(str(Path(__file__).with_name("echo.pyw")))["App"](
            r, ":memory:"
        )
        self.addCleanup(self.app.close)
        self.m = Fake()
        self.m.release.set()
        self.app.engine.factory = lambda: self.m
        self.app.dictionary.lookup = lambda k: (
            ["意义", "异议"] if k == "yiyi" else ["我认为"]
        )
        self.e = self.app.edits
        self.wait(lambda: self.app.demo)

    def wait(self, check):
        end = time.monotonic() + 4
        while not check() and time.monotonic() < end:
            self.root.update()
            time.sleep(0.005)
        self.assertTrue(check())

    def type(self, py="worenwei", prefix=""):
        self.app.example(prefix, py, False)
        self.wait(lambda: bool(self.app.steps.parts))

    def test_edit_timeout_and_simple_delete(self):
        self.e.enabled.set(True)
        self.type()
        self.app.tab()
        self.app.before.set("我觉得")
        # Simulate timer dispatch without leaving the real Tk callback queued.
        self.root.after_cancel(self.e.timer)
        self.e.timeout()
        self.assertFalse(self.e.data.dump())
        self.type()
        self.app.tab()
        self.app.before.set("")
        self.e.finish()
        self.assertEqual(self.e.data.dump()[0][3], "立即删除")

    def test_no_consent_or_demo(self):
        self.type()
        self.app.tab()
        self.app.before.set("我觉得")
        self.e.finish(True)
        self.assertFalse(self.e.data.dump())
        self.e.enabled.set(True)
        self.app.example("", "dongzuo", True)
        self.app.accept(3)
        self.e.finish()
        self.assertFalse(self.e.data.dump())

    def test_alternative_and_undo(self):
        a = self.app
        self.e.enabled.set(True)
        for _ in range(3):
            self.type()
            self.assertFalse(self.e.hint)
            a.tab()
            a.before.set("我觉得")
            self.e.finish(True)
        self.type()
        self.assertEqual(self.e.hint, "我觉得")
        self.assertEqual(a.order[0], "我认为")
        self.e.use_hint()
        self.assertEqual(a.before.get(), "我觉得")
        self.assertEqual(len(self.e.data.dump()), 3)
        self.e.undo()
        self.type()
        self.assertFalse(self.e.hint)

    def test_delete_and_recreate_during_pair_confirmation(self):
        from spaces import Directory

        a = self.app
        book = Directory(a.mem)
        project = book.create("重建样例")
        a.project.set(project)
        self.e.enabled.set(True)
        self.type()
        a.tab()
        a.before.set("在我看来")

        def recreate(*_):
            book.delete_project(project, book.deletion_preview(project))
            book.create(project)
            return True

        with patch("feedback_ui.messagebox.askyesno", side_effect=recreate) as ask:
            self.e.finish(True)
            ask.assert_called_once()
        self.assertIn(project, book.projects())
        self.assertFalse(self.e.data.dump())
        self.assertFalse(a.mem.db.in_transaction)

    def test_manual_pair_confirmation(self):
        self.e.enabled.set(True)
        for answer in [False, True]:
            self.type()
            self.app.tab()
            self.app.before.set("在我看来")
            with patch("feedback_ui.messagebox.askyesno", return_value=answer):
                self.e.finish(True)
            self.assertEqual(len(self.e.data.dump()), int(answer))

    def test_correction_order(self):
        a = self.app
        self.e.enabled.set(True)
        for _ in range(3):
            self.type("yiyi", "甲：")
            a.pick(0)
            a.before.set("甲：异议")
            self.e.finish()
        self.type("yiyi", "甲：")
        self.assertEqual(a.order[0], "异议")
        self.type("yiyi", "乙：")
        self.assertEqual(a.order[0], "意义")
        a.tabs.select(3)
        self.root.update()
        self.assertEqual(len(self.e.tree.get_children()), 3)
        self.e.tree.selection_set(self.e.tree.get_children()[0])
        self.e.remove()
        self.assertEqual(len(self.e.data.dump()), 2)

    def test_deleted_project_cannot_return_from_feedback_timer(self):
        from spaces import Directory

        a = self.app
        book = Directory(a.mem)
        project = book.create("临时样例")
        a.project.set(project)
        self.e.enabled.set(True)
        self.type()
        a.tab()
        self.assertIsNotNone(self.e.draft)
        book.delete_project(project, book.deletion_preview(project))
        self.root.after_cancel(self.e.timer)
        self.e.timeout()
        self.assertFalse(self.e.data.dump())
        self.assertNotIn(project, book.projects())

    def test_undo_also_discards_feedback_for_that_selection(self):
        a = self.app
        a.learn.set(True)
        self.e.enabled.set(True)
        self.type()
        a.tab()
        self.assertTrue(a.last)
        a.undo()
        self.assertIsNone(self.e.draft)
        self.assertFalse(a.steps.parts)
        self.assertFalse(a.mem.items())

    def test_retract_only_matching_selection(self):
        a = self.app
        a.learn.set(True)
        self.e.enabled.set(True)
        a.mem.learn("试用", "yiyi", "意义", "其他来源")
        self.type("yiyi")
        a.pick(0)
        self.assertEqual(a.mem.items()[0].count, 2)
        a.before.set("")
        self.e.finish()
        self.assertEqual(a.mem.items()[0].count, 1)
        self.assertEqual(a.mem.items()[0].sources, ("其他来源",))

    def test_escape_after_first_tab_counts_once(self):
        self.e.enabled.set(True)
        self.type()
        self.app.tab()
        self.app.escape()
        self.assertEqual([r[3] for r in self.e.data.dump()], ["跳过"])

    def test_adaptive_frequency(self):
        self.e.enabled.set(True)
        for _ in range(6):
            self.type()
            self.assertGreater(len(self.app.steps.parts), 1)
            self.app.escape()
        lengths = []
        for _ in range(3):
            self.type()
            lengths.append(len(self.app.steps.parts))
        self.assertEqual(lengths[:2], [1, 1])
        self.assertGreater(lengths[2], 1)
        self.app.mode.set("均衡")
        self.type()
        self.assertGreater(len(self.app.steps.parts), 1)

    def test_context_privacy(self):
        a = self.app
        self.e.enabled.set(True)
        self.type(prefix="我在栖雾港买了一个秘密礼物")
        a.accept(3)
        a.py.set("x")
        self.assertEqual(self.e.data.dump()[0][3], "采纳")
        self.assertNotIn("秘密", str(self.e.data.dump()))
        self.type()
        a.tab()
        a.before.set("我觉得")
        self.e.enabled.set(False)
        self.e.finish()
        self.assertEqual(len(self.e.data.dump()), 1)


@unittest.skipUnless(BASE, "Cassotis 2.11.0 required")
class RealModel(unittest.TestCase):
    def test_edit_scenarios(self):
        root = tk.Tk()
        root.withdraw()
        a = runpy.run_path(str(Path(__file__).with_name("echo.pyw")))["App"](
            root, ":memory:"
        )
        self.addCleanup(a.close)

        def wait(condition):
            end = time.monotonic() + 10
            while not condition() and time.monotonic() < end:
                root.update()
                time.sleep(0.005)
            self.assertTrue(condition())

        wait(lambda: a.demo)
        a.edits.enabled.set(True)

        def type_word(key, context=""):
            a.example(context, key, False)
            wait(lambda: bool(a.steps.parts))
            self.assertIn("实时预测", a.status.cget("text"))
            return a.order[0]

        for _ in range(3):
            self.assertEqual(type_word("worenwei"), "我认为")
            a.tab()
            a.text.delete(0, "end")
            a.text.insert(0, "我觉得")
            a.edits.finish(True)
        self.assertEqual(type_word("worenwei"), "我认为")
        self.assertEqual(a.edits.hint, "我觉得")
        a.edits.alt.invoke()
        self.assertEqual(a.before.get(), "我觉得")
        a.edits.undo()
        type_word("worenwei")
        self.assertFalse(a.edits.hint)
        for _ in range(3):
            self.assertEqual(type_word("yiyi"), "意义")
            a.pick(0)
            a.before.set("异议")
            a.edits.finish()
        self.assertEqual(type_word("yiyi"), "异议")
        self.assertEqual(type_word("yiyi", "这件事没有任何"), "意义")
        a.edits.undo()
        self.assertEqual(type_word("yiyi"), "意义")
