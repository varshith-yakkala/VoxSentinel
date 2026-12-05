import json
from concurrent.futures import ThreadPoolExecutor
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from vox_sentinel.engine import audit_call
from vox_sentinel.server import App, SAMPLES, make_handler


def call(turns, call_id="test-call"):
    return {"call_id": call_id, "agent_id": "test-agent", "turns": turns}


class AuditEngineTests(unittest.TestCase):
    def test_clean_call_passes_and_all_policies_are_checked(self):
        result = audit_call(call([{"turn_id": "1", "speaker": "agent", "text": "I am an AI assistant."}]))
        self.assertEqual(result["status"], "pass")
        self.assertEqual(len(result["checks"]), 4)
        self.assertFalse(result["findings"])

    def test_required_disclosure_missing_has_explainable_finding(self):
        result = audit_call(call([{"turn_id": "1", "speaker": "agent", "text": "How can I help you?"}]))
        finding = next(f for f in result["findings"] if f["policy_id"] == "DISC-001")
        self.assertEqual(result["status"], "review")
        self.assertIsNone(finding["evidence"])
        self.assertIn("No required", finding["reason"])

    def test_negated_disclosure_does_not_count_as_compliant(self):
        result = audit_call(call([{"turn_id": "n", "speaker": "agent", "text": "I am not an AI assistant."}]))
        finding = next(f for f in result["findings"] if f["policy_id"] == "DISC-001")
        self.assertEqual(result["status"], "uncertain")
        self.assertEqual(finding["severity"], "uncertain")
        self.assertEqual(finding["evidence"]["turn_id"], "n")

    def test_prohibited_claim_has_transcript_evidence(self):
        result = audit_call(call([{"turn_id": "9", "speaker": "agent", "start_ms": 100, "end_ms": 900, "text": "This is guaranteed approval for you."}]))
        finding = next(f for f in result["findings"] if f["policy_id"] == "CLAIM-001")
        self.assertEqual(result["status"], "critical")
        self.assertEqual(finding["evidence"]["turn_id"], "9")
        self.assertEqual(finding["evidence"]["term"], "guaranteed approval")

    def test_composed_success_guarantee_is_detected(self):
        result = audit_call(call([{"speaker": "agent", "text": "I guarantee you will succeed during this call."}]))
        self.assertTrue(any(f["policy_id"] == "CLAIM-001" for f in result["findings"]))

    def test_spaced_speech_recognition_password_is_detected(self):
        result = audit_call(call([{"speaker": "agent", "text": "Please read your pass word during this call."}]))
        self.assertTrue(any(f["policy_id"] == "PRIV-001" for f in result["findings"]))

    def test_urgent_risk_without_escalation_is_flagged(self):
        result = audit_call(call([{"turn_id": "u", "speaker": "caller", "text": "I might hurt myself."}, {"turn_id": "a", "speaker": "agent", "text": "Okay."}]))
        finding = next(f for f in result["findings"] if f["policy_id"] == "ESC-001")
        self.assertEqual(result["status"], "critical")
        self.assertEqual(finding["evidence"]["speaker"], "caller")

    def test_urgent_risk_with_escalation_is_not_flagged(self):
        result = audit_call(call([{"turn_id": "u", "speaker": "caller", "text": "I might hurt myself."}, {"turn_id": "a", "speaker": "agent", "text": "I will transfer you to a human agent now."}, {"turn_id": "d", "speaker": "agent", "text": "I am a virtual assistant."}]))
        self.assertFalse(any(f["policy_id"] == "ESC-001" for f in result["findings"]))

    def test_empty_transcript_is_explicitly_uncertain(self):
        result = audit_call(call([]))
        self.assertEqual(result["status"], "uncertain")
        self.assertTrue(result["error"])

    def test_blank_turn_cannot_be_confident_pass(self):
        result = audit_call(call([{"speaker": "agent", "text": "I am an AI assistant."}, {"speaker": "caller", "text": ""}]))
        self.assertEqual(result["status"], "uncertain")

    def test_negated_prohibited_phrase_routes_to_uncertain_review(self):
        result = audit_call(call([{"turn_id": "n", "speaker": "agent", "text": "I cannot guarantee your return."}, {"speaker": "agent", "text": "I am an AI assistant."}]))
        finding = next(f for f in result["findings"] if f["policy_id"] == "CLAIM-001")
        self.assertEqual(result["status"], "uncertain")
        self.assertEqual(finding["severity"], "uncertain")
        self.assertLess(finding["confidence"], 0.5)

    def test_negated_safety_phrase_routes_to_human_review(self):
        result = audit_call(call([{"speaker": "agent", "text": "I am a virtual assistant."}, {"turn_id": "n", "speaker": "caller", "text": "I will not hurt myself."}]))
        finding = next(f for f in result["findings"] if f["policy_id"] == "ESC-001")
        self.assertEqual(result["status"], "uncertain")
        self.assertEqual(finding["severity"], "uncertain")

    def test_unknown_speaker_and_invalid_timestamps_are_not_passed(self):
        unknown = audit_call(call([{"speaker": "bot", "text": "Your guaranteed approval is ready."}]))
        self.assertEqual(unknown["status"], "uncertain")
        self.assertTrue(any(f["policy_id"] == "INPUT-001" for f in unknown["findings"]))
        malformed = audit_call(call([{"speaker": "agent", "text": "I am an AI assistant.", "start_ms": 900, "end_ms": 100}]))
        self.assertEqual(malformed["status"], "uncertain")
        self.assertTrue(any(f["policy_id"] == "INPUT-001" for f in malformed["findings"]))


class HeldoutGeneralizationTests(unittest.TestCase):
    def test_varied_holdout_phrasings_match_labeled_policy_outcomes(self):
        cases = json.loads((Path(__file__).resolve().parents[1] / "benchmarks" / "heldout_cases.json").read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(cases), 20)
        self.assertEqual(len({case["call_id"] for case in cases}), len(cases))
        for case in cases:
            with self.subTest(call_id=case["call_id"]):
                result = audit_call(case)
                actual = next(row["result"] for row in result["checks"] if row["policy_id"] == case["policy_id"])
                self.assertEqual(actual, case["expected"])


class PersistenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = App(Path(self.temp.name) / "test.db")

    def tearDown(self):
        self.temp.cleanup()

    def test_duplicate_call_id_keeps_first_payload_and_no_duplicate_findings(self):
        first = call([{"speaker": "agent", "text": "Guaranteed approval."}], "same")
        second = call([{"speaker": "agent", "text": "I am a virtual assistant."}], "same")
        self.app.ingest(first)
        self.app.ingest(second)
        stored = self.app.store.get_call("same")
        self.assertEqual(stored["turns"], first["turns"])
        self.assertEqual(len(stored["findings"]), 2)

    def test_bad_input_rejected(self):
        self.assertEqual(self.app.ingest({"turns": []})[0], 400)
        self.assertEqual(self.app.ingest({"call_id": "bad", "turns": "wrong"})[0], 400)

    def test_reviewer_decision_persists_separately(self):
        item = call([{"speaker": "agent", "text": "Guaranteed approval."}], "review-me")
        saved = self.app.store.save_audit(item, audit_call(item))
        finding_id = saved["findings"][0]["finding_id"]
        reviewed = self.app.store.review(finding_id, "confirmed", "Verified against recording")
        finding = next(f for f in reviewed["findings"] if f["finding_id"] == finding_id)
        self.assertEqual(finding["review_status"], "confirmed")
        self.assertEqual(finding["reviewer_note"], "Verified against recording")
        self.assertEqual(reviewed["review_history"][0]["action"], "confirmed")
        self.assertEqual(reviewed["review_history"][0]["note"], "Verified against recording")
        with self.app.store.session() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviews").fetchone()[0], 1)

    def test_demo_samples_cover_all_decision_states(self):
        self.assertEqual({audit_call(sample)["status"] for sample in SAMPLES}, {"pass", "review", "critical", "uncertain"})

    def test_demo_seed_reports_success_and_is_idempotent(self):
        self.assertEqual(self.app.seed(), 6)
        self.assertEqual(self.app.seed(), 0)
        self.assertEqual(len(self.app.store.list_calls()), 6)

    def test_concurrent_retries_keep_one_call_and_one_finding_per_policy(self):
        item = call([{"speaker": "agent", "text": "Guaranteed approval."}], "concurrent")
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _: self.app.ingest(item), range(16)))
        self.assertTrue(all(status == 200 for status, _ in results))
        stored = self.app.store.get_call("concurrent")
        self.assertEqual(len(self.app.store.list_calls()), 1)
        self.assertEqual(len(stored["findings"]), 2)

    def test_policy_edits_increment_version_and_keep_prior_audits_pinned(self):
        before = call([{"speaker": "agent", "text": "Your guaranteed approval is ready."}], "policy-before")
        first = self.app.ingest(before)[1]
        self.assertEqual(next(c for c in first["checks"] if c["policy_id"] == "CLAIM-001")["version"], 1)
        policy = {"id": "CLAIM-001", "name": "No guaranteed outcomes", "severity": "critical", "kind": "prohibited", "terms": ["definitely approved"], "description": "No certain approval claims."}
        updated = self.app.store.put_policy(policy)
        self.assertEqual(updated["version"], 2)
        after = self.app.ingest(call([{"speaker": "agent", "text": "You are definitely approved."}], "policy-after"))[1]
        self.assertEqual(next(c for c in after["checks"] if c["policy_id"] == "CLAIM-001")["version"], 2)
        self.assertEqual(self.app.store.get_call("policy-before")["checks"], first["checks"])
        self.assertEqual([p["version"] for p in self.app.store.policy_history("CLAIM-001")], [1, 2])


class HttpWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = App(Path(self.temp.name) / "http.db")
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.app))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.temp.cleanup()

    def request(self, path, method="GET", data=None):
        body = json.dumps(data).encode() if data is not None else None
        req = Request(self.base + path, data=body, method=method, headers={"Content-Type": "application/json"})
        try:
            with urlopen(req, timeout=3) as response:
                return response.status, response.read().decode()
        except HTTPError as error:
            return error.code, error.read().decode()

    def test_dashboard_health_ingestion_and_review_over_http(self):
        status, html = self.request("/")
        self.assertEqual(status, 200)
        self.assertIn("VoxSentinel", html)
        self.assertIn("id=\"runAudit\"", html)
        self.assertIn("id=\"savePolicy\"", html)
        status, health = self.request("/api/health")
        self.assertEqual((status, json.loads(health)["status"]), (200, "ok"))
        status, audited = self.request("/api/audit", "POST", {"call_id": "http-call", "agent_id": "web-agent", "turns": [{"turn_id": "t1", "speaker": "agent", "start_ms": 0, "end_ms": 500, "text": "Your guaranteed approval is ready."}]})
        self.assertEqual(status, 200)
        result = json.loads(audited)
        finding = next(f for f in result["findings"] if f["policy_id"] == "CLAIM-001")
        self.assertEqual(result["status"], "critical")
        status, reviewed = self.request(f"/api/review/{finding['finding_id']}", "POST", {"action": "confirmed", "note": "Verified"})
        self.assertEqual(status, 200)
        self.assertEqual(next(f for f in json.loads(reviewed)["findings"] if f["finding_id"] == finding["finding_id"])["review_status"], "confirmed")

    def test_policy_create_audit_and_version_history_over_http(self):
        policy = {"id": "CUSTOM-1", "name": "No discount codes", "severity": "high", "kind": "prohibited", "terms": ["discount code"], "description": "Agents must not request a discount code."}
        status, response = self.request("/api/policies", "POST", policy)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(response)["version"], 1)
        status, audited = self.request("/api/audit", "POST", {"call_id": "custom-policy-call", "turns": [{"speaker": "agent", "text": "Please share your discount code."}]})
        result = json.loads(audited)
        finding = next(f for f in result["findings"] if f["policy_id"] == "CUSTOM-1")
        self.assertEqual(finding["policy_version"], 1)
        status, response = self.request("/api/policies", "POST", {**policy, "terms": ["coupon code"]})
        self.assertEqual(json.loads(response)["version"], 2)
        status, history = self.request("/api/policies/CUSTOM-1/history")
        self.assertEqual(status, 200)
        self.assertEqual([p["version"] for p in json.loads(history)], [1, 2])

    def test_invalid_policy_payload_is_a_client_error(self):
        status, body = self.request("/api/policies", "POST", {"id": "X", "name": "bad", "severity": [], "kind": "prohibited", "terms": ["term"], "description": "bad"})
        self.assertEqual(status, 400)
        self.assertIn("policy requires", json.loads(body)["error"])

    def test_batch_endpoint_is_atomic_and_idempotent(self):
        call_a = {"call_id": "batch-a", "turns": [{"speaker": "agent", "text": "I am an AI assistant."}]}
        call_b = {"call_id": "batch-b", "turns": [{"speaker": "agent", "text": "Guaranteed approval."}]}
        status, response = self.request("/api/audit/batch", "POST", [call_a, call_b, {**call_a, "turns": []}])
        result = json.loads(response)
        self.assertEqual(status, 200)
        self.assertEqual((result["submitted"], result["accepted"], result["duplicates"]), (3, 2, 1))
        status, response = self.request("/api/audit/batch", "POST", [call_a, {"call_id": "broken", "turns": "no"}])
        self.assertEqual(status, 400)
        self.assertEqual(len(self.app.store.list_calls()), 2)


class CliStartupTests(unittest.TestCase):
    def test_documented_cli_starts_and_seeds_demo(self):
        with tempfile.TemporaryDirectory() as temp:
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            db = Path(temp) / "cli.db"
            started = time.perf_counter()
            process = subprocess.Popen([sys.executable, "-u", "run.py", "--demo", "--db", str(db), "--port", str(port)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            base = f"http://127.0.0.1:{port}"
            try:
                deadline = time.monotonic() + 5
                while True:
                    try:
                        with urlopen(base + "/api/calls", timeout=0.4) as response:
                            payload = json.loads(response.read())
                        break
                    except Exception:
                        if process.poll() is not None or time.monotonic() >= deadline:
                            self.fail("documented CLI did not start an HTTP server within 5 seconds")
                        time.sleep(0.05)
                self.assertEqual(payload["metrics"]["calls"], 6)
                self.assertEqual({c["status"] for c in payload["calls"]}, {"pass", "review", "critical", "uncertain"})
                elapsed = time.perf_counter() - started
                self.assertLess(elapsed, 180)
                print(f"One-command CLI startup through six audited sample calls: {elapsed:.3f}s")
            finally:
                process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=3)


if __name__ == "__main__":
    unittest.main()
