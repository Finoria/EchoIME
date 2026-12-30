"""Deterministic synthetic checks. No keyboard, personal vocabulary or HTTP."""

from collections import Counter
from statistics import median, quantiles
from time import perf_counter

from cassotis import Dictionary, Model
from completion import segment
from wording import FRAMES
from wording_follow import ending_supported, match_action

# Held out from the threshold probes. These test suggested endings only,
# not an assertion that someone would actually want every plausible phrase.
REPEAT = [
    "拍",
    "坐",
    "唱",
    "洗",
    "称",
    "吹",
    "转",
    "按",
    "挑",
    "揉",
    "拍打",
    "打听",
    "比较",
    "练习",
    "琢磨",
    "思量",
    "推敲",
    "辨认",
]
ONCE = [
    "重启",
    "检测",
    "审核",
    "翻译",
    "检索",
    "复查",
    "分配",
    "调试",
    "搜索",
    "备份",
    "上传",
    "查看",
    "对照",
    "统计",
    "整合",
    "预览",
    "测量",
    "清理",
    "看管",
    "评估",
]
SKIP = [
    "昨天的",
    "下周",
    "凌晨",
    "今晚",
    "前天",
    "春天",
    "年底",
    "本周",
    "过去",
    "将来",
    "家里",
    "学校",
    "商场",
    "教室",
    "地铁",
    "附近",
    "机场",
    "路口",
    "大楼",
    "楼下",
    "电脑桌",
    "衣服",
    "空气",
    "番茄",
    "月亮",
    "汽车",
    "苹果",
    "快递",
    "书包",
    "号码",
    "同学",
    "客人",
    "队友",
    "家人",
    "邻居",
    "亲戚",
    "姐姐",
    "弟弟",
    "老板",
    "父亲",
    "是否",
    "怎么",
    "哪些",
    "因为",
    "当然",
    "但是",
    "也许",
    "并且",
    "只有",
    "只是",
    "希望你",
    "就是",
    "又",
    "以后",
    "已",
    "必须",
    "需要",
    "愿意",
    "还有",
    "觉得",
    "看看吧",
    "听着",
    "问完",
    "想过",
    "试一",
    "试了",
    "改好",
    "写完",
    "拿到",
    "听懂",
    "看看",
    "走走",
    "是的",
    "好的",
    "说吧",
    "拿着",
    "说了",
    "等着",
    "去过",
    "想好",
    "账号",
    "口令",
    "密码",
    "姓名",
    "qq",
    "88",
    "A4",
    "确认。",
    "注意！",
    "…",
]


def run():
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    clock = []
    model = Model()
    lex = Dictionary()
    try:
        for name, words, styles in (
            ("repeat", REPEAT, (0,)),
            ("once", ONCE, (1,)),
            ("skip", SKIP, (0, 1)),
        ):
            counts, misses = Counter(), []
            examples = []
            for frame in FRAMES:
                for word in words:
                    prefix = frame + word
                    pair = match_action(prefix)
                    for side in styles:
                        counts["cases"] += 1
                        if pair:
                            start = perf_counter()
                            allowed = ending_supported(model, *pair, side)
                            clock.append(1000 * (perf_counter() - start))
                        else:
                            allowed = False
                        if not allowed:
                            continue
                        counts["score_ok"] += 1
                        suffix = (word, "一下")[side]
                        predicted, scores = model.predict("", prefix)
                        parts = segment(
                            prefix, predicted, scores, lex.strengths(predicted)
                        )
                        if len(parts) > 1 and parts[1] == suffix:
                            counts["duplicate"] += 1
                            continue
                        counts["distinct"] += 1
                        if name == "skip":
                            misses.append(prefix + suffix)
                        elif len(examples) < 4:
                            examples.append((prefix, suffix, parts[1:2]))
            print(name, dict(counts), misses or examples, flush=True)
    finally:
        lex.close()
        model.close()
    print(
        "score calls",
        len(clock),
        "ms p50 / p95",
        round(median(clock), 2),
        round(quantiles(clock, n=100)[94], 2),
    )


if __name__ == "__main__":
    run()
