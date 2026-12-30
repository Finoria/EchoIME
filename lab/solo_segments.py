"""Synthetic receipts only. No service, account, dictionary, or user text."""

import os

from lab.build_solo import DATA


def replay(pattern):
    from lab.solo_adapt import SessionPace

    pace = SessionPace()
    output = []
    for i, action in enumerate(pattern):
        seq = str(i)
        pace.begin_scope(1, seq, "A", "test.exe")
        shown = pace.segments(1, seq, ("我今天", "也是", "这样"))
        output.append(str(len(shown) - 1))
        codes = ["#O", "#1,3,0" if action == "O" else "#0,3,0"]
        if action in "SF":
            codes.append("#2,2,2")
        if action == "F" and len(shown) == 3:
            codes.append("#2,2,2")
        for code in codes:
            pace.record_scope(1, seq, code, "test.exe")
    return "".join(output)


if __name__ == "__main__":
    os.environ["ProgramW6432"] = str(DATA / "empty-program-files")
    for name, pattern in [
        ("first", "S" * 24),
        ("both", "F" * 24),
        ("alternating", "SF" * 12),
        ("change", "S" * 16 + "F" * 8),
        ("word", "-" * 24),
        ("other", "O" * 24),
    ]:
        output = replay(pattern)
        print(name, output, "shortened", output.count("1"))
