#!/usr/bin/env python3
"""Issue #1100: prove a glacier-march speedup leaves march output bit-identical, and time the
march kernels on real inputs.

Three subcommands, all run from the repository root with a worktree's own venv:

    # Hash every march call's outputs (step_ice, connected_ocean_mask, the sea-level re-solve)
    # and the world after each step; run once per build and compare the two JSON files.
    backend/.venv/bin/python bin/debug/march_parity.py digest --load <save>.bloom --steps 1 \
        --out <outside-repo>/candidate.json
    backend/.venv/bin/python bin/debug/march_parity.py compare base.json candidate.json

    # Save the raw inputs of step_ice calls [--first, --first + --count) and of every
    # connected_ocean_mask call in the first step, to replay without stepping a world.
    backend/.venv/bin/python bin/debug/march_parity.py capture --load <save>.bloom \
        --first 40 --count 8 --out-dir ~/mantle-bloom-captures/issue1100/<label>

    # Replay a capture: time each step_ice call (best of --repeat) and the ocean-mask sequence
    # (fresh march graph per repeat, as a march starts), and hash their outputs.
    backend/.venv/bin/python bin/debug/march_parity.py bench --capture-dir <dir> --repeat 5

`--seed` with `--node-density` (default 4, the UI default) generates a world instead of
`--load`. For the origin/main arm, run this file from the baseline worktree, or set
`MANTLE_BLOOM_BACKEND=<baseline-worktree>/backend`, so it imports that tree's backend and
Rust build. `MANTLE_BLOOM_ICE_PROFILE=1` adds the Rust per-section timing to stderr.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, os.environ.get(
    "MANTLE_BLOOM_BACKEND", str(Path(__file__).resolve().parents[2] / "backend")
))

import numpy as np  # noqa: E402

from app import persistence  # noqa: E402
from app import world as world_mod  # noqa: E402
from app.hydroclimate import _glacier_rust, hydrology  # noqa: E402

STEP_ICE_ARRAYS = (
    "area_m2", "elevation", "prior_deflection_m", "prev_depth", "mobile_cover_m", "is_ocean",
)
CLIMATE_ARRAYS = (
    "precipitation_mm", "temperature_c", "seasonal_amplitude_c", "frictional_heat_w_m2",
    "dry_snow_mm", "bed_frozen_snow_mm",
)
ICE_STEP_FIELDS = (
    "thickness", "covered", "warm_based", "balance_flux_m3_per_yr", "sliding_speed_m_per_yr",
    "calved_m3", "ice_release_depth_m", "surface_melt_depth_m", "bare_snowmelt_depth_m",
)


def _hash(value) -> str:
    arr = np.ascontiguousarray(value)
    h = hashlib.sha256(str((arr.dtype.str, arr.shape)).encode())
    h.update(arr.tobytes())
    return h.hexdigest()[:16]


def _float_hex(value: float) -> str:
    return float(value).hex()


def _ice_digest(depth, melt_m, ice) -> dict:
    out = {"depth": _hash(depth), "melt_m": _hash(melt_m)}
    out.update({name: _hash(getattr(ice, name)) for name in ICE_STEP_FIELDS})
    out["ledger"] = {k: (_float_hex(v) if isinstance(v, float) else v) for k, v in vars(ice.ledger).items()}
    out["frozen"] = {k: _float_hex(v) for k, v in vars(ice.frozen_precipitation).items()}
    out["bodies"] = _hash(np.array([
        [hash_part for hash_part in (
            int(len(b.nodes)), int(len(b.domain_nodes)), b.margin_m, b.closing_m3, b.opening_m3,
            b.accumulation_m3, b.surface_melt_m3, b.basal_melt_m3, b.calved_m3, b.overflow_m3,
            b.capped_m3, float(b.saturated),
        )] for b in ice.bodies
    ], dtype=float)) + ":" + _hash(np.concatenate(
        [np.concatenate([b.nodes, b.domain_nodes]) for b in ice.bodies] or [np.zeros(0, dtype=np.int64)]
    ))
    return out


def _world_digest(world) -> dict:
    fields = ("elevation", "glacier_depth", "crustal_thickness_m", "mobile_cover_m")
    return {
        "elapsed_years": world.elapsed_years,
        "sea_level_m": _float_hex(world.sea_level_m),
        **{
            name: _hash(np.concatenate([np.asarray(p.collect(name), dtype=float) for p in world.plates]))
            for name in fields
        },
    }


def _open_world(args):
    if args.load:
        with Path(args.load).expanduser().open("rb") as handle:
            world = persistence.load_world_file(handle)
    else:
        world = world_mod.generate_world(
            args.seed, node_density=args.node_density, climate_density=args.climate_density,
            fluid_density=args.fluid_density,
        )
    world.wind_model = args.wind_model
    return world


def cmd_digest(args) -> None:
    world = _open_world(args)
    calls: list[dict] = []
    real_step_ice = _glacier_rust.step_ice
    real_mask = _glacier_rust.connected_ocean_mask
    real_sea = hydrology._march_sea_level

    def step_ice(*a, **kw):
        depth, melt_m, ice = real_step_ice(*a, **kw)
        calls.append({"kind": "step_ice", **_ice_digest(depth, melt_m, ice)})
        return depth, melt_m, ice

    def mask(*a, **kw):
        result = real_mask(*a, **kw)
        calls.append({"kind": "ocean_mask", "in": _hash(a[0]) + _float_hex(a[1]), "out": _hash(result)})
        return result

    def sea(*a, **kw):
        level, ocean = real_sea(*a, **kw)
        calls.append({"kind": "march_sea_level", "level": _float_hex(level), "ocean": _hash(ocean)})
        return level, ocean

    _glacier_rust.step_ice = step_ice
    _glacier_rust.connected_ocean_mask = mask
    hydrology._march_sea_level = sea
    steps = []
    start = time.perf_counter()
    for _ in range(args.steps):
        world_mod.step_world(world, args.step_years)
        steps.append(_world_digest(world))
    result = {
        "build": os.environ.get("MANTLE_BLOOM_BACKEND", str(Path(__file__).resolve().parents[2])),
        "seconds": round(time.perf_counter() - start, 2),
        "counts": {k: sum(c["kind"] == k for c in calls) for k in ("step_ice", "ocean_mask", "march_sea_level")},
        "steps": steps,
        "calls": calls,
    }
    Path(args.out).write_text(json.dumps(result, indent=0))
    print(json.dumps({k: result[k] for k in ("seconds", "counts")}))


def cmd_compare(args) -> None:
    a = json.loads(Path(args.a).read_text())
    b = json.loads(Path(args.b).read_text())
    if len(a["calls"]) != len(b["calls"]):
        print(f"call counts differ: {a['counts']} vs {b['counts']}")
    for i, (ca, cb) in enumerate(zip(a["calls"], b["calls"])):
        if ca != cb:
            diff = sorted(k for k in set(ca) | set(cb) if ca.get(k) != cb.get(k))
            print(f"first difference at call {i} ({ca['kind']}): {diff}")
            sys.exit(1)
    if a["steps"] != b["steps"]:
        print("world digests differ:", a["steps"], b["steps"])
        sys.exit(1)
    if len(a["calls"]) != len(b["calls"]):
        sys.exit(1)
    print(f"identical: {len(a['calls'])} calls {a['counts']}, {len(a['steps'])} world steps")


def cmd_capture(args) -> None:
    world = _open_world(args)
    out_dir = Path(args.out_dir).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)
    state = {"ice": 0, "mask": 0, "graph": 0}
    real_build = _glacier_rust.build_march_graph
    real_step_ice = _glacier_rust.step_ice
    real_mask = _glacier_rust.connected_ocean_mask
    first, stop = args.first, args.first + args.count

    def build(graph, step_m, neighbor_idx=None):
        if state["graph"] == 0 and neighbor_idx is not None:
            np.savez(
                out_dir / "graph.npz", indptr=graph.indptr, indices=graph.indices, data=graph.data,
                shape=np.array(graph.shape), step_m=np.array(step_m), neighbor_idx=neighbor_idx,
            )
            state["graph"] = 1
        return real_build(graph, step_m, neighbor_idx)

    def step_ice(rust_graph, area_m2, elevation, prior_deflection_m, sea_level_m, prev_depth, climate,
                 mobile_cover_m, is_ocean, years, margin_hint_m, dijkstra_limit_m, **kw):
        k = state["ice"]
        state["ice"] += 1
        if state["graph"] and first <= k < stop:
            arrays = dict(
                area_m2=area_m2, elevation=elevation, prior_deflection_m=prior_deflection_m,
                prev_depth=prev_depth, mobile_cover_m=mobile_cover_m, is_ocean=is_ocean,
                sea_level_m=np.array(sea_level_m), years=np.array(years),
            )
            for name in CLIMATE_ARRAYS:
                value = getattr(climate, name)
                if value is not None:
                    arrays[name] = value
            if margin_hint_m is not None:
                arrays["margin_hint_m"] = margin_hint_m
            if dijkstra_limit_m is not None:
                arrays["dijkstra_limit_m"] = np.array(dijkstra_limit_m)
            np.savez(out_dir / f"step_ice_{k:04d}.npz", **arrays)
        return real_step_ice(rust_graph, area_m2, elevation, prior_deflection_m, sea_level_m, prev_depth,
                             climate, mobile_cover_m, is_ocean, years, margin_hint_m, dijkstra_limit_m, **kw)

    def mask(elevation, sea_level_m, neighbor_idx, **kw):
        if kw.get("rust_graph") is not None:
            k = state["mask"]
            state["mask"] += 1
            prior = kw.get("prior_ocean")
            np.savez(
                out_dir / f"mask_{k:04d}.npz", elevation=elevation, sea_level_m=np.array(sea_level_m),
                areas_m2=kw.get("areas_m2"), prior_ocean=prior if prior is not None else np.zeros(0, bool),
                enclosed=np.array([kw["enclosed_min_area_km2"], kw["enclosed_keep_area_km2"], kw["planet_radius_km"]]),
            )
        return real_mask(elevation, sea_level_m, neighbor_idx, **kw)

    _glacier_rust.build_march_graph = build
    _glacier_rust.step_ice = step_ice
    _glacier_rust.connected_ocean_mask = mask
    for _ in range(args.warmup):
        world_mod.step_world(world, args.step_years)
    state["ice"] = state["mask"] = 0
    state["graph"] = 0
    world_mod.step_world(world, args.step_years)
    print(json.dumps({"step_ice_calls": state["ice"], "mask_calls": state["mask"], "dir": str(out_dir)}))


def _march_graph(capture: Path):
    from scipy.sparse import csr_matrix

    g = np.load(capture / "graph.npz")
    graph = csr_matrix((g["data"], g["indices"], g["indptr"]), shape=tuple(g["shape"]))
    return _glacier_rust.build_march_graph(graph, float(g["step_m"]), g["neighbor_idx"]), g["neighbor_idx"]


def _bench_step_ice(capture: Path, repeat: int) -> list[dict]:
    from app.hydroclimate import ice_sheet

    rust_graph, _ = _march_graph(capture)
    rows = []
    for path in sorted(capture.glob("step_ice_*.npz")):
        z = np.load(path)
        climate = ice_sheet.SurfaceClimate(
            z["precipitation_mm"], z["temperature_c"], z["seasonal_amplitude_c"],
            z["temperature_c"] < 0.0,
            frictional_heat_w_m2=z["frictional_heat_w_m2"] if "frictional_heat_w_m2" in z else None,
            dry_snow_mm=z["dry_snow_mm"] if "dry_snow_mm" in z else None,
            bed_frozen_snow_mm=z["bed_frozen_snow_mm"] if "bed_frozen_snow_mm" in z else None,
        )
        times = []
        digest = None
        for _ in range(repeat):
            start = time.perf_counter()
            depth, melt_m, ice = _glacier_rust.step_ice(
                rust_graph, z["area_m2"], z["elevation"], z["prior_deflection_m"], float(z["sea_level_m"]),
                z["prev_depth"], climate, z["mobile_cover_m"], z["is_ocean"], float(z["years"]),
                z["margin_hint_m"] if "margin_hint_m" in z else None,
                float(z["dijkstra_limit_m"]) if "dijkstra_limit_m" in z else None,
                body_cls=ice_sheet.BodyBalance, ledger_cls=ice_sheet.IceLedger,
                frozen_cls=ice_sheet.FrozenPrecipitation, ice_step_cls=ice_sheet.IceStep,
            )
            times.append(time.perf_counter() - start)
            this = _ice_digest(depth, melt_m, ice)
            if digest is not None and this != digest:
                raise SystemExit(f"{path.name}: repeat gave a different result")
            digest = this
        rows.append({"call": path.stem, "best_ms": round(1e3 * min(times), 3),
                     "median_ms": round(1e3 * statistics.median(times), 3), "digest": digest})
    return rows


def _bench_masks(capture: Path, repeat: int) -> dict:
    paths = sorted(capture.glob("mask_*.npz"))
    if not paths:
        return {}
    calls = [dict(np.load(p)) for p in paths]
    totals = []
    digests = None
    for _ in range(repeat):
        rust_graph, neighbor_idx = _march_graph(capture)
        out = []
        start = time.perf_counter()
        for c in calls:
            prior = c["prior_ocean"] if c["prior_ocean"].size else None
            out.append(_glacier_rust.connected_ocean_mask(
                c["elevation"], float(c["sea_level_m"]), neighbor_idx, areas_m2=c["areas_m2"],
                prior_ocean=prior, enclosed_min_area_km2=float(c["enclosed"][0]),
                enclosed_keep_area_km2=float(c["enclosed"][1]), planet_radius_km=float(c["enclosed"][2]),
                rust_graph=rust_graph,
            ))
        totals.append(time.perf_counter() - start)
        this = [_hash(m) for m in out]
        if digests is not None and this != digests:
            raise SystemExit("ocean-mask repeat gave a different result")
        digests = this
    changed = [int(np.count_nonzero(
        (a["elevation"] <= a["sea_level_m"]) != (b["elevation"] <= b["sea_level_m"])
    )) for a, b in zip(calls, calls[1:])]
    return {
        "calls": len(calls),
        "best_ms_per_call": round(1e3 * min(totals) / len(calls), 4),
        "median_ms_per_call": round(1e3 * statistics.median(totals) / len(calls), 4),
        "below_changed_per_call": {
            "zero": sum(c == 0 for c in changed), "max": max(changed, default=0),
            "mean": round(statistics.fmean(changed), 2) if changed else 0.0,
        },
        "digest": _hash(np.array([int(d, 16) for d in digests], dtype=np.uint64)),
    }


def cmd_bench(args) -> None:
    capture = Path(args.capture_dir).expanduser()
    result = {"step_ice": _bench_step_ice(capture, args.repeat), "ocean_mask": _bench_masks(capture, args.repeat)}
    if args.out:
        Path(args.out).write_text(json.dumps(result, indent=1))
    for row in result["step_ice"]:
        print(f"{row['call']}: best {row['best_ms']} ms, median {row['median_ms']} ms")
    print("ocean_mask:", json.dumps(result["ocean_mask"]))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("digest", "capture"):
        p = sub.add_parser(name)
        p.add_argument("--load")
        p.add_argument("--seed", type=int, default=0)
        p.add_argument("--node-density", type=float, default=4.0)
        p.add_argument("--climate-density", type=float, default=4.0)
        p.add_argument("--fluid-density", type=float, default=2.0)
        p.add_argument("--wind-model", default="diagnostic", choices=("diagnostic", "cfd"))
        p.add_argument("--step-years", type=float, default=100_000.0)
    sub.choices["digest"].add_argument("--steps", type=int, default=1)
    sub.choices["digest"].add_argument("--out", required=True)
    cap = sub.choices["capture"]
    cap.add_argument("--warmup", type=int, default=0, help="unrecorded steps before the captured one")
    cap.add_argument("--first", type=int, default=40)
    cap.add_argument("--count", type=int, default=8)
    cap.add_argument("--out-dir", required=True)
    cmp_p = sub.add_parser("compare")
    cmp_p.add_argument("a")
    cmp_p.add_argument("b")
    bench = sub.add_parser("bench")
    bench.add_argument("--capture-dir", required=True)
    bench.add_argument("--repeat", type=int, default=5)
    bench.add_argument("--out")
    args = ap.parse_args()
    {"digest": cmd_digest, "compare": cmd_compare, "capture": cmd_capture, "bench": cmd_bench}[args.cmd](args)


if __name__ == "__main__":
    main()
