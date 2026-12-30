"""Isolated selection replay. No user history or system IME required."""

import os
from pathlib import Path
from statistics import median
from time import perf_counter

from lab.build_solo import DATA


def rank_of(words, target):
    return words.index(target) + 1 if target in words else 999


def replay(s, filename="names.txt", field=False):
    session = s.session
    session.enable(True)
    trials = []
    before = "联系人：" if field else "今天来的是"
    records = []
    missing = []
    for row in Path(__file__).with_name(filename).read_text("utf8").splitlines():
        word, *sounds = row.split()
        session.forget()
        keys = (
            "".join(sounds),
            "".join(x[0] for x in sounds),
            sounds[0] + "".join(x[0] for x in sounds[1:]),
        )
        cold = [rank_of(s.lookup(k, before, all_pages=True)[0], word) for k in keys]
        for _ in range(2):
            session.break_chain()
            ctx = "姓名：" if field else ""
            for ch, sy in zip(word, sounds, strict=True):
                words, _ = s.lookup(sy, ctx, all_pages=True)
                if ch not in words:
                    missing.append((ch, sy))
                    break
                session.choose(ch, sy, words.index(ch), ctx)
                ctx += ch
        records.extend(v.word for v in session.entries.values() if v.word != word)
        warm = [rank_of(s.lookup(k, before, all_pages=True)[0], word) for k in keys]
        if max(warm) > 1:
            print("miss", word, warm)
        trials.append((cold, warm))
    for label, part in (("cold", 0), ("after two", 1)):
        print(
            label,
            "full/initial/mixed",
            [sum(t[part][i] == 1 for t in trials) for i in range(3)],
            "of",
            len(trials),
        )
    print("extra terms", records, "missing chars", missing)
    session.forget()
    if filename != "names.txt":
        return
    for name in ("cases", "holdout", "fresh"):
        for line in (
            Path(__file__).with_name(name + ".txt").read_text("utf8").splitlines()
        ):
            _, ctx, target, *keys = line.split()
            for k in keys[:3]:
                session.forget()
                words, _ = s.lookup(k, ctx, all_pages=True)
                if target not in words or words.index(target) < 6:
                    continue
                pos = words.index(target)
                session.choose(target, k, pos)
                again = s.lookup(k, ctx, all_pages=True)[0]
                session.choose(target, k, again.index(target))
                final = s.lookup(k, ctx, all_pages=True)[0]
                print(
                    k,
                    target,
                    "page",
                    pos // 6 + 1,
                    "ranks",
                    again.index(target) + 1,
                    final.index(target) + 1,
                )
    session.forget()
    for row in Path(__file__).with_name("names.txt").read_text("utf8").splitlines():
        word, py = row.split(" ", 1)
        session.add(word, py)
    samples = []
    for row in Path(__file__).with_name("names.txt").read_text("utf8").splitlines():
        word, *sy = row.split()
        for k in (
            "".join(sy),
            "".join(x[0] for x in sy),
            sy[0] + "".join(x[0] for x in sy[1:]),
        ):
            start = perf_counter()
            words, _ = s.lookup(k, "", all_pages=True)
            samples.append(((perf_counter() - start) * 1000, rank_of(words, word)))
    times = sorted(t for t, r in samples)
    print(
        "32 shared terms",
        len(samples),
        "first",
        sum(r == 1 for t, r in samples),
        "page1",
        sum(r <= 6 for t, r in samples),
        "median/p95 ms",
        round(median(times), 2),
        round(times[91], 2),
    )


def ordinary(engine):
    from lab.solo_terms import Session

    # Replay identical, model-ranked character choices in both conditions.
    # Keep the independent holdout separate from the two tuning sets.
    for name in ("phrases", "phrase_check", "phrase_unseen"):
        misses = [[], []]
        for row in (
            Path(__file__).with_name(name + ".txt").read_text("utf8").splitlines()
        ):
            word, *sy = row.split()
            picks = []
            for pos, (ch, k) in enumerate(zip(word, sy, strict=True)):
                words, _ = engine.lookup(k, word[:pos], all_pages=True)
                picks.append((ch, k, words.index(ch)))
            for i, fn in enumerate((None, engine.lex.strengths)):
                s = Session(engine.lex.decoder.readings, strengths=fn)
                s.enable(True)
                for _ in range(2):
                    s.break_chain()
                    for pick in picks:
                        s.choose(*pick)
                if s.entries:
                    misses[i].append(word)
        print(name, "false positives off/on", len(misses[0]), len(misses[1]), misses[1])


if __name__ == "__main__":
    os.environ["ProgramW6432"] = str(DATA / "empty-program-files")
    from lab.solo import BASE, Solo

    assert BASE is None
    engine = Solo()
    try:
        ordinary(engine)
        replay(engine)
        print("Additional names")
        replay(engine, "new_names.txt")
        print("Labeled fields")
        replay(engine, "new_names.txt", field=True)
    finally:
        engine.close()
