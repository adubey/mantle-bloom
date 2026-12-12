#!/usr/bin/env python3
"""Screen a longer-rainout Earth control and run two isolated variants (#1107).

    backend/.venv/bin/python bin/debug/issue1107_longer_rainout.py SAVE \
        --previous CAPTURE --out NEW_CAPTURE

See analysis/issue1107/longer-rainout-plan.md for the controls and screen.
"""
from __future__ import annotations

import argparse
from functools import partial
import hashlib
import json
from pathlib import Path

import numpy as np

from issue1107_cloud_fraction import HumidityDistribution
import issue1107_humidity_exchange as hard
from issue1107_latitude_budget import FaceFit, advect, fields, scalar_on_grid, summarize
from app.hydroclimate.lfpm_transport import outward
from app.healpix_faces import build_transport_faces


class BackgroundExchange(HumidityDistribution):
    def __init__(self, background):
        super().__init__(0.10)
        self.background = background

    def moments(self, vapor, saturation):
        excess, deficit, slope = super().moments(vapor, saturation)
        primary = 1 - self.background
        return (primary * excess + self.background * vapor,
                primary * deficit + self.background * saturation,
                primary * slope + self.background)


def column_checks():
    k, surface, cloud, beta = (np.full(5, q) for q in (2.5e-6, 1.3, 1., 45.))
    v = np.array([0., .2, .90, 1., 1.2])
    c = np.array([0., .03, .05, .06, .07])
    dt = 2500.
    for w in (.01, .03, 1.):
        closure = BackgroundExchange(w)
        nv, nc = closure.step(v, c, k, surface, cloud, beta, dt)
        reaction, e, p = closure.fluxes(nv, nc, k, surface, cloud, beta)
        np.testing.assert_allclose(nv - v, dt * (e - reaction), atol=1e-12)
        np.testing.assert_allclose(nc - c, dt * (reaction - p), atol=1e-12)
        assert min(nv.min(), nc.min()) >= 0 and nc[1] > 0
        if w == 1:
            np.testing.assert_allclose(reaction, (nv - beta * nc) / hard.TAU_C, atol=1e-15)


def integrate(season, forcing, height, out, label, *, closure, ocean, variation):
    if variation == "lower_evaporation":
        forcing = {**forcing, "evap_rate_s": forcing["evap_rate_s"] * np.where(ocean, .7, 1.)}
    if variation == "convergent_lift":
        convergence = -outward(len(ocean), season.pairs, season.rates[:, 0] - season.rates[:, 1])
        height = height + .5 * np.clip(convergence / 1e-5, 0., 1.)
    return hard.integrate(season, forcing, height, out, label, step_fn=closure.step, flux_fn=closure.fluxes)


class Scoring:
    def __init__(self, previous, grid, ocean, prepared):
        self.grid, self.ocean = grid, ocean
        self.lat = np.degrees(grid.lat_rad)
        faces = build_transport_faces(grid.nside)
        self.pairs = np.column_stack((faces.cell_i, faces.cell_j))
        self.fit = FaceFit(grid, faces)
        keys = self.pairs @ [grid.npix, 1]
        self.rates = []
        for season in prepared:
            rows = np.searchsorted(season.pairs @ [grid.npix, 1], keys)
            np.testing.assert_array_equal(season.pairs[rows], self.pairs)
            rate = season.rates[rows]
            self.rates.append(rate[:, 0] - rate[:, 1])
        reference = previous / "latitude-budget"
        with np.load(reference / "era5.npz") as earth, np.load(reference / "sea-ice.npz") as ice:
            common_ocean = ocean & (scalar_on_grid(earth["land_fraction"], earth, grid) < .5)
            cover = np.stack([scalar_on_grid(c, earth, grid) for c in ice["sea_ice"]])
            self.open_ocean = common_ocean & (cover.max(axis=0) < .15)
        self.era5 = json.loads((reference / "results.json").read_text())["ERA5"]

    def add(self, path, arm):
        seasons = []
        with np.load(path) as fields_saved:
            for i, rate in enumerate(self.rates):
                keys = ("vapor_kg_m2", "effective_precipitation_kg_m2_s", "evaporation_kg_m2_s")
                v, p, e = [fields_saved[f"season_{i}_{k}"] for k in keys]
                seasons.append((v, self.fit.vector(advect(rate, v, self.pairs)), p, e))
        budget = fields(seasons)
        bands = summarize(budget, self.lat, self.ocean, self.open_ocean)
        arm["budget"] = bands
        for limit in (1, 100):
            arm[f"ocean_fraction_below_{limit}_mm_yr"] = float(
                (budget["rain_mm_yr"][self.ocean] < limit).mean())


def passes_baseline(arm, prod):
    aggregate = arm["budget"]["Global"]
    return {
        "rainout_distance": aggregate["distance_km"]["mean"] >= 1390.,
        "deep_inland": arm["rain_mm_yr"]["deep_interior"] >= 125.,
        "global_rain": arm["rain_mm_yr"]["global"] < prod["rain_mm_yr"]["global"],
        "open_ocean_evaporation": (aggregate["evap_open_ocean_mm_yr"]["mean"]
                                   < prod["budget"]["Global"]["evap_open_ocean_mm_yr"]["mean"]),
        "dry_ocean": arm["ocean_fraction_below_1_mm_yr"] < .10,
        "surface_saturation": max(s["ocean_fraction_above_surface_saturation"] for s in arm["seasons"]) < .01,
    }


def run(args):
    column_checks()
    data = args.save.read_bytes()
    world = hard.persistence.load_world_bytes(data)
    climate, surface, prepared, forcing = hard.capture(world)
    scoring = Scoring(args.previous, surface.geometry.coarse, surface.coarse_ocean, prepared)
    results = {"save_sha256": hashlib.sha256(data).hexdigest(), "earth": scoring.era5,
               "arms": {}, "selected_baseline": None}

    def evaluate(name, background=None, variation="baseline"):
        kwargs = {}
        if background is not None:
            closure = BackgroundExchange(background)
            kwargs["integrator"] = partial(integrate, closure=closure, ocean=surface.coarse_ocean,
                                           variation=variation)
        arm = hard.run_arm(None if background is None else .5, climate, surface, prepared,
                           forcing, args.out, arm_name=name, **kwargs)
        scoring.add(args.out / f"{name}.npz", arm)
        arm.update(background_weight=background, variation=variation)
        results["arms"][name] = arm
        print(name, arm["rain_mm_yr"], arm["budget"]["Global"]["distance_km"], flush=True)
        return arm

    def persist():
        (args.out / "summary.json").write_text(json.dumps(results, indent=2, allow_nan=False) + "\n")

    prod = evaluate("production")
    with (np.load(args.out / "production.npz") as current,
          np.load(args.previous / "humidity-exchange/baseline.npz") as archived):
        np.testing.assert_allclose(current["rain"], archived["rain"], atol=.01, rtol=0)
    persist()
    for weight in (.01, .03):
        name = f"background_{weight:g}"
        arm = evaluate(name, weight)
        arm["screen"] = passes_baseline(arm, prod)
        if all(arm["screen"].values()):
            results["selected_baseline"] = name
            persist()
            for variation in ("lower_evaporation", "convergent_lift"):
                evaluate(variation, weight, variation)
                persist()
            return
        persist()


def parse_rainout_arguments(description):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("save", type=Path)
    parser.add_argument("--previous", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    return args


if __name__ == "__main__":
    run(parse_rainout_arguments(__doc__.splitlines()[0]))
