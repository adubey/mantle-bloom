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
For audit-free timing profiles, also set `MANTLE_BLOOM_ICE_AUDIT=0`; the default keeps
non-causal and settled-edge audit counters enabled.
CLS density experiments may set `MANTLE_BLOOM_ICE_SPARSE_THRESHOLD` to a finite fraction in
`[0, 1]`; the benchmark JSON records the effective value (default `0.75`).

Timing JSONs from different revisions of this harness are not directly comparable. Use the
same harness revision for both baseline and candidate (select the baseline backend with
`MANTLE_BLOOM_BACKEND`) so capture digests and timing boundaries match.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, is_dataclass
import hashlib
import json
import math
import os
import statistics
import struct
import subprocess
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, os.environ.get(
    "MANTLE_BLOOM_BACKEND", str(Path(__file__).resolve().parents[2] / "backend")
))

import numpy as np  # noqa: E402

from app import persistence  # noqa: E402
from app import world as world_mod  # noqa: E402
from app.hydroclimate import _glacier_rust, hydrology  # noqa: E402

CLIMATE_ARRAYS = (
    "precipitation_mm", "temperature_c", "seasonal_amplitude_c", "frictional_heat_w_m2",
    "dry_snow_mm", "bed_frozen_snow_mm",
)
ICE_STEP_FIELDS = (
    "thickness", "covered", "warm_based", "balance_flux_m3_per_yr", "sliding_speed_m_per_yr",
    "calved_m3", "ice_release_depth_m", "surface_melt_depth_m", "bare_snowmelt_depth_m",
)


def _build_identity(arm: str | None) -> dict:
    """Identify the loaded extension and fail closed when an experimental arm is unavailable."""
    if arm is not None:
        os.environ["MANTLE_BLOOM_ICE_ARM"] = arm
    rust = _glacier_rust._rust
    capabilities = getattr(rust, "glacier_experiment_capabilities", None)
    if capabilities is None:
        if arm is not None or os.environ.get("MANTLE_BLOOM_ICE_ARM") is not None:
            raise SystemExit("loaded Rust extension does not support glacier arm selection")
        supported, selected, version = [], "baseline", None
    else:
        try:
            supported, selected, version = capabilities()
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
        if arm is not None and (arm not in supported or selected != arm):
            raise SystemExit(f"loaded Rust extension did not select requested arm {arm}")
    extension = Path(rust.__file__).resolve()
    backend = Path(world_mod.__file__).resolve().parents[1]
    revision = subprocess.run(
        ["git", "-C", str(backend), "rev-parse", "HEAD"], capture_output=True, text=True, check=False,
    )
    repo_root = subprocess.run(
        ["git", "-C", str(backend), "rev-parse", "--show-toplevel"],
        capture_output=True, text=True, check=False,
    )
    dirty = subprocess.run(
        ["git", "-C", repo_root.stdout.strip(), "status", "--porcelain", "--",
         str(backend.resolve().relative_to(Path(repo_root.stdout.strip()).resolve()))],
        capture_output=True, text=True, check=False,
    )
    rust_root = backend / "rust"
    source_hash = hashlib.sha256()
    for path in sorted((rust_root / "src").rglob("*.rs")) + [rust_root / "Cargo.toml", rust_root / "Cargo.lock"]:
        source_hash.update(str(path.relative_to(rust_root)).encode())
        source_hash.update(bytes.fromhex(_file_sha256(path)))
    return {
        "source_revision": revision.stdout.strip() if revision.returncode == 0 else None,
        "backend_dirty": bool(dirty.stdout.strip()) if dirty.returncode == 0 else None,
        "rust_source_tree_sha256": source_hash.hexdigest(),
        "extension_sha256": _file_sha256(extension),
        "build_configuration": {
            "cargo_profile": os.environ.get("MANTLE_BLOOM_CARGO_PROFILE", "release (bin/build_rust.py)"),
            "rustflags": os.environ.get("RUSTFLAGS"),
            "cargo_target_triple": os.environ.get("CARGO_BUILD_TARGET"),
        },
        "package_version": version, "supported_arms": list(supported), "selected_arm": selected,
    }


def _hash(value) -> str:
    arr = np.ascontiguousarray(value)
    h = hashlib.sha256(str((arr.dtype.str, arr.shape)).encode())
    h.update(arr.tobytes())
    return h.hexdigest()


def _verify_expected_build(build: dict, args) -> None:
    expected_arm = getattr(args, "expect_arm", None)
    expected_sha = getattr(args, "expect_extension_sha256", None)
    if expected_arm is not None and build["selected_arm"] != expected_arm:
        raise SystemExit(
            f"loaded arm {build['selected_arm']!r} does not match expected {expected_arm!r}"
        )
    if expected_sha is not None and build["extension_sha256"] != expected_sha:
        raise SystemExit("loaded Rust extension does not match expected SHA-256")


def _file_sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _sparse_density_threshold() -> float:
    raw = os.environ.get("MANTLE_BLOOM_ICE_SPARSE_THRESHOLD", "0.75")
    if raw != raw.strip() or "_" in raw:
        return 0.75
    try:
        threshold = float(raw)
    except ValueError:
        return 0.75
    return threshold if math.isfinite(threshold) and 0.0 <= threshold <= 1.0 else 0.75


def _profile_run_identity(build: dict, run_kind: str, capture_identity: str) -> dict:
    return {
        "run_id": uuid.uuid4().hex,
        "run_kind": run_kind,
        "source_revision": build["source_revision"],
        "rust_source_tree_sha256": build["rust_source_tree_sha256"],
        "extension_sha256": build["extension_sha256"],
        "selected_arm": build["selected_arm"],
        "capture_identity": capture_identity,
    }


def _emit_profile_run_marker(profile_run: dict, enabled: bool) -> None:
    if enabled:
        print("MANTLE_BLOOM_ISSUE1303_PROFILE_RUN " + json.dumps(profile_run, sort_keys=True),
              file=sys.stderr, flush=True)


def _emit_profile_call_marker(profile_run: dict | None, stage: str, index: int) -> None:
    if profile_run is not None:
        print(
            f"MANTLE_BLOOM_ISSUE1303_STEP_{stage} run_id={profile_run['run_id']} index={index}",
            file=sys.stderr,
            flush=True,
        )


def _float_hex(value: float) -> str:
    return struct.pack(">d", float(value)).hex()


def _ice_digest(depth, melt_m, ice) -> dict:
    out = {"depth": _hash(depth), "melt_m": _hash(melt_m)}
    out.update({name: _hash(getattr(ice, name)) for name in ICE_STEP_FIELDS})
    out["ledger"] = {k: (_float_hex(v) if isinstance(v, float) else v) for k, v in vars(ice.ledger).items()}
    out["frozen"] = {k: _float_hex(v) for k, v in vars(ice.frozen_precipitation).items()}
    for name in ("abrasion_depth_m", "raw_abrasion_depth_m"):
        value = getattr(ice, name, None)
        if value is not None:
            out[name] = _hash(value)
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
        "glacier_water_account_m3": (
            None if world.glacier_water_account_m3 is None else _float_hex(world.glacier_water_account_m3)
        ),
        **{
            name: _hash(np.concatenate([np.asarray(p.collect(name), dtype=float) for p in world.plates]))
            for name in fields
        },
    }


def _controls(world, args) -> dict:
    from app.hydroclimate import ice_sheet

    opening = Path(args.load).expanduser() if args.load else None
    return {
        "simulate_glacier_march": world.simulate_glacier_march,
        "march_glaciers": hydrology.MARCH_GLACIERS,
        "glacier_stop_mode": world.glacier_stop_mode,
        "glacier_max_substeps": world.glacier_max_substeps,
        "glacier_step_years": world.glacier_step_years,
        "march_cost": asdict(ice_sheet.MARCH_COST),
        "node_density": world.node_density, "climate_density": world.climate_density,
        "fluid_density": world.fluid_density, "wind_model": world.wind_model,
        "step_years": args.step_years,
        "opening_sha256": _file_sha256(opening) if opening else None,
    }


def _ledger_digest(fields) -> dict:
    names = ("land_water_ledger", "glacier_water_ledger", "lake_water_ledger", "river_water_ledger",
             "glacier_meltwater_ledger", "bare_snowmelt_ledger")
    def encode(value):
        if is_dataclass(value):
            return {key: encode(item) for key, item in vars(value).items()}
        if isinstance(value, (float, np.floating)):
            return _float_hex(value)
        return value

    return {name: encode(getattr(fields, name, None)) for name in names}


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


def _open_world_without_ice_profile(args):
    """Keep seed-time glacier solves outside the measured digest profile stream."""
    variable = "MANTLE_BLOOM_ICE_PROFILE"
    previous = os.environ.get(variable)
    os.environ[variable] = "0"
    try:
        return _open_world(args)
    finally:
        if previous is None:
            os.environ.pop(variable, None)
        else:
            os.environ[variable] = previous


def cmd_inspect(args) -> None:
    """Record opening geometry and controls before running or tuning an experiment."""
    from app.elevation_lines import line_spacing_rad
    from app.plates import collect_all_accounting_areas_m2

    world = _open_world_without_ice_profile(args)
    depth = np.concatenate([np.asarray(p.collect("glacier_depth"), dtype=float) for p in world.plates])
    area = collect_all_accounting_areas_m2(world.plates, line_spacing_rad(world.node_density))
    result = {
        "build": _build_identity(None), "controls": _controls(world, args),
        "seed": world.seed, "elapsed_years": world.elapsed_years, "nodes": len(depth),
        "opening_ice_m3": float(np.dot(depth, area)),
        "positive_ice_area_m2": float(area[depth > 0.0].sum()),
        "visible_ice_area_m2": float(area[depth >= hydrology.GLACIER_VISIBLE_DEPTH_M].sum()),
    }
    Path(args.out).write_text(json.dumps(result, indent=2))
    print(json.dumps({key: value for key, value in result.items() if key not in ("build", "controls")}))


def cmd_digest(args) -> None:
    from app.hydroclimate import ice_sheet

    build = _build_identity(getattr(args, "arm", None))
    _verify_expected_build(build, args)
    world = _open_world_without_ice_profile(args)
    controls = _controls(world, args)
    capture_identity = hashlib.sha256(json.dumps(
        {"kind": "digest", "controls": controls, "steps": args.steps,
         "timing_only": args.timing_only, "seed": getattr(args, "seed", None)},
        sort_keys=True, separators=(",", ":"),
    ).encode()).hexdigest()
    profile_enabled = os.environ.get("MANTLE_BLOOM_ICE_PROFILE") == "1"
    profile_run = _profile_run_identity(build, "digest", capture_identity) if profile_enabled else None
    _emit_profile_run_marker(profile_run, profile_enabled)
    calls: list[dict] = []
    real_step_ice = _glacier_rust.step_ice
    real_mask = _glacier_rust.connected_ocean_mask
    real_sea = hydrology._march_sea_level
    real_march = hydrology._march_glacier
    real_hydrology = hydrology.compute_hydrology
    timings = []
    world_step_timings = []
    hydrology_timings = []
    march_logs = []
    profile_call_index = 0

    def step_ice(*a, **kw):
        nonlocal profile_call_index
        call_index = profile_call_index
        profile_call_index += 1
        _emit_profile_call_marker(profile_run, "START", call_index)
        depth, melt_m, ice = real_step_ice(*a, **kw)
        if not args.timing_only:
            calls.append({"kind": "step_ice", **_ice_digest(depth, melt_m, ice)})
        _emit_profile_call_marker(profile_run, "END", call_index)
        return depth, melt_m, ice

    def mask(*a, **kw):
        result = real_mask(*a, **kw)
        calls.append({"kind": "ocean_mask", "in": _hash(a[0]) + _float_hex(a[1]), "out": _hash(result)})
        return result

    def sea(*a, **kw):
        level, ocean = real_sea(*a, **kw)
        calls.append({"kind": "march_sea_level", "level": _float_hex(level), "ocean": _hash(ocean)})
        return level, ocean

    def march(*a, **kw):
        previous_log = ice_sheet.MARCH_LOG[-1] if ice_sheet.MARCH_LOG else None
        wall_start = time.perf_counter()
        cpu_start = time.process_time()
        depth, melt_m, ice = real_march(*a, **kw)
        timings.append({"wall_seconds": time.perf_counter() - wall_start,
                        "cpu_seconds": time.process_time() - cpu_start})
        if ice_sheet.MARCH_LOG and ice_sheet.MARCH_LOG[-1] is not previous_log:
            march_logs.append(dict(ice_sheet.MARCH_LOG[-1]))
        if not args.timing_only:
            calls.append({"kind": "march_glacier", **_ice_digest(depth, melt_m, ice)})
        return depth, melt_m, ice

    def compute_hydrology(*a, **kw):
        wall_start = time.perf_counter()
        cpu_start = time.process_time()
        fields = real_hydrology(*a, **kw)
        hydrology_timings.append({"wall_seconds": time.perf_counter() - wall_start,
                                  "cpu_seconds": time.process_time() - cpu_start})
        if not args.timing_only:
            calls.append({"kind": "hydrology_ledgers", **_ledger_digest(fields)})
        return fields

    if not args.timing_only or profile_enabled:
        _glacier_rust.step_ice = step_ice
    if not args.timing_only:
        _glacier_rust.connected_ocean_mask = mask
        hydrology._march_sea_level = sea
    hydrology.compute_hydrology = compute_hydrology
    hydrology._march_glacier = march
    steps = []
    load_average_before = list(os.getloadavg()) if hasattr(os, "getloadavg") else None
    start = time.perf_counter()
    try:
        for _ in range(args.steps):
            wall_start = time.perf_counter()
            cpu_start = time.process_time()
            world_mod.step_world(world, args.step_years)
            world_step_timings.append({"wall_seconds": time.perf_counter() - wall_start,
                                       "cpu_seconds": time.process_time() - cpu_start})
            if not args.timing_only:
                steps.append(_world_digest(world))
    finally:
        _glacier_rust.step_ice = real_step_ice
        _glacier_rust.connected_ocean_mask = real_mask
        hydrology._march_sea_level = real_sea
        hydrology._march_glacier = real_march
        hydrology.compute_hydrology = real_hydrology
    result = {
        "build": build,
        "controls": controls,
        "runtime": {
            "profile_enabled": profile_enabled,
            "audit_enabled": (profile_enabled
                              and os.environ.get("MANTLE_BLOOM_ICE_AUDIT", "1") != "0"),
            "rayon_num_threads": os.environ.get("RAYON_NUM_THREADS"),
            "load_average_before": load_average_before,
            "profile_call_count": profile_call_index,
            "timing_only": args.timing_only,
            "sparse_density_threshold": (
                _sparse_density_threshold()
                if build["selected_arm"] in ("CLS", "CLSR") else None
            ),
        },
        "capture_identity": capture_identity,
        "profile_run": profile_run,
        "march_timings": timings,
        "world_step_timings": world_step_timings,
        "hydrology_timings": hydrology_timings,
        "march_logs": march_logs,
        "seconds": round(time.perf_counter() - start, 2),
        "counts": {k: sum(c["kind"] == k for c in calls) for k in (
            "step_ice", "ocean_mask", "march_sea_level", "march_glacier", "hydrology_ledgers")},
        "steps": steps,
        "calls": calls,
    }
    Path(args.out).write_text(json.dumps(result, indent=0))
    print(json.dumps({k: result[k] for k in ("seconds", "counts", "march_timings")}))


def cmd_compare(args) -> None:
    a = json.loads(Path(args.a).read_text())
    b = json.loads(Path(args.b).read_text())
    if "step_ice" in a and "step_ice" in b:
        _compare_benchmarks(a, b)
        return
    if "calls" not in a or "calls" not in b:
        raise SystemExit("incompatible or unsupported digest schemas")
    if not a["calls"] or not b["calls"] or not a.get("steps") or not b.get("steps"):
        raise SystemExit("world comparison requires nonempty digest runs")
    for result in (a, b):
        counts = {kind: sum(call["kind"] == kind for call in result["calls"]) for kind in result["counts"]}
        if counts != result["counts"] or not {call["kind"] for call in result["calls"]} <= set(counts):
            raise SystemExit("world digest call counts are inconsistent")
    if a["counts"] != b["counts"]:
        raise SystemExit("world digest call counts differ")
    if a.get("controls") != b.get("controls"):
        raise SystemExit("effective controls differ")
    if a.get("march_logs") != b.get("march_logs"):
        raise SystemExit("march diagnostics differ")
    _require_distinct_builds(a.get("build"), b.get("build"), "world digests")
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


def _compare_benchmarks(a: dict, b: dict) -> None:
    def numerical(result):
        rows = [(row["call"], row["digest"]) for row in result["step_ice"]]
        mask = result["ocean_mask"]
        return rows, (mask.get("calls"), mask.get("digest"))

    _require_distinct_builds(a.get("build"), b.get("build"), "kernel replays")
    if (a.get("controls") != b.get("controls")
            or not a.get("capture_identity")
            or a.get("capture_identity") != b.get("capture_identity")
            or not a["step_ice"] or numerical(a) != numerical(b)):
        raise SystemExit("kernel call identities, counts, or digests differ")
    print(f"identical: {len(a['step_ice'])} kernel calls")


def _require_distinct_builds(build_a: dict | None, build_b: dict | None, label: str) -> None:
    if not isinstance(build_a, dict) or not isinstance(build_b, dict):
        raise SystemExit(f"{label} require build identities for both arms")
    arm_a, arm_b = build_a.get("selected_arm"), build_b.get("selected_arm")
    hash_a, hash_b = build_a.get("extension_sha256"), build_b.get("extension_sha256")
    if not arm_a or not arm_b or not hash_a or not hash_b:
        raise SystemExit(f"{label} require selected arms and extension hashes")
    if arm_a == arm_b:
        raise SystemExit(f"{label} loaded the same implementation for both arms")
    if hash_a == hash_b:
        supported_a = set(build_a.get("supported_arms", []))
        supported_b = set(build_b.get("supported_arms", []))
        if not {arm_a, arm_b} <= supported_a & supported_b:
            raise SystemExit(f"{label} share an extension that does not advertise both arms")


def _capture_windows(args) -> list[tuple[int, int]]:
    try:
        requested = getattr(args, "window", None)
        windows = [tuple(map(int, value.split(":"))) for value in requested] if requested else [(args.first, args.count)]
        if any(len(window) != 2 or window[0] < 0 or window[1] <= 0 for window in windows):
            raise ValueError
        windows.sort()
        if any(first + count > next_first for (first, count), (next_first, _) in zip(windows, windows[1:])):
            raise ValueError
        return windows
    except (ValueError, TypeError):
        raise SystemExit("windows must be nonoverlapping FIRST:COUNT pairs with first >= 0 and count > 0") from None


def cmd_capture(args) -> None:
    windows = _capture_windows(args)
    if args.warmup < 0:
        raise SystemExit("warmup must be nonnegative")
    world = _open_world(args)
    controls = _controls(world, args)
    build_identity = _build_identity(None)
    _verify_expected_build(build_identity, args)
    out_dir = Path(args.out_dir).expanduser()
    out_dir.mkdir(parents=True, exist_ok=False)
    state = {"ice": 0, "mask": 0, "graph": 0, "recording": False}
    real_build = _glacier_rust.build_march_graph
    real_step_ice = _glacier_rust.step_ice
    real_mask = _glacier_rust.connected_ocean_mask

    def build(graph, step_m, neighbor_idx=None):
        if state["recording"] and state["graph"] == 0 and neighbor_idx is not None:
            np.savez(
                out_dir / "graph.npz", indptr=graph.indptr, indices=graph.indices, data=graph.data,
                shape=np.array(graph.shape), step_m=np.array(step_m), neighbor_idx=neighbor_idx,
            )
            state["graph"] = 1
        return real_build(graph, step_m, neighbor_idx)

    def step_ice(rust_graph, area_m2, elevation, prior_deflection_m, sea_level_m, prev_depth, climate,
                 mobile_cover_m, is_ocean, years, margin_hint_m, dijkstra_limit_m, **kw):
        k = state["ice"]
        if state["recording"]:
            state["ice"] += 1
        if state["recording"] and state["graph"] and any(first <= k < first + count for first, count in windows):
            arrays = dict(
                area_m2=area_m2, elevation=elevation, prior_deflection_m=prior_deflection_m,
                prev_depth=prev_depth, mobile_cover_m=mobile_cover_m, is_ocean=is_ocean,
                sea_level_m=np.array(sea_level_m), years=np.array(years),
                ice_contrast=np.array(getattr(climate, "ice_contrast", 1.0)),
                gravity_m_s2=np.array(kw.get("gravity_m_s2", 9.81)),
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
        if state["recording"] and kw.get("rust_graph") is not None:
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
    try:
        for _ in range(args.warmup):
            world_mod.step_world(world, args.step_years)
        state["recording"] = True
        world_mod.step_world(world, args.step_years)
    finally:
        _glacier_rust.build_march_graph = real_build
        _glacier_rust.step_ice = real_step_ice
        _glacier_rust.connected_ocean_mask = real_mask
    captured = sorted(out_dir.glob("step_ice_*.npz"))
    expected_count = sum(count for _, count in windows)
    if not state["graph"] or len(captured) != expected_count:
        raise SystemExit(
            f"incomplete capture: graph={state['graph']}, step_ice_calls={state['ice']}, "
            f"captured={len(captured)}, expected={expected_count}"
        )
    files = [out_dir / "graph.npz", *captured, *sorted(out_dir.glob("mask_*.npz"))]
    (out_dir / "manifest.json").write_text(json.dumps({
        "windows": windows, "step_ice_calls": state["ice"],
        "mask_calls": state["mask"], "warmup_steps": args.warmup,
        "step_years": args.step_years, "controls": controls, "build": build_identity,
        "sha256": {path.name: _file_sha256(path) for path in files},
    }, indent=2))
    print(json.dumps({"step_ice_calls": state["ice"], "mask_calls": state["mask"], "dir": str(out_dir)}))


def _march_graph(capture: Path):
    from scipy.sparse import csr_matrix

    g = np.load(capture / "graph.npz")
    graph = csr_matrix((g["data"], g["indices"], g["indptr"]), shape=tuple(g["shape"]))
    return _glacier_rust.build_march_graph(graph, float(g["step_m"]), g["neighbor_idx"]), g["neighbor_idx"]


def _bench_step_ice(capture: Path, repeat: int, profile_run: dict | None = None) -> list[dict]:
    from app.hydroclimate import ice_sheet

    rust_graph, _ = _march_graph(capture)
    rows = []
    for path in sorted(capture.glob("step_ice_*.npz")):
        with np.load(path) as data:
            z = dict(data)
        climate = ice_sheet.SurfaceClimate(
            z["precipitation_mm"], z["temperature_c"], z["seasonal_amplitude_c"],
            z["temperature_c"] < 0.0,
            frictional_heat_w_m2=z["frictional_heat_w_m2"] if "frictional_heat_w_m2" in z else None,
            dry_snow_mm=z["dry_snow_mm"] if "dry_snow_mm" in z else None,
            bed_frozen_snow_mm=z["bed_frozen_snow_mm"] if "bed_frozen_snow_mm" in z else None,
            ice_contrast=float(z["ice_contrast"]),
        )
        call_args = (
            rust_graph, z["area_m2"], z["elevation"], z["prior_deflection_m"], float(z["sea_level_m"]),
            z["prev_depth"], climate, z["mobile_cover_m"], z["is_ocean"], float(z["years"]),
            z.get("margin_hint_m"),
            float(z["dijkstra_limit_m"]) if "dijkstra_limit_m" in z else None,
        )
        call_kwargs = dict(
            body_cls=ice_sheet.BodyBalance, ledger_cls=ice_sheet.IceLedger,
            frozen_cls=ice_sheet.FrozenPrecipitation, ice_step_cls=ice_sheet.IceStep,
            gravity_m_s2=float(z["gravity_m_s2"]),
        )
        times = []
        cpu_times = []
        digest = None
        for repeat_index in range(repeat):
            profile_call_index = len(rows) * repeat + repeat_index
            _emit_profile_call_marker(profile_run, "START", profile_call_index)
            start = time.perf_counter()
            cpu_start = time.process_time()
            depth, melt_m, ice = _glacier_rust.step_ice(*call_args, **call_kwargs)
            _emit_profile_call_marker(profile_run, "END", profile_call_index)
            cpu_times.append(time.process_time() - cpu_start)
            times.append(time.perf_counter() - start)
            this = _ice_digest(depth, melt_m, ice)
            if digest is not None and this != digest:
                raise SystemExit(f"{path.name}: repeat gave a different result")
            digest = this
        rows.append({"call": path.stem, "best_ms": round(1e3 * min(times), 3),
                     "median_ms": round(1e3 * statistics.median(times), 3),
                     "median_cpu_ms": round(1e3 * statistics.median(cpu_times), 3), "digest": digest})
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
        "digest": hashlib.sha256("".join(digests).encode("ascii")).hexdigest(),
    }


def cmd_bench(args) -> None:
    build = _build_identity(getattr(args, "arm", None))
    _verify_expected_build(build, args)
    capture = Path(args.capture_dir).expanduser()
    if args.repeat < 1 or not (capture / "graph.npz").is_file() or not list(capture.glob("step_ice_*.npz")):
        raise SystemExit("benchmark requires a graph, at least one step_ice capture, and a positive repeat count")
    manifest_path = capture / "manifest.json"
    if not manifest_path.is_file():
        raise SystemExit("benchmark requires a capture manifest")
    manifest = json.loads(manifest_path.read_text())
    windows = manifest["windows"]
    if (not windows or any(len(window) != 2 or not all(type(value) is int for value in window)
                           or window[0] < 0 or window[1] <= 0 for window in windows)
            or windows != sorted(windows)
            or any(first + count > next_first for (first, count), (next_first, _) in zip(windows, windows[1:]))):
        raise SystemExit("capture manifest contains invalid windows")
    expected = [f"step_ice_{i:04d}.npz" for first, count in windows for i in range(first, first + count)]
    if sorted(path.name for path in capture.glob("step_ice_*.npz")) != expected:
        raise SystemExit("capture files do not match the manifest")
    if windows[-1][0] + windows[-1][1] > manifest.get("step_ice_calls", 0):
        raise SystemExit("capture window extends beyond the recorded call count")
    expected_masks = [f"mask_{i:04d}.npz" for i in range(manifest["mask_calls"])]
    if sorted(path.name for path in capture.glob("mask_*.npz")) != expected_masks:
        raise SystemExit("mask capture files do not match the manifest")
    expected_files = {"graph.npz", *expected, *expected_masks}
    checksums = manifest.get("sha256", {})
    if set(checksums) != expected_files or any(_file_sha256(capture / name) != checksums[name] for name in expected_files):
        raise SystemExit("capture checksums do not match the manifest")
    capture_identity = hashlib.sha256(json.dumps(
        {"windows": windows, "warmup_steps": manifest.get("warmup_steps"),
         "step_years": manifest.get("step_years"), "controls": manifest["controls"],
         "sha256": manifest["sha256"]}, sort_keys=True, separators=(",", ":")
    ).encode()).hexdigest()
    runtime = {
        "profile_enabled": os.environ.get("MANTLE_BLOOM_ICE_PROFILE") == "1",
        "audit_enabled": (os.environ.get("MANTLE_BLOOM_ICE_PROFILE") == "1"
                          and os.environ.get("MANTLE_BLOOM_ICE_AUDIT", "1") != "0"),
        "rayon_num_threads": os.environ.get("RAYON_NUM_THREADS"),
        "sparse_density_threshold": _sparse_density_threshold(),
    }
    profile_run = (
        _profile_run_identity(build, "bench", capture_identity)
        if runtime["profile_enabled"] else None
    )
    # This marker is written to the same stderr stream as the Rust body profiles. The
    # extractor checks it against the benchmark JSON to reject stale or cross-arm logs.
    _emit_profile_run_marker(profile_run, runtime["profile_enabled"])
    profile_call_count = len(expected) * args.repeat
    runtime["profile_call_count"] = profile_call_count
    result = {"build": build, "controls": manifest["controls"],
              "capture_identity": capture_identity,
              "capture_sha256": manifest["sha256"],
              "capture_warmup_steps": manifest.get("warmup_steps"),
              "runtime": runtime,
              "profile_run": profile_run,
              "repeat": args.repeat,
              "step_ice": _bench_step_ice(capture, args.repeat, profile_run),
              "ocean_mask": _bench_masks(capture, args.repeat)}
    if args.out:
        Path(args.out).write_text(json.dumps(result, indent=1))
    for row in result["step_ice"]:
        print(f"{row['call']}: best {row['best_ms']} ms, median {row['median_ms']} ms")
    print("ocean_mask:", json.dumps(result["ocean_mask"]))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("digest", "capture", "inspect"):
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
    sub.choices["digest"].add_argument("--arm")
    sub.choices["digest"].add_argument("--expect-arm")
    sub.choices["digest"].add_argument("--expect-extension-sha256")
    sub.choices["digest"].add_argument("--timing-only", action="store_true")
    sub.choices["inspect"].add_argument("--out", required=True)
    cap = sub.choices["capture"]
    cap.add_argument("--warmup", type=int, default=0, help="unrecorded steps before the captured one")
    cap.add_argument("--expect-arm")
    cap.add_argument("--expect-extension-sha256")
    cap.add_argument("--first", type=int, default=40)
    cap.add_argument("--count", type=int, default=8)
    cap.add_argument("--window", action="append", help="capture FIRST:COUNT; may be repeated for disjoint windows")
    cap.add_argument("--out-dir", required=True)
    cmp_p = sub.add_parser("compare")
    cmp_p.add_argument("a")
    cmp_p.add_argument("b")
    bench = sub.add_parser("bench")
    bench.add_argument("--capture-dir", required=True)
    bench.add_argument("--repeat", type=int, default=5)
    bench.add_argument("--arm")
    bench.add_argument("--expect-arm")
    bench.add_argument("--expect-extension-sha256")
    bench.add_argument("--out")
    args = ap.parse_args()
    {"digest": cmd_digest, "compare": cmd_compare, "capture": cmd_capture,
     "bench": cmd_bench, "inspect": cmd_inspect}[args.cmd](args)


if __name__ == "__main__":
    main()
