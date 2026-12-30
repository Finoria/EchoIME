"""Frozen threshold check on new suffixes. No live input or persistent cache."""

import os
import tempfile
from collections import Counter, defaultdict
from itertools import groupby
from time import perf_counter_ns
from unittest.mock import patch

from lab.build_solo import DATA, rows
from lab.solo_ambiguity import PREDICATES, corpus_for, targets
from lab.solo_model_pages import expand
from lab.solo_paced import CASES
from lab.solo_phrase_filter import keep, scored
from lab.solo_preorder import ALTERNATES, HOLDOUT, NEW, run, suffix_pool
from lab.solo_rescue import HEADS, additions

# Fixed before scoring, using only the previously unused two-initial spellings.
THRESHOLD = -18
FRESH = frozenset(
    [
        "公开",
        "高考",
        "观看",
        "赶快",
        "改口",
        "承认",
        "出任",
        "插入",
        "辞任",
        "能把",
        "能不",
        "弄吧",
        "发明",
        "分明",
        "放慢",
        "碰面",
        "留念",
        "留你",
        "路过",
        "公平",
        "改票",
        "热心",
        "入选",
        "让行",
        "开工",
        "看过",
        "跨过",
        "忽然",
        "换人",
        "评估",
        "跑过",
        "路人",
        "冷静",
        "如今",
        "仍旧",
        "入境",
        "认得",
        "热爱",
        "配合",
        "平衡",
        "无法",
        "违反",
        "恢复",
        "不能",
        "帮你",
        "打扰",
        "当然",
        "等人",
        "拿吗",
        "弄完",
        "那天",
        "能听",
        "明年",
        "模拟",
        "替你",
        "拖延",
        "期盼",
        "起跑",
        "佩服",
        "评分",
        "批复",
        "请看",
        "请客",
        "清空",
        "突然",
        "投入",
        "托人",
        "跑步",
        "陪伴",
        "排斥",
        "认错",
        "日常",
        "外科",
        "挖矿",
        "反复",
        "付费",
        "发放",
        "吩咐",
        "买票",
        "没骗",
        "服务",
        "访问",
        "给你",
        "过年",
        "帮人",
        "不如",
        "避让",
        "问你",
        "为难",
        "如何",
        "融合",
        "认可",
        "入口",
        "买块",
        "宁可",
        "拿去",
        "求人",
        "去年",
        "欠你",
        "成年",
        "年年",
        "匹配",
        "跑跑",
        "扔了",
        "看看",
        "可靠",
        "开口",
        "感人",
        "分配",
        "发票",
        "渴望",
        "你看",
        "宁肯",
        "默认",
        "买入",
        "迷人",
        "能否",
        "念完",
        "反馈",
        "放开",
        "付款",
        "疯狂",
        "为人",
        "外派",
        "忍耐",
        "欺骗",
        "强迫",
        "开门",
        "报名",
        "拼命",
        "拍卖",
        "开发",
        "克服",
        "看法",
        "如果",
        "让给",
        "任命",
        "入门",
        "外聘",
        "反而",
        "放任",
        "弄破",
        "扩展",
        "恳求",
        "请求",
        "盼望",
        "跑完",
        "困难",
        "让人",
        "反驳",
        "服你",
        "认同",
        "让步",
        "忍让",
        "能让",
        "开跑",
    ]
)


def holdout(db, previous):
    if FRESH & PREDICATES:
        raise ValueError("reused predicate")
    used = set(suffix_pool(db))
    suffixes = {
        s
        for (s,) in db.execute(
            "SELECT DISTINCT jianpin FROM dict_jianpin WHERE length(jianpin)=2"
        )
    } - used
    excluded = {k for _, k, _ in previous}
    seen = {w for _, _, w in previous}
    for source in (CASES, NEW, ALTERNATES, HOLDOUT):
        excluded.update(source)
        seen.update(source.values())
    fresh = targets(rows(offline=True), suffixes, excluded, predicates=FRESH)
    return [row for row in fresh if row[2] not in seen]


def filtered(model, batch):
    return tuple(keep(batch, scored(model, batch, lift=False), THRESHOLD))


def precompute(engine):
    from lab.solo_typo import prepare
    from pipeline import query

    # Enumerate dictionary spellings without targets or model-ranked lists.
    table = {}
    for (suffix,) in engine.lex.db.execute(
        "SELECT DISTINCT jianpin FROM dict_jianpin WHERE length(jianpin)=2 ORDER BY jianpin"
    ):
        for head in HEADS:
            key = head + suffix
            q = prepare(
                engine.lex, key, query(engine.lex, engine.mem, "实验", key, ""), ""
            )
            batch = tuple(additions(engine.lex.decoder, key, q))
            if batch and batch not in table:
                table[batch] = filtered(engine.model, batch)
    return table


def evaluate(engine, _host, _table):
    from lab.solo_typo import prepare
    from pipeline import query

    start = perf_counter_ns()
    table = precompute(engine)
    print(
        "precompute batches",
        len(table),
        "seconds",
        round((perf_counter_ns() - start) / 1e9, 3),
    )
    previous = corpus_for(engine.lex.db)
    unseen = holdout(engine.lex.db, previous)
    batches = {}
    for name, data in (("new", unseen), ("previous", previous)):
        counts = Counter()
        missed = set()
        gains = set()
        retained = set()
        for key, items in groupby(data, key=lambda row: row[1]):
            q = prepare(
                engine.lex, key, query(engine.lex, engine.mem, "实验", key, ""), ""
            )
            old = engine.rank_candidates(key, "", "", q=q)[0][:18]
            extra = tuple(expand(engine, "", "", (key, q), old)[len(old) :])
            selected = filtered(engine.model, extra)
            if extra:
                if batches.setdefault(extra, selected) != selected:
                    raise RuntimeError("inconsistent decisions")
                if extra not in table:
                    counts["cache_miss"] += 1
                elif table[extra] != selected:
                    raise RuntimeError("precomputed decisions changed")
            counts["keys"] += 1
            counts["raw"] += len(extra)
            counts["kept"] += len(selected)
            for group, _, target in items:
                counts[group] += 1
                counts[group + "_base"] += int(target in old)
                if target in extra:
                    counts[group + "_raw"] += 1
                    counts[group + "_kept"] += int(target in selected)
                    counts[group + "_matched"] += int(target in extra[: len(selected)])
                    gains.add(target)
                    (retained if target in selected else missed).add(target)
        print(
            name,
            dict(counts),
            "unique gains",
            len(gains),
            "unique kept",
            len(retained),
            "miss examples",
            sorted(missed)[:6],
        )
    print("uncovered distinct batches", len(batches.keys() - table.keys()))
    times = defaultdict(list)
    for batch, expected in reversed(batches.items()):
        start = perf_counter_ns()
        actual = filtered(engine.model, batch)
        times["model"].append(perf_counter_ns() - start)
        fresh = list(batch)
        start = perf_counter_ns()
        cached = table.get(tuple(fresh))
        times["lookup"].append(perf_counter_ns() - start)
        if cached is None:
            cached = filtered(engine.model, fresh)
        times["with-fallback"].append(perf_counter_ns() - start)
        if actual != expected or cached != actual:
            raise RuntimeError("batch mismatch")
    for name, values in times.items():
        values.sort()
        print(
            name,
            len(values),
            "us p50/p95",
            *[round(values[int(len(values) * p)] / 1000, 3) for p in (0.5, 0.95)],
        )
    print("score seconds", round(sum(times["model"]) / 1e9, 3))


if __name__ == "__main__":
    with (
        tempfile.TemporaryDirectory() as temp,
        patch.dict(
            os.environ,
            {"LOCALAPPDATA": temp, "ProgramW6432": str(DATA / "empty-program-files")},
        ),
    ):
        run(evaluate)
