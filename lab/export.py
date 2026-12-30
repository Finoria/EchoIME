"""Save synthetic ranks, not dictionary content or real input."""

import csv
import json
from pathlib import Path

from models import ROOT


def export():
    folder = Path(__file__).resolve().parent
    data = json.loads((ROOT / "result.json").read_text(encoding="utf8"))
    with (folder / "ranks.csv").open("w", encoding="utf-8-sig", newline="") as f:
        rows = csv.writer(f, lineterminator="\n")
        rows.writerow(
            [
                "领域",
                "上文",
                "目标词",
                "拼写类型",
                "拼音",
                "候选数",
                "召回",
                *[r["name"] for r in data["results"]],
            ]
        )
        for j, (domain, ctx, gold, form, py, words) in enumerate(data["cases"]):
            rows.writerow(
                [
                    domain,
                    ctx,
                    gold,
                    form,
                    py,
                    len(words),
                    "命中" if gold in words else "缺失",
                    *[r["ranks"][j] or "" for r in data["results"]],
                ]
            )


if __name__ == "__main__":
    export()
