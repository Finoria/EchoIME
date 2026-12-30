import unittest
from types import SimpleNamespace

from lab.solo_recall_audit import missing_stage, model_stage, trace_decoder


class RecallAuditTests(unittest.TestCase):
    def test_model_pages(self):
        ranked = list(range(1, 20))
        for index, expected in [
            (6, "first_page"),
            (7, "later_page"),
            (18, "later_page"),
            (19, "rank_cut"),
            (20, "absent"),
        ]:
            self.assertEqual(model_stage(ranked, index), expected)

    def test_cuts(self):
        tokens = tuple("nbc")
        target = "你保存"
        paths = {tokens: set()}
        terms = [("其他", 1)] * 9 + [("保存", 1)]
        prefix = [(1, "你")]
        decoder = SimpleNamespace(
            terms=lambda t: terms if t == tokens[1:] else [], _sentence=lambda t: prefix
        )

        def stage():
            return missing_stage(decoder, [], paths, target)

        self.assertEqual(stage(), "beam_cut")
        terms.insert(0, ("别的", 1))
        self.assertEqual(stage(), "not_joined")
        terms.pop(0)
        prefix.clear()
        self.assertEqual(stage(), "not_joined")
        paths[tokens].add(target)
        self.assertEqual(stage(), "decoder_cut")
        self.assertEqual(missing_stage(decoder, [target], paths, target), "query")
        self.assertEqual(
            missing_stage(decoder, [], {tokens[:2]: set()}, target), "no_split"
        )

    def test_trace_restores_decoder(self):
        def sentence(tokens):
            return [(1, "你保存")]

        decoder = SimpleNamespace(_sentence=sentence)
        decoder._decode = lambda key: (
            [word for _, word in decoder._sentence(tuple(key))],
            None,
        )
        self.assertEqual(
            trace_decoder(decoder, "nbc"), (["你保存"], {tuple("nbc"): {"你保存"}})
        )
        self.assertIs(decoder._sentence, sentence)
