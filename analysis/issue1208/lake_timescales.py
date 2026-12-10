#!/usr/bin/env python3
"""Issue #1208 step 5: lake filling trajectory (D1), time scales (D2) and lateral Darcy capacity (D3).

    backend/.venv/bin/python -I analysis/issue1208/lake_timescales.py <earth-etopo2022.bloom> --out <dir>

Runs the control (two 10,000-year steps) twice, with the world's own lake slice settings: the default
(1,000-year slices, stop when settled) and 100-year slices without early stop. Records the total lake
volume after every slice of each step. D2 and D3 are computed on the final state of the default run.
Assumed values (S_y, aquifer length, perimeter factor, transmissivity range) are the preregistered ones.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app import persistence  # noqa: E402
from app import world as world_mod  # noqa: E402
from app.hydroclimate import breaching, hydrology, lakes  # noqa: E402

SPECIFIC_YIELD = 0.1
T_RANGE = (1e-4, 1e-3, 1e-2, 1e-1)  # m^2/s
L_RANGE_KM = (10.0, 50.0, 100.0)
SECONDS_PER_YEAR = 3.15576e7

RECORD: list[dict] = []


def install_recorder() -> None:
    original_settle = lakes._settle_prognostic_slice
    original_solve = lakes.solve_lakes_prognostic
    state = {"t": 0.0}

    def settle(forest, depth, prev, dt, rates, climate, evap, subl, hypsometry, *rest, **kw):
        out = original_settle(forest, depth, prev, dt, rates, climate, evap, subl, hypsometry, *rest, **kw)
        state["t"] += dt
        vis = depth > hydrology.LAKE_MIN_VISIBLE_DEPTH_M
        RECORD[-1]["slices"].append({"t_end_yr": state["t"], "dt_yr": float(dt), "volume_km3": float((depth * hypsometry.area_m2).sum() / 1e9),
                                     "area_mkm2": float(hypsometry.area_m2[vis].sum() / 1e12)})
        return out

    def solve(*a, **k):
        state["t"] = 0.0
        RECORD.append({"years": float(a[3]) if len(a) > 3 else float(k.get("years", 0.0)), "substeps": k.get("substeps"), "slices": []})
        return original_solve(*a, **k)

    lakes._settle_prognostic_slice = settle
    lakes.solve_lakes_prognostic = solve
    if hasattr(hydrology, "solve_lakes_prognostic"):
        hydrology.solve_lakes_prognostic = solve


def run(data: bytes, fine: bool):  # noqa: D103
    RECORD.clear()
    world = persistence.load_world_bytes(data)
    if fine:
        world.lake_step_years = 100.0
        world.lake_stop_mode = "exhaust"
    for _ in range(2):
        world_mod.step_world(world, 10000.0)
    return world, [dict(r) for r in RECORD]


def timescales(world) -> dict:
    h = world.hydrology_cache
    c = world.climate_cache
    pts = np.asarray(h.points)
    lat = np.degrees(np.arcsin(pts[:, 2])); lon = np.degrees(np.arctan2(pts[:, 1], pts[:, 0]))
    ri = np.abs(np.subtract.outer(lat, c.lat_deg)).argmin(1); ci = np.abs(np.subtract.outer(lon, c.lon_deg)).argmin(1)
    evap = breaching.open_water_evaporation_mm(c.air_temperature_c[ri, ci]) / 1000.0
    area = h.hypsometry.area_m2
    land = ~h.is_ocean
    wet = (h.lake_depth > hydrology.LAKE_MIN_VISIBLE_DEPTH_M) & land
    comps = hydrology.lake_components(wet, h.neighbor_idx)
    R = 6.371e6
    rows = []
    for cc in comps:
        a = float(area[cc].sum()); vol = float(np.dot(h.lake_depth[cc], area[cc]))
        sup = float(h.lake_external_supply_m3_per_yr[cc].sum()); ev = float((evap[cc] * area[cc]).sum())
        net = sup - ev
        inside = np.zeros(len(pts), bool); inside[cc] = True
        level = float(h.elevation[cc].min() + h.lake_depth[cc].max())
        heads = {}
        seen = inside.copy(); frontier = np.asarray(cc)
        for ring_depth in (1, 2, 3):
            nxt = np.unique(h.neighbor_idx[frontier].ravel()); nxt = nxt[(nxt >= 0) & ~seen[nxt]]
            if len(nxt) == 0:
                break
            seen[nxt] = True; frontier = nxt
            # lowest ground within `ring_depth` rings of the lake, and its distance from the nearest lake node
            pool = np.flatnonzero(seen & ~inside)
            lo = pool[np.argmin(h.elevation[pool])]
            heads[ring_depth] = (max(level - float(h.elevation[lo]), 0.0), float(np.min(np.linalg.norm(pts[cc] - pts[lo], axis=1)) * R))
        if not heads:
            continue
        dh, d = heads[1]
        w = 2.0 * np.sqrt(np.pi * a)
        rows.append(dict(nodes=len(cc), area_km2=a / 1e6, vol_km3=vol / 1e9, supply_km3_yr=sup / 1e9, evap_km3_yr=ev / 1e9, net_km3_yr=net / 1e9,
                         fill_years=(vol / net if net > 0 else None), dh_m=dh, ell_km=d / 1e3, perim_km=w / 1e3, heads={k: v for k, v in heads.items()}))
    out = {"bodies": len(rows)}
    fy = np.array([r["fill_years"] for r in rows if r["fill_years"] is not None])
    out["fill_years_quantiles_10_50_90"] = [float(x) for x in np.percentile(fy, [10, 50, 90])]
    out["bodies_with_net_supply_le_0"] = int(sum(1 for r in rows if r["fill_years"] is None))
    for name, k in (("lt_100yr", fy < 100), ("lt_1000yr", fy < 1000), ("gt_10000yr", fy > 10000)):
        out[f"share_fill_{name}"] = float(k.mean())
    out["median_dh_m"] = float(np.median([r["dh_m"] for r in rows])); out["median_ell_km"] = float(np.median([r["ell_km"] for r in rows]))
    cap = {}
    for T in T_RANGE:
        shares = []
        for r in rows:
            if r["supply_km3_yr"] <= 0 or r["ell_km"] <= 0:
                continue
            q = T * SECONDS_PER_YEAR * (r["dh_m"] / (r["ell_km"] * 1e3)) * (r["perim_km"] * 1e3) / 1e9  # km3/yr
            shares.append(q / r["supply_km3_yr"])
        s = np.array(shares)
        cap[f"T={T:g}"] = {"median_share_of_supply": float(np.median(s)), "p90_share": float(np.percentile(s, 90)), "share_of_bodies_ge_10pct": float((s >= 0.1).mean()), "n": int(len(s))}
    out["lateral_capacity_share_of_supply"] = cap
    ring_cap = {}
    for rd in (1, 2, 3):
        for T in T_RANGE:
            shares, needed = [], []
            for r in rows:
                if rd not in r["heads"] or r["supply_km3_yr"] <= 0:
                    continue
                dh_r, ell_r = r["heads"][rd]
                if ell_r <= 0:
                    continue
                per_T = SECONDS_PER_YEAR * (dh_r / ell_r) * (r["perim_km"] * 1e3) / 1e9
                shares.append(T * per_T / r["supply_km3_yr"])
                if r["net_km3_yr"] > 0 and dh_r > 0:
                    needed.append(0.5 * r["net_km3_yr"] / per_T)
            sh = np.array(shares)
            ring_cap[f"rings={rd},T={T:g}"] = {"median_share": float(np.median(sh)), "p90_share": float(np.percentile(sh, 90)), "share_bodies_ge_10pct": float((sh >= 0.1).mean()),
                                             "median_dh_m": float(np.median([r["heads"][rd][0] for r in rows if rd in r["heads"]])), "median_T_for_50pct": float(np.median(needed)) if needed else None, "n_needed": len(needed)}
    out["lateral_capacity_by_ring"] = ring_cap
    need = {}
    for frac in (0.25, 0.5, 1.0):
        ts = []
        for r in rows:
            if r["net_km3_yr"] <= 0 or r["dh_m"] <= 0:
                continue
            per_T = SECONDS_PER_YEAR * (r["dh_m"] / (r["ell_km"] * 1e3)) * (r["perim_km"] * 1e3) / 1e9
            ts.append(frac * r["net_km3_yr"] / per_T)
        need[f"{int(frac*100)}pct_of_net_supply"] = {"median_T_m2_s": float(np.median(ts)), "p10": float(np.percentile(ts, 10)), "p90": float(np.percentile(ts, 90)), "n": len(ts)}
    out["transmissivity_needed"] = need
    tau = {}
    for T in T_RANGE:
        for L in L_RANGE_KM:
            tau[f"T={T:g},L={L:g}km"] = SPECIFIC_YIELD * (L * 1e3) ** 2 / (np.pi ** 2 * T * SECONDS_PER_YEAR)
    out["tau_gw_years"] = {k: float(v) for k, v in tau.items()}
    out["rows_sample"] = rows[:5]
    return out


def main() -> None:
    ap = argparse.ArgumentParser(); ap.add_argument("save", type=Path); ap.add_argument("--out", type=Path, required=True); ap.add_argument("--skip-fine", action="store_true")
    args = ap.parse_args()
    data = args.save.read_bytes()
    install_recorder()
    world, rec_default = run(data, fine=False)
    ts = timescales(world)
    rec_fine = [] if args.skip_fine else run(data, fine=True)[1]
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "lake_timescales.json").write_text(json.dumps({"default_slices": rec_default, "slices_100yr_exhaust": rec_fine, "timescales": ts}, indent=1))
    print(json.dumps(ts, indent=1)[:3000])


if __name__ == "__main__":
    main()
