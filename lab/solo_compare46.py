"""Compare the same Solo model with and without the slot-six reservation."""

import os
from unittest.mock import patch

from lab.build_solo import DATA

# Synthetic probes, labelled before inspecting ranks. Guards must leave order alone.
PROBES = """
cue cl 测量 请拿起这把直尺
cue cl 测量 师傅用一把卷尺来
cue cl 测量 让孩子用尺子进行
cue cl 测量 我打算拿游标卡尺
cue bj 扳机 他伸出食指慢慢扣动
cue bj 扳机 猎人用手指轻轻扣下了
cue bj 扳机 她的指尖已经扣住
cue bj 扳机 食指用力扣动了
tech cl 常量 建议将该参数转换为一个静态
tech cl 常量 在函数内部定义一个
tech cl 常量 可以把变量改为全局
tech cl 常量 请在这段代码里声明一个
guard cl - 把编辑器代码主题改为
guard cl - 把代码字号设为
guard cl - 变量名改为
guard cl - 请把函数名称改为
guard cl - 请求参数的颜色设为
guard cl - 将代码字体改为
guard cl - 代码中把音量设为
guard cl - 函数说明中的默认值设为
guard bj - 手指被门锁扣住了
guard bj - 她的手指被他扣住
guard bj - 两人手指紧紧相扣住了
guard bj - 手指让安全带扣住了
guard bj - 用食指把搭扣扣住
guard bj - 手指被手铐扣住
guard cl - 先用直尺，后来改为
guard cl - 打开代码。把字体设为
guard bj - 他的手指，已经扣动
guard cl - 代码工具栏关闭之后改为
guard cl - 给变量起名叫
guard bj - 他把袖口扣住了
right cl - 用一把卷尺 计算结果
right bj - 他的食指扣动了 两次
right cl - 把这个参数设为 类型
right cl - 代码里声明一个 再继续
other bj 北京 明天坐高铁去
other bj 报警 出了事故马上
other bj 背景 更换电脑桌面的
other bj 笔记 整理上课时做的
other cl 处理 这个问题如何
other cl 材料 需要准备哪些
other cl 车辆 停车场内禁止停放外来
other cl 窗帘 帮我拉开房间的
""".strip()


# Fixed after narrowing cues. These additional contexts were not used to tune them.
EXTRA_GUARDS = """
guard cl - 代码行距设为
guard cl - 把函数返回值改为
guard cl - 环境变量路径改为
guard cl - 把函数的快捷键设为
guard cl - 将变量作用域设为
guard cl - 代码块的背景改为
guard bj - 食指被把手扣住了
guard bj - 手指与他十指相扣住
guard bj - 用手指把盖子扣下
guard bj - 他的手指被戒指扣住了
guard bj - 指尖碰到背带扣住
guard bj - 食指把书扣下了
""".strip()


def run(engine):
    for technical in (False, True):
        engine.technical = technical
        changed = gains = losses = hits = old_hits = total = false = 0
        for line in PROBES.splitlines() + EXTRA_GUARDS.splitlines():
            group, key, label, before, *rest = line.split()
            after = rest[0] if rest else ""
            with patch("lab.solo.reserve_initial", lambda *args: None):
                old, _ = engine.lookup(key, before, after, all_pages=True)
            new, _ = engine.lookup(key, before, after, all_pages=True)
            assert old[:5] == new[:5] and sorted(old) == sorted(new)
            if old != new:
                changed += 1
                assert new[:5] + new[6:] == [w for w in old if w != new[5]]
                print(group, before, old[5], "->", new[5])
                if group not in ("cue", "tech") or (group == "tech" and not technical):
                    false += 1
            if label != "-":
                total += 1
                previous = label in old[:6]
                current = label in new[:6]
                hits += current
                old_hits += previous
                gains += current and not previous
                losses += previous and not current
        assert not false and not losses and hits >= (20 if technical else 16)
        print(
            "technical",
            technical,
            "top6",
            old_hits,
            hits,
            "of",
            total,
            "gain/loss",
            gains,
            losses,
            "changed",
            changed,
            "unexpected",
            false,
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
