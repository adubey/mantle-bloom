#!/usr/bin/env python3
"""#1208 probe: Köppen agreement after several water steps, with groundwater and transpiration proxies.

Scratch diagnostic, not a candidate model. A water step is `step_world` with plate movement off, so
climate, erosion, rivers and the lake solve run and the plates stay put. Lakes start empty on the Earth
map and fill; the humidity feedback sees them through land water fraction, and recycling sees last
step's rain. Run it from a tree at PR #1207's head with this directory's scripts copied into that
tree's analysis/issue1208 (probe_arms and lag_probe resolve the backend from their own location):

    <tree>/backend/.venv/bin/python analysis/issue1208/koppen_water_steps.py --arm base|sham|transp|unstressed|leak|lag|all \
        --save <earth-etopo2022.bloom> --koppen <koppen_geiger_0p1.tif> --observed <beck_annual.npz> --out <dir>

Arms (one per process, deterministic):
  base        production recycling (biome proxy), lakes as modelled
  sham        base with land runoff x 0.998
  transp      recycling from the G1a root-zone store's transpiration (persisting between steps)
  unstressed  recycling from unstressed transpiration (groundwater-fed plants), capped at the solver's 0.35
  leak        every lake loses 0.3 m/yr that is not returned (the #1208 loss arm, a groundwater-loss proxy)
  lag         land runoff reaches lakes through a linear store of 1,000 years (a groundwater-lag proxy)
  all         transp + leak + lag together
The lake solve uses 100-year slices without early stop in every arm, so a lag inside a 1,000-year step resolves.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "bin" / "debug"))
sys.path.insert(0, str(HERE))

import koppen_transpiration as kt  # noqa: E402
import lag_probe  # noqa: E402
import probe_arms  # noqa: E402

from app import persistence  # noqa: E402
from app import world as world_mod  # noqa: E402
from app.hydroclimate import biomes, breaching, climate, coupled_climate  # noqa: E402
from PIL import Image  # noqa: E402

STEPS, STEP_YEARS = 10, 1000.0
CHECKPOINTS = (1, 2, 3, 5, 10)
SCORER_COMMIT = "7ca1402e0f339c54c86984e0e35e918894f4ef5a"


def install(arm: str) -> None:
    original = coupled_climate._recycling
    mode = {"transp": "transpiration", "unstressed": "unstressed", "all": "transpiration"}.get(arm)
    if mode:
        coupled_climate._recycling = kt.Recycling(mode, 1.0, 300.0, 0.5, climate, biomes, original)
    if arm in ("leak", "all"):
        probe_arms.patch("leak")
    if arm in ("lag", "all"):
        lag_probe.install_point_capture()
        lag_probe.install_lag(1000.0)
    if arm == "sham":
        runoff = breaching.runoff_mm
        breaching.runoff_mm = lambda p, pet: 0.998 * runoff(p, pet)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--arm", required=True, choices=("base", "sham", "transp", "unstressed", "leak", "lag", "all"))
    for name in ("save", "koppen", "observed", "out"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--steps", type=int, default=STEPS)
    args = parser.parse_args()

    scorer = kt.load_scorer(ROOT / "backend", SCORER_COMMIT)
    setattr(Image, "MAX_IMAGE_PIXELS", None)
    reference = np.asarray(Image.open(args.koppen))
    ref_lat = 90 - (np.arange(reference.shape[0]) + 0.5) * 180 / reference.shape[0]
    ref_lon = -180 + (np.arange(reference.shape[1]) + 0.5) * 360 / reference.shape[1]
    lat, lon = scorer.fibonacci_latlon(scorer.N_POINTS)
    truth = scorer.nearest(ref_lat, ref_lon, reference, lat, lon).astype(int)
    continent = scorer.continent_of(lat, lon)
    observed = np.load(args.observed)

    install(args.arm)
    world = persistence.load_world_bytes(args.save.read_bytes())
    world.simulate_plate_movement = False
    world.lake_step_years = 100.0
    world.lake_stop_mode = "exhaust"
    rows = []
    started = time.perf_counter()
    for step in range(1, args.steps + 1):
        world_mod.step_world(world, STEP_YEARS)
        if step not in CHECKPOINTS:
            continue
        arms, errors = scorer.observed_arms(world, biomes, observed, lat, lon)
        scores = scorer.score(truth, arms["modelled_t_modelled_p"], continent)
        cached = world.climate_cache
        lake = probe_arms.metrics(world)
        rows.append({
            "step": step, "elapsed_years": world.elapsed_years,
            **{metric: scores[metric] for metric in kt.METRICS},
            "land_rain_mm": kt.land_mean(cached, cached.precipitation_mm),
            "land_lake_area_mkm2": lake["land_lake_area_mkm2"], "bodies_land": lake["bodies_land"],
            "volume_km3_total": lake["volume_km3_total"],
            "lake_sizes": {key: lake[key] for key in ("bodies_nodes_1_2", "bodies_nodes_3_10", "bodies_nodes_gt10", "area_mkm2_nodes_1_2", "area_mkm2_nodes_3_10", "area_mkm2_nodes_gt10", "volume_km3_nodes_1_2", "volume_km3_nodes_3_10", "volume_km3_nodes_gt10", "node_area_km2_median")},
            "annual_land_errors": errors,
        })
        print(args.arm, step, {metric: round(100 * rows[-1][metric], 2) for metric in kt.METRICS},
              round(rows[-1]["land_lake_area_mkm2"], 2), round(time.perf_counter() - started), "s", flush=True)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / f"{args.arm}.json").write_text(json.dumps(
        {"arm": args.arm, "scorer_commit": SCORER_COMMIT, "step_years": STEP_YEARS, "plates": False,
         "seconds": round(time.perf_counter() - started, 1), "checkpoints": rows}, indent=1) + "\n")


if __name__ == "__main__":
    main()
