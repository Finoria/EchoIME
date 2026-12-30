"""Offline document parsing. No network, external XML, macros or source text persistence."""

import codecs
import hashlib
import os
import re
import stat
import unicodedata
import zipfile
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree as ET

from cassotis import Dictionary
from sensitive import DOCUMENT, EMPTY_LABEL, detection_text

FORMATS = {".txt", ".md", ".markdown", ".docx"}
LIMIT = 8 * 1024**2
HAN = r"[\u3400-\u9fff]"
TOKEN = rf"(?:{HAN}{{1,8}}|[A-Za-z][A-Za-z0-9_-]{{0,19}})"
SPEAKER = re.compile(rf"^({TOKEN})\s*[：:]\s*(.*)$")
EXCLUDE = {
    "旁白",
    "动作",
    "独白",
    "内心",
    "时间",
    "场景",
    "地点",
    "说明",
    "备注",
    "名称",
    "标题",
    "注",
    "作者",
    "人物",
    "角色",
    "制作备注",
}
STOP = {
    "这个",
    "那个",
    "他们",
    "我们",
    "你们",
    "什么",
    "一个",
    "自己",
    "的是",
    "但是",
    "就是",
    "所以",
    "如果",
    "这样",
    "已经",
    "觉得",
    "不是",
    "这里",
    "可以",
    "怎么",
    "没有",
    "知道",
    "一下",
    "那么",
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def file_id(path):
    return digest(os.path.normcase(os.path.abspath(path)).encode("utf8"))


def linked(p):
    return p.is_symlink() or (hasattr(p, "is_junction") and p.is_junction())


def paths_in(folder):
    def on_error(exc):
        raise exc

    for root, dirs, files in os.walk(folder, followlinks=False, onerror=on_error):
        base = Path(root)
        dirs[:] = sorted(
            d for d in dirs if not d.startswith(".") and not linked(base / d)
        )
        for name in sorted(files):
            p = base / name
            if (
                not name.startswith((".", "~$"))
                and p.suffix.lower() in FORMATS
                and not linked(p)
            ):
                yield p


def unpack_docx(raw):
    with zipfile.ZipFile(BytesIO(raw)) as z:
        info = z.getinfo("word/document.xml")
        if info.file_size > LIMIT:
            raise ValueError("DOCX 正文 XML 超过 8 MiB")
        with z.open(info) as stream:
            xml = stream.read(LIMIT + 1)
    if len(xml) > LIMIT or b"<!DOCTYPE" in xml.upper() or b"\x00" in xml:
        raise ValueError("不支持的 DOCX XML 格式")
    doc = ET.fromstring(xml)
    tag = lambda el: el.tag.rsplit("}", 1)[-1]
    lines = []
    for para in doc.iter():
        if tag(para) == "p":
            lines.append(
                "".join(
                    (e.text or "")
                    if tag(e) == "t"
                    else "\n"
                    if tag(e) in ("br", "cr")
                    else " "
                    if tag(e) == "tab"
                    else ""
                    for e in para.iter()
                )
            )
    return "\n".join(lines)


def read_file(path):
    if (
        path.suffix.lower() not in FORMATS
        or linked(path)
        or not stat.S_ISREG(path.stat().st_mode)
    ):
        raise ValueError("仅支持本地普通文档")
    with path.open("rb") as f:
        raw = f.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError("单个文件超过 8 MiB")
    if path.suffix.lower() == ".docx":
        text = unpack_docx(raw)
    elif raw.startswith((codecs.BOM_UTF16_BE, codecs.BOM_UTF16_LE)):
        text = raw.decode("utf16")
    else:
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("gb18030")
    if "\0" in text:
        raise ValueError("疑似二进制内容")
    text = unicodedata.normalize(
        "NFC", text.replace("\r\n", "\n").replace("\r", "\n")
    ).strip()
    if len(text) > 500000:
        raise ValueError("单个文档超过 50 万字")
    return text


def dialogue(line):
    m = SPEAKER.match(line.strip()) or re.match(
        r"^([A-Z][A-Z0-9_-]{1,19})[ \t]+(.+)$", line.strip()
    )
    if m and m[1] not in EXCLUDE:
        return m[1], m[2]
    return "", line


def sections(text, stats=None):
    pending_value = False
    fence = ""
    for s in text.splitlines():
        s = s.strip()
        if s.startswith(("~~~", "\x60\x60\x60")):
            if not fence:
                fence = s[:3]
            elif s.startswith(fence):
                fence = ""
            continue
        if fence or not s:
            continue
        check = detection_text(s)
        if s.startswith(("#", "//", "<!--", "制作备注：", "备注：")):
            pending_value = pending_value or bool(
                EMPTY_LABEL.search(check.lstrip("#/ "))
            )
            continue
        masked = DOCUMENT.search(check)
        if pending_value or masked:
            pending_value = bool(masked and EMPTY_LABEL.search(check))
            if stats is not None:
                stats["过滤"] += 1
            continue
        s = re.sub(r"!?\[([^]]{0,128})\]\([^)]*\)", r"\1", s)
        s = re.sub(r"https?://\S+|\x60[^\x60]*\x60", " ", s).replace("**", "").strip()
        if not s:
            continue
        if s[0] in "%&":
            yield ("独白" if s[0] == "%" else "动作"), "", s[1:]
        else:
            role, body = dialogue(s)
            yield ("对白" if role else "正文"), role, body


class Reader:
    def __init__(self, factory=None):
        self.dictionary = (factory or Dictionary)()
        if not self.dictionary.db:
            raise RuntimeError("文档注音需要本机言泉 2.11.0 简体词库")
        self.direct = lru_cache(maxsize=24000)(self._lookup)

    def _lookup(self, word):
        r = self.dictionary.db.execute(
            "SELECT pinyin FROM dict_base WHERE text=? ORDER BY weight DESC LIMIT 1",
            (word,),
        ).fetchone()
        return r[0] if r and re.fullmatch("[a-z]+", r[0]) else ""

    def romanize(self, word):
        if word.isascii():
            return word.lower() if word.isalpha() else ""
        result = ""
        while word:
            for n in range(min(6, len(word)), 0, -1):
                py = self.direct(word[:n])
                if py:
                    result += py
                    word = word[n:]
                    break
            else:
                return ""
        return result

    def close(self):
        self.direct.cache_clear()
        self.dictionary.close()


def analyze(text, reader):
    """Repeated clauses, marked proper names, then closed frequent substrings."""
    counts = Counter()
    roles = Counter()
    marked = Counter()
    phrases = Counter()
    stats = Counter()
    for kind, role, line in sections(text, stats):
        stats[kind] += 1
        if role:
            roles[role] += 1
            marked[role] += 1
        for word in re.findall(rf"[「《【“]({HAN}{{2,10}})[」》】”]", line):
            marked[word] += 1
        for word in re.findall(
            rf"(?:名叫|叫作|名为|我叫)({HAN}{{2,4}})(?=[，。！？、；\s]|$)", line
        ):
            marked[word] += 1
        for run in re.findall(HAN + "+", line):
            if 2 <= len(run) <= 10:
                phrases[(role, run)] += 1
            for n in range(2, min(6, len(run)) + 1):
                counts.update(run[i : i + n] for i in range(len(run) - n + 1))
            if role:
                for n in (2, 3, 4, 5):
                    if len(run) > n:
                        phrases[(role, run[:n])] += 1
    terms = {}

    def put(w, role, kind, n):
        if len(w) > 1 and len(set(w)) == 1 and kind not in ("人物", "专名"):
            return
        if w in STOP and kind != "专名":
            return
        py = reader.romanize(w)
        if py and (role, w) not in terms:
            terms[role, w] = (py, w, role, kind, n)

    for w, n in marked.most_common(200):
        put(w, "", "人物" if w in roles else "专名", n)
    for (role, w), n in sorted(
        phrases.most_common(1500), key=lambda it: -len(it[0][1])
    ):
        if n < 2:
            continue
        put(w, role, "口癖" if role else "短语", n)
    covered = Counter()
    for w, n in sorted(counts.most_common(5000), key=lambda it: -len(it[0])):
        if n < 2:
            continue
        if len(w) > 2:
            for part in (w[1:], w[:-1]):
                covered[part] = max(covered[part], n)
        if covered[w] >= n or w[0] in "的是了和在就都也" or w[-1] in "的了是在和":
            continue
        if w in marked or (not reader.direct(w) and (n < 3 or len(w) < 3)):
            continue
        put(w, "", "高频词", n)
    return dict(stats), sorted(
        terms.values(),
        key=lambda t: (
            t[3] not in ("专名", "人物"),
            t[3] != "口癖",
            -t[-1],
            -len(t[1]),
            t[1],
        ),
    )[:500]


@dataclass
class Document:
    key: str
    name: str
    fingerprint: str
    stats: dict
    terms: list
    filtered: int = 0  # Preview only, never added to the stored categories.


def scan(paths, known, progress, stopped, *, dictionary=None):
    """Skip unchanged inputs. The caller applies the entire preview in one transaction."""
    reader = Reader(dictionary) if dictionary else Reader()
    changed = []
    errors = []
    unchanged = 0
    chars = 0
    seen = set()
    try:
        for i, path in enumerate(paths, 1):
            if stopped():
                break
            if i > 200:
                errors.append("达到每批 200 个文件上限，其余未处理")
                break
            key = file_id(path)
            if key in seen:
                continue
            seen.add(key)
            progress(i, path.name)
            try:
                text = read_file(path)
                chars += len(text)
                if chars > 2000000:
                    errors.append("本批超过 200 万字，其余未处理")
                    break
                fp = digest(text.encode("utf8"))
                if known.get(key) == fp:
                    unchanged += 1
                    continue
                stats, terms = analyze(text, reader)
                filtered = stats.pop("过滤", 0)
                changed.append(Document(key, path.name, fp, stats, terms, filtered))
            except (
                OSError,
                ValueError,
                zipfile.BadZipFile,
                KeyError,
                ET.ParseError,
                RuntimeError,
            ) as e:
                errors.append(f"{path.name}：{e}")
    finally:
        reader.close()
    return changed, unchanged, errors
