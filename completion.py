"""Bounded continuation filtering and dictionary-aware cuts. Scores are log probabilities."""

import math

MODES = ("自适应", "精简", "均衡", "积极")
# Surprisal ceilings (nats), not measured accuracy. Shorter modes use a smaller budget.
POLICIES = {"精简": (2.8, 2.3, 4), "均衡": (3.9, 2.75, 8), "积极": (4.5, 3.45, 8)}
PARTICLES = "吧吗呀啊呢哦嘛哟啦耶呗哈"
DANGLING = "的和与或但在把将很更让从到怎什因虽如被这那"


def boundaries(text, known):
    """Highest-scoring segmentation of <=8 generated characters; singles are always valid."""
    best = [(0.0, ())]
    for end in range(1, len(text) + 1):
        choices = []
        for start in range(max(0, end - 6), end):
            width = end - start
            strength = known.get(text[start:end])
            if width > 1 and strength is None:
                continue
            # Prefer established words to loose strings of single characters.
            gain = (
                0 if width == 1 else (width - 1) * (0.75 + min(strength, 1000) / 1000)
            )
            old, cuts = best[start]
            choices.append((old + gain, cuts + (end,)))
        best.append(max(choices))
    return best[-1][1]


def segment(word, suffix, logs, known=None, mode="均衡"):
    known = known or {}
    ceiling, pair, budget = POLICIES.get(mode, POLICIES["均衡"])
    cuts = boundaries(suffix, known)
    stop = 0
    for i, (ch, prob) in enumerate(zip(suffix, logs)):
        if i >= budget or not math.isfinite(prob) or prob > 0 or -prob > ceiling:
            break
        if i and -(logs[i - 1] + prob) > 2 * pair:
            break
        if (
            i
            and ch == suffix[i - 1]
            and (ch in PARTICLES or suffix[:i].endswith(ch * 2))
        ):
            break
        head = suffix[: i + 1]
        if any(head[-k:] == head[-2 * k : -k] for k in range(2, len(head) // 2 + 1)):
            break
        if ch in PARTICLES and (i == 0 or i in cuts):
            if -prob < 2.6:
                stop = i + 1
            break
        if i + 1 in cuts:
            stop = i + 1
    # Avoid clipping a known word at the confidence limit. Don't end on an unfinished link.
    while stop:
        start = max((c for c in cuts if c < stop), default=0)
        last = suffix[start:stop]
        if last in (
            "我们",
            "你们",
            "他们",
            "因为",
            "但是",
            "如果",
            "以及",
            "然后",
            "一个",
            "这个",
            "那个",
        ) or (len(last) == 1 and (last in DANGLING or (start == 0 and -logs[0] > 2.8))):
            stop = start
        else:
            break
    kept = suffix[:stop]
    if not kept:
        return (word,)
    if stop <= 3 or mode == "精简":
        return word, kept
    # Each remaining segment must be a usable unit. Avoid splitting off a modal particle.
    candidates = [
        i
        for i in cuts
        if 2 <= i <= stop - 2 and kept[i - 1] not in "的把与和将让被很在"
    ]
    if not candidates:
        return word, kept
    split = max(candidates, key=lambda i: -logs[i] - 0.55 * abs(i - stop / 2))
    return word, kept[:split], kept[split:]


class Preferences:
    """Session only. No text contexts or histories are retained."""

    def __init__(self):
        self.lengths = {}
        self.penalties = {}

    def observe(self, project, accepted, offered):
        if not 1 <= accepted <= offered or offered < 2:
            return
        recent = self.lengths.setdefault(project, [])
        recent.append((accepted - 1) / (offered - 1))
        del recent[:-16]

    def mode(self, project, choice):
        if choice != "自适应":
            return choice
        recent = self.lengths.get(project, [])
        if len(recent) < 5:
            return "均衡"
        avg = sum(recent) / len(recent)
        return "精简" if avg < 0.3 else "积极" if avg > 0.8 else "均衡"

    def reduce(self, project, py, word):
        key = (project, py, word)
        self.penalties[key] = min(10, self.penalties.get(key, 0) + 3)

    def apply(self, project, py, words, weights):
        return {
            word: weights.get(word, 0) - self.penalties.get((project, py, word), 0)
            for word in words
        }

    def reset(self, project):
        self.lengths.pop(project, None)
        self.penalties = {k: v for k, v in self.penalties.items() if k[0] != project}
