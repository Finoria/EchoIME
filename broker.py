"""Single-user Windows backend. No key hooks. Bounded TSF context is opt-in."""

import ctypes as c
import os
import re
import secrets
import sqlite3
import time
from concurrent.futures import Future
from ctypes import wintypes as w
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from queue import Empty, Queue
from threading import Event, Thread

import drama
from activity import Activity, Policy
from cassotis import Dictionary
from foreground import foreground
from layers import Layers
from learning import Learning, management_stamp, sensitive_input
from memory import Memory
from pipeline import feedback_for, pacing, query
from predict import DUAL_WARM, LOAD_MODES, fingerprint, make_engine, rank
from scenes import APPS, Active, Links, choose
from spaces import Directory, Route, prediction_epoch

k = c.WinDLL("kernel32", use_last_error=True)
adv = c.WinDLL("advapi32", use_last_error=True)
P = c.c_void_p


def api(lib, name, out, *args):
    f = getattr(lib, name)
    f.restype = out
    f.argtypes = args
    return f


create = api(
    k,
    "CreateNamedPipeW",
    w.HANDLE,
    w.LPCWSTR,
    w.DWORD,
    w.DWORD,
    w.DWORD,
    w.DWORD,
    w.DWORD,
    w.DWORD,
    P,
)
connect = api(k, "ConnectNamedPipe", w.BOOL, w.HANDLE, P)
close = api(k, "CloseHandle", w.BOOL, w.HANDLE)
peek = api(k, "PeekNamedPipe", w.BOOL, w.HANDLE, P, w.DWORD, P, P, P)
set_mode = api(k, "SetNamedPipeHandleState", w.BOOL, w.HANDLE, P, P, P)
read = api(k, "ReadFile", w.BOOL, w.HANDLE, P, w.DWORD, P, P)
write = api(k, "WriteFile", w.BOOL, w.HANDLE, P, w.DWORD, P, P)
free = api(k, "LocalFree", P, P)
security = api(
    adv,
    "ConvertStringSecurityDescriptorToSecurityDescriptorW",
    w.BOOL,
    w.LPCWSTR,
    w.DWORD,
    P,
    P,
)


class Security(c.Structure):
    _fields_ = [("size", w.DWORD), ("descriptor", P), ("inherit", w.BOOL)]


def endpoint():
    sid = w.DWORD()
    if not k.ProcessIdToSessionId(os.getpid(), c.byref(sid)):
        raise c.WinError(c.get_last_error())
    return Path(os.environ["LOCALAPPDATA"]) / "EchoIME" / f"host-{sid.value}.txt"


def clean(s):
    return "".join(ch for ch in s if ch.isprintable())[:96]


class Pipe:
    """Optional message transport. Only the broker worker writes or closes it."""

    def send(self, data):
        raise NotImplementedError

    def receive(self):
        raise NotImplementedError

    def close(self):
        raise NotImplementedError


def reply(h, seq, stage, label, words, parts=(), *, limit=18):
    def row(items):
        return "\t".join(clean(x) for x in items)

    msg = f"{seq}\n{stage}\n{clean(label)}\n{row(words[:limit])}\n{row(parts)}".encode(
        "utf-16-le"
    )
    if isinstance(h, Pipe):
        return h.send(msg)
    n = w.DWORD()
    return bool(write(h, msg, len(msg), c.byref(n), None))


IDLE_SECONDS = 120


class Residency:
    """Called from the broker thread. Never wait for native model work here."""

    def __init__(self):
        self.mode = None
        self.released = False
        self.since = 0

    def update(self, engine, mode, enabled, now):
        choice = mode if enabled else None
        if self.mode != choice:
            if choice == DUAL_WARM and hasattr(engine, "warmup_dual"):
                engine.warmup_dual()
            elif choice in ("启动预热", DUAL_WARM):
                engine.warmup()
        if not enabled and (self.mode is not None or not self.released):
            engine.suspend()
            self.released = True
        if choice != self.mode:
            self.since = now
        self.mode = choice
        idle = (
            choice == "空闲释放"
            and now - (engine.last_submit or self.since) >= IDLE_SECONDS
        )
        if not enabled:
            return
        if idle:
            if not self.released:
                engine.unload()
                self.released = True
        else:
            self.released = False


@dataclass(frozen=True)
class DisplayOverride:
    kind: str
    project: str = ""


class ReadyQueue(Queue):
    """Wake the broker after publication without passing the prediction twice."""

    def __init__(self, events):
        super().__init__()
        self.events = events

    def put(self, item, block=True, timeout=None):
        super().put(item, block, timeout)
        self.events.put(None)


def actor_key(profile, before):
    """One in-flight request only. Never retain the original text for reuse."""
    if isinstance(profile, drama.Cue):
        # Actor is immutable and the session owns it. Don't traverse its full
        # dialogue history for every keystroke.
        return (
            profile.stop,
            id(profile.actor),
            fingerprint(profile.scene, profile.prefix, before),
        )
    return None


@dataclass
class PendingFrame:
    client: object
    seq: str
    label: str
    guard: tuple
    actor: tuple | None = None
    ranked_first: str = ""
    committed: str = ""

    def matches_choice(self, client, previous, guard, actor, word):
        return (
            self.actor is not None
            and self.actor == actor
            and not self.actor[0].is_set()
            and self.client == client
            and previous is not None
            and previous[1] == self.seq
            and self.guard == guard
            and self.ranked_first == word
            and not self.committed
        )


class Host:
    transport = None
    candidate_limit = 18

    def __init__(self, path, project="试用", use_feedback=False):
        self.path = path
        self._manual = (Route(project), object())
        self._override = None
        self.observer = None
        self.auto_apps = frozenset()
        self.share_habits = False
        self.active = None
        self.refresh_links = 0
        self.app_versions = {}
        self.ai = True
        self.follow = True
        self.mode = "均衡"
        self.load_mode = LOAD_MODES[0]
        self.style = (0, 12, 0)
        self.use_feedback = use_feedback
        self.stop = Event()
        self.ready = Event()
        self.events = Queue()
        self.error = ""
        self.commands = Queue()
        self.requested_learning = self.applied_learning = None
        self.learning = None
        self.learn_status = ""
        self.last_project = ""
        self.learn_error = ""
        self.token = secrets.token_hex(16)
        self.name = "\\\\.\\pipe\\EchoIME-" + self.token
        self.file = endpoint()
        self.policy = Policy(self.token)
        self.activity = Activity()
        self.context_event = api(
            k, "CreateEventW", w.HANDLE, P, w.BOOL, w.BOOL, w.LPCWSTR
        )(None, True, False, "Local\\EchoIME.Context9." + self.token)
        self.context = False
        self.worker = Thread(target=self.run, daemon=True)

    @property
    def route(self):
        return self._manual[0]

    @route.setter
    def route(self, value):
        # The UI republishes an equal Route on ordinary settings refreshes.
        # A real A -> B -> A switch is a new visit, even to the same object.
        # Publish both fields together so the worker cannot mix two visits.
        if self.route != value:
            self._manual = (value, object())
            self._override = None

    def recent_override(self):
        """A short-lived UI hint, never an input to routing or learning."""
        hint = self._override
        if hint:
            expires, revision, visit, display = hint
            if (
                revision == self.policy.version
                and not self.policy.private
                and visit is self._manual[1]
                and time.monotonic() < expires
            ):
                return display
        return None

    def configure_learning(self, enabled, names):
        # Invalidate old receipts immediately, even if the worker is waiting
        # on SQLite and an off/on pair will restore identical settings.
        token = object()
        self.requested_learning = token
        if not enabled and self.learning:
            self.learning.abort.set()
        self.commands.put(("configure", (enabled, names), token))
        self.events.put(None)

    def set_context(self, enabled, *, defer_policy=False):
        previous = self.context
        self.context = bool(enabled and self.context_event)
        if self.context_event:
            api(k, "SetEvent" if self.context else "ResetEvent", w.BOOL, w.HANDLE)(
                self.context_event
            )
        if previous and not self.context and not defer_policy:
            # Stop new reads first. Retire already queued text and receipts
            # even if context is turned on again before the next worker tick.
            policy = self.policy
            policy.update(policy.private, policy.excluded, policy.stats)
            self.events.put(None)

    def start(self):
        self.worker.start()

    def packets(self, h):
        if isinstance(h, Pipe):
            while not self.stop.is_set():
                packet = h.receive()
                if not packet:
                    return
                yield packet
            return
        raw = c.create_string_buffer(2048)
        n = w.DWORD()
        mode = w.DWORD(3)
        if not set_mode(h, c.byref(mode), None, None):
            return
        while not self.stop.is_set():
            if not peek(h, None, 0, None, c.byref(n), None):
                return
            if not n.value:
                time.sleep(0.004)
                continue
            if not read(h, raw, 2048, c.byref(n), None) or not n.value:
                return
            yield raw.raw[: n.value]

    def reader(self, h):
        # Disconnect follows all prior packets so handles cannot be reused mid-send.
        try:
            for packet in self.packets(h):
                try:
                    seq, app, py, before = packet.decode("utf-16-le").split("\n", 3)
                except (ValueError, UnicodeError):
                    break
                if not (
                    re.fullmatch("[0-9]{1,13}", seq)
                    and (
                        re.fullmatch("[a-z']{1,80}", py)
                        or (
                            seq.startswith(("09", "010"))
                            and re.fullmatch("~[1-9][0-9]?", py)
                        )
                        or (
                            not before
                            and seq.startswith("010")
                            and re.fullmatch("#(O|[012],[0-9]{1,3},[0-9]{1,3})", py)
                        )
                        or (not before and re.fullmatch("![DRF][0-9]{1,2}", py))
                    )
                    and len(app) <= 267
                    and len(before) <= 144
                ):
                    break
                self.events.put((h, seq, app, py, before))
        finally:
            self.events.put((h, None, "", "", ""))

    def publish_endpoint(self):
        if not self.ready.is_set():
            self.file.parent.mkdir(parents=True, exist_ok=True)
            temp = self.file.with_suffix("." + self.token + ".tmp")
            temp.write_text(self.token, encoding="ascii")
            temp.replace(self.file)
            self.ready.set()

    def listen(self):
        sd = P()
        try:
            if not security("D:P(A;;GA;;;OW)", 1, c.byref(sd), None):
                raise c.WinError(c.get_last_error())
            sa = Security(c.sizeof(Security), sd, False)
            if self.transport is not None:
                self.transport.listen(self, sa)
                return
            while not self.stop.is_set():
                # Duplex message pipe, remote clients forbidden.
                h = create(self.name, 3, 0xE, 64, 65536, 8192, 0, c.byref(sa))
                if h == P(-1).value:
                    raise c.WinError(c.get_last_error())
                self.publish_endpoint()
                if not connect(h, None) and c.get_last_error() != 535:
                    close(h)
                    continue
                Thread(target=self.reader, args=(h,), daemon=True).start()
        except OSError as e:
            self.error = str(e)
            self.stop.set()
        finally:
            free(sd)

    @staticmethod
    def scene_identity(sample):
        # Ignore observation time, retain the visit counter when present.
        return sample[:4] + sample[5:]

    def binding_changed(self, app):
        self._override = None
        key = app.strip().lower()
        self.app_versions[key] = self.app_versions.get(key, 0) + 1

    def prediction_stamp(self, db, route):
        # Common preferences span projects, but disabled readers do not depend
        # on them. Also reject a pending result if the setting itself changes.
        enabled = self.share_habits
        return enabled, prediction_epoch(db, route, habits=enabled, style=True)

    def still_current(self, guard, library=None):
        app, manual, scene, links_version, resolved, epoch = guard
        if library is not None:
            try:
                if self.prediction_stamp(library.db, resolved) != epoch:
                    return False
            except sqlite3.Error:
                return False
        automatic = APPS.get(app) in self.auto_apps
        if not scene:
            if (
                automatic
                or self.route != manual
                or (self._manual[1], self.app_versions.get(app, 0)) != links_version
            ):
                return False
            # The separate lab window can edit bindings through its own connection.
            try:
                return library is None or manual.resolve(library, app) == resolved
            except sqlite3.Error:
                return False
        sample = self.observer.sample if automatic and self.observer else None
        return bool(
            sample
            and self.scene_identity(sample) == scene
            and self.refresh_links == links_version
            and time.monotonic() - sample[4] < 1.35
            and foreground() == scene[1]
            and (library is None or Links.matches(library.db, scene[2].key, resolved))
        )

    def selection_allowed(self, guard, library, revision):
        return (
            self.still_current(guard, library)
            and not self.policy.blocked(guard[0])
            and self.requested_learning is self.applied_learning
            and revision == self.policy.version
        )

    def wants_selection(self, h, seq):
        return False

    def record_selection(self, h, seq, code, app):
        pass

    def show(self, h, seq, stage, label, words, parts=()):
        learn = self.learning
        send = stage
        if stage == "D" and (
            (learn and h in learn.requests) or self.wants_selection(h, seq)
        ):
            send = "D+"
        if seq.startswith(("09", "010")) and self.follow and self.ai:
            send += "*"
        if seq.startswith("010") and self.policy.stats:
            send += "#"
        if seq.startswith(("07", "08", "09", "010")):
            mode, size, face = self.style
            send += f":{mode}{size:02d}{face}"
        limit = self.candidate_limit if stage in ("R", "F") else 18
        words = words[:limit]
        options = {"limit": limit} if len(words) > 18 else {}
        if reply(h, seq, send, label, words, parts, **options):
            if learn:
                learn.shown(h, seq, stage, words)
            return True
        return False

    def manage(self):
        learn = self.learning
        if not learn:
            return
        while True:
            try:
                action, arg, extra = self.commands.get_nowait()
            except Empty:
                break
            if action == "configure":
                learn.configure(*arg)
                self.applied_learning = extra
                self.learn_error = ""
            else:
                self.handle_command(learn, action, arg, extra)
        p = self.route.target
        status = learn.tick(p)
        count, rev, active, report = learn.store.info(p)
        line = f"{count} 条样本 · " + (f"个人模型 r{rev}" if active else "基础排序")
        if not learn.enabled:
            line += "（个人训练关闭）"
        line += "\n" + status
        if learn.names:
            line += " · 自动记词已开"
        if self.context:
            line += " · 光标上下文已开"
        if learn.enabled or learn.names:
            line += f" · 本次收到 {learn.receipts} 次有效选词"

        if report.get("n"):
            line += f"\n上次验证共 {report['n']} 条，词频 / 基础 / 旧版 / 新版命中 "
            line += " / ".join(
                str(report[k]) for k in ("memory", "base", "previous", "new")
            )
            line += "（采用）" if report["promote"] else "（保留原版）"
        elif report.get("rollback"):
            line += " · 已" + report["rollback"] + "回退"
        if self.learn_status != line:
            self.learn_status = line

    def fail_learning(self, exc):
        if self.learning:
            self.learning.configure(False, False)
        self.learn_error = "学习已暂停 · " + type(exc).__name__ + "，基础输入仍可用"

    def request_management(self, op, target, stamp):
        result = Future()
        if self.stop.is_set() or not self.learning:
            result.set_result("unavailable")
        else:
            self.commands.put(("management", (op, target, stamp, self._manual), result))
            self.events.put(None)
        return result

    def handle_command(self, learn, action, arg, extra):
        if action != "management":
            return learn.command(action, arg, extra)
        if not extra.set_running_or_notify_cancel():
            return
        op, target, stamp, visit = arg
        try:
            db = learn.memory.db
            with db:
                db.execute("BEGIN IMMEDIATE")
                if (
                    op not in ("clear", "rollback")
                    or stamp is None
                    or management_stamp(db, target) != stamp
                    or visit[0].target != target
                    or self._manual is not visit
                ):
                    outcome = "changed"
                else:
                    outcome = "done" if learn.command(op, target) else "empty"
                    if self._manual is not visit:
                        db.rollback()
                        outcome = "changed"
        except (sqlite3.Error, ValueError, RuntimeError):
            outcome = "failed"
        extra.set_result(outcome)

    def apply_policy(self, learn):
        if learn:
            learn.configure(learn.enabled, learn.names)

    def build_query(self, *args, **kwargs):
        return query(*args, **kwargs)

    def provisional_order(self, raw, before, after, words, weights):
        return rank(words, weights, {})

    def open_learning(self, memory):
        return Learning(memory, self.path)

    def begin_activity(self, h, seq, route, app):
        self.activity.begin(h, seq)

    def record_activity(self, h, seq, code, app):
        self.activity.record(h, seq, code)

    def pace(self, scope, fb, defer=False):
        return pacing(self.mode, fb, defer)

    def open_dictionary(self):
        return Dictionary()

    def open_predictor(self):
        engine = make_engine()
        engine.early = ReadyQueue(self.events)
        engine.out = ReadyQueue(self.events)
        return engine

    def run(self):
        memory = lex = engine = None
        current = None
        fallback = []
        try:
            memory = Memory(self.path)
            links = Links(Directory(memory))
            active_revision = -1
            recent = {}
            cuts = {}
            lex = self.open_dictionary()
            if not lex.db:
                raise RuntimeError("未找到 Windows 言泉 2.11.0")
            engine = self.open_predictor()
            self.engine = engine
            try:
                self.learning = self.open_learning(memory)
            except sqlite3.Error as e:
                self.fail_learning(e)
            learn = self.learning
            revision = self.policy.version
            self.apply_policy(learn)
            residency = Residency()
            refresh = 0
            listener = Thread(target=self.listen, daemon=True)
            if self.transport is not None:
                self.transport.listener = listener
            listener.start()

            def discard_if_stale(frame, publishing=True):
                old_h, old_seq, guard = frame.client, frame.seq, frame.guard
                if (
                    self.still_current(guard, memory.lib if publishing else None)
                    and revision == self.policy.version
                    and (not frame.actor or (self.ai and not frame.actor[0].is_set()))
                    and (not frame.committed or (self.ai and self.follow))
                ):
                    return False
                engine.purge()
                self.activity.forget(old_h)
                if learn:
                    learn.forget_connection(old_h)
                recent[old_h] = None
                cuts.pop(old_h, None)
                # A policy change already resets the native request. Match the
                # revision-change path below even if it happened inside poll().
                # Same-policy invalidations still need an empty final frame.
                if revision == self.policy.version:
                    reply(old_h, old_seq, "F", "", [])
                return True

            while not self.stop.is_set():
                if revision == self.policy.version and (
                    time.monotonic() >= refresh or not self.commands.empty()
                ):
                    try:
                        engine.cache.expire()
                        if not self.commands.empty():
                            # Finish the frame so the TIP cannot time out and lose raw input.
                            if current and not discard_if_stale(current):
                                reply(
                                    current.client,
                                    current.seq,
                                    "F",
                                    current.label,
                                    fallback,
                                )
                            engine.purge()
                            fallback = []
                            current = None
                        self.manage()
                        if self._override and self.recent_override() is None:
                            self._override = None
                        if not current:
                            residency.update(
                                engine,
                                self.load_mode,
                                self.ai and not self.policy.private,
                                time.monotonic(),
                            )
                    except (
                        sqlite3.Error,
                        ValueError,
                        TypeError,
                        KeyError,
                        IndexError,
                        OSError,
                        RuntimeError,
                        ArithmeticError,
                    ) as e:
                        self.fail_learning(e)
                    refresh = time.monotonic() + 1
                try:
                    event = self.events.get(
                        timeout=0
                        if revision != self.policy.version
                        else 0.006
                        if current
                        else 0.5
                    )
                except Empty:
                    event = None
                # A new policy can arrive while get() sleeps. Purge old work BEFORE
                # dispatching the first request from the new revision, not after it.
                observed = self.policy.version
                if revision != observed:
                    self.active = None
                    self._override = None
                    recent.clear()
                    cuts.clear()
                    self.activity.reset_sessions()
                    lex.clear_input_cache()
                    fallback = []
                    engine.purge()
                    current = None
                    revision = observed
                    self.apply_policy(learn)
                if current and discard_if_stale(current, publishing=False):
                    current = None
                    fallback = []
                if event is None:
                    if not current or revision != self.policy.version:
                        continue
                    h, seq, label = current.client, current.seq, current.label
                    result = engine.poll()
                    # Polling can finish after the user has changed conversations.
                    early = None if result else engine.poll_order()
                    if discard_if_stale(current, publishing=bool(result or early)):
                        current = None
                        fallback = []
                        continue
                    if result:
                        words, parts, _ = result
                        if current.committed:
                            # The native client only needs its accepted prefix
                            # and matching tail, never the old candidate list.
                            if parts and parts[0] != current.committed:
                                words, parts = [], ()
                            else:
                                words = [current.committed]
                        self.show(h, seq, "F", label, words, parts)
                        current = None
                    else:
                        # A ~ request already committed its word. Only a spelling
                        # with visible candidates needs an intermediate order.
                        if early and fallback:
                            # Keep the order the user saw if inference is interrupted.
                            fallback = early
                            if self.show(h, seq, "R", label, early) and current.actor:
                                current.ranked_first = early[0]
                        if engine.pending.done() and (
                            engine.pending.cancelled() or engine.pending.exception()
                        ):
                            if not discard_if_stale(current):
                                self.show(h, seq, "F", label, fallback)
                            current = None
                    continue
                h, seq, app, py, before = event
                if seq is None:
                    recent.pop(h, None)
                    cuts.pop(h, None)
                    self.activity.forget(h)
                    if learn:
                        learn.forget_connection(h)
                    if current and h == current.client:
                        engine.cancel()
                        current = None
                    if isinstance(h, Pipe):
                        h.close()
                    else:
                        close(h)
                    continue
                # Only one inference can be active. A different client cannot
                # supersede the old client's serial number, so explicitly finish
                # its last visible list before switching. Never forward a tail.
                if (
                    current
                    and current.client != h
                    and not py.startswith(("!", "#"))
                    and revision == self.policy.version
                ):
                    if not discard_if_stale(current):
                        self.show(
                            current.client, current.seq, "F", current.label, fallback
                        )
                    engine.cancel()
                    current = None
                    fallback = []
                # Legacy clients and stale revisions only get basic pinyin.
                version, sep, name = app.partition("|")
                receipt = py.startswith(("!", "#"))
                if not receipt:
                    self._override = None
                basic = (
                    not seq.startswith("010")
                    or not sep
                    or version != str(revision)
                    or revision != self.policy.version
                    or self.policy.blocked(name)
                )
                sensitive = not basic and sensitive_input(
                    name, before, self.context and self.ai
                )
                if basic or sensitive:
                    # No app name, client ID, text or scene identifier goes to the UI.
                    if (
                        not receipt
                        and not self.policy.private
                        and sep
                        and version == str(revision)
                        and name.lower() in self.policy.excluded
                    ):
                        self._override = (
                            time.monotonic() + 4,
                            revision,
                            self._manual[1],
                            DisplayOverride("excluded"),
                        )
                    # A late receipt from an earlier policy has no authority
                    # over requests already issued under the current revision.
                    if (
                        py.startswith(("!", "#"))
                        and seq.startswith("010")
                        and sep
                        and version.isascii()
                        and version.isdecimal()
                        and int(version) < revision
                    ):
                        continue
                    if sensitive:
                        # Discard the client's accumulated history on the next ordinary request.
                        recent[h] = None
                    else:
                        recent.pop(h, None)
                    cuts.pop(h, None)
                    self.activity.forget(h)
                    if learn:
                        learn.forget_connection(h)
                    if py.startswith(("!", "#")):
                        continue
                    engine.cancel()
                    current = None
                    if py.startswith("~"):
                        reply(h, seq, "F", "", [])
                    else:
                        try:
                            label, words = lex.basic(py)
                        except ValueError:
                            words, label = [], py
                        mode, size, face = self.style
                        reply(h, seq, f"F:{mode}{size:02d}{face}", label, words)
                    continue
                app = name
                previous = recent.get(h)
                if receipt and (not previous or previous[1] != seq):
                    # Late receipts must not displace a newer request.
                    continue
                automatic = APPS.get(app.lower()) in self.auto_apps
                sample = self.observer.sample if automatic and self.observer else None
                if (
                    sample
                    and sample[0] == app.lower()
                    and sample[1] == foreground()
                    and sample[3] == self.policy.version
                    and time.monotonic() - sample[4] < 1.35
                ):
                    active = self.active
                    if (
                        not active
                        or active.scene != sample[2]
                        or active_revision != self.refresh_links
                        or not Links.matches(memory.db, sample[2].key, active.route)
                    ):
                        if receipt:
                            # Acknowledgements must never create or rebind contacts.
                            self.activity.forget(h)
                            if learn:
                                learn.forget_connection(h)
                            recent[h] = None
                            cuts.pop(h, None)
                            continue
                        active_revision = self.refresh_links
                        try:
                            target = links.resolve(sample[2], app)
                        except (sqlite3.Error, ValueError):
                            self.active = None
                        else:
                            self.active = Active(
                                app.lower(), sample[1], sample[2], target, sample[4]
                            )
                    else:
                        self.active = Active(
                            app.lower(), sample[1], sample[2], active.route, sample[4]
                        )
                elif automatic:
                    self.active = None
                manual, visit = self._manual
                version = (
                    active_revision
                    if automatic
                    else (visit, self.app_versions.get(app.lower(), 0))
                )
                route, known = choose(
                    manual, self.auto_apps, self.active, app, memory.lib
                )
                scene = (
                    self.scene_identity(sample)
                    if automatic and known and sample
                    else None
                )
                epoch = self.prediction_stamp(memory.db, route) if known else None
                guard = (app.lower(), manual, scene, version, route, epoch)
                if known and not self.still_current(guard):
                    known = False
                signature = (
                    route,
                    (scene[1], scene[2].key, scene[4:]) if scene else None,
                    automatic,
                    app.lower(),
                    version,
                    epoch,
                )
                changed = not previous or previous[0] != signature
                if (changed or not known) and learn:
                    learn.forget_connection(h)
                if receipt:
                    if changed or not known or revision != self.policy.version:
                        recent[h] = None
                        cuts.pop(h, None)
                        self.activity.forget(h)
                        continue
                    if py.startswith("#"):
                        if self.policy.stats:
                            self.record_activity(h, seq, py, app)
                        continue
                    self.record_selection(h, seq, py, app)
                    if learn:
                        learn.share_habits = self.share_habits
                        try:
                            learn.receive(
                                h,
                                seq,
                                app,
                                py,
                                still_allowed=partial(
                                    self.selection_allowed, guard, memory.lib, revision
                                ),
                                # The write lock protects the database snapshot.
                                # Our own writes may expire words and change it.
                                before_commit=partial(
                                    self.selection_allowed, guard, None, revision
                                ),
                            )
                        except (
                            sqlite3.Error,
                            ValueError,
                            TypeError,
                            KeyError,
                            IndexError,
                            OSError,
                            RuntimeError,
                            ArithmeticError,
                        ) as e:
                            self.fail_learning(e)
                    continue
                if learn:
                    learn.requests.pop(h, None)
                # Keep the receipt history strictly separate from external context.
                own, after, restricted = before, "", False
                if seq.startswith(("08", "09", "010")):
                    own, sep, extra = before.partition("\n")
                    # A single TSF connection can span multiple chats. Remember
                    # only the prefix length to exclude, never the prior text.
                    if (changed and (automatic or h in recent)) or not known:
                        cuts[h] = len(own)
                    if h in cuts:
                        cuts[h] = min(len(own), cuts[h])
                        own = own[cuts[h] :]
                    before = own
                    if sep and self.context and self.ai:
                        left, delim, right = extra.partition("\n")
                        if not delim:
                            restricted = True
                            before = ""
                        elif len(left) <= 64 and len(right) <= 12:
                            before, after = left, right
                self.activity.forget(h)
                if self.policy.stats and not restricted and known:
                    self.begin_activity(h, seq, route, app)
                recent[h] = (signature, seq) if known and not restricted else None
                if not known:
                    before = after = ""
                    restricted = True
                if restricted:
                    engine.cancel()
                    current = None
                    if py.startswith("~"):
                        reply(h, seq, "F", "", [])
                    else:
                        reply(h, seq, "F", *lex.basic(py))
                    continue
                if not automatic and route.project != manual.project:
                    self._override = (
                        time.monotonic() + 4,
                        revision,
                        visit,
                        DisplayOverride("bound", route.project),
                    )
                p = route.target
                layers = Layers.read(memory.db, route.project)
                if py.startswith("~"):
                    # A post-commit request is inference only. Never turn it into a receipt.
                    count = int(py[1:])
                    if (
                        not self.ai
                        or not self.follow
                        or restricted
                        or after
                        or count > len(own)
                        or not before.endswith(own[-count:])
                    ):
                        engine.cancel()
                        current = None
                        reply(h, seq, "F", "", [])
                        continue
                    word = own[-count:]
                    prefix = before[:-count]
                    profile = drama.choose(self, memory.db, route, prefix)
                    actor = actor_key(profile, prefix)
                    # A rapid first Tab can arrive while the same actor is
                    # speaking. Transfer only that live, already ranked job.
                    reuse = (
                        current
                        and not changed
                        and current.matches_choice(h, previous, guard, actor, word)
                    )
                    current = PendingFrame(h, seq, "", guard, actor, committed=word)
                    fallback = []
                    del actor
                    if reuse:
                        del profile
                        continue
                    tail = (
                        memory.lib.tail(route.project, word, prefix, route.role)
                        if layers.style
                        else ""
                    )
                    # An inference can reload models between two residency checks.
                    residency.released = False
                    engine.submit(
                        prefix,
                        [word],
                        {},
                        self.pace(
                            p,
                            feedback_for(
                                memory, route, prefix, self.use_feedback, layers
                            ),
                        ),
                        {word: tail} if tail else {},
                        profile=profile,
                    )
                    del profile
                    continue
                engine.cancel()
                current = None
                fb = feedback_for(memory, route, before, self.use_feedback, layers)
                try:
                    q = self.build_query(
                        lex,
                        memory,
                        route.project,
                        py,
                        before,
                        feedback=fb.adjust if fb else None,
                        space=route.space,
                        speaker=route.role,
                        layers=layers,
                        shared_habits=self.share_habits and not restricted,
                    )
                except ValueError:
                    reply(h, seq, "F", py, [])
                    continue
                label = q.label or py
                if not q.words:
                    reply(h, seq, "F", label, [])
                    continue
                req = None
                weights = q.weights
                if (
                    learn
                    and known
                    and (learn.enabled or learn.names)
                    and self.ai
                    and not restricted
                ):
                    try:
                        req = learn.begin(h, seq, app, p, q, own)
                        if (
                            req
                            and learn.enabled
                            and (layers.contact if route.space else layers.knowledge)
                        ):
                            self.last_project = p
                            weights = learn.store.apply(
                                p, q.spelling, own, q.words, q.weights
                            )
                    except (
                        sqlite3.Error,
                        ValueError,
                        TypeError,
                        KeyError,
                        IndexError,
                        OSError,
                        RuntimeError,
                        ArithmeticError,
                    ) as e:
                        self.fail_learning(e)
                fast = self.provisional_order(py, before, after, q.words, weights)
                if (
                    not self.still_current(guard, memory.lib)
                    or revision != self.policy.version
                ):
                    if learn:
                        learn.forget_connection(h)
                    recent[h] = None
                    cuts.pop(h, None)
                    self.activity.forget(h)
                    reply(h, seq, "F", "", [])
                    continue
                if not self.ai:
                    self.show(h, seq, "F", label, fast)
                elif self.show(h, seq, "D", label, fast):
                    residency.released = False
                    profile = drama.choose(self, memory.db, route, before)
                    engine.submit_query(
                        py,
                        before,
                        replace(q, weights=weights),
                        mode=self.pace(p, fb, self.follow),
                        profile=profile,
                        capture=req.logits if req and learn.enabled else None,
                        after=after,
                    )
                    fallback = fast
                    current = PendingFrame(
                        h, seq, label, guard, actor_key(profile, before)
                    )
                    del profile
        except Exception as e:  # noqa: BLE001
            self.error = f"{type(e).__name__}：{e}"
        finally:
            self.stop.set()
            self.ready.set()
            if self.transport is not None:
                self.transport.shutdown()
            if self.learning:
                self.learning.stop()
            if engine:
                engine.close()
            if lex:
                lex.close()
            if memory:
                memory.close()

    def shutdown(self):
        self.set_context(False)
        self.stop.set()
        if self.transport is not None:
            self.events.put(None)
        self.worker.join(3)
        self.policy.view.close()
        if self.context_event:
            close(self.context_event)
        self.context_event = None
        try:
            if self.file.read_text(encoding="ascii") == self.token:
                self.file.unlink()
        except OSError:
            pass


def acquire_host():
    # One endpoint per logon session. Keep this handle open for the lifetime of the UI.
    mutex = api(k, "CreateMutexW", w.HANDLE, P, w.BOOL, w.LPCWSTR)
    c.set_last_error(0)
    handle = mutex(
        None, False, r"Local\EchoIME.Host.CBDF6A87-045A-443A-9242-75B1944E87DA"
    )
    if not handle:
        raise c.WinError(c.get_last_error())
    if c.get_last_error() == 183:
        close(handle)
        return None
    return handle


def main():
    from tkinter import messagebox

    handle = acquire_host()
    if handle is None:
        messagebox.showinfo("Echo IME", "本地输入服务已在运行，请从任务栏打开原窗口。")
        return
    from memory import data_folder

    path = data_folder()
    path.mkdir(exist_ok=True)
    db = path / "memory.db"
    from center import Center, app_window

    host = Host(db)
    r = app_window(preview=False)
    app = Center(r, db, host)
    import sys

    if "--context" in sys.argv:
        app.context_enabled.set(True)
    if "--names" in sys.argv:
        app.names.set(True)
    if "--enable-scenes" in sys.argv:
        for var in app.sources.values():
            var.set(True)
        app.auto.set(True)
        app.common.set(True)
        app.configure_scenes()
    app.configure()
    host.start()
    try:
        r.mainloop()
    finally:
        app.finish()
        close(handle)


if __name__ == "__main__":
    main()
