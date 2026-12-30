#!/usr/bin/env python3
"""Re-tune Earth climate moisture parameters on the activated ocean solver.

Uses the #1307 GP-EI ask-tell optimizer (`backend/app/optimize.py`) over a fixed
age-zero Earth snapshot. The expensive wind, ocean and Köppen reference preparation
is done once; each candidate recomputes only the moisture solve and classifier.
"""
from __future__ import annotations

import argparse
from dataclasses import replace
import json
from pathlib import Path
import time

import numpy as np

from climate_retune_common import add_score_args

from app.optimize import AskTellOptimizer, Parameter, ParameterSpace


SPACE = [
    Parameter("beta0", 3.0, 25.0, log_scale=True),
    Parameter("beta_min", 0.1, 1.5, log_scale=True),
    Parameter("h0_m", 5000.0, 50000.0, log_scale=True),
    Parameter("gamma_conv", 0.0, 2.0, log_scale=False),
    Parameter("gamma_sst", 0.0, 8.0, log_scale=False),
    Parameter("c_adv", 0.5, 3.0, log_scale=True),
    Parameter("d_bg", 1.0e6, 2.0e7, log_scale=True),
    Parameter("ld_m", 1000.0, 50000.0, log_scale=True),
    Parameter("ce", 5.0e-5, 6.0e-4, log_scale=True),
    Parameter("hmix_m", 3000.0, 25000.0, log_scale=True),
    Parameter("tau_c_s", 300.0, 3000.0, log_scale=True),
    Parameter("tau_f_s", 200.0, 2000.0, log_scale=True),
    Parameter("wind_speed_multiplier", 1.0, 3.0, log_scale=True),
]
MOISTURE_NAMES = [p.name for p in SPACE]
CLIMATE_SPACE = [
    Parameter("LAND_TEMP_MIN_C", -32.0, -20.0, log_scale=False),
    Parameter("LAND_TEMP_RANGE_C", 55.0, 75.0, log_scale=False),
    Parameter("LAPSE_RATE_C_PER_KM", 4.5, 8.0, log_scale=False),
    Parameter("AIR_TEMP_DIFFUSION_ITERATIONS", 0.0, 8.0, log_scale=False),
]
CLIMATE_NAMES = [p.name for p in CLIMATE_SPACE]
SPACE = SPACE + CLIMATE_SPACE
PARAM_NAMES = [p.name for p in SPACE]
REFS = {"ocean": 1168.0, "near_coast_land": 898.0, "deep_inland": 464.0}


class Evaluator:
    def __init__(self, save: Path, koppen: Path, observed: Path):
        from PIL import Image
        import koppen_score as ks
        from app import persistence, plates
        from app.hydroclimate import biomes, climate, insolation
        from app.hydroclimate.coupled_climate import SeasonalSurface

        setattr(Image, "MAX_IMAGE_PIXELS", None)
        self.ks = ks
        self.biomes = biomes
        self.climate = climate
        self.insolation = insolation
        self.world = persistence.load_world_bytes(save.read_bytes())
        world = self.world
        self.height, self.width = climate.grid_dimensions(world.climate_density)
        lat_deg, lon_deg, world_xyz = climate._build_grid(self.height, self.width)
        node_cloud = plates.gather_node_positions(world.plates)
        self.node_cloud = node_cloud
        elevation, is_ocean, _, _, _ = climate._sample_elevation_and_crust(
            world, world_xyz, node_cloud=node_cloud)
        forcing = climate.ClimateForcing.from_world(world)
        self.forcing = forcing
        self.lat_deg, self.lon_deg = lat_deg, lon_deg
        self.elevation = elevation
        inse = climate.compute_heating_index(lat_deg, forcing.effective_axial_tilt_deg, 1.0)
        self.inse = inse
        self._climate_defaults = {
            name: getattr(climate, name)
            for name in ("LAND_TEMP_MIN_C", "LAND_TEMP_RANGE_C",
                         "WATER_TEMP_MIN_C", "WATER_TEMP_RANGE_C", "LAPSE_RATE_C_PER_KM",
                         "AIR_TEMP_DIFFUSION_ITERATIONS", "AIR_TEMP_DIFFUSION_WEIGHT")
        }
        land_temp = climate.compute_land_temperature(
            inse, elevation, world=world, spectral_gain=forcing.spectral_gain)
        cooling = climate.ice_age_cooling_c(world)
        self.cooling = cooling
        seasonal = SeasonalSurface(world, is_ocean, node_cloud)
        self.seasonal = seasonal
        self.world_xyz = world_xyz
        self.is_ocean = is_ocean
        current_u, current_v, ocean_temp, baseline = climate.solve_ocean_climate(
            world, seasonal, effective_tilt_deg=forcing.effective_axial_tilt_deg,
            cooling_c=cooling, spectral_gain=forcing.spectral_gain,
            height=self.height, width=self.width,
            tidal_diffusivity_m2_s=forcing.tidal_diffusivity_m2_s)
        current_u = np.where(is_ocean, current_u, 0.0)
        current_v = np.where(is_ocean, current_v, 0.0)
        ocean_temp = np.where(is_ocean, ocean_temp, baseline)
        self.ocean_temp = ocean_temp
        self.air_temp = climate.compute_air_temperature_diagnostic(land_temp, ocean_temp, is_ocean)

        # Precompute regional rainfall masks and weights.
        from rfc0022_climate_metrics import distance_to_mask

        ocean = is_ocean
        land = ~ocean
        distance = distance_to_mask(world_xyz, ocean)
        self.weights = np.broadcast_to(np.cos(np.radians(lat_deg[:, None])), ocean.shape)
        self.area = seasonal.geometry.target_area_fractions.reshape(ocean.shape)
        self.coast = land & (distance < 500)
        self.interior = land & (distance > 1500)
        self.ocean, self.land = ocean, land

        # Precompute Köppen reference, observed grid and fixed modelled temperature classifier input.
        reference = np.asarray(Image.open(koppen))
        ref_lat = 90 - (np.arange(reference.shape[0]) + 0.5) * 180 / reference.shape[0]
        ref_lon = -180 + (np.arange(reference.shape[1]) + 0.5) * 360 / reference.shape[1]
        lat, lon = ks.fibonacci_latlon(ks.N_POINTS)
        self.fib_lat, self.fib_lon = lat, lon
        self.truth = ks.nearest(ref_lat, ref_lon, reference, lat, lon).astype(int)
        self.continent = ks.continent_of(lat, lon)
        observed = np.load(observed)
        self.o_lat, self.o_lon = observed["lat"], observed["lon"]
        t_obs, p_obs = observed["temperature_c"], observed["precipitation_mm"]
        self.t_obs, self.p_obs = t_obs, p_obs
        self.obs_ocean = ~np.isfinite(t_obs + p_obs)
        mesh_lat, mesh_lon = np.meshgrid(self.o_lat, self.o_lon, indexing="ij")
        self.t_mod = ks.nearest(lat_deg, lon_deg, self.air_temp, mesh_lat, mesh_lon)
        self.mesh_lat, self.mesh_lon = mesh_lat, mesh_lon
        self.obs_ids = self._classify_ids(t_obs, p_obs)
        self.obs_score = ks.score(self.truth, ks.to_beck(ks.nearest(
            self.o_lat, self.o_lon, self.obs_ids, lat, lon), biomes.KOPPEN_CODES), self.continent)

    def _classify_ids(self, t, p):
        return self.biomes.smooth_biome_field(
            np.nan_to_num(t), np.nan_to_num(p), np.zeros_like(t), np.zeros_like(t),
            self.obs_ocean, 0.0, lat_deg=self.o_lat, axial_tilt_deg=self.world.axial_tilt_deg,
        )

    def _apply(self, values: dict[str, float], layers: dict | None = None):
        from app.hydroclimate import climate_moisture as cm

        params = replace(cm.DEFAULT_MOISTURE_PARAMS, **{k: float(v) for k, v in values.items()
                                                       if k in MOISTURE_NAMES})
        layer_struct = replace(cm.DEFAULT_MOISTURE_LAYERS, **(layers or {}))
        cm.DEFAULT_MOISTURE_PARAMS = params
        cm.DEFAULT_MOISTURE_LAYERS = layer_struct
        kw = cm.compute_seasonal_moisture.__kwdefaults__
        if kw is not None:
            kw["params"] = params
            kw["layers"] = layer_struct
        return params, layer_struct

    def evaluate(self, values: dict[str, float], layers: dict | None = None,
                 climate: dict | None = None, closure: dict | None = None,
                 wind: dict | None = None) -> dict:
        from app.hydroclimate import climate_moisture as cm

        moisture_values = {k: v for k, v in values.items() if k in MOISTURE_NAMES}
        climate_values = dict(climate or {})
        for name in CLIMATE_NAMES:
            if name in values:
                val = values[name]
                if name == "AIR_TEMP_DIFFUSION_ITERATIONS":
                    val = int(round(val))
                climate_values[name] = val
        self._apply(moisture_values, layers)
        if closure:
            clo = replace(cm.DEFAULT_HUMIDITY_CLOSURE, **{k: float(v) for k, v in closure.items()})
            cm.DEFAULT_HUMIDITY_CLOSURE = clo
            cm.compute_seasonal_moisture.__kwdefaults__["closure"] = clo
        for name, val in self._climate_defaults.items():
            setattr(self.climate, name, val)
        climate = climate_values or None
        for name, val in (climate or {}).items():
            if name not in self._climate_defaults:
                raise ValueError(f"unknown climate constant {name!r}")
            value = float(val) if name != "AIR_TEMP_DIFFUSION_ITERATIONS" else int(val)
            setattr(self.climate, name, value)
            if hasattr(self.insolation, name):
                setattr(self.insolation, name, value)
        wind_changed = climate and any(
            name in climate for name in (
                "LAND_TEMP_MIN_C", "LAND_TEMP_RANGE_C", "WATER_TEMP_MIN_C", "WATER_TEMP_RANGE_C"))
        seasonal = self.seasonal
        if wind_changed:
            from app.hydroclimate.coupled_climate import SeasonalSurface

            seasonal = SeasonalSurface(self.world, self.is_ocean, self.node_cloud)
        water_changed = climate and any(
            name in climate for name in ("WATER_TEMP_MIN_C", "WATER_TEMP_RANGE_C"))
        ocean_temp = self.ocean_temp
        if water_changed:
            _, _, ocean_temp, baseline = self.climate.solve_ocean_climate(
                self.world, seasonal,
                effective_tilt_deg=self.forcing.effective_axial_tilt_deg,
                cooling_c=self.cooling, spectral_gain=self.forcing.spectral_gain,
                height=self.height, width=self.width,
                tidal_diffusivity_m2_s=self.forcing.tidal_diffusivity_m2_s)
            ocean_temp = np.where(self.is_ocean, ocean_temp, baseline)
        land_temp = self.climate.compute_land_temperature(
            self.inse, self.elevation, world=self.world, spectral_gain=self.forcing.spectral_gain)
        air_temp = self.climate.compute_air_temperature_diagnostic(
            land_temp, ocean_temp, self.is_ocean)
        t_mod = self.t_mod if not climate else self.ks.nearest(
            self.lat_deg, self.lon_deg, air_temp, self.mesh_lat, self.mesh_lon)
        t0 = time.perf_counter()
        _, precip, _ = seasonal.solve_moisture(
            self.world, self.world_xyz, self.is_ocean, ocean_temp, self.cooling,
        )
        p = precip
        rain = {
            "global": float(np.average(p, weights=self.weights)),
            "ocean": float(np.average(p[self.ocean], weights=self.weights[self.ocean])),
            "land": float(np.average(p[self.land], weights=self.weights[self.land])),
            "near_coast_land": float(np.average(p[self.coast], weights=self.area[self.coast])),
            "deep_inland": float(np.average(p[self.interior], weights=self.area[self.interior])),
        }
        rain_error = sum(abs(REFS[k] - rain[k]) / REFS[k] for k in REFS) / 3.0

        p_mod = self.ks.nearest(
            self.lat_deg, self.lon_deg, p, self.mesh_lat, self.mesh_lon,
        )
        ids = self._classify_ids(t_mod, p_mod)
        model = self.ks.to_beck(self.ks.nearest(
            self.o_lat, self.o_lon, ids, self.fib_lat, self.fib_lon), self.biomes.KOPPEN_CODES)
        koppen = self.ks.score(self.truth, model, self.continent)
        return {
            "values": dict(values),
            "layers": layers or {},
            "climate": climate or {},
            "closure": closure or {},
            "rainfall_mm_yr": rain,
            "rain_error": rain_error,
            "koppen": koppen,
            "koppen_observed": self.obs_score,
            "seconds": time.perf_counter() - t0,
        }


def objective(record: dict, near_target: float, major_target: float,
              mode: str = "rain", rain_cap: float = 0.135) -> float:
    """Constrained scalar: either minimize rain error after floors, or maximize Köppen."""
    near = record["koppen"]["near"]
    major = record["koppen"]["major"]
    if mode == "koppen":
        return (-near - 0.25 * major
                + 25.0 * max(0.0, record["rain_error"] - rain_cap)
                + 8.0 * max(0.0, near_target - near)
                + 2.0 * max(0.0, major_target - major))
    return (record["rain_error"]
            + 6.0 * max(0.0, near_target - near)
            + 2.5 * max(0.0, major_target - major)
            - 0.05 * near - 0.05 * major)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    add_score_args(ap)
    ap.add_argument("--out", type=Path, required=True, help="JSONL results file")
    ap.add_argument("--budget", type=int, default=0)
    ap.add_argument("--n-init", type=int, default=8)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--near-target", type=float, default=0.755)
    ap.add_argument("--major-target", type=float, default=0.60)
    ap.add_argument("--objective-mode", choices=("rain", "koppen"), default="rain")
    ap.add_argument("--rain-cap", type=float, default=0.135)
    ap.add_argument("--candidate-json", type=Path, default=None,
                    help="evaluate explicit candidate(s) and exit")
    ap.add_argument("--warm-start-json", type=Path, default=None,
                    help="JSON list of starting points to score and tell the optimizer")
    args = ap.parse_args()

    t_prepare = time.perf_counter()
    ev = Evaluator(args.save, args.koppen, args.observed)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    print(f"prepared in {time.perf_counter() - t_prepare:.1f}s; "
          f"observed near={ev.obs_score['near']:.4f} major={ev.obs_score['major']:.4f}", flush=True)

    def record_result(record: dict) -> None:
        record["objective"] = objective(record, args.near_target, args.major_target, args.objective_mode, args.rain_cap)
        with args.out.open("a") as handle:
            handle.write(json.dumps(record) + "\n")
        k = record["koppen"]
        print(f"eval rain_err={record['rain_error']*100:.2f}% near={k['near']*100:.3f}% "
              f"major={k['major']*100:.3f}% exact={k['exact']*100:.3f}% "
              f"obj={record['objective']:.4f} {record['seconds']:.2f}s", flush=True)

    if args.candidate_json is not None:
        data = json.loads(args.candidate_json.read_text())
        items = data if isinstance(data, list) else [data]
        for item in items:
            record = ev.evaluate(
                item.get("params", {}), item.get("layers"),
                item.get("climate"), item.get("closure"))
            record["label"] = item.get("label", "candidate")
            record_result(record)
        return

    space = ParameterSpace(SPACE)
    opt = AskTellOptimizer(space, seed=args.seed, n_init=max(1, min(args.n_init, args.budget)))
    # Seed the optimizer with the current production point.
    from app.hydroclimate.climate_moisture import DEFAULT_MOISTURE_PARAMS
    current = {p.name: getattr(DEFAULT_MOISTURE_PARAMS, p.name) for p in SPACE
               if p.name in MOISTURE_NAMES}
    current.update(ev._climate_defaults)
    if args.budget > 0:
        starters = [{"label": "production-default", "params": current}]
        if args.warm_start_json is not None:
            starters.extend(json.loads(args.warm_start_json.read_text()))
        spent = 0
        for item in starters:
            if spent >= args.budget:
                break
            combined = {**current, **item.get("params", {}), **item.get("climate", {})}
            rec = ev.evaluate(combined, item.get("layers"))
            rec["label"] = item.get("label", "warm-start")
            rec["objective"] = objective(rec, args.near_target, args.major_target, args.objective_mode, args.rain_cap)
            record_result(rec)
            unit = np.array([[next(p for p in SPACE if p.name == name).to_unit(combined[name])
                              for name in PARAM_NAMES]])
            opt.tell(unit[0], rec["objective"])
            spent += 1
        while spent < args.budget:
            units = opt.ask(1)
            row = space.from_unit_matrix(units)[0]
            values = {p.name: float(v) for p, v in zip(SPACE, row)}
            rec = ev.evaluate(values)
            record_result(rec)
            opt.tell(units[0], rec["objective"])
            spent += 1


if __name__ == "__main__":
    main()
