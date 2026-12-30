"""Session-only, closed-vocabulary wording choices. No arbitrary text samples."""

from collections import OrderedDict
from dataclasses import dataclass
from hashlib import blake2b
from secrets import token_bytes

# These IDs are also the independent trial's existing receipt vocabulary.
EXPRESSIONS = (
    ("谢谢", ("你", "您")),
    ("感谢", ("你", "您")),
    ("麻烦", ("你了", "您了")),
    ("辛苦", ("了", "你了", "您了")),
    ("知道", ("了", "啦")),
    ("收到", ("了", "啦")),
    ("明白", ("了", "啦")),
)
EXPRESSION_IDS = {
    prefix + ending: (group, index)
    for group, (prefix, endings) in enumerate(EXPRESSIONS)
    for index, ending in enumerate(endings)
}

# Sentence patterns are exclusive to the typing preview. The standalone IME
# still uses the original receipt IDs and 3/4-character length checks.
FRAMES = ("我先", "帮我", "你先", "我再")
VERBS = ("看", "问", "查", "找", "想", "改")
PREVIEW = EXPRESSIONS + tuple(
    (frame + verb, (verb, "一下")) for frame in FRAMES for verb in VERBS
)
PREFIXES = {prefix: group for group, (prefix, _) in enumerate(PREVIEW)}
CHOICES = {
    prefix + ending: (group, index)
    for group, (prefix, endings) in enumerate(PREVIEW)
    for index, ending in enumerate(endings)
}
# During split input keep only a numeric ID for a proper built-in prefix.
PARTS = tuple(sorted({word[:i] for word in CHOICES for i in range(1, len(word))}))
PART_IDS = {part: i for i, part in enumerate(PARTS)}
MAX_LENGTH = max(map(len, CHOICES))

# The last two variants of each row express the same contrast within a
# family. Never mix a request like 帮我 with a statement like 我先.
PATTERNS = tuple(tuple(PREFIXES[frame + verb] for verb in VERBS) for frame in FRAMES)
FAMILIES = (range(4), range(4, len(EXPRESSIONS)), *PATTERNS)
RELATED = {group: family for family in FAMILIES for group in family}
# The new-opening option only borrows a form for *other* openings. Each
# original frame still controls its own suggestions and all learning.
SOURCES = {"我": ("我先", "我再"), "你": ("你先", "帮我")}


def vote(scores, chosen):
    """Bounded evidence. Contrary choices diminish the previous preference."""
    for i, value in enumerate(scores):
        scores[i] = min(5, value + 1) if i == chosen else max(0, value - 1)


@dataclass
class Evidence:
    scores: list[int]
    last: int

    def record(self, index):
        vote(self.scores, index)
        self.last = index

    @property
    def confident(self):
        # A recent contrary choice pauses the old hint immediately. Keep the
        # bounded scores so an accidental detour need not erase a stable habit.
        return self.scores[self.last] >= 3


@dataclass(frozen=True)
class Suggestion:
    group: int
    index: int
    sources: tuple[int, ...] = ()

    @property
    def inferred(self):
        return bool(self.sources)

    @property
    def word(self):
        prefix, endings = PREVIEW[self.group]
        return prefix + endings[self.index]


class Wording:
    """Count explicit choices, using related expressions only for unseen rows."""

    def __init__(self):
        self.rows = OrderedDict()
        self.key = token_bytes(16)

    def scope(self, project, space):
        def token(label):
            return blake2b(label.encode("utf-8"), key=self.key, digest_size=16).digest()

        return token(project), token(space)

    def forget_project(self, project):
        tag = self.scope(project, "")[0]
        for scope in list(self.rows):
            if scope[0] == tag:
                del self.rows[scope]

    def _visit(self, scope):
        groups = self.rows.setdefault(scope, {})
        self.rows.move_to_end(scope)
        if len(self.rows) > 128:
            self.rows.popitem(last=False)
        return groups

    def ignore(self, scope, prefix, paused=True):
        """None discards this row's votes and vetoes even a borrowed hint."""
        group = PREFIXES[prefix]
        if paused:
            self._visit(scope)[group] = None
        else:
            rows = self.rows.get(scope)
            if rows is not None and group in rows and rows[group] is None:
                del rows[group]
                if not rows:
                    del self.rows[scope]

    def learn(self, scope, word):
        identifier = CHOICES.get(word)
        if identifier is None:
            return False
        group, index = identifier
        groups = self._visit(scope)
        if group not in groups:
            groups[group] = Evidence([0] * len(PREVIEW[group][1]), index)
        if groups[group] is None:
            return False
        groups[group].record(index)
        return True

    def suggest(self, scope, prefix):
        group = PREFIXES.get(prefix)
        if group is None:
            return None
        rows = self.rows.get(scope, {})
        if group in rows:
            # Even one explicit contrary choice blocks borrowing from other rows.
            row = rows[group]
            if row and row.confident:
                return Suggestion(group, row.last)
            return None
        picked = self._consensus(rows, RELATED[group])
        if not picked:
            return None
        side, sources = picked
        return Suggestion(group, len(PREVIEW[group][1]) + side, sources)

    def preferred_side(self, scope, frame):
        """Borrow just the form (repeat or 一下), never learn a new action."""
        if frame not in FRAMES:
            return None
        picked = self._consensus(
            self.rows.get(scope, {}), PATTERNS[FRAMES.index(frame)]
        )
        return picked[0] + 2 if picked else None

    def shared_side(self, scope, actor, action=""):
        """Two distinct frames and two distinct verbs must independently agree."""
        if actor not in SOURCES:
            return None
        frames = SOURCES[actor]
        rows = self.rows.get(scope, {})
        for frame in frames:
            group = PREFIXES.get(frame + action)
            if group in rows and rows[group] is None:
                return None
        family = (g for frame in frames for g in PATTERNS[FRAMES.index(frame)])
        picked = self._consensus(rows, family)
        if not picked:
            return None
        side, sources = picked
        prefixes = [PREVIEW[g][0] for g in sources]
        if len({p[:-1] for p in prefixes}) < 2 or len({p[-1] for p in prefixes}) < 2:
            return None
        return side + 2

    @staticmethod
    def _consensus(rows, family):
        sources = []
        selected = None
        for other in family:
            row = rows.get(other)
            if row is None:
                continue
            if not row.confident:
                return None
            side = row.last - len(row.scores)
            # The neutral 辛苦了 and any disagreement suppress transfer.
            if side < -2 or (selected is not None and side != selected):
                return None
            selected = side
            sources.append(other)
        if len(sources) < 2:
            return None
        return selected, tuple(sources)
