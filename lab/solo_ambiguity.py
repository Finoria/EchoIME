"""Measure provisional list gains and displacements on offline synthetic targets."""

import os
import tempfile
from collections import Counter, defaultdict
from unittest.mock import patch

from lab.build_solo import DATA, rows
from lab.solo_paced import CASES
from lab.solo_preorder import ALTERNATES, HOLDOUT, NEW, promote, run, suffix_pool

# Independent of the model scores. Use both initials and a full first syllable.
PREDICATES = frozenset(
    [
        "知道",
        "觉得",
        "希望",
        "相信",
        "认为",
        "喜欢",
        "需要",
        "了解",
        "明白",
        "同意",
        "支持",
        "反对",
        "发现",
        "记得",
        "忘记",
        "准备",
        "开始",
        "完成",
        "决定",
        "计划",
        "建议",
        "注意",
        "参加",
        "负责",
        "帮助",
        "处理",
        "等待",
        "接受",
        "拒绝",
        "选择",
        "工作",
        "学习",
        "休息",
        "睡觉",
        "起床",
        "上班",
        "下班",
        "吃饭",
        "回家",
        "出门",
        "回来",
        "出去",
        "进去",
        "到了",
        "迟到",
        "担心",
        "害怕",
        "开心",
        "高兴",
        "难过",
        "紧张",
        "生气",
        "着急",
        "放心",
        "在意",
        "后悔",
        "期待",
        "满意",
        "愿意",
        "可以",
        "应该",
        "必须",
        "可能",
        "已经",
        "正在",
        "一直",
        "从来",
        "经常",
        "偶尔",
        "总是",
        "刚刚",
        "终于",
        "还要",
        "看到",
        "听说",
        "听到",
        "找到",
        "收到",
        "拿到",
        "想到",
        "写完",
        "看完",
        "买了",
        "来了",
        "走了",
        "忙完",
        "试试",
        "检查",
        "确认",
        "修改",
        "更新",
        "保存",
        "打开",
        "关闭",
        "删除",
        "发送",
        "回复",
        "分享",
        "讨论",
        "联系",
        "通知",
        "解释",
    ]
)
PRONOUN = {"我": "wo", "你": "ni", "他": "ta", "她": "ta"}


def targets(entries, suffixes, excluded, *, predicates=PREDICATES):
    whole = defaultdict(dict)
    phrases = defaultdict(set)
    for word, syllables, weight in entries:
        if len(word) == 3:
            heads = [syllables[0][0], syllables[0]]
            endings = [
                (word, head)
                for head in heads
                if head in {"wo", "ni", "ta", "w", "n", "t"}
            ]
        elif word in predicates:
            endings = [
                (pronoun + word, head)
                for pronoun, sy in PRONOUN.items()
                for head in (sy, sy[0])
            ]
        else:
            continue
        suffix = "".join(s[0] for s in syllables[-2:])
        if suffix not in suffixes:
            continue
        for text, head in endings:
            key = head + suffix
            if key in excluded:
                continue
            if len(word) == 3:
                whole[key][text] = max(weight, whole[key].get(text, 0))
            else:
                phrases[key].add(text)
    for key in sorted(whole.keys() | phrases.keys()):
        words = whole.get(key, {})
        # Rank dictionary targets by source weight only, before looking at candidates.
        ranked = sorted(words, key=lambda w: (-words[w], w))
        for word in ranked[:2]:
            yield "whole", key, word
        for word in sorted(phrases.get(key, set()).difference(words)):
            yield "phrase", key, word


def transition(old, new, target, limit):
    hit = target in old[:limit]
    now = target in new[:limit]
    if hit:
        return "retained" if now else "lost"
    return "gained" if now else "missed"


def preserve_boundary(db, table):
    # Keep all six slots when a move would evict an existing dictionary word.
    return {
        key: entry
        for key, entry in table.items()
        if entry[1] < 6
        or not db.execute(
            "SELECT 1 FROM dict_base WHERE text=? LIMIT 1", (entry[0][5],)
        ).fetchone()
    }


def corpus_for(db):
    excluded = set(CASES) | set(NEW) | set(ALTERNATES) | set(HOLDOUT)
    return list(targets(rows(offline=True), set(suffix_pool(db)), excluded))


def evaluate(engine, host, table):
    from lab.solo_typo import prepare
    from pipeline import query

    corpus = corpus_for(engine.lex.db)
    variations = {
        "direct": {k: (words, i, False) for k, (words, i, _) in table.items()},
        "guard": table,
        "boundary": preserve_boundary(engine.lex.db, table),
        "page": {k: (words, i, True) for k, (words, i, _) in table.items()},
    }
    cache = {}
    absent = Counter()
    totals = defaultdict(Counter)
    examples = defaultdict(list)
    for group, key, target in corpus:
        if key not in cache:
            q = prepare(
                engine.lex, key, query(engine.lex, engine.mem, "实验", key, ""), ""
            )
            old = host.provisional_order(key, "", "", q.words, q.weights)
            changed = {
                name: promote(t, key, old, weights=q.weights)
                for name, t in variations.items()
            }
            if any(sorted(order) != sorted(old) for order in changed.values()):
                raise RuntimeError("different candidate sets")
            cache[key] = old, changed
        old, changed = cache[key]
        absent[group] += int(target not in old)
        for name, new in changed.items():
            for limit in (1, 6):
                outcome = transition(old, new, target, limit)
                bucket = group, name, limit
                totals[bucket][outcome] += 1
                if outcome == "lost" and len(examples[bucket]) < 2:
                    examples[bucket].append(
                        (
                            key,
                            target,
                            next(w for w in new[:limit] if w not in old[:limit]),
                        )
                    )
    print(
        "targets",
        len(corpus),
        "keys",
        len(cache),
        "absent",
        dict(absent),
        "ambiguous",
        sum(v > 1 for v in Counter(k for _, k, _ in corpus).values()),
    )
    for bucket, counts in sorted(totals.items()):
        print(*bucket, dict(counts), "loss examples", examples[bucket])
        if bucket[1:] == ("page", 1) and (counts["lost"] or counts["gained"]):
            raise RuntimeError("page-only changed first choice")


if __name__ == "__main__":
    with (
        tempfile.TemporaryDirectory() as temp,
        patch.dict(
            os.environ,
            {"LOCALAPPDATA": temp, "ProgramW6432": str(DATA / "empty-program-files")},
        ),
    ):
        run(evaluate)
