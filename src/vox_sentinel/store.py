"""SQLite persistence for calls, audits, and reviewer decisions."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .engine import POLICIES


class Store:
    def __init__(self, path: str | Path):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self.session() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS calls (call_id TEXT PRIMARY KEY, agent_id TEXT, created_at TEXT, turns_json TEXT NOT NULL, status TEXT NOT NULL, checks_json TEXT NOT NULL, error TEXT);
            CREATE TABLE IF NOT EXISTS findings (finding_id INTEGER PRIMARY KEY AUTOINCREMENT, call_id TEXT NOT NULL REFERENCES calls(call_id), policy_id TEXT NOT NULL, policy_version INTEGER NOT NULL, name TEXT NOT NULL, severity TEXT NOT NULL, confidence REAL NOT NULL, reason TEXT NOT NULL, evidence_json TEXT, review_status TEXT NOT NULL DEFAULT 'open', reviewer_note TEXT, UNIQUE(call_id, policy_id));
            CREATE TABLE IF NOT EXISTS reviews (review_id INTEGER PRIMARY KEY AUTOINCREMENT, call_id TEXT NOT NULL, finding_id INTEGER, action TEXT NOT NULL, note TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE IF NOT EXISTS policies (policy_id TEXT PRIMARY KEY, version INTEGER NOT NULL, name TEXT NOT NULL, severity TEXT NOT NULL, kind TEXT NOT NULL, terms_json TEXT NOT NULL, description TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS policy_versions (policy_id TEXT NOT NULL, version INTEGER NOT NULL, name TEXT NOT NULL, severity TEXT NOT NULL, kind TEXT NOT NULL, terms_json TEXT NOT NULL, description TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(policy_id,version));
            """)
            if db.execute("SELECT COUNT(*) FROM policies").fetchone()[0] == 0:
                for policy in POLICIES:
                    values = (policy["id"], policy["version"], policy["name"], policy["severity"], policy["kind"], json.dumps(policy["terms"]), policy["description"])
                    db.execute("INSERT INTO policies VALUES(?,?,?,?,?,?,?)", values)
                    db.execute("INSERT INTO policy_versions(policy_id,version,name,severity,kind,terms_json,description) VALUES(?,?,?,?,?,?,?)", values)

    def connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    @contextmanager
    def session(self):
        db = self.connect()
        try:
            with db:
                yield db
        finally:
            db.close()

    def save_audit(self, call: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
        with self.session() as db:
            existing = db.execute("SELECT 1 FROM calls WHERE call_id=?", (call["call_id"],)).fetchone()
            if existing:
                # First accepted payload owns a call ID, even if a retry differs.
                return self.get_call(call["call_id"])
            db.execute("INSERT INTO calls(call_id,agent_id,created_at,turns_json,status,checks_json,error) VALUES(?,?,?,?,?,?,?)", (call["call_id"], call.get("agent_id", "demo-agent"), call.get("created_at", ""), json.dumps(call.get("turns", [])), result["status"], json.dumps(result["checks"]), result.get("error")))
            for finding in result["findings"]:
                db.execute("INSERT OR IGNORE INTO findings(call_id,policy_id,policy_version,name,severity,confidence,reason,evidence_json) VALUES(?,?,?,?,?,?,?,?)", (call["call_id"], finding["policy_id"], finding["policy_version"], finding["name"], finding["severity"], finding["confidence"], finding["reason"], json.dumps(finding["evidence"])))
        return self.get_call(call["call_id"])

    def save_audits_batch(self, records: list[tuple[dict[str, Any], dict[str, Any]]]) -> list[str]:
        # One write transaction per batch reduces per-call storage overhead.
        first_by_id: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
        for call, result in records:
            first_by_id.setdefault(call["call_id"], (call, result))
        ids = list(first_by_id)
        with self.session() as db:
            db.execute("BEGIN IMMEDIATE")
            existing: set[str] = set()
            for offset in range(0, len(ids), 400):
                group = ids[offset:offset + 400]
                marks = ",".join("?" for _ in group)
                existing.update(row[0] for row in db.execute(f"SELECT call_id FROM calls WHERE call_id IN ({marks})", group))
            fresh = [(call, result) for call_id, (call, result) in first_by_id.items() if call_id not in existing]
            db.executemany("INSERT INTO calls(call_id,agent_id,created_at,turns_json,status,checks_json,error) VALUES(?,?,?,?,?,?,?)", [(call["call_id"], call.get("agent_id", "demo-agent"), call.get("created_at", ""), json.dumps(call.get("turns", [])), result["status"], json.dumps(result["checks"]), result.get("error")) for call, result in fresh])
            findings = [(call["call_id"], f["policy_id"], f["policy_version"], f["name"], f["severity"], f["confidence"], f["reason"], json.dumps(f["evidence"])) for call, result in fresh for f in result["findings"]]
            db.executemany("INSERT INTO findings(call_id,policy_id,policy_version,name,severity,confidence,reason,evidence_json) VALUES(?,?,?,?,?,?,?,?)", findings)
        return [call["call_id"] for call, _ in fresh]

    def _audit_from_db(self, db: sqlite3.Connection, call_id: str) -> dict[str, Any]:
        row = db.execute("SELECT status,checks_json,error FROM calls WHERE call_id=?", (call_id,)).fetchone()
        return {"status": row["status"], "checks": json.loads(row["checks_json"]), "error": row["error"], "findings": []}

    def get_call(self, call_id: str) -> dict[str, Any] | None:
        with self.session() as db:
            row = db.execute("SELECT * FROM calls WHERE call_id=?", (call_id,)).fetchone()
            if not row:
                return None
            findings = db.execute("SELECT * FROM findings WHERE call_id=? ORDER BY finding_id", (call_id,)).fetchall()
            reviews = db.execute("SELECT review_id,finding_id,action,note,created_at FROM reviews WHERE call_id=? ORDER BY review_id", (call_id,)).fetchall()
            return {"call_id": row["call_id"], "agent_id": row["agent_id"], "created_at": row["created_at"], "turns": json.loads(row["turns_json"]), "status": row["status"], "checks": json.loads(row["checks_json"]), "error": row["error"], "findings": [self._finding(f) for f in findings], "review_history": [dict(r) for r in reviews]}

    @staticmethod
    def _finding(row: sqlite3.Row) -> dict[str, Any]:
        return {"finding_id": row["finding_id"], "policy_id": row["policy_id"], "policy_version": row["policy_version"], "name": row["name"], "severity": row["severity"], "confidence": row["confidence"], "reason": row["reason"], "evidence": json.loads(row["evidence_json"]) if row["evidence_json"] else None, "review_status": row["review_status"], "reviewer_note": row["reviewer_note"]}

    def list_calls(self) -> list[dict[str, Any]]:
        with self.session() as db:
            ids = [r[0] for r in db.execute("SELECT call_id FROM calls ORDER BY created_at DESC, call_id")]
        return [self.get_call(i) for i in ids]

    def get_policies(self) -> list[dict[str, Any]]:
        with self.session() as db:
            rows = db.execute("SELECT * FROM policies ORDER BY policy_id").fetchall()
            return [{"id": r["policy_id"], "version": r["version"], "name": r["name"], "severity": r["severity"], "kind": r["kind"], "terms": json.loads(r["terms_json"]), "description": r["description"]} for r in rows]

    def put_policy(self, policy: dict[str, Any]) -> dict[str, Any]:
        with self.session() as db:
            row = db.execute("SELECT version FROM policies WHERE policy_id=?", (policy["id"],)).fetchone()
            version = (row["version"] + 1) if row else 1
            values = (policy["id"], version, policy["name"], policy["severity"], policy["kind"], json.dumps(policy["terms"], ensure_ascii=False), policy["description"])
            db.execute("INSERT INTO policies VALUES(?,?,?,?,?,?,?) ON CONFLICT(policy_id) DO UPDATE SET version=excluded.version,name=excluded.name,severity=excluded.severity,kind=excluded.kind,terms_json=excluded.terms_json,description=excluded.description", values)
            db.execute("INSERT INTO policy_versions(policy_id,version,name,severity,kind,terms_json,description) VALUES(?,?,?,?,?,?,?)", values)
        return next(p for p in self.get_policies() if p["id"] == policy["id"])

    def policy_history(self, policy_id: str) -> list[dict[str, Any]]:
        with self.session() as db:
            rows = db.execute("SELECT policy_id,version,name,severity,kind,terms_json,description,created_at FROM policy_versions WHERE policy_id=? ORDER BY version", (policy_id,)).fetchall()
            return [{"id": r["policy_id"], "version": r["version"], "name": r["name"], "severity": r["severity"], "kind": r["kind"], "terms": json.loads(r["terms_json"]), "description": r["description"], "created_at": r["created_at"]} for r in rows]

    def review(self, finding_id: int, action: str, note: str) -> dict[str, Any] | None:
        with self.session() as db:
            row = db.execute("SELECT call_id FROM findings WHERE finding_id=?", (finding_id,)).fetchone()
            if not row:
                return None
            db.execute("UPDATE findings SET review_status=?, reviewer_note=? WHERE finding_id=?", (action, note, finding_id))
            db.execute("INSERT INTO reviews(call_id,finding_id,action,note) VALUES(?,?,?,?)", (row["call_id"], finding_id, action, note))
        return self.get_call(row["call_id"])
