"""Shared personal preferences use a fixed common vocabulary, never private names."""

import math

from spaces import join_write

COMMON = {
    "我",
    "你",
    "他",
    "她",
    "它",
    "这",
    "那",
    "是",
    "时",
    "事",
    "试",
    "在",
    "再",
    "做",
    "作",
    "的",
    "地",
    "得",
    "了",
    "吗",
    "呢",
    "吧",
    "啊",
    "呀",
    "哦",
    "嗯",
    "诶",
    "哈",
    "行",
    "好",
    "可以",
    "好的",
    "好吧",
    "欧克",
    "收到",
    "知道",
    "明白",
    "没事",
    "没有",
    "好啦",
    "感谢",
    "谢谢",
    "辛苦",
    "不用",
    "可以的",
    "可能",
    "应该",
    "或许",
    "就是",
    "确实",
    "觉得",
    "我觉得",
    "我想",
    "我们",
    "一下",
    "先",
    "继续",
    "开始",
    "之前",
    "之后",
    "目前",
    "现在",
    "今天",
    "明天",
    "还是",
    "但是",
    "然后",
    "所以",
    "因为",
    "如果",
    "怎么",
    "为什么",
    "这个",
    "那个",
    "什么",
    "一起",
    "已经",
    "需要",
    "问题",
    "确认",
    "意义",
    "异议",
    "一一",
    "时间",
    "事情",
    "没问题",
    "不好意思",
    "麻烦你",
    "了解",
    "好嘞",
    "对",
    "好呀",
    "好啊",
}


def remember(mem, scope, py, word):
    if word not in COMMON:
        return
    now = mem.clock()
    with join_write(mem.db):
        mem.db.execute(
            """INSERT INTO echo_habits VALUES (?,?,?,1,?)
        ON CONFLICT(scope,py,word) DO UPDATE SET n=CASE WHEN stamp<=? THEN 1 ELSE min(32,n+1) END, stamp=excluded.stamp""",
            (scope, py, word, now, now - 30 * 86400),
        )


def boost(mem, py, words, weights):
    for w, n in mem.db.execute(
        """SELECT word,sum(n) FROM echo_habits WHERE py=? AND stamp>?
                                 GROUP BY word HAVING sum(n)>=2""",
        (py, mem.clock() - 30 * 86400),
    ):
        if w in COMMON and w in words:
            weights[w] = weights.get(w, 0) + min(1.35, math.log2(n) * 0.42)
