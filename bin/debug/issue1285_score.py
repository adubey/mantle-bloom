#!/usr/bin/env python3
"""Issue #1285: paired aggregation of `issue1285_cohort.py` outputs.

Reads `<dir>/<arm>_<seed>.json` files, pairs every arm with `control` (or `all_off`) by seed, and
prints and writes the per-step means and paired deltas the acceptance checks read: lake area,
lake share of land, bodies, groundwater volumes, the ocean-discharge decomposition (discharge
change against the change in lake evaporation + river evaporation + storage), conservation
residuals, runtime and the fill's terrain cost.

    backend/.venv/bin/python bin/debug/issue1285_score.py analysis/issue1285/cohortA \
        --baseline control --steps 1 10 20 --out analysis/issue1285/cohortA/summary.json
"""
from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

import numpy as np

KEYS = ("lake_share_of_land", "lake_area_km2", "lake_bodies", "lake_volume_km3", "largest_body_km2",
        "ocean_discharge_m3_s", "step_seconds")


def load(directory: Path) -> dict[str, dict[int, dict]]:
    runs: dict[str, dict[int, dict]] = defaultdict(dict)
    for path in sorted(directory.glob("*.json")):
        data = json.loads(path.read_text())
        if isinstance(data, dict) and "rows" in data:
            runs[data["arm"]][data["seed"]] = data
    return runs


def row_at(run: dict, step: int) -> dict | None:
    return next((r for r in run["rows"] if r["step"] == step), None)


def mean_over(runs: dict[int, dict], step: int, key: str) -> float | None:
    values = [r[key] for run in runs.values() if (r := row_at(run, step)) and key in r and r[key] is not None]
    return float(np.mean(values)) if values else None


def decomposition_gap(base: dict, arm: dict, step: int, preregistered: bool = False) -> float | None:
    """Ocean discharge change minus the change in (lake evaporation + river evaporation + storage),
    in m^3/yr-equivalent terms, as a share of the control discharge. Near zero means the water
    that stopped being lost to lakes reached the sea; large means water left the system.
    `preregistered` uses the formula as frozen before the runs: only lake evaporation, river
    evaporation and storage change (no sublimation, ice, rain, melt or dry ET terms)."""
    a, b = row_at(base, step), row_at(arm, step)
    if not a or not b or "decomposition" not in a or "decomposition" not in b:
        return None
    keys = ("lake_evaporation_m3", "lake_sublimation_m3", "river_evaporation_m3", "river_storage_change_m3",
            "lake_liquid_change_m3", "lake_ice_change_m3")
    frozen = ("lake_evaporation_m3", "river_evaporation_m3", "river_storage_change_m3", "lake_liquid_change_m3")
    if not all(k in a["decomposition"] and k in b["decomposition"] for k in keys):
        return None
    used = frozen if preregistered else keys
    lost_a = sum(a["decomposition"][k] for k in used)
    lost_b = sum(b["decomposition"][k] for k in used)
    export_a, export_b = a.get("ocean_export_m3"), b.get("ocean_export_m3")
    if export_a is None or export_b is None or export_a == 0:
        return None
    gap = (export_b - export_a) + (lost_b - lost_a)  # the plan's reading: only the loss terms
    if not preregistered and "dry_et_m3" in a["decomposition"] and "dry_et_m3" in b["decomposition"]:
        # Arms also differ in rain and dry-land evapotranspiration (a filled world has different
        # terrain and climate), so the input side is part of the water balance too.
        gross = lambda d: d["rain_m3"] + d["meltwater_m3"] - d["dry_et_m3"]  # noqa: E731
        gap -= gross(b["decomposition"]) - gross(a["decomposition"])
    return float(gap / export_a)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("directory", type=Path)
    ap.add_argument("--baseline", default="control")
    ap.add_argument("--steps", type=int, nargs="+", default=[1, 10, 20])
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()
    runs = load(args.directory)
    base = runs.get(args.baseline, {})
    summary: dict = {"baseline": args.baseline, "arms": {}}
    for arm, by_seed in sorted(runs.items()):
        entry: dict = {"seeds": sorted(by_seed), "steps": {}}
        fills = [r["fill"] for r in by_seed.values() if r.get("fill")]
        if fills:
            entry["fill_mean"] = {k: float(np.mean([f[k] for f in fills])) for k in
                                  ("passes", "raised_share_of_land", "mean_raise_m", "max_raise_m", "fill_volume_km3", "backing_error_m_p95", "backing_error_m_max", "land_area_ratio")}
            entry["fill_converged"] = all(f["converged"] for f in fills)
        for step in args.steps:
            cell = {key: mean_over(by_seed, step, key) for key in KEYS}
            paired = [s for s in by_seed if s in base]
            if paired and arm != args.baseline:
                ref = mean_over({s: base[s] for s in paired}, step, "lake_area_km2")
                now = mean_over({s: by_seed[s] for s in paired}, step, "lake_area_km2")
                cell["lake_area_change_vs_baseline"] = (now / ref - 1.0) if ref else None
                gaps = [g for s in paired if (g := decomposition_gap(base[s], by_seed[s], step)) is not None]
                cell["discharge_decomposition_gap_of_control_export"] = float(np.mean(gaps)) if gaps else None
                frozen_gaps = [g for s in paired if (g := decomposition_gap(base[s], by_seed[s], step, True)) is not None]
                cell["discharge_gap_preregistered_formula"] = float(np.mean(frozen_gaps)) if frozen_gaps else None
            entry["steps"][str(step)] = cell
        summary["arms"][arm] = entry
        print(arm, json.dumps(entry, default=float))
    if args.out:
        args.out.write_text(json.dumps(summary, indent=1, default=float) + "\n")


if __name__ == "__main__":
    main()
