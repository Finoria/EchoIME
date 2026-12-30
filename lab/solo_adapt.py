"""Volatile feedback and ranking samples for the independent Windows trial."""

import re
import sqlite3
from collections import OrderedDict, deque
from dataclasses import dataclass, field

from activity import Activity
from adapt import BATCH, MIN_ROWS, Store
from feedback import Profile
from lab.solo_terms import NAME_STARTS, common_phrase
from learning import Learning, Terms
from wording import EXPRESSION_IDS, EXPRESSIONS, vote


class ModelParts(tuple):
    """Mark model output so imported text and explicit memory always win."""


@dataclass
class Vote:
    accepted: bool = False
    partial: bool = False
    full: bool = False
    shortened: bool = False


@dataclass
class Offer:
    seq: str
    scope: str
    app: str
    offered: bool = False
    counted: bool = False
    vote: Vote = field(default_factory=Vote)
    first: int = 0
    second: int = 0
    displayed: dict = field(default_factory=dict)
    commit: tuple | None = None
    consumed: bool = False


class SessionPace(Activity):
    """Consume only confirmed clients' numeric offer/commit signals, without daily totals."""

    def __init__(self):
        super().__init__()
        self.history = OrderedDict()
        self.preferences = OrderedDict()

    def candidate(self, h, seq, stage, words):
        item = self.sessions.get(h)
        if not item or item.seq != seq or item.consumed or stage not in ("D", "R", "F"):
            return
        # Only numeric slots and built-in IDs. Never copy the candidate list.
        item.displayed[stage] = {
            i: EXPRESSION_IDS[word]
            for i, word in enumerate(words[:18])
            if word in EXPRESSION_IDS
        }

    def chosen(self, h, seq, code, app):
        item = self.sessions.get(h)
        if (
            not item
            or item.seq != seq
            or item.app != app.lower()
            or item.consumed
            or code == "#O"
        ):
            return
        # Native clients send a whole-word commit before the exact selection.
        m = re.fullmatch(r"#([01]),([34]),0", code)
        if not m or item.commit is not None:
            item.consumed = True
            item.displayed.clear()
            return
        item.commit = (int(m[1]), int(m[2]))

    def selected(self, h, seq, code, app):
        item = self.sessions.get(h)
        if not item or item.seq != seq or item.app != app.lower() or item.consumed:
            return
        item.consumed = True
        displayed, item.displayed = item.displayed, {}
        m = re.fullmatch(r"!([DRF])([0-9]|1[0-7])", code)
        if not m or not item.commit:
            return
        slot = int(m[2])
        choice = displayed.get(m[1], {}).get(slot)
        if choice is None:
            return
        group, index = choice
        prefix, endings = EXPRESSIONS[group]
        if item.commit != (int(slot != 0), len(prefix + endings[index])):
            return
        groups = self.preferences.setdefault(item.scope, {})
        self.preferences.move_to_end(item.scope)
        if len(self.preferences) > 128:
            self.preferences.popitem(last=False)
        scores = groups.setdefault(group, [0] * len(endings))
        vote(scores, index)

    def personalize(self, h, seq, parts):
        item = self.sessions.get(h)
        if (
            not item
            or item.seq != seq
            or not isinstance(parts, ModelParts)
            or len(parts) != 2
        ):
            return parts
        for group, scores in self.preferences.get(item.scope, {}).items():
            prefix, endings = EXPRESSIONS[group]
            if parts[0] == prefix and parts[1] in endings and max(scores) >= 3:
                return prefix, endings[scores.index(max(scores))]
        return parts

    def clear_expressions(self, scope=None):
        if scope is None:
            self.preferences.clear()
        else:
            self.preferences.pop(scope, None)

    def begin_scope(self, h, seq, scope, app):
        self.sessions[h] = Offer(seq, scope, app.lower())

    def segments(self, h, seq, parts):
        # Only two short, all-Han segments have an unambiguous numeric
        # receipt. Never retain the text, or shorten a single intact phrase.
        item = self.sessions.get(h)
        if not item or item.seq != seq or item.offered or len(parts) != 3:
            return parts
        _, first, second = parts
        if not (first and second and re.fullmatch(r"[㐀-鿿]{2,8}", first + second)):
            return parts
        recent = list(self.history.get(item.scope, ()))
        partial = sum(v.partial for v in recent)
        full = sum(v.full for v in recent)
        # After two short offers let the user try both again. A full
        # acceptance immediately restores the complete suggestion.
        # Single-segment suggestions do not restart the two-offer limit.
        relevant = [v for v in recent if v.partial or v.full or v.shortened]
        last_choice = next((v for v in reversed(relevant) if not v.shortened), None)
        if (
            partial >= 3
            and partial >= 3 * full
            and not all(v.shortened for v in relevant[-2:])
            and last_choice is not None
            and last_choice.partial
        ):
            item.vote.shortened = True
            return parts[:2]
        item.first, item.second = len(first), len(second)
        return parts

    def record_scope(self, h, seq, code, app):
        item = self.sessions.get(h)
        if not item or item.seq != seq or item.app != app.lower():
            return
        if code == "#O":
            item.offered = True
            return
        m = re.fullmatch(r"#([012]),([0-9]{1,3}),([0-9]{1,3})", code)
        if not item.offered or not m:
            return
        kind, han, extra = map(int, m.groups())
        if not 0 < han <= 384 or extra > han or (kind == 2 and not extra):
            return
        if kind == 1 or (kind == 2 and han != extra):
            return
        if item.vote.accepted:
            if item.vote.partial and kind == 2 and extra == item.second:
                item.vote.partial = False
                item.vote.full = True
            return
        if item.counted and kind != 2:
            return
        if extra and item.second:
            if extra not in (item.first, item.first + item.second):
                return
            item.vote.partial = extra == item.first
            item.vote.full = not item.vote.partial
        # A first Tab can be followed by two more. Update a single
        # outstanding observation instead of counting each segment.
        item.vote.accepted = bool(extra)
        if not item.counted:
            item.counted = True
            self.history.setdefault(item.scope, deque(maxlen=8)).append(item.vote)
            self.history.move_to_end(item.scope)
            if len(self.history) > 128:
                self.history.popitem(last=False)

    def pace(self, scope, defer=False):
        p = Profile(
            ("采纳" if x.accepted else "跳过", "", "", "", 2)
            for x in self.history.get(scope, ())
        )
        return p.pace("自适应", defer_allowed=defer)

    def discard(self, scope=None):
        self.clear_expressions(scope)
        self.reset_sessions()
        if scope is None:
            self.history.clear()
        else:
            self.history.pop(scope, None)


@dataclass(frozen=True)
class ModelInfo:
    enabled: bool
    active: bool
    samples: int
    remaining: int
    report: dict
    rollback_rev: int | None


class RepeatedInitial(list):
    """ABA could be a name, or the beginning of AB followed by AB."""

    pair_stamp = None


class TrialTerms(Terms):
    """Only extend provisional evidence, never retract a stored short name."""

    surnames = NAME_STARTS | {"楚"}
    compound = (
        "欧阳",
        "司马",
        "上官",
        "诸葛",
        "慕容",
        "夏侯",
        "皇甫",
        "令狐",
        "尉迟",
        "公孙",
        "宇文",
        "司徒",
        "南宫",
        "闻人",
    )

    def extend(self, chain, item):
        # Function words delimit individually spelled sequences, but a
        # whole-word selection must still take the ordinary receipt path.
        if len(item[1]) == 1 and item[1] in "的了着过吗呢吧啊呀":
            return []
        if len(item[1]) != 1 or any(len(t[1]) != 1 for t in chain):
            return super().extend(chain, item)
        chain = (chain + [item])[-8:]
        # Repeated names can arrive without a separator. Compare spelling
        # and characters, since the selected candidate slot may have moved.
        sequence = [t[:2] for t in chain]
        for n in (4, 3, 2):
            if len(sequence) >= 2 * n and sequence[-2 * n : -n] == sequence[-n:]:
                return chain[-n:]
        if len(chain) == 3 and sequence[0] == sequence[2]:
            return RepeatedInitial(chain)
        return chain

    @staticmethod
    def join_key(project, parts):
        return project, "".join(t[0] for t in parts), "".join(t[1] for t in parts)

    def suffixes(self, chain, project, prev):
        if len(chain) == 2 and prev and isinstance(prev[3], RepeatedInitial):
            # The fourth letter resolved ABA as AB + AB. Restore only the
            # original timestamp, keeping the normal repeat interval intact.
            earlier = prev[3]
            triple = self.join_key(project, earlier)
            if self.seen.get(triple) == (prev[1], 1):
                del self.seen[triple]
            if earlier.pair_stamp is not None:
                self.seen.setdefault(
                    self.join_key(project, chain), (earlier.pair_stamp, 1)
                )
        if len(chain) < 3 or any(len(part[1]) != 1 for part in chain):
            return super().suffixes(chain, project, prev)
        # Do not consume the first occurrence while the user is typing
        # another copy. The complete repetition is handled in extend().
        for n in (3, 4):
            if n < len(chain) < 2 * n and all(
                a[:2] == b[:2] for a, b in zip(chain, chain[n:])
            ):
                return ()
        if len(chain) > 4:
            chain = chain[-4:]
        text = "".join(part[1] for part in chain)
        size = len(chain)
        if (
            size == 4
            and not text.startswith(self.compound)
            and (text[1] in self.surnames or text[0] not in self.surnames)
        ):
            size = 3
        if size == 3 and text[-3] not in self.surnames and text[-2] in self.surnames:
            return (2,)
        # If this is the very next contiguous character, the prefix was
        # part of this occurrence, not a standalone repetition.
        parts = chain[-size:-1]
        prefix = self.join_key(project, parts)
        if self.seen.get(prefix) == (prev[1], 1):
            if isinstance(chain, RepeatedInitial):
                chain.pair_stamp = prev[1]
            del self.seen[prefix]
        return (size,)


@dataclass(frozen=True)
class FieldName:
    scope: str
    py: str
    word: str
    level = "仅姓名栏"

    @property
    def key(self):
        return self.scope, self.py, self.word


# Short scheduling, transport and ongoing-action phrases can start with
# surnames. Apply only to automatic joins, never to explicitly entered names.
EVERYDAY_JOIN = re.compile(
    r"周[一二三四五六日天末][见早晚到走回去来]"
    r"|(?:今早|今晚|明早|明晚|昨晚|下周|下月)[见到走开回去来]"
    r"|(?:高铁|动车|火车|地铁|公交|客运|铁路|长途|汽车|换乘|轻轨)站"
)


class TrialLearning(Learning):
    """Own a separate named RAM database, accessible only to this process."""

    shown_limit = 60
    terms_type = TrialTerms

    def _accept(self, h, req, word, index, shown, stage, now):
        if index >= 18:
            # Extra pages contain literal single characters only. Never turn
            # these unscored additions into personal ranking samples.
            if (
                self.names
                and stage in ("R", "F")
                and req.full
                and len(word) == 1
                and req.py in self.readings.get(word, ())
            ):
                self.terms.select(h, req, word, index, self.memory, now)
            else:
                self.terms.last.pop(h, None)
            return
        super()._accept(h, req, word, index, shown[:18], stage, now)

    def skip_join(self, chain, word):
        if not self.strengths:
            return False
        # Query only the installed dictionary, on the broker thread. A common
        # four-character phrase also rules out its sliding three-letter suffix.
        text = "".join(part[1] for part in chain)[-4:]
        weights = self.strengths(text)
        # In a repeated greeting, don't turn the second copy of a
        # surname-like character into the start of an unrelated name.
        if len(text) == 3 and text[0] == text[1] and weights.get(text[:2], 0) >= 900:
            return True
        if word.endswith(("先生", "女士", "老师", "同学", "医生", "教授", "经理")):
            return True
        if EVERYDAY_JOIN.fullmatch(word):
            return True
        if (
            len(word) == 3
            and word.endswith("中")
            and word[0] not in TrialTerms.surnames
            and weights.get(word[:2], 0) >= 750
        ):
            return True
        if common_phrase(word, weights):
            return True
        if len(word) == 3 and (
            (weights.get(word[:2], 0) >= 900 and weights.get(word, 0) >= 550)
            or (
                word[0] not in TrialTerms.surnames
                and weights.get(word[:2], 0) >= 750
                and weights.get(word[1:], 0) >= 900
            )
        ):
            return True
        if len(text) == 4 and (
            common_phrase(text, weights)
            or (
                not text.startswith(TrialTerms.compound)
                and min(weights.get(text[:2], 0), weights.get(text[2:], 0)) >= 700
            )
        ):
            return True
        return len(word) == 3 and weights.get(word, 0) >= 600

    def __init__(self, memory, *, strengths=None, readings=None, **kwargs):
        self.field_names = {}
        self.readings = readings or {}
        self.strengths = strengths
        samples = sqlite3.connect(":memory:")
        try:
            samples.execute("PRAGMA temp_store=MEMORY")
            # Store's normal deletion trigger expects an events table.
            # Real word deletions are handled by the trial scope explicitly.
            samples.execute("CREATE TABLE events(project TEXT,py TEXT)")
            super().__init__(memory, None, sample_db=samples, **kwargs)
            self.store.extended = True
        except BaseException:
            samples.close()
            raise

    def begin(self, h, seq, app, p, q, before):
        if getattr(q, "field_only", False):
            self.forget_connection(h)
            return None
        req = super().begin(h, seq, app, p, q, before)
        if req:
            req.repairs = getattr(q, "repairs", ())
            req.sentence = getattr(q, "sentence", False)
        return req

    def shown(self, h, seq, stage, words):
        req = self.requests.get(h)
        if req and req.repairs:
            # Preserve the displayed indices but make typo selections ineligible
            # for receipts, name learning and ranking samples.
            # Worker-only sentence alternatives have no literal receipt either.
            words = [
                ""
                if w in req.repairs or (req.sentence and i == 1 and w not in req.words)
                else w
                for i, w in enumerate(words)
            ]
        super().shown(h, seq, stage, words)

    def model_info(self, scope):
        # Read only counters on the broker thread. No model keys or samples in Tk.
        count, rev, active, report = self.store.info(scope)
        row = self.store.db.execute(
            """SELECT backup!='{}', (SELECT count(*) FROM choices
            WHERE p=m.p AND id>m.checked) FROM personal m WHERE p=?""",
            (scope,),
        ).fetchone()
        backup, fresh = row or (False, 0)
        return ModelInfo(
            self.enabled,
            active,
            count,
            max(0, MIN_ROWS - count, BATCH - fresh),
            report,
            rev if self.enabled and active and backup else None,
        )

    def rollback_model(self, scope, revision):
        if type(revision) is not int or self.model_info(scope).rollback_rev != revision:
            raise ValueError("上一版不可用或模型已更新，请刷新后重试。")
        # A concurrent fit for this scope cannot publish against the old revision.
        if not self.store.rollback(scope):
            raise ValueError("无法回退，请刷新后重试。")

    def prepare_fit(self, p):
        # Copy only this scope's bounded rows on the sole SQLite owner.
        # Decoding and fitting run on the worker without any table locks.
        snapshot = Store.read_snapshot(self.store.db, p)
        return lambda: Store.decode_snapshot(*snapshot)

    def discard(self, scope=None):
        self.abort.set()
        # Release even an in-flight copy of the samples before returning.
        if self.worker:
            self.worker.join()
        self.finished = None
        self.requests.clear()
        if scope is None:
            with self.store.db:
                self.store.db.execute("DELETE FROM personal")
                self.store.db.execute("DELETE FROM choices")
            self.store.cache.clear()
        else:
            self.store.clear(scope)
        self.next_check = 0

    def configure(self, enabled, names):
        if self.enabled and not enabled:
            self.discard()
        super().configure(enabled, names)

    def stop(self):
        self.field_names.clear()
        super().stop()
        self.finished = None
        self.store.cache.clear()
        self.requests.clear()
        self.store.db.close()
