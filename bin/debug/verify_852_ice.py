"""Measure the #852 ice residual and audit the frozen-water inputs at every hold.

Run with PYTHONPATH=backend backend/.venv/bin/python bin/debug/verify_852_ice.py
<save> <capture-dir> warm, then use the exact warmed .bloom as <save> for
production, d2, max, parity (one 100 kyr production step), or a step length in years.
Use '-' as <save> for edge.
Run each arm separately after a compute-budget check. Use the baseline interpreter
and its backend on PYTHONPATH for d2. No model state is changed by the logging.
"""
import argparse
import hashlib
import json
import resource
import time
from pathlib import Path

import numpy as np

from app import persistence, world
from app.hydroclimate import hydrology, ice_sheet
from app.lithosphere import RHO_ICE, RHO_WATER
from probe_1263_glacier_approx import _load_world_compat

LOSS = ("surface_melt_m3", "basal_melt_m3", "calved_m3", "overflow_m3", "capped_m3")
TO_WATER = RHO_ICE / RHO_WATER


def loss(ledger):
    return sum(getattr(ledger, k) for k in LOSS)


def checked_minimum(*fields):
    """A finite minimum alone cannot exclude infinity or NaN in another array."""
    for index, field in enumerate(fields):
        if not np.isfinite(field).all() or np.any(field < 0):
            raise ValueError(f"negative or nonfinite ice field at index {index}")
    return float(min(a.min() for a in fields))


def audit_hold(real, recent, remaining, ledger, frozen, areas, records):
    scale = remaining / sum(r[0] for r in recent)
    projected = sum(r[5].accumulation_m3 * scale for r in recent)
    projected_loss = sum(loss(r[5]) * scale for r in recent)
    retained = frozen[2]
    start = vars(ledger).copy()
    closing = recent[-1][5].closing_m3
    before = ledger.residual_m3 + ledger.closing_m3 - closing
    out = real(recent, remaining, ledger, frozen)
    minimum = checked_minimum(*out)
    change = {k: getattr(ledger, k) - v for k, v in start.items()}
    booked = change["accumulation_m3"]
    booked_loss = sum(change[k] for k in LOSS)
    release, surface, bare, calved = out
    fields = {
        "release": (float(release @ areas), booked_loss - change["calved_m3"]),
        "calved": (float(calved.sum()), change["calved_m3"]),
        "surface": (float(surface @ areas), change["surface_melt_m3"]),
        "bare": (float(bare @ areas), change["snow_melted_m3"]),
    }
    records.append(dict(
        held_years=remaining, projected_acc_m3=projected, projected_loss_m3=projected_loss,
        booked_acc_m3=booked, booked_loss_m3=booked_loss,
        before_m3=before, after_m3=ledger.residual_m3 + ledger.closing_m3 - closing,
        retained_water_m3=frozen[2] - retained,
        raw_gap_water_m3=frozen[2] - retained - TO_WATER * projected,
        added_gap_water_m3=TO_WATER * (projected - booked),
        zero_loss=bool(projected > 0 and projected_loss == 0),
        min_field=minimum,
        fields_m3=fields,
    ))
    return out


def install_audit(records):
    real = hydrology._hold_remainder
    march = hydrology._march_glacier
    state = {}

    def observe(*args, **kwargs):
        state["areas"] = kwargs["areas_m2"] if "areas_m2" in kwargs else args[3]
        return march(*args, **kwargs)

    def hold(*args):
        return audit_hold(real, *args, state["areas"], records)

    hydrology._march_glacier = observe
    hydrology._hold_remainder = hold
    return state


def measure(w, years, state, holds):
    holds.clear()
    ice_sheet.MARCH_LOG.clear()
    start = time.perf_counter()
    world.step_world(w, years)
    wall = time.perf_counter() - start
    h = w.hydrology_cache
    ice = h.ice
    led = ice.ledger
    log = ice_sheet.MARCH_LOG[-1]
    depth = np.asarray(h.glacier_depth, dtype=float)
    min_depth = checked_minimum(depth)
    min_flux = checked_minimum(
        ice.ice_release_depth_m, ice.surface_melt_depth_m, ice.bare_snowmelt_depth_m, ice.calved_m3,
    )
    areas = state["areas"]
    record = dict(
        years=years, wall_s=wall, sea_m=float(w.sea_level_m), ledger=vars(led).copy(),
        frozen=vars(ice.frozen_precipitation).copy(), refused=log.get("refused_holds", 0),
        residual_m3=led.residual_m3, integrated_m3=float(depth @ areas),
        min_depth_m=min_depth, min_flux=min_flux, fields_checked=True,
        holds=list(holds), substeps=log["substeps"], held_years=log["held_years"],
        settled=log["settled"], nodes=len(depth),
    )
    print(f"{years:g} yr {wall:.2f}s n={len(depth)} intervals={log['substeps']} "
          f"held={log['held_years']} residual={led.residual_m3:g} m3", flush=True)
    return record, depth, areas


def simulate(data, raw, arm, target):
    w = _load_world_compat(raw)
    if arm == "warm":
        w.ice_age_period_years = 0.0
        w.wind_model = "diagnostic"
        w.glacier_stop_mode = "resolve"
        w.glacier_step_years = 250.0
        w.simulate_glacier_march = True
    if arm == "max":
        w.glacier_stop_mode = "max"
        w.glacier_max_substeps = 1
    if arm == "d2":
        ice_sheet.MARCH_COST = ice_sheet.march_cost("d2")
    data.update(seed=int(w.seed), age_years=float(w.elapsed_years), mode=w.glacier_stop_mode,
                interval=w.glacier_step_years, wind=w.wind_model, ice_age_period=w.ice_age_period_years,
                preset=next(k for k, v in ice_sheet.MARCH_COST_PRESETS.items() if v == ice_sheet.MARCH_COST))
    schedules = {"warm": [1 / 365.25] * 10, "production": [100000] * 3,
                 "d2": [100000], "max": [100000], "parity": [100000]}
    years = schedules[arm] if arm in schedules else [float(arm)]
    holds = []
    state = install_audit(holds)
    for i, dt in enumerate(years):
        rec, depth, areas = measure(w, dt, state, holds)
        data["steps"].append(rec)
        if not i and arm in ("production", "d2", "parity"):
            np.savez(target.with_suffix(".npz"), depth=depth, areas=areas)
        if not i and arm in ("production", "d2"):
            target.with_suffix(".bloom").write_bytes(persistence.save_exact_bytes(w))
        write_record(target, data)
    if arm == "warm":
        target.with_suffix(".bloom").write_bytes(persistence.save_exact_bytes(w))


def write_record(target, data):
    data["peak_gb"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e9
    target.write_text(json.dumps(data, indent=1, allow_nan=False, default=float) + "\n")


def edge_cases():
    """Match precipitation to raw accumulation so any new discrepancy comes from the hold."""
    for label, acc, melt in (("no loss", 1., 0.), ("positive loss", 1., 2.), ("no input", 0., 0.)):
        ledger = ice_sheet.IceLedger(opening_m3=10., accumulation_m3=acc, surface_melt_m3=melt,
                                    closing_m3=10. + acc - melt)
        snow = ice_sheet.FrozenPrecipitation(acc * TO_WATER, 0., acc * TO_WATER, 0.)
        frozen = [snow.land_m3, 0., snow.retained_m3, 0.]
        zeros = np.zeros(1)
        recent = [(250., np.array([melt]), np.array([melt]), zeros, zeros, ledger, snow)]
        results = []
        before = vars(ledger).copy(), frozen.copy()
        try:
            audit_hold(hydrology._hold_remainder, recent, 2500., ledger, frozen, np.ones(1), results)
        except ValueError as exc:
            # #852 rejects this hold before modifying either account. The caller
            # must still integrate the interval, which the world tests exercise.
            if label != "no loss" or "cannot hold" not in str(exc) or before != (vars(ledger), frozen):
                raise
            yield dict(case=label, refused=True, unchanged=True)
            continue
        rec = results[0]
        recorded = rec["booked_acc_m3"] * TO_WATER
        delta = rec["retained_water_m3"] - recorded
        limit = 1e-10 * max(rec["retained_water_m3"], recorded, 1.)
        yield dict(case=label, residual_m3=ledger.residual_m3, holds=results,
                   gap_water_m3=delta, tolerance_m3=limit, consistent=bool(abs(delta) <= limit))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("save", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("arm")
    args = p.parse_args()
    if args.arm == "edge":
        args.out.mkdir(parents=True, exist_ok=True)
        write_record(args.out / "edge.json", {"arm": "edge", "steps": list(edge_cases())})
        return
    raw = args.save.read_bytes()
    data = dict(arm=args.arm, sha256=hashlib.sha256(raw).hexdigest(), steps=[])
    target = args.out / (args.arm + ".json")
    target.parent.mkdir(parents=True, exist_ok=True)
    print(world.__file__, data["sha256"], flush=True)
    simulate(data, raw, args.arm, target)
    write_record(target, data)


if __name__ == "__main__":
    main()
