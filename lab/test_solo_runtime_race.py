import unittest

from lab.solo_runtime_race import check_frame


class FrameTests(unittest.TestCase):
    def test_newer_or_same_request(self):
        current = 10
        for stage in ("D*", "R", "F:0120"):
            current = check_frame(["01011", stage, "wo", "我", ""], current)
            self.assertEqual(current, 11)

    def test_late_order_and_tail_rejected(self):
        for stage in ("R", "F"):
            with self.assertRaisesRegex(RuntimeError, "superseded"):
                check_frame(["01012", stage, "woj", "我家", "我家"], 13)

    def test_foreign_and_empty_responses_rejected(self):
        for frame in (
            [],
            ["01020", "F", "wo", "我", ""],
            ["01010", "F", "wo", "", ""],
            ["01010", "X", "wo", "我", ""],
        ):
            with self.assertRaises(RuntimeError):
                check_frame(frame, 10)
