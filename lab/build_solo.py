"""Build a local test lexicon from a pinned Rime Ice snapshot, never from installed IMEs."""

import hashlib
import json
import math
import re
import sqlite3
from collections import defaultdict
from pathlib import Path
from urllib.request import urlopen

DATA = Path(__file__).resolve().parents[1] / "work/echo11/standalone"
REV = "a324536f15d62f0f46315c4ee93f58d01d294342"
FILES = {
    "LICENSE": "3972DC9744F6499F0F9B2DBF76696F2AE7AD8AF9B23DDE66D6AF86C9DFB36986",
    "cn_dicts/8105.dict.yaml": "1F9A42B91DEA6982BAEE2551981780271AEFFD78876662B9C9F324E56B37B120",
    "cn_dicts/base.dict.yaml": "E8E00D7C55C0E3DF7487E2750595D8C0C6AD50FFF70297C6C3A345595928EAE8",
}
DB = DATA / "base_dict/solo.db"


def source(key, *, offline=False):
    p = DATA / Path(key).name
    if p.exists():
        data = p.read_bytes()
    elif offline:
        raise FileNotFoundError(p)
    else:
        with urlopen(
            f"https://raw.githubusercontent.com/iDvel/rime-ice/{REV}/{key}", timeout=60
        ) as res:
            data = res.read()
    if hashlib.sha256(data).hexdigest().upper() != FILES[key]:
        raise ValueError(key)
    if not p.exists():
        p.write_bytes(data)
    return data.decode("utf8")


def rows(*, offline=False):
    for key in list(FILES)[1:]:
        for line in source(key, offline=offline).splitlines():
            if not line or line.startswith("#"):
                continue
            fields = line.split("\t")
            if len(fields) != 3:
                continue
            w, py, freq = fields
            if not re.fullmatch("[\u3400-\u9fff]{1,16}", w) or not freq.isdecimal():
                continue
            tokens = py.split()
            if len(tokens) != len(w) or any(
                not re.fullmatch("[a-z]{1,6}", t) for t in tokens
            ):
                continue
            weight = min(
                1000, round((290 if len(w) == 1 else 400) + 40 * math.log1p(int(freq)))
            )
            yield w, tokens, weight


def build(data=DATA, *, offline=False):
    target = data / "base_dict/solo.db"
    target.parent.mkdir(parents=True, exist_ok=True)
    (data / "char_lm").mkdir(exist_ok=True)
    source("LICENSE", offline=offline)
    tmp = target.with_suffix(".building")
    if tmp.exists():
        tmp.unlink()
    db = sqlite3.connect(tmp)
    readings = defaultdict(set)
    try:
        db.executescript("""
        CREATE TABLE dict_base(id INTEGER PRIMARY KEY,text TEXT,pinyin TEXT,weight INTEGER);
        CREATE TABLE dict_jianpin(jianpin TEXT,word_id INTEGER,weight INTEGER);
        CREATE TABLE dict_base_word_frequency(text TEXT PRIMARY KEY,score INTEGER);
        CREATE VIEW dict_base_conversation_frequency AS SELECT text,weight score FROM dict_base WHERE 0;
        """)
        with db:
            for i, (word, syllables, weight) in enumerate(rows(offline=offline), 1):
                db.execute(
                    "INSERT INTO dict_base VALUES(?,?,?,?)",
                    (i, word, "".join(syllables), weight),
                )
                if 2 <= len(word) <= 6:
                    db.execute(
                        "INSERT INTO dict_jianpin VALUES(?,?,?)",
                        ("".join(t[0] for t in syllables), i, weight),
                    )
                for c, sy in zip(word, syllables):
                    readings[c].add(sy)
        db.executescript("""
        CREATE INDEX direct ON dict_base(pinyin,weight DESC);
        CREATE INDEX reverse ON dict_base(text,weight DESC);
        CREATE INDEX initial ON dict_jianpin(jianpin,weight DESC,word_id);
        INSERT INTO dict_base_word_frequency SELECT text,max(weight) FROM dict_base GROUP BY text;
        """)
        assert db.execute("PRAGMA quick_check").fetchone() == ("ok",)
        print(
            db.execute(
                "SELECT count(*),count(distinct text) FROM dict_base"
            ).fetchone(),
            len(readings),
        )
    finally:
        db.close()
    chars = {k: sorted(v) for k, v in readings.items()}
    (data / "char_lm/pinyin_readings.json").write_text(
        json.dumps(
            {"syllables": sorted(set.union(*readings.values())), "readings": chars},
            ensure_ascii=False,
        ),
        encoding="utf8",
    )
    tmp.replace(target)


if __name__ == "__main__":
    build()
