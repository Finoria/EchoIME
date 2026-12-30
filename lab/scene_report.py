"""Turn verified synthetic results into one self-contained local HTML page."""

import argparse
import json
from hashlib import sha256
from pathlib import Path

from lab.scene_bench import FORMS, LEXICON, VARIANTS, manifest, rank_labels, verify_run
from lab.scene_set import load


def page_data(trials, runs):
    if set(runs) != set(VARIANTS) or any(
        len(items) != len(trials) for items in runs.values()
    ):
        raise ValueError("All five variants must have the same number of trials")
    rows = []
    for i, t in enumerate(trials):
        c = t.case
        row = {
            "group": c.group,
            "category": c.category,
            "before": c.before,
            "target": c.target,
            "after": c.after,
            "form": FORMS[c.form],
            "key": c.key,
            "lexicon": LEXICON[t.lexicon],
            "synonyms": t.equivalents,
            "intents": t.intents,
        }
        hits = []
        for name in VARIANTS:
            hit = runs[name][i]
            hits.append(
                [
                    rank_labels(t, hit["candidates"]),
                    hit["candidates"][:6],
                    round(hit["ms"], 3),
                ]
            )
        row["hits"] = hits
        rows.append(row)
    return {"models": list(VARIANTS.values()), "rows": rows}


def render(directory):
    scenes, trials, prior = load()
    frozen = directory / "manifest.json"
    if json.loads(frozen.read_text("utf8")) != manifest(scenes, trials, prior):
        raise ValueError("Corpus, scoring code or engine changed")
    version = sha256(frozen.read_bytes()).hexdigest()
    runs = {}
    for name in VARIANTS:
        run = json.loads((directory / (name + ".json")).read_text("utf8"))
        verify_run(trials, run, version, name)
        runs[name] = run["results"]
    data = json.dumps(
        page_data(trials, runs), ensure_ascii=False, separators=(",", ":")
    )
    tpl = Path(__file__).with_name("scene_report.html").read_text("utf8")
    if tpl.count("@DATA@") != 1:
        raise ValueError("Expected a single data slot")
    return tpl.replace("@DATA@", data.replace("<", r"\u003c"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    page = render(args.directory)
    with args.output.open("x", encoding="utf8") as f:
        f.write(page)
