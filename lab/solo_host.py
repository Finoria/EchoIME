"""Independent backend shared by the optional trial and isolated TSF tests."""

import ctypes
import os
import sqlite3
import sys
from concurrent.futures import Future
from contextlib import contextmanager
from dataclasses import dataclass, replace
from time import monotonic

from lab.build_solo import DATA, DB

if __name__ == "__main__":
    # solo_terms indirectly imports cassotis, which resolves BASE at import time.
    os.environ["ProgramW6432"] = str(DATA / "empty-program-files")

from activity import executable
from broker import Host, ReadyQueue
from cassotis import BASE, Dictionary
from lab import solo_saved
from lab.solo import Solo
from lab.solo_adapt import FieldName, ModelParts, SessionPace, TrialLearning
from lab.solo_terms import name_field, resolve
from lab.solo_typo import prepare
from library import ImportState, StaleImport
from predict import Predictor, Superseded
from recall import matches
from spaces import Directory, Route, join_write


class SoloPredictor(Predictor):
    model_status = "水杉 8M · 独立试验"

    def __init__(self, technical=lambda: False):
        super().__init__(Solo)
        self.technical = technical

    def submit_query(
        self, key, ctx, q, *, after="", mode="均衡", capture=None, profile=None
    ):
        # Broker owns the project database. Only pass a detached query to
        # the worker, never share SQLite connections or the scratch UI's memory.
        snapshot = replace(
            q, words=list(q.words), weights=dict(q.weights), tails={}, canonical={}
        )
        self.submit(
            ctx,
            q.words,
            q.weights,
            mode,
            q.tails,
            capture,
            after=after,
            profile=profile,
            query_info=(key, snapshot),
        )

    def rank_query(self, before, after, query_info, capture):
        key, q = query_info
        self.model.technical = self.technical()
        self.model.interrupted = self.interrupt.is_set
        try:
            order, scores = self.model.rank_candidates(key, before, after, q=q)
        finally:
            self.model.interrupted = lambda: False
        if capture is not None:
            capture.update({w: scores[w] for w in q.words if w in scores})
        visible = order[:18]
        if key in self.model.homophones and q.label == key:
            readings = self.model.lex.decoder.readings
            for ch in order[18:]:
                if len(ch) == 1 and key in readings.get(ch, ()):
                    visible.append(ch)
                    if len(visible) >= TrialLearning.shown_limit:
                        break
        return visible

    def continue_word(self, before, word, mode, interrupt, due):
        from time import monotonic

        if interrupt.wait(max(0, due - monotonic()) if len(word) < 3 else 0):
            raise Superseded
        return ModelParts(
            self.model.complete(before, word, interrupt.is_set, mode=mode)
        )

    def purge(self):
        super().purge()

        def clear():
            if self.model is not None:
                self.model.prefix = None
                self.model.lex.clear_input_cache()
                self.model.expansion.extra.cache_clear()
                self.model.more.cache_clear()

        return self.pool.submit(clear)


class BasicDictionary(Dictionary):
    # No user state, prefix text, model calls or cached personalization.
    temporal = frozenset(
        [
            "今天",
            "昨天",
            "明天",
            "前天",
            "后天",
            "现在",
            "最近",
            "刚才",
            "以前",
            "之前",
            "已经",
            "正在",
            "马上",
            "每天",
            "今晚",
            "明早",
        ]
    )

    @classmethod
    def prefer_time(cls, words, allowed):
        if (
            words
            and len(words[0]) == 3
            and words[0][0] in "我你他她"
            and words[0][1:] not in cls.temporal
        ):
            for i, w in enumerate(words[1:8], 1):
                if w[0] == words[0][0] and w[1:] in allowed:
                    words.insert(0, words.pop(i))
                    break

    def basic(self, key):
        label, words = super().basic(key)
        self.prefer_time(words, self.temporal)
        return label, words


@dataclass(frozen=True)
class TrialRoute(Route):
    allowed: str = ""
    person: str = ""

    def resolve(self, library, app):
        actual = super().resolve(library, app)
        if (
            not self.space
            or not self.allowed
            or app.lower() != self.allowed
            or actual.target != self.space
        ):
            return Route(actual.project)
        return Route(self.project, self.space)


@dataclass(frozen=True)
class DocumentView:
    state: ImportState
    rows: tuple
    saved: bool

    @classmethod
    def read(cls, mem, project):
        # Publish the list and the version used for confirmation together.
        with join_write(mem.db):
            if not mem.db.in_transaction:
                mem.db.execute("BEGIN")
            return cls(
                mem.lib.import_state(project),
                tuple(mem.lib.list(project)),
                solo_saved.exists(mem.db, project),
            )


@dataclass(frozen=True)
class PanelState:
    route: Route
    revision: int
    people: tuple
    saved: bool
    documents: int
    bindings: int


class SoloHost(Host):
    panel_state = None
    reset_edits = frozenset(
        {"forget", "clear", "import", "remove_doc", "reset_learning"}
    )
    candidate_limit = TrialLearning.shown_limit
    people = ()
    bindings = ()
    document_view = None
    saved_model = False
    last_scope = None
    technical = False
    trial_names = None
    trial_train = False
    adaptive = False
    expressions = False
    pause_fields = 0
    seen_fields = 0
    pause_expressions = 0
    seen_expressions = 0
    pace_status = "均衡"
    pause_training = 0
    pause_feedback = 0
    seen_training = 0
    seen_feedback = 0

    # Limit the temporary list to unambiguous time expressions. In
    # particular, "马上" must not displace "我们是" or "他们是".
    provisional_times = frozenset(("今天", "昨天", "每天", "现在", "之前"))

    def provisional_order(self, raw, before, after, words, weights):
        order = super().provisional_order(raw, before, after, words, weights)
        if (
            self.ai
            and not before
            and not after
            and not weights
            and len(raw) == 4
            and raw[:2] in ("wo", "ni", "ta")
            and raw[2:] in ("jt", "zt", "mt", "xz", "zq")
        ):
            # Only move an existing dictionary choice. The model and learning
            # code retain the original query, including its position priors.
            BasicDictionary.prefer_time(order, self.provisional_times)
        return order

    def open_learning(self, memory):
        if self.trial_names is None:
            return super().open_learning(memory)
        self.activity = SessionPace()
        return TrialLearning(
            memory,
            strengths=getattr(self, "strengths", None),
            readings=getattr(self, "readings", None),
        )

    def begin_activity(self, h, seq, route, app):
        if self.trial_names is None:
            return super().begin_activity(h, seq, route, app)
        if self.adaptive or self.expressions:
            self.activity.begin_scope(h, seq, route.target, app)

    def wants_selection(self, h, seq):
        if (
            not self.expressions
            or self.policy.private
            or not isinstance(self.activity, SessionPace)
        ):
            return False
        item = self.activity.sessions.get(h)
        return item is not None and item.seq == seq

    def record_selection(self, h, seq, code, app):
        if self.wants_selection(h, seq):
            self.activity.selected(h, seq, code, app)

    def show(self, h, seq, stage, label, words, parts=()):
        if (
            stage == "F"
            and self.adaptive
            and self.trial_names is not None
            and isinstance(self.activity, SessionPace)
        ):
            shown = self.activity.segments(h, seq, parts)
            if len(shown) < len(parts):
                self.pace_status = "优先一段"
            parts = shown
        active = self.wants_selection(h, seq)
        if active and stage == "F":
            parts = self.activity.personalize(h, seq, parts)
        sent = super().show(h, seq, stage, label, words, parts)
        if active and sent:
            self.activity.candidate(h, seq, stage, words)
        return sent

    def record_activity(self, h, seq, code, app):
        if self.trial_names is None:
            return super().record_activity(h, seq, code, app)
        if self.expressions and not self.policy.private:
            self.activity.chosen(h, seq, code, app)
        if self.adaptive:
            self.activity.record_scope(h, seq, code, app)

    def pace(self, scope, fb, defer=False):
        if self.trial_names is None:
            return super().pace(scope, fb, defer)
        if not self.adaptive:
            return "均衡"
        pace = self.activity.pace(scope, defer)
        self.pace_status = (
            "选词后提示"
            if getattr(pace, "defer", False)
            else getattr(pace, "mode", pace)
        )
        return pace

    def shutdown(self):
        super().shutdown()
        if isinstance(self.activity, SessionPace):
            self.activity.discard()

    def apply_policy(self, learn):
        self.last_scope = None
        if self.trial_names is None:
            return super().apply_policy(learn)
        # A scope change invalidates the visible strategy immediately. Retain
        # each scope's feedback until consent is revoked or that scope is reset.
        self.pace_status = "均衡"
        if learn:
            enabled = not self.policy.private
            self.activity.reset_sessions()
            if not enabled or self.pause_fields != self.seen_fields:
                self.seen_fields = self.pause_fields
                learn.field_names.clear()
            if self.seen_training != self.pause_training:
                learn.discard()
                self.seen_training = self.pause_training
            if (
                not enabled
                or not self.adaptive
                or self.seen_feedback != self.pause_feedback
            ):
                self.seen_feedback = self.pause_feedback
                self.activity.history.clear()
            if (
                not enabled
                or not self.expressions
                or self.seen_expressions != self.pause_expressions
            ):
                self.seen_expressions = self.pause_expressions
                self.activity.clear_expressions()
            learn.configure(enabled and self.trial_train, enabled and self.trial_names)

    def request(self, op, project, *args, expected=None, panel=False):
        future = Future()
        if self.stop.is_set() or self.learn_error:
            future.set_exception(RuntimeError("试用词库服务不可用"))
            return future
        revision, route = expected or (self.policy.version, self.route)
        action = "trial_panel" if panel else "trial_terms"
        self.commands.put((action, (op, project, args, revision, route), future))
        self.events.put(None)
        return future

    def handle_command(self, learn, action, arg, extra):
        if action not in ("trial_terms", "trial_panel"):
            return super().handle_command(learn, action, arg, extra)
        if not extra.set_running_or_notify_cancel():
            return
        try:
            result = self.edit_terms(learn, *arg)
        except (sqlite3.Error, ValueError, RuntimeError) as exc:
            extra.set_exception(exc)
        else:
            extra.set_result(
                (self.panel_state, result) if action == "trial_panel" else result
            )

    def check_scope(self, route, revision):
        if (
            self.policy.private
            or revision != self.policy.version
            or self.route != route
        ):
            raise ValueError("隐私设置或当前范围已变化，请重新确认。")

    @contextmanager
    def trial_edit(self, db, route, revision):
        with db:
            db.execute("BEGIN IMMEDIATE")
            yield db
            self.check_scope(route, revision)

    def edit_contact(self, book, op, route, args, revision):
        # Keep the contact, its app restriction, words and saved model in
        # one commit. In-memory routing and feedback change only afterwards.
        project = route.project
        with self.trial_edit(book.db, route, revision) as db:
            if op == "new_person":
                person, app = args
                app = executable(app)
                if self.policy.blocked(app):
                    raise ValueError("该软件已排除")
                target = book.mem.lib.resolve(app=app)
                if target and target != [project]:
                    raise ValueError("此程序已绑定其他项目，请先在原项目解绑。")
                space = book.add(project, person)
                book.save("trial_app:" + space, app)
                updated = TrialRoute(project, space, allowed=app, person=person.strip())
            else:
                if not route.space or args != (route.space,):
                    raise ValueError("请重新选择对象")
                if not book.remove(project, route.space):
                    raise ValueError("对象已变化，请刷新。")
                db.execute(
                    "DELETE FROM echo_settings WHERE key=?",
                    ("trial_app:" + route.space,),
                )
                solo_saved.forget(db, route.space)
                updated = Route(project)
        return updated

    @property
    def documents(self):
        return self.document_view.rows if self.document_view else ()

    def edit_vocabulary(self, learn, op, scope, args):
        mem = learn.memory
        if op in ("import", "remove_doc") and len(args) > 1:
            current = DocumentView.read(mem, scope)
            if args[1] != current:
                self.document_view = current
                self.saved_model = current.saved
                raise StaleImport(
                    "文档、所选词或模型保存状态已变化，请重新打开文档学习并确认。"
                )
        if op == "import":
            doc = args[0]
            if not doc.terms or any(
                role or kind == "口癖" for _, _, role, kind, _ in doc.terms
            ):
                raise ValueError("只可导入已预览的项目通用词")
            mem.lib.apply(scope, [doc])
        elif op == "remove_doc":
            if not mem.db.execute(
                "SELECT 1 FROM docs WHERE project=? AND id=?", (scope, args[0])
            ).fetchone():
                raise ValueError("文档已移除，请刷新。")
            mem.lib.remove(scope, args[0])
        elif op == "add":
            word, raw = args
            sounds = resolve(self.readings, word, raw, full=True)
            if not sounds:
                raise ValueError("请填写 1–8 个汉字及对应全拼，多音字可用空格分隔。")
            py = "".join(sounds)
            mem.learn(scope, py, word, "试用手动")
            mem.adjust((scope, py, word), pin=True)
        elif op in ("pin", "forget"):
            key = args[0]
            if key[0] != scope or not any(v.key == key for v in mem.items(scope)):
                raise ValueError("该词条已过期或不属于当前项目。")
            if op == "pin":
                mem.adjust(key, pin=args[1])
            else:
                mem.forget(key)
        elif op == "clear":
            mem.revoke(project=scope)
        elif op == "reset_learning" and not isinstance(learn, TrialLearning):
            raise ValueError("仅供独立试用")
        if op in self.reset_edits and isinstance(learn, TrialLearning):
            solo_saved.forget(mem.db, scope)

    def edit_terms(self, learn, op, project, args, revision, requested_route):
        if self.policy.private or revision != self.policy.version:
            raise ValueError("隐私或输入设置已变化，请重新打开词库。")
        if self.route.project != project or self.route != requested_route:
            raise ValueError("当前项目已变化，请刷新。")
        mem = learn.memory
        book = Directory(mem)
        route = self.route
        scope = route.target

        def check_training():
            self.check_scope(route, revision)
            if (
                not self.trial_train
                or not learn.enabled
                or self.pause_training != self.seen_training
            ):
                raise ValueError("训练授权已变化，请重新确认。")

        if op in ("model_info", "rollback_model"):
            if not isinstance(learn, TrialLearning):
                raise ValueError("仅供独立试用")
            if op == "rollback_model":
                if not self.trial_train or len(args) != 2 or args[0] != route:
                    raise ValueError("训练设置或范围已变化，请重新打开面板。")
                check_training()
                with self.trial_edit(learn.store.db, route, revision):
                    learn.rollback_model(scope, args[1])
                    check_training()
                self.apply_policy(learn)
            return learn.model_info(scope)
        if route.space and op in ("bind", "unbind", "import", "remove_doc"):
            raise ValueError("请先切回项目通用词库。")
        if op == "create":
            project = book.create(args[0])
            route = Route(project)
        elif op == "switch":
            if args[0] not in book.projects():
                raise ValueError("没有这个项目")
            project = args[0]
            route = Route(project)
        elif op in ("new_person", "remove_person"):
            route = self.edit_contact(book, op, route, args, revision)
        elif op == "person":
            if not args[0]:
                route = Route(project)
            else:
                space = book.people(project).get(args[0])
                app = book.config().get("trial_app:" + space) if space else None
                if not app or self.policy.blocked(app):
                    raise ValueError("对象不存在或指定软件已排除")
                route = TrialRoute(project, space, allowed=app, person=args[0])
        elif op in ("bind", "unbind"):
            name = executable(args[0])
            current = mem.lib.resolve(app=name)
            if op == "bind":
                if mem.db.execute(
                    """SELECT 1 FROM echo_people p JOIN echo_settings s
                    ON s.key='trial_app:'||p.space WHERE p.project<>? AND s.value=?""",
                    (project, name),
                ).fetchone():
                    raise ValueError("其他项目有对象使用这个程序，不能覆盖其项目路由。")
                if current and current != [project]:
                    raise ValueError("程序已绑定其他项目，请先在原项目解绑")
                if self.policy.blocked(name):
                    raise ValueError("该软件已排除")
                mem.lib.bind(name, project)
            elif current == [project]:
                mem.lib.bind(name, None)
            else:
                raise ValueError("当前项目没有此绑定")
        elif op in ("add", "pin") or op in self.reset_edits:
            with self.trial_edit(mem.db, route, revision):
                self.edit_vocabulary(learn, op, scope, args)
        elif op == "add_field":
            word, raw = args
            sounds = resolve(self.readings, word, raw, full=True)
            if not sounds or len(word) < 2:
                raise ValueError("姓名请填 2–8 个汉字和对应全拼。")
            item = FieldName(scope, "".join(sounds), word)
            if len(learn.field_names) >= 128 and item.key not in learn.field_names:
                raise ValueError("本次已记 128 个姓名，请先删除不再使用的姓名。")
            learn.field_names[item.key] = item
        elif op == "forget_field":
            key = args[0]
            if key[0] != scope or key not in learn.field_names:
                raise ValueError("姓名已移除或范围已变化。")
            del learn.field_names[key]
        elif op in ("save_model", "load_model"):
            if not isinstance(learn, TrialLearning) or not self.trial_train:
                raise ValueError("请先开启本次个人排序训练。")
            check_training()
            solo_saved.transfer(
                learn, scope, save=op == "save_model", check_training=check_training
            )
        elif op != "list":
            raise ValueError("不支持的操作")
        if (op == "remove_person" or op in self.reset_edits) and isinstance(
            learn, TrialLearning
        ):
            learn.discard(scope)
            self.activity.discard(scope)
        if op in ("clear", "remove_person"):
            learn.field_names = {
                k: v for k, v in learn.field_names.items() if k[0] != scope
            }
        if op != "list":
            self.route = route
            # Drop partial names, outstanding receipts and earlier feedback.
            self.apply_policy(learn)
        self.saved_model = solo_saved.exists(mem.db, route.target)
        config = book.config()
        self.people = tuple(
            (n, config.get("trial_app:" + s, ""))
            for n, s in book.people(project).items()
        )
        self.bindings = tuple(
            row[0]
            for row in mem.db.execute(
                "SELECT app FROM apps WHERE project=? ORDER BY app", (project,)
            )
        )
        self.document_view = DocumentView.read(mem, project)
        fields = [v for v in learn.field_names.values() if v.scope == route.target]
        result = project, book.projects(), fields + mem.items(route.target)
        # Only metadata lives on the host. A late Tk callback can tell if
        # another edit, including a reset of the same scope, superseded it.
        self.panel_state = PanelState(
            route,
            revision,
            self.people,
            self.saved_model,
            len(self.documents),
            len(self.bindings),
        )
        return result

    def build_query(self, lex, memory, project, raw, before, **kwargs):
        q = super().build_query(lex, memory, project, raw, before, **kwargs)
        # Show only which scope was used, never the app title or typed text.
        self.last_scope = (
            monotonic(),
            project,
            kwargs.get("space", ""),
            self.policy.version,
        )
        space = kwargs.get("space", "")
        layer = kwargs["layers"].contact if space else kwargs["layers"].knowledge
        if (
            self.context
            and not self.policy.private
            and layer
            and len(q.spelling) >= 2
            and isinstance(self.learning, TrialLearning)
            and name_field(before)
        ):
            names = [
                item
                for item in self.learning.field_names.values()
                if item.scope == (space or project)
                and item.py.startswith(q.spelling[0])
                and matches(item.word, item.py, raw, lex.decoder.readings)
            ]
            if names:
                names.sort(key=lambda x: x.py != q.spelling)
                words = list(dict.fromkeys(item.word for item in names))[:6]
                q.words = list(dict.fromkeys(words + q.words))[:24]
                for w in words:
                    q.weights[w] = 16.0
                    q.tails.pop(w, None)
                q.field_only = True
                return q
        if len(q.spelling) < 2 or not kwargs["layers"].knowledge:
            return prepare(lex, raw, q, before)
        # Limit alias lookup to explicitly imported project names. Verify
        # the full pronunciation so initials cannot invent a polyphone.
        rows = memory.db.execute(
            """SELECT py,word,max(n) FROM terms
            WHERE project=? AND role='' AND kind IN ('专名','人物') AND py GLOB ?
            AND length(py)>? AND length(word)<=?
            GROUP BY py,word ORDER BY max(n) DESC LIMIT 500""",
            (project, q.spelling[0] + "*", len(q.spelling), len(q.spelling)),
        )
        aliases = []
        for py, word, n in rows:
            if word not in q.weights and matches(word, py, raw, lex.decoder.readings):
                aliases.append(word)
                q.weights[word] = 3.6 + min(n, 4) * 0.25
                if not kwargs.get("space"):
                    q.canonical.setdefault(word, py)
                if len(aliases) >= 6:
                    break
        if aliases:
            q.words = list(dict.fromkeys(q.words[:3] + aliases + q.words[3:]))[:24]
        return prepare(lex, raw, q, before)

    def open_dictionary(self):
        lex = BasicDictionary(DB)
        self.strengths = lex.strengths
        self.readings = lex.decoder.readings
        return lex

    def open_predictor(self):
        engine = SoloPredictor(lambda: self.technical)
        engine.early = ReadyQueue(self.events)
        engine.out = ReadyQueue(self.events)
        return engine


if __name__ == "__main__":
    if sys.argv[1:] not in (["--private"], ["--exclude"], ["--context"], ["--tabs"]):
        raise SystemExit(
            "Choose --context, --private, --tabs or --exclude for temporary TSF tests"
        )
    from smoke_native import main

    assert BASE is None
    main(SoloHost, solo_tabs="--tabs" in sys.argv)
    assert not ctypes.windll.kernel32.GetModuleHandleW(
        "cassotis_pinyin_transformer_ort.dll"
    )
    print("Standalone smoke passed without Cassotis runtime")
