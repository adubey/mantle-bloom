#!/usr/bin/env python3
"""Issue #1208 knockout probes: one arm per process, from the Earth save, deterministic.

    backend/.venv/bin/python analysis/issue1208/probe_arms.py <save.bloom> --arm control|runoff-half|leak|fine \
        --out <dir>

Arms are scratch monkeypatches of the running process (no model source changes):
  control      two 10,000-year steps (the schedule that made the reference save)
  single20k    one 20,000-year step
  runoff-half  breaching.runoff_mm returns half the Fu-Budyko runoff
  leak         every LakeClimate built by hydrology gets +0.3 m/yr evaporation (booked as evaporation)
  fine         20 steps of 1,000 years
"""
from __future__ import annotations

import argparse, dataclasses, hashlib, json, sys, time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "bin" / "debug"))

from river_substep_arms import _ledger_metrics, _lake_metrics  # noqa: E402

from app import persistence  # noqa: E402
from app import world as world_mod  # noqa: E402
from app.hydroclimate import breaching, hydrology, lakes  # noqa: E402

LEAK_M_PER_YR = 0.3
MOUTHS = {"Mississippi": (29.5, -90.0), "Ganges": (23.0, 89.5), "Yellow": (37.5, 118.5), "Amazon": (-1.0, -50.0), "Nile": (31.0, 31.0), "Yangtze": (31.5, 121.0)}


def patch(arm: str) -> None:
    if arm.startswith("outlet"):
        from app.hydroclimate import river_substeps
        river_substeps.set_arm(river_substeps.parse_arm("outlet-bound:all" if arm == "outlet-all" else "outlet-bound"))
    if arm == "runoff-half":
        original = breaching.runoff_mm
        breaching.runoff_mm = lambda p, pet: 0.5 * original(p, pet)
    elif arm == "leak":
        original = lakes.LakeClimate

        def leaky(*args, **kwargs):
            c = original(*args, **kwargs)
            return dataclasses.replace(c, evaporation_m_per_yr=c.evaporation_m_per_yr + LEAK_M_PER_YR)

        lakes.LakeClimate = leaky


def metrics(world) -> dict:
    h = world.hydrology_cache
    lat = np.degrees(np.arcsin(h.points[:, 2])); lon = np.degrees(np.arctan2(h.points[:, 1], h.points[:, 0]))
    area = h.hypsometry.area_m2
    land = ~h.is_ocean
    wet = (h.lake_depth > hydrology.LAKE_MIN_VISIBLE_DEPTH_M) & land
    comps = hydrology.lake_components(wet, h.neighbor_idx)
    sizes = np.array([len(c) for c in comps]); a = np.array([area[c].sum() for c in comps]) / 1e12
    out = _lake_metrics(h)
    out.update({
        "land_lake_area_mkm2": float(area[wet].sum() / 1e12),
        "land_lake_share_pct": float(100 * area[wet].sum() / area[land].sum()),
        "bodies_land": len(comps),
        "area_mkm2_nodes_1_2": float(a[sizes <= 2].sum()), "bodies_nodes_1_2": int((sizes <= 2).sum()),
        "area_mkm2_nodes_3_10": float(a[(sizes > 2) & (sizes <= 10)].sum()), "bodies_nodes_3_10": int(((sizes > 2) & (sizes <= 10)).sum()),
        "area_mkm2_nodes_gt10": float(a[sizes > 10].sum()), "bodies_nodes_gt10": int((sizes > 10).sum()),
        "ocean_discharge_m3_s": float(h.discharge_m3_s[h.is_ocean].sum()),
    })
    for name, (la, lo) in MOUTHS.items():
        near = np.hypot(lat - la, (lon - lo) * np.cos(np.radians(la))) < 4
        out[f"max_discharge_{name}"] = float(h.discharge_m3_s[near].max())
    depth = h.lake_depth
    wa = area[wet]; wd = depth[wet]
    out["depth_share_lt5m"] = float(wa[wd < 5].sum() / wa.sum()); out["depth_share_lt10m"] = float(wa[wd < 10].sum() / wa.sum())
    out["depth_share_gt100m"] = float(wa[wd > 100].sum() / wa.sum())
    out["area_mkm2_lt10m"] = float(wa[wd < 10].sum() / 1e12)
    vols = np.array([float(np.dot(depth[c], area[c])) for c in comps]); maxd = np.array([depth[c].max() for c in comps])
    out["volume_km3_total"] = float(vols.sum() / 1e9)
    for name, pick in (("nodes_1_2", sizes <= 2), ("nodes_3_10", (sizes > 2) & (sizes <= 10)), ("nodes_gt10", sizes > 10)):
        out[f"volume_km3_{name}"] = float(vols[pick].sum() / 1e9)
    out["node_area_km2_median"] = float(np.median(area[land]) / 1e6)
    out["volume_share_in_bodies_deeper_1000m"] = float(vols[maxd > 1000].sum() / max(vols.sum(), 1.0))
    top = np.argsort(-a)[:5]
    out["top_bodies"] = [dict(lat=round(float(lat[comps[i]].mean()), 1), lon=round(float(lon[comps[i]].mean()), 1), area_mkm2=round(float(a[i]), 3), max_depth_m=round(float(maxd[i]), 0)) for i in top]
    regions = {"Pannonian": (46.5, 20.0), "Columbia": (46.0, -118.0), "AmazonE": (-3.0, -57.0), "AmazonW": (0.0, -63.0), "Egypt": (24.0, 31.0), "AralCaspian": (44.0, 60.0), "Orinoco": (6.0, -70.0)}
    for name, (la, lo) in regions.items():
        near = (np.hypot(lat - la, (lon - lo) * np.cos(np.radians(la))) < 6) & wet
        out[f"region_lake_km2_{name}"] = float(area[near].sum() / 1e6)
    out["ledgers"] = _ledger_metrics(world)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("save", type=Path); ap.add_argument("--arm", required=True, choices=("control", "single20k", "runoff-half", "leak", "fine", "lake-fine", "step5k", "step2k", "outlet", "outlet-all", "outlet-fine"))
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    data = args.save.read_bytes()
    patch(args.arm)
    world = persistence.load_world_bytes(data)
    if args.arm == "lake-fine":
        world.lake_step_years = 100.0
        world.lake_stop_mode = "exhaust"
    steps, years = {"fine": (20, 1000.0), "single20k": (1, 20000.0), "step5k": (4, 5000.0), "step2k": (10, 2000.0), "outlet-fine": (20, 1000.0)}.get(args.arm, (2, 10000.0))
    rows = []
    t0 = time.perf_counter()
    for i in range(steps):
        world_mod.step_world(world, years)
        m = metrics(world); m["step"] = i + 1; m["elapsed_years"] = world.elapsed_years
        rows.append(m)
        print(json.dumps({k: v for k, v in m.items() if k in ("step", "lake_bodies", "land_lake_area_mkm2", "bodies_land")}), flush=True)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / f"{args.arm}.json").write_text(json.dumps({"arm": args.arm, "save_sha256": hashlib.sha256(data).hexdigest(), "seconds": round(time.perf_counter() - t0, 1), "steps": rows}, indent=1))


if __name__ == "__main__":
    main()
