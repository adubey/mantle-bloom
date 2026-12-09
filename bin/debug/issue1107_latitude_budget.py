#!/usr/bin/env python3
"""Latitude-band moisture budget from saved #1107 model maps and June/Dec ERA5.

    backend/.venv/bin/python bin/debug/issue1107_latitude_budget.py \
        --capture ISSUE1107_CAPTURE --era5 ERA5_NPZ --ice ERA5_SIC_NPZ --out RESULTS

Comparisons use spatial population SD on the same equal-area cells. ERA5
vectors are sampled means of directly integrated instantaneous vapor fluxes.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np

from issue1107_exchange_audit import scalar_on_grid
from issue1107_two_layer import YEAR, project_wind
from app.healpix_faces import build_transport_faces, prepare_face_wind
from app.healpix_grid import build
from app.hydroclimate.climate_wind import geographic_frame

EXP = ("production", "resolved", "shallow")
METRICS = ("vapor_kg_m2", "speed_m_s", "ivt_kg_m_s", "distance_km",
           "depletion_days", "evap_ocean_mm_yr", "evap_open_ocean_mm_yr", "rain_mm_yr")


class FaceFit:
    """Fit each cell's tangent vector to the same flux on its four shared faces."""
    def __init__(self, grid, faces):
        east, north = geographic_frame(grid.world_xyz, grid.lon_rad)
        linear = prepare_face_wind(faces, grid.world_xyz, east, north)
        self.cells = linear.pairs.ravel()
        basis = linear.coefficients.reshape(-1, 2) * 2
        self.east, self.north = basis.T
        self.n = grid.npix
        self.normalizer = grid.pixel_area_m2 / faces.length_m
        self.ee = self.sum(self.east**2)
        self.nn = self.sum(self.north**2)
        self.en = self.sum(self.east * self.north)
        self.det = self.ee * self.nn - self.en**2
        if self.det.min() <= 0:
            raise ValueError("degenerate face fit")

    def sum(self, value):
        return np.bincount(self.cells, weights=value, minlength=self.n)

    def vector(self, face_rate):
        normal_flux = np.repeat(face_rate * self.normalizer, 2)
        e, n = self.sum(self.east * normal_flux), self.sum(self.north * normal_flux)
        return np.stack(((e * self.nn - n * self.en) / self.det, (n * self.ee - e * self.en) / self.det))


def advect(upwind_rate, vapor, pairs):
    a, b = pairs.T
    return np.maximum(upwind_rate, 0) * vapor[..., a] + np.minimum(upwind_rate, 0) * vapor[..., b]


def two_region_ivt(saved, rates, fits, i, rows, pairs):
    v = saved[f"season_{i}_vapor"]
    mass = rates[f"season_{i}_air_mass_kg_m2"]
    edges = rates[f"season_{i}_horizontal"][:, rows]
    a, b = pairs.T
    air = edges[:, :, 0] * mass[:, a] - edges[:, :, 1] * mass[:, b]
    return fits.vector(advect(air, v / mass, pairs).sum(axis=0))


def model_seasons(capture, fits, natively, rows, pairs):
    base = capture / "humidity-exchange/baseline.npz"
    qtcm = capture / "qtcm2-inspired"
    model = {}
    with np.load(base) as saved:
        for i in range(2):
            prefix = f"season_{i}_"
            v, p, e = (saved[prefix + key] for key in (
                "vapor_kg_m2", "effective_precipitation_kg_m2_s", "evaporation_kg_m2_s"))
            rates = natively[prefix + "rates"][rows]
            ivt = fits.vector(advect(rates[:, 0] - rates[:, 1], v, pairs))
            model.setdefault("production", []).append((v, ivt, p, e))
    with np.load(qtcm / "qtcm-layer-rates.npz") as rates:
        for arm in EXP[1:]:
            with np.load(qtcm / f"qtcm_{arm}.npz") as saved:
                for i in range(2):
                    v, p, e = (saved[f"season_{i}_{key}"].sum(axis=0) for key in ("vapor", "rain", "evap"))
                    ivt = two_region_ivt(saved, rates, fits, i, rows, pairs)
                    model.setdefault(arm, []).append((v, ivt, p, e))
    return model


def earth_seasons(grid, data):
    earth = []
    for i in range(2):
        v, p, latent = (scalar_on_grid(data[k][i], data, grid) for k in (
            "total_column_water_vapour", "total_precipitation_6hr", "mean_surface_latent_heat_flux"))
        ivt = np.stack(project_wind(data["longitude"], data["latitude"], *data["ivt"][i], grid)).reshape(2, grid.npix)
        # ERA5 flux sign is downward positive. Convert mass using latent heat of vaporization.
        earth.append((v, ivt, p * 1000 / 21600., -latent / 2.5e6))
    return earth


def fields(seasons):
    vapor, ivt, rain, evap = (np.stack(a) for a in zip(*seasons, strict=True))
    v, flux, p, e = vapor.mean(axis=0), np.linalg.norm(ivt, axis=1).mean(axis=0), rain.mean(axis=0), evap.mean(axis=0)
    result = {
        "vapor_kg_m2": v, "speed_m_s": flux / v, "ivt_kg_m_s": flux,
        "distance_km": np.divide(flux, 1000 * p, out=np.full_like(p, np.nan), where=p > 0),
        "depletion_days": np.divide(v, 86400 * p, out=np.full_like(p, np.nan), where=p > 0),
        "evap_ocean_mm_yr": e * YEAR, "evap_open_ocean_mm_yr": e * YEAR, "rain_mm_yr": p * YEAR,
    }
    if not np.isfinite(v + flux + p + e).all() or v.min() <= 0 or p.min() < 0:
        raise ValueError("nonfinite field, dry vapor stock or negative precipitation")
    return result


def stats(value, mask, weights=None):
    chosen = mask & np.isfinite(value)
    if not chosen.any():
        return {"mean": None, "sd": None, "cells": 0}
    sample = value[chosen]
    w = None if weights is None else weights[chosen]
    mu = np.average(sample, weights=w)
    return {"mean": float(mu), "sd": float(np.sqrt(np.average((sample - mu)**2, weights=w))),
            "cells": int(chosen.sum())}


def summarize(data, lat, ocean, opened):
    regions = {"Global": np.isfinite(lat)}
    for lo in range(-90, 90, 15):
        regions[f"{lo}:{lo+15}"] = (lat >= lo) & (lat < lo + 15)
    summary = {}
    for band, where in regions.items():
        masks = {"evap_ocean_mm_yr": where & ocean, "evap_open_ocean_mm_yr": where & opened}
        summary[band] = {
            key: stats(data[key], masks.get(key, where),
                       data["rain_mm_yr"] if key in ("distance_km", "depletion_days") else None)
            for key in METRICS
        }
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    for field in ("capture", "era5", "ice", "out"):
        parser.add_argument(f"--{field}", type=Path, required=True)
    args = parser.parse_args()
    grid = build(64)
    faces = build_transport_faces(grid.nside)
    pairs = np.column_stack((faces.cell_i, faces.cell_j))
    fits = FaceFit(grid, faces)
    native = args.capture / "cloud-fraction/forcings.npz"
    with np.load(native) as forcing, np.load(args.era5) as earth, np.load(args.ice) as ice:
        source_pairs = forcing["season_0_pairs"]
        rows = np.searchsorted(source_pairs @ [grid.npix, 1], pairs @ [grid.npix, 1])
        if not np.array_equal(source_pairs[rows], pairs) or not np.array_equal(source_pairs, forcing["season_1_pairs"]):
            raise ValueError("model capture and rebuilt face order differ")
        lat = np.degrees(grid.lat_rad)
        if not np.allclose(lat, forcing["latitude"], rtol=0, atol=1e-10):
            raise ValueError("model capture and rebuilt latitude differ")
        ocean = forcing["native_ocean"] & (scalar_on_grid(earth["land_fraction"], earth, grid) < .5)
        ice_near = np.stack([scalar_on_grid(cover, earth, grid) for cover in ice["sea_ice"]])
        opened = ocean & (ice_near.max(axis=0) < .15)
        runs = model_seasons(args.capture, fits, forcing, rows, pairs)
        runs["ERA5"] = earth_seasons(grid, earth)
    result = {name: summarize(fields(values), lat, ocean, opened) for name, values in runs.items()}
    raw = (args.era5, args.ice, native, args.capture / "humidity-exchange/baseline.npz",
           *(args.capture / "qtcm2-inspired" / f"{name}.npz"
             for name in ("qtcm-layer-rates", "qtcm_resolved", "qtcm_shallow")))
    result["sha256"] = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in raw}
    args.out.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
