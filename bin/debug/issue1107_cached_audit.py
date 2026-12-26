#!/usr/bin/env python3
"""Audit saved evaporation and compare SST with NOAA OISST climatology (#1107).

Usage (requires numpy, matplotlib and netCDF4, e.g. an isolated plotting venv):
    python bin/debug/issue1107_cached_audit.py --baseline BASELINE.json \
        --forcings prepared-forcings.npz --oisst sst.mon.ltm.1991-2020.nc --out DIR

Uses existing captures without rerunning the climate model. NOAA data are provided
by NOAA PSL, Boulder, Colorado, USA, https://psl.noaa.gov/. Both hemispheres
are folded into absolute-latitude bands. Each dataset uses its own ocean mask.
"""
import argparse
import hashlib
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from netCDF4 import Dataset
import numpy as np


def observed_bands(path):
    with Dataset(path) as data:
        lat = data["lat"][:]
        # Month-length weighting, including the mean Gregorian leap-day fraction.
        days = np.array([31, 28.2425, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31])
        annual = np.ma.average(data["sst"][:], axis=0, weights=days)
    result = {}
    for low, high in [(0, 90), (0, 60), *zip(range(0, 90, 15), range(15, 91, 15), strict=True)]:
        selected = (abs(lat) >= low) & (abs(lat) < high)
        weights = np.broadcast_to(np.cos(np.radians(lat[selected, None])), annual[selected].shape)
        result[f"{low}-{high}"] = float(np.ma.average(annual[selected], weights=weights))
    return result


def cached_budget(forcings, checkpoint):
    seconds = 365.25 * 24 * 60 * 60
    with np.load(forcings) as data:
        ocean = data["native_ocean"]
        source = np.mean([data[f"season_{k}_evaporation"] for k in range(2)], axis=0)
    result = {
        "global_evaporation_mm_yr": float(source.mean() * seconds),
        "ocean_evaporation_mm_yr": float(source[ocean].mean() * seconds),
        "land_evaporation_mm_yr": float(source[~ocean].mean() * seconds),
        "global_latent_heat_w_m2": float(source.mean() * 2.45e6),
        "native_ocean_fraction": float(ocean.mean()),
        "ocean_evaporation_share": float(source[ocean].sum() / source.sum()),
        "year_seconds": seconds,
        "baseline_report_rain_mm_yr": checkpoint["precip_global_mm"],
        "interface_rain_mm_yr": checkpoint["lfpm"]["g3b_regions"]["global_mean_mm_yr"],
    }
    error = abs(result["global_evaporation_mm_yr"] - result["interface_rain_mm_yr"]) / result["global_evaporation_mm_yr"]
    if error > 1e-10:
        raise RuntimeError(f"cached native evaporation/interface rain mismatch: {error}")
    result["native_source_interface_rain_relative_error"] = error
    return result


def plot(rows, out):
    x = np.arange(len(rows))
    fig, ax = plt.subplots(figsize=(9, 5))
    ax.plot(x, [r["model_sst_c"] for r in rows], "o-", label="Model Earth snapshot (seed 1, age 0)")
    ax.plot(x, [r["earth_sst_c"] for r in rows], "o-", label="NOAA OISST 1991–2020")
    ax.set(xticks=x, xticklabels=[r["band"] + "°" for r in rows],
           xlabel="Absolute latitude, hemispheres combined", ylabel="Annual mean sea surface temperature (°C)",
           title="The model's ocean is especially warm at high latitudes")
    ax.grid(alpha=0.25)
    ax.legend()
    fig.text(0.5, 0.01, "Area weighted; each dataset uses its own ocean mask. OISST includes ice-influenced SST estimates.", ha="center", fontsize=8)
    fig.tight_layout(rect=(0, 0.035, 1, 1))
    fig.savefig(out / "sst-latitude-comparison.png", dpi=180)
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("baseline", "forcings", "oisst", "out"):
        parser.add_argument(f"--{name}", required=True, type=Path)
    args = parser.parse_args()
    baseline = json.loads(args.baseline.read_text())
    checkpoint = baseline["checkpoints"][0]
    observed = observed_bands(args.oisst)
    rows = [{"band": b["band"], "model_sst_c": b["sst_c"], "earth_sst_c": observed[b["band"]],
             "model_minus_earth_c": b["sst_c"] - observed[b["band"]]}
            for b in checkpoint["bands"]]
    result = {
        "save_sha256": baseline["save_sha256"], "model_commit": baseline["commit"],
        "input_sha256": {name: hashlib.sha256(getattr(args, name).read_bytes()).hexdigest()
                         for name in ("baseline", "forcings", "oisst")},
        "water_budget": cached_budget(args.forcings, checkpoint), "sst_bands": rows,
        "observed_sst_means_c": observed,
        "method": "Existing snapshot; 15-degree bands; separate ocean masks; OISST month-length weighted; model annual SST.",
        "limitations": "No causal temperature perturbation. Two solstice moisture states approximate the year. A fresh cell-level audit is separate.",
    }
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "cached-audit.json").write_text(json.dumps(result, indent=2) + "\n")
    plot(rows, args.out)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
