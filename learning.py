"""Consent-scoped receipts and one throttled background job at a time."""

import ctypes as c
import re
import sqlite3
import time
from collections import OrderedDict
from contextlib import nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event, Thread

from adapt import AUTO, HAN, SURNAMES, Store, evaluate
from budget import Paused, Throttle, WindowsGate
from habits import remember
from sensitive import INPUT as SENSITIVE
from sensitive import detection_text
from spaces import invalidate_learning, join_write, learning_epoch

PRIVATE_APP = re.compile(
    r"password|keepass|bitwarden|1password|credential|authenticator|vault",
    re.IGNORECASE,
)


def management_stamp(db, scope):
    epoch = learning_epoch(db, scope)
    if epoch is None:
        return None
    model = db.execute(
        "SELECT rev,(SELECT max(id) FROM choices WHERE p=?) FROM personal WHERE p=?",
        (scope, scope),
    ).fetchone()
    return epoch, model


def sensitive_input(app, history, use_context):
    if PRIVATE_APP.search(app):
        return True
    own, sep, nearby = history.partition("\n")
    # TSF sent a block marker, not a pair of cursor strings. It survives a
    # change of settings between collection and dispatch. A literal right
    # exclamation mark is encoded separately as "<own>\n<left>\n!".
    if nearby == "!":
        return True
    if SENSITIVE.search(detection_text(own)):
        return True
    if not sep or not use_context:
        return False
    left, _, right = nearby.partition("\n")
    return bool(SENSITIVE.search(detection_text(left + right)))


@dataclass
class Request:
    seq: str
    app: str
    p: str
    py: str
    before: str
    words: list
    weights: dict
    full: bool
    start: float
    epoch: tuple = ()
    shown: dict = field(default_factory=dict)
    logits: dict = field(default_factory=dict)
    canonical: dict = field(default_factory=dict)


class Terms:
    """Conservative phrase joining. Only repeat-confirmed candidates reach memory."""

    surnames = SURNAMES
    compound = ()

    def extend(self, chain, item):
        return (chain + [item])[-4:]

    def suffixes(self, chain, project, prev):
        return range(1, len(chain) + 1)

    def __init__(self, skip_join=None):
        self.skip_join = skip_join
        self.last = {}
        self.seen = OrderedDict()
        self.epochs = {}

    def select(self, h, r, chosen, index, memory, now):
        prev = self.last.pop(h, None)
        if not r.full or not HAN.fullmatch(chosen) or len(chosen) > 4:
            return
        chain = []
        if (
            prev
            and prev[0] == r.p
            and now - prev[1] <= 15
            and r.before.endswith(prev[2])
        ):
            chain = prev[3]
        else:
            prev = None
        chain = self.extend(chain, (r.py, chosen, index))
        self.last[h] = (r.p, now, (r.before + chosen)[-8:], chain)
        # Test every suffix: a preceding word or a repeated name must not hide the name.
        for n in self.suffixes(chain, r.p, prev):
            parts = chain[-n:]
            word = "".join(t[1] for t in parts)
            if not 2 <= len(word) <= 4:
                continue
            deliberate = any(t[2] > 0 for t in parts)
            single = all(len(t[1]) == 1 for t in parts)
            if n == 1:
                if not deliberate:
                    continue
            elif len(word) == 2:
                if word[0] not in self.surnames or not deliberate:
                    continue
            elif not single and word[0] not in self.surnames and not deliberate:
                continue
            # Repeated three-character, individually spelled names also work
            # for uncommon surnames and when every selection was the first one.
            if (
                len(word) == 4
                and not deliberate
                and not (single and word.startswith(self.compound))
            ):
                continue
            key = (r.p, "".join(t[0] for t in parts), word)
            threshold = 2 if deliberate or word[0] in self.surnames else 3
            last, count = self.seen.get(key, (-1e9, 0))
            if now - last < 1:
                continue
            count = count + 1 if now - last <= 1800 else 1
            self.seen[key] = (now, count)
            self.seen.move_to_end(key)
            if len(self.seen) > 128:
                self.seen.popitem(last=False)
            if count >= threshold:
                if n > 1 and self.skip_join and self.skip_join(chain, word):
                    continue
                memory.learn(*key, AUTO)


class _ReceiptRevoked(Exception):
    """Unwind both the vocabulary and optional in-memory sample transaction."""


class Learning:
    shown_limit = 18
    terms_type = Terms
    skip_join = None

    def __init__(
        self, memory, db_path, gate=None, clock=time.monotonic, *, sample_db=None
    ):
        self.memory = memory
        self.db_path = db_path
        self.store = Store(memory.db if sample_db is None else sample_db, memory.clock)
        self.clock = clock
        self.gate = gate or WindowsGate()
        self.enabled = False
        self.names = False
        self.share_habits = False
        self.requests = {}
        self.terms = self.terms_type(self.skip_join)
        self.receipts = 0
        self.status = "未开启"
        self.abort = Event()
        self.worker = None
        self.finished = None
        self.next_check = 0
        self.next_prune = clock() + 60

    def configure(self, enabled, names):
        self.abort.set()
        self.requests.clear()
        self.terms = self.terms_type(self.skip_join)
        self.enabled = enabled
        self.names = names
        self.next_check = 0
        self.status = "等待样本" if enabled else "未开启"

    def forget_connection(self, h):
        self.requests.pop(h, None)
        self.terms.last.pop(h, None)

    def refresh_scope(self, p):
        token = learning_epoch(self.memory.db, p)
        if self.terms.epochs.get(p) != token:
            for h, req in list(self.requests.items()):
                if req.p == p:
                    self.requests.pop(h)
            for h, last in list(self.terms.last.items()):
                if last[0] == p:
                    self.terms.last.pop(h)
            for key in list(self.terms.seen):
                if key[0] == p:
                    self.terms.seen.pop(key)
            self.store.cache.pop(p, None)
            if token is None:
                self.terms.epochs.pop(p, None)
            else:
                self.terms.epochs[p] = token
        return token

    def begin(self, h, seq, app, p, q, before):
        self.requests.pop(h, None)
        if not (self.enabled or self.names) or not q.words or "纠错" in q.label:
            return None
        if sensitive_input(app, before, False) or re.search(r"[\d@:/\\]", before):
            self.forget_connection(h)
            return None
        full = all(len(t) > 1 or t in {"a", "o", "e"} for t in q.label.split())
        token = self.refresh_scope(p)
        if token is None:
            return None
        req = Request(
            seq, app, p, q.spelling, before[-8:], q.words, q.weights, full, self.clock()
        )
        req.epoch = token
        req.canonical = q.canonical
        self.requests[h] = req
        return req

    def shown(self, h, seq, stage, words):
        r = self.requests.get(h)
        if r and r.seq == seq:
            r.shown[stage] = tuple(words[: self.shown_limit])

    def receive(self, h, seq, app, code, *, still_allowed=None, before_commit=None):
        req = self.requests.get(h)
        if not req or req.seq != seq:
            return
        # A matching frame is single-use even if the selection is malformed.
        del self.requests[h]
        now = self.clock()
        if not (self.enabled or self.names) or req.app != app or now - req.start > 30:
            return
        m = re.fullmatch("!([DRF])([0-9]{1,2})", code)
        if not m:
            return
        stage, index = m[1], int(m[2])
        shown = req.shown.get(stage, ())
        if index >= len(shown):
            return
        word = shown[index]
        if not HAN.fullmatch(word) or (stage == "D" and word not in req.words):
            return
        if SENSITIVE.search(detection_text(req.before + word)):
            self.forget_connection(h)
            return
        # Trial mode keeps ranking samples on a separate in-memory connection.
        # Hold it until the vocabulary write succeeds. Never let Store.record
        # commit a sample before we have checked consent a second time.
        db, samples = self.memory.db, self.store.db
        separate = self.enabled and samples is not db
        check = before_commit if before_commit is not None else still_allowed
        evidence = None
        try:
            with (samples if separate else nullcontext()), db:
                db.execute("BEGIN IMMEDIATE")
                if self.refresh_scope(req.p) != req.epoch:
                    return
                if still_allowed is not None and not still_allowed():
                    self.forget_connection(h)
                    return
                if separate:
                    samples.execute("BEGIN")
                if self.names:
                    evidence = self.terms.seen.copy()
                self._accept(h, req, word, index, shown, stage, now)
                if check is not None and not check():
                    raise _ReceiptRevoked
        except Exception as exc:
            # Undo provisional repeat counts too. Do not join the next
            # character across a cancelled selection or revive old requests.
            self.forget_connection(h)
            if evidence is not None:
                self.terms.seen = evidence
            self.store.cache.pop(req.p, None)
            if isinstance(exc, _ReceiptRevoked):
                return
            raise
        self.receipts += 1

    def _accept(self, h, req, word, index, shown, stage, now):
        if word not in req.words:
            # An expansion can reinterpret a single syllable as initials (fa → 方案).
            # Never store this spelling as the full pronunciation.
            req.full = False
        if self.names:
            if self.share_habits:
                remember(self.memory, req.p, req.py, word)
            full = req.canonical.get(word)
            if full and len(word) > 1:
                # Refresh the actual entry, not a second abbreviation or another scope.
                if any(
                    item.word == word and AUTO in item.sources
                    for item in self.memory.items(req.p, full)
                ):
                    self.memory.learn(req.p, full, word, AUTO)
                self.terms.last.pop(h, None)
            else:
                self.terms.select(h, req, word, index, self.memory, now)
        if not self.enabled:
            return
        # A verified receipt may refer to an expanded shortlist, absent from D.
        candidates = req.words if word in req.words else list(shown)
        if self.store.record(
            req.p,
            req.py,
            req.before,
            candidates,
            req.weights,
            {} if stage == "D" else req.logits,
            word,
        ):
            self.store.guard(req.p)

    def open_snapshot(self):
        # Open the existing database read-only, even before the first PRAGMA.
        # Keep SQLite locking enabled because the UI can still update the file.
        uri = Path(self.db_path).resolve().as_uri() + "?mode=ro"
        db = sqlite3.connect(uri, uri=True, timeout=0.2)
        try:
            db.execute("PRAGMA temp_store=MEMORY")
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA query_only=ON")
            return db
        except Exception:
            db.close()
            raise

    def prepare_fit(self, p):
        # Disk-backed training keeps both reading and decoding off the broker.
        def load():
            db = self.open_snapshot()
            try:
                db.execute("PRAGMA query_only=ON")
                return Store.snapshot_from(db, p)
            finally:
                db.close()

        return load

    def _fit(self, load, abort):
        try:
            k = c.WinDLL("kernel32")
            k.SetThreadPriority(c.c_void_p(-2), -2)
            budget = Throttle(self.gate, abort)
            budget()
            job = load()
            budget()
            new, report = evaluate(job.rows, job.old, budget)
            budget()
            self.finished = (job, new, report)
        except Paused:
            self.finished = "暂停"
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
            self.finished = "训练暂缓 · " + type(e).__name__

    def tick(self, p):
        now = self.clock()
        for h, r in list(self.requests.items()):
            if now - r.start > 30:
                self.forget_connection(h)
        for h, prev in list(self.terms.last.items()):
            if now - prev[1] > 15:
                self.terms.last.pop(h, None)
        for k, (t, _) in list(self.terms.seen.items()):
            if now - t > 1800:
                self.terms.seen.pop(k, None)
        if now >= self.next_prune:
            active = {key[0] for key in self.terms.seen}
            active.update(row[0] for row in self.terms.last.values())
            active.update(req.p for req in self.requests.values())
            for scope in list(self.terms.epochs):
                if scope in active:
                    self.refresh_scope(scope)
                else:
                    self.terms.epochs.pop(scope)
                    self.store.cache.pop(scope, None)
            for scope in self.memory.prune():
                self.store.cache.pop(scope, None)
            if self.store.db is not self.memory.db:
                self.store.prune()
            self.next_prune = now + 60
        if self.worker and not self.worker.is_alive():
            self.worker = None
            outcome = self.finished
            self.finished = None
            if self.enabled and not self.abort.is_set():
                if isinstance(outcome, tuple) and not self.gate():
                    ok = self.store.publish(*outcome)
                    self.status = "已评估" if ok else "样本已变更"
                else:
                    self.status = outcome if isinstance(outcome, str) else "等待空闲"
        if self.enabled and not self.worker and now >= self.next_check:
            self.next_check = now + 3
            due = self.store.due()
            if not due:
                self.status = "等待新样本"
            elif blocked := self.gate():
                self.status = blocked
            else:
                self.abort = Event()
                self.status = "低优先级训练中"
                self.worker = Thread(
                    target=self._fit,
                    args=(self.prepare_fit(due[0]), self.abort),
                    daemon=True,
                )
                self.worker.start()
        return self.status

    def command(self, action, p, py=None):
        self.abort.set()
        self.requests.clear()
        self.terms = self.terms_type(self.skip_join)
        changed = True
        if action == "rollback":
            changed = bool(self.store.rollback(p))
        elif action == "clear":
            db = self.memory.db
            with join_write(db):
                if not db.in_transaction:
                    db.execute("BEGIN IMMEDIATE")
                self.store.clear(p, py)
                db.execute(
                    "DELETE FROM echo_habits WHERE scope=? AND (? IS NULL OR py=?)",
                    (p, py, py),
                )
                # revoke invalidates scopes with deleted events. A model-only
                # clear must also reject pending selections in other windows.
                removed = 0 if py else self.memory.revoke(project=p, source=AUTO)
                if not removed:
                    invalidate_learning(db, p)
        self.next_check = 0
        return changed

    def stop(self):
        self.abort.set()
        if self.worker:
            self.worker.join(2)
