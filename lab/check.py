"""Check adapter invariants without changing production settings."""

import os

os.environ["OPENBLAS_NUM_THREADS"] = "1"
from models import load

for name in ("4m", "8m", "25m"):
    m = load(name)
    try:
        words = ["意义", "异议", "一一", "意义上", "一"]
        for ctx in ["", "我觉得这件事很有", "他向法院提出了", "测试" * 50]:
            page = m.score(ctx, words)
            rev = m.score(ctx, words[::-1])
            assert max(abs(page[w] - rev[w]) for w in page) < 1e-3
            if name == "4m" and len(ctx) < 60:
                assert max(abs(page[w] - m.score(ctx, [w])[w]) for w in words) < 1e-3
        for ctx, right in [("这件事很有", "意义"), ("他提出了", "异议")]:
            scores = m.score(ctx, words[:2])
            print(name, ctx, "top", max(scores, key=scores.get), "expected", right)
            if right == "意义":
                assert max(scores, key=scores.get) == right
        print(name, "OK")
    finally:
        m.close()
