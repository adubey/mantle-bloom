#!/usr/bin/env python3
"""Candidate against baseline climate time on active-forcing worlds, T=32 and T=256 (#1288).

Loads saved starting worlds (for example `planet_runtime_probe.py --start-cache`), applies the
RFC 0025 all-controls-active forcing with each moon setting, and times the whole climate solve.
Run once per backend with the same saves, then `--compare`.

    python bin/debug/tidal_active_timing.py --backend-root <tree>/backend --saves DIR/*.bloom --out a.json
    python bin/debug/tidal_active_timing.py --compare a.json b.json
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from backend_origin import comparison_parser, run_comparison  # noqa: E402

MOONS = {32: {"moon_distance_km": 384_400.0}, 256: {"moon_distance_km": 192_200.0}}
LIMIT = 1.15
MAX_RELATIVE_IQR = 0.05  # plan v2 section 3.4: repeat a noisier arm
DENSITIES = (1.0, 4.0)
REPETITIONS = 5  # fewer cannot show their own spread


def active_world(data: bytes, index: int):
    """A saved world with every control active, applied as a live edit so the ocean volume follows."""
    from app import persistence, planet
    from planet_gate_lib import apply_live_overrides
    from planet_runtime_probe import ACTIVE_FORCING

    world = persistence.load_world_bytes(data)
    applied, reason = apply_live_overrides(world, {**ACTIVE_FORCING, **MOONS[index]})
    if not applied:
        raise RuntimeError(f"active forcing rejected: {reason}")
    realized = planet.tidal_index(world)
    if abs(realized - index) > 1e-9 * index:
        raise RuntimeError(f"asked for T={index}, got {realized}")
    return world


def measure(saves: list[Path], repetitions: int) -> list[dict]:
    from planet_runtime_probe import _time_climate

    rows = []
    for path in saves:
        data = path.read_bytes()
        for index in MOONS:
            world = active_world(data, index)
            for density in DENSITIES:
                timing = _time_climate(world, density, 1, repetitions)
                rows.append({"save": path.name, "save_sha256": hashlib.sha256(data).hexdigest(),
                             "tidal_index": index, **timing})
    return rows


def compare(baseline: dict, current: dict) -> dict:
    """Every save must carry both moon settings at both densities, and each arm must be quiet."""
    # Keyed by save contents, so two files that only share a name cannot stand in for each other.
    key = ("save_sha256", "tidal_index", "climate_density")
    base = {tuple(r[k] for k in key): r for r in baseline["rows"]}
    cur = {tuple(r[k] for k in key): r for r in current["rows"]}
    unique = len(base) == len(baseline["rows"]) and len(cur) == len(current["rows"])
    expected = {(digest, index, density) for digest, _, _ in (*base, *cur)
                for index in MOONS for density in DENSITIES}
    if not expected or not unique or set(base) != expected or set(cur) != expected:
        return {"pass": False, "error": "arms are empty, incomplete, repeat a row or do not match"}
    if any(len(row["seconds"]) < REPETITIONS for row in (*base.values(), *cur.values())):
        return {"pass": False, "error": f"an arm has fewer than {REPETITIONS} measurements"}
    rows = [{**dict(zip(key, k)),
             "ratio": cur[k]["median_seconds"] / base[k]["median_seconds"],
             "noisy": max(base[k]["relative_iqr"], cur[k]["relative_iqr"]) > MAX_RELATIVE_IQR}
            for k in sorted(expected)]
    return {"rows": rows, "limit": LIMIT, "max_relative_iqr": MAX_RELATIVE_IQR,
            "baseline_backend": baseline.get("backend"), "current_backend": current.get("backend"),
            "needs_repeat": any(r["noisy"] for r in rows),
            "pass": all(r["ratio"] <= LIMIT and not r["noisy"] for r in rows)}


def main() -> int:
    parser = comparison_parser(__doc__)
    parser.add_argument("--saves", type=Path, nargs="+", help="saved worlds")
    parser.add_argument("--repetitions", type=int, default=REPETITIONS)
    args = parser.parse_args()
    if not args.compare and (args.backend_root is None or not args.saves):
        parser.error("--backend-root and --saves are required unless --compare is given")
    return run_comparison(args, compare, lambda identity: {
        "issue": 1288, "backend": identity, "rows": measure(args.saves, args.repetitions),
    })


if __name__ == "__main__":
    raise SystemExit(main())
