"""Score a present-day Earth world's Köppen map against Beck et al. (2023), the way World Orogen does (#1191).

Reference data (CC BY 4.0, figshare 21789074; not committed): `koppen_geiger_0p1.tif` and `ensemble_mean_1p0.nc`
from the 1991-2020 folders. Convert the NetCDF once, with any Python that has h5py:
    python3 -I bin/debug/koppen_score.py convert --nc <dir>/ensemble_mean_1p0.nc --out <dir>/beck_annual.npz
Then, with the backend's Python:
    backend/.venv/bin/python bin/debug/koppen_score.py score --save <earth>.bloom \
        --koppen <dir>/koppen_geiger_0p1.tif --observed <dir>/beck_annual.npz --out analysis/issue1191/koppen.json

Scoring follows World Orogen's `tuning/climate/coupled-check.mjs` (GPL-3.0): equal-area points, exact class match
over reference land, ocean-on-land counted as a miss. The climatic-distance "near" match and the continent rules are
ported from its `lib/koppen-distance.mjs` and `lib/continents.mjs`.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path

import numpy as np

BACKEND = Path(__file__).resolve().parents[2] / "backend"
N_POINTS = 160_000
SPINUP_MAX = 8
SPINUP_TOLERANCE = 0.005
# Beck's legend order, 1..30 (it has no As).
CODES = (
    "Af Am Aw BWh BWk BSh BSk Csa Csb Csc Cwa Cwb Cwc Cfa Cfb Cfc "
    "Dsa Dsb Dsc Dsd Dwa Dwb Dwc Dwd Dfa Dfb Dfc Dfd ET EF"
).split()
# [warmth, moisture, seasonality] per class, for the near match.
FEATURES = {
    "Af": (6, 4, 0), "Am": (6, 3.2, 1), "Aw": (6, 2.2, 2), "BWh": (5, 0, 1), "BWk": (3, 0, 1),
    "BSh": (5, 1.2, 1.5), "BSk": (3, 1.2, 1.5), "Cfa": (4.6, 3, 0), "Cfb": (4, 3, 0), "Cfc": (3.3, 3, 0),
    "Csa": (4.6, 2, 2), "Csb": (4, 2, 2), "Csc": (3.3, 2, 2), "Cwa": (4.6, 2.6, 2), "Cwb": (4, 2.6, 2),
    "Cwc": (3.3, 2.6, 2), "Dfa": (3.6, 3, 0), "Dfb": (3, 3, 0), "Dfc": (2, 3, 0), "Dfd": (1.4, 3, 0),
    "Dsa": (3.6, 2, 2), "Dsb": (3, 2, 2), "Dsc": (2, 2, 2), "Dsd": (1.4, 2, 2), "Dwa": (3.6, 2.6, 2),
    "Dwb": (3, 2.6, 2), "Dwc": (2, 2.6, 2), "Dwd": (1.4, 2.6, 2), "ET": (1, 2, 0), "EF": (0, 2, 0),
}
CONTINENTS = ("North America", "South America", "Europe", "Africa", "Asia", "Australia")


def similarity_matrix() -> np.ndarray:
    """Partial credit [reference id, model id]; id 0 (ocean or none) scores nothing."""
    f = np.array([FEATURES[c] for c in CODES], dtype=float)
    d = np.sqrt((((f[:, None] - f[None]) ** 2) * (1.0, 2.0, 0.5)).sum(axis=2))
    out = np.zeros((len(CODES) + 1,) * 2)
    out[1:, 1:] = 1 - np.minimum(1, d / 4.5) ** 1.6
    return out


def continent_of(lat: np.ndarray, lon: np.ndarray) -> np.ndarray:
    americas = lon < -25
    return np.select(
        [
            lat < -60,
            (lat >= 59) & (lon >= -75) & (lon <= -10),
            (lon < -168) & (lat > 55),
            americas & ((lat > 12) | ((lat > 7) & (lon < -77))),
            americas,
            (lon >= 110) & (lat < -10),
            (lon >= -25) & (lon <= 52) & (lat < 37.5) & ~((lon > 34) & (lat > 12)),
            (lon >= -25) & (lon <= 60) & (lat >= 36) & ~((lon > 26) & (lat < 42)),
        ],
        ["Antarctica", "Greenland", "Asia", "North America", "South America", "Australia", "Africa", "Europe"],
        default="Asia",
    )


def fibonacci_latlon(n: int) -> tuple[np.ndarray, np.ndarray]:
    i = np.arange(n) + 0.5
    lat = np.degrees(np.arcsin(1 - 2 * i / n))
    lon = (i * 137.50776405003785) % 360 - 180
    return lat, lon


def nearest(grid_lat: np.ndarray, grid_lon: np.ndarray, field: np.ndarray, lat: np.ndarray, lon: np.ndarray):
    """`field` (H, W) at each point's nearest row and column; longitude wraps."""
    order = np.argsort(grid_lat)
    j = np.searchsorted((grid_lat[order][1:] + grid_lat[order][:-1]) / 2, lat)
    step = grid_lon[1] - grid_lon[0]
    i = np.round((lon - grid_lon[0]) / step).astype(int) % len(grid_lon)
    return field[order[j], i]


def score(truth: np.ndarray, model: np.ndarray, continent: np.ndarray) -> dict:
    land = truth > 0
    major = np.array([""] + [c[0] for c in CODES])
    exact = truth == model
    per_continent = {k: float(exact[land & (continent == k)].mean()) for k in CONTINENTS}
    return {
        "exact": float(exact[land].mean()),
        "major": float((major[truth] == major[model])[land].mean()),
        "near": float(similarity_matrix()[truth, model][land].mean()),
        "continent_mean_exact": float(np.mean(list(per_continent.values()))),
        "per_continent_exact": per_continent,
        "reference_land_modelled_as_land": float((model > 0)[land].mean()),
    }


def class_table(truth: np.ndarray, model: np.ndarray) -> dict:
    """Share of reference land per class, in the reference and the model, and the model's recall."""
    land = truth > 0
    t, m = truth[land], model[land]
    return {
        code: {
            "reference_share": float((t == k).mean()),
            "model_share": float((m == k).mean()),
            "recall": float((m[t == k] == k).mean()) if (t == k).any() else None,
        }
        for k, code in enumerate(CODES, start=1)
    }


def convert(args: argparse.Namespace) -> None:
    import h5py

    with h5py.File(args.nc) as f:
        t, p = f["air_temperature"][:], f["precipitation"][:]
        lat, lon = f["lat"][:], f["lon"][:]
    t = np.where(t == -9999, np.nan, t)
    p = np.where(p == -9999, np.nan, p)
    np.savez_compressed(args.out, lat=lat, lon=lon, temperature_c=t.mean(axis=0), precipitation_mm=p.sum(axis=0))


def to_beck(biome_ids: np.ndarray, koppen_codes: list[str]) -> np.ndarray:
    """Model biome ids to Beck ids: As reads as Aw, and every ocean class as 0."""
    lookup = np.array([CODES.index("Aw" if c == "As" else c) + 1 for c in koppen_codes])
    return np.where(biome_ids < len(lookup), lookup[np.minimum(biome_ids, len(lookup) - 1)], 0)


def spin_up(world, climate) -> tuple[object, list[float]]:
    """Re-solve at the same time with the last rain as recycling input until land rain settles."""
    height, width = climate.grid_dimensions(world.climate_density)
    changes = []
    for _ in range(SPINUP_MAX):
        before = world.climate_cache
        history = before.moisture_history
        # A same-time refresh reuses the older input by design; date the history earlier so its rain is read.
        climate.publish_climate(world, dataclasses.replace(
            before, moisture_history=dataclasses.replace(history, elapsed_years=history.elapsed_years - 1.0)
        ))
        after = climate.compute_climate(world, height, width)
        climate.publish_climate(world, after)
        old, new = before.precipitation_mm[~before.is_ocean], after.precipitation_mm[~after.is_ocean]
        changes.append(float(np.abs(new - old).mean() / old.mean()))
        if changes[-1] < SPINUP_TOLERANCE:
            break
    return world.climate_cache, changes


def classified(world, render_image, biomes, lat, lon) -> dict[str, np.ndarray]:
    """Beck ids at the points, from the Biome view's classification and from the climate grid."""
    fields, view_ids, _share, _runner_up = render_image._classify_biome_grid(world, soft_sea_ice_edge=False)
    view_lat, view_lon = fields[0], fields[1]
    cached = world.climate_cache
    view = nearest(view_lat, view_lon, view_ids.reshape(len(view_lat), len(view_lon)), lat, lon)
    grid = nearest(cached.lat_deg, cached.lon_deg, cached.biome_ids, lat, lon)
    return {"biome_view": to_beck(view, biomes.KOPPEN_CODES), "climate_grid": to_beck(grid, biomes.KOPPEN_CODES)}


def observed_arms(world, biomes, observed, lat, lon) -> tuple[dict, dict]:
    """The classifier fed observed and/or modelled annual fields on the observations' 1 degree grid, and the
    modelled fields' errors against them."""
    o_lat, o_lon = observed["lat"], observed["lon"]
    t_obs, p_obs = observed["temperature_c"], observed["precipitation_mm"]
    is_ocean = ~np.isfinite(t_obs + p_obs)
    mesh_lat, mesh_lon = np.meshgrid(o_lat, o_lon, indexing="ij")
    cached = world.climate_cache
    t_mod = nearest(cached.lat_deg, cached.lon_deg, cached.air_temperature_c, mesh_lat, mesh_lon)
    p_mod = nearest(cached.lat_deg, cached.lon_deg, cached.precipitation_mm, mesh_lat, mesh_lon)
    arms = {}
    for name, t, p in (
        ("observed_t_observed_p", t_obs, p_obs),
        ("modelled_t_observed_p", t_mod, p_obs),
        ("observed_t_modelled_p", t_obs, p_mod),
        ("modelled_t_modelled_p", t_mod, p_mod),
    ):
        ids = biomes.smooth_biome_field(
            np.nan_to_num(t), np.nan_to_num(p), np.zeros_like(t), np.zeros_like(t), is_ocean, 0.0,
            lat_deg=o_lat, axial_tilt_deg=world.axial_tilt_deg,
        )
        arms[name] = to_beck(nearest(o_lat, o_lon, ids, lat, lon), biomes.KOPPEN_CODES)
    land = ~is_ocean
    weight = np.cos(np.radians(mesh_lat))[land]
    errors = {}
    for name, model, ref in (("temperature_c", t_mod, t_obs), ("precipitation_mm", p_mod, p_obs)):
        diff = model[land] - ref[land]
        errors[name] = {
            "reference_mean": float(np.average(ref[land], weights=weight)),
            "model_mean": float(np.average(model[land], weights=weight)),
            "rmse": float(np.sqrt(np.average(diff**2, weights=weight))),
            "correlation": float(np.corrcoef(model[land], ref[land])[0, 1]),
        }
    for name, field in (("reference", p_obs), ("model", p_mod)):
        errors["precipitation_mm"][f"{name}_land_share_under_50mm"] = float(np.average(field[land] < 50, weights=weight))
    return arms, errors


def latitude_baselines(truth: np.ndarray, lat: np.ndarray) -> dict[str, np.ndarray]:
    land = truth > 0
    one = np.full_like(truth, np.bincount(truth[land]).argmax())
    band = np.floor((lat + 90) / 5).astype(int)
    by_band = np.zeros_like(truth)
    for b in np.unique(band[land]):
        by_band[band == b] = np.bincount(truth[land & (band == b)]).argmax()
    return {"one_class_everywhere": one, "best_class_per_5deg_latitude": by_band}


def run_score(args: argparse.Namespace) -> None:
    from PIL import Image

    sys.path.insert(0, str(BACKEND))
    from app import persistence, render_image
    from app.hydroclimate import biomes, climate

    setattr(Image, "MAX_IMAGE_PIXELS", None)  # the 0.1 degree map is within bounds; the setattr satisfies vulture
    reference = np.asarray(Image.open(args.koppen))
    ref_lat = 90 - (np.arange(reference.shape[0]) + 0.5) * 180 / reference.shape[0]
    ref_lon = -180 + (np.arange(reference.shape[1]) + 0.5) * 360 / reference.shape[1]
    lat, lon = fibonacci_latlon(N_POINTS)
    truth = nearest(ref_lat, ref_lon, reference, lat, lon).astype(int)
    continent = continent_of(lat, lon)

    world = persistence.load_world_bytes(args.save.read_bytes())
    # A deliberate cold start: drop whatever the save holds and solve for its current geometry.
    climate.discard_climate(world)
    climate.publish_climate(world, climate.compute_climate(world, *climate.grid_dimensions(world.climate_density)))
    first = classified(world, render_image, biomes, lat, lon)
    _, changes = spin_up(world, climate)
    spun = classified(world, render_image, biomes, lat, lon)
    arms, errors = observed_arms(world, biomes, np.load(args.observed), lat, lon)

    result = {
        "save": args.save.name,
        "elapsed_years": world.elapsed_years,
        "node_density": world.node_density,
        "climate_density": world.climate_density,
        "points": N_POINTS,
        "reference_land_points": int((truth > 0).sum()),
        "spinup_relative_rain_change": changes,
        "maps": {name: score(truth, ids, continent) for name, ids in spun.items()},
        "maps_without_recycling": {name: score(truth, ids, continent) for name, ids in first.items()},
        "classifier_on_1deg_fields": {name: score(truth, ids, continent) for name, ids in arms.items()},
        "baselines": {name: score(truth, ids, continent) for name, ids in latitude_baselines(truth, lat).items()},
        "annual_land_errors": errors,
        "classes_biome_view": class_table(truth, spun["biome_view"]),
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps({k: v for k, v in result.items() if k != "classes_biome_view"}, indent=1))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(required=True)
    c = sub.add_parser("convert")
    c.add_argument("--nc", type=Path, required=True)
    c.add_argument("--out", type=Path, required=True)
    c.set_defaults(run=convert)
    s = sub.add_parser("score")
    for name in ("save", "koppen", "observed", "out"):
        s.add_argument(f"--{name}", type=Path, required=True)
    s.set_defaults(run=run_score)
    args = parser.parse_args()
    args.run(args)


if __name__ == "__main__":
    main()
