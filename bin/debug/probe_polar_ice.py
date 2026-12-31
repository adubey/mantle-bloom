"""Fixed-bed #1485 control/fix. Run from the selected engine tree, using its venv.

    backend/.venv/bin/python <issue-tree>/bin/debug/probe_polar_ice.py \
        --data <prepared-data> --out <captures> run --arm control --interval 100

Prepare observations with polar_observations.py. Use a fresh process per arm.
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict
from functools import lru_cache
import json
from pathlib import Path
import resource
import subprocess
import sys
import time
from unittest.mock import patch

import numpy as np
from scipy.spatial import cKDTree

ROOT = Path.cwd().resolve() if __name__ == "__main__" else Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT / "bin/debug")]
import build_earth_save as earth  # noqa: E402
from probe_1451_grounding import _verify_backend_origin, sha256_file  # noqa: E402
from sea_ice_extent_stats import cell_areas_km2  # noqa: E402

from app import geometry, persistence, planet, plates  # noqa: E402
from app.hydroclimate import (  # noqa: E402
    biomes, climate, climate_grid, erosion, eustasy, hydrology, ice_sheet, reservoir_run as rr, sea_ice, settle,
)


def regions(lat, lon):
    # Approximate Nares and Davis Strait divides. Include peripheral ice in
    # both sheet domains, leaving RGI 05 and 19 out of the comparison.
    west = np.interp(lat, [58, 66, 73, 78, 81, 83], [-49, -60, -63, -74, -65, -60])
    east = np.interp(lat, [58, 66, 70, 84], [-37, -30, -10, 0])
    greenland = (lat >= 58) & (lat < 84.5) & (lon >= west) & (lon < east)
    antarctica = lat < -60
    return dict(greenland=greenland, antarctica=antarctica, other=~(greenland | antarctica))


def band_totals(obs, ocean):
    bed, area, h = (obs[k].astype(float) for k in ("bed", "area", "h"))
    bins = np.searchsorted([0, 200, 500, 1000], -bed)
    result = {}
    for name, select in (("connected", ocean), ("inland", ~ocean)):
        mask = select & obs["grounded"]
        result[name] = {
            key: np.bincount(bins[mask], weights=value[mask], minlength=5).round(2).tolist()
            for key, value in (("km2", area), ("km3", area * h / 1000))
        }
    return result


def reference(data, points, ocean, imported):
    tree = cKDTree(points)
    results = {}
    for name in ("greenland", "antarctica"):
        with np.load(data / f"{name}.npz") as f:
            obs = dict(f)
        lat, lon = obs["lat"], obs["lon"]
        keep = regions(lat, lon)[name]
        obs = {k: v[keep] for k, v in obs.items()}
        xyz = geometry.latlon_to_xyz(np.radians(lat[keep]), np.radians(lon[keep]))
        idx = tree.query(xyz)[1]
        result = band_totals(obs, ocean[idx])
        if hasattr(earth, "unloaded_bed"):
            rebound = earth.unloaded_bed(obs["bed"].astype(float), obs["h"].astype(float), ocean[idx])
            result["unloaded"] = band_totals(dict(obs, bed=rebound), ocean[idx])
        shelf = ~obs["grounded"]
        result["floating_km2"] = float(obs["area"][shelf].sum())
        result["floating_with_import_km2"] = float(obs["area"][shelf & (imported[idx] > 0)].sum())
        results[name] = result
    results["rgi_km2"] = json.loads((data / "regions.json").read_text())
    return results


def land_totals(area, depth, covered, masks):
    return {
        name: dict(km2=float(area[m] @ covered[m] / 1e6),
                   km3=float(area[m] @ depth[m] / 1e9))
        for name, m in masks.items()
    }


def sea_totals(lat, mask, state):
    area = cell_areas_km2(lat, mask.shape[1]) / 1e6
    categories = (state.perennial, state.fraction >= 0.5, state.perennial | state.seasonal)
    return {side: [round(float(area[mask & hemi[:, None] & ice].sum()), 5) for ice in categories]
            for side, hemi in (("north", lat > 0), ("south", lat < 0))}


@lru_cache(maxsize=1)
def observed_ice(data):
    # Both sheet files contain only ice (including shelves). Exclude a common
    # cell if the nearest observed ice sample lies within half a sample diagonal.
    with np.load(data / "sea.npz") as obs:
        lat, lon = np.meshgrid(obs["lat"], obs["lon"], indexing="ij")
    blocked = np.zeros(lat.shape, bool)
    for name, spacing in (("greenland", 2.4), ("antarctica", 2.5)):
        with np.load(data / f"{name}.npz") as sheet:
            y, x = sheet["lat"], sheet["lon"]
        # Query the small ERA grid rather than building a tree of millions of samples.
        row = np.rint((y - lat[0, 0]) / (lat[1, 0] - lat[0, 0])).astype(int)
        col = np.rint((x - lon[0, 0]) / (lon[0, 1] - lon[0, 0])).astype(int) % lon.shape[1]
        dy = y - lat[row, col]
        dx = ((x - lon[row, col] + 180) % 360 - 180) * np.cos(np.radians(y))
        near = np.hypot(dx, dy) * np.pi * 6371 / 180 <= spacing / np.sqrt(2) / 0.96
        blocked[row[near], col[near]] = True
    return blocked


def sea_snapshot(world, fields, blocked, data, path):
    lat, lon = fields.lat_deg, fields.lon_deg
    sst = fields.ocean_temperature_c
    mask = fields.is_ocean & ~blocked
    state = sea_ice.climate_grid_balance(world, lat, sst, mask, forcing=climate.forcing_for_fields(world, fields))
    with np.load(data / "sea.npz") as obs:
        # Evaluate the same model field at ERA5 cell centres on the common wet footprint.
        y, x = np.meshgrid(obs["lat"], obs["lon"], indexing="ij")
        ij = climate.grid_cell_indices(y, x, mask.shape)
        shared = obs["ocean"] & mask[ij] & ~observed_ice(data)
        common = sea_ice.balance_at(world, y, sst[ij], shared, forcing=climate.forcing_for_fields(world, fields))
        shared_area = sea_totals(obs["lat"], shared, common)
        shared_ref = {}
        for treatment, key in (("unfilled", "unfilled"), ("coast_filled", "fraction")):
            f = obs[key]
            observed = sea_ice.SeaIce(y, f == 1, (f > 0) & (f < 1), f, f)
            shared_ref[treatment] = sea_totals(obs["lat"], shared, observed)
    np.savez_compressed(path, lat=lat, lon=lon, sst=sst, ocean=fields.is_ocean, blocked=blocked,
                        fraction=state.fraction, perennial=state.perennial, shared=shared,
                        shared_fraction=common.fraction, shared_perennial=common.perennial)
    polar = fields.biome_ids == biomes.POLAR_SEA_ICE
    overlap = polar & fields.is_ocean & blocked
    mismatch = (polar != (state.fraction >= sea_ice.POLAR_SEA_ICE_FRACTION)) & fields.is_ocean
    return dict(native=sea_totals(lat, mask, state), shared=shared_area, shared_obs=shared_ref,
                overlap_cells=int(overlap.sum()), mismatch_cells=int(mismatch.sum()),
                overlap_km2=float(cell_areas_km2(lat, mask.shape[1])[overlap].sum()))


def inventory(world):
    error = eustasy.water_inventory_readout(world)["water_inventory_residual_m3"]
    return dict(level_m=world.sea_level_m, water_error_m3=error,
                tolerance_m3=eustasy.solver_tolerance_m3(world))


def changes(area, before, after):
    delta = area * (after - before) / 1e9
    return dict(gained_km3=float(delta[delta > 0].sum()), lost_km3=float(-delta[delta < 0].sum()))


def ledger_terms(ledger):
    return {k.removesuffix("_m3"): v / 1e9 for k, v in asdict(ledger).items() if k.endswith("_m3")}


class Audit:
    """Read actual solver boundaries, including rejected opening columns."""
    def __init__(self):
        self.solve = ice_sheet.step_ice
        self.losses = Counter()
        self.peak = Counter()
        self.first = None
        self.snow = None
        self.by_area = None

    def observe(self, points, neighbors, area, elevation, deflection, level, depth,
                forcing, cover, ocean, years, *args, **kwargs):
        before = depth.copy()
        bed = elevation - deflection
        result = self.solve(points, neighbors, area, elevation, deflection, level, depth,
                            forcing, cover, ocean, years, *args, **kwargs)
        new, _, ice = result
        if self.snow is not None:
            # The historical engine credited bare shelf snow. Match each
            # solver's own rule when splitting a body across regions.
            marine = ocean if hasattr(ice_sheet, "imported_profile") else None
            self.snow += snowfall(ice, forcing, area, self.by_area, marine)
        deep = ocean & (level - bed > 500)
        floating = ~deep & ~ice_sheet.is_grounded(before, bed, level, ocean)
        if np.any(new[deep] > 0):
            raise ValueError("deep ocean ice at solve closure")
        if self.first is None:
            self.first = before
        self.losses["deep_km3"] += float(area[deep] @ before[deep] / 1e9)
        self.losses["flotation_km3"] += float(area[floating] @ before[floating] / 1e9)
        if years == 0:
            self.losses.update(changes(area, before, new))
            self.losses.update(ledger_terms(ice.ledger))
        return result

    def check(self, world, area):
        hydro = world.hydrology_cache
        ice, water = hydro.ice.ledger, hydro.glacier_water_ledger
        denom = max(ice.opening_m3 + ice.accumulation_m3 + ice.lake_cap_transfer_m3, 1)
        inv = inventory(world)
        land = hydro.land_water_ledger
        values = dict(land=abs(land.residual_m3) / max(1, land.rain_m3 + land.meltwater_m3),
                      ice=abs(ice.residual_m3) / denom,
                      volume=abs(area @ hydro.glacier_depth - ice.closing_m3) / denom,
                      glacier_water=abs(water.residual_m3) / max(1, water.opening_m3 + water.external_input_m3),
                      inventory=abs(inv["water_error_m3"]) / inv["tolerance_m3"])
        for k, v in values.items():
            if not np.isfinite(v) or v > (1 if k == "inventory" else 1e-10):
                raise ValueError(f"failed {k} budget: {v}")
            self.peak[k] = max(self.peak[k], float(v))
        return ledger_terms(ice)


def modern(world):
    world.atmosphere_mode = "composition"
    world.background_pressure_bar = planet.EARTH_BACKGROUND_PRESSURE_BAR
    world.co2_ppm = 400.0
    world.ice_age_period_years = 0.0
    world.simulate_glacier_march = True


def import_bins(raw, bed, imported):
    thin = np.where(raw <= 5, raw, 0)
    rejected = (raw > 5) & (imported == 0)
    deep = np.where(rejected & (bed <= -500), raw, 0)
    shallow = np.where(rejected & (bed > -500), raw, 0)
    return dict(raw=raw, thin=thin, deep=deep, shallow_rejected=shallow, imported=imported)


def build(data):
    grids = [earth.load_etopo_grid(data / f"ETOPO_2022_v1_60s_N90W180_{k}.tif")
             for k in ("bed", "surface")]
    finish = earth.finish_generation
    audit = Audit()
    record = {}

    def before_bootstrap(world, *args, **kwargs):
        modern(world)
        points, ordered = plates.gather_node_positions(world.plates)
        _, area = eustasy.hypsometry(world)
        lat, lon = np.degrees(geometry.xyz_to_latlon(points))
        masks = regions(lat, lon)
        bed, surface = (earth.sample_equirectangular_bilinear(g, points) for g in grids)
        raw = np.maximum(surface - bed, 0)
        imported = plates.collect_all_glacier_depth(ordered)
        for label, column in import_bins(raw, bed, imported).items():
            record[label] = land_totals(area, column, column > 0, masks)
        if hasattr(earth, "unloaded_bed"):
            realized = plates.collect_all_elevation(ordered)
            ocean = hydrology.connected_ocean_mask(points, realized, 0., areas_m2=area)
            candidate = earth.import_columns(realized, bed, surface, ocean)
            floating = (raw > 5.) & ~ice_sheet.is_grounded(raw, realized, 0., ocean)
            excluded = (raw > 5.) & ~floating & (candidate == 0.)
            for key, mask in (("flotation", floating), ("shelf_limit", excluded),
                              ("column_cap", (candidate > 0.) & (imported == 0.))):
                record[key] = land_totals(area, raw * mask, mask, masks)
        yield from finish(world, *args, **kwargs)
        record["reference"] = reference(data, points, world.hydrology_cache.is_ocean, imported)
        record["seeding"] = changes(area, imported, audit.first)
        record["new_seed_km3"] = float(area[imported == 0] @ audit.first[imported == 0] / 1e9)
        record["zero"] = dict(audit.losses)
        record["opening"] = inventory(world)

    with patch.object(earth, "finish_generation", before_bootstrap), patch.object(ice_sheet, "step_ice", audit.observe):
        world = earth.build_earth_world(*grids, node_density=4, climate_density=4, seed=1)
    return world, record


def dump(path, result):
    path.write_text(json.dumps(result, indent=2, allow_nan=False, default=float) + "\n")


def provenance(data):
    origins = _verify_backend_origin(ROOT)
    if not Path(earth.__file__).resolve().is_relative_to(ROOT / "bin/debug"):
        raise ValueError("wrong Earth builder")
    helpers = ["bin/debug/" + k + ".py" for k in ("build_earth_save", "probe_1451_grounding", "sea_ice_extent_stats")]
    if subprocess.check_output(["git", "status", "--porcelain", "--", "backend", *helpers]):
        raise ValueError("commit engine changes before building or replaying")
    return dict(commit=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
                rust=sha256_file(Path(origins["rust_file"])),
                probe=sha256_file(Path(__file__)),
                references={k: sha256_file(data / k) for k in ("sea.npz", "antarctica.npz", "greenland.npz", "regions.json")},
                inputs={p.name: sha256_file(p) for p in sorted(data.glob("ETOPO_2022_v1_60s_N90W180_*.tif"))})


def init_arm(args, path):
    start = time.monotonic()
    meta = provenance(args.data)
    world, record = build(args.data)
    saved = path / "start.bloom"
    saved.write_bytes(persistence.save_world_bytes(world))
    dump(path / "build.json", dict(**meta, **record, sha256=sha256_file(saved),
                                   seconds=time.monotonic() - start))
    print("Built", saved.name, record["opening"], flush=True)


def wet_columns(h, grounded):
    wet = h.is_ocean & (h.glacier_depth > 0)
    return wet & grounded, wet & ~grounded


def forcing_audit(world, fields, area, masks, grounded):
    h = world.hydrology_cache
    y, x = np.degrees(geometry.xyz_to_latlon(h.points))
    ij = climate.grid_cell_indices(y, x, fields.is_ocean.shape)
    z = plates.collect_all_elevation(world.plates)
    land = ~h.is_ocean
    marine, floating = wet_columns(h, grounded)
    node = erosion.sample_climate_at_nodes(world, fields, h.points, z)
    sample = getattr(node, "glacier_temperature_c", node.temperature_c)
    # Compare each exposure separately. The land diagnostic is already on
    # the reference height for positive beds, at zero over negative beds.
    lapse = climate.air_temperature_at_elevation(node.temperature_c, np.maximum(fields.elevation_m[ij], 0), z)
    air = climate.air_temperature_at_elevation(fields.land_temperature_c[ij],
                                               np.maximum(fields.elevation_m[ij], 0), z)
    groups = {"coastal": (land & fields.is_ocean[ij], air),
              "marine": (marine, air), "floating": (floating, air),
              "lapse": (land & ~fields.is_ocean[ij] & (h.glacier_depth > 0), lapse)}
    result = {}
    for name, region in masks.items():
        for kind, (select, alt) in groups.items():
            m = select & region
            if m.any():
                result[name + "_" + kind] = dict(
                    km2=area[m].sum() / 1e6, km3=area[m] @ h.glacier_depth[m] / 1e9,
                    mean_bias_c=np.average((sample - alt)[m], weights=area[m]),
                    mae_c=np.average(abs(sample - alt)[m], weights=area[m]))
    return result


def solve(world, cloud, rain):
    grid = climate_grid.build_grid(*climate.grid_dimensions(world.climate_density))[2]
    wet = rr._connected_ocean_on_grid(world, *cloud, grid)
    fields, read = rr.solve_climate(world, cloud, rain, wet)
    return fields, rr.damped_lagged_rain(rain, read.coarse_rain_mm, rr.DEFAULT_DAMPING)


def checkpoint(world, rain, args, path, label, year):
    # A fresh climate must not change the next step's ocean, moisture or rain cache.
    blob = persistence.save_world_bytes(world)
    copy = persistence.load_world_bytes(blob)
    h = copy.hydrology_cache
    eustasy._update_hydrology_ocean_mask(copy, h, eustasy.trapped_water_volume_m3(copy))
    cloud = plates.gather_node_positions(copy.plates)
    fields, _ = solve(copy, cloud, rain)
    elevation, area = eustasy.hypsometry(copy)
    bed = elevation - plates.collect_all_ice_load_deflection(copy.plates)
    lat, lon = np.degrees(geometry.xyz_to_latlon(h.points))
    masks = regions(lat, lon)
    grounded = ice_sheet.is_grounded(h.glacier_depth, bed, world.sea_level_m, h.is_ocean)
    covered = np.where(grounded, h.ice.covered, 0)
    depth = np.where(grounded, h.glacier_depth, 0)
    idx = cKDTree(h.points).query(fields.world_xyz)[1]
    sea = sea_snapshot(copy, fields, grounded[idx], args.data, path / f"{label}-sea.npz")
    np.savez_compressed(path / f"{label}-land.npz", lat=lat, lon=lon, covered=covered, depth=depth, area=area, elevation=elevation)
    if label in ("settled", "later"):
        climate.publish_climate(copy, fields)
        saved = path / f"{label}.bloom"
        saved.write_bytes(persistence.save_world_bytes(copy))
        check = persistence.load_world_bytes(saved.read_bytes()).climate_cache
        with np.load(path / f"{label}-sea.npz") as pair:
            np.testing.assert_array_equal(check.biome_ids, fields.biome_ids)
            np.testing.assert_array_equal(check.is_ocean, pair["ocean"])
            np.testing.assert_array_equal(check.ocean_temperature_c, pair["sst"])
    return dict(year=year, **inventory(world), sea=sea, land=land_totals(area, depth, covered, masks),
                forcing=forcing_audit(copy, fields, area, masks, grounded),
                water_km3=area @ eustasy.ice_water_column_m(world) / 1e9,
                ungrounded_km3=area @ (h.glacier_depth - depth) / 1e9)


def snowfall(ice, forcing, area, area_split=None, ocean=None):
    # The Rust solve returns exact per-body totals. Apportion a straddling body
    # by the local rates on its final profile (plastic.rs::budget_rates). A
    # root solve can rescale the final cover, so this split is an estimate.
    snow = np.zeros_like(area)
    acc = forcing.rates(ice.thickness)[0]
    bare, melt, _ = forcing.rates(np.zeros_like(area))
    feeds = bare > melt
    if ocean is not None:
        feeds &= ~ocean
    weights = area * (ice.covered * acc + (1 - ice.covered) * np.where(feeds, bare, 0))
    for body in ice.bodies:
        if body.accumulation_m3 <= 0:
            continue
        idx = body.domain_nodes
        w = weights[idx]
        if len(idx) < ice_sheet.ICE_BODY_MIN_NODES or w.sum() == 0:
            idx = body.nodes
            w = area[idx] * acc[idx]
            if w.sum() == 0:
                w = area[idx]
        snow[idx] += body.accumulation_m3 * w / w.sum()
        if area_split is not None:
            u = body.domain_nodes
            alt = area[u] * ice.covered[u]
            if alt.sum() == 0:
                u, alt = body.nodes, area[body.nodes]
            area_split[u] += body.accumulation_m3 * alt / alt.sum()
    return snow


def net_import(change, accumulation, lake, released, calved):
    return change - accumulation - lake + released + calved


def advance(world, cloud, fields, dt, area, masks, regional, audit):
    before = plates.collect_all_glacier_depth(cloud[1])
    lake = np.zeros_like(area)
    transfer = hydrology._transfer_lake_cap

    def handoff(cap, mask, *args):
        lake[mask] += cap[mask] * area[mask] * ice_sheet.RHO_WATER / ice_sheet.RHO_ICE
        return transfer(cap, mask, *args)

    audit.snow = np.zeros_like(area)
    audit.by_area = np.zeros_like(area)
    with patch.object(hydrology, "_transfer_lake_cap", handoff):
        hydro = rr._solve_hydrology(world, cloud, fields, dt)
    ice = hydro.ice
    for name, mask in masks.items():
        def volume(d, selected=mask):
            return area[selected] @ d[selected] / 1e9

        change = volume(hydro.glacier_depth - before)
        acc = audit.snow[mask].sum() / 1e9
        cap = lake[mask].sum() / 1e9
        released = volume(ice.ice_release_depth_m)
        calved = ice.calved_m3[mask].sum() / 1e9
        regional[name].update(dict(
            change=change, accumulation=acc, lake=cap,
            net_import=net_import(change, acc, cap, released, calved),
            net_import_by_area=net_import(change, audit.by_area[mask].sum() / 1e9, cap, released, calved),
            wet_surface=volume(ice.surface_melt_depth_m * hydro.is_ocean),
            surface=volume(ice.surface_melt_depth_m), bare=volume(ice.bare_snowmelt_depth_m),
            released=released, calved=calved,
            flow_through=ice.balance_flux_m3_per_yr[mask].sum() * dt / 1e9))
    np.testing.assert_allclose(audit.snow.sum(), ice.ledger.accumulation_m3, rtol=1e-10, atol=1)
    np.testing.assert_allclose(lake.sum(), ice.ledger.lake_cap_transfer_m3, rtol=1e-10, atol=1)
    np.testing.assert_allclose(sum(r["net_import"] for r in regional.values()), 0, atol=1e-4)
    rr.commit_hydrology_state(world, cloud[1], hydro)
    world.hydrology_cache = hydro
    world.hydrology_cache_step = world.steps_taken
    eustasy.update_sea_level(world, partial_fill=True)
    return hydro


def check_build(saved, meta, build_info):
    if sha256_file(saved) != build_info["sha256"] or any(meta[k] != build_info.get(k) for k in meta):
        raise ValueError("mismatched build")


def checkpoint_label(year, dt, settled):
    if settled is not None:
        return {settled: "settled", settled + 1000: "later"}.get(year)
    return {0: "start", dt: "first", 30000: "limit"}.get(year)


def replay(args, path):
    start = time.monotonic()
    dt = args.interval
    saved = path / "start.bloom"
    meta = provenance(args.data)
    build_info = json.loads((path / "build.json").read_text())
    check_build(saved, meta, build_info)
    meta["start_sha256"] = build_info["sha256"]
    world = persistence.load_world_bytes(saved.read_bytes())
    world.glacier_step_years = dt
    path = path / str(dt)
    path.mkdir(exist_ok=True)
    cloud = plates.gather_node_positions(world.plates)
    bed, area = eustasy.hypsometry(world)
    masks = regions(*np.degrees(geometry.xyz_to_latlon(cloud[0])))
    regional = {k: Counter() for k in masks}
    rain = rr._saved_lagged_rain(world)
    audit = Audit()
    history, totals = [], Counter()
    checkpoints = {}
    settled = None
    for year in range(0, 31001, dt):
        if settled is None and settle.is_settled(history, 1000):
            settled = year
        label = checkpoint_label(year, dt, settled)
        if label:
            if not np.array_equal(bed, plates.collect_all_elevation(world.plates)):
                raise ValueError("bed moved")
            point = checkpoint(world, rain, args, path, label, year)
            point.update(ledger=dict(totals), rejected=dict(audit.losses), regional=regional)
            checkpoints[label] = json.loads(json.dumps(point, default=float))
            dump(path / "summary.json", dict(**meta, interval=dt, checkpoints=checkpoints,
                                             peak_errors=dict(audit.peak), seconds=time.monotonic() - start,
                                             rss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss))
            print(label, year, point["water_km3"], audit.peak, flush=True)
            if label in ("later", "limit"):
                break
        if year % 1000 == 0:
            fields, rain = solve(world, cloud, rain)
        with patch.object(ice_sheet, "step_ice", audit.observe):
            hydro = advance(world, cloud, fields, dt, area, masks, regional, audit)
        terms = audit.check(world, area)
        if year == 0:
            totals["opening"] = terms["opening"]
        totals.update({k: v for k, v in terms.items() if k not in ("opening", "closing")})
        totals["closing"] = terms["closing"]
        history.append(settle._point(world, hydro, area, year + dt, dt))
        if (year + dt) % 1000 == 0:
            print(year + dt, totals["closing"], flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run")
    run.add_argument("--arm", required=True)
    run.add_argument("--interval", type=int, choices=(100, 250), required=True)
    run.add_argument("--build-only", action="store_true")
    args = parser.parse_args()
    path = args.out / args.arm
    path.mkdir(exist_ok=True, parents=True)
    if args.build_only or not (path / "start.bloom").exists():
        init_arm(args, path)
    if not args.build_only:
        replay(args, path)


if __name__ == "__main__":
    main()
