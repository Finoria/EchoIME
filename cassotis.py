"""Read-only adapter for the installed Cassotis 2.11.0 x64 runtime."""

import ctypes as c
import os
import sqlite3
from pathlib import Path

from decoder import Decoder

ROOT = Path(os.environ.get("ProgramW6432", "C:/Program Files")) / "Cassotis IME/runtime"
BASE = next(ROOT.glob("2.11.0_*/base_dict/dict_sc.db"), None)
SAMPLES = {
    "dongzuo": ["动作"],
    "yiyi": ["意义", "一一", "异议", "依依"],
    "linxiyao": ["林夕遥", "林熙瑶"],
    "juese": ["角色", "绝色"],
}


class Dictionary:
    def __init__(self, path=BASE):
        self.decoder = None
        self.db = None
        if path:
            self.db = sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)
            self.db.execute("PRAGMA query_only=ON")
            self.decoder = Decoder(self.db, path.parent.parent)

    def lookup(self, pinyin):
        if not self.db:
            return SAMPLES.get(pinyin, [])
        return list(self.decoder.decode(pinyin)[0])

    def description(self, key):
        if not self.decoder:
            return key
        _, tokens, corrected = self.decoder.decode(key)
        return ("纠错 · " if corrected else "") + (" ".join(tokens) or key)

    def clear_input_cache(self):
        if self.decoder:
            self.decoder.decode.cache_clear()
            self.decoder.terms.cache_clear()
            self.decoder.initials.clear()

    def basic(self, key):
        # Keep the two decoder calls in one lookup, then discard the raw key
        # and its derived syllable combinations even if the lookup fails.
        try:
            return self.description(key), self.lookup(key)
        finally:
            self.clear_input_cache()

    def strengths(self, text):
        if not self.db or len(text) < 2:
            return {}
        words = {
            text[i : i + n]
            for n in range(2, min(6, len(text)) + 1)
            for i in range(len(text) - n + 1)
        }
        marks = ",".join("?" for _ in words)
        return dict(
            self.db.execute(
                f"SELECT text,max(weight) FROM dict_base WHERE text IN ({marks}) GROUP BY text",
                tuple(words),
            )
        )

    def close(self):
        if self.db:
            self.db.close()


class Model:
    def __init__(self):
        if BASE is None or c.sizeof(c.c_void_p) != 8:
            raise RuntimeError("未检测到言泉 2.11.0 或 64 位环境")
        folder = BASE.parent.parent
        with os.add_dll_directory(str(folder)):
            lib = c.CDLL(str(folder / "cassotis_pinyin_transformer_ort.dll"))
            I, W, H, F = c.c_int, c.c_wchar_p, c.c_void_p, c.POINTER(c.c_float)
            lib.nc_lm_create.argtypes = [W, I, W, I]
            lib.nc_lm_create.restype = H
            lib.nc_lm_destroy.argtypes = [H]
            lib.nc_lm_destroy.restype = None
            lib.nc_lm_score.argtypes = [H, W, c.POINTER(W), I, I, I, F, I, W, I]
            lib.nc_lm_continue.argtypes = [H, W, W, I, W, I, F, I, W, I]
            self.lib = lib
            self.error = c.create_unicode_buffer(512)
            self.h = lib.nc_lm_create(str(folder / "char_lm"), 2, self.error, 512)
            if not self.h:
                raise RuntimeError(self.error.value or "模型加载失败")

    def score(self, before, words):
        n = len(words)
        if not n:
            return {}
        seq = (c.c_wchar_p * n)(*words)
        out = (c.c_float * n)()
        count = self.lib.nc_lm_score(
            self.h, before[-64:], seq, n, 1, 0, out, 900, self.error, 512
        )
        if count < 0:
            raise RuntimeError(self.error.value or "评分超时")
        return dict(zip(words[:count], out))

    def predict(self, before, word):
        buf = c.create_unicode_buffer(17)
        prob = (c.c_float * 8)()
        count = self.lib.nc_lm_continue(
            self.h, before[-64:], word, 8, buf, 17, prob, 1500, self.error, 512
        )
        if count < 0:
            raise RuntimeError(self.error.value or "续写超时")
        return buf.value, list(prob[:count])

    def close(self):
        if self.h:
            self.lib.nc_lm_destroy(self.h)
            self.h = None


if __name__ == "__main__":
    from time import perf_counter as clock

    d = Dictionary()
    print(BASE, d.lookup("dongzuo"), d.lookup("yiyi"))
    t = clock()
    m = Model()
    print("load ms", round(1000 * (clock() - t)))
    for before in (
        "这件事没有任何",
        "他对这个方案提出了",
        "请大家按顺序",
        "这件事非常有",
    ):
        t = clock()
        scores = m.score(before, ["意义", "异议", "一一", "依依"])
        t1 = clock()
        w = max(scores, key=scores.get)
        cont, logs = m.predict(before, w)
        print(
            before,
            w,
            cont,
            [round(x, 1) for x in logs],
            "ms",
            round(1000 * (t1 - t)),
            round(1000 * (clock() - t1)),
        )
    m.close()
    d.close()
