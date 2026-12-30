"""Replay synthetic Solo continuations and build an optional local review."""

import json
import os
import random
from pathlib import Path

from lab.build_solo import DATA
from lab.review_solo import PAGE

HERE = Path(__file__).resolve().parent


def fixtures():
    labelled = {"cases", "holdout", "fresh", "round6", "round7", "round8"}
    names = "cases holdout fresh tails round6 round7 round8 context17 context18 holdout18 accept_words check29 terms29 check30"
    for name in names.split():
        for line in (HERE / (name + ".txt")).read_text("utf8").splitlines():
            f = line.split()
            yield tuple(f[1:3] if name in labelled else f[:2])


def replay(engine, pairs):
    rows = []
    for before, word in pairs:
        raw = engine.complete(before, word, filtered=False)
        old = engine.trim_tail(before, word, raw)
        current = engine.filter_tail(before, word, raw)
        assert current in (old, (word,))
        if len(old) > 1:
            rows.append([before + word, "".join(old[1:]), current == old])
    return rows


def main():
    os.environ["ProgramW6432"] = str(DATA / "empty-program-files")
    from lab.solo import BASE, Solo

    assert BASE is None
    engine = Solo()
    groups = {"legacy": list(dict.fromkeys(fixtures()))}
    for name in ("check31", "extra31"):
        groups[name] = [
            line.split()
            for line in (HERE / (name + ".txt")).read_text("utf8").splitlines()
        ]
    review = []
    rng = random.Random(31)
    try:
        for name, pairs in groups.items():
            rows = replay(engine, pairs)
            kept = [row for row in rows if row[2]]
            print(name, len(pairs), len(rows), len(kept))
            for row in rows:
                if not row[2]:
                    print(row[0], "+", row[1])
                    review.append(row)
            review.extend(rng.sample(kept, min(5, len(kept))))
    finally:
        engine.close()
    data = json.dumps(review, ensure_ascii=False).replace("<", r"\u003c")
    page = PAGE.replace("DATA_ROWS", data).replace(
        "只含预设例句。",
        "本次抽取全部隐藏建议和每组最多 5 条保留建议，比例不代表日常使用。",
    )
    target = HERE.parents[1] / "Echo-Solo-r31-review.html"
    target.write_text(page, "utf8")
    print(target, len(review))


if __name__ == "__main__":
    main()
