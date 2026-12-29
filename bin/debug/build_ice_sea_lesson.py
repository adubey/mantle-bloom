"""Build the two fixed-bed CO₂ experiments (#1436) from a single verified settlement.

Use bin/debug/regenerate_lesson_worlds.py --only ice-sea to prepare the input and install.
For a read-only replay use bin/debug/verify_lesson_data.py ice-sea --save SETTLED.bloom.
"""

import argparse
import base64
from dataclasses import fields as dataclass_fields
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys

import numpy as np
from scipy.spatial import cKDTree

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app import geometry, lesson_dataset, lesson_ice_sea as lesson, persistence, planet, plates
from app.hydroclimate import climate, eustasy, hydrology, ice_sheet, reservoir_run, settle


def _settlement_point(row):
    # SettlePoint supplies defaults for older reports. A missing measurement cannot certify zero loss.
    required = {field.name for field in dataclass_fields(settle.SettlePoint)}
    if (not isinstance(row, dict) or row.keys() != required
            or not all(type(v) in (int, float) and math.isfinite(v) for v in row.values())):
        raise ValueError("missing or nonfinite settlement measurement")
    point = settle.SettlePoint(**row)
    if min(point.lake_m3, point.ice_m3, point.max_lake_depth_m, point.ice_outflow_m3_per_year) < 0:
        raise ValueError("negative settlement store or outflow")
    return point


def check_history(report, raw, saved):
    if (report["settled"] is not True or report["rule"] != lesson.RULE
            or report["source_sha256"] != hashlib.sha256(raw).hexdigest()
            or report["settled_sha256"] != hashlib.sha256(saved).hexdigest()):
        raise ValueError("wrong settlement, settings or checksums")
    history = [_settlement_point(point) for point in report["history"]]
    chunk = lesson.RULE["chunk_years"]
    if not history or report["years"] != len(history) * chunk or report["years"] > lesson.RULE["max_years"]:
        raise ValueError("incomplete settlement history")
    for i, point in enumerate(history, 1):
        if (point.years != i * chunk or point.ice_capped_m3 != 0
                or abs(point.inventory_residual_m3) > 0.01 * lesson.AREA_M2):
            raise ValueError("missing or clipped settlement step")
    if not settle.is_settled(history, lesson.RULE["window_years"], lesson.RULE["tolerance"]):
        raise ValueError("Earth has not settled")


def _map_indices(points):
    # The bed is fixed. All checkpoints sample the same mesh at half-degree cell centres.
    lat = 90 - (np.arange(lesson.MAP_ROWS) + 0.5) * 180 / lesson.MAP_ROWS
    lon = -180 + (np.arange(lesson.MAP_COLS) + 0.5) * 360 / lesson.MAP_COLS
    x, y = np.meshgrid(np.radians(lon), np.radians(lat))
    return cKDTree(points).query(geometry.latlon_to_xyz(y.ravel(), x.ravel()))[1]


def _mapped_ocean(world, water):
    # Hydrology's mask is the opening routing seed. Recompute the liquid footprint at
    # the chart's closing level without overwriting that seed for the next step (#1436).
    elevations, areas = eustasy.hypsometry(world)
    level = world.sea_level_m
    connected = eustasy._ocean_connected_mask(world, elevations, level, areas_m2=areas)
    wet = connected & (eustasy._liquid_floor(elevations, water) < level)
    if eustasy._partial_fill_volume_m3(world, elevations, areas, level, water) > 0:
        fill = world.partial_ocean_fill
        indices = fill["node_indices"]
        floor = eustasy._occupied_liquid_floor(world, elevations, water)
        wet[indices] |= floor[indices] < fill["fill_level_m"]
    return wet


def _map_frame(hydro, ocean, water, opening, indices):
    if hydro is None:
        raise ValueError("missing checkpoint hydrology")
    cells = np.full(len(water), lesson.LAND, dtype=np.uint8)
    cells[hydro.is_river] = lesson.RIVER
    cells[water > 0] = lesson.ICE
    cells[hydro.lake_depth > hydrology.LAKE_MIN_VISIBLE_DEPTH_M] = lesson.LAKE
    cells[ocean] = lesson.OCEAN
    # Show even a completely melted cell. The overlay measures the same water column
    # as the chart, including grounded ice at the coast, and takes precedence over terrain.
    delta = water - opening
    cells[delta >= lesson.CHANGE_M] += lesson.GAIN
    cells[delta <= -lesson.CHANGE_M] += lesson.LOSS
    grid = cells[indices]
    starts = np.r_[0, np.flatnonzero(grid[1:] != grid[:-1]) + 1]
    lengths = np.diff(np.r_[starts, len(grid)])
    runs = bytearray()
    for color, length in zip(grid[starts].tolist(), lengths.tolist()):
        full, rest = divmod(length, 16)
        runs.extend(bytes([(color << 4) | 15]) * full)
        if rest:
            runs.append((color << 4) | (rest - 1))
    return base64.b64encode(runs).decode("ascii")


def _snapshot(world, areas, year, interval, total, diagnostics, globe):
    level = float(world.sea_level_m)
    water = eustasy.ice_water_column_m(world)
    ice = float(np.sum(water * areas)) / 1e9
    other = float(eustasy.other_trapped_water_volume_m3(world, areas)) / 1e9
    ocean = float(eustasy.water_volume_for_sea_level(world, level)) / 1e9
    if world.ocean_water_volume_m3 != total:
        raise ValueError("total water changed")
    row = dict(year=year, level_m=level, ice_km3=ice, other_km3=other, ocean_km3=ocean,
               water_error_m=(math.fsum((ice, other, ocean)) * 1e9 - total) / lesson.AREA_M2, **diagnostics)
    if globe is not None:
        row["map"] = _map_frame(hydrology.display_cache(world), _mapped_ocean(world, water), water, *globe)
    lesson.check_point(row, year, interval, total)
    return row


def _advance(world, cloud, fields, interval):
    # Require this solve's march record, even if a previous solve had the same interval.
    ice_sheet.MARCH_LOG.clear()
    hydro = reservoir_run._solve_hydrology(world, cloud, fields, interval)
    if len(ice_sheet.MARCH_LOG) != 1:
        raise ValueError("expected one glacier march")
    march = ice_sheet.MARCH_LOG[-1]
    ledger = hydro.ice.ledger
    lake = hydro.lake_water_ledger
    land = hydro.land_water_ledger
    reservoir_run.commit_hydrology_state(world, cloud[1], hydro)
    # The next glacier step reads basal heat from the previous hydrology cache (#1227).
    world.hydrology_cache = hydro
    world.hydrology_cache_step = world.steps_taken
    eustasy.update_sea_level(world, partial_fill=True)
    return {
        "marched_years": march["marched_years"], "held_years": march["held_years"], "substeps": march["substeps"],
        "ice_error_fraction": float(abs(ledger.residual_m3) / max(ledger.opening_m3 + ledger.accumulation_m3, 1.0)),
        "capped_m3": float(ledger.capped_m3), "unresolved_m3": float(hydro.glacier_drainage.unresolved_m3),
        # Lake depth limits discharge through the lake solver's overflow ledger, unlike lost ice at a depth guard.
        "stranded_overflow_m3": float(land.stranded_overflow_m3), "land_residual_m3": float(land.residual_m3),
        "lake_overflow_m3": float(lake.overflow_out_m3), "lake_residual_m3": float(lake.residual_m3),
    }


def _run(saved, total, ppm, interval):
    world = persistence.load_world_bytes(saved)
    if (world.seed, world.premade_world_id, world.node_density, world.climate_density) != (1, "earth", lesson.DENSITY, 4):
        raise ValueError("expected the seed-1 ETOPO Earth")
    if (planet.EARTH_BACKGROUND_PRESSURE_BAR != lesson.CONTROL["background_pressure_bar"]
            or ice_sheet.MARCH_COST != ice_sheet.MARCH_COST_PRESETS[lesson.CONTROL["march_cost"]]):
        raise ValueError("Earth pressure or march preset changed")
    world.atmosphere_mode = "composition"
    world.background_pressure_bar = planet.EARTH_BACKGROUND_PRESSURE_BAR
    world.co2_ppm = ppm
    world.ice_age_period_years = 0.0
    world.simulate_glacier_march = True
    world.glacier_step_years = interval
    cloud = plates.gather_node_positions(world.plates)
    _, areas = eustasy.hypsometry(world)
    if world.ocean_water_volume_m3 != total:
        raise ValueError("settlement changed total water")
    eustasy.update_sea_level(world, partial_fill=True)
    globe = None
    if interval == lesson.INTERVALS[0]:
        globe = (eustasy.ice_water_column_m(world), _map_indices(cloud[0]))
    rows = [_snapshot(world, areas, 0, interval, total, {}, globe)]
    fields = climate.compute_climate(
        world, *climate.grid_dimensions(world.climate_density), node_cloud=cloud, moisture_warm_start=False,
    )
    mean = np.average(fields.air_temperature_c.mean(axis=1), weights=np.cos(np.radians(fields.lat_deg)))
    for year in range(interval, lesson.END_YEAR + 1, interval):
        step = _advance(world, cloud, fields, interval)
        try:
            rows.append(_snapshot(world, areas, year, interval, total, step, globe))
        except ValueError as error:
            raise ValueError(f"{ppm} ppm, {interval}-year intervals, year {year}: {error}") from error
    return {"mean_c": float(mean), "points": rows}


def experiment(saved, total):
    pairs = {}
    gaps = []
    for interval in lesson.INTERVALS:
        pair = {str(ppm): _run(saved, total, ppm, interval) for ppm in lesson.PPM}
        reference, warm = pair["400"]["points"], pair["800"]["points"]
        drift = reference[-1]["level_m"] - reference[0]["level_m"]
        gap = warm[-1]["level_m"] - reference[-1]["level_m"]
        print(f"{interval} yr: reference drift {drift:+.5f} m, paired gap {gap:+.5f} m", flush=True)
        gaps.append(gap)
        pairs[str(interval)] = pair
    print(f"Change in gap (100 minus 250 yr): {gaps[0] - gaps[1]:+.5f} m")
    return pairs


def build(raw_path, save_path, history_path):
    from regenerate_lesson_worlds import ICE_INPUTS

    history = history_path.read_bytes()
    report = json.loads(history)
    saved = save_path.read_bytes()
    raw = raw_path.read_bytes()
    stamp = lesson.engine_input_fingerprint(ROOT)
    inputs = ((raw_path, raw), (save_path, saved), (history_path, history))
    expected = {path.name: hashlib.sha256(payload).hexdigest() for path, payload in inputs}
    record = history_path.with_name(ICE_INPUTS)
    if not record.exists() or json.loads(record.read_bytes()) != {"engine_input": stamp, "sha256": expected}:
        raise ValueError("stale or mismatched Earth inputs, regenerate the ice and sea lesson")
    check_history(report, raw, saved)
    if (report["source_save"], report["settled_save"]) != (raw_path.name, save_path.name):
        raise ValueError("settlement record names different saves")
    total = persistence.load_world_bytes(raw).ocean_water_volume_m3
    source = {
        "seed": 1, "node_density": lesson.DENSITY, "climate_density": 4, "total_m3": total,
        "save_name": save_path.name, "sha256": report["settled_sha256"],
        "raw_name": raw_path.name, "raw_sha256": report["source_sha256"],
        "settled_years": int(report["years"]), "rule": report["rule"],
    }
    data = {
        "schema": 3, "prepared": datetime.now(timezone.utc).date().isoformat(),
        "engine_revision": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "source": source, "control": lesson.CONTROL, "pairs": experiment(saved, total),
    }
    data["fingerprints"] = {"content": lesson_dataset.content_fingerprint(data), "engine_input": stamp}
    lesson.validate(data)
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("raw", "save", "history", "out"):
        parser.add_argument("--" + name, required=True, type=Path)
    args = parser.parse_args()
    import regenerate_lesson_worlds

    if regenerate_lesson_worlds._dirty():
        raise ValueError("commit backend and bin changes before preparing the ice and sea lesson")
    data = build(args.raw, args.save, args.history)
    args.out.write_text(json.dumps(data, indent=1, sort_keys=True, allow_nan=False) + "\n")
    lesson.load(args.out)


if __name__ == "__main__":
    main()
