#!/usr/bin/env python3
"""Issue #1285: generate one cohort world under one arm, step it, write compact JSON.

An arm is a setting of the four world options (no monkeypatching), so the same file runs on the
branch and, as `--arm control`, on a detached origin/main worktree (which has none of the options
and is passed none of them):

    control      no options: origin/main behaviour. Valid only on a detached origin/main worktree;
                 on the branch a world generated with no options gets the new defaults, so use all_off
    all_off      groundwater_share 0, lake_sediment_capture off, basin_fill off
    full         generation defaults: bypass 60%, capture, fill
    fill_then_bypass  the fill is computed with the bypass off, then the bypass is turned on
    no_fill      bypass + capture                          (comparable to the #1208 sweep's 60% arm)
    no_bypass    fill + capture
    no_capture   fill + bypass

Cohorts (`--cohort`):
    A   the #1208 frame: cratons-first, synthetic relief, density 2, plates off, 20 steps of 10 kyr
    B   the #1279 frame: density 4, synthetic relief, keep-land-off-poles, age_force_column, the
        #1007 UI controls, plates on, 30 steps of 10 kyr
    C   the premade Earth world (seed 21, as the app sends it) at density 2, 20 steps of 10 kyr; reads the named river mouths

    backend/.venv/bin/python bin/debug/issue1285_cohort.py --cohort A --seed 204924154 \
        --arm full --out analysis/issue1285/cohortA/full_204924154.json

Readouts per step (a subset at steps 1, 10, 20 for cohort A; 1 and 26-30 for B) are compact scalars
only; no arrays. Follow the compute-budget skill before starting (one heavy run at a time).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "backend"))
sys.path.insert(0, str(HERE))

from river_substep_arms import _ledger_metrics, _lake_metrics  # noqa: E402

from app import world as world_mod  # noqa: E402
from app.hydroclimate import hydrology  # noqa: E402

ARMS = {
    "control": {},
    "all_off": {"groundwater_share": 0.0, "capture": False, "basin_fill": False},
    "full": {},
    "no_fill": {"basin_fill": False},
    "no_bypass": {"groundwater_share": 0.0},
    "no_capture": {"capture": False},
    # The fill sees the full runoff (bypass off while it is computed); the bypass is then turned on.
    "fill_then_bypass": {"groundwater_share": 0.0, "after_share": 0.6},
}
UI_CONTROLS = dict(
    lake_step_years=50.0, lake_stop_mode="resolve", lake_max_substeps=20,
    glacier_step_years=250.0, glacier_stop_mode="resolve", glacier_max_substeps=40,
    split_method="rift_lines", contact_drag_multiplier=0.5, mantle_flow_multiplier=4.0,
    ridge_push_form="potential_energy", slab_drag_form="trench_normal",
)
MOUTHS = {"Mississippi": (29.5, -90.0), "Ganges": (23.0, 89.5), "Yellow": (37.5, 118.5)}
COHORTS = {
    "A": dict(options=dict(cratons_first=True, synthetic_relief=True, node_density=2.0), plates=False, steps=20,
              report=(1, 10, 20)),
    "B": dict(options=dict(node_density=4.0, keep_land_off_poles=True, age_force_column=True, synthetic_relief=True),
              plates=True, steps=30, report=(1, 26, 27, 28, 29, 30), ui=True),
    "C": dict(options=dict(node_density=2.0, premade_world_id="earth"), plates=False, steps=20, report=(1, 10, 20)),
}


def earth_sketch():
    """The premade Earth sketch the app sends (frontend/src/premadeWorlds.ts), parsed to masks."""
    import base64
    import re

    from app import worldsketch

    text = (HERE.parents[1] / "frontend" / "src" / "premadeWorlds.ts").read_text()
    encoded = re.search(r'EARTH_PNG_B64 =\s*"([^"]+)"', text).group(1)
    return worldsketch.parse_sketch_image(base64.b64decode(encoded))


def generation_options(arm: str) -> tuple[dict, dict]:
    """(keyword options for generate_world, attributes to set on the world after generation)."""
    spec = ARMS[arm]
    kwargs: dict = {}
    after: dict = {}
    if "groundwater_share" in spec:
        kwargs["groundwater_share"] = spec["groundwater_share"]
    if "basin_fill" in spec:
        kwargs["basin_fill"] = spec["basin_fill"]
    if "after_share" in spec:
        after["groundwater_share"] = spec["after_share"]
    if spec.get("capture") is False:
        after["lake_sediment_capture"] = False
    return kwargs, after


def body_percentiles(fields) -> dict:
    area = fields.hypsometry.area_m2 / 1e6
    land = ~fields.is_ocean
    wet = (fields.lake_depth > hydrology.LAKE_MIN_VISIBLE_DEPTH_M) & land
    comps = hydrology.lake_components(wet, fields.neighbor_idx)
    sizes = np.sort(np.array([area[c].sum() for c in comps]))[::-1]
    land_km2 = float(area[land].sum())
    out = {"land_km2": land_km2, "lake_share_of_land": float(area[wet].sum() / land_km2), "bodies_land": len(comps)}
    if len(sizes):
        out.update({f"body_area_p{q}_km2": float(np.percentile(sizes, q)) for q in (20, 50, 80)})
        top = max(1, int(round(0.2 * len(sizes))))
        out["area_in_top20pct_bodies_km2"] = float(sizes[:top].sum())
        out["largest_body_km2"] = float(sizes[0])
    return out


def discharge(fields) -> dict:
    ocean_q = fields.discharge_m3_s[fields.is_ocean]
    lat = np.degrees(np.arcsin(fields.points[:, 2]))
    lon = np.degrees(np.arctan2(fields.points[:, 1], fields.points[:, 0]))
    out = {"ocean_discharge_m3_s": float(ocean_q.sum()), "top3_ocean_nodes_m3_s": [float(x) for x in np.sort(ocean_q)[::-1][:3]]}
    for name, (la, lo) in MOUTHS.items():
        near = np.hypot(lat - la, (lon - lo) * np.cos(np.radians(la))) < 4
        out[f"mouth_{name}_m3_s"] = float(fields.discharge_m3_s[near].max()) if near.any() else None
    return out


def groundwater_row(fields) -> dict:
    ledger = fields.land_water_ledger
    if ledger is None:
        return {}
    out = {"land_water_residual_m3": float(ledger.residual_m3), "rain_m3": float(ledger.rain_m3),
           "ocean_export_m3": float(ledger.ocean_export_m3)}
    for name in ("groundwater_bypass_m3", "groundwater_to_ocean_m3"):
        if hasattr(ledger, name):
            out[name] = float(getattr(ledger, name))
    return out


def decomposition(fields) -> dict:
    ledger = fields.land_water_ledger
    if ledger is None:
        return {}
    return {"lake_evaporation_m3": float(ledger.lake_evaporation_m3), "river_evaporation_m3": float(ledger.river_evaporation_m3),
            "river_storage_change_m3": float(ledger.river_storage_change_m3), "lake_liquid_change_m3": float(ledger.lake_liquid_change_m3),
            "lake_ice_change_m3": float(ledger.lake_ice_change_m3), "lake_sublimation_m3": float(ledger.lake_sublimation_m3), "dry_et_m3": float(ledger.dry_et_m3),
            "meltwater_m3": float(ledger.meltwater_m3), "rain_m3": float(ledger.rain_m3)}


def step_row(world, step: int, seconds: float) -> dict:
    fields = world.hydrology_cache
    row = {"step": step, "step_seconds": round(seconds, 2)}
    row.update(_lake_metrics(fields))
    row.update(body_percentiles(fields))
    row.update(discharge(fields))
    row.update(groundwater_row(fields))
    row["decomposition"] = decomposition(fields)
    row["ledgers"] = {k: float(v) for k, v in _ledger_metrics(world).items() if isinstance(v, (int, float))}
    return row


def capture_fill_report():
    """Spy on the fill (a no-op on origin/main) so its report lands in the JSON."""
    reports: list[dict] = []
    try:
        from app import basin_fill
    except ImportError:
        return reports
    real = basin_fill.fill_overflowing_basins

    def spy(world):
        report = real(world)
        reports.append(report.to_dict())
        return report

    basin_fill.fill_overflowing_basins = spy
    return reports


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cohort", choices=sorted(COHORTS), required=True)
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--arm", choices=sorted(ARMS), required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--steps", type=int, help="override the cohort's step count (smoke tests)")
    args = ap.parse_args()
    cohort = COHORTS[args.cohort]
    if args.arm == "control" and hasattr(world_mod.World, "groundwater_share"):
        ap.error("--arm control is for origin/main; on this branch use --arm all_off")
    kwargs, after = generation_options(args.arm)
    reports = capture_fill_report()
    t0 = time.perf_counter()
    options = dict(cohort["options"])
    if args.cohort == "C":
        options["sketch"] = earth_sketch()
    world = world_mod.generate_world(args.seed, **options, **kwargs)
    for key, value in after.items():
        setattr(world, key, value)
    result = {"cohort": args.cohort, "seed": args.seed, "arm": args.arm, "generation_seconds": round(time.perf_counter() - t0, 1),
              "fill": reports[0] if reports else None, "rows": []}
    if cohort.get("ui"):
        for key, value in UI_CONTROLS.items():
            if hasattr(world, key):
                setattr(world, key, value)
    world.simulate_plate_movement = cohort["plates"]
    result["rows"].append(dict(step_row(world, 0, 0.0)))
    for step in range(1, (args.steps or cohort["steps"]) + 1):
        t = time.perf_counter()
        world_mod.step_world(world, 10_000.0)
        row = step_row(world, step, time.perf_counter() - t)
        if step in cohort["report"] or step == (args.steps or cohort["steps"]):
            result["rows"].append(row)
        else:
            result["rows"].append({k: row[k] for k in ("step", "step_seconds", "lake_share_of_land", "lake_bodies")})
        print(json.dumps({k: row[k] for k in ("step", "lake_share_of_land", "lake_bodies", "step_seconds")}), flush=True)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=1, default=float) + "\n")


if __name__ == "__main__":
    main()
