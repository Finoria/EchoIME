"""Optional synthetic evaluation policy. No model, service or corpus side effects."""

from lab.expand import splits

# Score units include phrase/right-context adjustments, not probabilities.
LEAD_MARGIN = 1.25
POLICY = "prefix-1.25-v3"


def extra_words(pool, key, words):
    """Append only the alternate parse. Never replace a previously admitted term."""
    head, tail = key[:-2], key[-2:]
    if len(words) >= 192 or tail not in ("zh", "ch", "sh"):
        return []
    syllables = pool.lex.decoder.syllables
    if head not in syllables:
        return []
    paths = splits(key, syllables)
    alternate = (head, *tail)
    if (head, tail) not in paths or alternate in paths:
        return []
    known = set(words)
    return [w for w in pool.lookup_paths([alternate]) if w not in known][:min(12, 192 - len(words))]


def insert_best(order, extras, values):
    """Preserve all original relative positions. Offer at most one challenge on page one."""
    new = sorted(extras, key=values.get, reverse=True)
    gap = values[new[0]] - values[order[0]]
    slot = 0 if gap >= LEAD_MARGIN else (1 if gap >= -LEAD_MARGIN else 6)
    # A plausible extension follows its visible prefix. In particular, a word
    # in slot six should not disappear off the page behind its own extension.
    prefix = new[0][:-1]
    if slot and gap >= -2 * LEAD_MARGIN and prefix in order[:6]:
        slot = order.index(prefix) + 1
    result = list(order)
    result.insert(slot, new[0])
    later = max(6, slot + 1)
    if len(result) >= later:
        result[later:later] = new[1:3]
    return result


def challenge(engine, key, before, after, q, order, scores):
    if (not order or not before.strip() or q is None or q.weights or q.tails
            or q.canonical or "纠错" in q.label):
        return order
    extras = extra_words(engine.expansion, key, order)
    if not extras or engine.interrupted():
        return order
    # Do not let a different batch affect the original scores, including near ties.
    panel = [order[0], *extras]
    raw = engine.model.score(before, panel)
    values = {word: raw[word] / len(word) for word in panel}
    endings = [after[:4]] if after else ["，", "。"]
    weak = engine.rescore(before, panel, endings, raw, values, 0.85 if after else 0.4)
    engine.phrase_bonus(before, after, panel, values, weak)
    result = insert_best(order, extras, values)
    scores.update({word: raw[word] for word in extras if word in result})
    return result


def factory():
    # Import only after the evaluator has set its empty profile and program directory.
    from lab.solo import Solo

    class GuardedSolo(Solo):
        def rank_candidates(self, key, before, after, baseline=False, q=None):
            order, scores = super().rank_candidates(key, before, after, baseline, q)
            if not baseline:
                order = challenge(self, key, before, after, q, order, scores)
            return order, scores

    return GuardedSolo()
