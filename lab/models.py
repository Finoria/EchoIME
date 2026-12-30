"""Offline scoring backends. All scores use total log likelihood for Echo.rank."""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "work" / "echo11"


def load(name):
    if name == "dict":
        return None
    if name == "cassotis":
        from cassotis import Model

        return Model()
    return Sentence() if name == "4m" else Keys(name)


class Tree:
    def score(self, before, words):
        # A single causal tree contains the left context once, followed by
        # the distinct non-terminal prefixes of the proposed completions.
        import numpy as np

        if not words:
            return {}
        width = max(map(len, words))
        if width >= self.limit or not all(words):
            raise ValueError("unsupported candidate length")
        context = before[-min(64, self.limit - width) :]
        ids = [2] + [self.vocab.get(ch, 1) for ch in context]
        parents = list(range(-1, len(context)))
        depth = list(range(len(ids)))
        edges = {}
        lookup = np.zeros((len(words), width), np.int64)
        target = np.zeros_like(lookup)
        for r, w in enumerate(words):
            at = len(context)
            for j, c in enumerate(w):
                token = self.vocab.get(c, 1)
                lookup[r, j], target[r, j] = at, token
                if j + 1 < len(w):
                    if (at, token) not in edges:
                        edges[at, token] = len(ids)
                        parents.append(at)
                        depth.append(depth[at] + 1)
                        ids.append(token)
                    at = edges[at, token]
        mask = np.zeros((len(ids), len(ids)), bool)
        for i, p in enumerate(parents):
            if p >= 0:
                mask[i] = mask[p]
            mask[i, i] = True
        n = np.array(list(map(len, words)), np.int64)
        scores = self.run(
            np.array(ids, np.int64), np.array(depth, np.int64), mask, target, lookup, n
        )
        if not np.isfinite(scores).all():
            raise ValueError("nonfinite score")
        return dict(zip(words, map(float, scores), strict=True))

    def close(self):
        pass


class Keys(Tree):
    def __init__(self, name, folder=ROOT):
        import numpy as np
        import onnxruntime as ort

        key = {"8m": "6x256", "25m": "8x448"}[name]
        path = folder / ("rerank-" + key)
        cfg = json.loads(path.with_suffix(".model.json").read_text(encoding="utf8"))
        tokens = json.loads(path.with_suffix(".vocab.json").read_text(encoding="utf8"))[
            "tokens"
        ]
        self.vocab = {w: i for i, w in enumerate(tokens) if len(w) == 1}
        self.limit = cfg["max_positions"]
        options = ort.SessionOptions()
        options.intra_op_num_threads = 1
        self.session = ort.InferenceSession(
            str(path.with_suffix(".ort")), options, providers=["CPUExecutionProvider"]
        )
        self.empty = {
            x.name: np.empty(
                [v if isinstance(v, int) else 0 for v in x.shape], np.float32
            )
            for x in self.session.get_inputs()
            if x.name.startswith("cache_")
        }

    def run(self, ids, pos, mask, target, lookup, n):
        feed = dict(
            self.empty,
            nodes=ids,
            positions=pos,
            visible=mask,
            candidates=target,
            steps=lookup,
            lengths=n,
        )
        return self.session.run(["scores"], feed)[0] * n


class Sentence(Tree):
    def __init__(self):
        import numpy as np
        from safetensors import safe_open
        from scipy.special import erf

        self.erf = erf
        with safe_open(ROOT / "sentence-model.safetensors", framework="numpy") as f:
            cfg = json.loads(f.metadata()["config"])
            self.limit = cfg["context"]
            self.vocab = {
                w: i
                for i, w in enumerate(json.loads(f.metadata()["vocab"]))
                if len(w) == 1
            }
            self.layers, self.heads = cfg["n_layer"], cfg["n_head"]
            self.data = {}
            keys = set(f.keys())
            for k in keys:
                if k.endswith(".scale"):
                    continue
                a = f.get_tensor(k).astype(np.float32)
                if k + ".scale" in keys:
                    a *= f.get_tensor(k + ".scale").reshape(-1, 1)
                self.data[k] = a

    def run(self, ids, pos, mask, target, lookup, n):
        import numpy as np

        d = self.data

        def norm(x, k):
            z = x - x.mean(-1, keepdims=True)
            return (
                z / np.sqrt((z * z).mean(-1, keepdims=True) + 1e-5) * d[k + ".weight"]
                + d[k + ".bias"]
            )

        def affine(x, k):
            return x @ d[k + ".weight"].T + d[k + ".bias"]

        x = d["tok.weight"][ids] + d["pos.weight"][pos]
        for i in range(self.layers):
            b = f"blocks.{i}."
            q, k, v = (
                affine(norm(x, b + "ln1"), b + "qkv")
                .reshape(len(x), 3, self.heads, -1)
                .transpose(1, 2, 0, 3)
            )
            a = (q @ k.transpose(0, 2, 1)) / (q.shape[-1] ** 0.5)
            a[:, ~mask] = -np.inf
            a = np.exp(a - a.max(-1, keepdims=True))
            z = (a / a.sum(-1, keepdims=True)) @ v
            x += affine(z.transpose(1, 0, 2).reshape(x.shape), b + "proj")
            z = affine(norm(x, b + "ln2"), b + "fc")
            x += affine(0.5 * z * (1 + self.erf(z / 2**0.5)), b + "out")
        used, rows = np.unique(lookup, return_inverse=True)
        logits = norm(x[used], "ln_f") @ d["tok.weight"].T
        logits -= logits.max(-1, keepdims=True)
        logits -= np.log(np.exp(logits).sum(-1, keepdims=True))
        return (
            logits[rows.reshape(target.shape), target]
            * (np.arange(target.shape[1]) < n[:, None])
        ).sum(1)
