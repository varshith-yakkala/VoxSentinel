# VoxSentinel

Evidence-first safety auditing for AI voice-agent calls. VoxSentinel accepts timestamped transcripts, applies versioned safety policies, stores traceable findings, and routes uncertain or flagged calls to human review.

## Run the demo

Requires Python 3.13.4 as pinned in `pyproject.toml`. Runtime dependencies are standard-library only; `requirements.lock` records the empty third-party dependency set.

```powershell
python run.py --demo
```

Open <http://127.0.0.1:8000>. The demo seeds six calls covering pass, review, critical, and uncertain outcomes. Six local test runs of this launcher reached the API with all six audited calls in 0.582–2.013 seconds; the assignment limit is 180 seconds.

The default database is `data/vox-sentinel.sqlite3`. Use `--db PATH` or `VOXSENTINEL_DB` to select another location. To use another port, run `python run.py --demo --port 8010`.

## Container

```sh
docker build -t vox-sentinel . && docker run --rm -p 8000:8000 vox-sentinel
```

The Dockerfile pins Python 3.13.4 slim Bookworm to manifest digest `sha256:9ed09f78253eb4f029f3d99e07c064f138a6f1394932c3807b3d0738a674d33b`; no third-party packages are installed. Verified on Docker Desktop 4.101.0 / Engine 29.10.1: an initial image build completed in 30.6 seconds; a fresh digest-pinned build and container run served the dashboard (HTTP 200), returned `ok` from `/api/health`, and seeded all six demo calls.

## API

- `GET /api/health` - process health.
- `GET /api/policies` - active policy IDs and versions.
- `GET /api/policies/{policy_id}/history` - prior policy versions.
- `POST /api/policies` - create or revise a policy; revising an ID increments its version. Fields: `id`, `name`, `severity`, `kind` (`required`, `prohibited`, or `escalation`), `terms` (string array), and `description`.
- `GET /api/calls` and `GET /api/calls/{call_id}` - audit queue and call detail.
- `POST /api/audit` - audit one call with timestamped speaker turns.
- `POST /api/audit/batch` - atomically audit 1 to 1,000 calls; the first occurrence of a call ID wins.
- `POST /api/review/{finding_id}` - record a `confirmed`, `dismissed`, or `escalated` decision and note.
- `POST /api/demo` - idempotently add bundled demonstration calls.

Empty transcripts and ambiguous policy matches are marked uncertain. Unknown speaker roles and invalid timestamps create review findings. Malformed requests are rejected with a 4xx response.

## Policies and limitations

The four starter policies cover AI identity disclosure, guaranteed outcomes, urgent safety escalation, and credential requests. Matching combines configurable phrase examples with bounded rule patterns for common word variants and a small negation guard. This is an explainable baseline, not general language understanding: paraphrase, implication, transcript errors, and nuanced context can still be missed. The displayed match score is heuristic, not a calibrated probability. The application audits transcripts; audio transcription is not included. Review policies with domain experts before using real calls.

## Verification and measured workloads

```powershell
python -m unittest discover -s tests -v
python -m benchmarks.evaluate_heldout
python -m benchmarks.evaluate_compositional
python -m benchmarks.evaluate_realitytest_attribution
python -m benchmarks.run
python -m benchmarks.load_100k
python -m benchmarks.load_100k --calls 1000000
```

The 24-test suite covers policy outcomes, evidence, policy version pinning, first-write-wins idempotency, concurrent duplicate calls, atomic batch rejection, human review history, and HTTP/CLI execution.

The 30-case varied and adversarial phrasing set yielded 30/30 expected rule outcomes. It is synthetic and hand-labeled, so it does not establish production precision or recall. Three 100,000-call runs each stored 100,000 calls in 14.293–16.505 seconds (6,059–6,997 calls/s). The 1,000,000-call run stored 1,000,000 calls and 800,000 findings in 127.937 seconds (7,816 calls/s). Runs used temporary local SQLite, 500-call batches, and five repeated demo templates. At one million calls, measured phase time was 79.422 seconds auditing, 38.750 seconds in SQLite transactions, and 6.084 seconds loading policies. These batch tests exclude HTTP transport, audio transcription, external LLMs, and continuous 24-hour traffic. Full environment and results are in `SUBMISSION.md`.

`python -m benchmarks.evaluate_compositional` adds a generated, deterministic generalization check: 1,240 combinations of varied wording, outcomes, escalation actions, neutral controls, and speaker attribution. After two misses were found and the matching rules were extended, all 1,240 target-policy outcomes matched their generated labels. This is evidence of compositional robustness against unseen combinations, not an independent corpus result: the cases are generated from explicit rule semantics, and the set does not establish real-world generalization or production precision/recall.

`python -m benchmarks.evaluate_realitytest_attribution` fetches the MIT-licensed RealityTest `queries_text_direct` test split at a pinned revision and filters English. Its 106 human-participant identity questions (102 unique) are run as caller-only turns; all 106 correctly leave required disclosure flagged. This is external wording and speaker-attribution evidence only: the dataset contains user queries, not agent replies, so this does not measure whether an agent's response discloses AI identity or cover the other three rules. Source: [UK AI Security Institute RealityTest](https://huggingface.co/datasets/ai-safety-institute/realitytest).

## Repository layout

The required root entries from the assignment are present: `README.md`, `SUBMISSION.md`, `Dockerfile`, `src/`, and `tests/`. Supporting files are also included:

```text
src/vox_sentinel/  engine, persistence, HTTP server
tests/             invariant and workflow tests
static/            dashboard and policy editor
benchmarks/        labeled cases and repeatable load runners
run.py             one-command source-layout launcher
pyproject.toml     project and Python version pin
requirements.lock  no third-party runtime dependencies
```
