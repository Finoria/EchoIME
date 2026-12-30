"""Contrast ordinary verb phrases with same-initial noun fragments, offline."""

import os
import tempfile
from collections import Counter, defaultdict
from unittest.mock import patch

from lab.build_solo import DATA
from lab.solo_model_pages import expand
from lab.solo_phrase_filter import scored
from lab.solo_phrase_margin import variants
from lab.solo_preorder import run
from lab.solo_rescue import HEADS

# Human-readable fixtures, chosen before inference. Labels are heuristic for
# casual standalone input, not claims that a fragment can never be grammatical.
PAIRS = """
dl 登录 电缆
jy 加油 酱油
cf 出发 厨房
fw 访问 蜂窝
bc 保存 白菜
qx 取消 气象
xg 修改 西瓜
gx 更新 光线
sc 删除 水池
xz 下载 鞋子
dj 点击 豆浆
dk 打开 刀口
gb 关闭 钢笔
fs 发送 风扇
fx 分享 风箱
jc 检查 机场
tj 提交 台阶
qr 确认 犬肉
dr 导入 电容
dc 导出 电池
bj 编辑 杯具
dy 打印 电源
fz 复制 肥皂
ht 回退 火腿
yy 预约 阴影
pj 评价 啤酒
js 解释 教室
tl 讨论 铁路
jd 决定 鸡蛋
lj 理解 零件
tx 提醒 拖鞋
lx 联系 路线
zc 支持 早餐
fd 反对 饭店
xx 休息 星星
gz 工作 鸽子
sj 睡觉 手机
qc 起床 汽车
sb 上班 书包
xb 下班 馅饼
hj 回家 火箭
cm 出门 草莓
kl 考虑 可乐
dd 等待 地点
jk 加快 接口
pd 判断 频道
dx 担心 大象
xh 喜欢 鲜花
xw 希望 新闻
xy 需要 香烟
zd 知道 字典
zl 整理 竹林
jh 计划 江河
xc 宣传 香肠
bz 帮助 杯子
ts 提示 铁丝
tb 同步 图标
gj 感觉 工具
zj 着急 桌角
hf 回复 花粉
cl 处理 车辆
pl 评论 皮料
jl 记录 急流
zk 展开 真空
"""


def fixtures(readings):
    seen = set()
    for line in PAIRS.strip().splitlines():
        key, good, bad = line.split()
        if key in seen or good == bad or len(key) != 2:
            raise ValueError(line)
        seen.add(key)
        for word in (good, bad):
            if len(word) != 2 or not all(
                any(p.startswith(k) for p in readings.get(c, ()))
                for k, c in zip(key, word)
            ):
                raise ValueError(line)
        yield key, good, bad


def stage(word, original, batch, selected):
    if word in original:
        return "base"
    if word not in batch:
        return "missing"
    return "kept" if word in selected else "cut"


def missing_reason(engine, key, q, old, word):
    """First blocking condition for an absent target on these valid spellings."""
    decoder = engine.lex.decoder
    if word in q.words:
        return "ranked_out"
    if (
        len(old) != 18
        or key in engine.homophones
        or key in decoder.syllables
        or q.weights
    ):
        return "guard"
    if word[0] not in {w for w, _ in decoder.terms((key[:-2],))[:10]}:
        return "head"
    if word[1:] not in {w for w, _ in decoder.terms(tuple(key[-2:]))[:10]}:
        return "suffix"
    return "cap"


def evaluate(engine, _host, _table):
    from lab.solo_typo import prepare
    from pipeline import query

    priors = engine.model.score("", list("我你他她"))
    pairs = list(fixtures(engine.lex.decoder.readings))
    print("pairs", len(pairs))
    stats = defaultdict(Counter)
    examples = defaultdict(list)
    blocked = defaultdict(Counter)
    for suffix, good, bad in pairs:
        for head, pronouns in HEADS.items():
            key = head + suffix
            q = prepare(
                engine.lex, key, query(engine.lex, engine.mem, "实验", key, ""), ""
            )
            old = engine.rank_candidates(key, "", "", q=q)[0][:18]
            batch = expand(engine, "", "", (key, q), old)[len(old) :]
            choices = variants(batch, scored(engine.model, batch, lift=False), priors)
            for pronoun in pronouns:
                target = pronoun + good
                if target not in old and target not in batch:
                    reason = missing_reason(engine, key, q, old, target)
                    blocked["all"][reason] += 1
                    blocked[pronoun][reason] += 1
                for name, selected in choices.items():
                    for sign, word in (("+", pronoun + good), ("-", pronoun + bad)):
                        result = stage(word, old, batch, selected)
                        stats[name][sign + result] += 1
                        stats[name][pronoun + sign + result] += 1
                        if (sign, result) in (
                            ("+", "cut"),
                            ("-", "kept"),
                            ("+", "missing"),
                        ):
                            examples[name, sign, result].append((key, word))
            # Separate paired probe, once per pronoun. No spelling variant
            # duplicates and no dictionary truncation in this control.
            if len(head) == 1:
                for pronoun in pronouns:
                    pair = [pronoun + good, pronoun + bad]
                    scores = scored(engine.model, pair, lift=False)
                    for name, selected in variants(pair, scores, priors).items():
                        c = stats[name]
                        c["paired_good"] += pair[0] in selected
                        c["paired_bad"] += pair[1] in selected
                        c["preferred"] += scores[pair[0]] > scores[pair[1]]
                        c[pronoun + "paired"] += pair[0] in selected
    print(
        "actual +base missing kept cut / -base missing kept cut / paired good bad preferred / 他 她 paired"
    )
    for pronoun, results in blocked.items():
        print("blocked", pronoun, dict(results))
    for name, c in stats.items():
        print(
            name,
            *(c[s + r] for s in "+-" for r in ("base", "missing", "kept", "cut")),
            *(
                c[k]
                for k in (
                    "paired_good",
                    "paired_bad",
                    "preferred",
                    "他paired",
                    "她paired",
                )
            ),
        )
        if name in ("fixed", "bounded", "shared"):
            for p in "我你他她":
                print(
                    p,
                    *(
                        c[p + s + r]
                        for s in "+-"
                        for r in ("base", "missing", "kept", "cut")
                    ),
                )
            for sign, result in (("+", "cut"), ("-", "kept"), ("+", "missing")):
                print(sign, result, examples[name, sign, result][:5])


if __name__ == "__main__":
    with (
        tempfile.TemporaryDirectory() as temp,
        patch.dict(
            os.environ,
            {"LOCALAPPDATA": temp, "ProgramW6432": str(DATA / "empty-program-files")},
        ),
    ):
        run(evaluate)
