"""Synthetic material only. Never run a model, touch a user database, or save votes."""

import tkinter as tk
import unittest
from pathlib import Path
from tkinter import ttk
from unittest.mock import patch

import actor_review as review
import drama
from center import Center


class ReviewTests(unittest.TestCase):
    def test_playback_matches_recorded_development_examples(self):
        report = (Path(__file__).parent / "lab/对白模拟对照.md").read_text("utf8")
        rows = [r.split("|")[2:4] for r in report.splitlines() if " ms）" in r]
        self.assertEqual(len(rows), 4)
        cards = review.playback()
        self.assertEqual(len(cards), 8)
        for i, name in enumerate(review.SAMPLE_NAMES):
            self.assertCountEqual(
                [row[i].strip().split("（")[0] for row in rows],
                [card.text for card in cards if card.sources == (name,)],
            )
        self.assertTrue(all(card.text.startswith(card.opening) for card in cards))

    def test_count_recognition_separately_from_willingness(self):
        cards = review.group_cards(
            "清晨",
            "你",
            [
                (review.BASE, "好。"),
                ("甲", "等等。"),
                ("乙", "等一下？"),
                ("丙", "   "),
                ("丁", "等等。"),
                ("戊", "早。"),
                ("己", "别急。"),
            ],
        )
        self.assertEqual(len(cards), 5)
        self.assertEqual(cards[1].sources, ("甲", "丁"))
        votes = [
            review.Vote(name, review.USE[i % 3])
            for i, name in enumerate((review.BASE, None, "乙", "乙", None))
        ]
        score, counts, note, details = review.report(cards, votes)
        self.assertIn("1 / 3", score)
        for use, expected in zip(review.USE, (2, 2, 1), strict=True):
            self.assertIn(f"{use} {expected} 句", counts)
        self.assertIn("普通续写 1 句", note)
        self.assertIn("同句多来源 1 句", note)
        self.assertIn("来源 甲、丁", details[1])
        self.assertNotIn("你选了", details[1])
        self.assertIn("分不清", details[-1])


def descendants(parent):
    for w in parent.winfo_children():
        yield w
        yield from descendants(w)


class WorkshopTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.attributes("-alpha", 0)
        self.app = Center(self.root, ":memory:")
        self.addCleanup(self.finish)
        self.root.update()
        self.dialog = self.app.open_workshop()
        self.dialog.w.attributes("-alpha", 0)
        self.dialog.run = lambda fn, done: done(fn())
        self.dialog.demo()
        actors = {
            name: drama.Actor(name, lines, "样本")
            for name, lines in drama.groups(self.dialog.rows).items()
        }
        self.dialog.review(actors)

    def finish(self):
        self.root.update_idletasks()
        self.app.close()

    def anonymous(self, rows):
        d = self.dialog
        with patch("drama_ui.compare", return_value=rows):
            d.compare(True)
        return d.assess()

    def test_offline_preview_stays_local_and_cancel_clears(self):
        d = self.dialog
        with patch("drama.chat") as model:
            r = review.demo(d.w)
            self.assertIs(r.w.master, d.w)
            self.assertIs(d.w.grab_current(), r.w)
            r.advance()
            self.assertEqual(r.index, 0)
            r.guess.set(1)
            r.use.set(0)
            r.advance()
            r.guess.set(0)
            r.previous()
            self.assertEqual((r.guess.get(), r.use.get()), (1, 0))
            r.advance()
            self.assertEqual((r.guess.get(), r.use.get()), (0, -1))
            r.close()
            model.assert_not_called()
        self.assertFalse(r.votes)
        self.assertFalse(r.cards)
        self.assertIs(d.w.grab_current(), d.w)
        self.assertIsNone(d.checked)
        self.assertFalse(self.app.mem.items())

    def test_cancel_and_reopen_then_reveal_only_at_end(self):
        d = self.dialog
        r = self.anonymous(
            [(review.BASE, ""), ("阿澈", "，慢点。"), ("南枝", "，等等嘛。")]
        )
        self.assertEqual(r.missing, 1)
        self.assertEqual(len(r.cards), 2)
        r.close()
        self.assertTrue(d.hidden)
        r = d.assess()
        self.assertEqual(r.names, (review.BASE, "阿澈", "南枝"))
        r.guess.set(3)
        r.use.set(1)
        r.advance()
        self.assertTrue(d.hidden)
        self.assertTrue(
            all(
                d.results.set(i, "#1").startswith("建议 ")
                for i in d.results.get_children()
            )
        )
        r.guess.set(2)
        r.use.set(2)
        r.advance()
        self.assertTrue(r.finished)
        self.assertFalse(d.hidden)
        self.assertCountEqual(
            [d.results.set(i, "#1") for i in d.results.get_children()], r.names
        )
        self.assertFalse(getattr(self.app, "workshop", None))
        self.assertFalse(self.app.mem.items())
        r.close()
        self.assertIsNone(d.assess())

    def test_shared_text_needs_no_guess(self):
        r = self.anonymous([(review.BASE, ""), ("阿澈", "，停。"), ("南枝", "，停。")])
        self.assertEqual(len(r.cards), 1)
        self.assertEqual(r.guess.get(), len(r.names))
        r.use.set(1)
        r.advance()
        self.assertTrue(r.finished)
        self.assertFalse(self.dialog.hidden)
        r.close()

    def test_material_change_stops_reveal_and_discards_votes(self):
        d = self.dialog
        r = self.anonymous([("阿澈", "，停。")])
        d.source.insert("end", "\n新材料")
        r.guess.set(0)
        r.use.set(0)
        r.advance()
        self.assertFalse(r.finished)
        self.assertFalse(r.votes)
        self.assertTrue(d.hidden)
        self.assertFalse(d.reveal())
        self.assertIsNone(d.assess())
        self.assertFalse(getattr(self.app, "workshop", None))

    def test_no_role_output_and_changed_opening_cannot_be_rated(self):
        d = self.dialog
        self.assertIsNone(
            self.anonymous([(review.BASE, "试试"), ("阿澈", ""), ("南枝", " ")])
        )
        self.assertFalse(d.checked)
        view = self.anonymous([("阿澈", "，停。")])
        view.close()
        d.opening.set("听我说")
        self.assertIsNone(d.assess())
        self.assertFalse(d.reveal())

    def test_controls_fit_minimum_size_and_long_names(self):
        d = self.dialog
        d.w.geometry("790x585")
        self.root.update()
        buttons = {b["text"]: b for b in descendants(d.w) if isinstance(b, tk.Button)}
        for label in ("逐句盲评", "揭晓身份", "启用本次 Tab 续写"):
            b = buttons[label]
            self.assertTrue(b.winfo_ismapped())
            self.assertGreaterEqual(b.winfo_height(), b.winfo_reqheight())
        names = tuple("示" * 19 + str(i) for i in range(6))
        card = review.Card("场景" * 140, "看" * 64, "看" * 90, (names[0],))
        view = review.Review(d.w, (card,), (review.BASE, *names))
        view.w.geometry("740x592")
        self.root.update()
        picker = next(w for w in descendants(view.w) if isinstance(w, ttk.Combobox))
        picker.current(1)
        picker.event_generate("<<ComboboxSelected>>")
        self.root.update()
        self.assertEqual(view.guess.get(), 1)
        choices = [w for w in descendants(view.page) if isinstance(w, tk.Radiobutton)]
        self.assertEqual(len(choices), 3)
        for w in choices:
            self.assertGreaterEqual(w.winfo_height(), w.winfo_reqheight())
        view.close()
