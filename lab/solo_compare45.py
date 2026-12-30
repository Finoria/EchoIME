"""Paired synthetic probes for ambiguous initials. Run with python -m lab.solo_compare45."""

import os

from lab.build_solo import DATA

# Two independent contexts for each intended word. No personal text or session learning.
PAIRS = """
cl 常量 把这个变量设为 请在代码中声明一个只读
cl 窗帘 睡前请拉上卧室的 今天要安装客厅的
cl 材料 请提交申请所需的 装修要买哪些
cl 车辆 禁止无关 经过路口的所有
cl 处理 这件事情我来 请尽快
cl 策略 需要调整营销 制定新的投资
cl 产量 今年小麦的 提高粮食
cl 测量 请用尺子 先拿卷尺
cl 出来 请你从屋里走 赶快把文件打印
cl 成立 这家公司去年 这个假设不一定
bj 北京 我想去 中国的首都是
bj 扳机 他的手指扣住了 他用食指扣动了
bj 背景 修改页面的 这张照片的
bj 编辑 这个文档可以在线 请用文本编辑器打开并
bj 报警 有危险就拨打电话 遇到诈骗请及时
bj 笔记 上课要认真做 请整理今天的课堂
bj 比较 这两个方案可以放在一起 把两份结果做个
bj 报价 请提供产品的 给我一份详细的
bj 边界 两国之间的 明确工作职责的
bj 部件 更换损坏的 这台机器的核心
""".strip()


def run(engine):
    rows = [row.split() for row in PAIRS.splitlines()]
    for technical in (False, True):
        engine.technical = technical
        for split in (2, 3):
            ranks = []
            for row in rows:
                key, word = row[:2]
                before = row[split]
                words, _ = engine.lookup(key, before, all_pages=True)
                rank = words.index(word) + 1 if word in words else None
                ranks.append(rank)
                if rank != 1:
                    print(key, before, word, rank, words[:3])
            print(
                "technical",
                technical,
                "split",
                split - 1,
                "total",
                len(ranks),
                "top1/top6/all",
                [sum(r is not None and r <= n for r in ranks) for n in (1, 6, 100000)],
            )


if __name__ == "__main__":
    os.environ["ProgramW6432"] = str(DATA / "empty-program-files")
    from lab.solo import BASE, Solo

    assert BASE is None
    model = Solo()
    try:
        run(model)
    finally:
        model.close()
