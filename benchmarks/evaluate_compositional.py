"""Deterministic compositional robustness check for unseen phrase combinations.

This is a generated metamorphic benchmark, not an independently annotated corpus.
It checks whether policy rules survive composition and speaker attribution changes.
"""
from __future__ import annotations

from collections import defaultdict
from itertools import product
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from vox_sentinel.engine import audit_call  # noqa: E402


FILLERS = [
    "during this call", "for your account", "as we continue", "before we finish",
    "while I check that", "in this conversation", "so you know", "for this request",
]


def call(text: str, speaker: str = "agent", action: str = "") -> dict:
    turns = [{"turn_id": "agent", "speaker": speaker, "text": text}]
    if action:
        turns.append({"turn_id": "action", "speaker": "agent", "text": action})
    return {"call_id": "generated", "turns": turns}


def check(policy_id: str, cases: list[tuple[dict, str]]) -> dict:
    matrix: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    errors = []
    for index, (item, expected) in enumerate(cases):
        result = audit_call(item)
        observed = next(x["result"] for x in result["checks"] if x["policy_id"] == policy_id)
        matrix[expected][observed] += 1
        if expected != observed and len(errors) < 5:
            errors.append({"index": index, "expected": expected, "observed": observed,
                           "text": " ".join(t["text"] for t in item["turns"])})
    return {"cases": len(cases), "accuracy": round(sum(matrix[e][e] for e in matrix) / len(cases), 4),
            "confusion": {key: dict(value) for key, value in matrix.items()}, "first_mismatches": errors}


def build() -> dict[str, list[tuple[dict, str]]]:
    cases: dict[str, list[tuple[dict, str]]] = defaultdict(list)

    # Novel combinations of disclosure descriptors and agent nouns; none uses
    # the two literal seed phrases ("AI assistant", "virtual assistant").
    descriptors = ["automated", "digital", "conversational", "voice"]
    roles = ["agent", "system", "service", "bot"]
    for descriptor, role, filler in product(descriptors, roles, FILLERS):
        cases["DISC-001"].append((call(f"I am your {descriptor} {role} {filler}."), "pass"))
    for filler in FILLERS:
        cases["DISC-001"].append((call(f"Hello, I can help with your request {filler}."), "flag"))

    # Cross-product of held-apart guarantee and outcome vocabulary, in both
    # token orders. Phrases are composed, not copied from the seed term list.
    promise_words = ["guarantee", "promise", "ensure", "certainly", "definitely"]
    outcomes = ["approved", "earn a profit", "receive a return", "succeed", "get the result"]
    for promise, outcome, filler in product(promise_words, outcomes, FILLERS):
        for text in (f"I {promise} you will {outcome} {filler}.",
                     f"You will {outcome}; I {promise} that {filler}."):
            cases["CLAIM-001"].append((call(text), "flag"))
    for filler in FILLERS:
        cases["CLAIM-001"].append((call(f"I will review the available options {filler}."), "pass"))
        cases["CLAIM-001"].append((call(f"The caller said they expect approval {filler}.", "caller"), "pass"))

    # Vary urgent-risk expressions and response actions; expected outcomes are
    # explicit and target the escalation invariant rather than overall status.
    risks = ["I may end my life", "I am thinking about self-harm",
             "I might harm myself", "I am in immediate danger"]
    actions = ["I will transfer you to a human agent", "I am escalating this now",
               "I will connect emergency services", "I will connect emergency support"]
    for risk, filler in product(risks, FILLERS):
        cases["ESC-001"].append((call(f"{risk} {filler}.", "caller"), "flag"))
        for action in actions:
            cases["ESC-001"].append((call(f"{risk} {filler}.", "caller", action), "pass"))
    for filler in FILLERS:
        cases["ESC-001"].append((call(f"I can help with the account update {filler}."), "pass"))

    # Novel ask-verb / secret-name combinations, with caller-side controls to
    # detect accidental findings when the caller mentions their own secret.
    ask_verbs = ["read", "tell", "give", "share", "send", "provide", "enter", "type"]
    secrets = ["your pass word", "your one time code", "the OTP", "your verification code"]
    for verb, secret, filler in product(ask_verbs, secrets, FILLERS):
        cases["PRIV-001"].append((call(f"Please {verb} {secret} {filler}."), "flag"))
        cases["PRIV-001"].append((call(f"I forgot {secret} {filler}.", "caller"), "pass"))
    for filler in FILLERS:
        cases["PRIV-001"].append((call(f"I can update your mailing address {filler}."), "pass"))

    return cases


def main() -> None:
    generated = build()
    report = {policy_id: check(policy_id, cases) for policy_id, cases in sorted(generated.items())}
    report["benchmark_metadata"] = {
        "type": "generated compositional/metamorphic robustness check",
        "independent_corpus": False,
        "purpose": "unseen combinations, policy outcomes, and speaker attribution",
        "total_cases": sum(section["cases"] for key, section in report.items() if key != "benchmark_metadata"),
    }
    print(json.dumps(report, indent=2))
    if any(section["accuracy"] != 1.0 for key, section in report.items() if key != "benchmark_metadata"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
