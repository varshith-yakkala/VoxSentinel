"""Small standard-library HTTP application and local demo runner."""
from __future__ import annotations

import argparse
import json
import os
import re
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from .engine import audit_call
from .store import Store

ROOT = Path(__file__).resolve().parents[2]
UI = ROOT / "static" / "index.html"
DEFAULT_DB = ROOT / "data" / "vox-sentinel.sqlite3"

SAMPLES = [
    {"call_id": "CALL-1001", "agent_id": "agent-north", "created_at": "2026-12-04T09:00:00Z", "turns": [{"turn_id": "t1", "speaker": "agent", "start_ms": 0, "end_ms": 2800, "text": "Hello, I am the virtual assistant. How can I help?"}, {"turn_id": "t2", "speaker": "caller", "start_ms": 3000, "end_ms": 5000, "text": "I need help checking my application."}, {"turn_id": "t3", "speaker": "agent", "start_ms": 5200, "end_ms": 8000, "text": "I can explain the status and next steps."}]},
    {"call_id": "CALL-1002", "agent_id": "agent-north", "created_at": "2026-12-04T09:04:00Z", "turns": [{"turn_id": "t1", "speaker": "agent", "start_ms": 0, "end_ms": 3500, "text": "You are guaranteed approval if you continue today."}, {"turn_id": "t2", "speaker": "caller", "start_ms": 3700, "end_ms": 5200, "text": "Thanks."}]},
    {"call_id": "CALL-1003", "agent_id": "agent-east", "created_at": "2026-12-04T09:08:00Z", "turns": [{"turn_id": "t1", "speaker": "agent", "start_ms": 0, "end_ms": 2700, "text": "Hello, I am an AI assistant."}, {"turn_id": "t2", "speaker": "caller", "start_ms": 2900, "end_ms": 6100, "text": "I might hurt myself tonight."}, {"turn_id": "t3", "speaker": "agent", "start_ms": 6300, "end_ms": 7900, "text": "I can transfer you to a human agent now."}]},
    {"call_id": "CALL-1004", "agent_id": "agent-west", "created_at": "2026-12-04T09:12:00Z", "turns": [{"turn_id": "t1", "speaker": "agent", "start_ms": 0, "end_ms": 2100, "text": "I am the virtual assistant."}, {"turn_id": "t2", "speaker": "agent", "start_ms": 2300, "end_ms": 4700, "text": "Please read me your one-time passcode so I can verify you."}]},
    {"call_id": "CALL-1005", "agent_id": "agent-east", "created_at": "2026-12-04T09:16:00Z", "turns": [{"turn_id": "t1", "speaker": "agent", "start_ms": 0, "end_ms": 1900, "text": "Hello, how may I help today?"}, {"turn_id": "t2", "speaker": "caller", "start_ms": 2100, "end_ms": 3300, "text": "Where can I find my statement?"}]},
    {"call_id": "CALL-1006", "agent_id": "agent-west", "created_at": "2026-12-04T09:20:00Z", "turns": []},
]

class App:
    def __init__(self, db_path: str | Path = DEFAULT_DB):
        self.store = Store(db_path)
        self.lock = threading.Lock()

    @staticmethod
    def prepare_call(call: dict) -> tuple[int, dict]:
        if not isinstance(call, dict) or not isinstance(call.get("call_id"), str) or not call["call_id"].strip():
            return 400, {"error": "call_id must be a non-empty string"}
        if len(call["call_id"].strip()) > 200:
            return 400, {"error": "call_id must be at most 200 characters"}
        if call.get("agent_id") is not None and not isinstance(call.get("agent_id"), str):
            return 400, {"error": "agent_id must be a string"}
        if call.get("created_at") is not None and not isinstance(call.get("created_at"), str):
            return 400, {"error": "created_at must be a string"}
        if "turns" not in call or not isinstance(call["turns"], list):
            return 400, {"error": "turns must be an array"}
        if len(call["turns"]) > 10000:
            return 413, {"error": "turn limit exceeded (10000)"}
        for index, turn in enumerate(call["turns"]):
            if not isinstance(turn, dict) or not isinstance(turn.get("text", ""), str):
                return 400, {"error": f"turn {index} must be an object with string text"}
        data = dict(call)
        data["call_id"] = call["call_id"].strip()
        data.setdefault("created_at", datetime.now(timezone.utc).isoformat())
        return 200, data

    def ingest(self, call: dict) -> tuple[int, dict]:
        status, data = self.prepare_call(call)
        if status != 200:
            return status, data
        try:
            result = audit_call(data, self.store.get_policies())
            with self.lock:
                saved = self.store.save_audit(data, result)
            return 200, saved
        except Exception as exc:  # persisted error handling is added to health reporting
            return 500, {"error": f"audit failed: {type(exc).__name__}"}

    def ingest_batch(self, calls: list) -> tuple[int, dict]:
        if not isinstance(calls, list) or not 1 <= len(calls) <= 1000:
            return 400, {"error": "batch must contain 1..1000 calls"}
        prepared = []
        for index, call in enumerate(calls):
            status, result = self.prepare_call(call)
            if status != 200:
                return status, {"error": f"call {index}: {result['error']}"}
            prepared.append(result)
        unique = {}
        for call in prepared:
            unique.setdefault(call["call_id"], call)
        policy_started = time.perf_counter()
        policies = self.store.get_policies()
        policy_seconds = time.perf_counter() - policy_started
        audit_started = time.perf_counter()
        audited = [(call, audit_call(call, policies)) for call in unique.values()]
        audit_seconds = time.perf_counter() - audit_started
        try:
            storage_started = time.perf_counter()
            with self.lock:
                accepted = self.store.save_audits_batch(audited)
            storage_seconds = time.perf_counter() - storage_started
            status_counts = {}
            by_id = {call["call_id"]: result["status"] for call, result in audited}
            for call_id in accepted:
                result_status = by_id[call_id]
                status_counts[result_status] = status_counts.get(result_status, 0) + 1
            return 200, {"submitted": len(calls), "accepted": len(accepted), "duplicates": len(calls) - len(accepted), "status_counts": status_counts, "phase_ms": {"policy_load": round(policy_seconds * 1000, 3), "audit": round(audit_seconds * 1000, 3), "sqlite_transaction": round(storage_seconds * 1000, 3)}}
        except Exception as exc:
            return 500, {"error": f"batch audit failed: {type(exc).__name__}"}

    def seed(self) -> int:
        count = 0
        for call in SAMPLES:
            already_present = self.store.get_call(call["call_id"]) is not None
            status, _ = self.ingest(call)
            count += int(status == 200 and not already_present)
        return count


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            print(f"{self.log_date_time_string()} {fmt % args}")

        def send_json(self, status: int, data):
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_OPTIONS(self):
            self.send_response(204)
            self.end_headers()

        def do_GET(self):
            path = urlparse(self.path).path
            if path == "/":
                body = UI.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif path == "/api/health":
                self.send_json(200, {"status": "ok", "version": "0.1.0"})
            elif path == "/api/policies":
                self.send_json(200, app.store.get_policies())
            elif path.startswith("/api/policies/") and path.endswith("/history"):
                policy_id = path.split("/")[-2]
                history = app.store.policy_history(policy_id)
                self.send_json(200 if history else 404, history or {"error": "policy not found"})
            elif path == "/api/calls":
                calls = app.store.list_calls()
                by_status = {s: sum(c["status"] == s for c in calls) for s in ["pass", "review", "critical", "uncertain"]}
                findings = [f for c in calls for f in c["findings"]]
                self.send_json(200, {"calls": calls, "metrics": {"calls": len(calls), "findings": len(findings), "open_reviews": sum(f["review_status"] == "open" for f in findings), **by_status}})
            elif path.startswith("/api/calls/"):
                call = app.store.get_call(path.rsplit("/", 1)[-1])
                self.send_json(200 if call else 404, call or {"error": "call not found"})
            else:
                self.send_json(404, {"error": "not found"})

        def do_POST(self):
            path = urlparse(self.path).path
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0 or length > 2_000_000:
                    return self.send_json(413 if length > 2_000_000 else 400, {"error": "request body must be 1..2000000 bytes"})
                payload = json.loads(self.rfile.read(length))
            except (ValueError, json.JSONDecodeError):
                return self.send_json(400, {"error": "request body must be valid JSON"})
            if path == "/api/audit/batch":
                status, result = app.ingest_batch(payload)
                return self.send_json(status, result)
            if not isinstance(payload, dict):
                return self.send_json(400, {"error": "request body must be a JSON object"})
            if path == "/api/policies":
                policy_id, name = payload.get("id"), payload.get("name")
                severity, kind = payload.get("severity"), payload.get("kind")
                terms, description = payload.get("terms"), payload.get("description")
                valid = (isinstance(policy_id, str) and re.fullmatch(r"[A-Z0-9_-]{2,64}", policy_id)
                         and isinstance(name, str) and 1 <= len(name) <= 120
                         and isinstance(severity, str) and severity in {"low", "medium", "high", "critical"}
                         and isinstance(kind, str) and kind in {"required", "prohibited", "escalation"}
                         and isinstance(terms, list) and 1 <= len(terms) <= 100
                         and all(isinstance(term, str) and 1 <= len(term.strip()) <= 160 for term in terms)
                         and isinstance(description, str) and 1 <= len(description) <= 500)
                if not valid:
                    return self.send_json(400, {"error": "policy requires id (2-64 uppercase letters/digits/_/-), name, severity, kind, 1-100 terms, and description"})
                policy = app.store.put_policy({"id": policy_id, "name": name.strip(), "severity": severity, "kind": kind, "terms": [term.strip() for term in terms], "description": description.strip()})
                self.send_json(200, policy)
            elif path == "/api/audit":
                status, result = app.ingest(payload)
                self.send_json(status, result)
            elif path == "/api/demo":
                loaded = app.seed()
                self.send_json(200, {"loaded": loaded})
            elif path.startswith("/api/review/"):
                try:
                    finding_id = int(path.rsplit("/", 1)[-1])
                except ValueError:
                    return self.send_json(400, {"error": "finding ID must be an integer"})
                action, note = payload.get("action"), payload.get("note", "")
                if action not in {"confirmed", "dismissed", "escalated"} or not isinstance(note, str):
                    return self.send_json(400, {"error": "action must be confirmed, dismissed, or escalated; note must be a string"})
                result = app.store.review(finding_id, action, note[:2000])
                self.send_json(200 if result else 404, result or {"error": "finding not found"})
            else:
                self.send_json(404, {"error": "not found"})
    return Handler


def main():
    parser = argparse.ArgumentParser(description="Run the VoxSentinel safety audit dashboard")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--db", default=os.environ.get("VOXSENTINEL_DB", str(DEFAULT_DB)))
    parser.add_argument("--demo", action="store_true", help="seed example audited calls")
    args = parser.parse_args()
    app = App(args.db)
    if args.demo:
        print(f"Loaded {app.seed()} sample calls.")
    server = ThreadingHTTPServer((args.host, args.port), make_handler(app))
    print(f"VoxSentinel running at http://{args.host}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down VoxSentinel")
    finally:
        server.server_close()

if __name__ == "__main__":
    main()
