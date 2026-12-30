"""Second, reverse-order timing pass. Run each worker in its own process."""

import argparse
import json
from pathlib import Path

from lab import six_stream as stream
from lab.initial_bench import digest

runner = stream.runner


def stamp(directory):
    return {
        "stream": digest(directory / "stream.json"),
        "timing": digest(Path(__file__)),
    }


def run(directory, plan):
    data = stream.dataset()
    if json.loads((directory / "stream.json").read_text("utf8")) != stream.stamp(
        directory, data
    ):
        raise ValueError("Changed timing sample")
    dest = directory / "timing"
    path = dest / "manifest.json"
    if plan == "freeze":
        dest.mkdir(exist_ok=False)
        runner.bench.save(path, stamp(directory))
        return
    if json.loads(path.read_text("utf8")) != stamp(directory):
        raise ValueError("Changed timing order")
    runner.execute(dest, data[1]["sample"], digest(path), plan, "reverse")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("plan", choices=("freeze", *runner.BUDGET))
    p.add_argument("directory", type=Path)
    a = p.parse_args()
    run(a.directory, a.plan)
