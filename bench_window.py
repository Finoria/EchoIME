"""End-to-end warm Tk timings with synthetic fixtures; no personal data."""

import runpy
import statistics
import sys
import time
import tkinter as tk
from pathlib import Path

base = Path(__file__).resolve().parent
sys.path.insert(0, str(base))
cases = [
    ("这件事没有任何", "yiyi"),
    ("他对这个方案提出了", "yiyi"),
    ("我觉得这个角色的", "dongzuo"),
    ("请大家按顺序", "yiyi"),
    ("今天天气", "zhen"),
    ("我想问你一个", "wenti"),
    ("你有什么", "jianyi"),
    ("这个问题应该", "zenme"),
    ("有时间一起", "chi"),
    ("今天晚上一起", "qu"),
    ("你觉得这个地方", "hai"),
    ("我觉得这个方案", "keyi"),
    ("祝你生日", "kuaile"),
    ("我们明天", "zaishang"),
    ("如果有什么", "wenti"),
    ("非常感谢你的", "bangzhu"),
    ("没关系不用", "danxin"),
    ("帮我把这份", "wenjian"),
    ("我想先确认", "yixia"),
    ("让我们一起", "nuli"),
    ("你能不能帮我", "kan"),
    ("这件事情我已经", "zhidao"),
    ("明天的会议几点", "kaishi"),
    ("其实我也不", "zhidao"),
    ("祝大家新年", "kuaile"),
    ("我现在有点", "danxin"),
    ("欢迎来到", "beijing"),
    ("我有一个", "xiangfa"),
    ("这个地方需要", "xiugai"),
    ("我觉得你说的很", "you"),
    ("这两件事情之间的", "guanxi"),
    ("我觉得这段对白有点", "shengying"),
]
root = tk.Tk()
root.attributes("-alpha", 0)
app = runpy.run_path(str(base / "echo.pyw"))["App"](root, ":memory:")


def wait(fn):
    t = time.perf_counter()
    while not fn():
        root.update()
        time.sleep(0.001)
        if time.perf_counter() - t > 6:
            raise RuntimeError(app.status.cget("text"))


wait(lambda: app.demo)
app.example("今天天气", "bu", False)
wait(lambda: app.steps.parts)
out = []
for ctx, key in cases:
    t = time.perf_counter()
    app.example(ctx, key, False)
    wait(lambda: app.steps.parts or "已排序" in app.status.cget("text"))
    first = (time.perf_counter() - t) * 1000
    wait(lambda: app.steps.parts)
    total = (time.perf_counter() - t) * 1000
    out.append([ctx, key, first, total, app.steps.parts])

    print(ctx, key, "|".join(app.steps.parts), round(first, 1), round(total, 1))
for i in [2, 3]:
    times = [r[i] for r in out]
    print(
        ["排序后候选", "分段结果"][i - 2],
        "中位 / P95 毫秒",
        round(statistics.median(times), 1),
        round(sorted(times)[30], 1),
    )
app.close()
