"""Synthetic dialogue only. Explicit opt-in to local Qwen for this comparison."""

import sys
from pathlib import Path
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cassotis import Dictionary, Model
from completion import segment
from drama import DEMO, SCENE, analyze, groups, parse
from extract import Document, Reader
from extract import analyze as terms
from memory import Memory
from voice import preset


def main():
    actors = []
    for role, quotes in groups(parse(DEMO)).items():
        t = perf_counter()
        a = analyze(role, quotes)
        actors.append(a)
        print(role, a.summary, round(perf_counter() - t, 2), flush=True)
    model = Model()
    lex = Dictionary()
    mem = Memory()
    reader = Reader()
    stats, words = terms(DEMO, reader)
    mem.lib.apply("test", [Document("a" * 64, "d", "b" * 64, stats, words)])
    try:
        for scene, opening in [
            (SCENE, "等一下"),
            ("末班车快开了，朋友还在售票机前翻零钱。", "你"),
            ("暴雨冲垮了唯一的桥，两人走到河边。", "看来"),
            ("同伴误删了自己刚写完的报告，沮丧地看着屏幕。", "我们"),
        ]:
            text, logs = model.predict(scene, opening)
            print(
                scene,
                opening,
                "普通",
                segment(opening, text, logs, lex.strengths(text)),
                "预设",
                preset("轻快同伴").tail("", opening),
            )
            for a in actors:
                print(a.name, "旧口癖", repr(mem.lib.tail("test", opening, "", a.name)))
                for use in (False, True):
                    start = perf_counter()
                    tail = a.complete(scene, opening, use)
                    print(
                        use,
                        opening + "|" + tail,
                        round((perf_counter() - start) * 1000),
                        flush=True,
                    )
    finally:
        reader.close()
        lex.close()
        mem.close()
        model.close()


if __name__ == "__main__":
    main()
