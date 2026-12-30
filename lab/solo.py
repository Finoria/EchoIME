"""Standalone experiment, launch with python -m lab.solo. No service or live data."""

import math
import os
import re
import sys
from functools import lru_cache
from pathlib import Path
from statistics import median
from time import perf_counter

from lab.build_solo import DATA, DB

if __name__ == "__main__":
    # Simulate a computer with no installed Cassotis runtime in this process only.
    os.environ["ProgramW6432"] = str(DATA / "empty-program-files")

from bench import resident
from cassotis import BASE, Dictionary
from completion import segment
from decoder import INITIALS
from echo_dual import verified_model
from lab.expand import Expansion, penalty
from lab.solo_domain import reserve_initial, vocabulary
from lab.solo_terms import Session
from lab.solo_typo import alternatives, prepare, suggestion
from memory import Memory
from pipeline import query
from predict import Superseded, fingerprint, rank

HERE = Path(__file__).resolve().parent


class NextCharacter:
    """One linear context path, with the same single-token leaves at every step."""

    def __init__(self, model, chars):
        import numpy as np

        self.model = model
        self.chars = tuple(chars)
        if not self.chars or any(len(c) != 1 for c in self.chars):
            raise ValueError("expected individual characters")
        self.targets = np.array([[model.vocab.get(c, 1)] for c in self.chars], np.int64)
        self.lengths = np.ones(len(self.chars), np.int64)
        self.size = min(64, model.limit - 1)
        self.positions = np.arange(self.size + 1, dtype=np.int64)
        self.visible = np.tri(self.size + 1, dtype=bool)

    def __call__(self, before):
        import numpy as np

        text = before[-self.size :]
        ids = np.array([2] + [self.model.vocab.get(c, 1) for c in text], np.int64)
        n = len(ids)
        scores = self.model.run(
            ids,
            self.positions[:n],
            self.visible[:n, :n],
            self.targets,
            np.full_like(self.targets, n - 1),
            self.lengths,
        )
        if scores.shape != self.lengths.shape or not np.isfinite(scores).all():
            raise ValueError("invalid character scores")
        best = int(scores.argmax())
        return self.chars[best], float(scores[best])


def sentence_order(key, q, ordered, scores):
    # Only challenge the dictionary prior for literal full-pinyin sentences.
    if (
        q.weights
        or not 13 <= len(key) <= 32
        or "纠错" in q.label
        or "'" in key
        or not 5 <= len(ordered[0]) <= 10
        or len(q.label.split()) != len(ordered[0])
        or any(s in INITIALS for s in q.label.split())
    ):
        return ordered
    first = ordered[0]
    peers = [w for w in ordered if len(w) == len(first)]
    best = max(peers, key=scores.get)
    if scores[best] - scores[first] > 0.55 * len(first):
        ordered.remove(best)
        ordered.insert(0, best)
    return ordered


def misleading_tail(text, tail):
    """Veto a whole suggestion before any Tab segment is shown."""
    clause = re.split(r"[，。！？；：、,.!?;:\r\n]", text[-32:])[-1]
    # Short echoes missed by the three-character copy check. Require
    # a grammatical anchor, rather than rejecting any repeated bigram.
    if len(tail) >= 2:
        if tail == "的" + clause[-2:] and len(clause) >= 2:
            return True
        for i in range(len(tail) - 1):
            pair = tail[i : i + 2]
            if not re.fullmatch(r"[一-鿿]{2}", pair):
                continue
            if pair + "的" in clause[-8:] and tail == pair:
                return True
            if (
                tail[:i].endswith(("一个", "一份", "一张"))
                and clause.endswith(("调节", "调整", "设置", "改成", "改为"))
                and pair in clause[-8:-2]
            ):
                return True
            if (
                i
                and tail[:i].endswith(("在", "到", "进"))
                and "把" + pair in clause[-8:]
                and tail[i + 2 :] in ("", "边上", "旁边", "里面", "上", "里", "中")
            ):
                return True
    # Distinguish machine states and settings from people in narrative prose.
    if tail == "的人":
        return bool(
            re.search(
                r"(?:网页|页面|网站|服务器|程序|文件|接口|系统)(?:加载|运行|上传|下载|连接|请求|启动|安装)(?:失败|出错|超时)$"
                r"|(?:一个|采用|使用)(?:异步|同步|并发|串行)$",
                clause,
            )
        )
    if tail in ("为一个人", "成一个人", "到一个人", "为一人"):
        return bool(
            re.search(
                r"(?:级别|等级|大小|分辨率|宽度|高度|亮度|音量|速度|参数值)(?:设置|调整|修改|更改|调节)$",
                clause,
            )
        )
    return False


def finish_tail(text, parts):
    """Check short setting completions and keep destination phrases intact."""
    if len(parts) < 2:
        return parts
    tail = "".join(parts[1:])
    # Avoid completing only the final 时 of a technical timeout.
    # Longer suggestions such as 间隔 and 代码 have their own meaning.
    if tail in ("间", "代", "候") and re.fullmatch(
        r"(?:连接|请求|响应|操作|等待|读取|登录|网络|访问|发送|接收|执行|缓存|支付|会话|交易|下载|上传)超时",
        text[-4:],
    ):
        return parts[:1]
    if tail in ("在一个", "到一起", "为一个月", "为一年", "为一天"):
        clause = re.split(r"[，。！？；：、,.!?;:\r\n]", text[-32:])[-1]
        # Multiple settings can legitimately be grouped together.
        if re.search(
            r"(?:亮度|音量|分辨率|宽度|高度|字号|字体大小|窗口的?大小|颜色|速度|参数值)"
            r"(?:设置|调整|调节|修改|更改)$",
            clause,
        ) and not re.search(r"和|与|以及|同时|一起|多个|两个|各个", clause):
            return parts[:1]
    # A dictionary cut like 到手 | 机上 strands half of 手机. Only
    # combine a short, complete location; leave following actions separate.
    if (
        len(parts) == 3
        and re.fullmatch(
            r"[到在进][一-鿿]{2,4}(?:上|下|里|中|旁边|里面|上面|下面)", tail
        )
        and not re.search(r"[了再后就又并把]", tail)
    ):
        return parts[0], tail
    return parts


class Solo:
    def __init__(self):
        if not DB.exists():
            raise FileNotFoundError("Run python -m lab.build_solo first")
        self.lex = Dictionary(DB)
        self.mem = Memory()
        self.session = Session(self.lex.decoder.readings, strengths=self.lex.strengths)
        self.homophones = {}
        for ch, syllables in self.lex.decoder.readings.items():
            for sy in syllables:
                self.homophones.setdefault(sy, []).append(ch)
        self.expansion = Expansion(self.lex)
        self.more = lru_cache(96)(self._more)
        self.wide = True
        self.technical = False
        self.prefix = None
        self.interrupted = lambda: False
        self.model = verified_model()
        chars = [
            w
            for (w,) in self.lex.db.execute(
                "SELECT text FROM dict_base WHERE length(text)=1 GROUP BY text ORDER BY max(weight) DESC LIMIT 1200"
            )
            if w in self.model.vocab
        ]

        self.next_char = NextCharacter(self.model, chars + list("，。！？"))

    def _more(self, key):
        # The independent dictionary builder indexes every word by the
        # initial of each full syllable, including polyphonic variants.
        return tuple(
            dict.fromkeys(
                w
                for (w,) in self.lex.db.execute(
                    """SELECT t.text FROM dict_jianpin j JOIN dict_base t ON j.word_id=t.id
               WHERE j.jianpin=? ORDER BY j.weight DESC,j.word_id LIMIT 1280""",
                    (key,),
                )
                if len(w) == 2
            )
        )

    def close(self):
        self.prefix = None
        self.more.cache_clear()
        self.session.forget()
        self.model.close()
        self.lex.close()
        self.mem.close()

    def lookup(self, key, before, after="", *, baseline=False, all_pages=False):
        key = key.strip().lower().replace("ü", "v").replace(" ", "'")
        words, scores = self.rank_candidates(key, before, after, baseline)
        words = self.session.promote(
            words, key, scores if before else None, before, after
        )
        return (words if all_pages else words[:18]), len(words)

    def rank_candidates(self, key, before, after, baseline=False, q=None):
        if q is None:
            q = query(self.lex, self.mem, "实验", key, before)
            if not baseline:
                q = prepare(self.lex, key, q, before)
        words, scores = self._rank(key, before, after, baseline, q)
        # Preserve existing first choices and all normal candidates.
        if not q.weights and not baseline:
            if getattr(q, "sentence", False):
                # Skip the second model pass for fluent literal sentences.
                pool = [w for w in q.repairs if w not in words]
                if (
                    pool
                    and words
                    and not after
                    and not self.interrupted()
                    and scores[words[0]] / len(words[0]) < -3.25
                ):
                    # Only revisit ambiguous splits on the inference worker. Use the
                    # dictionary first reading as a tie-breaker for near-equal scores.
                    leads = set()
                    for word, index in alternatives(self.lex.decoder, q.repair_paths):
                        if not index:
                            leads.add(word)
                        if word not in words and word not in pool:
                            pool.append(word)
                    if self.interrupted():
                        raise Superseded
                    guesses = self.model.score(before, pool)
                    best = max(
                        pool,
                        key=lambda w: guesses[w] / len(w) + (0.1 if w in leads else 0),
                    )
                    if (
                        guesses[best] / len(best)
                        > scores[words[0]] / len(words[0]) + 0.45
                    ):
                        words.insert(1, best)
            elif getattr(q, "contextual", False):
                if not after and not self.interrupted():
                    extra = suggestion(self.model, before, words, scores, q.repairs)
                    if extra:
                        words.insert(1, extra)
            else:
                words[3:3] = [w for w in getattr(q, "repairs", ()) if w not in words]
        if (
            self.wide
            and not baseline
            and len(key) == 2
            and key not in self.lex.decoder.syllables
            and len(words) >= 175
        ):
            words = self.supplement(key, before, after, words, scores)
        if not baseline and not after and not q.weights:
            reserve_initial(key, before, words, self.technical)
        # Append missing characters after the ranked list, never displacing
        # the original choices on a cold start.
        if key in self.homophones:
            words = list(dict.fromkeys([*words, *self.homophones[key]]))
        return words, scores

    def supplement(self, key, before, after, words, scores):
        # Never disturb the original ranking on routine lookups. A recent
        # echo can indicate the shortlist missed a low-frequency adjective.
        known = set(words)
        extra = [w for w in self.more(key) if w not in known]
        if not extra or len(words[0]) != 2 or words[0] not in before[-8:]:
            return words + extra
        # Use the first-character distribution to bound the number of new
        # branches in the causal scoring tree, independently of pool size.
        heads = list(dict.fromkeys(w[0] for w in extra))
        prior = self.model.score(before, heads)
        allowed = set(sorted(heads, key=prior.get, reverse=True)[:48])
        pool = [w for w in extra if w[0] in allowed]
        local = self.model.score(before, pool)
        scores.update(local)
        best = sorted(pool, key=local.get, reverse=True)[:6]
        check = words[:6] + best
        endings = [after[:4]] if after else ["，", "。"]
        values = {w: scores[w] / len(w) for w in check}
        self.rescore(before, check, endings, scores, values, 0.85 if after else 0.4)
        top = sorted(check, key=values.get, reverse=True)[:3]
        winner = next((w for w in top if w in best and w not in before[-8:]), None)
        if winner:
            words.insert(max(1, top.index(winner)), winner)
        return list(dict.fromkeys(words + best + extra))

    def sentences(self, key):
        """Recover full sentences pruned by the dictionary-only beam."""

        previous, self.prefix = self.prefix, None
        if not 4 <= len(key) <= 9 or not set(key) <= INITIALS:
            return []
        decoder = self.lex.decoder
        # Keep established whole-key terms ahead of unconstrained sentence guesses.
        if any(freq >= 700 for _, freq in decoder.terms(tuple(key))):
            return []
        # Adding an initial changes the previous final character's bigram pool.
        # Reuse only the earlier, identical search steps. Never cache user context.
        beam = [""]
        start = 0
        if previous and previous[0] == fingerprint(key[:-1]):
            beam = previous[1]
            start = len(key) - 2
        for i in range(start, len(key)):
            if self.interrupted():
                raise Superseded
            c = key[i]
            chars = [w for w, _ in decoder.terms((c,))]
            # Adjacent phrases can supply characters outside the single-letter top 12.
            for j in (i - 1, i):
                if 0 <= j < len(key) - 1:
                    chars.extend(
                        w[i - j] for w, _ in decoder.terms(tuple(key[j : j + 2]))
                    )
            chars = [
                ch
                for ch in dict.fromkeys(chars)
                if ch in self.model.vocab
                and any(s.startswith(c) for s in decoder.readings.get(ch, ()))
            ]
            pool = [prefix + ch for prefix in beam for ch in chars]
            scores = self.model.score("", pool)
            beam = sorted(pool, key=scores.get, reverse=True)[:10]
            if i == len(key) - 2:
                self.prefix = (fingerprint(key), beam)
        if self.interrupted():
            raise Superseded
        return beam

    def right_pool(self, ordered, after):
        # Keep all 18 original contenders. Admit a few additional words
        # supported by an indexed phrase crossing the cursor.
        pairs = {w + after[:2]: w for w in ordered[18:192] if len(w) == 2}
        if not pairs:
            return []
        marks = ",".join("?" for _ in pairs)
        return [
            pairs[text]
            for (text,) in self.lex.db.execute(
                f"SELECT text FROM dict_base_word_frequency WHERE text IN ({marks}) "
                "AND score >= 700 ORDER BY score DESC,text LIMIT 6",
                tuple(pairs),
            )
        ]

    def _rank(self, key, before, after, baseline, q):
        extra = (
            self.expansion.extra(key)
            if before or key not in self.lex.decoder.syllables
            else ()
        )
        words = list(dict.fromkeys([*q.words, *extra]))
        if not words:
            return [], {}
        if not baseline and not q.weights and not before and not after:
            words = list(dict.fromkeys(words + self.sentences(key)))
        else:
            self.prefix = None
        scores = self.model.score(before, words)
        weights = {
            w: q.weights.get(w, 0)
            + 0.18 * i
            - (0 if before else penalty(i, len(words) > len(q.words)))
            for i, w in enumerate(words)
        }
        if baseline or not (before or after):
            ordered = rank(words, weights, scores)
            if not baseline:
                ordered = sentence_order(key, q, ordered, scores)
            return ordered, scores
        # Compare lengths without the legacy log-score floor, which tied rare words.
        values = {w: scores[w] / len(w) + q.weights.get(w, 0) for w in words}
        if self.technical and len(key) >= 2 and not after:
            active = vocabulary(
                before,
                tools=not q.weights
                and len(key) == 2
                and all(c in INITIALS for c in key)
                and key not in self.lex.decoder.syllables,
            )
            for w in active.keys() & values.keys():
                if w not in before[-8:]:
                    values[w] += active[w]
        ordered = sorted(words, key=values.get, reverse=True)
        shortlist = ordered[:18]
        extended = (
            len(after) >= 2
            and not q.weights
            and 2 <= len(key) <= 6
            and key not in self.lex.decoder.syllables
        )
        if extended:
            shortlist.extend(self.right_pool(ordered, after))
        # Prefer a coherent continuation into existing text. At the end of
        # a line use a weaker estimate of whether a phrase could end here.
        endings = [after[:4]] if after else ["，", "。"]
        weak = self.rescore(
            before, shortlist, endings, scores, values, 0.85 if after else 0.4
        )
        if len(key) >= 2 and not q.weights and (len(before) >= 2 or len(after) >= 2):
            self.phrase_bonus(before, after, shortlist, values, weak)
            if not after and len(key) <= 6 and key not in self.lex.decoder.syllables:
                if len(key) <= 4:
                    self.nearby(before, key, shortlist, values)
                self.left_phrases(before, key, shortlist, values)
        result = sorted(shortlist, key=values.get, reverse=True)
        if len(shortlist) > 18:
            promoted = set(shortlist[18:])
            result.extend(w for w in ordered[18:] if w not in promoted)
        else:
            result.extend(ordered[18:])
        return result, scores

    def left_phrases(self, before, key, words, values):
        # In requests like "请查询一下", a compound ending in the verb
        # ("航班查询") also supports its noun as the next word.
        mixed = len(key) > 2
        if key[-1] not in INITIALS or (
            mixed and key[:-1] not in self.lex.decoder.syllables
        ):
            return
        match = re.search(
            r"(?:请|帮我|需要|先|想|可以|记得|正在|准备|要|再)([一-鿿]{2})(?:一下|这个|这些|这份|这段|这张|你的|我的|了)?\Z",
            before,
        )
        pairs = {}
        if match:
            verb = match[1]
            pairs.update({w + verb: w for w in words if len(w) == 2})
        # The original short-gap pass only covers pure initials.
        if mixed:
            for gap in (
                "的",
                "了",
                "一下",
                "这个",
                "这段",
                "这份",
                "这些",
                "我的",
                "你的",
            ):
                if before.endswith(gap):
                    stem = before[: -len(gap)]
                    for size in (2, 3):
                        if len(stem) >= size:
                            pairs.update(
                                {stem[-size:] + w: w for w in words if len(w) == 2}
                            )
        if not pairs:
            return
        marks = ",".join("?" for _ in pairs)
        found = {
            pairs[text]
            for (text,) in self.lex.db.execute(
                f"SELECT text FROM dict_base_word_frequency WHERE text IN ({marks}) AND score>=740",
                tuple(pairs),
            )
        }
        readings = self.lex.decoder.readings
        for word in found:
            if mixed and key[:-1] not in readings.get(word[0], ()):
                continue
            if any(p.startswith(key[-1]) for p in readings.get(word[1], ())):
                values[word] += 1.5

    def nearby(self, before, key, words, values):
        # Only bridge a short grammatical gap, never punctuation or another clause.
        if any(c in "aeiouv'" for c in key):
            return
        endings = (
            "的",
            "了",
            "着",
            "过",
            "没有",
            "一个",
            "一些",
            "一下",
            "这个",
            "这段",
            "有些",
            "正常",
            "正在",
            "已经",
        )
        if not before.endswith(endings):
            return
        prefixes = set()
        for gap in range(1, 5):
            if len(before) < gap + 2:
                break
            if not all("\u3400" <= c <= "\u9fff" for c in before[-gap:]):
                break
            for size in (2, 3):
                prefix = before[-gap - size : -gap]
                if len(prefix) == size and not prefix.endswith(
                    ("的", "了", "个", "些", "们", "一下", "什么", "需要", "可以")
                ):
                    prefixes.add(prefix)
        pairs = {
            prefix + word: word
            for prefix in prefixes
            for word in words
            if len(word) == len(key) and len(word) + len(prefix) <= 6
        }
        if not pairs:
            return
        marks = ",".join("?" for _ in pairs)
        boosts = {}
        for phrase, score in self.lex.db.execute(
            f"SELECT text,score FROM dict_base_word_frequency WHERE text IN ({marks}) AND score >= 700",
            tuple(pairs),
        ):
            word = pairs[phrase]
            boosts[word] = max(boosts.get(word, 0), min(1.5, (score - 600) / 80))
        for word, boost in boosts.items():
            values[word] += boost

    def phrase_bonus(self, before, after, words, values, weak=()):
        # Require at least two characters on each side of the join. Use
        # the strongest match once, even when both sides support a word.
        pairs = {}
        for word in words:
            if not 2 <= len(word) <= 4:
                continue
            for size in range(2, 7 - len(word)):
                # At the right-context score floor, a familiar left phrase
                # alone cannot justify overriding the original model.
                if len(before) >= size and not (after and word in weak):
                    pairs.setdefault(before[-size:] + word, set()).add(word)
                if len(after) >= size:
                    pairs.setdefault(word + after[:size], set()).add(word)
        if not pairs:
            return
        marks = ",".join("?" for _ in pairs)
        boosts = {}
        for phrase, score in self.lex.db.execute(
            f"SELECT text,score FROM dict_base_word_frequency WHERE text IN ({marks})",
            tuple(pairs),
        ):
            for word in pairs[phrase]:
                boosts[word] = max(boosts.get(word, 0), min(2.0, (score - 650) / 55))
        for word, boost in boosts.items():
            values[word] += boost

    def rescore(self, before, shortlist, endings, scores, values, weight):
        joint = self.model.score(
            before, [w + end for w in shortlist for end in endings]
        )
        weak = set()
        for w in shortlist:
            evidence = math.log(
                sum(
                    math.exp(max(-80, min(0, joint[w + end] - scores[w])))
                    for end in endings
                )
            )
            if evidence <= -8:
                weak.add(w)
            values[w] += max(-8, evidence) * weight
        return weak

    def complete(
        self, before, word, cancelled=lambda: False, *, filtered=True, mode="均衡"
    ):
        suffix = ""
        logs = []
        for _ in range(8):
            if cancelled():
                return ()
            ch, score = self.next_char(before + word + suffix)
            if ch in "，。！？" or score < -3.9 or (not suffix and word.endswith(ch)):
                break
            suffix += ch
            logs.append(score)
        parts = segment(word, suffix, logs, self.lex.strengths(suffix), mode=mode)
        while len(parts) > 1 and parts[-1][-1] in "的为因所和与及在把被向从由将让但如":
            parts = parts[:-1]
        if not filtered:
            return parts
        return finish_tail(before + word, self.filter_tail(before, word, parts))

    def filter_tail(self, before, word, parts):
        parts = self.trim_tail(before, word, parts)
        if len(parts) > 1 and misleading_tail(before + word, "".join(parts[1:])):
            return (word,)
        return parts

    def trim_tail(self, before, word, parts):
        tail = "".join(parts[1:])
        if not tail:
            return parts
        # Avoid copying a phrase from the current clause back onto its end.
        recent = (before + word)[-32:]
        if any(tail[i : i + 3] in recent for i in range(len(tail) - 2)):
            return (word,)
        # A noun suffix may complete just the final character of an already
        # complete noun (碗筷 + 子). Keep particles and known whole extensions.
        if 2 <= len(word) <= 5 and tail in ("子", "园", "头", "儿"):
            known = self.lex.strengths(word + tail)
            if known.get(word[-1] + tail, 0) >= 800 and word + tail not in known:
                return (word,)
        # A strong overlapping word can hijack the selected word's final
        # character (e.g. 对白 + 色的感觉). Keep genuine extensions.
        if len(word) >= 2 and len(tail) >= 2:
            known = self.lex.strengths(word[-4:] + tail[:3])
            start = 2 if tail[0] in "的了着过" else 1
            overlap = max(known.get(word[-1] + tail[:n], 0) for n in range(start, 3))
            extension = max(known.get(word[-4:] + tail[:n], 0) for n in (1, 2, 3))
            if overlap >= 880 and overlap - extension >= 200:
                return (word,)
        if tail.endswith(("的一个", "的话", "的是")) or tail == "到了":
            return (word,)
        return parts


def evaluate():
    start = perf_counter()
    engine = Solo()
    print("load ms", round((perf_counter() - start) * 1000, 1))
    try:
        for name in ("cases.txt", "holdout.txt"):
            results = []
            for line in (HERE / name).read_text("utf8").splitlines():
                _, before, target, *keys = line.split()
                for form, key in enumerate(keys):
                    t = perf_counter()
                    words, _ = engine.lookup(key, before)
                    ms = (perf_counter() - t) * 1000
                    results.append(
                        (form, words.index(target) + 1 if target in words else 99, ms)
                    )
            for form in (0, 1, 2, None):
                rows = [r for r in results if form is None or r[0] == form]
                times = sorted(r[2] for r in rows)
                print(
                    name,
                    form,
                    len(rows),
                    [sum(r[1] <= n for r in rows) for n in (1, 6, 18)],
                    "median/p95",
                    round(median(times), 2),
                    round(times[math.ceil(0.95 * len(times)) - 1], 2),
                )
        for before, key in [
            ("", "wojt"),
            ("", "nihao"),
            ("请大家按顺序", "yiyi"),
            ("我觉得这个角色的", "dongzuo"),
            ("我们明天", "zaishang"),
            ("这件", "shi"),
            ("", "wjt"),
            ("我想", "qu"),
            ("", "xiexie"),
        ]:
            words, _ = engine.lookup(key, before)
            t = perf_counter()
            print(
                before,
                key,
                words[:3],
                engine.complete(before, words[0]),
                round((perf_counter() - t) * 1000, 2),
            )
        print("MiB", resident())
    finally:
        engine.close()


if __name__ == "__main__":
    assert BASE is None
    if "--bench" in sys.argv:
        evaluate()
    else:
        from lab.solo_ui import run

        run(Solo)
