"""Evaluate rule-level outcomes on varied, hand-labeled holdout examples."""
import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from vox_sentinel.engine import audit_call


def main():
    corpus = json.loads((Path(__file__).with_name("heldout_cases.json")).read_text(encoding="utf-8"))
    by_policy = defaultdict(lambda: {"n": 0, "correct": 0, "expected": defaultdict(int), "predicted": defaultdict(int)})
    mistakes = []
    for case in corpus:
        result = audit_call(case)
        actual = next(check["result"] for check in result["checks"] if check["policy_id"] == case["policy_id"])
        stats = by_policy[case["policy_id"]]
        stats["n"] += 1
        stats["expected"][case["expected"]] += 1
        stats["predicted"][actual] += 1
        stats["correct"] += actual == case["expected"]
        if actual != case["expected"]:
            mistakes.append({"call_id": case["call_id"], "policy_id": case["policy_id"], "expected": case["expected"], "actual": actual})
    summary = {policy: {"cases": value["n"], "exact_outcome_accuracy": round(value["correct"] / value["n"], 4), "expected_counts": dict(value["expected"]), "predicted_counts": dict(value["predicted"])} for policy, value in sorted(by_policy.items())}
    overall_n = sum(x["n"] for x in by_policy.values())
    overall_correct = sum(x["correct"] for x in by_policy.values())
    print(json.dumps({"cases": len(corpus), "overall_exact_outcome_accuracy": round(overall_correct / overall_n, 4), "by_policy": summary, "misclassifications": mistakes, "label_scope": "hand-labeled synthetic holdout examples; not representative production data"}, indent=2))
    if mistakes:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
