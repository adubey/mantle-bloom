#!/usr/bin/env python3
"""Verify and time the selected RFC 0022 G2 MVP on synthetic inputs only.

Usage: backend/.venv/bin/python bin/debug/rfc0022_mvp.py --out-dir analysis/issue1088
One warmed timing per sample includes wind and moisture inputs, two solstice
winds, ocean currents and SST advection, face fluxes, LFPM and rainfall remapping.
Immutable geometry and remap weights are prepared before timing. The matched
four-season control, map rendering and verification are outside the timed loop.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from experiment_threads import EXPERIMENT_WORKERS
import json
import os
from pathlib import Path
import platform
import statistics
import time

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from rfc0022_ridge import SECONDS_PER_YEAR, diagnostics
from rfc0022_runtime import Experiment, SOLSTICES

RUNTIME_LIMIT_S = 0.29765
TRANSFER_TOLERANCE = 1e-12
LEDGER_TOLERANCE = {"S1": 1e-12, "S3": 1e-8}
RAIN_LABELS = ("Annual", "December solstice", "June solstice", "June minus December")
SEQUENTIAL_COLORS = ((245, 246, 235), (137, 197, 182), (38, 123, 148), (24, 45, 102))
DIVERGING_COLORS = ((156, 70, 33), (222, 159, 113), (250, 246, 234), (103, 168, 181), (34, 84, 133))


def seasonal_maps(capture):
    by_declination = {season["declination_rad"]: season["map"] for season in capture["seasons"]}
    south, north = (by_declination[dec] for dec in SOLSTICES)
    return np.array((capture["annual_map"], south, north, north - south)) * SECONDS_PER_YEAR


def area_statistics(mvp, control, areas):
    differences = mvp - control
    return {
        label: {"bias_mm_yr": float(delta.ravel() @ areas),
                "rmse_mm_yr": float(np.sqrt(delta.ravel()**2 @ areas)),
                "control_rms_mm_yr": float(np.sqrt(reference.ravel()**2 @ areas))}
        for label, delta, reference in zip(RAIN_LABELS, differences, control, strict=True)
    }


def coastline(land):
    edge = land != np.roll(land, 1, axis=1)
    edge[1:] |= land[1:] != land[:-1]
    return edge


def colorize(values, minimum, maximum, palette):
    fractions = np.clip((values - minimum) / (maximum - minimum), 0, 1)
    stops = np.linspace(0, 1, len(palette))
    return np.stack([np.interp(fractions, stops, channel) for channel in np.array(palette).T], axis=-1).astype("uint8")


def rainfall_maps(path, density, mvp, control, land):
    width, height = 216, 108
    left, top, gap = 103, 65, 13
    canvas = Image.new("RGB", (left + 4 * (width + gap), 365), "#fbfaf6")
    draw = ImageDraw.Draw(canvas)
    title, normal, small = (ImageFont.load_default(size=size) for size in (22, 14, 12))
    ink = "#23324b"
    draw.text((14, 12), f"Density {density}   Synthetic annual and solstice rainfall", ink, font=title)
    for column, label in enumerate(RAIN_LABELS):
        draw.text((left + column * (width + gap), 44), label, ink, font=normal)
    edge = coastline(land)
    limits = ((0, 7500, SEQUENTIAL_COLORS), (-3000, 3000, DIVERGING_COLORS))
    for row, (name, fields) in enumerate((("Two solstices", mvp), ("Four seasons", control))):
        y = top + row * (height + gap)
        draw.text((12, y + height // 2 - 7), name, ink, font=normal)
        for column, values in enumerate(fields):
            minimum, maximum, palette = limits[1] if column == 3 else limits[0]
            pixels = colorize(values, minimum, maximum, palette)
            pixels[edge] = 0.52 * pixels[edge] + 0.48 * np.array([24, 35, 57])
            panel = Image.fromarray(pixels).resize((width, height), Image.Resampling.BOX)
            canvas.paste(panel, (left + column * (width + gap), y))
    for index, (minimum, maximum, palette) in enumerate(limits):
        x, y = left + index * 412, 308
        samples = np.repeat(np.linspace(minimum, maximum, 201)[None, :], 10, axis=0)
        canvas.paste(Image.fromarray(colorize(samples, minimum, maximum, palette)), (x, y))
        draw.text((x, y + 15), str(minimum), ink, font=small)
        draw.text((x + 98, y + 15), str((minimum + maximum) // 2), ink, font=small)
        draw.text((x + 174, y + 15), str(maximum), ink, font=small)
        draw.text((x + 215, y - 3), "mm/yr equivalent" if index == 0 else "mm/yr difference", ink, font=small)
    draw.text((14, 348), "Equirectangular, north up. Coastlines are outlined. Colors clip to the displayed scale.", ink, font=small)
    canvas.save(path, optimize=True)


def describe_capture(capture):
    return {"wind_nside": capture["wind_nside"], "moisture_nside": capture["moisture_nside"],
            "annual_transfer": capture["annual_transfer"],
            "seasons": [{key: value for key, value in season.items() if key != "map"}
                        for season in capture["seasons"]]}


def run_pipeline(density, pool, samples, out_dir):
    start = time.perf_counter()
    experiment = Experiment(True, False, False, 16, 0.5, density=density, mvp=True)
    setup_s = time.perf_counter() - start
    experiment.run("MVP", pool)
    timings = [experiment.run("MVP", pool) for _ in range(samples)] if density == 4 else []
    mvp, mvp_capture = experiment.run("MVP", pool, capture=True)
    experiment.run("MVP4", pool)
    control, control_capture = experiment.run("MVP4", pool, capture=True)
    mvp_maps, control_maps = seasonal_maps(mvp_capture), seasonal_maps(control_capture)
    rainfall_maps(out_dir / f"mvp-rainfall-density-{density}.png", density, mvp_maps, control_maps,
                  ~experiment.target_ocean)
    source_weights = np.asarray(experiment.mass_map.sum(axis=0)).ravel() * experiment.fine.npix
    uniform = (experiment.mass_map @ np.ones(experiment.fine.npix)) / experiment.target_areas
    return {"static_setup_s": setup_s, "compatibility_shape": experiment.shape,
            "remap_max_source_weight_error": float(abs(source_weights - 1).max()),
            "remap_uniform_rms": float(np.sqrt((uniform - 1)**2 @ experiment.target_areas)),
            "mvp": {**mvp, **describe_capture(mvp_capture)},
            "four_seasons": {**control, **describe_capture(control_capture)},
            "map_differences": area_statistics(mvp_maps, control_maps, experiment.target_areas),
            "timed_mvp_samples": timings}


def budget_passes(budget):
    return (max(budget["ledger"], budget["independent_ledger"]) < LEDGER_TOLERANCE[budget["tier"]]
            and min(budget["min_vapor_kg_m2"], budget["min_cloud_kg_m2"]) >= 0)


def transfer_passes(budget):
    return max(budget["max_parent_residual"] or 0, budget["global_prolongation_residual"],
               budget["interface_residual"]) < TRANSFER_TOLERANCE


def fixture_checks(fixtures):
    ratios = []
    budgets = []
    for fixture in fixtures.values():
        for name in ("zonal_ridge", "finite_ridge"):
            ridge = fixture[name]
            bands = ridge["ratio_to_flat_by_band"]
            dry_bands = (bands["lee_slope"], bands["plateau_upstream"], bands["plateau_downstream"])
            ratios.append(bands["windward_slope"] > 1 > max(dry_bands))
            budgets.extend(ridge["solstices"])
            budgets.extend(ridge["flat_budget"]["solstices"])
        for variant in fixture["cold_land"].values():
            budgets.extend(variant["solstices"])
    return {"ridge_response": all(ratios), "fixture_water_budgets": all(map(budget_passes, budgets)),
            "fixture_parent_transfer": all(
                b.get("max_parent_residual", 0) < TRANSFER_TOLERANCE for b in budgets)}


def gate_result(pipelines, fixtures):
    d1, d4 = (pipelines[str(d)] for d in (1, 4))
    low, high = d1["mvp"], d4["mvp"]
    mean_change = (high["mean_rain_kg_m2_s"] / low["mean_rain_kg_m2_s"] - 1) * 100
    land_share_change = (high["land_rain_share"] - low["land_rain_share"]) * 100
    times = [sample["total_s"] for sample in d4["timed_mvp_samples"]]
    modes = [run[mode] for run in pipelines.values() for mode in ("mvp", "four_seasons")]
    seasons = [season for mode in modes for season in mode["seasons"]]
    transfers = [*seasons, *(mode["annual_transfer"] for mode in modes)]
    checks = {**fixture_checks(fixtures), "pipeline_water_budgets": all(map(budget_passes, seasons)),
              "pipeline_transfers": all(map(transfer_passes, transfers)) and all(
                  r["remap_max_source_weight_error"] < TRANSFER_TOLERANCE for r in pipelines.values()),
              "global_rainfall": abs(mean_change) <= 5, "land_ocean_share": abs(land_share_change) <= 3,
              "density_4_runtime": max(times) < RUNTIME_LIMIT_S}
    return {"checks": checks, "all_checks_pass": all(checks.values()), "mean_rain_change_percent": mean_change,
            "land_share_change_pp": land_share_change, "median_density_4_s": statistics.median(times),
            "max_density_4_s": max(times), "density_4_limit_s": RUNTIME_LIMIT_S}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--samples", type=int, default=7)
    args = parser.parse_args()
    if args.samples < 1:
        parser.error("--samples must be positive")
    args.out_dir.mkdir(parents=True, exist_ok=True)
    load_before = os.getloadavg()
    with ThreadPoolExecutor(max_workers=EXPERIMENT_WORKERS) as pool:
        pipelines = {str(d): run_pipeline(d, pool, args.samples, args.out_dir) for d in (1, 4)}
    fixtures = {str(d): diagnostics(n, True, coarse=d == 4, mvp=True) for d, n in ((1, 32), (4, 128))}
    result = {"g1_pr": 1086, "inputs": "deterministic synthetic globe, ridge and polar land", "world_seeds": [],
              "host": {"platform": platform.platform(), "processor": platform.processor(),
                       "logical_cpus": os.cpu_count(), "load_before": load_before, "load_after": os.getloadavg()},
              "four_season_declinations_rad": [SOLSTICES[0], 0.0, SOLSTICES[1], 0.0],
              "thread_pool_workers": EXPERIMENT_WORKERS, "blas_threads": os.getenv("OPENBLAS_NUM_THREADS"),
              "omp_threads": os.getenv("OMP_NUM_THREADS"), "remap_samples_per_dimension": 16, "nested_warm_start": False,
              "ledger_tolerances": LEDGER_TOLERANCE, "transfer_tolerance": TRANSFER_TOLERANCE,
              "pipelines": pipelines, "fixtures": fixtures, "gate": gate_result(pipelines, fixtures)}
    (args.out_dir / "mvp.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    print(json.dumps(result["gate"], indent=2))


if __name__ == "__main__":
    main()
