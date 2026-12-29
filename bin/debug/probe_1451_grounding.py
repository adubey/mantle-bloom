"""Reproducible four-world grounding and convergence probe for issue #1451.

Subcommands:
  bathymetry  Load-only area-weighted connected-ocean depth breakdown for all four saves.
  warm        Create a shared 10-day warmed `.bloom` state (for 997271774 / 910211954).
  run         Run one isolated arm with backend-origin checks and substep-1 observer.
  matrix      Run the full resumable baseline-vs-experiment matrix serially under compute_budget.
  compare     Aggregate completed arm JSON summaries into a compact report.

Backend isolation:
  Each worker runs in a fresh interpreter with `cwd` set to the target worktree, imports `app`
  and `mantle_bloom_rust` from `<cwd>/backend`, loads `_load_world_compat` from `<cwd>/bin/debug`,
  and fails closed if either module resolves outside `<cwd>/backend`.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import resource
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np

SHELF_DEPTH_CAP_M = 500.0
OLD_ELIGIBLE_DEPTH_CAP_M = 5000.0 * 917.0 / 1000.0  # ~4585 m
CAP_THRESH_M = 5000.0 * (1.0 - 1e-9)
DAY_YEARS = 1.0 / 365.25


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_finite_nonneg(name: str, arr: np.ndarray) -> None:
    arr = np.asarray(arr, dtype=float)
    if not np.all(np.isfinite(arr)):
        raise ValueError(f"{name} contains nonfinite values")
    if np.any(arr < 0.0):
        raise ValueError(f"{name} contains negative values")


def classify_bathymetry(
    water_depth_m: np.ndarray,
    is_ocean: np.ndarray,
    areas_m2: np.ndarray,
    lat_deg: np.ndarray,
    glacier_depth_m: np.ndarray,
) -> dict[str, Any]:
    """Compute mutually exclusive connected-ocean depth bins (area-weighted, km² and km³)."""
    wd = np.asarray(water_depth_m, dtype=float)
    ocean = np.asarray(is_ocean, dtype=bool)
    area = np.asarray(areas_m2, dtype=float)
    lat = np.asarray(lat_deg, dtype=float)
    gd = np.asarray(glacier_depth_m, dtype=float)
    check_finite_nonneg("water_depth_m", wd)
    check_finite_nonneg("areas_m2", area)
    check_finite_nonneg("glacier_depth_m", gd)

    bins = [
        ("0_200m", ocean & (wd >= 0.0) & (wd <= 200.0)),
        ("200_500m", ocean & (wd > 200.0) & (wd <= 500.0)),
        ("500_1000m", ocean & (wd > 500.0) & (wd <= 1000.0)),
        ("gt_1000m", ocean & (wd > 1000.0)),
    ]
    north = lat >= 60.0
    south = lat <= -60.0
    total_ocean_km2 = float(area[ocean].sum()) / 1e6
    out: dict[str, Any] = {"total_ocean_km2": total_ocean_km2, "bins": {}}
    bin_sum = 0.0
    for name, mask in bins:
        a_km2 = float(area[mask].sum()) / 1e6
        bin_sum += a_km2
        out["bins"][name] = {
            "global_area_km2": a_km2,
            "global_share": (a_km2 / total_ocean_km2) if total_ocean_km2 > 0.0 else 0.0,
            "north_polar_km2": float(area[mask & north].sum()) / 1e6,
            "south_polar_km2": float(area[mask & south].sum()) / 1e6,
            "glacier_vol_km3": float(np.dot(gd[mask], area[mask])) / 1e9,
        }
    out["removed_500_4585_km2"] = float(area[ocean & (wd > SHELF_DEPTH_CAP_M) & (wd <= OLD_ELIGIBLE_DEPTH_CAP_M)].sum()) / 1e6
    out["bin_area_residual_km2"] = bin_sum - total_ocean_km2
    return out


def summarize_field(
    glacier_depth_m: np.ndarray,
    thickness_m: np.ndarray,
    covered: np.ndarray,
    elevation_m: np.ndarray,
    deflection_m: np.ndarray,
    sea_level_m: float,
    is_ocean: np.ndarray,
    areas_m2: np.ndarray,
    lat_deg: np.ndarray,
    lon_deg: np.ndarray,
) -> dict[str, Any]:
    """Area-weighted ice summary using unloaded bed for grounding and shelf classification."""
    gd = np.asarray(glacier_depth_m, dtype=float)
    th = np.asarray(thickness_m, dtype=float)
    cov = np.asarray(covered, dtype=float)
    elev = np.asarray(elevation_m, dtype=float)
    defl = np.asarray(deflection_m, dtype=float)
    ocean = np.asarray(is_ocean, dtype=bool)
    area = np.asarray(areas_m2, dtype=float)
    lat = np.asarray(lat_deg, dtype=float)
    lon = np.asarray(lon_deg, dtype=float)
    check_finite_nonneg("glacier_depth_m", gd)
    check_finite_nonneg("thickness_m", th)
    check_finite_nonneg("covered", cov)
    check_finite_nonneg("areas_m2", area)

    unloaded_bed = elev - defl
    wd = np.where(ocean, np.maximum(sea_level_m - unloaded_bed, 0.0), 0.0)
    shelf = ocean & (wd > 0.0) & (wd <= SHELF_DEPTH_CAP_M)
    deep = ocean & (wd > SHELF_DEPTH_CAP_M)
    land = ~ocean
    grounded = ocean & (917.0 * gd > 1000.0 * wd)
    tropics = ocean & (np.abs(lat) <= 30.0)
    polar = ocean & (np.abs(lat) >= 60.0)
    antarctica = (lat <= -60.0) & (land | shelf)
    greenland = (lat >= 59.0) & (lat <= 84.0) & (lon >= -75.0) & (lon <= -10.0) & (land | shelf)
    at_cap = (gd > 0.0) & (th >= CAP_THRESH_M)

    def vol_km3(mask: np.ndarray) -> float:
        return float(np.dot(gd[mask], area[mask])) / 1e9

    return {
        "total_vol_km3": vol_km3(np.ones_like(ocean, dtype=bool)),
        "land_vol_km3": vol_km3(land),
        "shelf_vol_km3": vol_km3(shelf),
        "deep_ocean_vol_km3": vol_km3(deep),
        "deep_ocean_max_depth_m": float(gd[deep].max()) if np.any(deep) else 0.0,
        "deep_ocean_max_covered": float(cov[deep].max()) if np.any(deep) else 0.0,
        "ocean_grounded_vol_km3": vol_km3(grounded),
        "ocean_grounded_area_km2": float(area[grounded].sum()) / 1e6,
        "tropical_ocean_vol_km3": vol_km3(tropics),
        "tropical_deep_vol_km3": vol_km3(tropics & deep),
        "tropical_deep_area_km2": float(area[tropics & deep & (gd > 0.0)].sum()) / 1e6,
        "polar_shelf_grounded_covered_km2": float(np.dot(cov[polar & shelf & grounded], area[polar & shelf & grounded])) / 1e6,
        "polar_shelf_occupied_area_km2": float(area[polar & shelf & grounded & (gd > 0.0)].sum()) / 1e6,
        "antarctica_vol_km3": vol_km3(antarctica),
        "antarctica_shelf_grounded_km2": float(np.dot(cov[(lat <= -60.0) & shelf & grounded], area[(lat <= -60.0) & shelf & grounded])) / 1e6,
        "greenland_vol_km3": vol_km3(greenland),
        "max_thickness_m": float(th.max()) if len(th) else 0.0,
        "land_cap_nodes": int(np.count_nonzero(at_cap & land)),
        "ocean_cap_nodes": int(np.count_nonzero(at_cap & ocean)),
        "sea_level_m": float(sea_level_m),
    }


def _verify_backend_origin(expected_root: Path) -> dict[str, str]:
    import app
    import mantle_bloom_rust

    root = expected_root.resolve()
    backend = root / "backend"
    app_path = Path(app.__file__).resolve()
    rust_path = Path(mantle_bloom_rust.__file__).resolve()
    if not app_path.is_relative_to(backend):
        raise RuntimeError(f"app imported from wrong tree: {app_path} (expected under {backend})")
    if not rust_path.is_relative_to(backend):
        raise RuntimeError(f"mantle_bloom_rust imported from wrong tree: {rust_path} (expected under {backend})")
    return {"app_file": str(app_path), "rust_file": str(rust_path)}


def _load_compat_from_active_tree(root: Path):
    debug_dir = root / "bin" / "debug"
    if str(debug_dir) not in sys.path:
        sys.path.insert(0, str(debug_dir))
    probe_path = debug_dir / "probe_1263_glacier_approx.py"
    spec = importlib.util.spec_from_file_location("active_probe_1263", probe_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load {probe_path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod._load_world_compat


def _prepare_active_imports() -> tuple[Path, dict[str, str], Any]:
    root = Path.cwd().resolve()
    backend = str(root / "backend")
    if sys.path[0] != backend:
        sys.path.insert(0, backend)
    origins = _verify_backend_origin(root)
    load_compat = _load_compat_from_active_tree(root)
    _verify_backend_origin(root)
    return root, origins, load_compat


def _extract_lat_lon(points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    x, y, z = points[:, 0], points[:, 1], points[:, 2]
    lat = np.degrees(np.arcsin(np.clip(z, -1.0, 1.0)))
    lon = np.degrees(np.arctan2(y, x))
    return lat, lon


def _norm_residual(residual: float, terms: list[float]) -> float:
    denom = max(1.0, sum(abs(float(t)) for t in terms))
    return abs(float(residual)) / denom


def _cmd_bathymetry(args: argparse.Namespace) -> None:
    root, origins, load_compat = _prepare_active_imports()
    from app import lithosphere
    from app.hydroclimate import eustasy, hydrology

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    results: dict[str, Any] = {"origins_verified": True, "worlds": {}}
    for name, path_str in [("997", args.save_997), ("910", args.save_910), ("439", args.save_439), ("earth", args.earth)]:
        p = Path(path_str)
        raw = p.read_bytes()
        world = load_compat(raw)
        points, areas, elev, is_ocean = eustasy.world_surface_arrays(world) if hasattr(eustasy, "world_surface_arrays") else _world_arrays(world, hydrology, eustasy)
        gd = np.concatenate([pl.collect("glacier_depth") for pl in world.plates])
        defl = np.concatenate([pl.collect("ice_load_deflection_m") for pl in world.plates])
        unloaded_bed = elev - defl
        wd = lithosphere.floating_water_depth_m(unloaded_bed, world.sea_level_m, is_ocean)
        lat, _ = _extract_lat_lon(points)
        info = classify_bathymetry(wd, is_ocean, areas, lat, gd)
        info["sha256"] = hashlib.sha256(raw).hexdigest()
        info["elapsed_years"] = float(world.elapsed_years)
        info["sea_level_m"] = float(world.sea_level_m)
        info["node_count"] = int(len(points))
        results["worlds"][name] = info
    (out_dir / "bathymetry.json").write_text(json.dumps(results, indent=2))
    print(f"wrote {out_dir / 'bathymetry.json'}")


def _world_arrays(world, hydrology, eustasy):
    from app.elevation_lines import line_spacing_rad
    from app.plates import collect_all_accounting_areas_m2

    n = sum(p.node_count() for p in world.plates)
    fields = hydrology.compute_hydrology(world, np.zeros(n), np.zeros(n), years=0.0)
    areas = collect_all_accounting_areas_m2(world.plates, line_spacing_rad(world.node_density))
    elev = np.concatenate([p.collect("elevation") for p in world.plates])
    return fields.points, areas, elev, fields.is_ocean


def _cmd_warm(args: argparse.Namespace) -> None:
    root, origins, load_compat = _prepare_active_imports()
    from app import persistence
    from app import world as world_mod
    from app.hydroclimate import ice_sheet

    raw = Path(args.input).read_bytes()
    world = load_compat(raw)
    world.wind_model = "diagnostic"
    world.ice_ages_enabled = False
    world.ice_age_period_years = 0.0
    world.simulate_glacier_march = True
    world.glacier_stop_mode = "resolve"
    ice_sheet.MARCH_COST = ice_sheet.march_cost("d2")
    for _ in range(10):
        world_mod.step_world(world, DAY_YEARS)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    warm_path = out / "warm.bloom"
    data = persistence.save_exact_bytes(world)
    warm_path.write_bytes(data)
    meta = {
        "source_sha256": hashlib.sha256(raw).hexdigest(),
        "warm_sha256": hashlib.sha256(data).hexdigest(),
        "elapsed_years": float(world.elapsed_years),
        "sea_level_m": float(world.sea_level_m),
    }
    (out / "warm.json").write_text(json.dumps(meta, indent=2))
    print(f"wrote {warm_path} sha256={meta['warm_sha256']}")


def _cmd_run(args: argparse.Namespace) -> None:
    root, origins, load_compat = _prepare_active_imports()
    from app import persistence
    from app import world as world_mod
    from app.hydroclimate import ice_sheet

    raw = Path(args.input).read_bytes()
    world = load_compat(raw)
    if args.world_kind in ("997", "910", "earth"):
        world.wind_model = "diagnostic"
        world.ice_ages_enabled = False
        world.ice_age_period_years = 0.0
    if args.world_kind == "earth":
        world.simulate_plate_movement = False
    world.simulate_glacier_march = True
    world.glacier_stop_mode = "resolve"
    world.glacier_step_years = float(args.base_substep)
    ice_sheet.MARCH_COST = ice_sheet.march_cost(args.preset)

    obs: dict[str, Any] = {
        "first_substep": None,
        "last_substep": None,
        "peak_land_cap_nodes": 0,
        "peak_ocean_cap_nodes": 0,
        "max_deep_ocean_closing_vol_km3": 0.0,
        "max_tropical_deep_vol_km3": 0.0,
        "any_deep_domain_member": False,
        "substeps_observed": 0,
    }
    real_step_ice = ice_sheet.step_ice

    def observe(points, neighbor_idx, area_m2, elevation, prior_deflection_m, sea_level_m, prev_depth, climate, mobile_cover_m, is_ocean, years, *a, **kw):
        res = real_step_ice(points, neighbor_idx, area_m2, elevation, prior_deflection_m, sea_level_m, prev_depth, climate, mobile_cover_m, is_ocean, years, *a, **kw)
        new_depth, _melt, ice = res
        lat, lon = _extract_lat_lon(np.asarray(points))
        summ = summarize_field(new_depth, ice.thickness, ice.covered, elevation, prior_deflection_m, sea_level_m, is_ocean, area_m2, lat, lon)
        obs["substeps_observed"] += 1
        obs["peak_land_cap_nodes"] = max(obs["peak_land_cap_nodes"], summ["land_cap_nodes"])
        obs["peak_ocean_cap_nodes"] = max(obs["peak_ocean_cap_nodes"], summ["ocean_cap_nodes"])
        obs["max_deep_ocean_closing_vol_km3"] = max(obs["max_deep_ocean_closing_vol_km3"], summ["deep_ocean_vol_km3"])
        obs["max_tropical_deep_vol_km3"] = max(obs["max_tropical_deep_vol_km3"], summ["tropical_deep_vol_km3"])
        obs["last_substep"] = summ
        bed = np.asarray(elevation, dtype=float) - np.asarray(prior_deflection_m, dtype=float)
        ocean = np.asarray(is_ocean, dtype=bool)
        wd = np.where(ocean, np.maximum(float(sea_level_m) - bed, 0.0), 0.0)
        deep = ocean & (wd > SHELF_DEPTH_CAP_M)
        if np.any(deep):
            for body in ice.bodies:
                if len(body.domain_nodes) and np.any(deep[body.domain_nodes]):
                    obs["any_deep_domain_member"] = True
        if obs["first_substep"] is None:
            expected = np.maximum(np.asarray(prev_depth, dtype=float)[deep], 0.0) * np.asarray(area_m2, dtype=float)[deep]
            observed = np.asarray(ice.calved_m3, dtype=float)[deep]
            exp_sum = float(expected.sum())
            obs_sum = float(observed.sum())
            max_node_err = float(np.max(np.abs(observed - expected))) if len(expected) else 0.0
            obs["first_substep"] = {
                "expected_deep_rejection_m3": exp_sum,
                "observed_deep_calved_m3": obs_sum,
                "rel_err": abs(obs_sum - exp_sum) / max(1.0, abs(exp_sum)),
                "max_node_abs_err_m3": max_node_err,
                "summary": summ,
            }
        return res

    ice_sheet.step_ice = observe
    ice_sheet.MARCH_LOG.clear()
    t0 = time.perf_counter()
    try:
        world_mod.step_world(world, float(args.step_years))
    finally:
        ice_sheet.step_ice = real_step_ice
    wall_s = time.perf_counter() - t0
    peak_rss_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024.0 * 1024.0 if sys.platform == "darwin" else 1024.0)

    hydro = world.hydrology_cache
    ice = hydro.ice
    lat, lon = _extract_lat_lon(hydro.points)
    from app.elevation_lines import line_spacing_rad
    from app.plates import collect_all_accounting_areas_m2

    areas = collect_all_accounting_areas_m2(world.plates, line_spacing_rad(world.node_density))
    elev = np.concatenate([p.collect("elevation") for p in world.plates])
    defl = np.concatenate([p.collect("ice_load_deflection_m") for p in world.plates])
    gd = np.concatenate([p.collect("glacier_depth") for p in world.plates])
    final_summ = summarize_field(gd, ice.thickness, ice.covered, elev, defl, world.sea_level_m, hydro.is_ocean, areas, lat, lon)

    il = ice.ledger
    ice_res_norm = _norm_residual(
        il.residual_m3,
        [il.opening_m3, il.accumulation_m3, il.lake_cap_transfer_m3, il.closing_m3, il.surface_melt_m3, il.basal_melt_m3, il.calved_m3, il.overflow_m3, il.capped_m3],
    )
    gw = hydro.glacier_water_ledger
    gw_res_norm: float | None = None
    if gw is not None:
        gw_res_norm = _norm_residual(
            gw.residual_m3,
            [gw.opening_m3, gw.frozen.retained_m3, gw.lake_cap_transfer_m3, gw.closing_m3, gw.release_m3],
        )
    integrated_closing = float(np.dot(gd, areas))
    closing_err = abs(integrated_closing - il.closing_m3) / max(1.0, abs(il.closing_m3))
    calv_node_err = abs(float(ice.calved_m3.sum()) - il.calved_m3) / max(1.0, abs(il.calved_m3))

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    record = {
        "label": args.label,
        "world_kind": args.world_kind,
        "preset": args.preset,
        "base_substep": float(args.base_substep),
        "step_years": float(args.step_years),
        "input_sha256": hashlib.sha256(raw).hexdigest(),
        "git_head": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "rust_so_sha256": sha256_file(Path(origins["rust_file"])),
        "effective_settings": {
            "wind_model": getattr(world, "wind_model", None),
            "ice_ages_enabled": getattr(world, "ice_ages_enabled", None),
            "ice_age_period_years": getattr(world, "ice_age_period_years", None),
            "simulate_plate_movement": getattr(world, "simulate_plate_movement", None),
            "node_density": getattr(world, "node_density", None),
            "climate_density": getattr(world, "climate_density", None),
            "ocean_density": getattr(world, "ocean_density", None),
            "river_density": getattr(world, "river_density", None),
        },
        "wall_s": wall_s,
        "peak_rss_mb": peak_rss_mb,
        "march_log": dict(ice_sheet.MARCH_LOG[-1]) if ice_sheet.MARCH_LOG else None,
        "observer": obs,
        "final": final_summ,
        "ledgers": {
            "ice_opening_m3": il.opening_m3,
            "ice_closing_m3": il.closing_m3,
            "ice_calved_m3": il.calved_m3,
            "ice_residual_m3": il.residual_m3,
            "ice_residual_norm": ice_res_norm,
            "closing_integrated_rel_err": closing_err,
            "calving_node_vs_ledger_rel_err": calv_node_err,
            "gw_residual_norm": gw_res_norm,
            "gw_calving_release_m3": None if gw is None else gw.calving_release_m3,
            "gw_closing_m3": None if gw is None else gw.closing_m3,
        },
    }
    if args.save_bloom:
        bloom_path = out_dir / f"{args.label}.bloom"
        bloom_path.write_bytes(persistence.save_exact_bytes(world))
        record["bloom_sha256"] = sha256_file(bloom_path)
    tmp_path = out_dir / f".{args.label}.json.tmp"
    tmp_path.write_text(json.dumps(record, indent=2))
    os.replace(tmp_path, out_dir / f"{args.label}.json")
    print(f"done {args.label}: vol={final_summ['total_vol_km3']/1e6:.3f}M km3 deep_solve_max={obs['max_deep_ocean_closing_vol_km3']:.3f} km3 wall={wall_s:.1f}s")


def _compute_budget_cmd(tree: Path, gb: int, exclude_pid: int | None = None) -> list[str]:
    cmd = [sys.executable, str(tree / "bin" / "compute_budget.py"), "check", "--run", "sim", "--gb", str(gb)]
    if exclude_pid is not None:
        cmd.extend(["--exclude-pid", str(exclude_pid)])
    return cmd


def _run_worker(tree: Path, gb: int, sub_args: list[str], *, override_budget: bool = False) -> None:
    if not override_budget:
        check = subprocess.run(
            _compute_budget_cmd(tree, gb, exclude_pid=os.getpid()),
            cwd=tree, capture_output=True, text=True,
        )
        print(check.stdout.strip())
        if check.returncode != 0:
            raise RuntimeError(f"compute_budget returned WAIT ({check.returncode}): {check.stdout.strip()}")
    env = dict(os.environ)
    env["PYTHONPATH"] = str(tree / "backend")
    cmd = [str(tree / "backend" / ".venv" / "bin" / "python"), str(Path(__file__).resolve()), *sub_args]
    subprocess.run(cmd, cwd=tree, env=env, check=True)


def _resume_record_valid(path: Path, expected_input_sha: str, expected_head: str | None = None) -> bool:
    if not path.exists():
        return False
    try:
        rec = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return False
    if rec.get("input_sha256") != expected_input_sha:
        return False
    if expected_head is not None and rec.get("git_head") != expected_head:
        return False
    return True


def _cmd_matrix(args: argparse.Namespace) -> None:
    base = Path(args.baseline_tree).resolve()
    exp = Path(args.experiment_tree).resolve()
    out = Path(args.out).resolve()
    for wk, src in [("997", args.save_997), ("910", args.save_910)]:
        warm_json = out / wk / "warm.json"
        if not (args.resume and warm_json.exists() and (out / wk / "warm.bloom").exists()):
            _run_worker(base, 2, ["warm", "--input", src, "--out", str(out / wk)], override_budget=args.override_budget)
    jobs = [
        ("997", str(out / "997" / "warm.bloom"), "d2", 250, 100000, "d2-250", 2),
        ("997", str(out / "997" / "warm.bloom"), "approx-pred-tight", 250, 100000, "production", 2),
        ("997", str(out / "997" / "warm.bloom"), "d2", 125, 100000, "d2-125", 2),
        ("910", str(out / "910" / "warm.bloom"), "d2", 250, 100000, "d2-250", 2),
        ("910", str(out / "910" / "warm.bloom"), "approx-pred-tight", 250, 100000, "production", 2),
        ("439", args.save_439, "d2", 250, 250, "first-250", 6),
        ("439", args.save_439, "approx-pred-tight", 250, 100000, "production", 6),
        ("earth", args.earth, "d2", 250, 1000, "d2-250", 2),
        ("earth", args.earth, "approx-pred-tight", 250, 1000, "production", 2),
    ]
    for rev, tree in [("control", base), ("experiment", exp)]:
        head = subprocess.check_output(["git", "-C", str(tree), "rev-parse", "HEAD"], text=True).strip()
        for wk, inp, preset, sub, sy, label, gb in jobs:
            dst = out / wk / rev
            done = dst / f"{label}.json"
            if args.resume and _resume_record_valid(done, sha256_file(Path(inp)), expected_head=head):
                print(f"skip existing {wk}/{rev}/{label}")
                continue
            _run_worker(
                tree, gb,
                ["run", "--world-kind", wk, "--input", inp, "--out", str(dst), "--preset", preset,
                 "--base-substep", str(sub), "--step-years", str(sy), "--label", label],
                override_budget=args.override_budget,
            )


def evaluate_scorecard(data: dict[str, Any]) -> dict[str, Any]:
    """Evaluate every frozen acceptance gate from arm records using solve-time observer values."""
    def pct(a: float, b: float) -> float | None:
        return None if b == 0.0 else 100.0 * (a - b) / b

    def gate(value: Any, threshold: str, passed: bool | None) -> dict[str, Any]:
        return {"value": value, "threshold": threshold, "status": "NOT_EVALUATED" if passed is None else ("PASS" if passed else "FAIL")}

    sc: dict[str, Any] = {}
    exp_arms = [arm for wk in data.values() for arm in wk.get("experiment", {}).values()]
    if exp_arms:
        max_deep = max(a["observer"]["max_deep_ocean_closing_vol_km3"] for a in exp_arms)
        any_dom = any(a["observer"]["any_deep_domain_member"] for a in exp_arms)
        max_ice_res = max(a["ledgers"]["ice_residual_norm"] for a in exp_arms)
        max_gw_vals = [a["ledgers"]["gw_residual_norm"] for a in exp_arms]
        if all(v is not None for v in max_gw_vals):
            max_gw_res = max(max_gw_vals)
            sc["exp_max_gw_residual_norm"] = gate(max_gw_res, "<= 1e-10", max_gw_res <= 1e-10)
        else:
            sc["exp_max_gw_residual_norm"] = gate(None, "<= 1e-10", None)
        max_close_err = max(a["ledgers"]["closing_integrated_rel_err"] for a in exp_arms)
        max_calv_err = max(a["ledgers"]["calving_node_vs_ledger_rel_err"] for a in exp_arms)
        sc["exp_max_deep_ocean_solve_km3"] = gate(max_deep, "== 0", max_deep == 0.0)
        sc["exp_any_deep_domain_member"] = gate(any_dom, "False", not any_dom)
        sc["exp_max_ice_residual_norm"] = gate(max_ice_res, "<= 1e-10", max_ice_res <= 1e-10)
        sc["exp_max_closing_rel_err"] = gate(max_close_err, "<= 1e-10", max_close_err <= 1e-10)
        sc["exp_max_calving_rel_err"] = gate(max_calv_err, "<= 1e-10", max_calv_err <= 1e-10)

    e997 = data.get("997", {}).get("experiment", {})
    if {"d2-250", "production", "d2-125"} <= e997.keys():
        v_d2 = e997["d2-250"]["final"]["total_vol_km3"]
        v_pr = e997["production"]["final"]["total_vol_km3"]
        v_125 = e997["d2-125"]["final"]["total_vol_km3"]
        g_pr = pct(v_pr, v_d2)
        g_125 = pct(v_125, v_d2)
        sc["997_prod_vs_d2_pct"] = gate(g_pr, "<= 5% abs", None if g_pr is None else abs(g_pr) <= 5.0)
        sc["997_125_vs_250_pct"] = gate(g_125, "<= 5% abs", None if g_125 is None else abs(g_125) <= 5.0)

    c910 = data.get("910", {}).get("control", {})
    e910 = data.get("910", {}).get("experiment", {})
    if {"d2-250", "production"} <= e910.keys():
        g_910 = pct(e910["production"]["final"]["total_vol_km3"], e910["d2-250"]["final"]["total_vol_km3"])
        sc["910_prod_vs_d2_pct"] = gate(g_910, "<= 5% abs", None if g_910 is None else abs(g_910) <= 5.0)
    if "production" in c910 and "production" in e910:
        g_land = pct(e910["production"]["final"]["land_vol_km3"], c910["production"]["final"]["land_vol_km3"])
        sc["910_land_change_pct"] = gate(g_land, "<= 5% abs", None if g_land is None else abs(g_land) <= 5.0)

    e439 = data.get("439", {}).get("experiment", {})
    if e439:
        max_trop = max(a["observer"]["max_tropical_deep_vol_km3"] for a in e439.values())
        fs_list = [a["observer"]["first_substep"] for a in e439.values() if a["observer"].get("first_substep")]
        max_rej_err = max(fs["rel_err"] for fs in fs_list)
        max_node_err = max(fs.get("max_node_abs_err_m3", 0.0) for fs in fs_list)
        sc["439_tropical_deep_solve_km3"] = gate(max_trop, "== 0", max_trop == 0.0)
        sc["439_opening_rejection_rel_err"] = gate(max_rej_err, "<= 1e-10", max_rej_err <= 1e-10)
        sc["439_opening_rejection_max_node_err_m3"] = gate(max_node_err, "<= 1.0", max_node_err <= 1.0)

    cap_ok = True
    cap_pairs = 0
    for wk in ("997", "910", "439", "earth"):
        cw = data.get(wk, {}).get("control", {})
        ew = data.get(wk, {}).get("experiment", {})
        for label in set(cw) & set(ew):
            cap_pairs += 1
            if ew[label]["final"]["land_cap_nodes"] > cw[label]["final"]["land_cap_nodes"]:
                cap_ok = False
            if ew[label]["observer"]["peak_land_cap_nodes"] > cw[label]["observer"]["peak_land_cap_nodes"]:
                cap_ok = False
    sc["land_cap_no_increase"] = gate(cap_pairs, "0 increases across matched arms", None if cap_pairs == 0 else cap_ok)

    for label in ("d2-250", "production"):
        ce = data.get("earth", {}).get("control", {}).get(label, {})
        ee = data.get("earth", {}).get("experiment", {}).get(label, {})
        if ce and ee:
            cf = ce["observer"].get("last_substep") or ce["final"]
            ef = ee["observer"].get("last_substep") or ee["final"]
            g_ant = pct(ef["antarctica_vol_km3"], cf["antarctica_vol_km3"])
            g_grn = pct(ef["greenland_vol_km3"], cf["greenland_vol_km3"])
            r_sh = None if cf["polar_shelf_grounded_covered_km2"] == 0.0 else 100.0 * ef["polar_shelf_grounded_covered_km2"] / cf["polar_shelf_grounded_covered_km2"]
            r_ant_sh = None if cf["antarctica_shelf_grounded_km2"] == 0.0 else 100.0 * ef["antarctica_shelf_grounded_km2"] / cf["antarctica_shelf_grounded_km2"]
            suffix = "" if label == "production" else f"_{label.replace('-', '_')}"
            sc[f"earth_antarctica_pct{suffix}"] = gate(g_ant, "within ±10%", None if g_ant is None else abs(g_ant) <= 10.0)
            sc[f"earth_greenland_pct{suffix}"] = gate(g_grn, "within ±10%", None if g_grn is None else abs(g_grn) <= 10.0)
            sc[f"earth_polar_shelf_retained_pct{suffix}"] = gate(r_sh, ">= 80%", None if r_sh is None else r_sh >= 80.0)
            sc[f"earth_antarctica_shelf_retained_pct{suffix}"] = gate(r_ant_sh, ">= 80%", None if r_ant_sh is None else r_ant_sh >= 80.0)
    return sc


def _cmd_compare(args: argparse.Namespace) -> None:
    root = Path(args.captures)
    data: dict[str, Any] = {}
    for wk in ("997", "910", "439", "earth"):
        data[wk] = {}
        for rev in ("control", "experiment"):
            rev_dir = root / wk / rev
            if not rev_dir.exists():
                continue
            data[wk][rev] = {}
            for jf in sorted(rev_dir.glob("*.json")):
                data[wk][rev][jf.stem] = json.loads(jf.read_text())

    summary: dict[str, Any] = {"arms": data, "scorecard": evaluate_scorecard(data)}
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary["scorecard"], indent=2))


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    pb = sub.add_parser("bathymetry")
    pb.add_argument("--baseline-tree", default=None)
    pb.add_argument("--save-997", required=True)
    pb.add_argument("--save-910", required=True)
    pb.add_argument("--save-439", required=True)
    pb.add_argument("--earth", required=True)
    pb.add_argument("--out", required=True)

    pw = sub.add_parser("warm")
    pw.add_argument("--input", required=True)
    pw.add_argument("--out", required=True)

    pr = sub.add_parser("run")
    pr.add_argument("--world-kind", choices=["997", "910", "439", "earth"], required=True)
    pr.add_argument("--input", required=True)
    pr.add_argument("--out", required=True)
    pr.add_argument("--preset", required=True)
    pr.add_argument("--base-substep", type=float, required=True)
    pr.add_argument("--step-years", type=float, required=True)
    pr.add_argument("--label", required=True)
    pr.add_argument("--save-bloom", action="store_true")

    pm = sub.add_parser("matrix")
    pm.add_argument("--baseline-tree", required=True)
    pm.add_argument("--experiment-tree", required=True)
    pm.add_argument("--save-997", required=True)
    pm.add_argument("--save-910", required=True)
    pm.add_argument("--save-439", required=True)
    pm.add_argument("--earth", required=True)
    pm.add_argument("--out", required=True)
    pm.add_argument("--resume", action="store_true")
    pm.add_argument("--override-budget", action="store_true")

    pc = sub.add_parser("compare")
    pc.add_argument("captures")
    pc.add_argument("--out", required=True)

    args = p.parse_args()
    {"bathymetry": _cmd_bathymetry, "warm": _cmd_warm, "run": _cmd_run, "matrix": _cmd_matrix, "compare": _cmd_compare}[args.cmd](args)


if __name__ == "__main__":
    main()
