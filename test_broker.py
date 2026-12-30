"""Synthetic broker transitions without a live endpoint or any user data."""

import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from queue import Empty, Queue
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

from broker import Host, Residency
from memory import Memory
from predict import Predictor
from scenes import choose, identify
from spaces import Directory, Route
from test_prediction import Fake


class ResidencyTests(unittest.TestCase):
    def test_warmup_idle_reload(self):
        models = []

        def create():
            model = Fake()
            model.release.set()
            models.append(model)
            return model

        engine = Predictor(create)
        self.addCleanup(engine.close)
        control = Residency()
        control.update(engine, "启动预热", False, 1)
        engine.pool.submit(lambda: None).result(2)
        self.assertFalse(models)
        control.update(engine, "启动预热", True, 2)
        control.update(engine, "启动预热", True, 3)
        engine.pool.submit(lambda: None).result(2)
        self.assertEqual(len(models), 1)
        self.assertEqual(models[0].scored, 0)
        engine.submit("", ["一一", "意义"], {})
        engine.pending.result(3)
        expected = engine.poll()
        control.update(engine, "空闲释放", True, engine.last_submit + 119)
        self.assertIs(engine.model, models[0])
        control.update(engine, "空闲释放", True, engine.last_submit + 120)
        engine.pool.submit(lambda: None).result(2)
        self.assertIsNone(engine.model)
        self.assertFalse(engine.cache.rows)
        engine.submit("", ["一一", "意义"], {})
        engine.pending.result(3)
        self.assertEqual(engine.poll(), expected)
        self.assertEqual(len(models), 2)

    def test_disable_after_idle_releases_both_models(self):
        from unittest.mock import Mock

        from echo_dual import Background

        fast, writer = Mock(), Mock()
        engine = Background(lambda: fast, factory=lambda: writer)
        self.addCleanup(engine.close)
        control = Residency()
        control.update(engine, "启动预热", True, 1)
        engine.pool.submit(engine._ready).result(2)
        control.update(engine, "空闲释放", True, 2)
        control.update(engine, "空闲释放", True, 123)
        engine.pool.submit(lambda: None).result(2)
        writer.close.assert_called_once()
        fast.close.assert_not_called()
        control.update(engine, "空闲释放", False, 124)
        control.update(engine, "空闲释放", False, 125)
        engine.pool.submit(lambda: None).result(2)
        fast.close.assert_called_once()
        self.assertIsNone(engine.fast)
        self.assertIsNone(engine.model)

    def test_disabled_during_fast_load_then_reenabled(self):
        from unittest.mock import Mock

        from echo_dual import Background

        first, second = Mock(), Mock()
        started, release = Event(), Event()

        def load():
            if started.is_set():
                return second
            started.set()
            release.wait(3)
            return first

        engine = Background(load, factory=Fake)
        engine.enable_async_load()
        self.addCleanup(engine.close)
        self.addCleanup(release.set)
        self.assertFalse(engine.pool.submit(engine._ready).result(2))
        self.assertTrue(started.wait(2))
        engine.suspend().result(2)
        self.assertIsNone(engine.loading)
        release.set()
        engine.loader.submit(lambda: None).result(2)
        first.close.assert_called_once()
        engine.pool.submit(engine._ready).result(2)
        engine.loader.submit(lambda: None).result(2)
        self.assertTrue(engine.pool.submit(engine._ready).result(2))
        self.assertIs(engine.fast, second)
        engine.suspend().result(2)
        second.close.assert_called_once()

    def test_suspend_while_predicting_discards_result(self):
        model = Fake()
        engine = Predictor(lambda: model)
        self.addCleanup(engine.close)
        self.addCleanup(model.release.set)
        engine.submit("前文", ["一一"], {})
        self.assertTrue(model.started.wait(2))
        done = engine.suspend()
        model.release.set()
        done.result(2)
        self.assertIsNone(engine.model)
        self.assertIsNone(engine.poll())
        self.assertIsNone(engine.poll_order())
        self.assertFalse(engine.cache.rows)

    def test_failed_preload_retries(self):
        model = Fake()
        model.release.set()
        attempts = iter([None, model])

        def create():
            m = next(attempts)
            if not m:
                raise RuntimeError("unavailable")
            return m

        engine = Predictor(create)
        self.addCleanup(engine.close)
        self.assertFalse(engine.warmup().result(2))
        engine.submit("", ["一一"], {})
        engine.pending.result(3)
        self.assertIs(engine.model, model)


class BrokerTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name)
        with patch("broker.endpoint", return_value=path / "unused.txt"):
            h = self.host = Host(path / "test.db")
        h.listen = h.ready.set
        self.model = Fake()
        self.model.release.set()
        self.sent = Queue()
        self.targets = Queue()

        def reply(handle, seq, stage, label, words, parts=()):
            self.targets.put(handle)
            self.sent.put((seq, stage[0], words, parts))
            return True

        for p in [
            patch("broker.reply", side_effect=reply),
            patch(
                "broker.make_engine", side_effect=lambda: Predictor(lambda: self.model)
            ),
        ]:
            p.start()
            self.addCleanup(p.stop)
        self.waiting = Event()
        waiting = self.waiting

        class Signaled(Queue):
            def get(self, *args, **kwargs):
                if kwargs.get("timeout") == 0.5:
                    waiting.set()
                return super().get(*args, **kwargs)

        h.events = Signaled()
        h.start()
        self.addCleanup(h.shutdown)
        self.assertTrue(self.waiting.wait(4), h.error)

    def request(self, seq):
        h = self.host
        h.events.put((1, seq, f"{h.policy.version}|test.exe", "yiyi", ""))

    def scene(self, title):
        h = self.host
        if not h.observer:
            h.auto_apps = {"qq"}
            h.observer = SimpleNamespace(sample=None)
            for p in (
                patch("broker.foreground", return_value=97),
                patch(
                    "broker.choose",
                    side_effect=lambda *args: choose(*args, window=lambda: 97),
                ),
            ):
                p.start()
                self.addCleanup(p.stop)
        h.observer.sample = (
            "qq.exe",
            97,
            identify("qq", title),
            h.policy.version,
            time.monotonic(),
        )

    def ask(self, n, history):
        h = self.host
        seq = f"010{n}"
        h.events.put((1, seq, f"{h.policy.version}|QQ.exe", "yiyi", history))
        while True:
            reply = self.sent.get(timeout=2)
            self.assertEqual(reply[0], seq)
            if reply[1] == "F":
                return reply

    def test_short_lived_binding_hint_follows_real_requests(self):
        from broker import DisplayOverride

        h = self.host
        other = self.other_window()
        other.lib.bind("test.exe", "绑定项目")
        h.ai = False

        def send(number):
            seq = f"010{number}"
            self.request(seq)
            while True:
                reply = self.sent.get(timeout=3)
                self.assertEqual(reply[0], seq)
                if reply[1] == "F":
                    return

        send(1)
        self.assertEqual(h.recent_override(), DisplayOverride("bound", "绑定项目"))
        h.binding_changed("test.exe")
        self.assertIsNone(h.recent_override())
        send(2)
        self.assertIsNotNone(h.recent_override())
        h.route = Route("手选")
        self.assertIsNone(h.recent_override())
        h.policy.update(False, ["test.exe"], True)
        send(3)
        self.assertEqual(h.recent_override(), DisplayOverride("excluded"))
        self.assertNotIn("test.exe", repr(h._override))
        self.assertNotIn("yiyi", repr(h._override))
        h.policy.update(True, [], False)
        self.assertIsNone(h.recent_override())
        send(4)
        self.assertIsNone(h._override)

    def test_expired_binding_hint_is_not_current(self):
        from broker import DisplayOverride

        h = self.host
        h._override = (
            time.monotonic() - 1,
            h.policy.version,
            h._manual[1],
            DisplayOverride("bound", "旧项目"),
        )
        self.assertIsNone(h.recent_override())

    def test_scene_history_survives_only_in_own_chat(self):
        calls = []
        score = self.model.score

        def observe(before, words):
            calls.append(before)
            return score(before, words)

        self.model.score = observe
        self.scene("甲")
        self.ask(1, "")
        self.ask(2, "甲的旧内容")
        self.scene("乙")
        self.ask(3, "甲的旧内容")
        self.host.engine.cache.clear()
        self.ask(4, "甲的旧内容")
        self.assertEqual(calls[-1], "")
        self.ask(5, "甲的旧内容新")
        self.assertEqual(calls[-1], "新")

    def test_switched_chat_receipts_do_not_count_or_create_contacts(self):
        h = self.host
        h.policy.update(False, [], True)
        self.scene("甲")
        self.ask(1, "")
        self.assertIn(1, h.activity.sessions)
        self.scene("乙")
        with (
            patch.object(h, "record_activity") as stats,
            patch(
                "scenes.Links.resolve",
                side_effect=ValueError("receipt created contact"),
            ) as resolve,
        ):
            for code in ("#O", "!F0"):
                h.events.put((1, "0101", f"{h.policy.version}|QQ.exe", code, ""))
            h.events.put((1, "0102", f"{h.policy.version}|other.exe", "yiyi", ""))
            self.assertIsNotNone(self.sent.get(timeout=2))
            stats.assert_not_called()
            resolve.assert_not_called()

    def test_late_receipt_after_pause_and_rebind(self):
        self.scene("甲")
        h = self.host
        self.ask(1, "")
        h.refresh_links += 1
        with patch.object(h, "record_selection") as selected:
            h.events.put((1, "0101", f"{h.policy.version}|QQ.exe", "!F0", ""))
            self.ask(2, "")
            selected.assert_not_called()

    def test_switch_during_final_poll(self):
        self.scene("甲")
        h = self.host
        poll = h.engine.poll

        def switch():
            result = poll()
            if result:
                self.scene("乙")
            return result

        with patch.object(h.engine, "poll", side_effect=switch):
            _, _, words, parts = self.ask(1, "")
        self.assertFalse(words)
        self.assertFalse(parts)
        self.assertNotIn(1, h.activity.sessions)

    def test_late_tail_after_browser_tab_switch(self):
        self.scene("甲")
        h = self.host
        h.auto_apps = {"chrome"}

        def switch(key):
            h.observer.sample = (
                "chrome.exe",
                97,
                identify("chrome", "chatgpt.com/c/" + key),
                h.policy.version,
                time.monotonic(),
            )

        switch("aaaaaa")
        self.check_invalidation(lambda: switch("bbbbbb"), "chrome.exe")

    def test_return_to_same_chat_does_not_revive_old_tail(self):
        self.scene("甲")
        obs = self.host.observer
        sample = obs.sample
        obs.sample = (*sample, 1)
        self.check_invalidation(lambda: setattr(obs, "sample", (*sample, 3)))

    def test_current_receipts_after_stale_serial(self):
        h = self.host
        h.policy.update(False, [], True)
        self.scene("甲")
        h.observer.sample += (1,)
        self.ask(1, "")
        self.ask(2, "")
        self.scene("甲")
        h.observer.sample += (1,)
        with (
            patch.object(h, "record_selection") as selected,
            patch.object(h, "record_activity") as stats,
        ):
            for seq in ("0101", "0102"):
                for code in ("#O", "!F0"):
                    h.events.put((1, seq, f"{h.policy.version}|QQ.exe", code, ""))
            self.ask(3, "")
            stats.assert_called_once_with(1, "0102", "#O", "QQ.exe")
            selected.assert_called_once_with(1, "0102", "!F0", "QQ.exe")

    def test_late_tail_after_chat_switch(self):
        self.scene("甲")
        self.check_invalidation(lambda: self.scene("乙"))

    def test_late_tail_after_rebind(self):
        self.scene("甲")
        self.check_invalidation(lambda: setattr(self.host, "refresh_links", 1))

    def test_late_tail_after_external_app_binding(self):
        other = Memory(self.host.path)
        self.addCleanup(other.close)
        self.check_invalidation(lambda: other.lib.bind("QQ.exe", "另一项目"))

    def test_round_trip_app_binding_invalidates_receipts(self):
        h = self.host
        h.policy.update(False, [], True)
        self.ask(1, "")
        h.binding_changed("QQ.exe")
        h.binding_changed("qq.exe")
        with (
            patch.object(h, "record_selection") as selected,
            patch.object(h, "record_activity") as stats,
        ):
            for code in ("#O", "!F0"):
                h.events.put((1, "0101", f"{h.policy.version}|QQ.exe", code, ""))
            self.ask(2, "")
            selected.assert_not_called()
            stats.assert_not_called()

    def other_window(self):
        other = Memory(self.host.path)
        self.addCleanup(other.close)
        return other

    def test_pending_source_revocation(self):
        other = self.other_window()
        key = ("试用", "yiyi", "意仪")
        other.learn(*key, "手动")
        other.learn(*key, "自动")
        history = other.word_history(key)
        self.check_invalidation(
            lambda: other.revoke_word_source(history, "自动", removes_word=False)
        )
        self.assertEqual(other.items("试用")[0].sources, ("手动",))
        self.assertTrue(self.ask(2, "")[2])

    def test_pending_contact_word_removal(self):
        other = self.other_window()
        space = Directory(other).add("试用", "甲")
        self.host.route = Route("试用", space)
        key = (space, "yiyi", "意仪")
        other.learn(*key)
        self.check_invalidation(lambda: other.forget(key))

    def test_pending_project_word_with_contact(self):
        other = self.other_window()
        self.host.route = Route("试用", Directory(other).add("试用", "甲"))
        key = ("试用", "yiyi", "意仪")
        other.learn(*key)
        self.check_invalidation(lambda: other.forget(key))

    def test_pending_inherited_word_removal(self):
        import transfers

        other = self.other_window()
        key = ("来源", "yiyi", "意仪")
        other.learn(*key)
        transfers.apply(other, "来源", "试用", "继承", [key[1:]])
        self.check_invalidation(lambda: other.forget(key))

    def test_pending_feedback_revocation(self):
        from feedback import Signal

        self.host.use_feedback = True
        other = self.other_window()
        store = other.feedback
        uid = store.add("试用", "", Signal("同音纠正", "yiyi", "意义", "异议"))
        snapshot = store.rows("试用")
        self.check_invalidation(
            lambda: store.remove_selected("试用", "", snapshot, [uid])
        )

    def test_pending_document_removed(self):
        from extract import Document

        other = self.other_window()
        doc = Document(
            "a" * 64, "示例", "b" * 64, {}, [("yiyi", "意仪", "", "人物", 3)]
        )
        other.lib.apply("试用", [doc])
        self.check_invalidation(lambda: other.lib.remove("试用", doc.key))

    def test_pending_contact_pause_from_second_window(self):
        from scenes import Links

        other = self.other_window()
        self.scene("甲")
        links = Links(Directory(other))
        key = self.host.observer.sample[2].key
        self.check_invalidation(lambda: links.pause(key, True))
        self.scene("甲")
        self.assertFalse(self.ask(2, "")[3])
        self.assertTrue(links.paused(key))

    def test_pending_worker_failure_after_revocation(self):
        other = self.other_window()
        key = ("试用", "yiyi", "意仪")
        other.learn(*key)
        predict = self.model.predict

        def fail(*args):
            predict(*args)
            raise ArithmeticError("synthetic failure")

        self.model.predict = fail
        self.check_invalidation(lambda: other.forget(key))

    def test_receipt_after_project_word_removal(self):
        other = self.other_window()
        key = ("试用", "yiyi", "意仪")
        other.learn(*key)
        h = self.host
        self.ask(1, "")
        other.forget(key)
        with patch.object(h, "record_selection") as selected:
            h.events.put((1, "0101", f"{h.policy.version}|QQ.exe", "!F0", ""))
            self.ask(2, "")
            selected.assert_not_called()

    def check_actor_continuation(self, change):
        import drama

        h = self.host
        actor = drama.Actor("甲", ("快走。", "回来。", "别跑。"), "简洁。")
        session = h.workshop = drama.Session("试用", {"甲": actor}, "甲", "楼道")
        app = f"{h.policy.version}|QQ.exe"
        started, release, processed = Event(), Event(), Event()
        marker = object()
        get = h.events.get
        self.addCleanup(release.set)
        h.set_context(True)

        def observe(*args, **kwargs):
            event = get(*args, **kwargs)
            if event is marker:
                processed.set()
                return None
            return event

        def reply(_, data, *args):
            first = not started.is_set()
            started.set()
            release.wait(4)
            return data["已经写好"] + ("，原句。" if first else "，新句。")

        with (
            patch.object(h.events, "get", side_effect=observe),
            patch("drama.chat", side_effect=reply) as chat,
        ):
            h.events.put((1, "0101", app, "yiyi", "甲："))
            self.assertEqual(self.sent.get(timeout=2)[1], "D")
            _, stage, words, _ = self.sent.get(timeout=2)
            self.assertEqual(stage, "R")
            self.assertTrue(started.wait(2))
            word = words[0] if change != "word" else "异议"
            prefix = "甲：等等，" if change == "prefix" else "甲："
            if change == "session":
                h.workshop = drama.Session("试用", {"甲": actor}, "甲", "楼道")
            before = prefix + word
            if change == "right":
                before += "\n" + before + "\n后文"
            h.events.put((1, "0102", app, f"~{len(word)}", before))
            h.events.put(marker)
            self.assertTrue(processed.wait(2))
            if change == "revoke":
                session.stop.set()
            if change == "follow":
                h.follow = False
            release.set()
            seq, stage, offered, parts = self.sent.get(timeout=3)
            self.assertEqual((seq, stage), ("0102", "F"))
            if change in ("right", "revoke", "follow"):
                self.assertEqual((offered, parts, chat.call_count), ([], (), 1))
            else:
                self.assertEqual(offered, [word])
                self.assertEqual(
                    parts, (word, "，原句。" if not change else "，新句。")
                )
                self.assertEqual(chat.call_count, 2 if change else 1)

    def test_actor_fast_tab_same_request(self):
        self.check_actor_continuation("")

    def test_actor_fast_tab_new_word(self):
        self.check_actor_continuation("word")

    def test_actor_fast_tab_changed_prefix(self):
        self.check_actor_continuation("prefix")

    def test_actor_fast_tab_new_session_same_scene(self):
        self.check_actor_continuation("session")

    def test_actor_fast_tab_right_context(self):
        self.check_actor_continuation("right")

    def test_actor_fast_tab_revocation(self):
        self.check_actor_continuation("revoke")

    def test_actor_fast_tab_follow_off(self):
        self.check_actor_continuation("follow")

    def test_post_commit_only_sends_the_final_tail(self):
        h = self.host
        self.model.release.clear()
        self.addCleanup(self.model.release.set)
        drained = Event()
        poll = h.engine.poll_order

        def consume():
            order = poll()
            if order:
                drained.set()
            return order

        with patch.object(h.engine, "poll_order", side_effect=consume):
            h.events.put((1, "0101", f"{h.policy.version}|QQ.exe", "~2", "意仪"))
            self.assertTrue(self.model.started.wait(2))
            self.assertTrue(drained.wait(2))
            self.model.release.set()
            seq, stage, words, parts = self.sent.get(timeout=2)
            self.assertEqual((seq, stage, words), ("0101", "F", ["意仪"]))
            self.assertEqual("".join(parts), "意仪回答问题")

    def test_post_commit_tail_after_revocation(self):
        other = self.other_window()
        key = ("试用", "yiyi", "意仪")
        other.learn(*key)
        self.model.release.clear()
        self.addCleanup(self.model.release.set)
        h = self.host
        h.events.put((1, "0101", f"{h.policy.version}|QQ.exe", "~2", "意仪"))
        self.assertTrue(self.model.started.wait(2))
        other.forget(key)
        self.model.release.set()
        self.assertEqual(self.sent.get(timeout=2), ("0101", "F", [], ()))

    def test_pending_expression_pause(self):
        import expression
        import voice

        other = self.other_window()
        expression.save(other.db, "试用", voice.preset("轻快同伴"))
        self.check_invalidation(lambda: expression.toggle(other.db, "试用", False))

    def test_pending_contact_expression_erase(self):
        import expression
        import voice

        other = self.other_window()
        scope = Directory(other).add("试用", "合成对象")
        self.host.route = Route("试用", scope)
        expression.save(other.db, scope, voice.preset("轻快同伴"))
        self.check_invalidation(lambda: expression.erase(other.db, scope))

    def test_pending_expression_restore(self):
        import expression
        import voice

        other = self.other_window()
        expression.save(other.db, "试用", voice.preset("轻快同伴"))
        voice.apply(other.db, "试用", voice.preset("好奇搭档"), 70)
        version = voice.versions(other.db, "试用")[0][0]
        self.check_invalidation(lambda: voice.restore(other.db, "试用", version))

    def test_pending_shared_habit_source_deleted(self):
        from habits import remember

        other = self.other_window()
        space = Directory(other).add("来源", "测试对象")
        for _ in range(3):
            remember(other, space, "yiyi", "异议")
        self.host.share_habits = True
        self.check_invalidation(lambda: Directory(other).remove("来源", space))

    def test_pending_habits_disabled(self):
        self.host.share_habits = True
        self.check_invalidation(lambda: setattr(self.host, "share_habits", False))

    def test_pending_role_terms_cleared(self):
        from extract import Document
        from layers import clear

        other = self.other_window()
        self.host.route = Route("试用", role="角色甲")
        other.lib.apply(
            "试用",
            [
                Document(
                    "a" * 64,
                    "示例",
                    "b" * 64,
                    {},
                    [("yiyi", "熠熠", "角色甲", "口癖", 3)],
                )
            ],
        )
        self.check_invalidation(lambda: clear(other.db, self.host.route, "style"))

    def test_pending_shared_word_removal(self):
        other = self.other_window()
        key = ("来源", "yiyi", "意仪")
        other.learn(*key)
        other.lib.share(*key)
        self.check_invalidation(lambda: other.lib.share(*key))

    def test_unrelated_forget_preserves_prediction(self):
        other = self.other_window()
        key = ("其他", "yiyi", "意仪")
        other.learn(*key)
        poll = self.host.engine.poll

        def forget():
            result = poll()
            if result:
                local = Memory(self.host.path)
                try:
                    local.forget(key)
                finally:
                    local.close()
            return result

        with patch.object(self.host.engine, "poll", side_effect=forget):
            self.assertTrue(self.ask(1, "")[3])

    def test_late_tail_after_manual_change(self):
        self.check_invalidation(lambda: setattr(self.host, "route", Route("新项目")))

    @staticmethod
    def round_trip(h):
        previous = h.route
        h.route = Route("另一个项目")
        h.route = previous

    def test_manual_round_trip_drops_pending_tail(self):
        self.check_invalidation(lambda: self.round_trip(self.host))
        self.assertTrue(self.ask(2, "")[3])

    def test_manual_round_trip_during_selection(self):
        self.check_interrupted_selection(self.round_trip)
        self.check_fresh_selection(samples=1, habits=1)

    def test_manual_round_trip_discards_history_and_receipts(self):
        h = self.host
        h.policy.update(False, [], True)
        self.ask(1, "")
        self.round_trip(h)
        with (
            patch.object(h, "record_activity") as stats,
            patch.object(h, "record_selection") as selected,
            patch.object(h, "build_query", wraps=h.build_query) as query,
        ):
            for code in ("#O", "!F0"):
                h.events.put((1, "0101", f"{h.policy.version}|QQ.exe", code, ""))
            self.ask(2, "旧内容")
            stats.assert_not_called()
            selected.assert_not_called()
            self.assertEqual(query.call_args.args[4], "")
            h.route = Route(h.route.project)  # UI sync without a real switch
            self.ask(3, "旧内容新")
            self.assertEqual(query.call_args.args[4], "新")

    def test_manual_round_trip_does_not_cancel_automatic_chat(self):
        self.scene("甲")
        self.ask(1, "")
        self.round_trip(self.host)
        with patch.object(self.host, "build_query", wraps=self.host.build_query) as q:
            self.ask(2, "当前会话")
            self.assertEqual(q.call_args.args[4], "当前会话")

    def test_manual_round_trip_while_clear_waits_for_write_lock(self):
        from adapt import Store
        from learning import management_stamp

        h = self.host
        target = h.route.target
        with closing(Memory(h.path)) as mem:
            store = Store(mem.db)
            self.assertTrue(
                store.record(target, "yiyi", "", ["意义", "异议"], {}, {}, "意义")
            )
            stamp = management_stamp(mem.db, target)
            with mem.db:
                mem.db.execute("BEGIN IMMEDIATE")
                result = h.request_management("clear", target, stamp)
                self.round_trip(h)
            self.assertEqual(result.result(3), "changed")
            self.assertEqual(store.info(target)[0], 1)
            self.assertEqual(
                h.request_management("clear", target, stamp).result(3), "done"
            )
            self.assertEqual(store.info(target)[0], 0)

    def test_late_tail_when_unrecognized(self):
        self.scene("甲")
        self.check_invalidation(lambda: setattr(self.host.observer, "sample", None))

    def test_sensitive_input_uses_dictionary_only(self):
        h = self.host
        h.set_context(True)
        h.policy.update(False, [], True)
        self.scene("甲")
        with (
            patch("broker.choose", wraps=choose) as choose_route,
            patch.object(h, "build_query", wraps=h.build_query) as query,
        ):
            for i, history in enumerate(
                (
                    "正常\n请输入验证码：\n",
                    "正常\n请输入\n银行卡号",
                    "正常\n身份\n证号码",
                    "正常\nAPI_KEY = \n",
                    "正常\n13812345678\n",
                    "我的口令\n普通\n",
                )
            ):
                _, _, words, parts = self.ask(i, history)
                self.assertTrue(words)
                self.assertFalse(parts)
                self.assertNotIn(1, h.activity.sessions)
                self.assertNotIn(1, h.learning.requests)
            choose_route.assert_not_called()
            query.assert_not_called()
            self.assertFalse(self.model.started.is_set())

    def test_context_round_trip_rejects_delayed_packet(self):
        h = self.host
        h.set_context(True)
        old = h.policy.version
        h.set_context(False)
        h.set_context(True)
        with patch.object(h, "build_query", wraps=h.build_query) as query:
            h.events.put((1, "0101", f"{old}|QQ.exe", "yiyi", "旧\n旧上下文\n"))
            seq, stage, words, parts = self.sent.get(timeout=2)
            self.assertEqual((seq, stage, parts), ("0101", "F", ()))
            self.assertTrue(words)
            query.assert_not_called()
            self.ask(2, "新\n新上下文\n")
            self.assertEqual(query.call_args.args[4], "新上下文")

    def test_context_revocation_drops_old_receipts(self):
        h = self.host
        h.policy.update(False, ["other.exe"], True)
        h.set_context(True)
        self.ask(1, "旧\n旧上下文\n")
        old = h.policy.version
        h.set_context(False)
        with patch.object(h, "record_activity") as stats:
            h.events.put((1, "0101", f"{old}|QQ.exe", "#O", ""))
            self.ask(2, "新")
            stats.assert_not_called()
            self.assertTrue(h.policy.blocked("OTHER.exe"))
            self.assertIn(1, h.activity.sessions)

    def test_restricted_marker_precedes_context_and_routing(self):
        h = self.host
        h.policy.update(False, [], True)
        with patch("broker.choose", wraps=choose) as resolve:
            for i, enabled in enumerate((False, True)):
                h.set_context(enabled)
                _, _, words, parts = self.ask(i, "原先输入\n!")
                self.assertTrue(words)
                self.assertFalse(parts)
                self.assertNotIn(1, h.activity.sessions)
            resolve.assert_not_called()
        self.assertFalse(self.model.started.is_set())

    def test_provisional_list_rechecks_visit_before_display(self):
        h = self.host
        original = h.provisional_order

        def change(*args):
            rows = original(*args)
            self.round_trip(h)
            return rows

        with patch.object(h, "provisional_order", change):
            self.request("0101")
            self.assertEqual(self.sent.get(timeout=2), ("0101", "F", [], ()))
        self.assertFalse(self.model.started.is_set())

    def test_sensitive_follow_up_and_history_boundary(self):
        h = self.host
        h.set_context(True)
        self.ask(1, "之前")
        h.events.put(
            (1, "0102", f"{h.policy.version}|QQ.exe", "~2", "之前姓名\n密码：姓名\n")
        )
        self.assertEqual(self.sent.get(timeout=2), ("0102", "F", [], ()))
        with patch.object(h, "build_query", wraps=h.build_query) as query:
            self.ask(3, "之前姓名")
            self.assertEqual(query.call_args.args[4], "")
            self.ask(4, "之前姓名新的\n版本 2.1 在 12 月\n")
            self.assertEqual(query.call_args.args[4], "版本 2.1 在 12 月")

    def test_valid_cursor_text_when_history_is_stale(self):
        self.host.set_context(True)
        calls = []
        score = self.model.score

        def observe(before, words):
            calls.append(before)
            return score(before, words)

        self.model.score = observe
        self.scene("甲")
        self.ask(1, "")
        self.scene("乙")
        self.ask(2, "旧内容\n新窗口文字\n")
        self.assertEqual(calls[-1], "新窗口文字")
        self.ask(3, "旧内容新词")
        self.assertEqual(calls[-1], "新词")
        self.ask(4, "")
        self.ask(5, "重置")
        self.assertEqual(calls[-1], "重置")

    def check_invalidation(self, change, app="QQ.exe"):
        self.model.release.clear()
        self.addCleanup(self.model.release.set)
        h = self.host
        h.events.put((1, "0101", f"{h.policy.version}|{app}", "yiyi", ""))
        self.assertTrue(self.model.started.wait(2))
        change()
        self.model.release.set()
        while True:
            _, stage, words, parts = self.sent.get(timeout=2)
            if stage == "F":
                break
        self.assertFalse(parts)
        self.assertFalse(words)
        self.assertNotIn(1, h.activity.sessions)

    def test_management_rechecks_target_and_revision(self):
        from adapt import Store
        from learning import management_stamp

        h = self.host
        target = h.route.target
        with closing(Memory(h.path)) as mem:
            store = Store(mem.db)
            initial = management_stamp(mem.db, target)
            self.assertEqual(
                h.request_management("rollback", target, initial).result(3), "empty"
            )
            self.assertTrue(
                store.record(target, "yiyi", "", ["意义", "异议"], {}, {}, "意义")
            )
            new = management_stamp(mem.db, target)
            self.assertEqual(
                h.request_management("clear", target, initial).result(3), "changed"
            )
            h.route = Route("另一个项目")
            self.assertEqual(
                h.request_management("clear", target, new).result(3), "changed"
            )
            self.assertEqual(store.info(target)[0], 1)
            h.route = Route(target)
            job = store.snapshot(target)
            self.assertTrue(store.publish(job, {"a": 1}, {"promote": True}))
            self.assertEqual(
                h.request_management("rollback", target, new).result(3), "changed"
            )
            self.assertTrue(store.info(target)[2])
            latest = management_stamp(mem.db, target)
            self.assertEqual(
                h.request_management("rollback", target, latest).result(3), "done"
            )
            self.assertFalse(store.info(target)[2])

    def test_switch_after_management_write_before_commit(self):
        from adapt import AUTO
        from learning import management_stamp

        h = self.host
        target = h.route.target
        with closing(Memory(h.path)) as mem:
            mem.learn(target, "yiyi", "异议", AUTO)
            stamp = management_stamp(mem.db, target)
            original = h.learning.command

            def switch(*args):
                changed = original(*args)
                self.round_trip(h)
                return changed

            with patch.object(h.learning, "command", switch):
                result = h.request_management("clear", target, stamp).result(3)
            self.assertEqual(result, "changed")
            self.assertEqual(management_stamp(mem.db, target), stamp)
            self.assertTrue(mem.items(target))
            self.assertEqual(
                h.request_management("clear", target, stamp).result(3), "done"
            )

    def test_management_failure_and_retry(self):
        import sqlite3

        from adapt import AUTO
        from learning import management_stamp

        h = self.host
        target = h.route.target
        with closing(Memory(h.path)) as mem:
            mem.learn(target, "yiyi", "异议", AUTO)
            stamp = management_stamp(mem.db, target)
            original = h.learning.command

            def fail(*args):
                original(*args)
                raise sqlite3.OperationalError("synthetic failure")

            with patch.object(h.learning, "command", fail):
                self.assertEqual(
                    h.request_management("clear", target, stamp).result(3), "failed"
                )
            self.assertTrue(mem.items(target))
            self.assertEqual(
                h.request_management("clear", target, stamp).result(3), "done"
            )
            self.assertFalse(mem.items(target))

    def test_policy_round_trip_during_selection(self):
        def change(h):
            h.policy.update(True, [], True)
            h.policy.update(False, [], True)

        self.check_interrupted_selection(change)

    def test_disable_training_during_selection(self):
        self.check_interrupted_selection(lambda h: h.configure_learning(False, True))
        self.check_fresh_selection(samples=0, habits=1)

    def test_disable_names_during_selection(self):
        self.check_interrupted_selection(lambda h: h.configure_learning(True, False))
        self.check_fresh_selection(samples=1, habits=0)

    def test_learning_toggle_round_trip_during_selection(self):
        def change(h):
            h.configure_learning(False, False)
            h.configure_learning(True, True)

        self.check_interrupted_selection(change)
        self.check_fresh_selection(samples=1, habits=1)

    def check_fresh_selection(self, samples, habits):
        h = self.host
        h.events.put((1, "0103", f"{h.policy.version}|QQ.exe", "!F0", ""))
        self.ask(4, "")
        self.assertEqual(h.learning.receipts, 1)
        with closing(Memory(h.path)) as check:
            for table, count in (("choices", samples), ("echo_habits", habits)):
                self.assertEqual(
                    check.db.execute("SELECT count(*) FROM " + table).fetchone(),
                    (count,),
                    table,
                )

    def test_exclusion_during_selection(self):
        self.check_interrupted_selection(
            lambda h: h.policy.update(False, ["qq.exe"], True)
        )

    def test_project_change_during_selection(self):
        self.check_interrupted_selection(lambda h: setattr(h, "route", Route("新项目")))

    def test_switch_after_learning_write_before_commit(self):
        self.check_interrupted_selection(self.round_trip, after_write=True)
        self.check_fresh_selection(samples=1, habits=1)

    def test_disable_learning_after_write_before_commit(self):
        self.check_interrupted_selection(
            lambda h: h.configure_learning(False, False), after_write=True
        )

    def check_interrupted_selection(self, change, after_write=False):
        h = self.host
        h.configure_learning(True, True)
        h.share_habits = True
        self.ask(1, "")
        self.ask(2, "")
        learn = h.learning
        self.assertIn(1, learn.requests)
        revision = h.policy.version
        waiting, release = Event(), Event()
        method = "_accept" if after_write else "refresh_scope"
        original = getattr(learn, method)

        def delayed(*args):
            token = original(*args)
            if learn.memory.db.in_transaction:
                waiting.set()
                release.wait(3)
            return token

        with patch.object(learn, method, delayed):
            h.events.put((1, "0102", f"{revision}|QQ.exe", "!F0", ""))
            try:
                self.assertTrue(waiting.wait(2))
                change(h)
            finally:
                release.set()
            self.ask(3, "")
        self.assertEqual(learn.receipts, 0)
        with closing(Memory(h.path)) as check:
            for table in ("choices", "echo_habits", "events"):
                self.assertFalse(check.db.execute("SELECT 1 FROM " + table).fetchone())

    def test_old_receipts_after_privacy_round_trip(self):
        h = self.host
        h.configure_learning(True, True)
        self.ask(1, "")
        for n, (private, excluded) in enumerate(((True, []), (False, ["qq.exe"]))):
            h.policy.update(False, [], True)
            self.ask(10 + n, "")
            previous = h.policy.version
            h.policy.update(private, excluded, True)
            blocked = h.policy.version
            self.ask(20 + n, "")
            h.policy.update(False, [], True)
            self.ask(30 + n, "")
            for version, seq in ((previous, 10 + n), (blocked, 20 + n)):
                for code in ("#O", "#0,2,0", "!F0"):
                    h.events.put((1, f"010{seq}", f"{version}|QQ.exe", code, ""))
            for code in ("#0,2,0", "!F0"):
                h.events.put(
                    (1, f"010{30 + n}", f"{h.policy.version}|QQ.exe", code, "")
                )
            self.ask(40 + n, "")
            self.assertEqual(h.learning.receipts, n + 1)
            self.assertEqual(
                sum(row[0] for row in h.activity.pending.values()), 2 * (n + 1)
            )
            self.assertEqual(sum(row[3] for row in h.activity.pending.values()), 0)

    def test_first_key_after_policy_change(self):
        h = self.host
        h.policy.update(False, [], True)
        self.request("0101")
        stages = []
        while True:
            try:
                seq, stage, words, _ = self.sent.get(timeout=1)
            except Empty:
                self.fail(f"missing final frame, got {stages}, error={h.error}")
            self.assertEqual(seq, "0101")
            stages.append(stage)
            if stage == "F":
                break
        self.assertEqual(stages[0], "D")
        self.assertEqual(words[0], "一一")

    def test_ready_frames_wake_without_a_poll_timeout(self):
        # Force a blocked consumer until an actual message is sent. A stale
        # wake-up must still go through the normal version checks.
        h = self.host
        self.model.release.clear()
        self.addCleanup(self.model.release.set)
        get = h.events.get
        expired = Event()

        def wait_for_signal(block=True, timeout=None):
            if timeout != 0.006:
                return get(block, timeout)
            try:
                return get(timeout=3)
            except Empty:
                expired.set()
                raise

        with patch.object(h.events, "get", side_effect=wait_for_signal):
            self.request("0101")
            self.assertEqual(self.sent.get(timeout=2)[1], "D")
            self.assertTrue(self.model.started.wait(2))
            self.assertEqual(self.sent.get(timeout=2)[1], "R")
            self.model.release.set()
            seq, stage, words, _ = self.sent.get(timeout=2)
            self.assertEqual((seq, stage, words[0]), ("0101", "F", "一一"))
            self.assertFalse(expired.is_set())

    def test_worker_exception_finishes_frame(self):
        def fail(*args):
            raise ArithmeticError("synthetic failure")

        self.model.score = fail
        self.request("0101")
        _, stage, first, _ = self.sent.get(timeout=2)
        self.assertEqual(stage, "D")
        seq, stage, words, parts = self.sent.get(timeout=2)
        self.assertEqual((seq, stage), ("0101", "F"))
        self.assertEqual(words, first)
        self.assertFalse(parts)
        self.assertFalse(self.host.error)

    def test_interleaved_clients_drop_old_project_fallback(self):
        h = self.host
        self.model.release.clear()
        self.addCleanup(self.model.release.set)
        self.request("0101")
        self.assertTrue(self.model.started.wait(3))
        self.assertEqual(self.sent.get(timeout=1)[1], "D")
        self.assertEqual(self.sent.get(timeout=1)[1], "R")
        h.binding_changed("test.exe")
        h.events.put((2, "0102", f"{h.policy.version}|other.exe", "wojt", ""))
        self.assertEqual(self.sent.get(timeout=2), ("0101", "F", [], ()))
        self.model.release.set()

    def test_interleaved_clients_finish_previous_frame(self):
        h = self.host
        self.model.release.clear()
        self.addCleanup(self.model.release.set)
        self.request("0101")
        self.assertTrue(self.model.started.wait(3))
        seq, stage, _, _ = self.sent.get(timeout=1)
        self.assertEqual((seq, stage), ("0101", "D"))
        seq, stage, ranked, _ = self.sent.get(timeout=1)
        self.assertEqual((seq, stage), ("0101", "R"))
        # Serials are scoped to the connection and may coincide.
        h.events.put((2, "0101", f"{h.policy.version}|other.exe", "wojt", ""))
        seq, stage, words, parts = self.sent.get(timeout=1)
        self.assertEqual((seq, stage), ("0101", "F"))
        self.assertEqual(words, ranked)
        self.assertFalse(parts)
        self.assertEqual([self.targets.get_nowait() for _ in range(3)], [1, 1, 1])
        self.model.release.set()
        while True:
            seq, stage, words, _ = self.sent.get(timeout=2)
            self.assertEqual(self.targets.get_nowait(), 2)
            self.assertEqual(seq, "0101")
            if stage == "F":
                break

    def test_reload_between_disabled_residency_checks(self):
        h = self.host
        checked = Event()
        update = Residency.update

        def only_disabled(control, engine, mode, enabled, now):
            # Force both switches to happen between enabled maintenance ticks.
            if not enabled:
                update(control, engine, mode, enabled, now)
                checked.set()

        with patch.object(Residency, "update", only_disabled):
            h.ai = False
            self.assertTrue(checked.wait(4))
            h.ai = True
            self.ask(1, "前文")
            self.assertIsNotNone(h.engine.model)
            checked.clear()
            h.policy.update(True, [], False)
            self.assertTrue(checked.wait(4))
            h.engine.pool.submit(lambda: None).result(2)
            self.assertIsNone(h.engine.model)

    def revoke_during_poll(self, final):
        # Change policy *inside* the read, after the initial version check
        # but before publication. No sleep or scheduler timing assumptions.
        h = self.host
        method = "poll" if final else "poll_order"
        original = getattr(h.engine, method)
        updated = Event()
        if not final:
            self.model.release.clear()
            self.addCleanup(self.model.release.set)

        def read():
            item = original()
            if item and not updated.is_set():
                h.policy.update(True, [], True)
                updated.set()
            return item

        with patch.object(h.engine, method, side_effect=read):
            self.request("0101")
            self.assertTrue(updated.wait(3))
            self.request("0102")
            while True:
                frame = self.sent.get(timeout=2)
                if frame[0] == "0102":
                    break
                self.assertNotEqual(frame[1], "F", frame)
                if not final:
                    self.assertEqual(frame[1], "D", frame)
            self.assertEqual(frame[1], "F")
            self.assertTrue(frame[2])
            self.assertFalse(frame[3])
            self.model.release.set()
            h.engine.pool.submit(lambda: None).result(3)
            self.assertFalse(h.engine.cache.rows or h.activity.sessions)

    def test_policy_switch_while_reading_ranked_order(self):
        self.revoke_during_poll(False)

    def test_policy_switch_while_reading_final_continuation(self):
        self.revoke_during_poll(True)

    def test_private_cancels_old_prediction(self):
        h = self.host
        self.model.release.clear()
        self.addCleanup(self.model.release.set)
        self.request("0101")
        self.assertTrue(self.model.started.wait(3))
        h.policy.update(True, [], True)
        self.request("0102")
        while True:
            seq, stage, words, parts = self.sent.get(timeout=2)
            if seq == "0102":
                break
            self.assertNotEqual(stage, "F")
        self.assertEqual(stage, "F")
        self.assertTrue(words)
        self.assertFalse(parts)
        self.model.release.set()
        h.engine.pending.result(timeout=2)
        self.assertFalse(h.engine.cache.rows)
        self.assertFalse(h.activity.sessions)
