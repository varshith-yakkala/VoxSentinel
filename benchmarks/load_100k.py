"""Execute a 100,000-call batch ingestion workload against temporary SQLite."""
import json
import argparse
import platform
import statistics
import tempfile
import time
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from vox_sentinel.server import App, SAMPLES


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--calls", type=int, default=100_000)
    parser.add_argument("--batch-size", type=int, default=500)
    args = parser.parse_args()
    total = args.calls
    batch_size = args.batch_size
    if total < 1 or not 1 <= batch_size <= 1000:
        raise SystemExit("--calls must be positive and --batch-size must be in 1..1000")
    templates = [call for call in SAMPLES if call["turns"]]
    with tempfile.TemporaryDirectory(prefix="vox-sentinel-100k-") as directory:
        app = App(Path(directory) / "load.db")
        started = time.perf_counter()
        accepted = 0
        observed = {}
        latencies = []
        phase_totals = {"policy_load": 0.0, "audit": 0.0, "sqlite_transaction": 0.0}
        progress_step = max(batch_size, (total // 10 // batch_size) * batch_size)
        for offset in range(0, total, batch_size):
            batch = []
            for index in range(offset, min(offset + batch_size, total)):
                template = templates[index % len(templates)]
                batch.append({**template, "call_id": f"LOAD-{index:06d}"})
            batch_started = time.perf_counter()
            status, result = app.ingest_batch(batch)
            latencies.append((time.perf_counter() - batch_started) * 1000)
            if status != 200 or result["accepted"] != len(batch):
                raise RuntimeError(f"batch at {offset} failed: {status} {result}")
            accepted += result["accepted"]
            for phase, milliseconds in result["phase_ms"].items():
                phase_totals[phase] += milliseconds
            for outcome, count in result["status_counts"].items():
                observed[outcome] = observed.get(outcome, 0) + count
            if accepted % progress_step == 0 or accepted == total:
                elapsed = time.perf_counter() - started
                print(json.dumps({"progress_calls": accepted, "elapsed_seconds": round(elapsed, 2)}), flush=True)
        elapsed = time.perf_counter() - started
        with app.store.session() as db:
            stored_calls = db.execute("SELECT COUNT(*) FROM calls").fetchone()[0]
            stored_findings = db.execute("SELECT COUNT(*) FROM findings").fetchone()[0]
        sorted_latencies = sorted(latencies)
        report = {"python": platform.python_version(), "platform": platform.platform(), "processor": platform.processor(), "logical_processors": __import__("os").cpu_count(), "calls_requested": total, "calls_accepted": accepted, "calls_stored": stored_calls, "findings_stored": stored_findings, "batch_size": batch_size, "batch_count": (total + batch_size - 1) // batch_size, "measured_elapsed_seconds": round(elapsed, 3), "measured_calls_per_second": round(accepted / elapsed, 2), "batch_latency_ms_p50": round(statistics.median(sorted_latencies), 3), "batch_latency_ms_p95": round(sorted_latencies[int(.95 * (len(sorted_latencies)-1))], 3), "phase_time_totals_ms": {k: round(v, 3) for k, v in phase_totals.items()}, "status_counts": observed, "storage": "temporary local SQLite; deleted on process exit", "scope": "real policy engine plus transactional batch persistence; excludes HTTP transport, speech recognition, and external LLMs"}
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
