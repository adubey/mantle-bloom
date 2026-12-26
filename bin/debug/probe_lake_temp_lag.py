#!/usr/bin/env python3
"""Issue #769: probe lagged lake water-surface temperature and wet-area feedback.

Runs fixed-climate diagnostics on saved worlds to answer the three questions in #769:
  1. Lag knockouts (control, k-temp, k-wet, k-both) over 10 x 100 kyr fixed-climate
     iterations of the lake solve, plus a 10 kyr step-size check on control.
  2. Equilibrium uniqueness sweep of F(h) = supply(h) - loss(h) for the deepest active
     lake bodies, updating T(h), f_free(h), evap(h), sub(h), and wet_fraction(h) together.
  3. Prevalence histogram of active lake bodies with depth/level range >= 0.5, 1.0, 2.0 km.

Does not modify any simulation code. Usage:

    backend/.venv/bin/python bin/debug/probe_lake_temp_lag.py \
        "$HOME/Documents/Mantle-Bloom Saves/seed910211954-224myr.bloom" \
        --out "$HOME/mantle-bloom-captures/issue-769/probe-910211954.json"
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[2]
M3_PER_KM3 = 1e9
M2_PER_KM2 = 1e6


def _extract_world_inputs(world):
    """Gather the exact fixed climate & geometry inputs hydrology.compute_hydrology uses."""
    from app import planet
    from app.hydroclimate import climate, erosion, hydrology, lakes

    points, elevation, prev_lake_depth, prev_glacier_depth, prev_channel_depth, _cw, _silt, is_ocean, plates = (
        hydrology._gather_nodes(world)
    )
    n = len(points)
    neighbor_idx = hydrology._build_neighbor_graph(points, world=world)
    areas = hydrology.collect_all_accounting_areas_m2(plates, hydrology.line_spacing_rad(world.node_density))
    ocean_vol = getattr(world, "ocean_water_volume_m3", None)
    if ocean_vol is not None and ocean_vol <= 0.0:
        is_ocean = np.zeros(n, dtype=bool)
    else:
        prior = hydrology.sample_is_ocean(world, points, np.zeros(n, dtype=bool), seed=True)
        radius_km = planet.radius_km(world)
        is_ocean = hydrology.connected_ocean_mask(
            points, elevation, world.sea_level_m, neighbor_idx,
            areas_m2=areas, prior_ocean=prior, planet_radius_km=radius_km,
        )
        if world.premade_world_id == "earth":
            is_ocean = hydrology.force_earth_strait_connections(points, is_ocean, elevation, world.sea_level_m, neighbor_idx)

    fields = climate.compute_climate(world, *climate.grid_dimensions(world.climate_density))
    sampled = erosion.sample_climate_at_nodes(world, fields, points, elevation)
    temp_at_nodes = sampled.temperature_c
    air_temp = sampled.air_temperature_c if sampled.air_temperature_c is not None else temp_at_nodes
    air_temp_elev = sampled.air_temperature_elevation_m if sampled.air_temperature_elevation_m is not None else elevation
    ocean_temp = sampled.ocean_temperature_c if sampled.ocean_temperature_c is not None else temp_at_nodes
    precip = sampled.precipitation_mm
    seasonal_amp = sampled.seasonal_amplitude_c if sampled.seasonal_amplitude_c is not None else np.zeros(n)

    hyps = hydrology._lake_terrain(elevation, prev_glacier_depth, areas, neighbor_idx)
    prior_lake_ice_m = hydrology.collect_all_lake_ice(plates)
    prev_lake_water_m = prev_lake_depth + prior_lake_ice_m

    downhill_target = hydrology._downhill_flow_target(hyps.elevation, is_ocean, neighbor_idx, prev_channel_depth)
    forest = lakes.build_lake_hierarchy(hyps.elevation, is_ocean, neighbor_idx, downhill_target=downhill_target)
    source_targets = np.asarray(
        lakes._catchment_roots(hyps.elevation, is_ocean, neighbor_idx, downhill_target=downhill_target),
        dtype=np.int64,
    )
    return {
        "n": n,
        "points": points,
        "elevation": elevation,
        "hyps": hyps,
        "areas": areas,
        "is_ocean": is_ocean,
        "neighbor_idx": neighbor_idx,
        "prev_lake_depth": prev_lake_depth,
        "prior_lake_ice_m": prior_lake_ice_m,
        "prev_lake_water_m": prev_lake_water_m,
        "prev_glacier_depth": prev_glacier_depth,
        "temp_at_nodes": temp_at_nodes,
        "air_temp": air_temp,
        "air_temp_elev": air_temp_elev,
        "ocean_temp": ocean_temp,
        "precip": precip,
        "seasonal_amp": seasonal_amp,
        "forest": forest,
        "source_targets": source_targets,
        "transit_loss": hydrology.river_transit_loss_fraction(temp_at_nodes, is_ocean),
        "planet_radius_km": planet.radius_km(world),
        "lake_step_years": getattr(world, "lake_step_years", None),
        "lake_stop_mode": getattr(world, "lake_stop_mode", "resolve"),
        "lake_max_substeps": getattr(world, "lake_max_substeps", None),
    }


def _compute_lake_forcing(inp, depth_for_temp, depth_for_wet):
    """Compute evaporation, sublimation, and external supply given temp-state and wet-state depths."""
    from app.hydroclimate import breaching, hydrology, ice_sheet

    n = inp["n"]
    hyps = inp["hyps"]
    is_ocean = inp["is_ocean"]
    areas = inp["areas"]
    temp_at_nodes = inp["temp_at_nodes"]
    seasonal_amp = inp["seasonal_amp"]
    precip = inp["precip"]
    prev_glacier_depth = inp["prev_glacier_depth"]

    lake_temp_c = hydrology._lake_water_surface_temperature_c(
        inp["air_temp"], inp["ocean_temp"], is_ocean, inp["elevation"],
        depth_for_temp, hyps, inp["air_temp_elev"],
    )
    wet_fraction = np.where(is_ocean, 0.0, hydrology._lagged_lake_wet_fraction(depth_for_wet, hyps))
    dry_fraction = 1.0 - wet_fraction

    snow_ground = ice_sheet.snow_fraction(temp_at_nodes, seasonal_amp)
    ice_lapsed = ice_sheet.air_temperature_at_elevation(temp_at_nodes, 0.0, np.clip(prev_glacier_depth, 0.0, None))
    snow_ice = ice_sheet.snow_fraction(ice_lapsed, seasonal_amp)
    ice_cover_open = (prev_glacier_depth >= hydrology.GLACIER_VISIBLE_DEPTH_M).astype(float)
    wet_precip_mm, _ice_snow, ice_rain_mm, _bare_snow, bare_rain_mm = hydrology.glacier_rain_partition_mm(
        precip, wet_fraction, ice_cover_open, snow_ground, snow_ice,
    )
    ice_free_fraction = hydrology.seasonal_fraction_above(lake_temp_c, seasonal_amp, hydrology.FREEZE_POINT_C)
    open_season_temp_c = hydrology.seasonal_open_mean_c(lake_temp_c, seasonal_amp, hydrology.FREEZE_POINT_C)
    evap_m_per_yr = breaching.open_water_evaporation_mm(open_season_temp_c) / 1000.0 * ice_free_fraction
    sub_m_per_yr = hydrology.LAKE_ICE_SUBLIMATION_M_PER_YR * (1.0 - ice_free_fraction)

    evap_mm = breaching.open_water_evaporation_mm(temp_at_nodes)
    bare_share = dry_fraction * (1.0 - ice_cover_open)
    bare_rain_intensity = np.divide(bare_rain_mm, bare_share, out=np.zeros(n), where=bare_share > 0.0)
    _, bare_runoff_m3, _ = hydrology._partition_precipitation_sources(
        bare_rain_intensity, evap_mm, areas, np.zeros(n),
    )
    ice_rain_m3 = ice_rain_mm / 1000.0 * areas
    dry_runoff_m3 = bare_runoff_m3 * bare_share
    wet_precip_m3 = wet_precip_mm / 1000.0 * areas

    # Route dry runoff along static source targets with transit loss (matches lake supply).
    dry_transit_loss = inp["transit_loss"] * dry_fraction
    routed = np.zeros(n)
    targets = inp["source_targets"]
    keep = np.flatnonzero((targets >= 0) & (~is_ocean))
    np.add.at(routed, targets[keep], (dry_runoff_m3[keep] + ice_rain_m3[keep]) * (1.0 - dry_transit_loss[keep]))
    supply_m3_per_yr = wet_precip_m3 + routed
    return lake_temp_c, wet_fraction, evap_m_per_yr, sub_m_per_yr, supply_m3_per_yr


def _run_lake_step(inp, water_col, years, depth_for_temp, depth_for_wet):
    from app.hydroclimate import hydrology, lakes

    lake_temp_c, wet_frac, evap, sub, supply = _compute_lake_forcing(inp, depth_for_temp, depth_for_wet)
    lc = lakes.LakeClimate(
        inflow_m3_per_yr=supply,
        evaporation_m_per_yr=evap,
        sublimation_m_per_yr=sub,
        external_supply_m3_per_yr=supply,
    )
    substeps = hydrology.lake_substeps(years, inp["lake_step_years"]) if hydrology.SUBSTEP_LAKES else 1
    res = lakes.solve_lakes_prognostic(
        inp["forest"], inp["hyps"].elevation, water_col, years, lc, inp["hyps"],
        substeps=substeps,
        stop_on_settle=inp["lake_stop_mode"] != "exhaust",
        max_substeps=inp["lake_max_substeps"] if inp["lake_stop_mode"] == "max" else None,
        is_ocean=inp["is_ocean"],
        planet_radius_km=inp["planet_radius_km"],
    )
    denom = max(float(np.dot(water_col, inp["areas"]) + supply.sum() * years), 1.0)
    return res, abs(res.ledger.residual_m3) / denom, lake_temp_c, wet_frac, evap, sub, supply


def _body_metrics(bodies, water_col, hyps, lake_temp_c, evap, sub, supply):
    out = {}
    for b in bodies:
        m = b.members
        wet_m = m[water_col[m] > 0.0]
        if not len(wet_m):
            continue
        vol = float(np.dot(water_col[m], hyps.area_m2[m])) / M3_PER_KM3
        lvl = float(hyps.level_from_depth(water_col[wet_m], wet_m).max())
        flr = float(hyps.elevation[m].min())
        wet_f = hyps.wet_fraction(lvl, m)
        area_km2 = float(np.dot(hyps.area_m2[m], wet_f)) / M2_PER_KM2
        w_sum = max(float(np.dot(hyps.area_m2[m], wet_f)), 1.0)
        mean_t = float(np.dot(lake_temp_c[m] * hyps.area_m2[m], wet_f)) / w_sum
        mean_loss = float(np.dot((evap[m] + sub[m]) * hyps.area_m2[m], wet_f)) / w_sum
        out[int(b.lake_id)] = {
            "lake_id": int(b.lake_id),
            "nodes": int(len(m)),
            "vol_km3": vol,
            "area_km2": area_km2,
            "level_m": lvl,
            "floor_m": flr,
            "depth_range_m": lvl - flr,
            "mean_temp_c": mean_t,
            "mean_loss_m_per_yr": mean_loss,
            "supply_km3_per_yr": float(supply[m].sum()) / M3_PER_KM3,
        }
    return out


def _sweep_uniqueness(inp, water_col, body, n_levels=81):
    """Sweep F(h) = supply(h) - loss(h) self-consistently across [floor, max_cap] for one body."""
    from app.hydroclimate import breaching, hydrology, lakes

    hyps = inp["hyps"]
    m = body.members
    flr = float(hyps.elevation[m].min())
    cap = float(flr + lakes.SEA_MAX_DEPTH_M)
    saddle = getattr(body, "saddle_elevation", None)
    if saddle is not None and np.isfinite(saddle):
        cap = min(cap, float(saddle) + 50.0)
    levels = np.linspace(flr + 1.0, max(cap, flr + 20.0), n_levels)
    bal = []
    loss_rate = []
    temp_mean = []
    area_km2_list = []

    # Precompute static dry/wet inputs on the body using the current state outside this body.
    base_d = water_col.copy()
    for h in levels:
        # Depth implied by flat surface h on body m.
        depth_m = hyps.mean_depth(float(h), m)
        base_d[m] = depth_m
        lake_temp_c = hydrology._lake_water_surface_temperature_c(
            inp["air_temp"][m], inp["ocean_temp"][m], inp["is_ocean"][m],
            inp["elevation"][m], depth_m,
            lakes.CellHypsometry(
                hyps.elevation[m], hyps.area_m2[m], hyps.relief_m[m],
                hyps.reference_area_m2,
                None if hyps.glacier_mask is None else hyps.glacier_mask[m],
            ),
            inp["air_temp_elev"][m],
        )
        wet_f = hyps.wet_fraction(float(h), m)
        ice_free = hydrology.seasonal_fraction_above(lake_temp_c, inp["seasonal_amp"][m], hydrology.FREEZE_POINT_C)
        open_t = hydrology.seasonal_open_mean_c(lake_temp_c, inp["seasonal_amp"][m], hydrology.FREEZE_POINT_C)
        evap = breaching.open_water_evaporation_mm(open_t) / 1000.0 * ice_free
        sub = hydrology.LAKE_ICE_SUBLIMATION_M_PER_YR * (1.0 - ice_free)
        evap_eff = evap * (1.0 + lakes.SHALLOW_EVAPORATION_BOOST * (1.0 - wet_f))
        loss_m3 = float(np.dot(hyps.area_m2[m] * wet_f, evap_eff + sub))

        # Approximate local supply change due to wet fraction inside m (direct rain vs dry runoff).
        dry_f = 1.0 - wet_f
        evap_land_mm = breaching.open_water_evaporation_mm(inp["temp_at_nodes"][m])
        wet_p, dry_r, _ = hydrology._partition_precipitation_sources(
            inp["precip"][m], evap_land_mm, hyps.area_m2[m], wet_f,
        )
        transit = inp["transit_loss"][m] * dry_f
        local_supply_m3 = float((wet_p + dry_r * (1.0 - transit)).sum())
        # Add inflow from outside body (held fixed at opening state).
        bal.append(local_supply_m3 - loss_m3)
        w_sum = max(float(np.dot(hyps.area_m2[m], wet_f)), 1.0)
        loss_rate.append(loss_m3 / w_sum)
        temp_mean.append(float(np.dot(lake_temp_c * hyps.area_m2[m], wet_f)) / w_sum)
        area_km2_list.append(w_sum / M2_PER_KM2)

    # Shift balance by fixed external inflow from outside the body so F = 0 at current opening balance if needed.
    # Count sign changes of F(h) relative to its median? No, also report with external inflow from full forcing.
    _, _, _, _, full_supply = _compute_lake_forcing(inp, water_col, water_col)
    local_p0, local_r0, _ = hydrology._partition_precipitation_sources(
        inp["precip"][m], breaching.open_water_evaporation_mm(inp["temp_at_nodes"][m]),
        hyps.area_m2[m], hyps.wet_fraction(float(hyps.level_from_depth(water_col[m[water_col[m] > 0]], m[water_col[m] > 0]).max()), m) if np.any(water_col[m] > 0) else np.zeros(len(m)),
    )
    ext_inflow = float(full_supply[m].sum()) - float((local_p0 + local_r0 * (1.0 - inp["transit_loss"][m])).sum())
    F = np.asarray(bal) + max(ext_inflow, 0.0)
    signs = np.sign(F)
    down = int(np.sum((signs[:-1] > 0) & (signs[1:] < 0)))
    up = int(np.sum((signs[:-1] < 0) & (signs[1:] > 0)))
    return {
        "lake_id": int(body.lake_id),
        "nodes": int(len(m)),
        "floor_m": flr,
        "cap_m": cap,
        "ext_inflow_km3_per_yr": max(ext_inflow, 0.0) / M3_PER_KM3,
        "downward_crossings": down,
        "upward_crossings": up,
        "unique": (down <= 1 and up == 0),
        "loss_rate_range_m_per_yr": [float(min(loss_rate)), float(max(loss_rate))],
        "temp_range_c": [float(min(temp_mean)), float(max(temp_mean))],
        "area_range_km2": [float(min(area_km2_list)), float(max(area_km2_list))],
        "F_min_max_km3_per_yr": [float(F.min() / M3_PER_KM3), float(F.max() / M3_PER_KM3)],
    }


def _run_arm(inp, arm: str, n_steps: int, years: float, track_ids: list[int], max_fp_iters: int = 8):
    from app.hydroclimate import lakes

    water = inp["prev_lake_water_m"].copy()
    hyps = inp["hyps"]
    node_area_km2 = (4.0 * np.pi * inp["planet_radius_km"] ** 2) / max(inp["n"], 1)
    steps_out = []
    worst_res = 0.0
    max_fp_err = 0.0
    for step in range(1, n_steps + 1):
        if arm == "control":
            res, res_norm, ltemp, _wf, evap, sub, supply = _run_lake_step(inp, water, years, water, water)
            new_water = res.lake_depth
            fp_iters = 1
            fp_err = 0.0
        else:
            guess = water.copy()
            fp_err = 0.0
            fp_iters = 0
            for it in range(1, max_fp_iters + 1):
                fp_iters = it
                d_temp = guess if arm in ("k-temp", "k-both") else water
                d_wet = guess if arm in ("k-wet", "k-both") else water
                res, res_norm, ltemp, _wf, evap, sub, supply = _run_lake_step(inp, water, years, d_temp, d_wet)
                new_water = res.lake_depth
                denom = max(float(np.dot(new_water, inp["areas"])), 1.0)
                fp_err = float(np.dot(np.abs(new_water - guess), inp["areas"])) / denom
                guess = new_water
                if fp_err <= 1e-4:
                    break
            max_fp_err = max(max_fp_err, fp_err)
        worst_res = max(worst_res, res_norm)
        water = new_water
        bodies = lakes._active_bodies(inp["forest"], hyps.elevation, water, hyps, water, node_area_km2)
        b_map = {int(b.lake_id): b for b in bodies}
        tracked = {}
        for lid in track_ids:
            if lid in b_map:
                m = _body_metrics([b_map[lid]], water, hyps, ltemp, evap, sub, supply)
                if lid in m:
                    tracked[str(lid)] = {
                        "vol_km3": round(m[lid]["vol_km3"], 2),
                        "level_m": round(m[lid]["level_m"], 2),
                        "mean_temp_c": round(m[lid]["mean_temp_c"], 3),
                        "mean_loss_m_per_yr": round(m[lid]["mean_loss_m_per_yr"], 5),
                    }
        steps_out.append({
            "step": step,
            "world_lake_km3": round(float(np.dot(water, inp["areas"])) / M3_PER_KM3, 2),
            "res_norm": float(res_norm),
            "fp_iters": fp_iters,
            "fp_err": float(fp_err),
            "tracked": tracked,
        })
    return {
        "arm": arm,
        "years": years,
        "worst_res_norm": float(worst_res),
        "max_fp_err": float(max_fp_err),
        "steps": steps_out,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("save", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--steps", type=int, default=10)
    ap.add_argument("--step-years", type=float, default=100_000.0)
    ap.add_argument("--prevalence-only", action="store_true")
    args = ap.parse_args()

    sys.path.insert(0, str(REPO_ROOT / "backend"))
    from app import persistence
    from app.hydroclimate import lakes

    t0 = time.monotonic()
    world = persistence.load_world_bytes(args.save.read_bytes())
    inp = _extract_world_inputs(world)
    hyps = inp["hyps"]
    node_area_km2 = (4.0 * np.pi * inp["planet_radius_km"] ** 2) / max(inp["n"], 1)
    bodies = lakes._active_bodies(
        inp["forest"], hyps.elevation, inp["prev_lake_water_m"], hyps, inp["prev_lake_water_m"], node_area_km2
    )
    ltemp0, _wf0, evap0, sub0, supply0 = _compute_lake_forcing(inp, inp["prev_lake_water_m"], inp["prev_lake_water_m"])
    b_metrics = _body_metrics(bodies, inp["prev_lake_water_m"], hyps, ltemp0, evap0, sub0, supply0)
    all_b = sorted(b_metrics.values(), key=lambda x: x["depth_range_m"], reverse=True)
    deep_500 = [b for b in all_b if b["depth_range_m"] >= 500.0]
    deep_1000 = [b for b in all_b if b["depth_range_m"] >= 1000.0]
    deep_2000 = [b for b in all_b if b["depth_range_m"] >= 2000.0]

    result = {
        "save": args.save.name,
        "age_myr": round(float(world.elapsed_years) / 1e6, 3),
        "n_nodes": inp["n"],
        "active_wet_bodies": len(all_b),
        "prevalence": {
            "ge_500m": len(deep_500),
            "ge_1000m": len(deep_1000),
            "ge_2000m": len(deep_2000),
        },
        "deepest_10": all_b[:10],
    }

    if not args.prevalence_only:
        b_by_id = {int(b.lake_id): b for b in bodies}
        top_bodies = [b_by_id[b["lake_id"]] for b in all_b[:10]]
        track_ids = [int(b.lake_id) for b in top_bodies]
        result["sweeps"] = [_sweep_uniqueness(inp, inp["prev_lake_water_m"], b) for b in top_bodies]
        result["arms"] = {
            arm: _run_arm(inp, arm, args.steps, args.step_years, track_ids)
            for arm in ("control", "k-temp", "k-wet", "k-both")
        }
        # Step-size check: 10 x 10 kyr vs 1 x 100 kyr on control (#811 cross-ref).
        result["control_10kyr_x10"] = _run_arm(inp, "control", 10, 10_000.0, track_ids)

    result["elapsed_s"] = round(time.monotonic() - t0, 2)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2))
    print(f"wrote {args.out} ({result['elapsed_s']}s): {result['active_wet_bodies']} bodies, >=1km: {result['prevalence']['ge_1000m']}, >=2km: {result['prevalence']['ge_2000m']}")


if __name__ == "__main__":
    main()
