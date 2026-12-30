import os
import tempfile
import unittest
from unittest.mock import Mock, patch

from lab.build_solo import DATA
from lab.solo_model_pages import expand
from lab.solo_postrank import supplement


class PostRankTests(unittest.TestCase):
    def test_model_expansion_guards(self):
        model = Mock(homophones={"yu"})
        for before, after, key, weights, size in [
            ("左", "", "nbc", {}, 18),
            ("", "右", "nbc", {}, 18),
            ("", "", "nbc", {"你保存": 1}, 18),
            ("", "", "yu", {}, 18),
            ("", "", "nbc", {}, 17),
            ("", "", "nbc", {}, 19),
        ]:
            words = list(range(size))
            info = (key, Mock(weights=weights))
            self.assertIs(expand(model, before, after, info, words), words)
        model.lex.decoder.terms.assert_not_called()

    def test_all_sizes(self):
        for size in range(25):
            old = list(range(size))
            for limit in (18, 22):
                for replace in (0, 1, 2, 4):
                    new = supplement(
                        old, [0, 25, 25, 26, 27, 28, 29], replace=replace, limit=limit
                    )
                    self.assertEqual(old, list(range(size)))
                    if size < 6 or size > 18:
                        self.assertEqual(new, old)
                        continue
                    drop = max(0, min(replace, size + 4 - limit))
                    self.assertEqual(
                        new, (old[: size - drop] + [25, 26, 27, 28])[:limit]
                    )
                    self.assertEqual(new[:6], old[:6])

    def test_no_displacement_when_room(self):
        old = list(range(17))
        self.assertEqual(supplement(old, [16, 18], replace=4), old + [18])
        self.assertEqual(supplement(old, [16, 18, 19], replace=1), old[:16] + [18, 19])
        with self.assertRaises(ValueError):
            supplement(old, [], replace=5)

    @unittest.skipUnless(os.name == "nt", "Windows broker")
    def test_isolated_wire(self):
        with (
            tempfile.TemporaryDirectory() as temp,
            patch.dict(
                os.environ,
                {
                    "LOCALAPPDATA": temp,
                    "ProgramW6432": str(DATA / "empty-program-files"),
                },
            ),
        ):
            from broker import Pipe
            from lab.solo_host import SoloHost

            host = Mock(spec=SoloHost, adaptive=False)
            host.candidate_limit = SoloHost.candidate_limit
            host.learning = Mock(requests={})
            host.wants_selection.return_value = False
            old = [f"候选{i}" for i in range(18)]
            words = supplement(old, ["你保存", "你编辑", "你分享", "你回复"], limit=22)
            for stage, expected in (("D", old), ("R", words), ("F", words)):
                pipe = Mock(spec=Pipe)
                pipe.send.return_value = True
                self.assertTrue(SoloHost.show(host, pipe, "1", stage, "nbc", words))
                fields = pipe.send.call_args.args[0].decode("utf-16-le").split("\n")
                self.assertEqual(fields[3].split("\t"), expected)
                host.learning.shown.assert_called_with(pipe, "1", stage, expected)
