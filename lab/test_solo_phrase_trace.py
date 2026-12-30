import unittest

from lab.solo_phrase_trace import STEPS, describe


class TraceTests(unittest.TestCase):
    def setUp(self):
        self.marks = dict(
            zip(STEPS, (100, 100.042, 100.043, 100.044, 100.050, 100.051, 100.053))
        )

    def test_common_clock_and_durations(self):
        timeline, spans = describe(dict(self.marks, runtime=99.9, session=100.060))
        self.assertEqual(timeline["runtime"], -100)
        self.assertEqual(timeline["session"], 60)
        self.assertEqual(sum(spans.values()), 53)
        self.assertEqual(max(spans, key=spans.get), "enqueue")
        self.assertEqual(spans["built"], 6)

    def test_reject_reordered_or_missing_marks(self):
        with self.assertRaises(RuntimeError):
            describe(dict(self.marks, show=100.040))
        del self.marks["built"]
        with self.assertRaises(KeyError):
            describe(self.marks)
