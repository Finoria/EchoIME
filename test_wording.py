"""No profile, file import, live host, network or real keyboard required."""

import sys
import tkinter as tk
import unittest
from concurrent.futures import Future
from unittest.mock import Mock, patch

from center import Center
from layers import Layers
from predict import Predictor
from wording import EXPRESSIONS, Wording


class ModelTests(unittest.TestCase):
    def setUp(self):
        self.model = Wording()
        self.scope = self.model.scope("试用", "")

    def teach(self, word, n=3):
        for _ in range(n):
            self.assertTrue(self.model.learn(self.scope, word))

    def test_all_builtin_choices_and_no_free_text(self):
        for prefix, endings in EXPRESSIONS:
            for end in endings:
                with self.subTest(word=prefix + end):
                    self.model.rows.clear()
                    self.teach(prefix + end, 2)
                    self.assertIsNone(self.model.suggest(self.scope, prefix))
                    self.teach(prefix + end, 1)
                    hint = self.model.suggest(self.scope, prefix)
                    self.assertFalse(hint.inferred)
                    self.assertEqual(hint.word, prefix + end)
        self.model.rows.clear()
        for word in ("我的独特说法", "谢谢", "知道啦？", "谢谢你们", "收到啦\n"):
            self.assertFalse(self.model.learn(self.scope, word))
        self.assertFalse(self.model.rows)

    def test_cross_expression_evidence_and_local_veto(self):
        self.teach("谢谢您")
        self.assertIsNone(self.model.suggest(self.scope, "麻烦"))
        self.teach("感谢您")
        hint = self.model.suggest(self.scope, "麻烦")
        self.assertEqual(hint.word, "麻烦您了")
        self.assertTrue(hint.inferred)
        self.assertIsNone(self.model.suggest(self.scope, "知道"))
        self.teach("麻烦你了", 1)
        self.assertIsNone(self.model.suggest(self.scope, "麻烦"))
        self.assertIsNone(self.model.suggest(self.scope, "辛苦"))
        self.teach("麻烦你了", 2)
        self.assertEqual(self.model.suggest(self.scope, "麻烦").word, "麻烦你了")
        self.assertIsNone(self.model.suggest(self.scope, "辛苦"))

    def test_neutral_pronouns_and_reversal(self):
        self.teach("谢谢你")
        self.teach("辛苦了")
        self.assertIsNone(self.model.suggest(self.scope, "感谢"))
        self.teach("收到啦")
        self.teach("知道啦")
        self.assertEqual(self.model.suggest(self.scope, "明白").word, "明白啦")
        self.teach("收到了", 1)
        self.assertIsNone(self.model.suggest(self.scope, "明白"))
        self.teach("收到了", 2)
        self.assertEqual(self.model.suggest(self.scope, "收到").word, "收到了")

    def test_pause_strong_preference_on_first_disagreement(self):
        self.teach("谢谢您", 10)
        self.teach("感谢您", 5)
        self.assertTrue(self.model.suggest(self.scope, "麻烦").inferred)
        self.teach("谢谢你", 1)
        self.assertIsNone(self.model.suggest(self.scope, "谢谢"))
        self.assertIsNone(self.model.suggest(self.scope, "麻烦"))
        self.teach("谢谢您", 1)
        self.assertEqual(self.model.suggest(self.scope, "谢谢").word, "谢谢您")
        self.teach("谢谢你", 3)
        self.assertEqual(self.model.suggest(self.scope, "谢谢").word, "谢谢你")
        self.assertIsNone(self.model.suggest(self.scope, "麻烦"))

    def test_all_combinations_of_known_preferences(self):
        from lab.wording_eval import run

        stats = run()
        self.assertEqual(stats["learned_new_by_3"], 72)
        self.assertEqual(stats["still_suggests_old"], 0)
        self.assertEqual(stats["restored"], stats["return_to_old"])
        for key in (
            "aligned_transfer",
            "one_local_vote_blocks_transfer",
            "disagreement_abstains",
        ):
            self.assertEqual(stats[key], 30)

    def test_storage_limit_and_project_deletion(self):
        for i in range(129):
            self.model.learn(self.model.scope("同名", str(i)), "收到啦")
        self.assertEqual(len(self.model.rows), 128)
        self.assertNotIn(self.model.scope("同名", "0"), self.model.rows)
        self.assertNotIn("同名", repr(self.model.rows))
        self.assertNotIn("收到啦", repr(self.model.rows))
        self.assertNotEqual(Wording().scope("试用", ""), self.scope)
        self.teach("谢谢你")
        self.model.forget_project("同名")
        self.assertEqual(list(self.model.rows), [self.scope])


class ControllerTests(unittest.TestCase):
    def open_controller(self, dual):
        from unittest.mock import MagicMock

        from activity import Activity

        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        host = MagicMock(
            activity=Activity(), error=None, learn_error=None, learn_status=""
        )
        host.ready.is_set.return_value = True
        host.engine = None
        with patch.object(
            sys, "argv", ["broker.py", "--dual"] if dual else ["broker.py"]
        ):
            app = Center(root, ":memory:", host)
        self.addCleanup(app.finish)
        self.addCleanup(root.update_idletasks)
        return app

    def test_daily_dual_opt_in_stays_in_manual_preview(self):
        app = self.open_controller(True)
        v = app.wording
        self.assertIn("日用", app.version_label["text"])
        self.assertFalse(v.enabled.get() or v.transfer.get() or v.new_actions.get())
        self.assertTrue(app.edit.bind("<Control-Return>"))
        self.assertFalse(app.r.bind("<Control-Return>"))
        self.assertFalse(app.r.bind_all("<Control-Return>"))
        before = app.mem.db.total_changes
        v.open()
        v.toggle.invoke()
        for _ in range(3):
            v.buttons["谢谢您"].invoke()
        self.assertEqual(v.model.suggest(v.scope(), "谢谢").word, "谢谢您")
        self.assertEqual(before, app.mem.db.total_changes)
        v.close()
        app.private.set(True)
        self.assertFalse(v.model.rows or v.enabled.get())
        self.assertIsNone(v.scope())

    def test_single_model_fallback_has_no_shortcut(self):
        app = self.open_controller(False)
        self.assertIsNone(app.wording)
        self.assertFalse(app.edit.bind("<Control-Return>"))


class PreviewTests(unittest.TestCase):
    def setUp(self):
        flags = patch.object(sys, "argv", ["center.py", "--dual"])
        flags.start()
        self.addCleanup(flags.stop)
        self.root = tk.Tk()
        self.root.withdraw()
        a = self.a = Center(self.root, ":memory:")
        self.addCleanup(a.close)
        self.addCleanup(self.root.update_idletasks)
        self.v = a.wording
        self.scope = self.v.scope()

    def page(self, words, tails=(), *, raw="xiexie"):
        a = self.a
        a.clear()
        a.raw.set(raw)
        a.cancel()
        a.terms = list(words)
        a.tails = list(tails)
        a.preview_stamp = a.memory_stamp()
        a.draw()

    def enable(self):
        v = self.v
        v.open()
        self.assertFalse(v.enabled.get())
        v.toggle.invoke()
        self.assertTrue(v.enabled.get())

    def teach(self, word):
        for _ in range(3):
            self.v.buttons[word].invoke()

    def part(self, text, rest=(), *, choose=True):
        """Commit only a candidate, no asynchronous backend or real keystrokes."""
        a = self.a
        a.raw.set("py")
        a.cancel()
        a.terms = [text]
        a.tails = [text, *rest]
        a.preview_stamp = a.memory_stamp()
        a.draw()
        if choose:
            a.tab()

    def test_split_learning_and_no_duplicate_before_or_after_pick(self):
        v, a = self.v, self.a
        self.enable()
        v.tabs[2].invoke()
        for parts in (
            ("帮我", "查", "一下"),
            ("帮", "我", "查", "一", "下"),
            ("帮我查", "一下"),
        ):
            a.clear()
            for part in parts:
                self.part(part)
            self.assertEqual(a.result.get(), "帮我查一下")
        self.assertIn("已学", v.states[2]["text"])
        for head, verb, chosen in (("帮我", "查", False), ("帮", "我查", True)):
            a.clear()
            self.part(head)
            self.part(verb, ["看看"], choose=chosen)
            self.assertIn("补「一下」" if chosen else "补「查一下」", v.quick["text"])
            self.assertEqual(a.tails, ["看看"] if chosen else ["查", "看看"])
            v.accept()
            self.assertEqual(a.result.get(), "帮我查一下")
            self.assertFalse(v.offered or v.trail)
            self.assertEqual(
                sum(next(iter(v.model.rows[self.scope].values())).scores), 3
            )

    def enable_actions(self):
        self.enable()
        v, a = self.v, self.a
        v.tabs[1].invoke()
        self.teach("我先看看")
        self.teach("我先问问")
        v.tabs[-1].invoke()
        self.assertFalse(v.new_actions.get())
        self.assertEqual(str(v.action_rows[0][1]["state"]), "disabled")
        v.new_toggle.invoke()
        self.assertEqual(str(v.action_rows[1][1]["state"]), "disabled")
        self.assertEqual(str(v.action_rows[0][1]["state"]), "normal")
        a.clear()
        a.engine = Predictor()
        a.engine.model = Mock()
        a.engine.model.score.return_value = {"研究": -2.8, "一下": -1.4}
        return v.extension

    def prepare_transfer(self):
        from wording_ui import ACROSS

        self.enable()
        v, a = self.v, self.a
        v.tabs[ACROSS].invoke()
        self.assertFalse(v.transfer.get() or v.new_actions.get())
        for text in ("我先看看", "我再问问", "你先看一下", "帮我问一下"):
            self.teach(text)
        self.assertEqual(str(v.transfer_cards["我"][1]["state"]), "disabled")
        a.clear()
        a.engine = Predictor()
        a.engine.model = Mock()
        a.engine.model.score.return_value = {"查": -2, "一下": -2}
        return v.extension

    def show_transfer(self, text, suffix, tails=()):
        self.part(text, tails)
        self.tick_action()
        self.assertTrue(self.v.extension.future.result(timeout=3))
        self.tick_action()
        self.assertEqual(self.v.extension.suffix(), suffix)

    def test_two_transfer_cards_and_split_input_do_not_learn(self):
        a, v = self.a, self.v
        ext = self.prepare_transfer()
        before = repr(v.model.rows)
        changes = a.mem.db.total_changes
        self.part("我来查")
        self.assertFalse(ext.origin)
        a.engine.model.score.assert_not_called()
        v.transfer_toggle.invoke()
        self.assertFalse(v.new_actions.get())
        self.assertEqual(str(v.transfer_cards["我"][1]["state"]), "normal")
        v.transfer_cards["我"][2].invoke()
        self.assertIn("我先看看", v.note["text"])
        self.assertIn("我再问问", v.note["text"])
        a.clear()
        self.part("好的，明天我也想")
        self.show_transfer("查", "查", ["一下"])
        a.engine.model.score.assert_called_once_with("也想查", ["查", "一下"])
        self.assertNotIn("也想", repr(ext.origin))
        v.quick.invoke()
        self.assertEqual(a.result.get(), "好的，明天我也想查查")
        self.assertFalse(ext.shown)
        a.clear()
        self.show_transfer("请你查", "一下", ["查"])
        a.tab()
        self.assertEqual(a.result.get(), "请你查查")
        a.clear()
        self.show_transfer("请你查", "一下", ["查"])
        v.accept()
        self.assertEqual(a.result.get(), "请你查一下")
        self.assertEqual(repr(v.model.rows), before)
        self.assertEqual(a.mem.db.total_changes, changes)

    def test_transfer_cannot_replace_a_duplicate_ignored_or_old_opening(self):
        a, v = self.a, self.v
        ext = self.prepare_transfer()
        v.transfer_toggle.invoke()
        for phrase, tails in (
            ("我来查", ["查"]),
            ("请你查", ["一下"]),
            ("我先查", []),
            ("我再研究", []),
            ("我不想查", []),
        ):
            a.clear()
            self.part(phrase, tails)
            self.assertFalse(ext.origin)
        v.model.ignore(self.scope, "我再查")
        v.refresh()
        self.assertEqual(str(v.transfer_cards["我"][1]["state"]), "disabled")
        self.assertEqual(str(v.transfer_cards["你"][1]["state"]), "normal")
        a.clear()
        self.part("我来查")
        self.assertFalse(ext.origin)
        a.engine.model.score.assert_not_called()
        a.clear()
        self.show_transfer("请你查", "一下")
        v.buttons["帮我问问"].invoke()
        self.assertFalse(ext.shown or ext.origin)
        v.accept()
        self.assertEqual(a.result.get(), "请你查")

    def test_transfer_late_result_cannot_survive_toggle_or_withdrawal(self):
        a, v = self.a, self.v
        ext = self.prepare_transfer()
        v.transfer_toggle.invoke()
        self.part("我来查")
        late = Future()
        late.set_running_or_notify_cancel()
        with patch.object(a.engine.pool, "submit", return_value=late):
            self.tick_action()
        v.transfer_toggle.invoke()
        v.transfer_toggle.invoke()
        late.set_result(True)
        v.accept()
        self.assertFalse(ext.shown or ext.timer or ext.origin or ext.future)
        self.assertEqual(a.result.get(), "我来查")
        a.clear()
        self.show_transfer("请你查", "一下")
        v.toggle.invoke()
        v.accept()
        self.assertEqual(a.result.get(), "请你查")
        self.assertFalse(v.transfer.get() or ext.shown or v.model.rows)

    def test_transfer_private_and_person_switch(self):
        a, v = self.a, self.v
        ext = self.prepare_transfer()
        v.transfer_toggle.invoke()
        self.show_transfer("我来查", "查")
        a.book.add(a.route.project, "新对象")
        a.person.set("新对象")
        a.sync()
        v.accept()
        self.assertFalse(ext.shown or ext.origin or a.result.get())
        self.part("我来查")
        self.assertFalse(ext.origin)
        a.leave_person()
        self.show_transfer("我来查", "查")
        a.private.set(True)
        v.accept()
        self.assertFalse(ext.shown or v.transfer.get() or v.model.rows)
        self.assertEqual(a.result.get(), "我来查")

    def tick_action(self):
        ext = self.v.extension
        self.assertIsNotNone(ext.timer)
        self.root.after_cancel(ext.timer)
        ext._poll()

    def show_action(self):
        self.part("我先研究", ["一下", "这个问题"])
        self.tick_action()
        self.assertTrue(self.v.extension.future.result(timeout=3))
        self.tick_action()
        self.assertEqual(self.v.extension.suffix(), "研究")

    def test_unseen_read_only_choice_and_tab_keep_different_endings(self):
        a, v = self.a, self.v
        ext = self.enable_actions()
        writes = a.mem.db.total_changes
        before = repr(v.model.rows)
        self.part("这件事")
        self.show_action()
        self.assertEqual(v.quick["text"], "试补「研究」  Ctrl+Enter")
        a.engine.model.score.assert_called_once_with("我先研究", ["研究", "一下"])
        self.assertNotIn("研究", repr(ext.origin))
        self.assertEqual(a.tails, ["一下", "这个问题"])
        v.quick.invoke()
        self.assertEqual(a.result.get(), "这件事我先研究研究")
        self.assertFalse(ext.shown or v.quick["text"])
        v.accept()
        self.assertEqual(a.result.get(), "这件事我先研究研究")
        a.clear()
        self.show_action()
        a.tab()
        self.assertEqual(a.result.get(), "我先研究一下")
        self.assertEqual(a.tails, ["这个问题"])
        self.assertFalse(ext.shown)
        self.assertEqual(repr(v.model.rows), before)
        self.assertEqual(a.mem.db.total_changes, writes)

    def test_unseen_skips_duplicate_weak_or_disabled_requests(self):
        a, v = self.a, self.v
        ext = self.enable_actions()
        for phrase in ("帮我研究", "密码我先研究", "我先看看", "我先问", "我先聊聊"):
            a.clear()
            self.part(phrase)
            self.assertIsNone(ext.origin)
        a.clear()
        self.part("我先研究", ["研究", "一下"])
        self.assertIsNone(ext.origin)
        a.clear()
        v.new_toggle.invoke()
        self.part("我先研究")
        self.assertIsNone(ext.origin)
        v.new_toggle.invoke()
        a.follow.set(False)
        a.clear()
        self.part("我先研究")
        self.assertIsNone(ext.origin)
        a.engine.model.score.assert_not_called()
        a.follow.set(True)
        a.clear()
        self.part("我先研究")
        ext.deadline = 0
        self.tick_action()
        self.assertFalse(ext.shown or ext.future or ext.origin)
        a.engine.model.score.assert_not_called()

    def test_unseen_rechecks_after_wait_for_normal_completion(self):
        a = self.a
        ext = self.enable_actions()
        self.part("我先研究")
        with patch.object(a, "poll", "in flight"):
            self.tick_action()
            self.assertIsNone(ext.future)
        a.tails = ["研究"]
        self.tick_action()
        self.assertIsNone(ext.origin)
        a.engine.model.score.assert_not_called()
        a.clear()
        self.part("我先")
        self.part("研究")
        self.tick_action()
        ext.future.result(timeout=3)
        a.engine.purge()
        self.tick_action()
        self.assertFalse(ext.shown or ext.origin)

    def test_unseen_pending_and_painted_text_do_not_survive_cancellation(self):
        a, v = self.a, self.v
        ext = self.enable_actions()
        for event in ("typing", "editing", "disable", "private"):
            with self.subTest(event=event):
                a.clear()
                self.part("我先研究")
                late = Future()
                late.set_running_or_notify_cancel()
                with patch.object(a.engine.pool, "submit", return_value=late):
                    self.tick_action()
                self.assertIs(ext.future, late)
                if event == "typing":
                    a.raw.set("xin")
                elif event == "editing":
                    a.result.set("我先试")
                    a.result.set("我先研究")
                elif event == "disable":
                    v.new_toggle.invoke()
                    v.new_toggle.invoke()
                else:
                    a.private.set(True)
                    self.assertFalse(v.new_actions.get() or v.model.rows)
                late.set_result(True)
                v.accept()
                self.assertEqual(a.result.get(), "我先研究")
                self.assertFalse(ext.shown or ext.origin or ext.timer or ext.future)

    def test_unseen_withdraws_on_revocation_or_person_change(self):
        a, v = self.a, self.v
        ext = self.enable_actions()
        self.show_action()
        a.common.set(not a.common.get())
        v.accept()
        self.assertEqual(a.result.get(), "我先研究")
        self.assertFalse(ext.shown or ext.origin)
        a.clear()
        self.show_action()
        a.book.add(a.route.project, "新对象")
        a.person.set("新对象")
        a.sync()
        v.accept()
        self.assertEqual(a.result.get(), "")
        self.assertIsNone(ext.origin)
        self.assertFalse(v.window or v.quick.winfo_manager())

    def test_generated_parts_demo_and_unrelated_text_do_not_teach(self):
        v, a = self.v, self.a
        self.enable()
        a.clear()
        self.part("我先", ["看", "看"])
        a.tab()
        self.assertIsNone(v.trail)
        self.part("看")
        self.assertEqual(a.result.get(), "我先看看")
        self.assertFalse(v.model.rows)
        a.clear()
        self.part("我先看", ["看"])
        a.tab()
        self.assertFalse(v.model.rows)
        a.clear()
        a.result.set("我先")
        self.part("看看")
        self.assertFalse(v.model.rows)
        a.clear()
        self.part("我先")
        a.result.set("你先")
        self.part("看看")
        self.assertFalse(v.model.rows)
        a.clear()
        self.part("帮我")
        a.reset()
        self.assertIsNone(v.trail)
        a.clear()
        self.part("不在内置表")
        self.part("我先看看")
        self.assertFalse(v.model.rows or v.trail)

    def test_all_confirmed_splits_teach_once_only_at_the_end(self):
        from wording import CHOICES

        a, v = self.a, self.v
        self.enable()
        v.close()
        a.clear()
        stamp = a.memory_stamp()
        self.assertEqual(len(CHOICES), 63)
        for phrase, (group, choice) in CHOICES.items():
            for mask in range(1 << (len(phrase) - 1)):
                v.model.rows.clear()
                a.result.set("")
                start = 0
                for end in range(1, len(phrase) + 1):
                    if end < len(phrase) and not mask & (1 << (end - 1)):
                        continue
                    self.assertFalse(v.model.rows)
                    v.picked(phrase[start:end], stamp)
                    a.result.set(phrase[:end])
                    start = end
                row = v.model.rows[self.scope][group]
                self.assertIsNone(v.trail)
                self.assertEqual((sum(row.scores), row.scores[choice]), (1, 1))

    def test_scope_change_off_and_clearing_cannot_join_fragments(self):
        v, a = self.v, self.a
        self.enable()
        for reset in ("clear", "off", "private", "ai", "project", "escape"):
            with self.subTest(reset=reset):
                a.clear()
                self.part("帮我查")
                self.assertIsNotNone(v.trail)
                if reset == "clear":
                    v.clear_button.invoke()
                elif reset == "off":
                    v.toggle.invoke()
                    v.toggle.invoke()
                elif reset in ("ai", "private"):
                    flag = getattr(a, reset)
                    flag.set(not flag.get())
                    flag.set(not flag.get())
                    self.enable()
                elif reset == "project":
                    a.book.create("测试项目")
                    a.project.set("测试项目")
                    a.change_project()
                    v.open()
                else:
                    a.commit("")
                self.assertIsNone(v.trail)
                self.part("一下")
                self.assertFalse(v.model.rows)

    def test_pinyin_shortcut_never_replaces_space_or_tab(self):
        a, v = self.a, self.v
        self.enable()
        v.tabs[1].invoke()
        self.teach("我先看看")
        self.teach("我先问问")
        self.page(["我下次"], ["我下次", "再来"], raw="wxc")
        self.assertFalse(v.short.get() or v.offered)
        v.short_toggle.invoke()
        self.assertEqual(v.trials[2]["text"], "wxc")
        self.assertEqual(v.offered[1].word, "我先查查")
        a.tab()
        self.assertEqual(a.result.get(), "我下次")
        self.assertEqual(a.tails, ["再来"])
        self.assertIsNone(v.offered)
        self.page(["我下次"], ["我下次", "再来"], raw="wxc")
        a.pick(0)
        self.assertEqual(a.result.get(), "我下次")
        for raw in ("wxc", "WXC", "woxc", "wxcha", "woxiancha"):
            self.page(["其他"] * 7, raw=raw)
            self.assertTrue(v.offered[1].inferred)
            a.turn(1)
            self.assertFalse(v.offered)
            a.turn(-1)
            v.accept()
            self.assertEqual(a.result.get(), "我先查查")
            self.assertEqual(len(v.model.rows[self.scope]), 2)
        for raw in ("wx", "w xc", "zzwxc", "wxc2", "wxcabc", "wxc!", "wxc\n", "bwc"):
            self.page(["其他"], raw=raw)
            self.assertIsNone(v.offered)

    def test_shortcut_cancellation_does_not_capture_stale_input(self):
        a, v = self.a, self.v
        self.enable()
        v.tabs[2].invoke()
        self.teach("帮我看一下")
        v.short_toggle.invoke()
        self.page(["别忘看"], raw="bwk")
        self.assertTrue(v.offered)
        v.short_toggle.invoke()
        v.accept()
        self.assertEqual(a.result.get(), "")
        v.short_toggle.invoke()
        a.raw.set("bwkq")
        v.accept()
        self.assertFalse(v.offered)
        self.assertEqual(a.result.get(), "")
        self.page(["别忘看"], raw="bwk")
        a.common.set(not a.common.get())
        v.accept()
        self.assertFalse(v.offered)
        self.assertEqual(a.result.get(), "")
        self.page(["别忘看"], raw="bwk")
        a.private.set(True)
        self.assertFalse(v.short.get() or v.offered or v.model.rows)
        a.private.set(False)
        self.enable()
        self.assertFalse(v.short.get())

    def test_explain_ignore_and_scope_reset(self):
        v, a = self.v, self.a
        writes = a.mem.db.total_changes
        self.enable()
        v.tabs[1].invoke()
        self.teach("我先看看")
        self.teach("我先问问")
        v.states[2].invoke()
        for word in ("我先看看", "我先问问", "我先查查"):
            self.assertIn(word, v.note["text"])
        self.page(["我先查"])
        self.assertEqual(v.offered[1].word, "我先查查")
        v.mutes[2].invoke()
        v.accept()
        self.assertEqual(a.result.get(), "")
        self.assertFalse(v.offered)
        self.assertEqual(v.mutes[2]["text"], "恢复")
        self.assertEqual(str(v.buttons["我先查一下"]["state"]), "disabled")
        a.clear()
        self.part("我先查一下")
        v.mutes[2].invoke()
        self.assertEqual(v.model.suggest(self.scope, "我先查").word, "我先查查")
        v.tabs[2].invoke()
        self.assertNotIn("推测", v.states[2]["text"])
        self.assertNotIn("我先", v.note["text"])
        v.mutes[2].invoke()
        v.clear_button.invoke()
        self.assertFalse(v.model.rows)
        self.assertEqual(a.mem.db.total_changes, writes)

    def test_picker_and_hotkey_no_feedback_loop(self):
        v, a = self.v, self.a
        self.enable()
        self.teach("谢谢您")
        self.assertIn("已学", v.states[0]["text"])
        v.close()
        self.page(["谢谢", "写写"], ["谢谢", "你的帮助"])
        self.assertEqual(v.offered[1].word, "谢谢您")
        self.assertTrue(a.edit.bind("<Control-Return>"))
        self.assertEqual(a.tails, ["谢谢", "你的帮助"])
        a.tab()
        self.assertEqual(a.result.get(), "谢谢")
        self.assertEqual(a.tails, ["你的帮助"])
        self.assertTrue(v.offered[2])
        v.quick.invoke()
        self.assertEqual(a.result.get(), "谢谢您")
        self.assertIsNone(v.offered)
        self.page(["谢谢"], ["谢谢", "你"])
        v.accept()
        self.assertEqual(a.result.get(), "谢谢您")
        self.assertEqual(v.model.rows[self.scope][0].scores, [0, 3])

    def test_paged_choice_and_no_predicted_text_in_training(self):
        v, a = self.v, self.a
        self.enable()
        a.follow.set(False)
        self.page(["谢谢"], ["谢谢", "您"])
        a.accept(2)
        self.assertFalse(v.model.rows)
        for _ in range(3):
            self.page(["其他"] * 6 + ["谢谢您"])
            a.turn(1)
            a.pick(0)
        self.assertEqual(v.model.suggest(self.scope, "谢谢").word, "谢谢您")
        self.page(["谢谢", "写写"] * 5)
        a.turn(1)
        self.assertIsNone(v.offered)
        a.turn(-1)
        a.pick(0)
        self.assertIsNone(v.offered)

    def test_disabled_private_actor_and_memory_layer(self):
        v, a = self.v, self.a
        self.enable()
        self.teach("收到啦")
        self.page(["收到"])
        a.private.set(True)
        v.accept()
        self.assertEqual(a.result.get(), "")
        self.assertFalse(v.enabled.get() or v.model.rows or v.window)
        self.assertIsNone(v.open())
        a.private.set(False)
        self.enable()
        self.teach("明白啦")
        a.ai.set(False)
        self.assertFalse(v.enabled.get() or v.model.rows)
        a.ai.set(True)
        a.role.set("虚构人物")
        a.sync()
        self.assertIsNone(v.open())
        a.role.set("自动识别")
        a.sync()
        Layers(style=False).save(a.mem.db, a.route.project, False)
        self.assertIsNone(v.open())

    def test_scope_switch_and_stale_buttons(self):
        a, v = self.a, self.v
        self.enable()
        self.teach("收到啦")
        self.page(["收到"])
        self.assertTrue(v.offered)
        a.book.add("试用", "小林")
        a.person.set("小林")
        a.sync()
        self.assertIsNone(v.window)
        v.teach("收到了")
        v.accept()
        self.assertEqual(a.result.get(), "")
        self.assertNotIn(v.scope(), v.model.rows)
        v.open()
        self.teach("收到了")
        contact = v.scope()
        a.leave_person()
        self.assertEqual(v.model.suggest(v.scope(), "收到").word, "收到啦")
        v.open()
        v.clear_button.invoke()
        self.assertEqual(list(v.model.rows), [contact])
        v.toggle.invoke()
        self.assertFalse(v.model.rows)

    def test_no_implicit_enable_or_writes(self):
        a, v = self.a, self.v
        writes = a.mem.db.total_changes
        v.open()
        v.buttons["谢谢您"].invoke()
        self.assertFalse(v.model.rows)
        self.enable()
        self.teach("知道啦")
        self.teach("收到啦")
        self.assertIn("推测", v.states[-1]["text"])
        self.assertEqual(a.mem.db.total_changes, writes)
        v.trials[-1].invoke()
        self.assertEqual(a.raw.get(), "mingbai")
        self.assertIsNone(v.window)
        a.cancel()
        a.finish()
        self.assertFalse(v.model.rows)
