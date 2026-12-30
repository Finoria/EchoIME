"""Trace the synthetic dictionary benchmark through decoding and model ranking."""

import os
import tempfile
from collections import Counter, defaultdict
from itertools import groupby
from unittest.mock import patch

from lab.build_solo import DATA
from lab.solo_ambiguity import corpus_for
from lab.solo_preorder import run


def trace_decoder(decoder, key):
    # Capture only paths actually evaluated, including early returns for
    # exact syllables. Bypass the result cache, keeping term lookup unchanged.
    paths = {}
    sentence = decoder._sentence

    def capture(tokens):
        beam = sentence(tokens)
        paths[tokens] = {text for _, text in beam}
        return beam

    with patch.object(decoder, "_sentence", capture):
        decoded = decoder._decode(key)[0]
    return decoded, paths


def missing_stage(decoder, decoded, paths, target):
    if target in decoded:
        return "query"
    paths = {
        tokens: beam for tokens, beam in paths.items() if len(tokens) == len(target)
    }
    if not paths:
        return "no_split"
    if any(target in beam for beam in paths.values()):
        return "decoder_cut"
    # Reconstruct membership before the last beam's top-22 cut, using the
    # same prefix beams and the same ten-term cap as Decoder._sentence.
    for tokens in paths:
        for i in range(len(tokens)):
            if target[i:] not in {w for w, _ in decoder.terms(tokens[i:])[:10]}:
                continue
            if not i or any(w == target[:i] for _, w in decoder._sentence(tokens[:i])):
                return "beam_cut"
    return "not_joined"


def model_stage(ranked, target):
    if target not in ranked:
        return "absent"
    slot = ranked.index(target)
    if slot < 6:
        return "first_page"
    if slot < 18:
        return "later_page"
    return "rank_cut"


def evaluate(engine, host, _table):
    from lab.solo_typo import prepare
    from pipeline import query

    decoder = engine.lex.decoder
    data = corpus_for(engine.lex.db)
    totals = Counter()
    counts = defaultdict(Counter)
    examples = defaultdict(list)
    for key, items in groupby(data, key=lambda row: row[1]):
        decoded, paths = trace_decoder(decoder, key)
        if list(decoded) != engine.lex.lookup(key):
            raise RuntimeError("decoder trace mismatch")
        q = prepare(engine.lex, key, query(engine.lex, engine.mem, "实验", key, ""), "")
        order = host.provisional_order(key, "", "", q.words, q.weights)
        ranked, _ = engine.rank_candidates(key, "", "", q=q)
        for group, _, target in items:
            if len(target) != 3:
                raise RuntimeError("only three-character targets are supported")
            totals[group] += 1
            # SoloPredictor exposes 18 choices, plus single characters only.
            outcome = model_stage(ranked, target)
            if target in order:
                reason = "present" if target in order[:18] else "packet_cut"
            else:
                reason = missing_stage(decoder, decoded, paths, target)
            counts[group, reason][outcome] += 1
            if reason != "present" and len(examples[group, reason, outcome]) < 2:
                examples[group, reason, outcome].append((key, target))
    for group, total in sorted(totals.items()):
        missing = Counter()
        print(group, total)
        for (category, reason), results in sorted(counts.items()):
            if group != category:
                continue
            print(reason, sum(results.values()), dict(results))
            if reason not in ("present", "packet_cut"):
                missing.update(results)
        print("missing", sum(missing.values()), dict(missing))
    for bucket, items in sorted(examples.items()):
        print(*bucket, items)


if __name__ == "__main__":
    with (
        tempfile.TemporaryDirectory() as temp,
        patch.dict(
            os.environ,
            {"LOCALAPPDATA": temp, "ProgramW6432": str(DATA / "empty-program-files")},
        ),
    ):
        run(evaluate)
