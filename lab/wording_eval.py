"""Exhaustive fixed-vocabulary practice checks. Not a real-user hit rate."""

from collections import Counter
from itertools import combinations, permutations

from wording import EXPRESSIONS, Wording


def run():
    results = Counter()
    model = Wording()
    scope = model.scope("临时项目", "合成对象")
    elsewhere = model.scope("临时项目", "另一个对象")

    def select(word, n):
        for _ in range(n):
            assert model.learn(scope, word)

    for prefix, endings in EXPRESSIONS:
        for old, new in permutations(endings, 2):
            for repeats in (3, 4, 5, 10):
                model.rows.clear()
                select(prefix + old, repeats)
                assert model.suggest(scope, prefix).word == prefix + old
                select(prefix + new, 3)
                assert model.suggest(scope, prefix).word == prefix + new
                assert model.suggest(elsewhere, prefix) is None
                results["learned_new_by_3"] += 1
                model.rows.clear()
                select(prefix + old, repeats)
                for _ in range(2):
                    select(prefix + new, 1)
                    hint = model.suggest(scope, prefix)
                    results["before_change_confirmed"] += 1
                    if hint:
                        results["still_suggests_old"] += int(hint.word == prefix + old)
                model.rows.clear()
                select(prefix + old, repeats)
                select(prefix + new, 1)
                for _ in range(3):
                    select(prefix + old, 1)
                    results["return_to_old"] += 1
                    hint = model.suggest(scope, prefix)
                    if hint and hint.word == prefix + old:
                        results["restored"] += 1

    for family in (("谢谢", "感谢", "麻烦", "辛苦"), ("知道", "收到", "明白")):

        def variant(prefix, polite):
            if prefix in ("谢谢", "感谢"):
                return prefix + ("您" if polite else "你")
            if prefix in ("辛苦", "麻烦"):
                return prefix + ("您了" if polite else "你了")
            return prefix + ("啦" if polite else "了")

        for held in family:
            for a, b in combinations((x for x in family if x != held), 2):
                for side in (True, False):
                    model.rows.clear()
                    select(variant(a, side), 3)
                    assert model.suggest(scope, held) is None
                    select(variant(b, side), 3)
                    hint = model.suggest(scope, held)
                    assert hint and hint.inferred and hint.word == variant(held, side)
                    assert model.suggest(elsewhere, held) is None
                    results["aligned_transfer"] += 1
                    select(variant(held, not side), 1)
                    assert model.suggest(scope, held) is None
                    results["one_local_vote_blocks_transfer"] += 1
                    model.rows.clear()
                    select(variant(a, side), 3)
                    select(variant(b, not side), 3)
                    assert model.suggest(scope, held) is None
                    results["disagreement_abstains"] += 1
    return results


def patterns():
    """Hold one verb out; vary the two teachers and their agreement."""
    frames = ("我先", "帮我", "你先", "我再")
    verbs = "看问查找想改"
    counts = Counter()
    model = Wording()
    scope = model.scope("试打", "示例")

    def phrase(frame, verb, once):
        return frame + verb + ("一下" if once else verb)

    def teach(frame, verb, once, times=3):
        for _ in range(times):
            assert model.learn(scope, phrase(frame, verb, once))

    for frame, other in zip(frames, frames[1:] + frames[:1], strict=True):
        for held in verbs:
            prefix = frame + held
            for a, b in combinations(verbs.replace(held, ""), 2):
                for once in (True, False):
                    model.rows.clear()
                    teach(frame, a, once)
                    teach(other, b, once)
                    assert model.suggest(scope, prefix) is None
                    counts["isolated_frames"] += 1
                    teach(frame, b, once)
                    hint = model.suggest(scope, prefix)
                    assert (
                        hint
                        and hint.inferred
                        and hint.word == phrase(frame, held, once)
                    )
                    counts["patterns_inferred"] += 1
                    teach(frame, held, not once, 1)
                    assert model.suggest(scope, prefix) is None
                    counts["patterns_vetoed"] += 1
                    teach(frame, held, not once, 2)
                    hint = model.suggest(scope, prefix)
                    assert (
                        hint
                        and not hint.inferred
                        and hint.word == phrase(frame, held, not once)
                    )
                    counts["patterns_relearned"] += 1
                    model.rows.clear()
                    teach(frame, a, once)
                    teach(frame, b, not once)
                    assert model.suggest(scope, prefix) is None
                    counts["patterns_abstained"] += 1
    return counts


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    for label, n in sorted((run() + patterns()).items()):
        print(label, n)
