"""Compare the same offline predictions before and after final Tab grouping."""

import json
import os

from lab.build_solo import DATA
from lab.review_solo import PAGE
from lab.solo_tails31 import HERE, fixtures


def main():
    os.environ["ProgramW6432"] = str(DATA / "empty-program-files")
    from lab.solo import BASE, Solo, finish_tail

    assert BASE is None
    engine = Solo()
    review = []
    try:
        old = list(dict.fromkeys(fixtures()))

        def read(name):
            return [
                line.split()
                for line in (HERE / (name + ".txt")).read_text("utf8").splitlines()
            ]

        old.extend(read("check31") + read("extra31"))
        for name, group in [("legacy", old), ("new", read("check33"))]:
            shown = hidden = merged = 0
            for ctx, word in group:
                raw = engine.complete(ctx, word, filtered=False)
                prev = engine.filter_tail(ctx, word, raw)
                now = finish_tail(ctx + word, prev)
                if len(prev) > 1:
                    shown += 1
                    if name == "new" or len(now) == 1:
                        review.append([ctx + word, "".join(prev[1:]), len(now) > 1])
                if prev == now:
                    continue
                assert now == engine.complete(ctx, word)
                if len(now) == 1:
                    hidden += 1
                else:
                    assert "".join(now) == "".join(prev) and now[0] == word
                    merged += 1
                print(ctx + word, "|".join(prev[1:]), "->", "|".join(now[1:]) or "-")
            print(name, len(group), "shown", shown, "hidden", hidden, "merged", merged)
    finally:
        engine.close()
    data = json.dumps(review, ensure_ascii=False).replace("<", r"\u003c")
    page = (
        PAGE.replace("DATA_ROWS", data)
        .replace(
            "只含预设例句。",
            "本次包含新题中原有的全部建议和旧题中新增隐藏的建议，比例不代表日常使用。",
        )
        .replace("绿色部分是按 Tab 可以追加的文字。", "绿色部分是建议追加的完整文字。")
    )
    (HERE.parents[1] / "Echo-Solo-current-review.html").write_text(page, "utf8")


if __name__ == "__main__":
    main()
