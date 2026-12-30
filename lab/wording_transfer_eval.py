"""Synthetic check of openings outside the four training frames."""

from collections import Counter
from statistics import median, quantiles
from time import perf_counter

from cassotis import Dictionary, Model
from completion import segment
from lab.wording_follow_eval import ONCE, REPEAT, SKIP
from wording import SOURCES, Wording
from wording_follow import ending_supported, match_action, match_clause

# These openings and action combinations are distinct from the development probes.
OPENINGS = {
    "我": ("我也想", "我还得", "我顺便", "我也可以", "等会儿我去", "好的，我准备"),
    "你": ("你不妨", "你也来", "请你再", "麻烦你顺便", "一会儿你去", "这样吧，你可以"),
}
UNRELATED = (
    "他们来",
    "请他",
    "我没想",
    "我不想",
    "你不用",
    "你别去",
    "你不要",
    "他叫我来",
    "你让我来",
    "我让你去",
    "如果我能",
    "小李说你来",
    "密码，我来",
    "API_KEY，请你",
    "我先",
    "我再",
    "你先",
    "帮我",
)


def run():
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    prefs = Wording()
    scopes = [prefs.scope("合成", name) for name in ("甲", "乙")]
    for actor, frames in SOURCES.items():
        for i, scope in enumerate(scopes):
            side = i if actor == "我" else 1 - i
            for frame, verb in zip(frames, ("看", "问"), strict=True):
                for _ in range(3):
                    assert prefs.learn(scope, frame + verb + (verb, "一下")[side])
    before = repr(prefs.rows)
    model, lex = Model(), Dictionary()
    clock = []
    try:
        for name, actions, sides in (
            ("repeat", REPEAT, [0]),
            ("once", ONCE, [1]),
            ("controls", SKIP, [0, 1]),
        ):
            stats, mistakes, examples = Counter(), [], []
            for actor, openings in OPENINGS.items():
                for opening in openings:
                    for action in actions:
                        text = opening + action
                        assert not match_action(text)
                        for target in sides:
                            stats["pairs"] += 1
                            matched = match_clause(text)
                            if not matched:
                                continue
                            speaker, pair = matched
                            assert speaker == actor and pair[1] == action, (
                                text,
                                matched,
                            )
                            scope = scopes[target if speaker == "我" else 1 - target]
                            side = prefs.shared_side(scope, speaker, pair[1])
                            assert side == target
                            now = perf_counter()
                            ok = ending_supported(model, *pair, side)
                            clock.append(1000 * (perf_counter() - now))
                            if not ok:
                                continue
                            stats["passed"] += 1
                            suffix = (action, "一下")[side]
                            pred, scores = model.predict("", text)
                            parts = segment(text, pred, scores, lex.strengths(pred))
                            if len(parts) > 1 and parts[1] == suffix:
                                stats["duplicate"] += 1
                                continue
                            stats["extra"] += 1
                            if len(parts) < 2 or not parts[1]:
                                stats["no_tab"] += 1
                            elif parts[1].startswith(suffix):
                                stats["shorter"] += 1
                            else:
                                stats["different"] += 1
                            if name == "controls":
                                mistakes.append(text + suffix)
                            elif len(examples) < 4:
                                examples.append((text, suffix, parts[1:2]))
            assert stats["passed"] == stats["duplicate"] + stats["extra"]
            assert (
                stats["extra"]
                == stats["no_tab"] + stats["shorter"] + stats["different"]
            )
            print(name, dict(stats), mistakes or examples, flush=True)
        refused = [lead + act for lead in UNRELATED for act in REPEAT + ONCE]
        assert all(match_clause(text) is None for text in refused)
        assert before == repr(prefs.rows)
        print("unrelated or reserved openings skipped", len(refused))
        print(
            "score calls",
            len(clock),
            "ms p50 / p95",
            round(median(clock), 2),
            round(quantiles(clock, n=100)[94], 2),
        )
    finally:
        model.close()
        lex.close()


if __name__ == "__main__":
    run()
