"""Shared loading and scoring helpers for the climate-retune diagnostics."""
from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parents[1] / "backend"
for _path in (str(HERE), str(BACKEND)):
    if _path not in sys.path:
        sys.path.insert(0, _path)


def load_candidate(path: Path | None) -> dict:
    return {} if path is None else json.loads(path.read_text())


def apply_moisture_overrides(candidate: dict):
    from app.hydroclimate import climate as climate_mod, climate_moisture as cm, insolation

    params = cm.DEFAULT_MOISTURE_PARAMS
    layers = cm.DEFAULT_MOISTURE_LAYERS
    if candidate.get("params"):
        params = replace(params, **{k: float(v) for k, v in candidate["params"].items()
                                    if k in cm.MoistureParams.__dataclass_fields__})
    if candidate.get("layers"):
        layers = replace(layers, **{k: float(v) for k, v in candidate["layers"].items()})
    if "wind_speed_multiplier" in candidate and "wind_speed_multiplier" not in candidate.get("params", {}):
        params = replace(params, wind_speed_multiplier=float(candidate["wind_speed_multiplier"]))
    cm.DEFAULT_MOISTURE_PARAMS = params
    cm.DEFAULT_MOISTURE_LAYERS = layers
    kw = cm.compute_seasonal_moisture.__kwdefaults__
    if kw is not None:
        kw["params"] = params
        kw["layers"] = layers
    if candidate.get("closure"):
        closure = replace(cm.DEFAULT_HUMIDITY_CLOSURE,
                          **{k: float(v) for k, v in candidate["closure"].items()})
        cm.DEFAULT_HUMIDITY_CLOSURE = closure
        if kw is not None:
            kw["closure"] = closure
    for name, value in candidate.get("climate", {}).items():
        if not hasattr(climate_mod, name):
            raise ValueError(f"unknown climate constant {name!r}")
        value = int(round(value)) if name == "AIR_TEMP_DIFFUSION_ITERATIONS" else float(value)
        setattr(climate_mod, name, value)
        if hasattr(insolation, name):
            setattr(insolation, name, value)
    return params, layers


def rain_metrics(fields, surface) -> dict:
    from rfc0022_climate_metrics import distance_to_mask

    ocean = fields.is_ocean
    land = ~ocean
    distance = distance_to_mask(fields.world_xyz, ocean)
    weights = np.broadcast_to(np.cos(np.radians(fields.lat_deg[:, None])), ocean.shape)
    area = surface.geometry.target_area_fractions.reshape(ocean.shape)
    rainfall = fields.precipitation_mm
    coast = land & (distance < 500)
    interior = land & (distance > 1500)
    return {
        "global": float(np.average(rainfall, weights=weights)),
        "ocean": float(np.average(rainfall[ocean], weights=weights[ocean])),
        "land": float(np.average(rainfall[land], weights=weights[land])),
        "near_coast_land": float(np.average(rainfall[coast], weights=area[coast])),
        "deep_inland": float(np.average(rainfall[interior], weights=area[interior])),
    }


def koppen_metrics(fields, world, koppen_path: Path, observed_path: Path) -> dict:
    from PIL import Image
    import koppen_score as ks
    from app.hydroclimate import biomes

    setattr(Image, "MAX_IMAGE_PIXELS", None)
    reference = np.asarray(Image.open(koppen_path))
    ref_lat = 90 - (np.arange(reference.shape[0]) + 0.5) * 180 / reference.shape[0]
    ref_lon = -180 + (np.arange(reference.shape[1]) + 0.5) * 360 / reference.shape[1]
    lat, lon = ks.fibonacci_latlon(ks.N_POINTS)
    truth = ks.nearest(ref_lat, ref_lon, reference, lat, lon).astype(int)
    continent = ks.continent_of(lat, lon)

    observed = np.load(observed_path)
    o_lat, o_lon = observed["lat"], observed["lon"]
    t_obs, p_obs = observed["temperature_c"], observed["precipitation_mm"]
    is_ocean = ~np.isfinite(t_obs + p_obs)
    mesh_lat, mesh_lon = np.meshgrid(o_lat, o_lon, indexing="ij")
    t_mod = ks.nearest(fields.lat_deg, fields.lon_deg, fields.air_temperature_c, mesh_lat, mesh_lon)
    p_mod = ks.nearest(fields.lat_deg, fields.lon_deg, fields.precipitation_mm, mesh_lat, mesh_lon)

    out = {}
    for name, t, p in (
        ("modelled_t_modelled_p", t_mod, p_mod),
        ("earth_observed_input", t_obs, p_obs),
    ):
        ids = biomes.smooth_biome_field(
            np.nan_to_num(t), np.nan_to_num(p), np.zeros_like(t), np.zeros_like(t), is_ocean, 0.0,
            lat_deg=o_lat, axial_tilt_deg=world.axial_tilt_deg,
        )
        model = ks.to_beck(ks.nearest(o_lat, o_lon, ids, lat, lon), biomes.KOPPEN_CODES)
        out[name] = ks.score(truth, model, continent)
    return out


def add_score_args(ap) -> None:
    ap.add_argument("--save", type=Path, required=True)
    ap.add_argument("--koppen", type=Path, required=True)
    ap.add_argument("--observed", type=Path, required=True)
