"""Measure deterministic audit CPU throughput and latency locally."""
import json
import os
import platform
import statistics
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from vox_sentinel.engine import audit_call
from vox_sentinel.server import App, SAMPLES


def main():
    calls = [c for c in SAMPLES if c["turns"]]
    iterations = 20000
    latencies = []
    start = time.perf_counter()
    for i in range(iterations):
        call = calls[i % len(calls)]
        t0 = time.perf_counter_ns()
        audit_call(call)
        latencies.append((time.perf_counter_ns() - t0) / 1_000_000)
    elapsed = time.perf_counter() - start
    ordered = sorted(latencies)
    report = {"python": platform.python_version(), "platform": platform.platform(), "processor": platform.processor(), "logical_processors": os.cpu_count(), "calls": iterations, "dataset": "non-empty bundled demo transcript scenarios, repeated", "throughput_audits_per_second": round(iterations / elapsed, 2), "latency_ms_p50": round(statistics.median(ordered), 4), "latency_ms_p95": round(ordered[int(.95 * (len(ordered)-1))], 4), "scope": "in-process deterministic engine only; excludes HTTP, SQLite, network, transcription, and LLM"}
    with tempfile.TemporaryDirectory() as directory:
        app = App(Path(directory) / "benchmark.db")
        persisted_iterations = 1000
        work = []
        for i in range(persisted_iterations):
            sample = calls[i % len(calls)]
            work.append({**sample, "call_id": f"BENCH-{i:05d}"})
        def audit_and_persist(item):
            t0 = time.perf_counter_ns()
            status, result = app.ingest(item)
            return (time.perf_counter_ns() - t0) / 1_000_000, status, result.get("status")
        t0 = time.perf_counter()
        with ThreadPoolExecutor(max_workers=8) as pool:
            outcomes = list(pool.map(audit_and_persist, work))
        persisted_elapsed = time.perf_counter() - t0
        full_latencies = sorted(x[0] for x in outcomes)
        report["threaded_persisted_ingestion"] = {"calls": persisted_iterations, "workers": 8, "throughput_calls_per_second": round(persisted_iterations / persisted_elapsed, 2), "latency_ms_p50": round(statistics.median(full_latencies), 4), "latency_ms_p95": round(full_latencies[int(.95 * (len(full_latencies)-1))], 4), "http_included": False, "sqlite_included": True, "successful_responses": sum(x[1] == 200 for x in outcomes)}
    print(json.dumps(report, indent=2))

if __name__ == "__main__":
    main()
