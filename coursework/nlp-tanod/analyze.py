"""Scores, confidence intervals and paired tests for the Tanod evaluation.

Reads results/predictions.json (from tanod_eval.test.ts) and writes
results/results.json and results/predictions.csv.

Run from the repository root:
    .venv/Scripts/python coursework/nlp-tanod/analyze.py
"""

import csv
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
RES = HERE / "results"
SEED = 42
N_BOOT = 10_000

CATEGORY_ORDER = [
    "clean",
    "paraphrase",
    "misspelled",
    "taglish",
    "slang",
    "ambiguous",
    "lookup",
    "follow_up",
    "out_of_scope",
    "compound",
]


def wilson(k: int, n: int, z: float = 1.96) -> list[float]:
    """Wilson score 95% interval for a proportion; suited to small n."""
    if n == 0:
        return [0.0, 0.0]
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [max(0.0, c - h), min(1.0, c + h)]


def mcnemar_exact(b: int, c: int) -> float:
    """Two-sided exact McNemar p-value from the discordant pair counts."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / 2**n
    return min(1.0, 2 * tail)


def paired(a: np.ndarray, b: np.ndarray, rng: np.random.Generator) -> dict:
    """a, b: 0/1 correctness per question. Difference a - b with a bootstrap CI."""
    n = len(a)
    idx = rng.integers(0, n, (N_BOOT, n))
    diffs = a[idx].mean(axis=1) - b[idx].mean(axis=1)
    only_a = int(((a == 1) & (b == 0)).sum())
    only_b = int(((a == 0) & (b == 1)).sum())
    return {
        "difference": float(a.mean() - b.mean()),
        "ci95": [float(np.percentile(diffs, 2.5)), float(np.percentile(diffs, 97.5))],
        "right_only_first": only_a,
        "right_only_second": only_b,
        "mcnemar_p": mcnemar_exact(only_a, only_b),
    }


def error_kind(expected: str, got: str) -> str:
    if expected == got:
        return "correct"
    if expected == "shrug":
        return "answered an out-of-scope question"
    if got == "shrug":
        return "said it did not understand"
    return "gave a different answer"


def main() -> None:
    data = json.loads((RES / "predictions.json").read_text(encoding="utf-8"))
    rows = data["rows"]
    rng = np.random.default_rng(SEED)
    n = len(rows)

    correct = {
        "tanod": np.array([r["tanod"] == r["expected"] for r in rows], dtype=int),
        "baseline": np.array([r["baseline"] == r["expected"] for r in rows], dtype=int),
    }
    variant_names = list(rows[0]["variants"])
    for v in variant_names:
        correct[f"tanod_{v}"] = np.array(
            [r["variants"][v] == r["expected"] for r in rows], dtype=int
        )
    assert (correct["tanod"] == correct["tanod_original"]).all()

    overall = {}
    for name, arr in correct.items():
        k = int(arr.sum())
        boot = arr[rng.integers(0, n, (N_BOOT, n))].mean(axis=1)
        overall[name] = {
            "correct": k,
            "n": n,
            "accuracy": k / n,
            "wilson95": wilson(k, n),
            "bootstrap95": [float(np.percentile(boot, 2.5)), float(np.percentile(boot, 97.5))],
        }

    by_cat = {}
    for cat in CATEGORY_ORDER:
        idx = [i for i, r in enumerate(rows) if r["category"] == cat]
        entry = {"n": len(idx)}
        for name in ["tanod", "baseline"] + [
            f"tanod_{v}" for v in variant_names if v != "original"
        ]:
            k = int(correct[name][idx].sum())
            entry[name] = {"correct": k, "accuracy": k / len(idx), "wilson95": wilson(k, len(idx))}
        by_cat[cat] = entry

    # Topic questions only: the baseline cannot produce lookups or follow-ups.
    topic_idx = [
        i
        for i, r in enumerate(rows)
        if not r["expected"].startswith(("lookup:", "more:", "both:", "ask_", "no_more"))
    ]
    topic_only = {}
    for name in ["tanod", "baseline"]:
        k = int(correct[name][topic_idx].sum())
        topic_only[name] = {
            "correct": k,
            "n": len(topic_idx),
            "accuracy": k / len(topic_idx),
            "wilson95": wilson(k, len(topic_idx)),
        }
    topic_only["paired"] = paired(correct["tanod"][topic_idx], correct["baseline"][topic_idx], rng)

    comparisons = {"tanod_vs_baseline": paired(correct["tanod"], correct["baseline"], rng)}
    for v in variant_names:
        if v != "original":
            comparisons[f"{v}_vs_original"] = paired(correct[f"tanod_{v}"], correct["tanod"], rng)

    # Development and ablation. A separate random generator, so the intervals
    # above do not change when these are added.
    rng2 = np.random.default_rng(SEED + 1)
    v1 = np.array([r["tanod_v1"] == r["expected"] for r in rows], dtype=int)
    k = int(v1.sum())
    development = {
        "v1_topics": len(data["topics_v1"]),
        "v1": {"correct": k, "n": n, "accuracy": k / n, "wilson95": wilson(k, n)},
        "current_vs_v1": paired(correct["tanod"], v1, rng2),
        "by_category": {
            c: {
                "n": by_cat[c]["n"],
                "v1": int(v1[[i for i, r in enumerate(rows) if r["category"] == c]].sum()),
                "current": by_cat[c]["tanod"]["correct"],
            }
            for c in CATEGORY_ORDER
        },
    }

    # Ablation of the topic scorer, on the questions a topic scorer can answer.
    steps = list(rows[0]["ablation"])
    abl = {s: np.array([r["ablation"][s] == r["expected"] for r in rows], dtype=int) for s in steps}
    ti = np.array(topic_idx)
    ablation = {"n": len(topic_idx), "steps": {}, "step_changes": {}}
    for s in steps:
        k = int(abl[s][ti].sum())
        ablation["steps"][s] = {
            "correct": k,
            "accuracy": k / len(ti),
            "wilson95": wilson(k, len(ti)),
        }
    k = int(correct["tanod"][ti].sum())
    ablation["steps"]["deployed_tanod"] = {
        "correct": k,
        "accuracy": k / len(ti),
        "wilson95": wilson(k, len(ti)),
    }
    chain = [abl[s] for s in steps] + [correct["tanod"]]
    names = steps + ["deployed_tanod"]
    for a, b, name in zip(chain[1:], chain[:-1], names[1:], strict=True):
        ablation["step_changes"][name] = paired(a[ti], b[ti], rng2)
    topic_ids = set(data["topics"]) | {"shrug"}
    scored = [r for r in rows if r["tanod"] in topic_ids]
    ablation["fidelity"] = {
        "questions_answered_by_a_topic_or_decline": len(scored),
        "full_scorer_agrees": sum(r["ablation"]["plus_misspellings"] == r["tanod"] for r in scored),
        "disagreements": [
            {
                "id": r["id"],
                "question": r["question"],
                "tanod": r["tanod"],
                "scorer": r["ablation"]["plus_misspellings"],
            }
            for r in scored
            if r["ablation"]["plus_misspellings"] != r["tanod"]
        ],
    }

    # Stronger baseline that ignores stop words. Its own random generator, so
    # every interval above stays the same.
    rng3 = np.random.default_rng(SEED + 2)
    bc = np.array([r["baseline_content"] == r["expected"] for r in rows], dtype=int)
    k_all, k_topic = int(bc.sum()), int(bc[topic_idx].sum())
    baseline_content = {
        "overall": {"correct": k_all, "n": n, "accuracy": k_all / n, "wilson95": wilson(k_all, n)},
        "topic_only": {
            "correct": k_topic,
            "n": len(topic_idx),
            "accuracy": k_topic / len(topic_idx),
            "wilson95": wilson(k_topic, len(topic_idx)),
        },
        "tanod_vs_content_baseline": paired(correct["tanod"], bc, rng3),
        "tanod_vs_content_baseline_topic_only": paired(
            correct["tanod"][topic_idx], bc[topic_idx], rng3
        ),
        "declined": int(sum(r["baseline_content"] == "shrug" for r in rows)),
        "declined_correctly": int(
            sum(r["baseline_content"] == "shrug" and r["expected"] == "shrug" for r in rows)
        ),
    }

    # Errors where the expected topic tied for the top score and lost on list order.
    tie_errors = [
        {
            "id": r["id"],
            "question": r["question"],
            "expected": r["expected"],
            "tanod": r["tanod"],
            "tied": r["tied_topics"],
        }
        for r in rows
        if r["tanod"] != r["expected"]
        and len(r["tied_topics"]) > 1
        and r["expected"] in r["tied_topics"]
        and r["tanod"] in r["tied_topics"]
    ]

    # Out-of-scope handling: treat "shrug" as the positive class.
    shrug_expected = np.array([r["expected"] == "shrug" for r in rows])
    shrug_given = np.array([r["tanod"] == "shrug" for r in rows])
    tp = int((shrug_expected & shrug_given).sum())
    shrug = {
        "expected": int(shrug_expected.sum()),
        "given": int(shrug_given.sum()),
        "both": tp,
        "precision": tp / shrug_given.sum() if shrug_given.sum() else None,
        "recall": tp / shrug_expected.sum() if shrug_expected.sum() else None,
    }

    errors = Counter(error_kind(r["expected"], r["tanod"]) for r in rows)
    base_errors = Counter(error_kind(r["expected"], r["baseline"]) for r in rows)

    # Which variant changes which answers (for the discussion).
    changes = defaultdict(list)
    for r in rows:
        for v in variant_names:
            if v == "original":
                continue
            before, after = r["tanod"] == r["expected"], r["variants"][v] == r["expected"]
            if before != after:
                changes[v].append(
                    {
                        "id": r["id"],
                        "question": r["question"],
                        "expected": r["expected"],
                        "original": r["tanod"],
                        "variant": r["variants"][v],
                        "now": "fixed" if after else "broken",
                    }
                )

    variants_text = json.loads((RES / "variants.json").read_text(encoding="utf-8"))
    results = {
        "n_questions": n,
        "n_topics": len(data["topics"]),
        "categories": {c: by_cat[c]["n"] for c in CATEGORY_ORDER},
        "overall": overall,
        "by_category": by_cat,
        "topic_questions_only": topic_only,
        "comparisons": comparisons,
        "development": development,
        "ablation": ablation,
        "tie_errors": tie_errors,
        "baseline_content": baseline_content,
        "out_of_scope": shrug,
        "error_kinds_tanod": dict(errors),
        "error_kinds_baseline": dict(base_errors),
        "variant_changes": changes,
        "errors": [
            {k: r[k] for k in ("id", "category", "question", "expected", "tanod", "baseline")}
            for r in rows
            if r["tanod"] != r["expected"]
        ],
        "n_bootstrap": N_BOOT,
        "seed": SEED,
    }
    (RES / "results.json").write_text(
        json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    with open(RES / "predictions.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "id",
                "category",
                "question",
                "expected",
                "tanod",
                "tanod_correct",
                "baseline",
                "baseline_correct",
                *[f"tanod_{v}" for v in variant_names if v != "original"],
            ]
        )
        for r in rows:
            w.writerow(
                [
                    r["id"],
                    r["category"],
                    r["question"],
                    r["expected"],
                    r["tanod"],
                    int(r["tanod"] == r["expected"]),
                    r["baseline"],
                    int(r["baseline"] == r["expected"]),
                    *[r["variants"][v] for v in variant_names if v != "original"],
                ]
            )
    del variants_text

    o = overall
    print(
        f"Tanod {o['tanod']['correct']}/{n} = {o['tanod']['accuracy']:.3f} {o['tanod']['wilson95']}"
    )
    print(f"Baseline {o['baseline']['correct']}/{n} = {o['baseline']['accuracy']:.3f}")
    for k, v in comparisons.items():
        print(k, {kk: (round(vv, 3) if isinstance(vv, float) else vv) for kk, vv in v.items()})
    print("topic-only", topic_only)
    print("shrug", shrug, "errors", dict(errors))


if __name__ == "__main__":
    main()
