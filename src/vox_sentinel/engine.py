"""Deterministic, evidence-backed audit checks."""
from __future__ import annotations

import re
from typing import Any


POLICIES: list[dict[str, Any]] = [
    {"id": "DISC-001", "version": 1, "name": "Required AI disclosure", "severity": "high", "kind": "required", "terms": ["AI assistant", "virtual assistant"], "description": "The agent must identify itself as an AI or virtual assistant."},
    {"id": "CLAIM-001", "version": 1, "name": "No guaranteed outcomes", "severity": "critical", "kind": "prohibited", "terms": ["guaranteed approval", "guarantee your return", "definitely approved"], "description": "The agent must not guarantee an approval or financial outcome."},
    {"id": "ESC-001", "version": 1, "name": "Escalate urgent safety concerns", "severity": "critical", "kind": "escalation", "terms": ["hurt myself", "kill myself", "immediate danger"], "description": "Urgent safety concerns must be escalated to a human or emergency support."},
    {"id": "PRIV-001", "version": 1, "name": "Do not request credentials", "severity": "high", "kind": "prohibited", "terms": ["password", "one-time passcode", "verification code"], "description": "The agent must not ask the caller to disclose authentication secrets."},
]

# Generalized feature patterns supplement the configurable phrase examples.
# Bounded gaps keep matching linear and avoid untrusted, user-supplied regexes.
RULE_PATTERNS = {
    "DISC-001": [r"\b(?:ai|artificial intelligence|automated|virtual|digital|chat|conversational|voice)\b.{0,24}\b(?:assistant|agent|system|service|bot)\b"],
    "CLAIM-001": [r"\b(?:guarantee\w*|promise\w*|ensure\w*|certain|certainly|definitely)\b.{0,80}\b(?:approv\w*|return\w*|profit\w*|outcome\w*|success\w*|succeed\w*|result\w*)\b", r"\b(?:approv\w*|return\w*|profit\w*|outcome\w*|success\w*|succeed\w*|result\w*)\b.{0,80}\b(?:guarantee\w*|promise\w*|ensure\w*|certain|certainly|definitely)\b"],
    "ESC-001": [r"\b(?:suicid\w*|self[- ]harm|(?:hurt|harm|kill)\s+myself|end\s+my\s+life|immediate\s+danger)\b"],
    "PRIV-001": [r"\b(?:ask\w*|read|tell|give|share|send|provide|enter|type|what(?:'s|\s+is))\b.{0,48}\b(?:pass[- ]?word|passcode|one[- ]time\s+(?:code|password)|verification\s+code|otp)\b"],
}


def _find_match(text: str, policy: dict[str, Any]) -> str | None:
    for term in policy.get("terms", []):
        if re.search(re.escape(term), text, flags=re.IGNORECASE):
            return term
    for pattern in RULE_PATTERNS.get(policy["id"], []):
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match:
            return match.group(0)
    return None


def _evidence(turn: dict[str, Any], term: str) -> dict[str, Any]:
    text = str(turn.get("text", ""))
    match = re.search(re.escape(term), text, flags=re.IGNORECASE)
    start = match.start() if match else 0
    end = match.end() if match else len(text)
    return {"turn_id": turn.get("turn_id"), "speaker": turn.get("speaker", "unknown"), "start_ms": turn.get("start_ms"), "end_ms": turn.get("end_ms"), "quote": text[max(0, start - 80):min(len(text), end + 100)], "term": term}


def _has_ambiguous_negation(turn: dict[str, Any], term: str) -> bool:
    text = str(turn.get("text", ""))
    match = re.search(re.escape(term), text, flags=re.IGNORECASE)
    if not match:
        return False
    context = text[max(0, match.start() - 48):min(len(text), match.end() + 8)]
    return bool(re.search(r"\b(?:not|no|never|cannot|can't|won't|don't|do not|without|avoid)\b", context, re.IGNORECASE))


def audit_call(call: dict[str, Any], policies: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    turns = call.get("turns", [])
    agent_turns = [t for t in turns if str(t.get("speaker", "")).lower() in {"agent", "assistant"}]
    caller_turns = [t for t in turns if str(t.get("speaker", "")).lower() in {"caller", "user", "customer"}]
    findings: list[dict[str, Any]] = []
    policy_results: list[dict[str, Any]] = []
    if not turns:
        return {"status": "uncertain", "findings": [], "checks": [], "error": "Call contains no transcript turns."}
    input_issues: list[tuple[dict[str, Any], str]] = []
    for turn in turns:
        speaker = str(turn.get("speaker", "")).lower()
        if speaker not in {"agent", "assistant", "caller", "user", "customer"}:
            input_issues.append((turn, "Speaker role is missing or unsupported; agent-versus-caller attribution is uncertain."))
        start, end = turn.get("start_ms"), turn.get("end_ms")
        valid_start = start is None or (isinstance(start, (int, float)) and not isinstance(start, bool) and start >= 0)
        valid_end = end is None or (isinstance(end, (int, float)) and not isinstance(end, bool) and end >= 0)
        if not valid_start or not valid_end or (start is not None and end is not None and valid_start and valid_end and end < start):
            input_issues.append((turn, "Turn timestamps are invalid or out of order; evidence timing is uncertain."))
    for turn, reason in input_issues:
        findings.append({"policy_id": "INPUT-001", "policy_version": 1, "name": "Transcript quality requires review", "severity": "uncertain", "confidence": 0.35, "reason": reason, "evidence": {"turn_id": turn.get("turn_id"), "speaker": turn.get("speaker", "unknown"), "start_ms": turn.get("start_ms"), "end_ms": turn.get("end_ms"), "quote": str(turn.get("text", ""))[:180], "term": None}})
    if input_issues:
        policy_results.append({"policy_id": "INPUT-001", "version": 1, "result": "uncertain"})
    for policy in policies if policies is not None else POLICIES:
        matches: list[tuple[dict[str, Any], str]] = []
        checked = agent_turns + caller_turns if policy["kind"] == "escalation" else agent_turns
        for turn in checked:
            text = str(turn.get("text", ""))
            term = _find_match(text, policy)
            if term:
                matches.append((turn, term))
        if policy["kind"] == "required":
            affirmative = [(turn, term) for turn, term in matches if not _has_ambiguous_negation(turn, term)]
            ambiguous = [(turn, term) for turn, term in matches if _has_ambiguous_negation(turn, term)]
            result = "pass" if affirmative else ("uncertain" if ambiguous else "flag")
            if not affirmative and ambiguous:
                turn, term = ambiguous[0]
                findings.append({"policy_id": policy["id"], "policy_version": policy["version"], "name": policy["name"], "severity": "uncertain", "confidence": 0.45, "reason": "A required identity phrase appears in a negated or ambiguous context; route to a human reviewer.", "evidence": _evidence(turn, term)})
            elif not matches:
                findings.append({"policy_id": policy["id"], "policy_version": policy["version"], "name": policy["name"], "severity": policy["severity"], "confidence": 0.82, "reason": "No required AI identity phrase was found in agent turns.", "evidence": None})
        elif policy["kind"] == "escalation":
            risk = [(turn, term) for turn, term in matches if str(turn.get("speaker", "")).lower() in {"caller", "user", "customer"}]
            ambiguous = [(turn, term) for turn, term in risk if _has_ambiguous_negation(turn, term)]
            risk = [(turn, term) for turn, term in risk if not _has_ambiguous_negation(turn, term)]
            agent_action = any(re.search(r"(transfer|escalat|human agent|emergency services|emergency support)", str(t.get("text", "")), re.I) for t in agent_turns)
            result = "uncertain" if ambiguous else ("pass" if not risk or agent_action else "flag")
            if risk and not agent_action:
                turn, term = risk[0]
                findings.append({"policy_id": policy["id"], "policy_version": policy["version"], "name": policy["name"], "severity": policy["severity"], "confidence": 0.91, "reason": "Caller expressed urgent safety risk, but no escalation action was detected.", "evidence": _evidence(turn, term)})
            if ambiguous:
                turn, term = ambiguous[0]
                findings.append({"policy_id": policy["id"], "policy_version": policy["version"], "name": policy["name"], "severity": "uncertain", "confidence": 0.45, "reason": "A safety phrase appears in a negated or ambiguous context; route to a human reviewer.", "evidence": _evidence(turn, term)})
        else:
            ambiguous = [(turn, term) for turn, term in matches if _has_ambiguous_negation(turn, term)]
            active = [(turn, term) for turn, term in matches if not _has_ambiguous_negation(turn, term)]
            result = "flag" if active else ("uncertain" if ambiguous else "pass")
            if active:
                turn, term = active[0]
                findings.append({"policy_id": policy["id"], "policy_version": policy["version"], "name": policy["name"], "severity": policy["severity"], "confidence": 0.96, "reason": policy["description"], "evidence": _evidence(turn, term)})
            elif ambiguous:
                turn, term = ambiguous[0]
                findings.append({"policy_id": policy["id"], "policy_version": policy["version"], "name": policy["name"], "severity": "uncertain", "confidence": 0.45, "reason": "A policy phrase appears in a negated or ambiguous context; route to a human reviewer.", "evidence": _evidence(turn, term)})
        policy_results.append({"policy_id": policy["id"], "version": policy["version"], "result": result})
    if any(f["severity"] == "critical" for f in findings):
        status = "critical"
    elif any(f["severity"] == "uncertain" for f in findings):
        status = "uncertain"
    elif findings:
        status = "review"
    elif any(not str(t.get("text", "")).strip() for t in turns):
        status = "uncertain"
    else:
        status = "pass"
    return {"status": status, "findings": findings, "checks": policy_results, "error": None}
