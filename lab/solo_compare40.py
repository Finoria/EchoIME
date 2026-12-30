"""Synthetic name replay. Separate keyboard reachability from joining quality."""

import os
from threading import Event
from types import SimpleNamespace

from lab.build_solo import DATA


def run(model, folder, repeats=2):
    from lab.solo_adapt import TrialLearning
    from lab.solo_host import SoloPredictor
    from lab.solo_typo import prepare
    from pipeline import query

    worker = SimpleNamespace(model=model, technical=lambda: False, interrupt=Event())
    trial = TrialLearning(
        model.mem, strengths=model.lex.strengths, readings=model.lex.decoder.readings
    )
    try:
        for dataset in (
            "names",
            "names40",
            "names_check40",
            "ordinary40",
            "ordinary43",
            "check43",
            "names43",
            "phrases",
            "phrase_check",
            "phrase_unseen",
            "ordinary39",
        ):
            samples = []
            for row in (folder / (dataset + ".txt")).read_text("utf8").splitlines():
                word, *sounds = row.split()
                choices = []
                for j, (ch, key) in enumerate(zip(word, sounds, strict=True)):
                    before = word[:j]
                    q = prepare(
                        model.lex,
                        key,
                        query(model.lex, model.mem, "试用", key, before),
                        before,
                    )
                    shown = SoloPredictor.rank_query(worker, before, "", (key, q), None)
                    pos = shown.index(ch) if ch in shown else 999
                    choices.append((ch, key, pos, ch in q.words))
                samples.append((word, choices))
            print(
                dataset,
                len(samples),
                "visible 18 / extended",
                *[
                    sum(all(x[2] < n for x in picks) for _, picks in samples)
                    for n in (18, 60)
                ],
            )
            modes = (
                ["separate", "continuous", "possessive", "visible"]
                if dataset.startswith("names")
                else ["separate"]
            )
            for mode in modes:
                missed = []
                extra = set()
                for word, picks in samples:
                    saved = set()

                    def save(p, py, text, source, *, out=saved):
                        out.add(text)

                    target = SimpleNamespace(learn=save)
                    terms = trial.terms_type(trial.skip_join)
                    before = ""
                    for r in range(repeats):
                        if mode != "continuous":
                            before = ""
                        for i, (ch, key, pos, in_raw) in enumerate(picks):
                            if mode == "visible" and (
                                pos >= 60 or (pos < 18 and not in_raw)
                            ):
                                break
                            req = SimpleNamespace(
                                p="试用", py=key, full=True, before=before[-8:]
                            )
                            terms.select(1, req, ch, pos, target, 10 * r + i)
                            before += ch
                        if mode == "possessive":
                            terms.select(
                                1,
                                SimpleNamespace(
                                    p="试用", py="de", full=True, before=before
                                ),
                                "的",
                                0,
                                target,
                                10 * r + 5,
                            )
                    failed = (
                        word not in saved
                        if dataset.startswith("names")
                        else bool(saved)
                    )
                    if failed:
                        missed.append(word)
                    extra.update(saved - {word})
                print(mode, "miss or false", missed, "fragments", sorted(extra))
    finally:
        trial.stop()


if __name__ == "__main__":
    os.environ["ProgramW6432"] = str(DATA / "empty-program-files")
    from lab.solo import BASE, HERE, Solo

    assert BASE is None
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--repeats", type=int, choices=(2, 3, 4), default=2)
    args = parser.parse_args()
    model = Solo()
    try:
        run(model, HERE, args.repeats)
    finally:
        model.close()
