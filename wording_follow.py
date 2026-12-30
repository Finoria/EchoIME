"""Read-only suggestions after a preview selection, without learning new text."""

import re
import sqlite3
from concurrent.futures import CancelledError
from math import isfinite
from time import monotonic
from weakref import ref

from sensitive import INPUT, detection_text
from wording import FRAMES, VERBS

# Match the whole last clause, not a substring of a negation, quotation or
# second speaker's instruction. A long unbroken clause is deliberately skipped.
_BOUNDARY = re.compile(r"[，。！？；,!?;\n]")
_LEAD = re.compile(
    r"(?:今天|明天|现在|这次|回头|待会儿?|等会儿?|一会儿?)?"
    r"(?:(?P<actor>[我你])(?:也|就|还)?(?:来|去|想|得|能|要|再|可以|打算|准备|顺便|不妨)"
    r"|(?:麻烦你|请你|请先)(?:也|再|顺便)?)"
)
_INCOMPLETE = frozenset(
    [
        "也",
        "就",
        "能",
        "会",
        "想要",
        "希望",
        "准备",
        "计划",
        "打算",
        "帮",
        "帮忙",
        "需要",
        "顺便",
        "默认",
        "记得",
        "试着",
        "可以",
        "应该",
    ]
)


def _possible_action(action):
    return (
        re.fullmatch("[一-鿿]{1,2}", action)
        and not action.endswith(tuple("的一了过着地得呢吗吧啊下"))
        and not (len(action) == 2 and action[0] == action[1])
    )


def match_clause(text):
    """Return the actor and the last 3–4 chars for a different opening."""
    tail = text[-64:]
    if INPUT.search(detection_text(tail)):
        return None
    clause = _BOUNDARY.split(tail)[-1]
    # Reserve the four existing frames even when the trailing verb is
    # built in, ignored, or its own preview option is currently disabled.
    if (
        len(clause) > 12
        or any(frame in clause for frame in FRAMES)
        or _LEAD.fullmatch(clause)
    ):
        return None
    for n in (1, 2):
        lead, action = clause[:-n], clause[-n:]
        found = _LEAD.fullmatch(lead)
        if not found:
            continue
        if (
            not _possible_action(action)
            or action in _INCOMPLETE
            or action.startswith(tuple("先再不没别也又才还"))
            or clause.endswith(action * 2)
        ):
            return None
        return found["actor"] or "你", (lead[-2:], action)
    return None


def match_action(text):
    """Return only the last 3–4 characters. No segmentation of arbitrary history."""
    if INPUT.search(detection_text(text[-64:])):
        return None
    for n in (1, 2):
        frame, action = text[-n - 2 : -n], text[-n:]
        if frame not in FRAMES:
            continue
        if action in VERBS or not _possible_action(action):
            return None
        return frame, action
    return None


def ending_supported(backend, frame, action, side):
    """Two conditional log scores on the local Cassotis backend, no text cache."""
    try:
        scores = backend.score(frame + action, [action, "一下"])
        repeat, once = scores[action], scores["一下"]
        if not all(isfinite(value) and value <= 0 for value in (repeat, once)):
            return False
    except (AttributeError, KeyError, TypeError, ValueError, RuntimeError, OSError):
        return False
    # Single characters like 好 often repeat as adverbs, not as verbs.
    # A plausible alternative helps distinguish the two. Two-character verbs
    # like 确认 can take 一下 even when reduplication is very unlikely.
    if len(action) == 1:
        return min(repeat, once) >= -5.5 and (repeat, once)[side] >= -3.2
    if side == 1:
        return once >= -2.5
    return repeat >= -3.2 and once >= -4.2 and once - repeat <= 2.0


def _check(engine, version, pair, side):
    # Always run behind ordinary completion on its existing serial worker.
    if engine.version != version or engine.model is None:
        return False
    return ending_supported(engine.model, *pair, side) and engine.version == version


class Followup:
    """One post-selection check. No saved text, per-word scores or extra model."""

    def __init__(self, view):
        self.view = view
        self.app = view.app
        self.timer = self.future = self.origin = None
        self.worker = None
        self.shown = False
        self.deadline = 0

    def cancel(self, *_):
        self.origin = self.worker = None
        if self.timer is not None:
            self.app.r.after_cancel(self.timer)
            self.timer = None
        if self.future is not None:
            self.future.cancel()
            self.future = None
        if self.shown:
            self.shown = False
            self.view.quick.configure(text="")
            self.view.quick.pack_forget()

    def _candidate(self):
        v, a = self.view, self.app
        if (
            not v.enabled.get()
            or not (v.new_actions.get() or v.transfer.get())
            or not a.follow.get()
            or a.demo
            or a.page
            or a.raw.get()
            or a.terms
            or v.offered
        ):
            return None
        if self.worker:
            backend, version = self.worker
            if (
                a.engine is None
                or a.engine is not backend()
                or a.engine.version != version
            ):
                return None
        scope = v.scope()
        if scope is None:
            return None
        text = a.result.get()
        pair = match_action(text) if v.new_actions.get() else None
        if pair:
            source, action = pair
            side = v.model.preferred_side(scope, source)
        else:
            clause = match_clause(text) if v.transfer.get() else None
            if clause is None:
                return None
            source, pair = clause
            action = pair[1]
            side = v.model.shared_side(scope, source, action)
        if side is None:
            return None
        suffix = (action, "一下")[side]
        if a.tails and a.tails[0] == suffix:
            return None
        try:
            stamp = a.memory_stamp()
        except sqlite3.Error:
            return None
        return (scope, source, side, stamp), pair, suffix

    def begin(self, stamp):
        self.cancel()
        if not stamp:
            return
        candidate = self._candidate()
        if candidate and candidate[0][-1] == stamp:
            # A write trace cancels even if the same text is restored. Only
            # scope, built-in frame or actor, form and version survive between ticks.
            self.origin = candidate[0]
            self.deadline = monotonic() + 0.8
            self.timer = self.app.r.after(1, self._poll)

    def _poll(self):
        self.timer = None
        a = self.app
        if not self.origin or monotonic() > self.deadline or not a.engine:
            return self.cancel()
        # An early pick may still have a standard Tab result on the way.
        if not a.poll and not a.job and (self.future is None or self.future.done()):
            candidate = self._candidate()
            if not candidate or candidate[0] != self.origin:
                return self.cancel()
            if self.future is None:
                try:
                    self.worker = (ref(a.engine), a.engine.version)
                    self.future = a.engine.pool.submit(
                        _check, a.engine, a.engine.version, candidate[1], self.origin[2]
                    )
                except RuntimeError:
                    return self.cancel()
            else:
                try:
                    if not self.future.result():
                        return self.cancel()
                except (CancelledError, RuntimeError, OSError, ValueError):
                    return self.cancel()
                self.future = None
                self.shown = True
                self.view.draw()
                return
        self.timer = a.r.after(10, self._poll)

    def suffix(self):
        if self.shown:
            candidate = self._candidate()
            if candidate and candidate[0] == self.origin:
                return candidate[2]
            self.cancel()
        return ""
