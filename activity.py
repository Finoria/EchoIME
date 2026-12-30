"""Local input policy and daily counters. No input strings in the counter store."""

import mmap
import ntpath
import re
import struct
from datetime import date, timedelta
from threading import Lock


def executable(value):
    name = ntpath.basename(value.strip().strip('"')).strip().lower()
    if not re.fullmatch(r'[^<>:"/\\|?*\x00-\x1f]{1,251}\.exe', name):
        raise ValueError("请填写完整进程名，例如 notepad.exe")
    return name


class Policy:
    """The TIP checks this read-only snapshot before requesting a TSF text range."""

    def __init__(self, token):
        self.view = mmap.mmap(-1, 65536, tagname="Local\\EchoIME.Policy." + token)
        self.version = 0
        self.update(False, (), False)

    def update(self, private, excluded, stats):
        names = frozenset(executable(x) for x in excluded)
        data = ("\n".join(sorted(names)) + "\0").encode("utf-16-le")
        if len(data) > 65528:
            raise ValueError("排除列表已满")
        # An odd revision means a write is in progress. Readers fail closed.
        v = self.version + 2
        self.view[:4] = struct.pack("<I", v - 1)
        self.private, self.excluded, self.stats = private, names, stats
        self.view[4:8] = struct.pack("<I", int(private))
        self.view[8 : 8 + len(data)] = data
        self.version = v
        self.view[:4] = struct.pack("<I", v)

    def blocked(self, app):
        return self.private or not app or app.lower() in self.excluded


SCHEMA = """CREATE TABLE IF NOT EXISTS echo_daily(
    day TEXT PRIMARY KEY, han INTEGER, choices INTEGER, first INTEGER,
    offers INTEGER, taken INTEGER, extra INTEGER)"""
EMPTY = (0,) * 6


class Activity:
    def __init__(self, today=date.today):
        self.today = today
        self.lock = Lock()
        self.pending = {}
        self.sessions = {}

    def begin(self, h, seq):
        with self.lock:
            self.sessions[h] = (seq, False, False, False)

    def forget(self, h):
        with self.lock:
            self.sessions.pop(h, None)

    def reset_sessions(self):
        with self.lock:
            self.sessions.clear()

    def record(self, h, seq, code):
        # One offer and at most one adoption per request, including multi-Tab.
        with self.lock:
            if h not in self.sessions:
                return
            current, offered, taken, chosen = self.sessions[h]
            if current != seq:
                return
            day = self.today().isoformat()
            if code == "#O":
                if offered:
                    return
                delta = (0, 0, 0, 1, 0, 0)
                offered = day
            else:
                m = re.fullmatch(r"#([012]),([0-9]{1,3}),([0-9]{1,3})", code)
                if not m:
                    return
                kind, han, extra = map(int, m.groups())
                choice = kind != 2
                if (
                    (choice and chosen)
                    or extra > han
                    or han > 384
                    or (not choice and not offered)
                ):
                    return
                adopted = bool(offered and not taken and (not choice or extra > 0))
                # Attribute an adoption to its offer day, even across midnight.
                if adopted and offered != day:
                    row = list(self.pending.get(offered, EMPTY))
                    row[4] += 1
                    self.pending[offered] = tuple(row)
                    taken = True
                    adopted = False
                delta = (han, int(choice), int(kind == 0), 0, int(adopted), extra)
                chosen |= choice
                taken |= adopted
            self.sessions[h] = (seq, offered, taken, chosen)
            self.pending[day] = tuple(
                a + b for a, b in zip(self.pending.get(day, EMPTY), delta)
            )

    def flush(self, db):
        with self.lock:
            if not self.pending:
                return
            with db:
                db.executemany(
                    """INSERT INTO echo_daily VALUES(?,?,?,?,?,?,?)
                    ON CONFLICT(day) DO UPDATE SET han=han+excluded.han,
                    choices=choices+excluded.choices, first=first+excluded.first,
                    offers=offers+excluded.offers, taken=taken+excluded.taken,
                    extra=extra+excluded.extra""",
                    [(d, *row) for d, row in self.pending.items()],
                )
            self.pending.clear()

    def clear(self, db):
        with self.lock:
            with db:
                db.execute("DELETE FROM echo_daily")
            self.pending.clear()
            self.sessions.clear()


def days(db, count, today=None):
    today = today or date.today()
    labels = [(today - timedelta(days=i)).isoformat() for i in range(count)]
    rows = {
        day: tuple(values)
        for day, *values in db.execute(
            "SELECT * FROM echo_daily WHERE day BETWEEN ? AND ?",
            (labels[-1], labels[0]),
        )
    }
    return [(day, rows.get(day, EMPTY)) for day in labels]
