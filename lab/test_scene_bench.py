"""Offline tests for predeclared labels, input compatibility and pair integrity."""

import sqlite3
import unittest
from contextlib import closing
from dataclasses import replace

from lab.scene_bench import (
    changes,
    fingerprint,
    rank_labels,
    report,
    summarize,
    verify_run,
)
from lab.scene_report import page_data
from lab.scene_set import (
    DuplicateIndex,
    Lexicon,
    fixtures,
    history,
    parse,
    prepare,
    signatures,
    trials_for,
    validate,
)
from lab.scene_trace import diagnose, index_position, stage


class SceneTests(unittest.TestCase):
    def test_equivalent_only_when_keys_match(self):
        row = parse("run D001 有空请给我 回消息/hui.xiao.xi - ~回信息/hui.xin.xi")
        examples = trials_for(row, "word")
        self.assertEqual([e.case.key for e in examples], ["huixiaoxi", "hxx", "huixx"])
        self.assertEqual(
            [e.equivalents for e in examples], [(), ("回信息",), ("回信息",)]
        )
        self.assertEqual(examples[0].case.after, "")
        self.assertEqual(len({e.case.group for e in examples}), 1)

    def test_intent_never_becomes_a_synonym(self):
        row = parse("run P01 请替我订 三间/san.jian 房 ?四间/si.jian")
        full, initial, mixed = trials_for(row, "word")
        self.assertEqual(initial.intents, ("四间",))
        self.assertEqual(full.intents, ())
        self.assertEqual(mixed.intents, ())
        self.assertEqual(rank_labels(initial, ["四间", "三间"]), (2, 2, 1))
        self.assertEqual(rank_labels(initial, ["四间"]), (0, 0, 1))
        self.assertEqual(rank_labels(initial, []), (0, 0, 0))

    def test_head_ambiguity_and_mixed_keys(self):
        a = parse("run C01 桌上的 火柴/huo.chai -")
        b = parse("run C01 手上的 火柴盒/huo.chai.he -")
        self.assertEqual(a.primary.keys[-1], b.primary.keys[-1])
        self.assertEqual(a.primary.keys[-1], "huoch")
        validate([a, b])
        for pair in (
            [a],
            [a, replace(b, partition="hold")],
            [a, parse("run C01 手上的 演唱会/yan.chang.hui -")],
        ):
            with self.assertRaises(ValueError):
                validate(pair)

    def test_malformed_or_unreachable_alternative_rejected(self):
        for line in (
            "run D01 上文 长夜/ye -",
            "hold T02 主题 代码/Dai.ma -",
            "run P01 给我 三间/san.jian - 三套/san.tao",
            "run P01 给我 三间/san.jian - ~你好/ni.hao",
            "hold P01 给我 三间/san.jian - ?三间/san.jian",
            "run D001 天空 白云/bai.yun - ?乌云/wu.yun",
            "bad L03 好呀 来吧/lai.ba -",
            "run D03 笑话 来吧/lai.ba 特别特别特别特别特别特别长",
        ):
            with self.subTest(line=line), self.assertRaises(ValueError):
                parse(line)

    def test_normalization_near_match_and_distinct_context(self):
        index = DuplicateIndex()
        index.add("请把第 ３ 个文件移到我的桌面！", "old")
        self.assertEqual(index.similar("请把第9个文件移到我的桌面"), "old")
        self.assertEqual(index.similar("请把第３个文件移到我的桌面上"), "old")
        self.assertIsNone(index.similar("火车站旁边的售票亭"))
        a = parse("run D03 快递到了先 放在/fang.zai 门卫那里")
        self.assertIn("快递到了先放在门卫那里", signatures(a))

    def test_cross_split_reused_target_alias_or_pronunciation(self):
        a = parse("run D01 先给他 回消息/hui.xiao.xi - ~回信息/hui.xin.xi")
        for line in (
            "hold L02 还不肯 回信息/hui.xin.xi 吗",
            "hold T03 那个程序会弹出 灰消息/hui.xiao.xi -",
            "hold L02 他山之石 回消息/hui.xiao.xi -",
            "hold L01 先给他 包扎/bao.za -",
        ):
            with self.subTest(line=line), self.assertRaises(ValueError):
                validate([a, parse(line)])

    def test_history_blocks_exact_or_near_matches(self):
        row = parse("run D01 我今晚想吃 糖醋鱼/tang.cu.yu -")
        for old in [({"糖醋鱼"}, []), (set(), ["我今晚想吃糖醋鱼！"])]:
            with self.assertRaises(ValueError):
                validate([row], old)

    def test_word_and_pronunciation_are_separate(self):
        item = parse("run T01 再测一次 重载/chong.zai -")
        lex = Lexicon({"重": ["chong", "zhong"], "载": ["zai"]}, {"重载": {"zhongzai"}})
        self.assertEqual(lex.label(item.primary), "reading")
        self.assertEqual(Lexicon(lex.readings, {}).label(item.primary), "missing")
        lex.entries["重载"].add("chongzai")
        self.assertEqual(lex.label(item.primary), "word")
        with self.assertRaises(ValueError):
            lex.label(parse("run T02 修订 重载/zhong.zhai -").primary)

    def test_reserved_not_run_and_wrong_reading_in_alias_detected(self):
        lex = Lexicon(
            {"三": ["san"], "四": ["si"], "天": ["tian"], "风": ["feng"], "雨": ["yu"]},
            {},
        )
        rows = [
            parse("run P01 需要 三天/san.tian - ?四天/si.tian"),
            parse("hold T01 窗外 风雨/feng.yu -"),
        ]
        data = prepare(rows, lex, (set(), []))
        self.assertEqual(len(data), 3)
        self.assertEqual({x.case.target for x in data}, {"三天"})
        rows[0] = parse("run P01 需要 三天/san.tian - ?四天/sa.tian")
        with self.assertRaises(ValueError):
            prepare(rows, lex, (set(), []))

    def test_frozen_set_and_group_sizes(self):
        rows = fixtures()
        validate(rows, history())
        self.assertEqual(sum(r.partition == "run" for r in rows), 252)
        self.assertEqual(sum(r.partition == "hold" for r in rows), 36)

    def test_summary_counts_sixth_but_not_seventh(self):
        row = parse("run D001 麻烦你 回消息/hui.xiao.xi - ~回信息/hui.xin.xi")
        ex = trials_for(row, "word")[1]
        result = {"candidates": list("甲乙丙丁戊") + ["回信息", "回消息"], "ms": 2}
        stats = summarize([(ex, result)])
        self.assertEqual(stats["strict6"], 0)
        self.assertEqual(stats["equivalent6"], 1)
        self.assertEqual(stats["intent6"], 1)
        self.assertEqual(stats["n"], 1)

    def test_result_manifest_and_label_binding(self):
        ex = trials_for(
            parse("run D001 麻烦你 回消息/hui.xiao.xi - ~回信息/hui.xin.xi"), "word"
        )
        self.assertNotEqual(fingerprint(ex), fingerprint(ex[::-1]))
        self.assertNotEqual(
            fingerprint(ex), fingerprint([replace(e, equivalents=()) for e in ex])
        )
        rows = [
            {
                "candidates": ["回信息", "回消息"],
                "ms": 1,
                "first": "回信息",
                "rank": 2,
                "trial_id": fingerprint([e]),
            }
            for e in ex
        ]
        run = {"manifest": "abc", "variant": "base", "results": rows}
        verify_run(ex, run, "abc", "base")
        for obj in (
            dict(run, manifest="stale"),
            dict(run, variant="split"),
            dict(run, results=rows[::-1]),
            dict(run, results=rows[:-1]),
            dict(run, results=[dict(rows[0], rank=1)] + rows[1:]),
            dict(run, results=[dict(rows[0], ms=float("nan"))] + rows[1:]),
        ):
            with self.assertRaises(ValueError):
                verify_run(ex, obj, "abc", "base")

    def test_gains_and_losses_not_hidden_by_equal_totals(self):
        a = {"rank": 1, "first": "对"}
        b = {"rank": 2, "first": "错"}
        missed = {"rank": 0, "first": ""}
        self.assertEqual(changes([a, b, missed], [b, a, missed], 1), (1, 1))
        self.assertEqual(changes([a, b, missed], [b, a, b], 6), (1, 0))
        with self.assertRaises(ValueError):
            changes([a], [], 1)

    def test_page_keeps_rank_beyond_visible_six_and_scores_alternatives(self):
        ex = trials_for(
            parse("run D001 麻烦你 回消息/hui.xiao.xi - ~回信息/hui.xin.xi"), "word"
        )[1]
        hit = {"candidates": ["回信息", *"甲乙丙丁戊", "回消息"], "ms": 1}
        variants = ("base", "split", "guard", "dual", "dual_split")
        runs = {k: [hit] for k in variants}
        data = page_data([ex], runs)
        self.assertEqual(
            data["rows"][0]["hits"][0], [(7, 1, 1), hit["candidates"][:6], 1]
        )
        for bad in (dict(runs, dual=[]), {"base": [hit]}, dict(runs, other=[hit])):
            with self.assertRaises(ValueError):
                page_data([ex], bad)

    def test_trace_separates_missing_pool_shortlist_and_final(self):
        self.assertEqual(stage(False, False, 0), "未入候选池")
        self.assertEqual(stage(True, False, 0), "未入精排")
        self.assertEqual(stage(True, True, 0), "精排后未进前18")
        self.assertEqual(stage(True, True, 18), "精排第2至18")
        self.assertEqual(stage(True, True, 1), "首选")
        with self.assertRaises(ValueError):
            stage(True, False, 1)

    def test_trace_requires_matching_candidate_order_and_trial(self):
        ex = trials_for(parse("run D001 麻烦你 回消息/hui.xiao.xi -"), "word")[1]
        ref = {
            "rank": 1,
            "candidates": ["回消息", "回信息"],
            "trial_id": fingerprint([ex]),
        }
        event = (False, True, 32, True, 18, None)
        for changed in (
            dict(ref, candidates=ref["candidates"][::-1]),
            dict(ref, trial_id="stale"),
        ):
            with self.assertRaises(ValueError):
                list(diagnose([ex], [event], [changed], [ref], [ref]))
        rows = list(diagnose([ex], [event], [ref], [ref], [ref]))
        self.assertEqual(rows[0]["所在阶段"], "首选")

    def test_trace_index_preserves_weight_and_id_order_beyond_cutoff(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.executescript("""
              CREATE TABLE dict_jianpin(jianpin TEXT, word_id INTEGER, weight REAL);
              CREATE TABLE dict_base(id INTEGER, text TEXT);
            """)
            db.executemany(
                "INSERT INTO dict_base VALUES (?,?)", ((i, str(i)) for i in range(193))
            )
            db.executemany(
                "INSERT INTO dict_jianpin VALUES ('xh',?,?)",
                ((i, int(i == 192)) for i in range(193)),
            )
            self.assertEqual(index_position(db, "xh", "192"), 1)
            self.assertEqual(index_position(db, "xh", "191"), 193)
            self.assertEqual(index_position(db, "other", "191"), 0)

    def test_dual_extension_compared_with_unmodified_dual(self):
        case = trials_for(parse("run D001 麻烦你 回消息/hui.xiao.xi -"), "word")[0]
        hit = {"rank": 1, "first": "回消息", "candidates": ["回消息"], "ms": 1}
        miss = {"rank": 0, "first": "别的", "candidates": ["别的"], "ms": 1}
        result = report([case], {"base": [miss], "dual": [hit], "dual_split": [hit]})
        self.assertEqual(result["all"]["dual_split"]["gains1"], 0)
        self.assertEqual(result["all"]["dual_split"]["relative_to"], "dual")
        self.assertEqual(result["all"]["dual"]["gains1"], 1)
