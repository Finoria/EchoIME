"""Replay the exact r33 blind-review prompts plus synthetic timeout contexts."""

import os
from collections import Counter
from itertools import product

from lab.build_solo import DATA
from lab.solo_tails31 import HERE, fixtures


def main():
    os.environ["ProgramW6432"] = str(DATA / "empty-program-files")
    from lab.solo import BASE, Solo

    assert BASE is None
    engine = Solo()
    try:
        pairs = {left + word: (left, word) for left, word in fixtures()}
        for name in ("check31", "extra31", "check33"):
            for line in (HERE / (name + ".txt")).read_text("utf8").splitlines():
                left, word = line.split()
                pairs[left + word] = (left, word)
        transitions = Counter()
        for line in (HERE / "review33.tsv").read_text("utf8").splitlines():
            text, tail, kept = line.split("\t")
            parts = engine.complete(*pairs[text])
            assert "".join(parts[1:]) in ("", tail)
            transitions[int(kept), int(len(parts) > 1)] += 1
        print("r33 -> current", transitions)
        prefixes = ["远端", "用户端", "网页提示", "软件提示", "今天", "刚才发现"]
        kinds = ["连接", "请求", "响应", "操作", "等待", "读取", "登录", "网络", "访问", "发送", "接收", "执行", "缓存", "支付", "会话", "交易", "下载", "上传"]
        outcomes = Counter()
        for prefix, kind in product(prefixes, kinds):
            before = prefix + kind
            raw = engine.complete(before, "超时", filtered=False)
            prev = engine.filter_tail(before, "超时", raw)
            now = engine.complete(before, "超时")
            outcomes["".join(prev[1:]), "".join(now[1:])] += 1
        print("before final filtering -> current", outcomes)
    finally:
        engine.close()


if __name__ == "__main__":
    main()
