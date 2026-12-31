"""Fixed-bed #1485 control/fix. Run from the selected engine tree, using its venv.

    backend/.venv/bin/python <issue-tree>/bin/debug/probe_polar_ice.py \
        --data <prepared-data> --out <captures> run --arm control --interval 100

Prepare observations with polar_observations.py. Use a fresh process per arm.
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict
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
    climate, eustasy, ice_sheet, reservoir_run as rr, sea_ice, settle,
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


def sea_snapshot(world, fields, blocked, data, path):
    lat, lon = fields.lat_deg, fields.lon_deg
    sst = fields.ocean_temperature_c
    mask = fields.is_ocean & ~blocked
    state = sea_ice.climate_grid_balance(world, lat, sst, mask, forcing=climate.forcing_for_fields(world, fields))
    with np.load(data / "sea.npz") as obs:
        # Evaluate the same model field at ERA5 cell centres on the common wet footprint.
        y, x = np.meshgrid(obs["lat"], obs["lon"], indexing="ij")
        ij = climate.grid_cell_indices(y, x, mask.shape)
        shared = obs["ocean"] & mask[ij]
        common = sea_ice.balance_at(world, y, sst[ij], shared, forcing=climate.forcing_for_fields(world, fields))
        shared_area = sea_totals(obs["lat"], shared, common)
        observed = obs["fraction"]
        obs_state = sea_ice.SeaIce(y, observed == 1, (observed > 0) & (observed < 1), observed, observed)
        shared_ref = sea_totals(obs["lat"], shared, obs_state)
    np.savez_compressed(path, lat=lat, lon=lon, sst=sst, ocean=fields.is_ocean, blocked=blocked,
                        fraction=state.fraction, perennial=state.perennial)
    return dict(native=sea_totals(lat, mask, state), shared=shared_area, shared_obs=shared_ref)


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

    def observe(self, points, neighbors, area, elevation, deflection, level, depth,
                forcing, cover, ocean, years, *args, **kwargs):
        before = depth.copy()
        bed = elevation - deflection
        result = self.solve(points, neighbors, area, elevation, deflection, level, depth,
                            forcing, cover, ocean, years, *args, **kwargs)
        new, _, ice = result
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
        values = dict(ice=abs(ice.residual_m3) / denom,
                      volume=abs(area @ hydro.glacier_depth - ice.closing_m3) / denom,
                      glacier_water=abs(water.residual_m3) / max(1, water.opening_m3 + water.external_input_m3),
                      inventory=abs(inv["water_error_m3"]) / inv["tolerance_m3"])
        for k, v in values.items():
            self.peak[k] = max(self.peak[k], float(v))
        return ledger_terms(ice)


def modern(world):
    world.atmosphere_mode = "composition"
    world.background_pressure_bar = planet.EARTH_BACKGROUND_PRESSURE_BAR
    world.co2_ppm = 400.0
    world.ice_age_period_years = 0.0
    world.simulate_glacier_march = True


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
        for label, column in (("raw", raw), ("thin", np.where(raw <= 5, raw, 0)),
                              ("deep", np.where(bed <= -500, raw, 0)), ("imported", imported)):
            record[label] = land_totals(area, column, column > 0, masks)
        yield from finish(world, *args, **kwargs)
        record["reference"] = reference(data, points, world.hydrology_cache.is_ocean, imported)
        record["seeding"] = changes(area, imported, audit.first)
        record["new_seed_km3"] = float(area[imported == 0] @ audit.first[imported == 0] / 1e9)
        record["zero"] = dict(audit.losses)
        record["opening"] = inventory(world)

    with patch.object(earth, "finish_generation", before_bootstrap), patch.object(ice_sheet, "step_ice", audit.observe):
        world = earth.build_earth_world(*grids, node_density=4, climate_density=4, seed=1)
    return world, record
