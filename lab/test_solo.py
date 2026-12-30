"""Run as python -m lab.test_solo in a fresh process."""

import ctypes
import os
import tkinter as tk
import unittest
from pathlib import Path

from lab.build_solo import DATA

if __name__ == "__main__":
    os.environ["ProgramW6432"] = str(DATA / "empty-program-files")

from lab.solo import BASE, Solo
from lab.solo_terms import Session, resolve
from lab.solo_ui import Preview


@unittest.skipUnless(__name__ == "__main__", "requires isolated runner")
class Independent(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = Solo()
        cls.addClassCleanup(cls.engine.close)

    def test_isolated(self):
        self.assertIsNone(BASE)
        self.assertFalse(
            ctypes.windll.kernel32.GetModuleHandleW(
                "cassotis_pinyin_transformer_ort.dll"
            )
        )
        self.assertEqual(
            self.engine.mem.db.execute("PRAGMA database_list").fetchone()[2], ""
        )
        self.assertEqual(
            self.engine.lex.db.execute("PRAGMA query_only").fetchone()[0], 1
        )

    def test_spellings(self):
        for key in ("wojintian", "wjt", "wojt"):
            self.assertEqual(self.engine.lookup(key, "")[0][0], "我今天")
        self.assertEqual(self.engine.lookup("xi'an", "")[0][0], "西安")

    def test_sentence_homophones(self):
        e = self.engine
        for raw, target in (
            ("nizaiyuanlidengwo", "你在院里等我"),
            ("woxiangquhebei", "我想去河北"),
            ("woxianghebeikafei", "我想喝杯咖啡"),
        ):
            self.assertEqual(e.lookup(raw, "")[0][0], target)
        for raw, target in (
            ("woxianghebeiafei", "我想喝杯咖啡"),
            ("jintianwomnqunali", "今天我们去哪里"),
        ):
            self.assertEqual(e.lookup(raw, "")[0][1], target)

    def test_sentence_prior_guards(self):
        from lab.solo import sentence_order
        from pipeline import Query

        raw = "nizaiyuanlidengwo"
        words = ["你在原里等我", "你在院里等我"]
        q = Query(raw, "ni zai yuan li deng wo", words, {}, {})
        scores = dict(zip(words, (-30, -29), strict=True))
        self.assertEqual(sentence_order(raw, q, words.copy(), scores), words)
        scores[words[1]] = -20
        self.assertEqual(sentence_order(raw, q, words.copy(), scores)[0], words[1])
        q.weights[words[0]] = 1
        self.assertEqual(sentence_order(raw, q, words.copy(), scores), words)

    def test_long_typo_recovery(self):
        from lab.solo_typo import prepare
        from pipeline import query

        e = self.engine
        key = "womenmingtanzaishuo"
        old = query(e.lex, e.mem, "实验", key, "")
        first = e.rank_candidates(key, "", "", q=old)[0][0]
        self.assertEqual(e.lookup(key, "")[0][:2], [first, "我们明天再说"])
        self.assertNotIn("我们明天再说", e.lookup(key, "", "吧")[0])
        raw = "woxiangquuchaoshi"
        fallback = prepare(e.lex, raw, query(e.lex, e.mem, "实验", raw, ""))
        self.assertIn("纠错", fallback.label)
        self.assertEqual(e.lookup(raw, "")[0][0], "我想去超市")

    def test_long_typo_fluent(self):
        from unittest.mock import patch

        e = self.engine
        with patch.object(e.model, "score", wraps=e.model.score) as score:
            self.assertEqual(e.lookup("wojintianbushangban", "")[0][0], "我今天不上班")
            self.assertEqual(score.call_count, 1)

    def test_long_typo_guards(self):
        from lab.solo_typo import prepare, splits, variants
        from pipeline import query

        e = self.engine
        raw = "womenmingtanzaishuo"
        edits = set(variants(raw))
        paths = splits(raw, e.lex.decoder.syllables)
        self.assertTrue(0 < len(paths) <= 40)
        self.assertTrue(all("".join(path) in edits for path in paths))
        for key in ("women'mingtanzaishuo", "a" * 33, "wjtbsbwjtbsbwjtbsb"):
            q = query(e.lex, e.mem, "实验", key, "")
            self.assertIs(prepare(e.lex, key, q), q)
        q = query(e.lex, e.mem, "实验", raw, "")
        q.weights["我们明谈在说"] = 1
        self.assertIs(prepare(e.lex, raw, q), q)

    def test_typo_recovery(self):
        from pipeline import query

        e = self.engine
        for key, target in (
            ("beijng", "北京"),
            ("shuujuku", "数据库"),
            ("shurufs", "输入法"),
            ("shujuki", "数据库"),
            ("beijnig", "北京"),
        ):
            original = query(e.lex, e.mem, "实验", key, "")
            old = e.rank_candidates(key, "", "", q=original)[0]
            words = e.lookup(key, "")[0]
            self.assertIn(target, words[:6])
            if old:
                self.assertEqual(words[:3], old[:3])
            self.assertEqual(len(words), len(set(words)))

    def test_contextual_typo(self):
        e = self.engine
        ctx = "手机快没电了，需要更换"
        self.assertEqual(e.lookup("dianci", ctx)[0][:2], ["电磁", "电池"])
        self.assertEqual(e.lookup("xuedi", "我们要认真")[0][1], "学习")
        self.assertNotIn("电池", e.lookup("dianci", "物理老师讲解了")[0])
        self.assertNotIn("学习", e.lookup("xuedi", "大雪过后走在")[0])

    def test_contextual_typo_guards(self):
        from lab.solo_typo import prepare
        from pipeline import query

        e = self.engine
        for left, right in (("更换", ""), ("需要更换。", ""), ("需要更换", "波")):
            self.assertNotIn("电池", e.lookup("dianci", left, right)[0])
        q = query(e.lex, e.mem, "实验", "dianci", "需要更换")
        q.weights["电磁"] = 2
        self.assertIs(prepare(e.lex, "dianci", q, "需要更换"), q)

    def test_typo_boundaries(self):
        from lab.solo_typo import prepare
        from pipeline import query

        e = self.engine
        for key in ("dianci", "xuedi", "shi", "wjtbsb", "xi'an", "beijnig", "a" * 17):
            q = query(e.lex, e.mem, "实验", key, "")
            self.assertIs(prepare(e.lex, key, q), q)
        q = query(e.lex, e.mem, "实验", "beijng", "")
        q.weights["北境"] = 4
        self.assertIs(prepare(e.lex, "beijng", q), q)
        self.assertEqual(e.lookup("dianci", "")[0][0], "电磁")

    def test_sentence_initials(self):
        for key, expected in (
            ("wjtbsb", "我今天不上班"),
            ("nsmshhl", "你什么时候回来"),
            ("ycdl", "远程登录"),
        ):
            self.assertEqual(self.engine.lookup(key, "")[0][0], expected)
        for key in ("wjt", "wojt", "w'j't", "w" * 10, "czxt"):
            self.assertEqual(self.engine.sentences(key), [])
        for word in self.engine.sentences("wjtbsb"):
            for c, k in zip(word, "wjtbsb", strict=True):
                self.assertTrue(
                    any(p.startswith(k) for p in self.engine.lex.decoder.readings[c])
                )

    def test_sentence_reuse(self):
        from unittest.mock import patch

        e = self.engine
        for key in ("wjtbsb", "nsmshhl", "wxqcs", "wzkds"):
            e.prefix = None
            expected = e.sentences(key)
            e.sentences(key[:-1])
            with patch.object(e.model, "score", wraps=e.model.score) as score:
                self.assertEqual(e.sentences(key), expected)
                # wxqc is a protected whole term (微型汽车), so wxqcs has no prior beam.
                self.assertEqual(score.call_count, 5 if key == "wxqcs" else 2)
        # Same length, different prefix must start a fresh search.
        e.sentences("wjtb")
        with patch.object(e.model, "score", wraps=e.model.score) as score:
            e.sentences("wxqcs")
            self.assertEqual(score.call_count, 5)

    def test_sentence_cancel(self):
        from unittest.mock import patch

        from predict import Superseded

        e = self.engine
        with (
            patch.object(e, "interrupted", return_value=True),
            patch.object(e.model, "score") as score,
        ):
            with self.assertRaises(Superseded):
                e.sentences("wxqcs")
            score.assert_not_called()
        self.assertIsNone(e.prefix)

    def test_sentence_scope(self):
        from unittest.mock import patch

        from pipeline import query

        with patch.object(self.engine, "sentences", side_effect=AssertionError):
            self.engine.lookup("wjtbsb", "之前")
            self.engine.lookup("wjtbsb", "", "之后")
            q = query(self.engine.lex, self.engine.mem, "实验", "wjtbsb", "")
            q.weights[q.words[0]] = 8
            self.engine.rank_candidates("wjtbsb", "", "", q=q)

    def test_context(self):
        self.assertEqual(self.engine.lookup("yiyi", "")[0][0], "意义")
        self.assertEqual(self.engine.lookup("yiyi", "请大家按顺序")[0][0], "一一")

    def setUp(self):
        r = tk.Tk()
        r.withdraw()
        self.addCleanup(r.destroy)
        self.engine.session = Session(
            self.engine.lex.decoder.readings, strengths=self.engine.lex.strengths
        )
        self.engine.technical = False
        self.app = Preview(r, self.engine)
        self.addCleanup(self.app.stop)

    def test_tab_destination_preview(self):
        a = self.app
        a.text.set("更新之前先把文件")
        a.raw.set("baocun")
        a.stop()
        a.suggest()
        self.assertEqual(a.tail, ["到手机上"])
        a.tab()
        self.assertEqual(a.text.get(), "更新之前先把文件保存")
        a.tab()
        self.assertEqual(a.text.get(), "更新之前先把文件保存到手机上")
        self.assertFalse(a.tail)

    def test_tab(self):
        a = self.app
        a.raw.set("wojt")
        a.stop()
        a.suggest()
        self.assertEqual(len(a.tail), 2)
        expected = a.text.get() + a.words[0] + "".join(a.tail)
        for _ in range(3):
            a.tab()
        self.assertEqual(a.text.get(), expected)
        self.assertFalse(a.tail)
        self.assertFalse(self.engine.mem.items())

    def test_right_context(self):
        a = self.app
        for suffix, want in [("服", "衣"), ("本书", "一")]:
            a.text.set("我想买" + suffix)
            a.output.icursor(3)
            a.locate()
            a.raw.set("yi")
            self.assertEqual(a.words[0], want)
            self.assertIsNone(a.job)
            a.tab()
            self.assertEqual(a.text.get(), "我想买" + want + suffix)
            self.assertFalse(a.tail)
            a.back(None)
            self.assertEqual(a.text.get(), "我想买" + suffix)

    def test_selection(self):
        a = self.app
        a.text.set("这件旧情")
        a.output.selection_range(2, 3)
        a.locate()
        a.raw.set("shi")
        a.pick(0)
        self.assertEqual(a.text.get(), "这件事情")
        self.assertEqual(a.context(), ("这件事", "情"))

    def test_emoji(self):
        a = self.app
        a.text.set("🙂旧内容")
        end = a.output.index("end")
        a.output.selection_range(end - 3, end - 2)
        a.locate()
        self.assertEqual(a.context(), ("🙂", "内容"))
        a.raw.set("xin")
        a.pick(a.words.index("新"))
        self.assertEqual(a.text.get(), "🙂新内容")
        self.assertEqual(a.context(), ("🙂新", "内容"))

    def test_punctuation_stop(self):
        self.assertEqual(self.engine.complete("", "没问题"), ("没问题",))
        self.assertEqual(
            "".join(self.engine.complete("我觉得这个角色的", "动作")), "动作很好看"
        )

    def test_fixed_character_scores(self):
        next_char = self.engine.next_char
        for text in ("", "我觉得这个角色的动作", "🙂𠮷", "字" * 64, "好" * 80 + "明天"):
            scores = self.engine.model.score(text, next_char.chars)
            best = max(scores, key=scores.get)
            self.assertEqual(next_char(text), (best, scores[best]))

    def test_interrupt_between_characters(self):
        checks = iter([False, True])
        self.assertEqual(
            self.engine.complete("我觉得这个角色的", "动作", lambda: next(checks)), ()
        )
        self.assertEqual(
            "".join(self.engine.complete("我觉得这个角色的", "动作")), "动作很好看"
        )

    def test_short_gap(self):
        for ctx, key, expected in [
            ("他对这个方案提出了", "yy", "异议"),
            ("先清空浏览器的", "hc", "缓存"),
            ("这个接口的", "cs", "参数"),
            ("需要重新核对", "sj", "数据"),
            ("请设置默认的", "zt", "字体"),
        ]:
            self.assertEqual(self.engine.lookup(key, ctx)[0][0], expected)

    def test_left_request(self):
        for ctx, key, target in [
            ("请查询一下", "hb", "航班"),
            ("帮我分析一下", "sj", "数据"),
            ("请帮我分析这段", "dm", "代码"),
            ("他对这个方案提出了", "yiy", "异议"),
        ]:
            self.assertEqual(self.engine.lookup(key, ctx)[0][0], target)

    def test_left_request_boundaries(self):
        from unittest.mock import patch

        from pipeline import query

        s = self.engine
        for ctx, key in [
            ("请查询，稍后", "hb"),
            ("请查询一下\n", "hb"),
            ("请查询。一下", "hb"),
            ("请查询一下", "hangban"),
            ("请查询一下", "hangd"),
        ]:
            values = {"航班": 0}
            s.left_phrases(ctx, key, ["航班"], values)
            self.assertEqual(values["航班"], 0)
        ctx = "请查询一下"
        q = query(s.lex, s.mem, "实验", "hb", ctx)
        with patch.object(s, "left_phrases") as boost:
            s.rank_candidates("hb", ctx, "状态", q=q)
            q.weights["好吧"] = 5
            s.rank_candidates("hb", ctx, "", q=q)
            boost.assert_not_called()

    def test_gap_boundaries(self):
        for ctx in (
            "浏览器，新的",
            "浏览器。我的",
            "浏览器\n他的",
            "浏览器    的",
            "浏览器后来又添加的",
        ):
            values = {"缓存": 0}
            self.engine.nearby(ctx, "hc", ["缓存"], values)
            self.assertEqual(values["缓存"], 0)
        values = {"缓存": 0}
        self.engine.nearby("浏览器的", "hc", ["缓存"], values)
        self.assertGreater(values["缓存"], 0)
        self.assertLessEqual(values["缓存"], 1.5)

    def test_context_phrases(self):
        for ctx, key, expected in [
            ("请检查文件", "lj", "路径"),
            ("浏览器提示无法建立", "lj", "连接"),
            ("他对这个结果提出", "yy", "异议"),
            ("这一趟旅行很有", "yy", "意义"),
        ]:
            self.assertEqual(self.engine.lookup(key, ctx)[0][0], expected)

    def test_right_phrase_rescue(self):
        for ctx, key, right, expected in [
            ("小朋友要按时", "jz", "疫苗", "接种"),
            ("他忙着整理", "hy", "记录", "会议"),
        ]:
            words, _ = self.engine.lookup(key, ctx, right, all_pages=True)
            self.assertEqual(words[0], expected)
            self.assertEqual(len(words), len(set(words)))

    def test_right_pool_guards(self):
        from unittest.mock import patch

        from pipeline import query

        s = self.engine
        ctx = "他忙着整理"
        q = query(s.lex, s.mem, "实验", "hy", ctx)
        with patch.object(s, "right_pool") as pool:
            s.rank_candidates("hy", ctx, "", q=q)
            s.rank_candidates("hy", ctx, "了", q=q)
            q.weights["会议"] = 3
            s.rank_candidates("hy", ctx, "记录", q=q)
            pool.assert_not_called()

    def test_right_context_veto(self):
        for right, expected in [
            ("是否失效", "链接"),
            ("已过期", "链接"),
            ("是否正确", "路径"),
        ]:
            self.assertEqual(
                self.engine.lookup("lj", "请检查文件", right)[0][0], expected
            )

    def test_phrase_evidence(self):
        words = ["路径", "链接"]
        for ctx, after in [("文件", ""), ("", "")]:
            values = dict.fromkeys(words, 0)
            self.engine.phrase_bonus(ctx, after, words, values)
            self.assertEqual(values["链接"], 0)
            self.assertEqual(values["路径"] > 0, bool(ctx))
        values = {"文件": 0}
        self.engine.phrase_bonus("", "路径", ["文件"], values)
        self.assertGreater(values["文件"], 0)
        self.assertLessEqual(values["文件"], 2)

    def test_phrase_bonus_respects_existing_weights(self):
        from unittest.mock import patch

        from pipeline import query

        ctx = "请检查文件"
        q = query(self.engine.lex, self.engine.mem, "实验", "lj", ctx)
        q.weights["链接"] = 5
        with patch.object(self.engine, "phrase_bonus") as bonus:
            words, _ = self.engine.rank_candidates("lj", ctx, "", q=q)
            self.assertEqual(words[0], "链接")
            bonus.assert_not_called()

    def test_short_tail_overlap(self):
        for word, tail in [("碗筷", "子"), ("中山陵", "园")]:
            self.assertEqual(self.engine.filter_tail("", word, (word, tail)), (word,))
        for word, tail in [
            ("楼下", "了"),
            ("西湖", "边"),
            ("幼儿", "园"),
            ("一辆", "车"),
        ]:
            self.assertEqual(
                self.engine.filter_tail("", word, (word, tail)), (word, tail)
            )

    def test_initial_reservation(self):
        from lab.solo_domain import reserve_initial

        for key, label, word, mode in [
            ("cl", "函数里定义一个全局", "常量", True),
            ("cl", "用一把皮尺来", "测量", False),
            ("bj", "食指缓缓扣下", "扳机", False),
        ]:
            original = list("一二三四五六七八") + [word]
            ranked = original.copy()
            reserve_initial(key, label, ranked, mode)
            self.assertEqual(ranked[:6], original[:5] + [word])
            self.assertCountEqual(ranked, original)
            reserve_initial(key, label, ranked, mode)
            self.assertEqual(ranked[5], word)
            for context in (label + "，今天", label + "。", ""):
                untouched = original.copy()
                reserve_initial(key, context, untouched, mode)
                self.assertEqual(untouched, original)
        for key, context, word in [
            ("cl", "变量设为", "常量"),
            ("bj", "把安全带扣住了", "扳机"),
            ("cl", "用尺子，接下来", "测量"),
        ]:
            self.assertNotIn(word, self.engine.lookup(key, context)[0][:6])

    def test_initial_unrelated_objects(self):
        from lab.solo_domain import reserve_initial

        for key, before, word in [
            ("bj", "手指被门锁扣住了", "扳机"),
            ("bj", "用食指把搭扣扣住", "扳机"),
            ("cl", "把代码字号设为", "常量"),
            ("cl", "函数名称改为", "常量"),
            ("cl", "将变量名改为", "常量"),
        ]:
            with self.subTest(before=before):
                original = list("一二三四五六") + [word]
                ranked = original.copy()
                reserve_initial(key, before, ranked, True)
                self.assertEqual(ranked, original)

    def test_deep_page(self):
        a = self.app
        ctx = "他的手指碰到了"
        a.text.set(ctx)
        a.raw.set("bj")
        first, count = self.engine.lookup("bj", ctx)
        self.assertEqual(a.words[:18], first)
        self.assertEqual(len(a.words), count)
        self.assertEqual(len(set(a.words)), count)
        page, slot = divmod(a.words.index("扳机"), 6)
        self.assertGreaterEqual(page, 3)
        for _ in range(page):
            a.turn(1)
        self.assertIn(f"第 {page + 1}/", a.info.cget("text"))
        a.pick(slot)
        self.assertEqual(a.text.get(), ctx + "扳机")
        self.assertFalse(a.tail)

    def test_short_echo_across_tabs(self):
        for ctx, parts in [
            ("这张照片的", ("曝光", "照片")),
            ("请检查一下", ("电源", "的电源")),
            ("请把窗户", ("玻璃", "放在窗户", "边上")),
            ("请把播放器的音量", ("调节", "到一个", "音量")),
            ("把默认的字体大小", ("改成", "了一个", "字体")),
        ]:
            self.assertEqual(self.engine.filter_tail(ctx, parts[0], parts), parts[:1])

    def test_tail_scope_and_people(self):
        from lab.solo import misleading_tail

        for ctx, tail in [
            ("这个网页加载失败", "的人"),
            ("这里需要一个异步", "的人"),
            ("请把日志级别调整", "为一个人"),
            ("文件上传失败", "的人"),
        ]:
            self.assertTrue(misleading_tail(ctx, tail))
        for ctx, tail in [
            ("我就是那个经常失败", "的人"),
            ("网页加载失败，站在门外", "的人"),
            ("网页加载失败的原因", "的人"),
            ("程序员也是努力", "的人"),
            ("把预约人数调整", "为一个人"),
            ("窗户的颜色，打开", "窗户"),
            ("我想确认", "再确认"),
            ("请把文件", "放在文件夹里"),
            ("这张照片的拍摄", "地点"),
        ]:
            self.assertFalse(misleading_tail(ctx, tail))

    def test_setting_completion(self):
        from lab.solo import finish_tail

        for text, tail in [
            ("服务端登录超时", "代"),
            ("第三方支付超时", "间"),
            ("软件下载超时", "代"),
            ("等待超时", "候"),
            ("浏览器读取超时", "间"),
            ("请把屏幕亮度调整", "为一个月"),
            ("这次服务器连接超时", "间"),
        ]:
            parts = (text[-2:], tail)
            self.assertEqual(finish_tail(text, parts), parts[:1])
        for text, tail in [
            ("请把屏幕亮度设置", "在一起"),
            ("把这个窗口的大小设置", "在一起"),
            ("连接超时", "间隔"),
            ("响应超时", "代码"),
            ("努力赶超时", "代"),
            ("请把几个选项设置", "在一起"),
            ("把字号和颜色设置", "在一起"),
            ("把提醒周期调整", "为一个月"),
            ("把亮度调整", "为百分之五十"),
            ("调整亮度，座位设置", "在一起"),
            ("请设定连接", "时间"),
        ]:
            parts = (text[-2:], tail)
            self.assertEqual(finish_tail(text, parts), parts)

    def test_r33_review_regressions(self):
        for before in (
            "请把这个窗口的大小",
            "把字幕的字号",
            "我想把背景颜色",
            "请把笔记本的音量",
            "把当前的亮度",
            "把输出分辨率",
        ):
            with self.subTest(before=before):
                self.assertEqual(
                    self.engine.complete(before, "设置"), ("设置", "在一起")
                )
        self.assertEqual(self.engine.complete("客户端响应", "超时"), ("超时",))

    def test_destination_tabs(self):
        from lab.solo import finish_tail

        self.assertEqual(
            self.engine.complete("更新之前先把文件", "保存"), ("保存", "到手机上")
        )
        self.assertEqual(self.engine.complete("", "我今天"), ("我今天", "也是", "这样"))
        for parts in [
            ("保存", "到手", "机上"),
            ("放", "在我", "的手里"),
            ("移", "到文件", "夹里"),
        ]:
            self.assertEqual(
                finish_tail(parts[0], parts), (parts[0], "".join(parts[1:]))
            )
        for parts in [
            ("我今天", "也是", "这样"),
            ("放", "在桌上", "再合上"),
            ("保存", "到手机", "然后打开"),
            ("好",),
        ]:
            self.assertEqual(finish_tail(parts[0], parts), parts)

    def test_filter_tail(self):
        for ctx, word, tail in [
            ("这里需要一段人物", "对白", "色的感觉"),
            ("他的手指扣住了", "扳机", "的手指"),
            ("先检查一下这个", "项目", "的地点"),
            ("先把数据库", "备份", "到了"),
        ]:
            self.assertEqual(self.engine.filter_tail(ctx, word, (word, tail)), (word,))
        for word, tail in [("项目", "的进度"), ("申请", "书"), ("终于", "等到了")]:
            self.assertEqual(
                self.engine.filter_tail("", word, (word, tail)), (word, tail)
            )

    def choose(self, key, word):
        a = self.app
        a.raw.set(key)
        page, i = divmod(a.words.index(word), 6)
        a.turn(page)
        a.pick(i)

    def test_auto_name(self):
        a = self.app
        a.auto.set(True)
        a.toggle()
        for _ in range(2):
            a.clear()
            for k, ch in zip(("gu", "xing", "lan"), "顾星澜"):
                self.choose(k, ch)
        self.assertEqual(
            [v.word for v in self.engine.session.entries.values()], ["顾星澜"]
        )
        a.clear()
        for k in ("guxinglan", "gxl", "guxl", "g'x'lan", "gu xing lan"):
            a.raw.set(k)
            self.assertEqual(a.words[0], "顾星澜")
        a.tab()
        self.assertEqual(a.text.get(), "顾星澜")

    def test_manual_dialog(self):
        a = self.app
        a.text.set("叫顾星澜")
        a.output.selection_range(1, 4)
        a.manage()
        d = a.manager
        self.assertEqual(d.name.get(), "顾星澜")
        self.assertEqual(d.py.get(), "gu xing lan")
        d.add()
        d.finish()
        a.raw.set("gxl")
        self.assertEqual(a.words[0], "顾星澜")
        a.manage()
        d = a.manager
        d.rows.selection_set(0)
        d.drop()
        d.finish()
        self.assertNotIn("顾星澜", a.words)
        self.assertFalse(self.engine.session.entries)

    def test_late_choice(self):
        a = self.app
        a.auto.set(True)
        a.toggle()
        # The strong cue now puts this on page one, where one pick must
        # not implicitly create a new entry. Exercise both paths.
        a.text.set("他的手指扣住了")
        a.raw.set("bj")
        self.assertEqual(a.words[5], "扳机")
        a.pick(5)
        self.assertFalse(self.engine.session.entries)
        ctx = "他的手指碰到了"
        a.text.set(ctx)
        ranked = self.engine.lookup("bj", ctx, all_pages=True)[0]
        self.assertGreaterEqual(ranked.index("扳机"), 6)
        first = ranked[0]
        self.choose("bj", "扳机")
        a.text.set(ctx)
        a.raw.set("bj")
        self.assertEqual(a.words[:2], [first, "扳机"])
        a.pick(1)
        self.assertEqual(self.engine.lookup("banj", ctx)[0][0], "扳机")
        self.engine.session.forget()
        self.assertEqual(self.engine.lookup("bj", ctx)[0][0], first)

    def test_single_homophones(self):
        a = self.app
        a.raw.set("shan")
        self.assertIn("单", a.words)
        self.assertEqual(len(set(a.words)), len(a.words))
        self.assertTrue(set(self.engine.homophones["shan"]).issubset(a.words))

    def test_no_learning_by_default(self):
        for _ in range(2):
            self.app.clear()
            self.choose("gu", "顾")
            self.choose("xing", "星")
            self.choose("lan", "澜")
        s = self.engine.session
        self.assertFalse(s.entries or s.pending or s.chain)

    def test_broken_chain(self):
        a = self.app
        a.auto.set(True)
        a.toggle()
        for _ in range(2):
            a.clear()
            self.choose("gu", "顾")
            a.cancel()
            self.choose("xing", "星")
            self.choose("lan", "澜")
        self.assertFalse(self.engine.session.entries)

    def test_polyphones(self):
        s = self.engine.session
        s.add("单乐安", "shan yue an")
        for key in ("shanya", "sya", "shya", "shan'yue'an"):
            self.assertEqual(s.promote([], key), ["单乐安"])
        for key in ("danya", "sla", "shayuean", "sh'anyuean", "sy", "sy'a'"):
            self.assertEqual(s.promote([], key), [])
        with self.assertRaises(ValueError):
            s.add("单乐安", "sya")
        with self.assertRaises(ValueError):
            s.add("单乐安", "shan yue ai")
        self.assertIsNone(resolve(s.readings, "行安", "ha"))

    def test_collisions(self):
        s = self.engine.session
        s.add("顾星澜", "gu xing lan")
        s.add("顾晓岚", "gu xiao lan")
        self.assertEqual(s.promote(["高效率"], "gxl"), ["顾晓岚", "顾星澜", "高效率"])
        self.assertEqual(s.promote([], "gxingl"), ["顾星澜"])
        s.forget(("顾晓岚", ("gu", "xiao", "lan")))
        self.assertEqual(s.promote([], "gxl"), ["顾星澜"])

    def test_expire(self):
        now = [0]
        s = Session(self.engine.lex.decoder.readings, clock=lambda: now[0])
        s.enable(True)
        s.add("顾星澜", "gu xing lan")
        s.choose("扳机", "bj", 58)
        now[0] = 7199
        self.assertIn("扳机", s.promote([], "bj"))
        now[0] = 7200
        self.assertNotIn("扳机", s.promote([], "bj"))
        self.assertEqual(s.promote([], "gxl"), ["顾星澜"])
        s.forget()
        self.assertFalse(s.entries or s.pending or s.chain)

    def test_separate_short_name(self):
        s = self.engine.session
        s.enable(True)
        s.add("顾星", "gu xing")
        for _ in range(2):
            s.break_chain()
            for ch, k in zip("顾星澜", ["gu", "xing", "lan"]):
                s.choose(ch, k, 2)
        self.assertEqual(s.promote([], "gx"), ["顾星"])
        self.assertEqual(s.promote([], "gxl"), ["顾星澜"])

    def test_adjacent_names(self):
        s = self.engine.session
        s.enable(True)
        for line in (
            Path(__file__).with_name("names.txt").read_text("utf8").splitlines()
        ):
            name, *sy = line.split()
            s.forget()
            for i in range(5):
                for ch, k in zip(name, sy, strict=True):
                    s.choose(ch, k, 2)
                if i:
                    self.assertEqual([v.word for v in s.entries.values()], [name])

    def test_changed_context(self):
        s = self.engine.session
        s.enable(True)
        s.choose("扳机", "bj", 58)
        s.choose("扳机", "bj", 1)
        self.assertEqual(self.engine.lookup("bj", "他的手指扣住了")[0][0], "扳机")
        self.assertEqual(self.engine.lookup("bj", "我想去")[0][:2], ["北京", "扳机"])

    def test_expire_after_reuse(self):
        now = [0]
        s = Session(self.engine.lex.decoder.readings, clock=lambda: now[0])
        s.enable(True)
        for _ in range(2):
            s.break_chain()
            for ch, k in zip("顾星澜", ["gu", "xing", "lan"]):
                s.choose(ch, k, 2)
        now[0] = 3600
        s.choose("顾星澜", "gxl", 0)
        now[0] = 7200
        self.assertEqual(s.promote([], "gxl"), ["顾星澜"])
        now[0] = 10800
        self.assertEqual(s.promote([], "gxl"), [])

    def test_timeout_and_disable(self):
        now = [0]
        s = Session(self.engine.lex.decoder.readings, clock=lambda: now[0])
        s.enable(True)
        for _ in range(2):
            s.break_chain()
            s.choose("顾", "gu", 2)
            now[0] += 16
            s.choose("星", "xing", 2)
            s.choose("澜", "lan", 2)
        self.assertFalse(s.entries)
        s.enable(False)
        self.assertFalse(s.pending or s.chain)
        s.choose("扳机", "bj", 58)
        self.assertFalse(s.entries)

    def test_compose(self):
        a = self.app
        a.text.set("请旧过来")
        a.output.selection_range(1, 2)
        a.locate()
        a.raw.set("guxinglan")
        d = a.compose()
        self.assertEqual(d.parts, ("gu", "xing", "lan"))
        for ch in "顾星澜":
            pos = d.options.index(ch)
            d.turn(pos // 40)
            d.slots[pos % 40].invoke()
        self.assertEqual(a.text.get(), "请旧过来")
        d.undo()
        self.assertEqual(d.chosen, "顾星")
        d.pick(d.options.index("澜"))
        d.save.invoke()
        self.assertEqual(a.text.get(), "请顾星澜过来")
        a.raw.set("gxl")
        self.assertEqual(a.words[0], "顾星澜")

    def test_compose_cancel_and_once(self):
        a = self.app
        a.raw.set("xi'an")
        d = a.compose()
        self.assertEqual(d.parts, ("xi", "an"))
        d.pick(0)
        d.cancel()
        self.assertEqual(a.raw.get(), "xi'an")
        self.assertEqual(a.text.get(), "")
        d = a.compose()
        d.key.set("gxl")
        d.start()
        self.assertFalse(d.parts)
        d.key.set("shan yue an")
        d.start()
        for ch in "单乐安":
            pos = d.options.index(ch)
            d.turn(pos // 40)
            d.pick(pos % 40)
        d.once.invoke()
        self.assertEqual(a.text.get(), "单乐安")
        self.assertFalse(self.engine.session.entries)

    def test_compose_deep(self):
        a = self.app
        a.raw.set("shi")
        d = a.compose()
        self.assertGreater(len(d.options), 40)
        d.turn(1)
        self.assertEqual(d.page, 1)
        target = d.options[40]
        d.slots[0].invoke()
        self.assertEqual(d.save.cget("state"), "disabled")
        d.once.invoke()
        self.assertEqual(a.text.get(), target)

    def test_compose_name_set(self):
        a = self.app
        for line in (
            Path(__file__).with_name("names.txt").read_text("utf8").splitlines()
        ):
            name, *sy = line.split()
            a.clear()
            a.raw.set("".join(sy))
            d = a.compose()
            self.assertEqual(d.parts, tuple(sy))
            for ch in name:
                pos = d.options.index(ch)
                d.turn(pos // 40)
                d.slots[pos % 40].invoke()
            d.save.invoke()
            self.assertEqual(a.text.get(), name)
            a.raw.set("".join(k[0] for k in sy))
            self.assertEqual(a.words[0], name)
        self.assertEqual(len(self.engine.session.entries), 32)
        a.manage()
        d = a.manager
        while d.items:
            d.rows.selection_set(0)
            d.drop()
        d.finish()
        self.assertFalse(self.engine.session.entries)

    def test_close_session(self):
        other = Solo()
        other.session.enable(True)
        other.session.add("顾星澜", "gu xing lan")
        other.session.choose("林", "lin", 0)
        other.close()
        self.assertFalse(
            other.session.entries or other.session.pending or other.session.chain
        )
        self.assertFalse(self.engine.session.entries)

    def test_ordinary_inputs(self):
        s = self.engine.session
        s.enable(True)
        for filename in ("phrases.txt", "phrase_check.txt"):
            for line in (
                Path(__file__).with_name(filename).read_text("utf8").splitlines()
            ):
                word, *sy = line.split()
                s.forget()
                for _ in range(2):
                    s.break_chain()
                    ctx = ""
                    for ch, k in zip(word, sy, strict=True):
                        words, _ = self.engine.lookup(k, ctx, all_pages=True)
                        s.choose(ch, k, words.index(ch))
                        ctx += ch
                self.assertFalse(s.entries, word)
        s.add("夏天", "xia tian")
        self.assertEqual(s.promote([], "xt"), ["夏天"])

    def test_context_hints(self):
        s = self.engine.session
        s.add("顾星澜", "gu xing lan")
        s.add("顾晓岚", "gu xiao lan")
        s.enable(True)
        for before, after, w in [
            ("请", "来开会", "顾星澜"),
            ("请", "来签字", "顾晓岚"),
        ]:
            s.choose(w, "gxl", 1, before, after)
        self.assertEqual(
            self.engine.lookup("gxl", "请", "来开会")[0][:2], ["顾星澜", "顾晓岚"]
        )
        self.assertEqual(self.engine.lookup("gxl", "请", "来签字")[0][0], "顾晓岚")
        self.assertEqual(self.engine.lookup("gxl", "请", "来面试")[0][0], "顾晓岚")
        self.assertNotIn("来开会", repr(s.hints))
        s.choose("扳机", "bj", 58, "请", "来开会")
        self.assertEqual(self.engine.lookup("gxl", "请", "来开会")[0][0], "顾星澜")
        s.forget(("顾星澜", ("gu", "xing", "lan")))
        self.assertFalse(s.hints)
        self.assertNotIn("顾星澜", self.engine.lookup("gxl", "请", "来开会")[0])

    def test_hints_require_auto(self):
        s = self.engine.session
        s.add("顾星澜", "gu xing lan")
        s.add("顾晓岚", "gu xiao lan")
        s.choose("顾星澜", "gxl", 1, "请", "来开会")
        self.assertFalse(s.hints)
        s.enable(True)
        s.choose("顾星澜", "gxl", 1, "请", "来开会")
        self.assertTrue(s.hints)
        s.enable(False)
        self.assertFalse(s.hints)
        self.assertEqual(s.promote([], "gxl"), ["顾晓岚", "顾星澜"])

    def test_compose_rows(self):
        a = self.app
        a.raw.set("shi")
        d = a.compose()
        d.move(-1)
        self.assertEqual(d.active, 0)
        d.move(1)
        self.assertEqual(d.active, 1)
        self.assertNotEqual(d.slots[10].cget("bg"), d.slots[0].cget("bg"))
        target = d.options[10]
        d.enter()
        self.assertEqual(d.chosen, target)
        d.enter()
        self.assertEqual(a.text.get(), target)
        self.assertFalse(self.engine.session.entries)

    def test_switch_split(self):
        a = self.app
        a.raw.set("duyuan")
        d = a.compose()
        self.assertEqual(d.parts, ("du", "yuan"))
        d.pick(d.options.index("杜"))
        d.alternate.invoke()
        self.assertEqual(d.chosen, "杜")
        self.assertEqual(d.parts, ("du", "yu", "an"))
        d.cancel()
        self.assertEqual(a.raw.get(), "duyuan")
        a.raw.set("xi'an")
        d = a.compose()
        d.cycle()
        self.assertEqual(d.parts, ("xi", "an"))
        self.assertEqual(d.alternate.cget("state"), "disabled")
        d.cancel()

    def test_new_names_compose(self):
        a = self.app
        for row in (
            Path(__file__).with_name("new_names.txt").read_text("utf8").splitlines()
        ):
            name, *sy = row.split()
            a.clear()
            a.raw.set("".join(sy))
            d = a.compose()
            self.assertIn(tuple(sy), d.variants)
            for _ in range(d.variants.index(tuple(sy))):
                d.cycle()
            for ch in name:
                i = d.options.index(ch)
                d.turn(i // 40)
                d.pick(i % 40)
            d.save.invoke()
            self.assertEqual(a.text.get(), name)
            a.raw.set("".join(k[0] for k in sy))
            self.assertEqual(a.words[0], name)

    def test_labeled_names(self):
        s = self.engine.session
        s.enable(True)
        for row in (
            Path(__file__).with_name("new_names.txt").read_text("utf8").splitlines()
        ):
            name, *sy = row.split()
            s.forget()
            for _ in range(2):
                for j, (ch, k) in enumerate(zip(name, sy, strict=True)):
                    s.choose(ch, k, 0, "姓名：" + name[:j])
            self.assertEqual([v.word for v in s.entries.values()], [name])
            for k in (
                "".join(sy),
                "".join(t[0] for t in sy),
                sy[0] + "".join(t[0] for t in sy[1:]),
            ):
                self.assertEqual(s.promote([], k, left="联系人: "), [name])
                self.assertEqual(s.promote([], k, left="平时"), [])
                self.assertEqual(s.promote([], k, left="未填写姓名："), [])
            s.add(name, " ".join(sy))
            self.assertEqual(s.promote([], "".join(sy)), [name])

    def test_marker_does_not_leak(self):
        s = self.engine.session
        s.enable(True)
        for _ in range(2):
            s.choose("夏", "xia", 2, "姓名：")
            s.choose("天", "tian", 0, "姓名：夏")
        s.choose("夏天", "xt", 0, "收件人：")
        count = next(iter(s.entries.values())).count
        s.choose("夏天", "xt", 0, "普通句子")
        self.assertEqual(next(iter(s.entries.values())).count, count)
        s.choose("夏", "xia", 2, "")
        s.choose("天", "tian", 0, "夏")
        self.assertFalse(s.promote([], "xt", left="普通句子"))
        s.forget()
        self.assertFalse(s.promote([], "xt", left="姓名："))

    def test_more_candidates(self):
        s = self.engine
        for key, ctx, w in [
            ("sy", "他的声音有些", "沙哑"),
            ("ss", "一阵寒风吹过", "树梢"),
        ]:
            try:
                s.wide = False
                old = s.lookup(key, ctx, all_pages=True)[0]
            finally:
                s.wide = True
            items, n = s.lookup(key, ctx, all_pages=True)
            self.assertEqual(items[0], old[0])
            self.assertEqual(len(set(items)), n)
            self.assertEqual([a for a in items if a in set(old)], old)
            self.assertNotIn(w, old)
            self.assertIn(w, items)
            if key == "sy":
                self.assertIn(w, items[:6])
        self.assertEqual(len(s.more("zz")), len(set(s.more("zz"))))

    def test_head_filter(self):
        a = self.app
        a.auto.set(True)
        a.toggle()
        ctx = "一阵寒风吹过"
        a.text.set(ctx)
        a.raw.set("ss")
        d = a.heads()
        self.assertIn("树", d.options[:40])
        d.key.set("zzzz")
        self.assertFalse(d.options)
        d.key.set("shu")
        d.pick(d.options.index("树"))
        self.assertEqual(a.text.get(), ctx)
        self.assertTrue(all(w.startswith("树") for w in a.words))
        self.assertIn("树梢", a.words[:6])
        a.pick(a.words.index("树梢"))
        self.assertEqual(a.text.get(), ctx + "树梢")
        self.assertIsNone(a.original)
        a.text.set(ctx)
        a.raw.set("ss")
        self.assertIn("树梢", a.words[:6])

    def test_head_restore(self):
        a = self.app
        a.raw.set("bj")
        a.turn(2)
        original = a.words.copy()
        d = a.heads()
        d.cancel()
        self.assertEqual(a.page, 2)
        d = a.heads()
        d.pick(0)
        a.cancel()
        self.assertEqual((a.raw.get(), a.words, a.page), ("bj", original, 2))
        a.heads().pick(0)
        a.raw.set("xiexie")
        self.assertIsNone(a.original)
        self.assertEqual(a.words[0], "谢谢")
        a.clear()
        self.assertIsNone(a.heads())

    def test_technical_toggle(self):
        a = self.app
        self.assertFalse(a.technical.get())
        a.text.set("这个项目需要安装")
        a.raw.set("yl")
        old = a.words.copy()
        a.tech_button.invoke()
        self.assertEqual(a.words[0], "依赖")
        self.assertEqual(set(a.words), set(old))
        a.tech_button.invoke()
        self.assertEqual(a.words, old)
        self.assertFalse(self.engine.session.entries)

    def test_technical_context(self):
        s = self.engine
        s.technical = True
        for c, k, w in [
            ("服务器突然失去", "xy", "响应"),
            ("请给这个函数加", "zs", "注释"),
            ("连接超时请稍后", "cs", "重试"),
        ]:
            self.assertEqual(s.lookup(k, c)[0][0], w)
        s.session.add("周松", "zhou song")
        self.assertEqual(s.lookup("zs", "请给这个函数加")[0][0], "周松")

    def test_domain_homophones(self):
        s = self.engine
        s.technical = True
        for c, k, t in [
            ("希望给Python模块加上", "zs", "注释"),
            ("Python生成随机", "zs", "整数"),
            ("查看HTTP服务的", "xy", "响应"),
            ("查看HTTP服务的通信", "xy", "协议"),
        ]:
            self.assertEqual(s.lookup(k, c)[0][0], t)
        from lab.solo_domain import vocabulary

        for c in ("给他加上", "检查服务的", "Python。给他加上", "给Git加上"):
            self.assertEqual(
                vocabulary(c, tools=True), vocabulary(c, tools=True, contextual=False)
            )

    def test_tool_initials(self):
        s = self.engine
        s.technical = True
        for c, k, target in [
            ("从Git新建一个", "fz", "分支"),
            ("给这张SQL表添加", "sy", "索引"),
            ("先清空Redis", "hc", "缓存"),
            ("安装Redis之前我坐了三小时", "hc", "火车"),
            ("谢谢Git作者的", "lj", "理解"),
            ("谢谢MySQL团队的", "lj", "理解"),
            ("Docker讲座结束的", "rz", "日子"),
            ("第一次接触Docker的", "rz", "日子"),
            ("打印Docker启动", "rz", "日志"),
        ]:
            self.assertEqual(s.lookup(k, c)[0][0], target)
        s.session.add("方舟", "fang zhou")
        self.assertEqual(s.lookup("fz", "从Git新建一个")[0][0], "方舟")

    def test_tool_boundaries(self):
        from lab.solo_domain import vocabulary

        for c in (
            "myGit",
            "my_git",
            "gitlab2",
            "GitHub。今天",
            "Git课后",
            "Git之后",
            "Git123",
            "Git讲座",
            "Git一二三四五六七",
            "工具ABCDEFGHGit",
        ):
            self.assertEqual(vocabulary(c, tools=True), vocabulary(c))
        self.assertIn("分支", vocabulary("使用gIt", tools=True))
        self.assertNotIn("分支", vocabulary("使用gIt"))
        self.assertIn("变量", vocabulary("JavaScript一二三四五六", tools=True))

    def test_technical_boundaries(self):
        s = self.engine
        for c, k, right in [
            ("这个项目需要安装。外面停着", "yl", ""),
            ("今天要安装客厅的", "cl", ""),
            ("", "yl", ""),
            ("服务器", "xy", "了一下"),
        ]:
            s.technical = False
            old = s.lookup(k, c, right)
            s.technical = True
            self.assertEqual(s.lookup(k, c, right), old)

    def test_turn(self):
        a = self.app
        a.raw.set("shi")
        a.turn(1)
        self.assertEqual(a.page, 1)
        word = a.words[6]
        a.pick(0)
        self.assertEqual(a.text.get(), word)
        a.raw.set("xiexie")
        a.cancel()
        self.assertFalse(a.tail)
        self.assertIsNone(a.job)

    def test_edit(self):
        a = self.app
        a.raw.set("wojt")
        a.pick(0)
        self.assertEqual(a.text.get(), "我今天")
        a.back(None)
        self.assertEqual(a.text.get(), "我今")
        a.clear()
        self.assertEqual(a.text.get(), "")


if __name__ == "__main__":
    unittest.main()
