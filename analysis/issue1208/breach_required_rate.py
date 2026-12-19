#!/usr/bin/env python3
"""#1208 follow-up (read-only): what incision rate would each closed pit need to open in one step?

For every pit the breach gate sees, `cost_m` is the cut its cheapest outlet needs, in metres of
reference-strength rock (the gate compares it with BREACH_REFERENCE_CARVE_M_PER_MYR * dt). Dividing by the step
gives the effective rate in m/Myr; dividing by the budget gives a multiple of the reference rate. The
water-balance gate's `endorheic_pits` are excluded: they stay closed on purpose.

    backend/.venv/bin/python -I analysis/issue1208/breach_required_rate.py --save <earth.bloom> --out <dir> [--step-years 10000]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(HERE))

from app import persistence  # noqa: E402
from app import world as world_mod  # noqa: E402
from app.hydroclimate import breaching, hydrology  # noqa: E402

CAPTURE: dict = {}


def install() -> None:
    original = breaching.breach_depressions

    def wrapped(elevation, is_ocean, neighbor_idx, channel_depth, carve_rate, years, *a, **k):
        result = original(elevation, is_ocean, neighbor_idx, channel_depth, carve_rate, years, *a, **k)
        CAPTURE.update(years=float(years), cost=np.asarray(result.cost_m), breached=np.asarray(result.breached_pits),
                       closed=np.asarray(result.closed_pits), endorheic=np.asarray(result.endorheic_pits))
        return result

    breaching.breach_depressions = wrapped


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--save", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--step-years", type=float, default=10_000.0)
    args = ap.parse_args()
    install()
    data = args.save.read_bytes()
    world = persistence.load_world_bytes(data)
    rows = []
    for step in range(1, 3):
        world_mod.step_world(world, args.step_years)
        h = world.hydrology_cache
        dt_myr = CAPTURE["years"] / 1e6
        budget = breaching.BREACH_REFERENCE_CARVE_M_PER_MYR * dt_myr
        cost = CAPTURE["cost"]
        closed = CAPTURE["closed"][np.isfinite(cost[CAPTURE["closed"]])]
        closed = np.setdiff1d(closed, CAPTURE["endorheic"])
        mult = cost[closed] / budget
        wet = (np.asarray(h.lake_depth) > hydrology.LAKE_MIN_VISIBLE_DEPTH_M) & ~np.asarray(h.is_ocean)
        area = np.asarray(h.hypsometry.area_m2)
        comps = hydrology.lake_components(wet, h.neighbor_idx)
        body_of = np.full(len(wet), -1)
        for i, c in enumerate(comps):
            body_of[c] = i
        per_body = {}
        for pit, m in zip(closed.tolist(), mult.tolist()):
            b = body_of[pit]
            if b >= 0:
                per_body[b] = min(per_body.get(b, np.inf), m)
        b_mult = np.array([per_body.get(i, np.nan) for i in range(len(comps))])
        b_area = np.array([area[c].sum() for c in comps]) / 1e12
        have = np.isfinite(b_mult)

        def q(x, ps=(5, 10, 25, 50, 75, 90)):
            return [float(v) for v in np.percentile(x, ps)] if len(x) else []

        shares = {}
        for k in (1, 3, 10, 30, 100, 300, 1000):
            shares[f"le_{k}x_reference_rate"] = {"pits": float(np.mean(mult <= k)), "lake_area_in_bodies": float(b_area[have & (b_mult <= k)].sum() / max(b_area[have].sum(), 1e-12))}
        rows.append({
            "step": step, "years": CAPTURE["years"], "budget_m": budget, "pits_closed_with_route": int(len(closed)),
            "pits_endorheic_excluded": int(len(CAPTURE["endorheic"])), "pits_breached": int(len(CAPTURE["breached"])),
            "required_multiple_of_budget_quantiles_5_10_25_50_75_90": q(mult),
            "required_rate_m_per_myr_quantiles_5_10_25_50_75_90": q(mult * 300.0),
            "bodies": int(len(comps)), "bodies_with_closed_pit": int(have.sum()), "lake_area_mkm2_bodies_with_pit": float(b_area[have].sum()),
            "lake_area_mkm2_total": float(b_area.sum()), "body_required_multiple_quantiles_5_10_25_50_75_90": q(b_mult[have]), "shares": shares,
        })
        print(step, json.dumps({k: rows[-1][k] for k in ("pits_closed_with_route", "pits_endorheic_excluded", "pits_breached", "bodies_with_closed_pit")}),
              [round(v, 1) for v in rows[-1]["required_multiple_of_budget_quantiles_5_10_25_50_75_90"]], flush=True)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "required_rate.json").write_text(json.dumps({"save_sha256": hashlib.sha256(data).hexdigest(), "step_years": args.step_years, "rows": rows}, indent=1) + "\n")


if __name__ == "__main__":
    main()
