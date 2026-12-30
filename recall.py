"""Derive personal abbreviations from the stored pronunciation, never a guessed reading."""

from decoder import INITIALS


def matches(word, full, typed, readings):
    # Advance by one Han character, preserving polyphonic syllable boundaries.
    # No exponential table of aliases, and no independent records to expire.
    positions = {(0, 0)}
    for ch in word:
        following = set()
        for i, j in positions:
            for syllable in readings.get(ch, ()):
                if not full.startswith(syllable, i):
                    continue
                forms = {syllable, syllable[0]}
                if syllable[:2] in INITIALS:
                    forms.add(syllable[:2])
                for form in forms:
                    if typed.startswith(form, j):
                        end = j + len(form)
                        if typed[end : end + 1] == "'":
                            end += 1
                        following.add((i + len(syllable), end))
        if not following:
            return False
        positions = following
    return (len(full), len(typed)) in positions


def personal(dictionary, mem, scope, key, typed, canonical=None):
    items = mem.items(scope, key)
    decoder = getattr(dictionary, "decoder", None)
    if decoder and 2 <= len(key) <= 80:
        rows = mem.db.execute(
            """SELECT DISTINCT py,word FROM events
               WHERE project=? AND py GLOB ? AND length(py)>? AND length(word) BETWEEN 2 AND ?""",
            (scope, key[0] + "*", len(key), len(key)),
        ).fetchall()
        with mem.db:
            for full, word in rows:
                if matches(word, full, typed, decoder.readings):
                    items.extend(mem._live(scope, full, word))
    items.sort(key=lambda x: (x.py != key, -x.score, -x.last))
    weights = {}
    for x in items:
        # A deliberate multi-character entry should survive even a low LM score.
        boost = 0
        if len(x.word) >= 2 and x.bias >= 0:
            boost = (4.3 if x.py == key else 3.3) if len(x.word) >= 3 else 1.5
        if canonical is not None:
            canonical.setdefault(x.word, x.py)
        weights.setdefault(x.word, x.score + boost)
        if len(weights) >= 10:
            break
    return weights
