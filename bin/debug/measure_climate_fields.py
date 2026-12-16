#!/usr/bin/env python3
"""Issue #522: replay a saved world and measure its climate fields, on `main` or on the branch.

Replays `--myr` from the save in `--step-years` steps. At every checkpoint it computes a fresh
climate snapshot of the world (`climate.compute_climate` at the world's own climate grid) and
records, area-weighted by cos(latitude):

- mean sea-level-equivalent air temperature over land and ocean (C);
- mean humidity over land and ocean, in g/kg. A `main` backend's unitless index is converted by
  the factor its constants were (`climate.HUMIDITY_INDEX_G_KG`, 12.3), so the two arms compare
  directly; the raw index is kept as `humidity_index` too;
- mean precipitation over land, ocean and the globe (mm/yr) and land's share of all
  precipitation (%);
- on RFC 0022 backends, the LFPM water ledgers and per-season atmospheric residence time
  and ocean flux shares, plus the G3b regional means, contrasts and striping metrics;
- the same temperature, humidity and precipitation in 15-degree latitude bands, both
  hemispheres folded together (`bands`), with each band's land area share and the area-weighted
  p10, p50 and p90 of humidity and precipitation over its land and ocean (#741);
- Köppen group shares of land area (A tropical, B arid, C temperate, D continental, E polar);
- land fraction and the ice cap -- land under visible glacier ice (>= GLACIER_VISIBLE_DEPTH_M),
  from the hydrology cache -- and ice volume (km^3);
- the land moisture sources humidity draws on, as land means in g/kg: vegetation transpiration
  and lake and river evaporation (`moisture_source_*`, #575);
- step runtime and peak RSS.

`--noise-salt-offset N` shifts the salts of the drifting noise streams, so a branch run measures
another draw of the same textures (#575). It has no effect on a backend without those streams.
It applies after the save loads, so the climate cached at load keeps the unshifted draw.

`--noise-redraw` restores the per-step redraw #575 replaced, keyed on `(seed, round(elapsed_years),
salt)`, so a backend with drifting noise can measure more draws of the baseline (#741): the literal
pre-#575 tree has only the one draw. Each texture matches the old draw's distribution. Humidity
and moisture flux also match its values at offset 0; the mixing texture doesn't, since it used to
share a generator with the swells.

`--backend` points at the backend to import, so the same script measures both trees:

    cd backend
    .venv/bin/python ../bin/debug/measure_climate_fields.py <save>.mbworld --myr 5 --out <scratch>/branch.json
    .venv/bin/python ../bin/debug/measure_climate_fields.py <save>.mbworld --myr 5 \\
        --backend ../../mantle-bloom-origin-main/backend --out <scratch>/main.json
"""

from __future__ import annotations

import argparse
from inspect import signature
from pathlib import Path

import numpy as np
from replay_lib import load_replay, parse_replay_args, run_replay

# The old unitless humidity index's 1.0, in g/kg -- climate.HUMIDITY_INDEX_G_KG, repeated here
# because an `origin/main` backend from before #522 doesn't define it.
LEGACY_HUMIDITY_INDEX_G_KG = 12.3
BAND_EDGES_DEG = np.arange(0.0, 90.1, 15.0)
BAND_QUANTILES = (0.1, 0.5, 0.9)


def _weighted_mean(values: np.ndarray, weights: np.ndarray) -> float | None:
    total = float(weights.sum())
    return None if total <= 0.0 else round(float((values * weights).sum()) / total, 3)


def _weighted_quantiles(values: np.ndarray, weights: np.ndarray) -> list[float] | None:
    """The area-weighted p10, p50 and p90 of `values`, or None for an empty selection."""
    if values.size == 0:
        return None
    order = np.argsort(values)
    cumulative = np.cumsum(weights[order])
    return [round(float(q), 3) for q in np.interp(np.array(BAND_QUANTILES) * cumulative[-1], cumulative, values[order])]


def _lfpm_diagnostics(world, fields, surface, result):
    from app.hydroclimate import climate
    from app.hydroclimate.climate_moisture import SECONDS_PER_YEAR
    from rfc0022_climate_metrics import ClimateRegionGrid, region_metrics, season_water_budget

    geometry = surface.geometry
    ocean = fields.is_ocean
    grid = ClimateRegionGrid(
        fields.lat_deg, fields.world_xyz, surface.wind_geometry.target_east, ocean,
        geometry.target_area_fractions, geometry.mass_map, geometry.fine,
    )
    heating = climate.compute_heating_index(fields.lat_deg, world.axial_tilt_deg, world.solar_multiplier)
    baseline = climate.compute_ocean_temperature_baseline(heating, *ocean.shape) - climate.ice_age_cooling_c(world)
    return {
        "atmospheric_residual": fields.moisture_history.atmospheric_residual,
        "interface_residual": result.interface_residual,
        "max_parent_transfer_residual": result.max_parent_transfer_residual,
        "seasons": [
            {
                **season_water_budget(wind.declination_rad, season, surface.coarse_ocean),
                "closure_iterations": season.closure_iterations,
                "seed_failures": season.seed_failures,
                "strict_retry": season.strict_retry,
            }
            for wind, season in zip(surface.wind.seasons, result.seasons, strict=True)
        ],
        "g3b_regions": region_metrics(
            grid, fields.precipitation_mm, result.fine_rain_kg_m2_s * SECONDS_PER_YEAR,
            fields.ocean_temperature_c - baseline, fields.current_v,
        ),
    }


def _compute_snapshot(climate, world, moisture_layers=None):
    """Capture native LFPM diagnostics from the same solve as the interface fields."""
    shape = climate.grid_dimensions(world.climate_density)
    extra = {}
    if moisture_layers is not None:
        if "moisture_layers" not in signature(climate.compute_climate).parameters:
            raise SystemExit("This backend does not support selecting moisture layers.")
        from app.hydroclimate.climate_moisture import DEFAULT_MOISTURE_LAYERS, SINGLE_LAYER_MOISTURE

        extra["moisture_layers"] = (
            SINGLE_LAYER_MOISTURE if moisture_layers == "single" else DEFAULT_MOISTURE_LAYERS
        )
    # Historical backends still support the original snapshot format.
    if "on_moisture_solved" not in signature(climate.compute_climate).parameters:
        return climate.compute_climate(world, *shape, **extra), None
    solved = []
    fields = climate.compute_climate(
        world, *shape, on_moisture_solved=lambda surface, result: solved.append((surface, result)), **extra,
    )
    return fields, _lfpm_diagnostics(world, fields, *solved[0])


def _add_arguments(ap: argparse.ArgumentParser) -> None:
    ap.add_argument("--noise-salt-offset", type=int, default=0)
    ap.add_argument("--noise-redraw", action="store_true", help="redraw the noise each step, as before #575")
    ap.add_argument("--moisture-layers", choices=("single", "two"), default=None,
                    help="select one-column baseline or two-layer candidate")
    ap.add_argument("--field-capture", type=Path,
                    help="save the first climate snapshot's annual precipitation grid for scoring")


def main() -> None:
    args = parse_replay_args(__doc__, _add_arguments)
    world, result = load_replay(args, issue=522)
    from app import plates as plates_mod  # noqa: E402
    from app.elevation_lines import line_spacing_rad  # noqa: E402
    from app.hydroclimate import biomes, climate, hydrology  # noqa: E402

    noise_salts = ("MIXING_NOISE_SALT", "HUMIDITY_NOISE_SALT", "MFC_NOISE_SALT")
    if (args.noise_salt_offset or args.noise_redraw) and not hasattr(climate, "_drifting_white_noise"):
        raise SystemExit("Noise experiments require the original backend recorded in the analysis report.")
    for salt in noise_salts:
        if hasattr(climate, salt):
            setattr(climate, salt, getattr(climate, salt) + args.noise_salt_offset)
    result["noise_salt_offset"] = args.noise_salt_offset
    result["moisture_layers"] = args.moisture_layers or "production default"

    def redraw(seed, salt, elapsed_years, shape):
        return np.random.default_rng((seed, round(elapsed_years), salt)).standard_normal(shape)

    if args.noise_redraw:
        setattr(climate, "_drifting_white_noise", redraw)

    land_classes = len(biomes.KOPPEN_CODES)
    group_of_biome = np.array([code[0] for code in biomes.KOPPEN_CODES] + [""] * len(biomes.PELAGIC_NAMES))
    capture_written = False

    def humidity_g_kg(fields) -> tuple[np.ndarray, np.ndarray | None]:
        if hasattr(fields, "humidity_g_kg"):
            return fields.humidity_g_kg, None
        return fields.humidity * LEGACY_HUMIDITY_INDEX_G_KG, fields.humidity

    def climate_snapshot() -> dict:
        nonlocal capture_written
        fields, lfpm = _compute_snapshot(climate, world, args.moisture_layers)
        if args.field_capture is not None and not capture_written:
            args.field_capture.parent.mkdir(parents=True, exist_ok=True)
            np.savez_compressed(args.field_capture, rain=fields.precipitation_mm)
            capture_written = True
        weight = np.repeat(np.cos(np.radians(fields.lat_deg))[:, None], len(fields.lon_deg), axis=1)
        ocean = fields.is_ocean
        land = ~ocean
        humidity, humidity_index = humidity_g_kg(fields)
        precip = fields.precipitation_mm
        land_precip = float((precip * weight)[land].sum())
        out = {
            "air_temp_land_c": _weighted_mean(fields.air_temperature_c[land], weight[land]),
            "air_temp_ocean_c": _weighted_mean(fields.air_temperature_c[ocean], weight[ocean]),
            "humidity_land_g_kg": _weighted_mean(humidity[land], weight[land]),
            "humidity_ocean_g_kg": _weighted_mean(humidity[ocean], weight[ocean]),
            "precip_global_mm": _weighted_mean(precip, weight),
            "precip_land_mm": _weighted_mean(precip[land], weight[land]),
            "precip_ocean_mm": _weighted_mean(precip[ocean], weight[ocean]),
            "land_precip_share_pct": round(100.0 * land_precip / max(float((precip * weight).sum()), 1e-9), 2),
        }
        if lfpm is not None:
            out["lfpm"] = lfpm
        if hasattr(climate, "_land_moisture_source"):
            _, _, lake_depth_m, channel_depth_m, is_sea = climate._sample_elevation_and_crust(world, fields.world_xyz)
            no_vegetation = np.zeros_like(lake_depth_m)
            vegetation = climate._vegetation_transpiration_source(world, fields.elevation_m, ocean)
            water = climate._land_moisture_source(fields.air_temperature_c, lake_depth_m, channel_depth_m, no_vegetation, is_sea=is_sea)
            out["moisture_source_vegetation_g_kg"] = _weighted_mean(vegetation[land], weight[land])
            out["moisture_source_water_g_kg"] = _weighted_mean(water[land], weight[land])
        if humidity_index is not None:
            out["humidity_index_ocean"] = _weighted_mean(humidity_index[ocean], weight[ocean])
        abs_lat = np.abs(np.repeat(fields.lat_deg[:, None], len(fields.lon_deg), axis=1))
        bands = []
        for lo, hi in zip(BAND_EDGES_DEG[:-1], BAND_EDGES_DEG[1:]):
            in_band = (abs_lat >= lo) & (abs_lat < hi if hi < 90.0 else abs_lat <= hi)
            bl, bo = in_band & land, in_band & ocean
            bands.append({
                "band": f"{int(lo)}-{int(hi)}",
                "air_temp_land_c": _weighted_mean(fields.air_temperature_c[bl], weight[bl]),
                "sst_c": _weighted_mean(fields.ocean_temperature_c[bo], weight[bo]),
                "land_area_share_pct": round(100.0 * float(weight[bl].sum()) / max(float(weight[land].sum()), 1e-9), 2),
                "humidity_land_g_kg": _weighted_mean(humidity[bl], weight[bl]),
                "humidity_ocean_g_kg": _weighted_mean(humidity[bo], weight[bo]),
                "precip_land_mm": _weighted_mean(precip[bl], weight[bl]),
                "precip_ocean_mm": _weighted_mean(precip[bo], weight[bo]),
                "humidity_land_quantiles": _weighted_quantiles(humidity[bl], weight[bl]),
                "humidity_ocean_quantiles": _weighted_quantiles(humidity[bo], weight[bo]),
                "precip_land_quantiles": _weighted_quantiles(precip[bl], weight[bl]),
                "precip_ocean_quantiles": _weighted_quantiles(precip[bo], weight[bo]),
            })
        out["bands"] = bands
        land_biomes = fields.biome_ids[land]
        land_weight = weight[land]
        land_total = max(float(land_weight.sum()), 1e-9)
        groups = group_of_biome[np.clip(land_biomes, 0, len(group_of_biome) - 1)]
        out["koppen_land_pct"] = {
            g: round(100.0 * float(land_weight[(groups == g) & (land_biomes < land_classes)].sum()) / land_total, 2)
            for g in "ABCDE"
        }
        return out

    def snapshot() -> dict:
        out = {"elapsed_myr": world.elapsed_years / 1e6}
        hydro = world.hydrology_cache
        if hydro is not None:
            areas = plates_mod.collect_all_accounting_areas_m2(hydro.plates_in_order, line_spacing_rad(world.node_density))
            land = ~hydro.is_ocean
            on_land_ice = land & (hydro.glacier_depth >= hydrology.GLACIER_VISIBLE_DEPTH_M)
            out["land_pct"] = round(100.0 * float(areas[land].sum() / areas.sum()), 3)
            out["ice_cap_pct_of_land"] = round(100.0 * float(areas[on_land_ice].sum()) / max(float(areas[land].sum()), 1.0), 3)
            out["ice_volume_km3"] = round(float(np.dot(areas, hydro.glacier_depth)) / 1e9, 1)
        out.update(climate_snapshot())
        return out

    window = {"seconds": 0.0}

    def after_step(seconds: float) -> None:
        window["seconds"] += seconds

    def close_window(steps: int) -> dict:
        closed = {"step_seconds_mean": round(window["seconds"] / steps, 2)}
        window["seconds"] = 0.0
        return closed

    run_replay(world, args, result, snapshot, after_step, close_window)


if __name__ == "__main__":
    main()
