"""Re-score protected synthetic right-context inputs with one changed variable."""

import argparse
from pathlib import Path
from unittest.mock import patch

from lab import initial_bench as runner
from lab import initial_protect as followup
from lab import scene_bench as bench
from lab.initial_report import same_order, verified


def rerank(rank, words, priors, scores, joint, count):
    if not 2 <= count <= len(words):
        raise ValueError("Missing reference shortlist")
    conditional = {w: v - scores[w] for w, v in zip(words, joint, strict=True)}
    center = sorted(conditional[w] for w in words[:count])[count // 2]
    weights = dict(priors)
    for w, likelihood in conditional.items():
        weights[w] = weights.get(w, 0) + max(
            -1.4, min(3.8, (likelihood - center) * 0.65)
        )
    return rank(words, weights, scores), center


def replay(trials, original):
    # Only collect scores already produced by the unmodified engine. The
    # counterfactual is computed after ranking and never fed into the engine.
    measure = bench.measure
    audit = []

    def instrument(*args, **kwargs):
        import predict

        rank = predict.rank
        lookup = predict.ShortCache.lookup
        priors, values = {}, []

        def observe_lookup(cache, key, compute):
            result = lookup(cache, key, compute)
            values.append(result)
            return result

        def observe_rank(words, weights, scores):
            actual = rank(words, weights, scores)
            if not scores:
                values.clear()
                priors.clear()
                priors.update(weights)
            elif len(values) == 2:
                i = len(audit)
                raw, joint = values
                if raw != tuple(scores[w] for w in words):
                    raise ValueError("Raw score mismatch")
                ref = original[i]
                count = ref["finalists"]
                check, center = rerank(rank, words, priors, scores, joint, len(words))
                fixed, prior = rerank(rank, words, priors, scores, joint, count)
                if check != actual:
                    raise ValueError("Right-context replay differs from live order")
                old = set(words[:count])
                audit.append(
                    {
                        "trial_id": ref["trial_id"],
                        "old_center": prior,
                        "new_center": center,
                        "first_from_old_list": actual[0] in old,
                        "original_order_reproduced": [w for w in fixed if w in old][:18]
                        == ref["candidates"],
                        "changed_order": fixed[:18] != actual[:18],
                        "first": fixed[0],
                        "rank": (
                            fixed.index(trials[i].case.target) + 1
                            if trials[i].case.target in fixed[:18]
                            else 0
                        ),
                    }
                )
            return actual

        with (
            patch.object(predict.ShortCache, "lookup", observe_lookup),
            patch.object(predict, "rank", observe_rank),
        ):
            return measure(*args, **kwargs)

    with (
        patch.object(bench, "measure", instrument),
        patch.object(runner, "choose", followup.anchored),
    ):
        actual, _ = runner.evaluate(trials, "both")
    if len(audit) != len(trials):
        raise ValueError("Incomplete right-context trace")
    return actual, audit


def diagnose(directory):
    trials, _, runs, _, _ = verified(directory)
    ids = [i for i, t in enumerate(trials) if t.case.after]
    reference = [runs["dual"]["results"][i] for i in ids]
    protected = [runs["protect"]["results"][i] for i in ids]
    actual, recentered = replay([trials[i] for i in ids], reference)
    same_order(protected, actual)
    result = {
        "source": runner.digest(Path(__file__)),
        "followup": runner.digest(directory / "followup.json"),
        "n": len(ids),
        "original_order_reproduced": sum(
            r["original_order_reproduced"] for r in recentered
        ),
        "changed_order": sum(r["changed_order"] for r in recentered),
        "changed_first": sum(
            a["first"] != b["first"] for a, b in zip(actual, recentered, strict=True)
        ),
        "right_gains_losses": {
            str(k): bench.changes(reference, recentered, k) for k in (1, 6, 18)
        },
        "cases": recentered,
    }
    for i, a, b, c in zip(ids, reference, actual, recentered, strict=True):
        if b["first"] != c["first"] or (a["rank"] == 1 and b["rank"] != 1):
            print(
                trials[i].case.key,
                a["first"],
                b["first"],
                c["first"],
                c["first_from_old_list"],
                c["old_center"],
                c["new_center"],
            )
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument("output", type=Path)
    args = p.parse_args()
    if args.output.exists():
        p.error("Use a new output file")
    result = diagnose(args.directory)
    bench.save(args.output, result)
    print({k: v for k, v in result.items() if k != "cases"})
