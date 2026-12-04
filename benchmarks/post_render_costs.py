"""Opt-in post-render measurements, not pytest tests or performance gates.

Run from the repository root: python -m benchmarks.post_render_costs
Uses test-owned synthetic receipts/media; no encoding or providers required.
"""
import statistics
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from tests.test_post_render_jobs import service
from tests.test_post_render_dual_dedup import dual_render
from tests.test_post_render_legacy_upgrade import legacy
from tests.test_post_render_receipt_authentication import finished


def benchmark_status_cost(tmp_path):
    worker, jid = legacy(tmp_path)
    samples = []
    for _ in range(500):
        start = time.perf_counter_ns()
        worker.status(jid)
        samples.append((time.perf_counter_ns() - start) / 1e6)
    print(f"STATUS_COST n=500 median_ms={statistics.median(samples):.4f} max_ms={max(samples):.4f}")


def benchmark_measure_legacy_verification_cost(tmp_path):
    worker, job_id = legacy(tmp_path)
    row = worker._row(job_id)
    samples = []
    for _ in range(100):
        start = time.perf_counter()
        worker._verify_output(row)
        samples.append((time.perf_counter() - start) * 1000)
    print(f"LEGACY_COST n=100 median_ms={statistics.median(samples):.4f} max_ms={max(samples):.4f}")


def benchmark_receipt_authentication_measured_cost(tmp_path):
    worker = service(tmp_path, renderer=dual_render)
    jid = finished(worker)
    row = worker._row(jid)
    authority = worker._load_output_authority(row)
    samples = []
    for _ in range(1000):
        start = time.perf_counter_ns()
        worker._authenticate_receipt(row, authority)
        samples.append((time.perf_counter_ns() - start) / 1000000)
    print(f"RECEIPT_AUTH n=1000 median_ms={statistics.median(samples):.6f} max_ms={max(samples):.6f}")


def main():
    for benchmark in (
        benchmark_status_cost,
        benchmark_measure_legacy_verification_cost,
        benchmark_receipt_authentication_measured_cost,
    ):
        with TemporaryDirectory(prefix="post-render-benchmark-") as root:
            benchmark(Path(root))


if __name__ == "__main__":
    main()
