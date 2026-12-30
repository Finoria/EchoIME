"""Reversible user decisions and delayed dialogue generation with synthetic traffic."""

import time
import tkinter as tk
import unittest
from threading import Event
from unittest.mock import Mock, patch

import drama
from center import Center
from pipeline import Query
from predict import Predictor
from spaces import Route
from test_prediction import Fake


def sample():
    return drama.Actor("甲", ("看那边。", "听。", "静一静。"), "简洁。")


class DetectionTests(unittest.TestCase):
    def test_bench_observer_accepts_wake_and_shutdown_messages(self):
        from bench_space import Audit

        audit = Audit()
        audit.blocked = True
        audit.put(None)
        audit.put((1, "0101", "test.exe", "wo", ""))
        audit.put((1, None, "", "", ""))
        self.assertIsNone(audit.get_nowait())
        self.assertEqual((audit.leaks, audit.contexts), (0, 0))
        audit.put((1, "0102", "test.exe", "wo", "前\n后"))
        self.assertEqual((audit.leaks, audit.contexts), (1, 1))

    def test_same_markers_as_importer(self):
        actor = sample()
        session = drama.Session("试用", {"甲": actor}, drama.AUTO, "走廊")
        with patch("drama.chat") as chat:
            for marker in (
                "密\u200b码",
                "ＰＡＳＳＷＯＲＤ",
                "１２\u2060３４５６",
                "电**话",
            ):
                self.assertIsNone(session.cue(Route("试用"), "甲：" + marker))
                self.assertFalse(actor.complete(marker, "等一下"))
                self.assertFalse(actor.complete("", marker + "高" * 70))
                with self.assertRaises(ValueError):
                    drama.analyze(actor.name, actor.lines + (marker,))
            with self.assertRaises(ValueError):
                drama.analyze(actor.name, ("同一句", "同一句", "还有一句"))
            chat.assert_not_called()

    def test_check_generated_text_and_sensitive_boundary(self):
        actor = sample()
        with patch("drama.chat", return_value="密\u200b码"):
            with self.assertRaises(ValueError):
                drama.analyze(actor.name, actor.lines)
            self.assertFalse(actor.complete("测试", "密"))
        with patch("drama.chat", return_value="等等，我来。") as chat:
            self.assertEqual(actor.complete("Ａ区", "等等"), "，我来。")
            self.assertEqual(chat.call_args.args[1]["场景"], "Ａ区")


class Controls(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.a = Center(self.root, ":memory:")
        self.addCleanup(self.a.close)
        self.addCleanup(self.root.update_idletasks)

    def wait(self, ready):
        deadline = time.monotonic() + 4
        while not ready():
            self.root.update()
            if time.monotonic() >= deadline:
                self.fail("timed out waiting for synthetic result")
            time.sleep(0.002)

    def trial(self):
        d = self.a.open_workshop()
        d.demo()
        d.review({"甲": sample()})
        return d

    def test_no_processing_while_private_or_ai_disabled(self):
        for var, value in ((self.a.private, True), (self.a.ai, False)):
            var.set(value)
            d = self.trial()
            with (
                patch("drama_ui.messagebox.askyesno", return_value=True) as confirm,
                patch.object(d, "run") as run,
            ):
                d.analyze()
                d.compare(True)
                d.enable()
                run.assert_not_called()
                confirm.assert_not_called()
            self.assertIn("暂停", d.note["text"])
            d.close()
            var.set(not value)

    def test_confirmation_rechecks_permission_even_after_round_trip(self):
        d = self.trial()

        def toggle(*_, **kw):
            self.a.private.set(True)
            self.a.private.set(False)
            return True

        with (
            patch("drama_ui.messagebox.askyesno", side_effect=toggle),
            patch.object(d, "run") as run,
        ):
            d.analyze()
            run.assert_not_called()
            d.checked = d.sync()
            d.enable()
        self.assertIsNone(getattr(self.a, "workshop", None))
        self.assertFalse(d.checked)

    def test_edited_scene_or_selection_cannot_be_enabled_from_old_prompt(self):
        d = self.trial()
        for edit in (lambda: d.scene.set("窗外起雾。"), lambda: d.choice.set("甲")):

            def change(*_, edit=edit, **kw):
                edit()
                return True

            d.checked = d.sync()
            with patch("drama_ui.messagebox.askyesno", side_effect=change):
                d.enable()
            self.assertIsNone(getattr(self.a, "workshop", None))

    def test_two_actors_revoked_after_first_dispatch(self):
        d = self.a.open_workshop()
        d.demo()
        entered = Event()
        release = Event()
        self.addCleanup(release.set)

        def slow(*_, **kw):
            entered.set()
            release.wait(4)
            return "未授权的旧摘要。"

        with (
            patch("drama_ui.messagebox.askyesno", return_value=True),
            patch("drama.chat", side_effect=slow) as call,
        ):
            d.analyze()
            self.assertTrue(entered.wait(2))
            self.a.ai.set(False)
            self.a.ai.set(True)
            release.set()
            self.wait(lambda: not d.busy)
            self.assertEqual(call.call_count, 1)
            self.assertFalse(d.actors)
            self.assertFalse(d.checked)
            d.analyze()
            self.wait(lambda: not d.busy)
            self.assertEqual(call.call_count, 3)
            self.assertEqual(len(d.actors), 2)

    def test_queued_comparison_does_not_load_model_after_scope_switch(self):
        d = self.trial()
        with patch("drama_ui.Model") as model:
            jobs = []
            d.run = lambda fn, done: jobs.append(fn)
            d.compare(True)
            self.assertEqual(len(jobs), 1)
            self.a.project.set("走廊")
            self.a.project.set("试用")
            self.assertEqual(jobs[0](), [])
            model.assert_not_called()

    def test_sensitive_scene_summary_and_observer_cleanup(self):
        a = self.a
        watched = (a.ai, a.private, a.project, a.person)
        before = [v.trace_info() for v in watched]
        d = self.trial()
        with patch.object(d, "run") as run:
            d.scene.set("密\u200b码")
            d.compare()
            d.scene.set("库房。")
            d.summary.insert("end", "ＡＰＩ＿ＫＥＹ")
            d.compare(True)
            run.assert_not_called()
        d.close()
        self.assertEqual([v.trace_info() for v in watched], before)

    def start_delayed(self):
        a = self.a
        actor = sample()
        a.set_workshop(drama.Session("试用", {"甲": actor}, drama.AUTO, "天色渐暗。"))
        a.lex = Mock()
        a.engine = Predictor(Fake)
        a.clear()
        a.result.set("甲：")
        self.release = Event()
        self.started = Event()

        def slow(_, data, *args):
            self.started.set()
            self.release.wait(4)
            return data["已经写好"] + "看清楚。"

        chat = patch("drama.chat", side_effect=slow)
        self.chat = chat.start()
        self.addCleanup(chat.stop)
        self.addCleanup(self.release.set)
        with patch(
            "center.query",
            return_value=Query("yiyi", "yi yi", ["意义", "一一"], {}, {}),
        ):
            a.raw.set("yiyi")
            self.wait(self.started.is_set)
        self.assertEqual(a.terms[0], "一一")
        self.assertFalse(a.tails)
        self.assertTrue(a.early_choice)

    def test_first_tab_keeps_only_matching_continuation(self):
        self.start_delayed()
        a = self.a
        future = a.engine.pending
        a.tab()
        self.assertEqual(a.result.get(), "甲：一一")
        self.assertIs(a.engine.pending, future)
        self.assertFalse(a.terms)
        self.release.set()
        self.wait(lambda: not a.poll)
        self.assertEqual(self.chat.call_count, 1)
        self.assertEqual(a.tails, ["看清楚。"])
        self.assertFalse(a.terms)
        a.tab()
        self.assertEqual(a.result.get(), "甲：一一看清楚。")

    def test_different_choice_cancels_old_tail(self):
        self.start_delayed()
        a = self.a
        a.pick(1)
        self.release.set()
        self.wait(lambda: not a.poll)
        self.assertEqual(a.result.get(), "甲：意义")
        self.assertEqual(self.chat.call_count, 2)
        self.assertEqual(self.chat.call_args.args[1]["已经写好"], "意义")
        self.assertEqual(a.tails, ["看清楚。"])

    def test_disable_follow_while_waiting(self):
        self.start_delayed()
        a = self.a
        a.tab()
        a.follow.set(False)
        a.save()
        self.release.set()
        a.engine.pending.result(3)
        self.root.update()
        self.assertFalse(a.tails)
        self.assertIsNone(a.poll)
        self.assertEqual(a.result.get(), "甲：一一")

    def test_switch_to_contact_while_waiting(self):
        a = self.a
        a.book.add("试用", "小林")
        self.start_delayed()
        a.tab()
        a.person.set("小林")
        a.sync()
        self.release.set()
        a.engine.pending.result(3)
        self.root.update()
        self.assertIsNone(a.workshop)
        self.assertFalse(a.tails)
        self.assertFalse(a.result.get())
        self.assertIsNone(a.poll)
