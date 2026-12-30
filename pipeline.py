"""Query construction shared by the lab and the Windows text service."""

from dataclasses import dataclass, field

import transfers
from extract import dialogue
from habits import boost
from layers import Layers
from memory import spelling
from recall import personal


@dataclass
class Query:
    spelling: str
    label: str
    words: list
    weights: dict
    tails: dict
    canonical: dict = field(default_factory=dict)


def query(
    dictionary,
    mem,
    project,
    raw,
    before,
    preferences=None,
    feedback=None,
    *,
    space="",
    speaker="",
    shared_habits=False,
    layers=None,
    trace=None,
):
    layers = layers or Layers.read(mem.db, project)
    if (
        space
        and not mem.db.execute(
            "SELECT 1 FROM echo_people WHERE project=? AND space=?", (project, space)
        ).fetchone()
    ):
        space = ""
    key = spelling(raw)
    typed = raw.strip().lower().replace("ü", "v").replace(" ", "'")
    base = dictionary.lookup(typed)
    if trace is not None:
        trace.mark(base, "基础词库")
    canonical = {}
    weights = (
        personal(dictionary, mem, project, key, typed, None if space else canonical)
        if layers.knowledge
        else {}
    )
    origins = {} if trace is not None else None
    if trace is not None:
        trace.mark(weights, "项目词库")
    extras = mem.lib.weights(
        project,
        key,
        before,
        speaker,
        knowledge=layers.knowledge,
        style=layers.style,
        origins=origins,
    )
    for w in sorted(extras, key=extras.get, reverse=True)[:12]:
        if trace is not None:
            trace.sources.setdefault(w, set()).update(origins[w])
        weights[w] = weights.get(w, 0) + extras[w]
    if layers.knowledge:
        shared = {} if trace is not None else None
        for w, full in transfers.lookup(
            mem, dictionary, project, key, typed, origins=shared
        ).items():
            if w not in weights:
                if trace is not None:
                    trace.mark([w], "项目" + shared[w])
                weights[w] = 4.6 if key == full else 3.9
                canonical.setdefault(w, full)
    if space and layers.contact:
        contact = {
            w: v + 1.5
            for w, v in personal(dictionary, mem, space, key, typed, canonical).items()
        }
        for w, v in mem.lib.weights(space, key, before, private=True).items():
            contact[w] = max(contact.get(w, 0), v + 1.5)
        if trace is not None:
            trace.mark(contact, "对象词库")
        weights = {**weights, **contact}
        weights = {w: weights[w] for w in [*contact, *weights]}
    # Never bury a personally selected name behind a beam of automatic compounds.
    words = list(dict.fromkeys(base[:3] + list(weights) + base[3:]))[:24]
    if shared_habits:
        previous = weights.copy() if trace is not None else None
        boost(mem, key, words, weights)
        if trace is not None:
            trace.mark(
                (w for w in words if previous.get(w, 0) != weights.get(w, 0)),
                "常用偏好",
            )
    if preferences:
        weights = preferences.apply(project, key, words, weights)
    if feedback:
        previous = weights
        weights = feedback(key, words, weights)
        if trace is not None:
            for w in words:
                delta = weights.get(w, 0) - previous.get(w, 0)
                if delta:
                    trace.mark([w], "反馈加权" if delta > 0 else "反馈降权")
    if trace is not None:
        trace.sources = {w: trace.sources.get(w, set()) for w in words}
    tails = (
        {w: t for w in words if (t := mem.lib.tail(project, w, before, speaker))}
        if layers.style
        else {}
    )
    return Query(key, dictionary.description(typed), words, weights, tails, canonical)


def feedback_for(mem, route, before, enabled, layers=None):
    if not enabled:
        return None
    layers = layers or Layers.read(mem.db, route.project)
    role = (route.role or dialogue(before)[0]) if layers.style else ""
    return mem.feedback.profile(route.project, role)


def pacing(choice, feedback, defer_allowed=False):
    if feedback is None:
        return "均衡" if choice == "自适应" else choice
    return feedback.pace(choice, defer_allowed=defer_allowed)


def adjusted(mem, project, before):
    role, _ = dialogue(before)
    return mem.feedback.profile(project, role).adjust
