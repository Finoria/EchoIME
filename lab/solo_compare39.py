"""Replay synthetic inputs through the trial joiner and technical ranking."""

import os
from types import SimpleNamespace
from unittest.mock import patch

from lab.build_solo import DATA


def joins(s, folder):
    from lab.solo_adapt import TrialLearning
    from learning import Terms
    from memory import Memory

    memory = Memory(":memory:")
    trial = TrialLearning(memory, strengths=s.lex.strengths)
    try:
        for name in ("names", "phrases", "phrase_check", "phrase_unseen", "ordinary39"):
            records = [[], []]
            for row in (folder / (name + ".txt")).read_text("utf8").splitlines():
                word, *sounds = row.split()
                choices = []
                for j, (ch, py) in enumerate(zip(word, sounds, strict=True)):
                    words = s.lookup(py, word[:j], all_pages=True)[0]
                    choices.append(
                        (
                            SimpleNamespace(
                                p="test", py=py, full=True, before=word[:j]
                            ),
                            ch,
                            words.index(ch),
                        )
                    )
                for result, guard in zip(records, (None, trial.skip_join)):
                    joined = set()

                    def save(p, k, x, source, *, output=joined):
                        output.add(x)

                    target = SimpleNamespace(learn=save)
                    terms = Terms(guard)
                    for i in range(2):
                        for j, (req, ch, idx) in enumerate(choices):
                            terms.select(1, req, ch, idx, target, 10 * i + j)
                    result.append((word, joined))
            for result in records:
                print(
                    name,
                    len(result),
                    "any",
                    sum(bool(v) for _, v in result),
                    "exact",
                    sum(w in v for w, v in result),
                    "fragments",
                    len(set().union(*(v - {w} for w, v in result))),
                )
            print(
                "misses" if name == "names" else "false positives",
                [w for w, v in records[1] if (w not in v if name == "names" else v)],
            )
    finally:
        trial.stop()
        memory.close()


def rank(s, folder):
    from lab.solo_domain import vocabulary
    from lab.solo_left import datasets
    from lab.solo_tools import compare, groups

    s.technical = True

    def old(before, *, tools=False):
        return vocabulary(before, tools=tools, contextual=False)

    with patch("lab.solo_tools.legacy", old):
        for name in ("technical39", "check39"):
            compare(
                s,
                name,
                [
                    line.split()
                    for line in (folder / (name + ".txt"))
                    .read_text("utf8")
                    .splitlines()
                ],
            )
        compare(s, "mixed38", [row for _, rows in groups(folder) for row in rows])
        compare(
            s,
            "history",
            [(l, t, k) for group in datasets(folder).values() for l, t, k, _ in group],
        )


if __name__ == "__main__":
    os.environ["ProgramW6432"] = str(DATA / "empty-program-files")
    from lab.solo import BASE, HERE, Solo

    assert BASE is None
    engine = Solo()
    try:
        joins(engine, HERE)
        rank(engine, HERE)
    finally:
        engine.close()
