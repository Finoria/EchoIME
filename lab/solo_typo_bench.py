"""Synthetic one-key replay. Run with python -m lab.solo_typo_bench."""

import os
from statistics import median, quantiles
from time import perf_counter

from lab.build_solo import DATA

WORDS = """nihao 你好
beijing 北京
zhongguo 中国
gongzuo 工作
shijian 时间
xuexi 学习
pengyou 朋友
mingtian 明天
xiexie 谢谢
dianhua 电话
wanshang 晚上
haochi 好吃
tianqi 天气
kaixin 开心
dianchi 电池
shurufa 输入法
shujuku 数据库
fuwuqi 服务器
jisuanji 计算机
caozuoxitong 操作系统
wangluo 网络
ruanjian 软件
kaifa 开发
wenjian 文件
jianpan 键盘
xiazai 下载
denglu 登录
lianjie 连接
ceshi 测试
moxing 模型"""


def main():
    os.environ["ProgramW6432"] = str(DATA / "empty-program-files")
    from lab.solo import BASE, HERE, Solo
    from lab.solo_typo import NEIGHBORS, prepare
    from pipeline import query

    assert BASE is None
    e = Solo()
    try:
        groups = [[], [], [], []]
        clean = []
        for i, line in enumerate(WORDS.splitlines()):
            k, w = line.split()
            clean.append(k)
            j = 1 + i % (len(k) - 2)
            neighbor = NEIGHBORS[k[j]][i % len(NEIGHBORS[k[j]])]
            for g, sub in enumerate(("", k[j] * 2, neighbor, neighbor + k[j])):
                groups[g].append((k[:j] + sub + k[j + 1 :], w))
        clean.extend(
            l.split()[0]
            for name in ("daily22", "holdout22", "check22")
            for l in (HERE / (name + ".txt")).read_text("utf8").splitlines()
        )
        clean.extend(
            [
                "wojt",
                "zhongguor",
                "shuruf",
                "xi'an",
                "linxy",
                "beij",
                "mingt",
                "wojintian",
                "shujk",
                "fuwq",
            ]
        )

        def run(k):
            q = query(e.lex, e.mem, "实验", k, "")
            old = e.rank_candidates(k, "", "", q=q)[0]
            t = perf_counter()
            q = prepare(e.lex, k, q)
            dt = (perf_counter() - t) * 1000
            new = e.rank_candidates(k, "", "", q=q)[0]
            if old and old[0] != new[0]:
                raise AssertionError((k, old[:3], new[:3]))
            return old, new, dt

        for name, group in zip(
            ("missing", "repeat", "neighbor", "extra"), groups, strict=True
        ):
            print(name)
            rows = [(run(k), w) for k, w in group]
            print(
                "top1/top6",
                [[sum(w in r[i][:n] for r, w in rows) for n in (1, 6)] for i in (0, 1)],
            )
            print(
                "miss",
                [(k, w) for (k, w), (r, _) in zip(group, rows) if w not in r[1][:6]],
            )
            delays = [r[2] for r, _ in rows]
            print(
                "ms",
                round(median(delays), 3),
                round(quantiles(delays, n=20, method="inclusive")[-1], 3),
            )
        rows = [run(k) for k in clean]
        print(
            "clean",
            len(rows),
            "changed first",
            sum(a[:1] != b[:1] for a, b, _ in rows),
            "changed page",
            sum(a[:6] != b[:6] for a, b, _ in rows),
        )
    finally:
        e.close()


if __name__ == "__main__":
    main()
