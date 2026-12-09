"""RFC 0023 Gate G2 runner, 7-arm attribution ladder, and scorecard evaluator (#1180).

Drives arms `A0`, `A1p`, `A1m`, `A1`, `A2`, `A3`, `A4` using the unified `slab_scorer.py` offline yardstick and
evaluates all G2 gate, attribution, step-check, and falsification criteria from RFC 0023.

Subcommands:
    run       Step one (arm, seed) plates-only and write its compact per-seed JSON:
              backend/.venv/bin/python bin/debug/g2_slab_eval.py run --arm A4 \\
                  --settings analysis/issue1170/settings.json --setting flow4-brake0.5 \\
                  --seed 106533960 --years 200 --step-myr 1 \\
                  --out ~/mantle-bloom-captures/rfc0023/g2/A4/106533960.json

    queue     Run arms x seeds sequentially (one process per run, skipping existing files when `--resume`):
              backend/.venv/bin/python bin/debug/g2_slab_eval.py queue --arms A1p A1m A1 A2 A3 A4 \\
                  --settings analysis/issue1170/settings.json --setting flow4-brake0.5 \\
                  --seeds-file analysis/issue958/development-seeds.json --n-seeds 10 --resume \\
                  --out ~/mantle-bloom-captures/rfc0023/g2

    evaluate  Aggregate per-arm runs, compute attribution deltas, check G2 gate criteria, step check & falsification:
              backend/.venv/bin/python bin/debug/g2_slab_eval.py evaluate \\
                  --runs ~/mantle-bloom-captures/rfc0023/g2 \\
                  --a0-baseline analysis/rfc0023/g0-baseline.json \\
                  --out analysis/rfc0023/g2-evaluation.json
"""

from __future__ import annotations

import argparse
import inspect
import json
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path[:0] = [str(HERE), str(REPO / "backend")]

import slab_scorer as sc  # noqa: E402

ARMS = ("A0", "A1p", "A1m", "A1", "A2", "A3", "A4")
LADDER_DELTAS = (("A1m", "A1p"), ("A1", "A1m"), ("A2", "A1"), ("A3", "A2"), ("A4", "A3"), ("A4", "A0"))
JUDGED_MYR = ("100", "150", "200")


def arm_generation_kwargs(arm: str, world_knobs: dict, f_seed: float | None = None) -> dict:
    """World generation keyword arguments for a G2 arm (`A0`..`A4`)."""
    if arm not in ARMS:
        raise ValueError(f"unknown G2 arm {arm!r}; expected one of {ARMS}")
    if arm == "A0":
        return {"slab_memory": False}
    kwargs: dict = {
        "slab_memory": True,
        "slab_arm": arm,
        "age_force_column": bool(world_knobs.get("age_force_column", False)),
    }
    if f_seed is not None:
        kwargs["slab_f_seed"] = float(f_seed)
    return kwargs


def _initial_slab_front_match(world, chunk: dict, match_rad: float) -> bool:
    """True if `chunk` overlaps a model `ContactFront` flagged `initial_slab_a`/`initial_slab_b`."""
    from app import geometry

    fronts = getattr(world, "contact_fronts", None)
    if not fronts:
        return False
    by_pid = {p.plate_id: p for p in world.plates if p.node_count() > 0}
    lo, hi = chunk["plates"]
    pts_list = []
    for cf in fronts:
        if cf.plate_ids != (lo, hi):
            continue
        if cf.initial_slab_a and lo in by_pid and len(cf.side_a_points):
            pts_list.append(geometry.to_world(by_pid[lo].frame, cf.side_a_points))
        if cf.initial_slab_b and hi in by_pid and len(cf.side_b_points):
            pts_list.append(geometry.to_world(by_pid[hi].frame, cf.side_b_points))
    if not pts_list:
        return False
    d, _ = cKDTree(np.concatenate(pts_list, axis=0)).query(chunk["pts"], distance_upper_bound=match_rad)
    return bool(np.any(np.isfinite(d)))


def _model_attached_side(world, chunk: dict, match_rad: float) -> int | None:
    """Return the model `ContactFront.attached_side` overlapping `chunk`, if any."""
    from app import geometry

    fronts = getattr(world, "contact_fronts", None)
    if not fronts:
        return None
    by_pid = {p.plate_id: p for p in world.plates if p.node_count() > 0}
    lo, hi = chunk["plates"]
    for cf in fronts:
        if cf.plate_ids != (lo, hi) or cf.attached_side not in (lo, hi):
            continue
        pts = cf.side_a_points if cf.attached_side == lo else cf.side_b_points
        plate = by_pid.get(cf.attached_side)
        if plate is None or not len(pts):
            continue
        wpts = geometry.to_world(plate.frame, pts)
        d, _ = cKDTree(wpts).query(chunk["pts"], distance_upper_bound=match_rad)
        if np.any(np.isfinite(d)):
            return int(cf.attached_side)
    return None


def _initial_slab_persistence(world, seeded_init_length_m: float) -> dict[str, float]:
    """Share of t=0 initial-slab front length still pulling (attached and active) at the current step."""
    fronts = getattr(world, "contact_fronts", None) or []
    pulling_len = 0.0
    for cf in fronts:
        if cf.attached_side not in cf.plate_ids:
            continue
        is_init = cf.initial_slab_a if cf.attached_side == cf.plate_ids[0] else cf.initial_slab_b
        if is_init and np.isnan(cf.inactive_since_years) and cf.side_c(cf.attached_side) > 0.0:
            pulling_len += float(cf.length_m)
    return {
        "initial_slab_front_length_m": seeded_init_length_m,
        "initial_slab_pulling_length_m": pulling_len,
        "initial_slab_pulling_share": pulling_len / seeded_init_length_m if seeded_init_length_m > 0.0 else float("nan"),
    }


def _warmup_center_distances_km(world) -> dict[str, float]:
    """Median and p90 angular distance (km) from each warm-up centre to the nearest active front."""
    from app import geometry

    centres = getattr(world, "warmup_centres", None) or []
    fronts = getattr(world, "contact_fronts", None) or []
    if not centres or not fronts:
        return {"warmup_centre_count": len(centres), "warmup_dist_median_km": float("nan"), "warmup_dist_p90_km": float("nan")}
    by_pid = {p.plate_id: p for p in world.plates if p.node_count() > 0}
    fpts = []
    for cf in fronts:
        for pid, lpts in ((cf.plate_ids[0], cf.side_a_points), (cf.plate_ids[1], cf.side_b_points)):
            if pid in by_pid and len(lpts):
                fpts.append(geometry.to_world(by_pid[pid].frame, lpts))
    if not fpts:
        return {"warmup_centre_count": len(centres), "warmup_dist_median_km": float("nan"), "warmup_dist_p90_km": float("nan")}
    tree = cKDTree(np.concatenate(fpts, axis=0))
    c_pos = np.array([c.position for c in centres], dtype=float)
    d_chord, _ = tree.query(c_pos)
    d_rad = 2.0 * np.arcsin(np.clip(0.5 * d_chord, 0.0, 1.0))
    d_km = d_rad * (sc.RADIUS_M / 1e3)
    return {
        "warmup_centre_count": len(centres),
        "warmup_dist_median_km": float(np.median(d_km)),
        "warmup_dist_p90_km": float(np.percentile(d_km, 90)),
    }


def _seeded_scale_metrics(world) -> dict[str, float]:
    """Scale of seeded slab systems at t=0: ribbon length, inventory volume vs live surface Hm, share below 660 km."""
    from app import slabs

    fronts = getattr(world, "contact_fronts", None) or []
    ribbon = getattr(world, "slab_ribbons", None)
    inv = getattr(world, "slab_inventory", None)
    live_hm = sum(
        float(np.dot(p.collect("mantle_lithosphere_thickness_m"), p.node_areas_m2()))
        for p in world.plates if p.node_count() > 0
    )
    rib_vol = slabs.ribbon_volume(ribbon) if ribbon is not None else 0.0
    inv_vol = slabs.inventory_volume(inv) if inv is not None else 0.0
    below_660 = float(inv.volume_m3[inv.depth_m > 660_000.0].sum()) if inv is not None and len(inv) else 0.0
    tot_slab = rib_vol + inv_vol
    return {
        "seeded_front_length_km": sum(float(cf.length_m) for cf in fronts if cf.attached_side >= 0) / 1e3,
        "seeded_ribbon_volume_m3": rib_vol,
        "seeded_inventory_volume_m3": inv_vol,
        "seeded_vs_live_hm_ratio": tot_slab / live_hm if live_hm > 0.0 else float("nan"),
        "seeded_share_below_660km": below_660 / tot_slab if tot_slab > 0.0 else 0.0,
    }


def _hm_crosscheck_residual(world) -> float:
    """RFC 0023 cross-check (#1180): routed subduction vs `hm_ledger`'s `oceanic_and_deep_subduction` sink.

    The earlier inventory-closure form cannot gate at 1e-9: `hm_ledger` carries a signed
    residual by design (`phase_budget_diagnostics`), and an A0 control leaks 2e-5 in
    60 Myr. The RFC's measurable Hm identity is this cross-check, which closes to ~1e-13.
    """
    ledger = getattr(world, "slab_ledger", None)
    accounts = getattr(world, "hm_source_sink_ledger", None)
    if ledger is None or not accounts:
        return 0.0
    routed = float(ledger.routed_subduction_m3)
    if routed <= 0.0:
        return 0.0
    sink = float(accounts.get("oceanic_and_deep_subduction", {}).get("scopes", {}).get("all", {}).get("sink_m3", 0.0))
    return float(abs(routed - sink) / max(routed, sink, 1.0))


def _slab_ledger_residual(world) -> float:
    from app import slabs

    ribbon = getattr(world, "slab_ribbons", None)
    inv = getattr(world, "slab_inventory", None)
    ledger = getattr(world, "slab_ledger", None)
    if ribbon is None or inv is None or ledger is None:
        return 0.0
    return float(slabs.ledger_residual(ribbon, inv, ledger))


def _step_once_with_capture(world, step_years: float, recorder, record_step: bool) -> tuple[list[dict], float]:
    from app import torque
    from app import world as world_module

    captures: list[dict] = []
    torque.SOLVE_CAPTURE = captures
    t0 = time.perf_counter()
    try:
        world_module.step_world(world, step_years)
    finally:
        torque.SOLVE_CAPTURE = None
    dt_wall = time.perf_counter() - t0 if record_step else 0.0
    if recorder is not None and record_step:
        recorder.observe(world, step_years)
    return captures, dt_wall


def run_g2_seed(args: argparse.Namespace) -> dict:
    """Step one (arm, seed) plates-only with `slab_scorer` offline tracking plus G2 diagnostics."""
    import calibrate_plate_forces as cal
    import rift_line_recorder as rec
    from app import collision_polarity as cp
    from app import geometry, healpix_grid, merge_split, rift_damage
    from app import world as world_module
    from app.elevation_lines import line_spacing_rad

    if args.seed in sc.refused_seeds(args.heldout):
        sys.exit(f"seed {args.seed} is held out")
    setting = cal.load_setting(args.settings, args.setting)
    world_knobs = {**setting["world_knobs"], **args.world_knobs}
    gen_kwargs = arm_generation_kwargs(args.arm, world_knobs, f_seed=args.f_seed)

    t_gen0 = time.perf_counter()
    if "world_knobs" in inspect.signature(world_module.generate_world_progress).parameters:
        gen_kwargs["world_knobs"] = world_knobs
    world = world_module.generate_world(args.seed, node_density=args.node_density, **gen_kwargs)
    world.simulate_climate_biomes = False
    world.debug_diagnostics = True
    for name, value in world_knobs.items():
        if not hasattr(world, name):
            sys.exit(f"the world has no knob {name!r}")
        setattr(world, name, value)
    world.split_method = setting["split_method"]
    world.rift_line_params = dict(setting["params"])
    merge_split.check_split_settings(world)
    cal.apply_module_knobs(setting["module_knobs"])
    gen_s = time.perf_counter() - t_gen0

    spacing = line_spacing_rad(world.node_density)
    bin_rad = cp.EVIDENCE_BIN_SPACINGS * spacing
    match_rad = sc.MATCH_SPACINGS * spacing
    tracker = sc.OfflineFrontTracker(spacing_rad=spacing, episode_gap_myr=sc.EPISODE_GAP_MYR, chunk_m=args.chunk_km * 1e3)
    grid = healpix_grid.build(16)
    speed_eval = sc.build_speed_acceptance_evaluator(args.pb2002_steps)
    samples_wanted = {round(float(t), 6) for t in args.at}
    steps = round(args.years / args.step_myr)
    max_pos = max((t for t in samples_wanted if t > 0.0), default=0.0)
    total_steps = max(steps, round(max_pos / args.step_myr) + 1) if max_pos > 0.0 else steps

    seeded_scale = _seeded_scale_metrics(world)
    seeded_init_len_m = seeded_scale["seeded_front_length_km"] * 1e3
    splits_count, merges_count = 0, 0
    orig_split, orig_merge = merge_split.maybe_split_plate, merge_split.merge_plates

    def counting_split(w, plate, step_years=0.0):
        nonlocal splits_count
        res = orig_split(w, plate, step_years)
        if res is not None:
            splits_count += 1
        return res

    def counting_merge(w, id_keep, id_absorb):
        nonlocal merges_count
        orig_merge(w, id_keep, id_absorb)
        merges_count += 1

    max_hm_residual = 0.0

    cum_routed_hm = cum_unfronted_hm = cum_fronted_area = cum_non_attached = 0.0
    max_slab_residual = _slab_ledger_residual(world)
    scorer_s = step_sim_s = 0.0
    site_history: list[tuple[float, np.ndarray]] = []
    samples: dict[str, dict] = {}
    pending: tuple[str, dict] | None = None
    since_elapsed = world.elapsed_years
    recorder = rec.Recorder(rift_damage.runtime(world).params.eps_cand) if setting["split_method"] == "rift_lines" else None
    if 0.0 in samples_wanted and speed_eval is not None:
        samples["0"] = speed_eval(world, args.seed, 0.0)

    merge_split.maybe_split_plate = counting_split
    merge_split.merge_plates = counting_merge
    try:
        with sc.RetreatCaptureTap() as retreat_tap:
            for k in range(1, total_steps + 1):
                retreat_tap.step_removals.clear()
                captures, dt_wall = _step_once_with_capture(world, args.step_myr * 1e6, recorder, k <= steps)
                step_sim_s += dt_wall

                t_sc0 = time.perf_counter()
                built = sc.build_offline_fronts(captures, spacing, chunk_m=args.chunk_km * 1e3)
                if pending is not None:
                    sc._finalize_pending_sample(pending, captures, built, samples)
                    pending = None
                if k > steps:
                    scorer_s += time.perf_counter() - t_sc0
                    break
                myr = round(k * args.step_myr, 6)
                max_slab_residual = max(max_slab_residual, _slab_ledger_residual(world))
                max_hm_residual = max(max_hm_residual, _hm_crosscheck_residual(world))
                step_sites = [
                    geometry.to_world(p.frame, store.local_points()[sel])
                    for p in world.plates
                    if p.node_count() > 0 and (store := world.collision_evidence.get(p.plate_id)) is not None and len(store)
                    and np.any(sel := (store.last_seen >= since_elapsed) & (store.source == cp.SOURCE_CONSUMPTION) & (store.role == cp.ROLE_UPPER))
                ]
                since_elapsed = world.elapsed_years
                site_history.append((myr, np.concatenate(step_sites, axis=0) if step_sites else np.zeros((0, 3))))

                max_rate = max((float(np.linalg.norm(p.omega)) for p in world.plates if p.node_count() > 0), default=0.0)
                att = tracker.step(
                    myr, built["fronts"], retreat_tap.step_removals,
                    max_shift_rad=max_rate * args.step_myr * 1e6,
                    model_initial_Matcher=lambda ch: _initial_slab_front_match(world, ch, match_rad),
                    model_attached_side=lambda ch: _model_attached_side(world, ch, match_rad),
                )
                cum_routed_hm += att["routed_hm_volume_m3"]
                cum_unfronted_hm += att["unfronted_hm_volume_m3"]
                cum_fronted_area += att["fronted_ocean_area_m2"]
                cum_non_attached += att["non_attached_ocean_area_m2"]

                if myr in samples_wanted:
                    p1 = sc.p1_site_ages(site_history, bin_rad, args.step_myr, myr)
                    row = {
                        "myr": myr,
                        **tracker.score_episodes_and_smearing(myr, built["fronts"]),
                        "p1_site_median_age_myr": float(np.median(p1)) if len(p1) else float("nan"),
                        "non_attached_consumed_area_share_cum": cum_non_attached / cum_fronted_area if cum_fronted_area > 0.0 else 0.0,
                        "unfronted_routed_volume_share_cum": cum_unfronted_hm / cum_routed_hm if cum_routed_hm > 0.0 else 0.0,
                        "splits_per_100myr": splits_count / (myr / 100.0),
                        "merges_per_100myr": merges_count / (myr / 100.0),
                        **sc.validity_and_flow_watch(world, built["fronts"], tracker, grid),
                        **_initial_slab_persistence(world, seeded_init_len_m),
                        **_warmup_center_distances_km(world),
                    }
                    if speed_eval is not None:
                        row.update(speed_eval(world, args.seed, myr))
                    pending = (str(int(myr)) if float(myr).is_integer() else str(myr), row)
                scorer_s += time.perf_counter() - t_sc0
    finally:
        merge_split.maybe_split_plate = orig_split
        merge_split.merge_plates = orig_merge

    result = {
        "protocol": "RFC0023-g2-slab-eval-v1",
        "arm": args.arm,
        "seed": int(args.seed),
        "setting": args.setting,
        "years_myr": float(steps * args.step_myr),
        "step_myr": float(args.step_myr),
        "timings": {"generate_s": gen_s, "step_sim_s": step_sim_s, "scorer_s": scorer_s},
        "max_slab_ledger_relative_residual": max_slab_residual,
        "max_hm_crosscheck_relative_residual": max_hm_residual,
        "seeded_scale": seeded_scale,
        "samples": samples,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=1) + "\n")
    return result


# --- Aggregation, attribution deltas, G2 gate evaluation & falsification ----------------------------------------------


def aggregate_arm_runs(runs: list[dict]) -> dict:
    """Compute cohort medians at each sample time plus per-world persistence and ledger checks."""
    if not runs:
        return {}
    sample_keys = sorted({k for r in runs for k in r["samples"]}, key=float)
    medians: dict[str, dict] = {}
    for sk in sample_keys:
        rows = [r["samples"][sk] for r in runs if sk in r["samples"]]
        med: dict[str, float | int | None] = {"n_worlds": len(rows)}
        for k, v in rows[0].items():
            if k != "myr" and isinstance(v, (int, float)) and not isinstance(v, bool):
                vals = [float(row[k]) for row in rows if k in row and np.isfinite(row[k])]
                med[k] = float(np.median(vals)) if vals else None
        if "initial_slab_pulling_share" in rows[0]:
            shares = [float(row["initial_slab_pulling_share"]) for row in rows if np.isfinite(row.get("initial_slab_pulling_share", float("nan")))]
            med["worlds_initial_slab_pulling_ge_50pct"] = int(sum(s >= 0.50 for s in shares))
        medians[sk] = med
    max_slab_res = max((float(r.get("max_slab_ledger_relative_residual", 0.0)) for r in runs), default=0.0)
    hm_vals = [float(r["max_hm_crosscheck_relative_residual"]) for r in runs if "max_hm_crosscheck_relative_residual" in r]
    max_hm_res = max(hm_vals) if hm_vals else None
    return {
        "n_seeds": len(runs),
        "seeds": [int(r["seed"]) for r in runs],
        "max_slab_ledger_relative_residual": max_slab_res,
        "max_hm_crosscheck_relative_residual": max_hm_res,
        "median_over_seeds": medians,
    }


def compute_attribution_deltas(arm_runs: dict[str, list[dict]]) -> dict[str, dict]:
    """Compute step-by-step attribution deltas across the G2 ladder (`A1m - A1p`, ..., `A4 - A0`), restricted to the
    shared seed intersection of each pair."""
    metrics = ("s2_area_share_plates_pulled_under_10pct", "s1_pulling_share_once", "two_sided_share",
               "trench_age_all_median_myr", "trench_age_fresh_median_myr", "mean_crust_speed_cm_per_yr")
    deltas: dict[str, dict] = {}
    for hi, lo in LADDER_DELTAS:
        if hi not in arm_runs or lo not in arm_runs:
            continue
        by_hi = {int(r["seed"]): r for r in arm_runs[hi]}
        by_lo = {int(r["seed"]): r for r in arm_runs[lo]}
        common = sorted(set(by_hi) & set(by_lo))
        if not common:
            continue
        mh_all = aggregate_arm_runs([by_hi[s] for s in common])["median_over_seeds"]
        ml_all = aggregate_arm_runs([by_lo[s] for s in common])["median_over_seeds"]
        entry: dict = {"n": len(common), "seeds": common}
        for t in ("50", *JUDGED_MYR):
            mh, ml = mh_all.get(t), ml_all.get(t)
            if mh and ml:
                entry[t] = {
                    m: float(mh[m]) - float(ml[m])
                    for m in metrics
                    if mh.get(m) is not None and ml.get(m) is not None
                }
        deltas[f"{hi}-{lo}"] = entry
    return deltas


def check_step_consistency(runs_1myr: list[dict], runs_2myr: list[dict]) -> dict:
    """Check 5-seed 2 Myr vs 1 Myr step consistency within 15% on S2, S1, and trench age."""
    s1 = aggregate_arm_runs(runs_1myr)
    s2 = aggregate_arm_runs(runs_2myr)
    metrics = ("s2_area_share_plates_pulled_under_10pct", "s1_pulling_share_once", "trench_age_all_median_myr")
    per_t: dict[str, dict] = {}
    all_ok = bool(runs_1myr) and bool(runs_2myr)
    for t in JUDGED_MYR:
        m1 = s1.get("median_over_seeds", {}).get(t, {})
        m2 = s2.get("median_over_seeds", {}).get(t, {})
        row: dict = {}
        for m in metrics:
            v1, v2 = m1.get(m), m2.get(m)
            if v1 is None or v2 is None or float(v1) == 0.0:
                row[m] = {"passed": False, "rel_diff": None}
                all_ok = False
            else:
                rel = abs(float(v2) - float(v1)) / abs(float(v1))
                ok = rel <= 0.15
                row[m] = {"v_1myr": float(v1), "v_2myr": float(v2), "rel_diff": rel, "passed": ok}
                all_ok = all_ok and ok
        per_t[t] = row
    return {"passed": all_ok, "by_myr": per_t}


def _metric(meds: dict, t: str, key: str) -> float | None:
    row = meds.get(t)
    if not isinstance(row, dict):
        return None
    val = row.get(key)
    if val is None or isinstance(val, bool) or not np.isfinite(val):
        return None
    return float(val)


def _check_arm_vs_a0(
    a0: dict,
    arm: dict,
    *,
    has_initial_slabs: bool,
    require_20_seeds: bool,
    step_check: dict | None,
) -> tuple[dict[str, bool], list[str]]:
    m0, ma = a0.get("median_over_seeds", {}), arm.get("median_over_seeds", {})
    checks: dict[str, bool] = {}
    missing: list[str] = []

    def record(name: str, val: bool | None) -> None:
        if val is None:
            checks[name] = False
            missing.append(name)
        else:
            checks[name] = bool(val)

    for t in JUDGED_MYR:
        s2_0, s2_a = _metric(m0, t, "s2_area_share_plates_pulled_under_10pct"), _metric(ma, t, "s2_area_share_plates_pulled_under_10pct")
        s1_a = _metric(ma, t, "s1_pulling_share_once")
        two_a = _metric(ma, t, "two_sided_share")
        age0, age_a = _metric(m0, t, "trench_age_all_median_myr"), _metric(ma, t, "trench_age_all_median_myr")
        sp0, sp_a = _metric(m0, t, "mean_crust_speed_cm_per_yr"), _metric(ma, t, "mean_crust_speed_cm_per_yr")
        pl0, pl_a = _metric(m0, t, "plates"), _metric(ma, t, "plates")
        unf_a = _metric(ma, t, "unfronted_routed_volume_share_cum")

        record(f"s2_gain_{t}", None if (s2_0 is None or s2_a is None) else s2_a >= s2_0 + 0.15)
        record(f"s2_floor_{t}", None if s2_a is None else s2_a >= 0.35)
        record(f"s1_band_{t}", None if s1_a is None else 0.10 <= s1_a <= 0.30)
        record(f"two_sided_{t}", None if two_a is None else two_a <= 0.20)
        record(f"trench_age_ge_a0_{t}", None if (age0 is None or age_a is None) else age_a >= age0)
        if t in ("150", "200"):
            fresh_age = _metric(ma, t, "trench_age_fresh_median_myr")
            record(f"fresh_age_ge_30_{t}", None if fresh_age is None else fresh_age >= 30.0)
        record(f"speed_within_25pct_{t}", None if (sp0 is None or sp_a is None) else 0.75 * sp0 <= sp_a <= 1.25 * sp0)
        record(f"plates_range_{t}", None if (pl0 is None or pl_a is None) else (0.67 * pl0 <= pl_a <= 1.5 * pl0) and (pl_a <= 80.0))
        record(f"unfronted_le_5pct_{t}", None if unf_a is None else unf_a <= 0.05)

    fresh_200 = _metric(ma, "200", "fresh_trench_share")
    record("fresh_trench_share_200", None if fresh_200 is None else fresh_200 >= 0.30)
    if has_initial_slabs:
        n_arm = max(int(arm.get("n_seeds", 0)), 1)
        need = int(np.ceil(0.75 * n_arm))
        cnt = (ma.get("100") or {}).get("worlds_initial_slab_pulling_ge_50pct")
        record("initial_slabs_persist_100", None if cnt is None else int(cnt) >= need)

    slab_res = arm.get("max_slab_ledger_relative_residual")
    record("slab_ledger_closure", None if slab_res is None else float(slab_res) <= 1e-9)
    hm_res = arm.get("max_hm_crosscheck_relative_residual")
    record("hm_ledger_closure", None if hm_res is None else float(hm_res) <= 1e-9)

    if require_20_seeds:
        s0, sa = set(a0.get("seeds", [])), set(arm.get("seeds", []))
        checks["cohort_20_seeds"] = len(sa) >= 20
        checks["cohort_seeds_match_a0"] = bool(sa) and sa == s0
        if step_check is None:
            checks["step_check_2myr"] = False
            missing.append("step_check_2myr")
        else:
            checks["step_check_2myr"] = bool(step_check.get("passed"))
    return checks, missing


def evaluate_g2_gate(
    arm_summaries: dict[str, dict],
    deltas: dict[str, dict],
    step_check: dict | None = None,
    has_initial_slabs: bool = True,
) -> dict:
    """Evaluate all RFC 0023 G2 gate criteria (`A4` vs `A0`), outcomes, and falsification triggers (fail-closed)."""
    a0, a4 = arm_summaries.get("A0"), arm_summaries.get("A4")
    if not a0 or not a4:
        return {"passed": False, "reason": "missing A0 or A4 summary", "missing": ["A0_or_A4"]}

    checks, missing = _check_arm_vs_a0(
        a0, a4, has_initial_slabs=has_initial_slabs, require_20_seeds=True, step_check=step_check,
    )
    s2_key = "s2_area_share_plates_pulled_under_10pct"
    d_a4_a0 = [deltas["A4-A0"][t][s2_key] for t in JUDGED_MYR if "A4-A0" in deltas and t in deltas["A4-A0"] and s2_key in deltas["A4-A0"][t]]
    d_mem = [deltas["A1m-A1p"][t][s2_key] for t in JUDGED_MYR if "A1m-A1p" in deltas and t in deltas["A1m-A1p"] and s2_key in deltas["A1m-A1p"][t]]
    d_ramp = [deltas["A2-A1"][t][s2_key] for t in JUDGED_MYR if "A2-A1" in deltas and t in deltas["A2-A1"] and s2_key in deltas["A2-A1"][t]]
    m4 = a4.get("median_over_seeds", {})
    fresh_200 = _metric(m4, "200", "fresh_trench_share")
    init_100 = (m4.get("100") or {}).get("worlds_initial_slab_pulling_ge_50pct")
    falsification = {
        "memory_does_not_concentrate": bool(len(d_a4_a0) == 3 and max(d_a4_a0) < 0.10),
        "memory_adds_nothing_beyond_one_sided": bool(d_mem and d_ramp and max(d_mem) < 0.05 and max(d_ramp) < 0.05),
        "concentration_only_imposed": bool(fresh_200 is not None and fresh_200 < 0.15 and d_ramp and max(d_ramp) < 0.05),
        "initial_slabs_dont_survive": bool(has_initial_slabs and init_100 is not None and int(init_100) < (a4.get("n_seeds", 0) / 2.0)),
    }
    a1 = arm_summaries.get("A1")
    a1_ok = False
    if a1:
        a1_checks, _ = _check_arm_vs_a0(a0, a1, has_initial_slabs=False, require_20_seeds=False, step_check=None)
        a1_ok = all(a1_checks.values())
    outcomes = {
        "s2_inconclusive_band": bool(len(d_a4_a0) == 3 and 0.10 <= min(d_a4_a0) < 0.15),
        "a1_alone_meets_criteria": a1_ok,
    }
    return {
        "passed": all(checks.values()),
        "missing": missing,
        "checks": checks,
        "outcomes": outcomes,
        "falsification": falsification,
    }


def _seed_subprocess_cmd(args: argparse.Namespace, arm: str, seed: int, target: Path) -> list[str]:
    flags = {
        "--arm": arm, "--settings": str(args.settings), "--setting": args.setting, "--seed": str(seed),
        "--years": str(args.years), "--step-myr": str(args.step_myr), "--node-density": str(args.node_density),
        "--chunk-km": str(args.chunk_km), "--out": str(target),
    }
    cmd = [sys.executable, str(Path(__file__).resolve()), "run"]
    for flag, val in flags.items():
        cmd.extend((flag, val))
    cmd.extend(["--at", *(str(t) for t in args.at)])
    if args.pb2002_steps is not None:
        cmd.extend(["--pb2002-steps", str(args.pb2002_steps)])
    if args.f_seed is not None:
        cmd.extend(["--f-seed", str(args.f_seed)])
    if args.world_knobs:
        cmd.extend(["--world-knobs", json.dumps(args.world_knobs)])
    if getattr(args, "heldout", False):
        cmd.append("--heldout")
    return cmd


def cmd_queue(args: argparse.Namespace) -> None:
    seeds = args.seeds or [int(s) for s in json.loads(args.seeds_file.read_text())[args.seed_key]]
    if args.n_seeds is not None:
        seeds = seeds[: args.n_seeds]
    for arm in args.arms:
        arm_dir = args.out / arm
        arm_dir.mkdir(parents=True, exist_ok=True)
        for idx, seed in enumerate(seeds, start=1):
            target = arm_dir / f"{seed}.json"
            if args.resume and target.exists():
                print(f"[{arm} {idx}/{len(seeds)}] seed {seed}: exists, skipping", flush=True)
                continue
            rc = subprocess.run(_seed_subprocess_cmd(args, arm, seed, target)).returncode
            if rc != 0:
                sys.exit(f"{arm} seed {seed} failed with exit code {rc}")


def cmd_evaluate(args: argparse.Namespace) -> None:
    arm_runs: dict[str, list[dict]] = {}
    arm_summaries: dict[str, dict] = {}
    for arm in ARMS:
        arm_dir = args.runs / arm
        if not arm_dir.is_dir():
            continue
        runs = [json.loads(p.read_text()) for p in sorted(arm_dir.glob("*.json")) if p.stem.isdigit()]
        if runs:
            arm_runs[arm] = runs
            arm_summaries[arm] = aggregate_arm_runs(runs)
    if "A0" not in arm_summaries and args.a0_baseline is not None:
        g0 = json.loads(args.a0_baseline.read_text())
        if "runs" in g0 and g0["runs"]:
            arm_runs["A0"] = g0["runs"]
        a0_sum = next(iter(g0["summary"].values()))
        # G0 baseline predates hm cross-check tracking; treat as 0.0 for A0 control comparison.
        a0_sum.setdefault("max_hm_crosscheck_relative_residual", 0.0)
        arm_summaries["A0"] = a0_sum
    step_check = None
    if args.step2_runs is not None and "A4" in arm_runs:
        r2 = [json.loads(p.read_text()) for p in sorted(args.step2_runs.glob("*.json")) if p.stem.isdigit()]
        seeds2 = {int(r["seed"]) for r in r2}
        r1 = [r for r in arm_runs["A4"] if int(r["seed"]) in seeds2]
        if r1 and r2:
            step_check = check_step_consistency(r1, r2)
    deltas = compute_attribution_deltas(arm_runs)
    gate = evaluate_g2_gate(arm_summaries, deltas, step_check=step_check, has_initial_slabs=not args.no_initial_slabs)
    result = {
        "protocol": "RFC0023-g2-evaluation-v1",
        "arms": arm_summaries,
        "attribution_deltas": deltas,
        "step_check_2myr": step_check,
        "gate": gate,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps({"gate": gate, "attribution_deltas": deltas}, indent=1))


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, fn in (("run", run_g2_seed), ("queue", cmd_queue)):
        p = sub.add_parser(name)
        if name == "run":
            p.add_argument("--arm", choices=ARMS, required=True)
            p.add_argument("--seed", type=int, required=True)
        else:
            p.add_argument("--arms", nargs="+", choices=ARMS, default=list(ARMS))
            p.add_argument("--seeds-file", type=Path, default=REPO / "analysis/issue958/development-seeds.json")
            p.add_argument("--seed-key", default="seeds")
            p.add_argument("--seeds", type=int, nargs="*")
            p.add_argument("--n-seeds", type=int)
            p.add_argument("--resume", action="store_true")
        p.add_argument("--settings", type=Path, required=True)
        p.add_argument("--setting", required=True)
        for flag, kw in (
            ("--years", {"type": float, "default": 200.0}),
            ("--step-myr", {"type": float, "default": 1.0}),
            ("--node-density", {"type": float, "default": 1.0}),
            ("--chunk-km", {"type": float, "default": 1250.0}),
            ("--at", {"type": float, "nargs": "+", "default": [0.0, 50.0, 100.0, 150.0, 200.0]}),
            ("--pb2002-steps", {"type": Path}),
            ("--f-seed", {"type": float}),
            ("--world-knobs", {"type": json.loads, "default": {}}),
            ("--heldout", {"action": "store_true"}),
            ("--out", {"type": Path, "required": True}),
        ):
            p.add_argument(flag, **kw)
        p.set_defaults(fn=fn)

    e = sub.add_parser("evaluate")
    e.add_argument("--runs", type=Path, required=True)
    e.add_argument("--a0-baseline", type=Path)
    e.add_argument("--step2-runs", type=Path)
    e.add_argument("--no-initial-slabs", action="store_true")
    e.add_argument("--out", type=Path, required=True)
    e.set_defaults(fn=cmd_evaluate)
    return ap


def main() -> None:
    args = build_arg_parser().parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
