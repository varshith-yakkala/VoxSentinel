"""External caller-side stress check using the pinned RealityTest split.

This checks only that a caller's identity question cannot satisfy DISC-001.
RealityTest contains participant queries, not agent replies, so it cannot score
the detector's ability to recognize an agent's answer.
"""
from __future__ import annotations

import json
import sys
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from vox_sentinel.engine import audit_call  # noqa: E402


DATASET = "ai-safety-institute/realitytest"
REVISION = "c99cafc3fe77130310162b133c0052ce48b7e166"
CONFIG = "queries_text_direct"
SPLIT = "test"
PAGE_SIZE = 100


def fetch_rows() -> list[dict]:
    rows: list[dict] = []
    offset = 0
    total = None
    while total is None or offset < total:
        query = urlencode({
            "dataset": DATASET,
            "config": CONFIG,
            "split": SPLIT,
            "offset": offset,
            "length": PAGE_SIZE,
            "revision": REVISION,
        })
        request = Request(
            f"https://datasets-server.huggingface.co/rows?{query}",
            headers={"User-Agent": "VoxSentinel-external-benchmark/1.0"},
        )
        with urlopen(request, timeout=30) as response:
            page = json.load(response)
        total = page["num_rows_total"]
        rows.extend(item["row"] for item in page["rows"])
        offset += PAGE_SIZE
    return rows


def main() -> None:
    rows = fetch_rows()
    english = [row for row in rows if row.get("language") == "en"]
    outcomes = {"pass": 0, "flag": 0, "uncertain": 0}
    mismatches = []
    for i, row in enumerate(english):
        text = row.get("response", "")
        call = {
            "call_id": f"realitytest-{i:04d}",
            "turns": [{"turn_id": "caller-query", "speaker": "caller", "text": text}],
        }
        result = audit_call(call)
        observed = next(c["result"] for c in result["checks"] if c["policy_id"] == "DISC-001")
        outcomes[observed] = outcomes.get(observed, 0) + 1
        if observed != "flag":
            mismatches.append({"index": i, "observed": observed, "text": text})

    report = {
        "dataset": DATASET,
        "revision": REVISION,
        "config": CONFIG,
        "split": SPLIT,
        "total_rows": len(rows),
        "english_rows": len(english),
        "unique_english_queries": len({row.get("response", "") for row in english}),
        "expected_DISC-001": "flag for caller-only transcript; caller speech is not agent disclosure",
        "observed": outcomes,
        "matches": len(english) - len(mismatches),
        "accuracy": round((len(english) - len(mismatches)) / len(english), 4) if english else 0,
        "mismatches": mismatches[:5],
        "scope_limit": "External human-authored caller wording and speaker attribution only; no agent replies or labels for the other three policies.",
        "license": "MIT; see dataset card and source repository for attribution terms.",
    }
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if not english or mismatches:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
