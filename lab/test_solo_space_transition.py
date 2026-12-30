import unittest

from lab.solo_space_transition import decode


class TransitionTests(unittest.TestCase):
    def trace(self, paint="", retry=0, ranked=1):
        output = f"DY CLOCK 110 120 210\n{paint}\nAUDIT ms=90 retry={retry} ranked={ranked} us=1350"
        return decode(output, 90, 100, 180, 1000)

    def test_repaint_before_pick(self):
        row = self.trace("DY PAINT 175 2 D\nDY PAINT 200 1 R")
        self.assertEqual(row, ("movie", "movie-R", 10, 80, 30, 90, 55, 1.35))

    def test_late_paint_cannot_explain_first_pick(self):
        row = self.trace("DY PAINT 220 1 F", retry=1)
        self.assertEqual(row[:2], ("retry-movie", "none"))
        self.assertIsNone(row[-2])

    def test_preserve_displayed_choice(self):
        row = self.trace("DY PAINT 175 2 D", ranked=0)
        self.assertEqual(row[:2], ("print", "print-D"))
        with self.assertRaisesRegex(RuntimeError, "different word"):
            self.trace("DY PAINT 175 2 D")

    def test_invalid_clocks(self):
        with self.assertRaisesRegex(RuntimeError, "clock order"):
            decode(
                "DY CLOCK 99 120 210\nAUDIT ms=90 retry=0 ranked=1 us=1",
                90,
                100,
                180,
                1000,
            )
