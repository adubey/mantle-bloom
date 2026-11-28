"""Compare Rust and Python fallback latency for the fault-kernel wrappers.

Run from the repository root with `backend/.venv/bin/python bin/debug/bench_fault_kernels.py`.
This deterministic microbenchmark is useful for attribution, but its synthetic call sizes are
not a substitute for end-to-end simulation profiles.
"""

from __future__ import annotations

import statistics
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from app import _faults_rust as kernels  # noqa: E402


def _calls():
    rng = np.random.default_rng(1046)
    points = rng.normal(size=(1000, 3))
    points /= np.linalg.norm(points, axis=1)[:, None]
    trace = points[:8].copy()
    dip = np.array([0.0, 0.0, 1.0])
    distances = np.linspace(0.0, 0.05, len(points))
    owners = np.arange(1000, dtype=np.int64) % 4
    outline = points[:500].copy()
    indptr = np.arange(0, 500 * 8 + 1, 8, dtype=np.int64)
    indices = np.arange(500 * 8, dtype=np.int64) % 1000
    regime = (np.arange(1000) % 4).astype(np.int8)
    hc = rng.uniform(30_000.0, 50_000.0, 1000)
    material = hc * 0.4
    areas = rng.uniform(1e8, 1e10, 1000)
    kinds = (np.arange(1000) % 3).astype(np.int8)
    requested = rng.uniform(-100.0, 100.0, 1000)
    return [
        ("nearest_trace", (points, trace), {}),
        ("shear_backtrace", (points, trace, dip, 0.05, 0.01, 1.0), {}),
        ("influence", (distances, 0.05, 0.1), {}),
        ("foreign_nearest", (points, outline, owners, indptr, indices, 0), {}),
        ("relief_contrib", (points, distances, trace[4], dip), {
            "reach": 0.05, "slip_norm": 1.0, "years_myr": 1.0, "rate_scale": 1.0,
            "fault_scale": 1.0, "positive": -180.0, "negative": 55.0, "bend": 1.0,
        }),
        ("relief_transfer", (hc, material, areas, kinds, requested, 6000.0, 75000.0), {}),
        ("boundary_runs", (regime, owners), {}),
        ("unloading_stress", (np.linspace(-1e6, 1e6, 8), 1.0, 1 / 3, 0.5, 0.866, 0.4), {}),
        ("quake_magnitude", (137.0, 4500.0, True, 0.19), {
            "base": 3.4, "length_coefficient": 1.15, "slip_coefficient": 0.35,
            "overlap_bonus": 0.4, "lower": 4.0, "upper": 9.3,
        }),
        ("boundary_regime", (distances, np.linspace(-1.0, 1.0, len(distances)), 0.05, 0.1), {}),
        ("moment_magnitude", (153000.0, 0.2, 15000.0, 3e10, 4.0, 9.3), {}),
        ("resample_boundary", (trace, np.linspace(0.0, 7.0, 8)), {}),
        ("boundary_strands", (trace, np.array([1.0, 0.0, 0.0]), 3, 0.01), {}),
    ]


def _median_us(function, args, kwargs, loops):
    samples = []
    for _ in range(7):
        start = time.perf_counter()
        for _ in range(loops):
            function(*args, **kwargs)
        samples.append((time.perf_counter() - start) / loops * 1e6)
    return statistics.median(samples)


def main():
    rust = kernels._rust
    if rust is None:
        raise SystemExit("Rust extension is not available")
    for name, args, kwargs in _calls():
        function = getattr(kernels, name)
        loops = 200 if name in {
            "quake_magnitude", "moment_magnitude", "unloading_stress",
            "boundary_strands", "resample_boundary",
        } else 50
        kernels._rust = rust
        rust_us = _median_us(function, args, kwargs, loops)
        kernels._rust = None
        python_us = _median_us(function, args, kwargs, loops)
        print(f"{name:20s} Rust={rust_us:9.2f} us Python={python_us:9.2f} us "
              f"speedup={python_us / rust_us:5.2f}x")
    kernels._rust = rust


if __name__ == "__main__":
    main()
