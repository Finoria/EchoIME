import json
import runpy
import tempfile
import time
import tkinter as tk
import unittest
import zipfile
from pathlib import Path

from cassotis import BASE
from docui import SAMPLE
from extract import Document, file_id, paths_in, read_file, scan, sections
from memory import Memory


def preview(paths, known=None):
    return scan(paths, known or {}, lambda *args: None, lambda: False)


class Parsing(unittest.TestCase):
    def test_script(self):
        src = "# 这是「暗号」\n%我看了看表。\n&我推门。\n**字音**：别急。\nARIA: 我来。\n密码 112233\n旁白：天黑了。"
        self.assertEqual(
            [(k, r) for k, r, _ in sections(src)],
            [
                ("独白", ""),
                ("动作", ""),
                ("对白", "字音"),
                ("对白", "ARIA"),
                ("正文", ""),
            ],
        )

    def test_space_delimited(self):
        self.assertEqual(
            list(sections("ARIA 我先走了。")), [("对白", "ARIA", "我先走了。")]
        )

    def test_docx(self):
        with tempfile.TemporaryDirectory() as folder:
            f = Path(folder) / "两段.docx"
            with zipfile.ZipFile(f, "w") as z:
                z.writestr(
                    "word/document.xml",
                    '<w:document xmlns:w="urn:word"><w:body><w:p><w:r><w:t>林夕</w:t></w:r><w:r><w:t>瑶：走吧。</w:t></w:r></w:p><w:p><w:r><w:t>第二段</w:t></w:r></w:p></w:body></w:document>',
                )
                z.writestr("word/comments.xml", "不能学习")
            self.assertEqual(read_file(f), "林夕瑶：走吧。\n第二段")
            with zipfile.ZipFile(f, "w") as z:
                z.writestr("word/document.xml", "<!DOCTYPE r><r/>")
            with self.assertRaises(ValueError):
                read_file(f)

    def test_encodings(self):
        with tempfile.TemporaryDirectory() as folder:
            f = Path(folder) / "正文.txt"
            for enc in ["gb18030", "utf-16", "utf-8-sig"]:
                f.write_bytes("栖雾港".encode(enc))
                self.assertEqual(read_file(f), "栖雾港")


@unittest.skipUnless(BASE, "local Cassotis lexicon required")
class Documents(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.m = Memory(self.base / "db")
        self.addCleanup(self.m.close)
        self.lib = self.m.lib
        self.docs = preview([SAMPLE])[0]
        self.lib.apply("小说", self.docs)

    def test_sensitive_document_preview_and_storage(self):
        path = self.base / "清单.md"
        path.write_text(
            "我叫林夕瑶。\n**助记词**：\n\n「烟云小舟」\n"
            "ＡＰＩ＿ＫＥＹ：「月色清风」\n银\u200b行卡：「流星雨」\n"
            "验**证**码：「溪水」\n「栖雾港」\n",
            encoding="utf8",
        )
        docs, _, errors = preview([path])
        self.assertFalse(errors)
        (doc,) = docs
        self.assertEqual({t[1] for t in doc.terms}, {"林夕瑶", "栖雾港"})
        self.assertEqual(doc.filtered, 5)
        self.lib.apply("清单", docs)
        stored = json.dumps(self.lib.dump(), ensure_ascii=False)
        for word in ("烟云小舟", "月色清风", "流星雨", "溪水", "助记词"):
            self.assertNotIn(word, stored)
        self.assertEqual(preview([path], self.lib.known("清单"))[1], 1)

    def test_roles(self):
        for person, w, tail in [("林夕瑶", "意义", "急"), ("沈知远", "异议", "动")]:
            who = person + "："
            scores = self.lib.weights("小说", "yiyi", who)
            self.assertEqual(max(scores, key=scores.get), w)
            self.assertEqual(self.lib.tail("小说", "先别", who), tail)
        self.assertEqual(self.lib.tail("小说", "先别", ""), "")
        self.assertEqual(self.lib.weights("聊天", "linxiyao", ""), {})
        self.assertIn("栖雾港", self.lib.weights("小说", "qiwugang", ""))

    def test_duplicate_folder_update(self):
        p = self.base / "sub"
        p.mkdir()
        a = self.base / "A.txt"
        b = p / "B.md"
        for f in a, b:
            f.write_bytes(SAMPLE.read_bytes())
        (p / "evil.docx").write_bytes(b"invalid")
        (p / "unrelated.exe").write_bytes(b"")
        orig = self.lib.weights("小说", "yiyi", "林夕瑶：")
        docs, _, errs = preview(paths_in(self.base))
        self.assertEqual((len(docs), len(errs)), (2, 1))
        self.lib.apply("小说", docs)
        self.assertEqual(orig, self.lib.weights("小说", "yiyi", "林夕瑶："))
        a.write_text("许知秋：再会。", encoding="utf8")
        docs, same, _ = preview([a, b], self.lib.known("小说"))
        self.assertEqual((len(docs), same), (1, 1))
        self.lib.apply("小说", docs)
        self.assertIn("许知秋", self.lib.weights("小说", "xuzhiqiu", ""))
        self.lib.remove("小说", file_id(b))
        self.assertEqual(orig, self.lib.weights("小说", "yiyi", "林夕瑶："))
        self.lib.remove("小说", file_id(SAMPLE))
        self.assertFalse(self.lib.weights("小说", "yiyi", "林夕瑶："))
        self.assertTrue(self.lib.weights("小说", "xuzhiqiu", ""))

    def test_share_and_unlink(self):
        self.lib.share("小说", "linxiyao", "林夕瑶")
        self.assertTrue(self.lib.weights("邮件", "linxiyao", ""))
        self.assertFalse(self.lib.weights("邮件", "yiyi", ""))
        self.lib.remove("小说", file_id(SAMPLE))
        self.assertFalse(self.lib.weights("邮件", "linxiyao", ""))
        self.m.learn("小说", "linxiyao", "林夕瑶")
        self.assertFalse(self.lib.weights("邮件", "linxiyao", ""))

    def test_manual_survives(self):
        self.m.learn("小说", "linxiyao", "林夕瑶")
        self.lib.remove("小说", file_id(SAMPLE))
        self.assertEqual(self.m.items()[0].count, 1)
        self.assertFalse(self.lib.known("小说"))

    def test_stale_preview_same_digest_and_new_file(self):
        from dataclasses import replace

        from library import StaleImport

        other = Memory(self.base / "db")
        self.addCleanup(other.close)
        saved = self.lib.import_state("小说")
        doc = self.docs[0]
        other.lib.apply("小说", [replace(doc, terms=doc.terms[1:])])
        self.assertEqual(saved.known, self.lib.known("小说"))
        current = self.lib.dump()
        with self.assertRaises(StaleImport):
            self.lib.apply("小说", [replace(doc, key="f" * 64), doc], expected=saved)
        with self.assertRaises(StaleImport):
            self.lib.remove("小说", doc.key, expected=saved)
        self.assertEqual(self.lib.dump(), current)
        saved = self.lib.import_state("小说")
        other.lib.apply("其他", self.docs)
        self.lib.apply("小说", self.docs, expected=saved)
        self.assertEqual(len(self.lib.rows("小说", doc.key)), len(doc.terms))

    def test_deleted_destination_never_recreated_from_preview(self):
        from library import StaleImport
        from spaces import Directory

        book = Directory(self.m)
        book.create("临时项目")
        person = book.add("临时项目", "甲")
        contact = self.lib.import_state(person)
        project = self.lib.import_state("临时项目")
        book.delete_project("临时项目", book.deletion_preview("临时项目"))
        book.create("临时项目")
        for state in (contact, project, self.lib.import_state(person)):
            with self.assertRaises(StaleImport):
                self.lib.apply(state.target, self.docs, expected=state)
            self.assertFalse(self.lib.known(state.target))

    def test_atomicity(self):
        old = self.lib.dump()
        d = self.docs[0]
        one = Document(d.key, d.name, d.fingerprint, {}, [])
        bad = Document("invalid", "invalid", "bad", {}, [])
        with self.assertRaises(ValueError):
            self.lib.apply("小说", [one, bad])
        self.assertEqual(self.lib.dump(), old)

    def test_aliases(self):
        self.lib.bind("Code.exe", "代码")
        self.assertEqual(self.lib.resolve(file_id(SAMPLE), "Code.exe"), ["小说"])
        self.assertEqual(self.lib.resolve(app="CODE.EXE"), ["代码"])
        self.lib.apply("同人", self.docs)
        self.assertEqual(len(self.lib.resolve(file_id(SAMPLE))), 2)
        self.lib.bind("code.exe", "")
        self.assertEqual(self.lib.resolve(app="code.exe"), [])

    def test_backup_versions(self):
        self.lib.bind("Code.exe", "代码")
        self.lib.share("小说", "linxiyao", "林夕瑶")
        old = self.lib.dump()
        f = self.base / "v2.json"
        self.m.save(f)
        raw = f.read_text(encoding="utf8")
        self.assertNotIn("制作备注", raw)
        self.assertNotIn(str(SAMPLE.parent), raw)
        self.m.load(f, True)
        self.m.load(f)
        self.assertEqual(self.lib.dump(), old)
        f.write_text(
            json.dumps({"version": 1, "events": [], "settings": []}), encoding="utf8"
        )
        self.m.load(f)
        self.assertEqual(self.lib.dump(), old)
        self.m.load(f, True)
        self.assertFalse(self.lib.list("小说"))

    def test_ui(self):
        r = tk.Tk()
        r.withdraw()
        a = runpy.run_path(str(SAMPLE.with_name("echo.pyw")))["App"](r, ":memory:")
        self.addCleanup(a.close)

        def wait(fn):
            deadline = time.monotonic() + 12
            while not fn() and time.monotonic() < deadline:
                r.update()
                time.sleep(0.01)
            self.assertTrue(
                fn(),
                (a.status.cget("text"), a.order, a.py.get(), a.docs.info.cget("text")),
            )

        wait(lambda: a.demo)
        from foreground import app_name

        self.assertTrue(app_name(r.winfo_id()).lower().startswith("python"))
        a.tabs.select(2)
        r.update()
        panel = a.docs
        mixed = self.base / "混合.md"
        mixed.write_text("# 助记词：\n「烟云小舟」\n「栖雾港」", encoding="utf8")
        panel.start([mixed])
        wait(lambda: panel.future is None)
        self.assertIn("过滤行数 1", panel.summary.cget("text"))
        self.assertEqual([item[1] for item in panel.entries], ["栖雾港"])
        panel.invalidate()
        panel.start([SAMPLE])
        wait(lambda: panel.future is None)
        self.assertTrue(panel.preview)
        self.assertFalse(panel.lib.list("试用"))
        index = next(i for i, x in enumerate(panel.entries) if x[1] == "栖雾港")
        panel.words.selection_set(str(index))
        panel.exclude()
        panel.apply()
        self.assertFalse(panel.lib.weights("试用", "qiwugang", ""))
        self.assertTrue(panel.lib.list("试用"))
        a.role_choices()
        self.assertIn("林夕瑶", a.role_box["values"])
        for person, w, tail in [("林夕瑶", "意义", "急"), ("沈知远", "异议", "动")]:
            panel.try_role(person)
            wait(lambda: bool(a.steps.parts))
            self.assertEqual(a.order[0], w)
            panel.try_role(person, "xianbie")
            wait(lambda: bool(a.steps.parts))
            self.assertEqual(a.steps.parts, ("先别", tail))
            a.tab()
            a.tab()
            self.assertEqual(a.before.get(), person + "：先别" + tail)
        a.tabs.select(2)
        r.update()
        a.project.set("B")
        panel.start([SAMPLE])
        a.project.set("C")
        wait(lambda: panel.future is None)
        self.assertFalse(panel.preview)
        self.assertFalse(panel.lib.list("C"))
