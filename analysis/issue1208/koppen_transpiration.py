#!/usr/bin/env python3
"""#1208 probe: does store-derived transpiration recycling improve Köppen agreement on the Earth map?

Scratch diagnostic, not a candidate model. Run it with the venv of a worktree at PR #1207's head and
point `--backend` at that worktree's `backend/`:

    <pr1207-tree>/backend/.venv/bin/python analysis/issue1208/koppen_transpiration.py \
        --backend <pr1207-tree>/backend --scorer-commit 7ca1402e0f339c54c86984e0e35e918894f4ef5a \
        --save "$HOME/Documents/Mantle-Bloom Saves/earth-etopo2022.bloom" \
        --koppen "$HOME/mantle-bloom-captures/issue1191/koppen_geiger_0p1.tif" \
        --observed "$HOME/mantle-bloom-captures/issue1191/beck_annual.npz" --out <out.json>

Each arm replaces `coupled_climate._recycling`, the fraction of lagged local rain returned to the
air, then spins the climate up at age 0 until land rain settles (the #1192 scorer's own procedure)
and scores the `modelled_t_modelled_p` arm of the #1192 classifier, as #1207 does. The arms differ
only in that fraction. Not a production path: the bucket runs in pure Python.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import subprocess
import sys
import time
from pathlib import Path
from types import ModuleType

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "bin" / "debug"))
import rfc0016_land_store as store  # noqa: E402  (G1a's bucket helpers; pure numpy)

CONTINENTALITY = 0.5  # design choice: the moisture grid has no continentality field
RECYCLING_MAX = 0.35  # the humidity solver rejects a recycling fraction above this (lfpm.solve_lfpm_humidity_rates)
METRICS = ("exact", "major", "near")


def load_scorer(backend: Path, commit: str) -> ModuleType:
    source = subprocess.check_output(["git", "show", f"{commit}:bin/debug/koppen_score.py"], cwd=backend, text=True)
    module = ModuleType("koppen_score_1192")
    module.__file__ = str(backend.parent / "bin/debug/koppen_score.py")
    exec(compile(source, module.__file__, "exec"), module.__dict__)
    return module


class Recycling:
    """The recycling fraction by arm. `mode` is none, biome, transpiration or unstressed."""

    def __init__(self, mode, scale, capacity, depletion_p, climate, biomes, original):
        self.mode, self.scale, self.capacity, self.p = mode, scale, capacity, depletion_p
        self.climate, self.biomes, self.original = climate, biomes, original
        self.stores: np.ndarray | None = None
        self.last: dict = {}

    def __call__(self, world, geometry, land_temperature, is_ocean, lagged_rain):
        if self.mode == "none" or lagged_rain is None:
            return np.zeros_like(land_temperature)
        if self.mode == "biome":
            fraction = self.original(world, geometry, land_temperature, is_ocean, lagged_rain)
            return np.clip(fraction * self.scale, 0.0, 1.0)
        return self.transpiration(world, geometry, land_temperature, is_ocean, lagged_rain)

    def transpiration(self, world, geometry, land_temperature, is_ocean, lagged_rain):
        biomes, climate = self.biomes, self.climate
        lat = np.degrees(geometry.coarse.lat_rad)
        tilt = world.axial_tilt_deg
        classes = biomes.classify_koppen(land_temperature, lagged_rain, lat, axial_tilt_deg=tilt)
        split = store.transpiration_split_table(biomes)[classes]
        land = (~is_ocean) & (lagged_rain > 0.0)
        amplitude = biomes.seasonal_temp_amplitude(lat, np.full_like(lat, CONTINENTALITY), tilt)
        rain, demand = store.monthly_forcing(
            lat[land], land_temperature[land], amplitude[land], lagged_rain[land], tilt,
            climate.SOLAR_CONSTANT_W_M2 * world.solar_multiplier, biomes,
        )
        capacity = self.capacity
        critical = (1.0 - self.p) * capacity
        et = np.zeros(land.sum())
        if self.mode == "unstressed":
            et = demand.sum(axis=0)
        else:
            if self.stores is None or self.stores.shape != is_ocean.shape:
                self.stores = np.full(is_ocean.shape, 0.5 * capacity)
            opening = self.stores[land]
            for index in range(len(opening)):
                current = opening[index]
                for year in range(1, store.MAX_SPIN_YEARS + 1):
                    previous = current
                    current, et_year, _ = store.year_update(
                        current, rain[:, index], demand[:, index], capacity, critical
                    )
                    if abs(current - previous) <= store.REPEAT_TOLERANCE * capacity:
                        break
                opening[index], et[index] = current, et_year
            self.stores[land] = opening
        transpiration = split[land] * et
        fraction = np.zeros_like(land_temperature)
        fraction[land] = np.clip(transpiration / lagged_rain[land], 0.0, RECYCLING_MAX)
        self.last = {
            "land_pixels": int(land.sum()),
            "mean_transpiration_mm": float(transpiration.mean()),
            "mean_recycling": float(fraction[land].mean()),
            "share_capped_at_max": float((transpiration / lagged_rain[land] >= RECYCLING_MAX).mean()),
        }
        return fraction


def land_mean(climate_cache, field):
    cell = ~climate_cache.is_ocean
    weight = np.cos(np.radians(climate_cache.lat_deg))[:, None] * np.ones_like(field)
    return float(np.average(field[cell], weights=weight[cell]))


def spin_up(world, climate, tolerance, limit):
    height, width = climate.grid_dimensions(world.climate_density)
    changes = []
    for _ in range(limit):
        before = world.climate_cache
        history = before.moisture_history
        world.climate_cache = dataclasses.replace(
            before, moisture_history=dataclasses.replace(history, elapsed_years=history.elapsed_years - 1.0)
        )
        after = climate.compute_climate(world, height, width)
        world.climate_cache = after
        old, new = before.precipitation_mm[~before.is_ocean], after.precipitation_mm[~after.is_ocean]
        changes.append(float(np.abs(new - old).mean() / old.mean()))
        if changes[-1] < tolerance:
            break
    return changes


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--backend", type=Path, required=True)
    parser.add_argument("--scorer-commit", required=True)
    for name in ("save", "koppen", "observed", "out"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--arms", nargs="+", default=["none", "biome", "biome-0.98", "biome-1.02", "transp", "unstressed"])
    parser.add_argument("--spinup-max", type=int, default=8)
    args = parser.parse_args()

    sys.path.insert(0, str(args.backend))
    from app import persistence
    from app.hydroclimate import biomes, climate, coupled_climate
    from PIL import Image

    scorer = load_scorer(args.backend, args.scorer_commit)
    setattr(Image, "MAX_IMAGE_PIXELS", None)
    reference = np.asarray(Image.open(args.koppen))
    ref_lat = 90 - (np.arange(reference.shape[0]) + 0.5) * 180 / reference.shape[0]
    ref_lon = -180 + (np.arange(reference.shape[1]) + 0.5) * 360 / reference.shape[1]
    lat, lon = scorer.fibonacci_latlon(scorer.N_POINTS)
    truth = scorer.nearest(ref_lat, ref_lon, reference, lat, lon).astype(int)
    continent = scorer.continent_of(lat, lon)
    observed = np.load(args.observed)
    original = coupled_climate._recycling
    results = {}

    for arm in args.arms:
        started = time.time()
        mode, _, scale = arm.partition("-")
        recycling = Recycling(
            {"none": "none", "biome": "biome", "transp": "transpiration", "unstressed": "unstressed"}[mode],
            float(scale) if scale else 1.0, 300.0, 0.5, climate, biomes, original,
        )
        coupled_climate._recycling = recycling
        world = persistence.load_world_bytes(args.save.read_bytes())
        world.climate_cache = None
        climate.compute_climate_cached(world)
        changes = [] if mode == "none" else spin_up(world, climate, 0.005, args.spinup_max)
        cached = world.climate_cache
        arms, errors = scorer.observed_arms(world, biomes, observed, lat, lon)
        scores = scorer.score(truth, arms["modelled_t_modelled_p"], continent)
        results[arm] = {
            **{metric: scores[metric] for metric in METRICS},
            "spinup_relative_rain_change": changes,
            "land_rain_mm_area_weighted": land_mean(cached, cached.precipitation_mm),
            "annual_land_errors": errors,
            "recycling": recycling.last,
            "seconds": round(time.time() - started, 1),
        }
        print(arm, {metric: round(100 * results[arm][metric], 2) for metric in METRICS}, results[arm]["seconds"], "s", flush=True)
        coupled_climate._recycling = original
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps({"scorer_commit": args.scorer_commit, "save": args.save.name, "arms": results}, indent=1) + "\n")


if __name__ == "__main__":
    main()
