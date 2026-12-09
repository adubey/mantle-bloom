#!/usr/bin/env python3
"""Test the longer-rainout exchange in the QTCM2-inspired pressure regions.

    backend/.venv/bin/python bin/debug/issue1107_two_layer_rainout.py SAVE \
        --previous ISSUE1107_CAPTURE --out NEW_CAPTURE

See analysis/issue1107/two-layer-longer-rainout-plan.md.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from functools import partial
import hashlib
import json
from pathlib import Path
import time

import numpy as np

import issue1107_humidity_exchange as single
from issue1107_latitude_budget import fields, summarize, two_region_ivt
from issue1107_longer_rainout import BackgroundExchange, Scoring
from issue1107_qtcm2 import vertical_rates
from issue1107_two_layer import finish_capture, measure_arm

ARMS = ("resolved", "shallow", "fixed_resolved", "fixed_shallow")
WATER_FIELDS = ("vapor_kg_m2", "cloud_kg_m2", "evaporation_kg_m2_s", "cloud_saturation")


@dataclass(frozen=True)
class LayerInputs:
    air_up: np.ndarray
    mass: np.ndarray
    baseline: tuple[np.ndarray, ...]


def verify_reaction(closure):
    share = np.array([[.425], [.575]])
    v, c, k, ss, sc, beta = [np.array(row) for row in (
        (0., .6, 1., 1.3), (.1, .035, .028, .01), (0., 0., 0., 0.),
        (1.3, 1.3, 1.3, 1.3), (1., 1., 1., 1.), (45., 12., 2., 20.),
    )]
    key = (v, c, k, ss, sc, beta)
    split = (share*v, share*c, np.broadcast_to(k, (2, 4)), share*ss, share*sc, np.broadcast_to(beta, (2, 4)))
    r, _, p = closure.fluxes(*key)
    split_r, _, split_p = closure.fluxes(*split)
    np.testing.assert_allclose(split_r.sum(axis=0), r, rtol=1e-12, atol=1e-14)
    np.testing.assert_allclose(split_p.sum(axis=0), p, rtol=1e-12, atol=1e-14)
    np.testing.assert_allclose(np.sum(closure.step(*split, 2000.), axis=1),
                               closure.step(*key, 2000.), rtol=1e-12, atol=1e-13)


def transports(season, horizontal, inputs, shallow):
    n = len(inputs.air_up)
    cells = np.arange(n)
    pairs = np.concatenate((season.pairs, season.pairs+n, np.column_stack((cells, cells+n))))
    inter = vertical_rates(inputs.air_up, inputs.mass, shallow=shallow)
    h = horizontal.reshape(-1, 2)
    return tuple(single.Transport(pairs, np.concatenate((h, r)), 2*n)
                 for r in (inter[:, :2], inter[:, 2:]))


def assess(operators, closure, thermo, v, c, fixed, source):
    r, e, p = closure.fluxes(v, c, *thermo)
    if fixed:
        e = source
    scale = max(float(e.mean()), float(p.mean()), 1e-30)
    net_v, net_c = (op.net(x.ravel()).reshape(x.shape) for op, x in zip(operators, (v, c), strict=True))
    local = max(float(abs(net_v - r + e).max()), float(abs(net_c + r - p).max())) / scale
    ledger = float(abs(e.sum() - p.sum()) / max(e.sum(), p.sum(), 1e-30))
    return e, p, local, ledger


def integrate(closure, operators, thermo, v, c, source, fixed, label):
    dt = min(op.dt for op in operators)
    for op in operators:
        op.dt = dt
    local_reaction = 0.
    for step in range(1, 30_001):
        va, ca = [op.advance(x.ravel()).reshape(x.shape)
                  for op, x in zip(operators, (v, c), strict=True)]
        v, c = closure.step(va + dt*source if fixed else va, ca, *thermo, dt)
        if step % 250 != 0:
            continue
        if min(v.min(), c.min()) < 0 or not np.isfinite(v+c).all():
            raise RuntimeError(f"{label} has invalid water stocks")
        e, p, local, ledger = assess(operators, closure, thermo, v, c, fixed, source)
        error = float(abs(v+c-va-ca-dt*(e-p)).max() / max(float((va+ca).max()), 1e-30))
        local_reaction = max(local_reaction, error)
        if local_reaction >= 1e-12:
            raise RuntimeError(f"{label} violates the reaction water budget")
        if step % 1000 == 0:
            print(label, step, f"local={local:.3g}", f"ledger={ledger:.3g}", flush=True)
        if local < 1e-7 and ledger < 1e-8:
            return (v, c, e, p), {"steps": step, "step_s": dt, "ledger": ledger,
                                  "local_water_residual": local, "local_reaction_residual": local_reaction}
    raise RuntimeError(f"{label} did not converge: local={local:.3g}, ledger={ledger:.3g}")


def solve_arm(name, season, forcing, horizontal, inputs, *, closure, ocean):
    if np.any(forcing["recycling"] != 0):
        raise ValueError("requires the initial zero-recycling Earth state")
    fixed = name.startswith("fixed")
    v, c, evap, sc = inputs.baseline
    lower = inputs.mass[0] / 2400.
    share = np.stack((lower, 1-lower))
    beta = np.broadcast_to(season.beta, share.shape)
    ss = share * forcing["saturation_kg_m2"]
    k = np.stack((np.zeros_like(lower) if fixed else forcing["evap_rate_s"] / lower,
                  np.zeros_like(lower)))
    source = np.stack((evap, np.zeros_like(evap)))
    operators = transports(season, horizontal, inputs, shallow=name.endswith("shallow"))
    label = f"{name}/{season.declination_rad:+.2f}"
    (v, c, e, p), metrics = integrate(closure, operators, (k, ss, share*sc, beta),
                                      share*v, share*c, source, fixed, label)
    if fixed:
        np.testing.assert_array_equal(source, e)
    metrics["upper_rain_share"] = float(p[1].sum() / p.sum())
    metrics["lower_ocean_above_surface_saturation"] = float((v[0, ocean] > ss[0, ocean]).mean())
    metrics["upper_vapor_share"] = float(v[1].sum() / v.sum())
    metrics["layer_vapor_kg_m2"] = v.mean(axis=1).tolist()
    arrays = dict(zip(("vapor", "cloud", "evap", "rain"), (v, c, e, p), strict=True))
    combined = [a.sum(axis=0) for a in (v, c, e, p)]
    answer = single.LFPMReferenceResult(*combined, combined[-1], metrics["ledger"], metrics["steps"])
    return answer, arrays, metrics


def prepare_layers(prepared, baseline, rates):
    wind = []
    for i, season in enumerate(prepared):
        horizontal, upward, mass = [rates[f"season_{i}_{key}"] for key in
                                    ("horizontal", "upward_kg_m2_s", "air_mass_kg_m2")]
        a, b = season.pairs.T
        signed = horizontal[:, :, 0]*mass[:, a] - horizontal[:, :, 1]*mass[:, b]
        balance = np.stack([np.bincount(a, f, minlength=len(upward)) -
                            np.bincount(b, f, minlength=len(upward)) for f in signed])
        air_error = float(abs(balance + np.stack((upward, -upward))).max() /
                          max(abs(signed).max(), 1e-30))
        if air_error >= 1e-8 or np.min(mass) <= 0 or np.max(mass[0]) >= 2400.:
            raise ValueError(f"archived transport grid or effective layer mass differs: {air_error}")
        prior = tuple(baseline[f"season_{i}_{key}"] for key in WATER_FIELDS)
        wind.append((horizontal, LayerInputs(upward, mass, prior), {"air_residual": air_error}))
    return wind


def score_arm(scoring, rates, path, prepared, arm):
    pairs = scoring.pairs
    grid = scoring.grid
    source = prepared[0].pairs
    rows = np.searchsorted(source @ [grid.npix, 1], pairs @ [grid.npix, 1])
    np.testing.assert_array_equal(source[rows], pairs)
    with np.load(path) as saved:
        seasons = []
        for i in range(2):
            v, p, e = [saved[f"season_{i}_{k}"].sum(axis=0) for k in ("vapor", "rain", "evap")]
            seasons.append((v, two_region_ivt(saved, rates, scoring.fit, i, rows, pairs), p, e))
    budget = fields(seasons)
    arm["budget"] = summarize(budget, scoring.lat, scoring.ocean, scoring.open_ocean)
    arm["native_ocean_below_100_mm_yr_pct"] = 100*float((budget["rain_mm_yr"][scoring.ocean] < 100).mean())


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("save", type=Path)
    parser.add_argument("--previous", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    data = args.save.read_bytes()
    closure = BackgroundExchange(.01)
    verify_reaction(closure)
    prev = args.previous
    previous = json.loads((prev / "longer-rainout/summary.json").read_text())
    signature = hashlib.sha256(data).hexdigest()
    if previous["save_sha256"] != signature or previous["selected_baseline"] != "background_0.01":
        raise ValueError("requires the selected longer-rainout Earth snapshot")
    fields_out, surface, prepared, forcing = single.capture(single.persistence.load_world_bytes(data))
    scoring = Scoring(prev, surface.geometry.coarse, surface.coarse_ocean, prepared)
    baseline = prev / "longer-rainout/background_0.01.npz"
    layer_rates = prev / "qtcm2-inspired/qtcm-layer-rates.npz"
    with np.load(baseline) as saved, np.load(layer_rates) as rates:
        np.testing.assert_array_equal(saved["ocean"], fields_out.is_ocean)
        winds = prepare_layers(prepared, saved, rates)
        result = {"save_sha256": signature, "baseline_sha256": hashlib.sha256(baseline.read_bytes()).hexdigest(),
                  "rates_sha256": hashlib.sha256(layer_rates.read_bytes()).hexdigest(), "arms": {},
                  "air_checks": [d for _, _, d in winds]}
        case = partial(solve_arm, closure=closure, ocean=surface.coarse_ocean)
        for name in ARMS:
            try:
                arm = measure_arm(name, fields_out, surface, prepared, forcing, winds, args.out, case_solver=case)
                score_arm(scoring, rates, args.out / f"{name}.npz", prepared, arm)
                result["arms"][name] = arm
                print(name, arm["rain_mm_yr"], arm["budget"]["Global"]["distance_km"], flush=True)
            except RuntimeError as exc:
                result["arms"][name] = {"invalid": str(exc)}
                print(name, "INVALID", exc, flush=True)
            finish_capture(result, args.out, started)


if __name__ == "__main__":
    main()
