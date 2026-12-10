#!/usr/bin/env python3
"""#1208 probe: a prescribed rainfall partition with a groundwater store, with and without lateral transport.

Scratch diagnostic, not a candidate model. See the preregistration on #1208 (comment 7593011294). Run it
from a tree at PR #1207's head with this directory's scripts copied in, after lifting the humidity
solver's recycling limit (0.35 to 0.9 in `app/hydroclimate/lfpm.py` and `backend/rust/src/lfpm.rs`, then
`bin/build_rust.py`):

    <tree>/backend/.venv/bin/python -I analysis/issue1208/koppen_rain_table.py --arm direct|local|transport|transport-wide|et65|et80|uniform65 \
        --save <earth-etopo2022.bloom> --koppen <koppen_geiger_0p1.tif> --observed <beck_annual.npz> --out <dir>
    <tree>/backend/.venv/bin/python -I analysis/issue1208/koppen_rain_table.py --selftest --save <earth.bloom>

Land rain splits into transpiration 42.5 %, direct evaporation 22.5 %, direct runoff 22.5 % and recharge 12.5 %
as a global mean. Aridity scaling: drainage = Fu-Budyko runoff with potential evaporation `K * (300 + 60 T)`,
K bisected so that the rain-weighted evapotranspiration share on the Earth map is 65 %. Drainage splits
22.5 : 12.5 into direct runoff and recharge. Arms:

  direct     recharge returns to rivers at once (no store)
  local      recharge enters a per-node aquifer that empties only by saturation overflow into that node's runoff
  transport  as local, plus lateral diffusion, D = 2e6 m^2/yr (rms spread sqrt(4 D t) = 200 km at 5,000 yr), flux to
             the less saturated neighbour weighted by the receiver's headroom (1 - s); ocean nodes are sinks
  transport-wide  the same with D = 8e6 m^2/yr (400 km)
  et65, et80  no aquifer; K calibrated on the model's own opening land rain so its rain-weighted ET share is 65 or 80 %
  uniform65   no aquifer; every land cell evapotranspires 65 % of its rain, whatever its climate

Evapotranspiration returns to the atmosphere through `coupled_climate._recycling` as the same ET share of
lagged rain. Water booked: `dry_et` carries ET plus the aquifer's change, so rain = runoff + dry_et holds.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "bin" / "debug"))
sys.path.insert(0, str(HERE))

import koppen_transpiration as kt  # noqa: E402
import probe_arms  # noqa: E402

from app import persistence  # noqa: E402
from app import world as world_mod  # noqa: E402
from app.hydroclimate import biomes, breaching, climate, coupled_climate, hydrology  # noqa: E402
from PIL import Image  # noqa: E402

STEPS, STEP_YEARS = 10, 1000.0
CHECKPOINTS = (1, 2, 3, 5, 10)
SCORER_COMMIT = "7ca1402e0f339c54c86984e0e35e918894f4ef5a"
PLANET_RADIUS_M = 6.371e6
ET_SHARE, RECHARGE_OF_DRAINAGE = 0.65, 12.5 / 35.0
TRANSPIRATION_OF_ET = 42.5 / 65.0
DIFFUSIVITY_M2_YR = 2.0e6  # rms radial spread of a pulse is sqrt(4 D t) = 200 km at 5,000 yr; transport-wide uses 8e6
CAPACITY_M = 20.0
RELEASE_MIN_BARE_SHARE = 0.01
STABLE_FRACTION = 0.2
RECYCLING_MAX = 0.5

CTX: dict = {"arm": "direct", "k": 1.0, "aquifer": None, "years": 0.0, "calls": [], "bare_share": None}


def drainage_mm(rain_mm, pet_mm):
    if CTX.get("uniform") is not None:
        return np.clip(np.asarray(rain_mm, dtype=float), 0.0, None) * (1.0 - CTX["uniform"])
    return breaching.runoff_mm(rain_mm, CTX["k"] * np.asarray(pet_mm, dtype=float))


def calibrate_k(rain_mm, temperature_c, weight, target=ET_SHARE) -> float:
    """Bisect K so the rain-weighted ET share is ET_SHARE for K * (300 + 60 T)."""
    pet = breaching.open_water_evaporation_mm(temperature_c)
    low, high = 0.05, 200.0
    for _ in range(60):
        mid = np.sqrt(low * high)
        share = 1.0 - np.sum(weight * breaching.runoff_mm(rain_mm, mid * pet)) / np.sum(weight * rain_mm)
        low, high = (low, mid) if share > target else (mid, high)
    return float(np.sqrt(low * high))


class Aquifer:
    """Per-node store V (m^3) on the hydrology node graph, optional lateral transport."""

    def __init__(self, transport: bool):
        self.transport = transport
        self.V: np.ndarray | None = None
        self.points: np.ndarray | None = None
        self.graph = None
        self.totals = {"recharge": 0.0, "seep": 0.0, "ocean": 0.0}
        self.remaps = 0

    def prepare(self, points, neighbor_idx, areas, is_ocean):
        n = len(points)
        unit = points / np.linalg.norm(points, axis=1, keepdims=True)
        if self.V is None or len(self.V) != n:
            if self.V is None:
                self.V = np.zeros(n)
            else:
                moved = np.zeros(n)
                np.add.at(moved, cKDTree(unit).query(self.points)[1], self.V)
                assert abs(moved.sum() - self.V.sum()) <= 1e-9 * max(self.V.sum(), 1.0)
                self.V = moved
                self.remaps += 1
        self.points = unit
        pairs = {(min(i, j), max(i, j)) for i in range(n) for j in neighbor_idx[i] if j != i and 0 <= j < n}
        edge = np.array(sorted(pairs), dtype=np.int64)
        i, j = edge[:, 0], edge[:, 1]
        chord = np.linalg.norm(unit[i] - unit[j], axis=1)
        distance_m = 2.0 * PLANET_RADIUS_M * np.arcsin(np.clip(chord / 2.0, 0.0, 1.0))
        mean_degree = 2.0 * len(edge) / n
        cap = CAPACITY_M * areas
        weight = DIFFUSIVITY_M2_YR * CAPACITY_M * (4.0 / mean_degree) * 0.5 * (areas[i] + areas[j]) / distance_m**2
        self.graph = {"i": i, "j": j, "c": weight, "capacity": cap, "ocean": is_ocean.copy(), "mean_degree": mean_degree,
                      "spacing_km": float(np.median(distance_m) / 1e3)}

    def advance(self, recharge_m3_yr, years, releasable):
        """Integrate `years` with constant recharge; return (seepage m3/yr, ocean discharge m3/yr) per node."""
        g = self.graph
        n = len(self.V)
        seep = np.zeros(n)
        ocean_out = np.zeros(n)
        if years <= 0.0:
            return seep, ocean_out
        recharge = np.where(g["ocean"], 0.0, recharge_m3_yr)
        rate = np.zeros(n)
        if self.transport:
            np.add.at(rate, g["i"], g["c"])
            np.add.at(rate, g["j"], g["c"])
            rate = rate / g["capacity"]
            substeps = max(1, int(np.ceil(years * rate.max() / STABLE_FRACTION)))
        else:
            substeps = max(1, int(years / 100.0))
        dt = years / substeps
        V = self.V
        for _ in range(substeps):
            if self.transport:
                s = np.where(g["ocean"], 0.0, V / g["capacity"])
                si, sj = s[g["i"]], s[g["j"]]
                flow_ij = g["c"] * np.maximum(si - sj, 0.0) * (1.0 - np.minimum(sj, 1.0))
                flow_ji = g["c"] * np.maximum(sj - si, 0.0) * (1.0 - np.minimum(si, 1.0))
                out = np.zeros(n)
                np.add.at(out, g["i"], flow_ij)
                np.add.at(out, g["j"], flow_ji)
                scale = np.where(out * dt > V, np.divide(V, out * dt, out=np.zeros(n), where=out > 0.0), 1.0)
                flow_ij, flow_ji = flow_ij * scale[g["i"]], flow_ji * scale[g["j"]]
                net = np.zeros(n)
                np.add.at(net, g["i"], flow_ji - flow_ij)
                np.add.at(net, g["j"], flow_ij - flow_ji)
                V = V + dt * net
            V = V + dt * recharge
            sink = g["ocean"]
            ocean_out += np.where(sink, V, 0.0) / years
            V = np.where(sink, 0.0, V)
            over = np.where(releasable & ~sink, np.maximum(V - g["capacity"], 0.0), 0.0)
            seep += over / years
            V = V - over
        self.V = V
        return seep, ocean_out


def install_hooks(arm: str) -> None:
    build_graph, ocean_mask = hydrology._build_neighbor_graph, hydrology.connected_ocean_mask
    strait = getattr(hydrology, "force_earth_strait_connections", None)
    glacier_partition, compute = hydrology.glacier_rain_partition_mm, hydrology.compute_hydrology

    def graph(points, *args, **kw):
        out = build_graph(points, *args, **kw)
        CTX["points"], CTX["neighbors"] = np.asarray(points, dtype=float), np.asarray(out)
        return out

    def ocean(*args, **kw):
        out = ocean_mask(*args, **kw)
        CTX["is_ocean"] = np.asarray(out, dtype=bool)
        return out

    def straits(points, is_ocean, *args, **kw):
        out = strait(points, is_ocean, *args, **kw)
        CTX["is_ocean"] = np.asarray(out, dtype=bool)
        return out

    def glaciers(precip, wet_fraction, ice_cover_open, *args, **kw):
        CTX["bare_share"] = np.clip(1.0 - np.asarray(wet_fraction, dtype=float), 0.0, 1.0) * (1.0 - np.asarray(ice_cover_open, dtype=float))
        return glacier_partition(precip, wet_fraction, ice_cover_open, *args, **kw)

    def timed(world, precipitation, temperature, years, *args, **kw):
        CTX["years"] = float(years)
        return compute(world, precipitation, temperature, years, *args, **kw)

    def partition(rain_mm, pet_mm, areas, wet_fraction):
        rain = np.clip(np.asarray(rain_mm, dtype=float), 0.0, None)
        drain = drainage_mm(rain, pet_mm)
        rain_m3 = rain / 1000.0 * areas
        drain_m3 = drain / 1000.0 * areas
        bare, years, is_ocean = CTX["bare_share"], CTX["years"], CTX["is_ocean"]
        aquifer: Aquifer | None = CTX["aquifer"]
        landmask = ~is_ocean
        record = {"years": years, "rain_m3": float(np.sum((rain_m3 * bare)[landmask])), "drain_m3": float(np.sum((drain_m3 * bare)[landmask])),
                  "recharge_m3": 0.0, "seep_m3": 0.0, "ocean_m3": 0.0}
        if aquifer is None or years <= 0.0:
            runoff_m3 = drain_m3 if aquifer is None else drain_m3 * (1.0 - RECHARGE_OF_DRAINAGE)
            CTX["calls"].append(record)
            return np.zeros(len(rain)), runoff_m3, rain_m3 - runoff_m3
        aquifer.prepare(CTX["points"], CTX["neighbors"], np.asarray(areas, dtype=float), is_ocean)
        share = np.where(is_ocean, 0.0, RECHARGE_OF_DRAINAGE)
        recharge_out = drain_m3 * share * bare
        direct_m3 = drain_m3 * (1.0 - share)
        seep, ocean_out = aquifer.advance(recharge_out, years, bare > RELEASE_MIN_BARE_SHARE)
        seep_per_bare = np.divide(seep, bare, out=np.zeros(len(seep)), where=bare > RELEASE_MIN_BARE_SHARE)
        runoff_m3 = direct_m3 + seep_per_bare
        record.update(recharge_m3=float(recharge_out.sum() * years), seep_m3=float(seep.sum() * years),
                      ocean_m3=float(ocean_out.sum() * years), store_m3=float(aquifer.V.sum()),
                      saturated_share=float(np.mean(aquifer.V[~is_ocean] >= 0.999 * aquifer.graph["capacity"][~is_ocean])))
        for key, value in (("recharge", record["recharge_m3"]), ("seep", record["seep_m3"]), ("ocean", record["ocean_m3"])):
            aquifer.totals[key] += value
        CTX["calls"].append(record)
        return np.zeros(len(rain)), runoff_m3, rain_m3 - runoff_m3

    hydrology._build_neighbor_graph = graph
    hydrology.connected_ocean_mask = ocean
    if strait is not None:
        hydrology.force_earth_strait_connections = straits
    hydrology.glacier_rain_partition_mm = glaciers
    hydrology.compute_hydrology = timed
    hydrology._partition_precipitation_sources = partition


def recycling_for_table(world, geometry, land_temperature, is_ocean, lagged_rain):
    if lagged_rain is None:
        return np.zeros_like(land_temperature)
    land = (~is_ocean) & (lagged_rain > 0.0)
    et_share = np.zeros_like(land_temperature)
    pet = breaching.open_water_evaporation_mm(land_temperature[land])
    et_share[land] = 1.0 - drainage_mm(lagged_rain[land], pet) / lagged_rain[land]
    # The land receives net rain, (1 - recycling) x fallout, so ET of a share e of it needs recycling = e / (1 + e) (#1211).
    if CTX.get("corrected", True):
        et_share = et_share / (1.0 + et_share)
    return np.clip(et_share, 0.0, RECYCLING_MAX)


def store_checks(calls_before, aquifer) -> dict:
    if not CTX["calls"][calls_before:]:
        return {}
    window = CTX["calls"][calls_before:]
    rain = sum(c["rain_m3"] * c["years"] for c in window)
    drain = sum(c["drain_m3"] * c["years"] for c in window)
    out = {"calls": len(window), "years": sum(c["years"] for c in window), "rain_km3": rain / 1e9,
           "drain_share_of_rain": drain / rain if rain else 0.0}
    if aquifer is not None:
        recharge, seep, ocean = (sum(c[k] for c in window) for k in ("recharge_m3", "seep_m3", "ocean_m3"))
        out.update(recharge_km3=recharge / 1e9, seep_km3=seep / 1e9, ocean_km3=ocean / 1e9,
                   recharge_share_of_rain=recharge / rain if rain else 0.0, store_km3=float(aquifer.V.sum() / 1e9),
                   saturated_share=window[-1].get("saturated_share"),
                   closure=(aquifer.totals["recharge"] - aquifer.totals["seep"] - aquifer.totals["ocean"] - float(aquifer.V.sum()))
                   / max(aquifer.totals["recharge"], 1.0))
    return out


def selftest(save: Path) -> None:
    """Second moment of a point pulse against 4 D t, and the weak-saturation limit of the nonlinear weight."""
    from app import plates as plates_mod

    world = persistence.load_world_bytes(save.read_bytes())
    points = np.asarray(plates_mod.gather_node_positions(world.plates)[0], dtype=float)
    n = len(points)
    neighbors = hydrology._build_neighbor_graph(points, world=world)
    areas = np.full(n, 4.0 * np.pi * PLANET_RADIUS_M**2 / n)
    aquifer = Aquifer(True)
    ocean = np.zeros(n, dtype=bool)
    aquifer.prepare(points, np.asarray(neighbors), areas, ocean)
    seed = int(np.argmin(np.abs(np.degrees(np.arcsin(points[:, 2] / np.linalg.norm(points, axis=1))))))
    aquifer.V[seed] = 1e-6 * aquifer.graph["capacity"][seed]
    total = aquifer.V.sum()
    elapsed = 0.0
    for target in (1000.0, 2000.0, 5000.0):
        aquifer.advance(np.zeros(n), target - elapsed, np.ones(n, bool))
        elapsed = target
        angle = np.arccos(np.clip(aquifer.points @ aquifer.points[seed], -1.0, 1.0))
        r2 = float(np.sum(aquifer.V * (angle * PLANET_RADIUS_M) ** 2) / aquifer.V.sum())
        print({"elapsed_yr": elapsed, "rms_km": round(np.sqrt(r2) / 1e3, 1),
               "expected_rms_km": round(np.sqrt(4 * DIFFUSIVITY_M2_YR * elapsed) / 1e3, 1),
               "mass_kept": float(aquifer.V.sum() / total), "spacing_km": round(aquifer.graph["spacing_km"], 1), "nodes": n})


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--arm", choices=("direct", "local", "transport", "transport-wide", "et65", "et80", "uniform65"))
    parser.add_argument("--selftest", action="store_true")
    for name in ("save", "koppen", "observed", "out"):
        parser.add_argument(f"--{name}", type=Path, required=name == "save")
    parser.add_argument("--steps", type=int, default=STEPS)
    args = parser.parse_args()
    if args.selftest:
        selftest(args.save)
        return

    scorer = kt.load_scorer(ROOT / "backend", SCORER_COMMIT)
    setattr(Image, "MAX_IMAGE_PIXELS", None)
    reference = np.asarray(Image.open(args.koppen))
    ref_lat = 90 - (np.arange(reference.shape[0]) + 0.5) * 180 / reference.shape[0]
    ref_lon = -180 + (np.arange(reference.shape[1]) + 0.5) * 360 / reference.shape[1]
    lat, lon = scorer.fibonacci_latlon(scorer.N_POINTS)
    truth = scorer.nearest(ref_lat, ref_lon, reference, lat, lon).astype(int)
    continent = scorer.continent_of(lat, lon)
    observed = np.load(args.observed)

    world = persistence.load_world_bytes(args.save.read_bytes())
    world.climate_cache = None
    climate.compute_climate_cached(world)
    cache = world.climate_cache
    land = ~cache.is_ocean
    weight = (np.cos(np.radians(cache.lat_deg))[:, None] * np.ones_like(cache.precipitation_mm))[land]
    # K is calibrated on observed Earth land climate (Beck), then applied unchanged to the model's climate.
    obs_p, obs_t = observed["precipitation_mm"].astype(float), observed["temperature_c"].astype(float)
    obs_ok = np.isfinite(obs_p) & np.isfinite(obs_t) & (obs_p > 0.0)
    obs_w = (np.cos(np.radians(observed["lat"]))[:, None] * np.ones_like(obs_p))[obs_ok]
    CTX["k"] = calibrate_k(obs_p[obs_ok], obs_t[obs_ok], obs_w)
    model_pet = breaching.open_water_evaporation_mm(cache.land_temperature_c[land])
    realised = 1.0 - np.sum(weight * drainage_mm(cache.precipitation_mm[land], model_pet)) / np.sum(weight * cache.precipitation_mm[land])
    print("K", CTX["k"], "model rain-weighted ET share at the opening climate", realised, flush=True)
    if args.arm in ("et65", "et80"):
        target = 0.65 if args.arm == "et65" else 0.80
        CTX["k"] = calibrate_k(cache.precipitation_mm[land], cache.land_temperature_c[land], weight, target)
        forced = 1.0 - np.sum(weight * drainage_mm(cache.precipitation_mm[land], model_pet)) / np.sum(weight * cache.precipitation_mm[land])
        print("forced K", CTX["k"], "rain-weighted ET share", forced, flush=True)
    if args.arm == "uniform65":
        CTX["uniform"] = 0.65

    global DIFFUSIVITY_M2_YR
    if args.arm == "transport-wide":
        DIFFUSIVITY_M2_YR = 8.0e6
    print("D", DIFFUSIVITY_M2_YR, flush=True)
    CTX["aquifer"] = None if args.arm in ("direct", "et65", "et80", "uniform65") else Aquifer(args.arm.startswith("transport"))
    install_hooks(args.arm)
    coupled_climate._recycling = recycling_for_table
    world = persistence.load_world_bytes(args.save.read_bytes())
    world.simulate_plate_movement = False
    world.lake_step_years = 100.0
    world.lake_stop_mode = "exhaust"
    rows, started, last_call = [], time.perf_counter(), 0
    for step in range(1, args.steps + 1):
        world_mod.step_world(world, STEP_YEARS)
        partition = store_checks(last_call, CTX["aquifer"])
        last_call = len(CTX["calls"])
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
            "lake_sizes": {key: lake[key] for key in ("bodies_nodes_1_2", "bodies_nodes_3_10", "bodies_nodes_gt10", "area_mkm2_nodes_1_2", "area_mkm2_nodes_3_10", "area_mkm2_nodes_gt10", "volume_km3_nodes_1_2", "volume_km3_nodes_3_10", "volume_km3_nodes_gt10", "node_area_km2_median")}, "partition": partition,
        })
        print(args.arm, step, {metric: round(100 * rows[-1][metric], 2) for metric in kt.METRICS},
              round(rows[-1]["land_lake_area_mkm2"], 2), partition, round(time.perf_counter() - started), "s", flush=True)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / f"table-{args.arm}.json").write_text(json.dumps(
        {"arm": f"table-{args.arm}", "scorer_commit": SCORER_COMMIT, "step_years": STEP_YEARS, "plates": False, "k": CTX["k"],
         "seconds": round(time.perf_counter() - started, 1), "checkpoints": rows}, indent=1) + "\n")


if __name__ == "__main__":
    main()
