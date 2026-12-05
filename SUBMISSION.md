# Problem 4 - AI Voice Agent Safety & Invariant Verification

Candidate Name: Yakkala Sri Varshith<br>
Institution & Roll Identifier: VIT-AP University | 23BCE7494<br>
GitHub Repository Link: https://github.com/varshith-yakkala/VoxSentinel<br>
Target Commit Hash: c71b1d9998a2c46c6e8082cd0026843c9cc9dad0

## 1. Problem Definition
VoxSentinel audits timestamped voice-agent transcripts for policy and safety breaches, recording versioned outcomes, evidence, and human review. Audio transcription is upstream and is not implemented here.

## 2. Solution Approach with Use Case
An auditor ingests calls, reviews pass/review/critical/uncertain results and evidence, then confirms, dismisses, or escalates findings. Policy edits create versions. Deterministic rules are reproducible; ambiguous negation goes to human review. This trades semantic coverage for inspectable decisions.

## 3. User Interface Design
The browser dashboard presents call counts, a searchable review queue, transcript evidence, reviewer actions and history, and a policy library/editor.

## 4. System Architecture and Technical Approach
Each call is an ordered list of speaker turns. Each policy returns pass, flag, or uncertain; call status prioritizes critical, uncertain, review, then pass. Bounded regular expressions match common wording; configurable phrase terms support domain-specific policies. Evidence records the quote, turn ID, speaker, and timestamps.

The standard-library ThreadingHTTPServer calls a modular matcher and SQLite store in `src/vox_sentinel`. Tables persist calls, findings, reviews, policies, and policy versions. Lists hold turns and findings; dictionaries map IDs; primary and unique keys enforce identity. Batch ingestion evaluates up to 1,000 calls per transaction. The `run.py` launcher adds `src` to the import path, avoiding installation dependencies.

## 5. Invariants, Concurrency, and Edge Conditions
1. Accepted calls persist an outcome; empty transcripts are uncertain. Tested by `test_empty_transcript_is_explicitly_uncertain` and HTTP workflow coverage.
2. IDs are first-write-wins with one finding per policy, including concurrent retries. Tested by `test_duplicate_call_id_keeps_first_payload_and_no_duplicate_findings` and `test_concurrent_retries_keep_one_call_and_one_finding_per_policy`.
3. Policy edits increment versions without changing prior audits. Tested by `test_policy_edits_increment_version_and_keep_prior_audits_pinned`.
4. Unknown speakers and reversed timestamps cannot silently pass. Tested by `test_unknown_speaker_and_invalid_timestamps_are_not_passed`.
5. Invalid batches write nothing; valid duplicate IDs keep the first payload. Tested by `test_batch_endpoint_is_atomic_and_idempotent`.
6. Reviewer decisions update resolution and append history. Tested by `test_reviewer_decision_persists_separately`.

Other tests cover disclosures, claims, negation, escalation, credentials, malformed policies, and HTTP/CLI flows. Twenty-four tests passed.

## 6. Empirical Benchmarks and Performance Metrics
Environment: Python 3.13.4, Windows 11 build 10.0.26300, 12 logical processors, processor ID `Intel64 Family 6 Model 154 Stepping 4, GenuineIntel`; RAM and SKU unavailable. `python run.py --demo` seeded six calls and returned their statuses in 0.582–2.013 seconds across six local runs, below 180 seconds. Docker Desktop 4.101.0 / Engine 29.10.1 built the image in 30.6 seconds. The Python 3.13.4 slim Bookworm base is pinned by manifest digest; a fresh digest-pinned build and run served `/` and `/api/health` with HTTP 200 and seeded six demo calls.

The varied synthetic holdout produced 30/30 exact outcomes (seven or eight cases per policy, including paraphrases, positive, negative, uncertain, and negated-disclosure cases). It is not independently sourced or production-labeled and does not establish production precision or recall.

A deterministic compositional check (`python -m benchmarks.evaluate_compositional`) evaluated 1,240 generated cases across the four rules. The first run exposed misses (“will succeed” and spaced “pass word”); bounded rules were extended, then all labels matched. This tests unseen combinations and attribution, but is generated—not independent human or production evidence—and does not establish real-world precision or recall.

Three 100,000-call runs stored 100,000 calls and 80,000 findings each in 14.293–16.505 seconds (6,059–6,997 calls/s). The 1,000,000-call run stored 1,000,000 calls and 800,000 findings in 127.937 seconds (7,816 calls/s; p50 batch latency 60.133 ms, p95 86.623 ms). Runs used 500-call batches, five repeated non-empty sample templates, temporary SQLite, and the real engine. At one million calls, audit time was 79.422 seconds, SQLite 38.750 seconds, and policy loading 6.084 seconds. These runs exclude HTTP, audio, LLMs, and continuous daily traffic.

## 7. Trade-Off Analysis and Scalability Limits
Of the measured 127.937 seconds, policy evaluation took 62.1%, SQLite 30.3%, policy loading 4.8%, and uninstrumented overhead 2.9%. Throughput did not collapse at 10x in this local harness; it does not profile a distributed production service.

At 10x sustained traffic, parallelize stateless audit workers behind a durable queue and cache compiled rule snapshots by policy version. Move SQLite writes to partitioned shared storage with bulk inserts, retention controls, backpressure, and per-stage telemetry. The local lock and SQLite constrain multi-process writes. Regex rules are explainable but miss paraphrase and implication; semantic models add latency, calibration, and model risk.

## 8. AI Assistance Audit Log
OpenAI Codex (GPT-6) was used. The product runtime uses no LLM. An initial generated SQLite implementation assumed `with connection:` closes a connection. Python's SQLite context manager only commits or rolls back; Windows tests exposed leaked handles during temporary-database cleanup. A session context manager now explicitly closes each connection, and the regression suite passes. Review also caught a false pass when required-disclosure wording was negated; the matcher now routes negated-only evidence to uncertain review, covered by a regression and holdout case.
