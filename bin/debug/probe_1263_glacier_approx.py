#!/usr/bin/env python3
"""#1263: benchmark and compare approximate glacier-march presets against `d2` and `trend-1k`.

Runs one arm (preset + optional `MarchCost` field overrides) in a fresh process from a shared
opening save, recording:
- Whole-step wall time, glacier-march wall time, sea-level re-solve wall time, and peak RSS.
- Per-step march diagnostics (`substeps`, `marched_years`, `held_years`, `settled`,
  `worst_substep_move`, `sea_level_resolves`, `max_substep_years`, `bed_budget_jumps`).
- Ice & land ledger closure, sea level, closing volume/area, and frozen precipitation totals.
- Full per-node downstream fields saved to `<out>.npz` (`depth`, `sliding`, `abrasion`,
  `ice_release`, `bare_snowmelt`) for like-for-like comparison against `d2`, `trend-1k`,
  and `d2-125` from identical opening states.
- Optional `MANTLE_BLOOM_ICE_PROFILE=1` stage breakdown (`--profile-stages`), parsed from
  stderr into per-call medians/means for setup, components, signed distance, domain build,
  solve+scatter, finalization, body count, domain nodes, and shape builds.

Usage:
    # 1. Generate shared start saves (exact bytes):
    PYTHONPATH=backend backend/.venv/bin/python bin/debug/probe_1263_glacier_approx.py \\
        --generate '{"seed": 5, "node_density": 0.25}' --write-save <scratch>/gen5.mbworld

    # 2. Run one arm:
    PYTHONPATH=backend backend/.venv/bin/python bin/debug/probe_1263_glacier_approx.py \\
        <save> --preset trend-1k --steps 1 --myr 0.25 --out <scratch>/gen5-trend-1k.json

    # 3. Summarize a directory of arms against `d2` and `trend-1k`:
    PYTHONPATH=backend backend/.venv/bin/python bin/debug/probe_1263_glacier_approx.py \\
        --summarize <scratch> --worlds gen5-250k gen30-250k --arms d2 trend-1k ...
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import os
import re
import resource
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from app import persistence  # noqa: E402
from app import world as world_mod  # noqa: E402
from app.hydroclimate import hydrology, ice_sheet  # noqa: E402

_STAGE_RE = re.compile(
    r"MANTLE_BLOOM_ICE_PROFILE\s+setup_us=(\d+)\s+comp_us=(\d+)\s+dist_us=(\d+)\s+"
    r"dom_us=(\d+)\s+solve_scatter_us=(\d+)\s+nbodies=(\d+)\s+dom_nodes=(\d+)"
    r"(?:\s+builds=(\d+)\s+flotation_passes=(\d+)\s+pred_hits=(\d+)\s+secant_hits=(\d+)\s+fallbacks=(\d+))?"
)
_FINAL_RE = re.compile(r"MANTLE_BLOOM_ICE_PROFILE\s+final_us=(\d+)")


def _parse_override(text: str) -> tuple[str, object]:
    key, _, raw = text.partition("=")
    fields = {f.name: f for f in dataclasses.fields(ice_sheet.MarchCost)}
    if key not in fields:
        raise SystemExit(f"unknown MarchCost field {key!r}; known: {sorted(fields)}")
    value = json.loads(raw) if raw not in ("hold", "endpoint") else raw
    return key, value


def _load_world_compat(raw: bytes):
    """Load a save, backfilling `planet_radius_km` on legacy Fault/FaultSystem if absent."""
    try:
        return persistence.load_world_bytes(raw)
    except TypeError as exc:
        if "planet_radius_km" not in str(exc):
            raise
        from app import faults

        def _wrap_init(orig):
            def _wrapped(self, *args, **kwargs):
                kwargs.setdefault("planet_radius_km", 6371.0)
                return orig(self, *args, **kwargs)
            return _wrapped

        orig_f, orig_fs = faults.Fault.__init__, faults.FaultSystem.__init__
        faults.Fault.__init__ = _wrap_init(orig_f)
        faults.FaultSystem.__init__ = _wrap_init(orig_fs)
        try:
            return persistence.load_world_bytes(raw)
        finally:
            faults.Fault.__init__ = orig_f
            faults.FaultSystem.__init__ = orig_fs


def _generate(spec: str, out: Path, warmup_myr: float | None = None) -> None:
    options = json.loads(spec)
    seed = options.pop("seed")
    world = world_mod.generate_world(seed, **options)
    if warmup_myr is not None and warmup_myr > 0.0:
        ice_sheet.MARCH_COST = ice_sheet.march_cost("trend-1k")
        world_mod.step_world(world, warmup_myr * 1e6)
    out.parent.mkdir(parents=True, exist_ok=True)
    data = persistence.save_exact_bytes(world)
    out.write_bytes(data)
    n_nodes = sum(p.node_count() for p in world.plates)
    print(f"wrote {out} nodes={n_nodes} sha256={hashlib.sha256(data).hexdigest()}")


def _install_timers():
    """Wrap `_march_glacier` and `_march_sea_level` to collect march & sea-level wall time."""
    clock = {"march_s": 0.0, "sea_level_s": 0.0, "areas": None}
    real_march = hydrology._march_glacier
    real_sea = hydrology._march_sea_level

    def timed_march(*args, **kwargs):
        clock["areas"] = kwargs["areas_m2"] if "areas_m2" in kwargs else args[3]
        t0 = time.perf_counter()
        try:
            return real_march(*args, **kwargs)
        finally:
            clock["march_s"] += time.perf_counter() - t0

    def timed_sea(*args, **kwargs):
        t0 = time.perf_counter()
        try:
            return real_sea(*args, **kwargs)
        finally:
            clock["sea_level_s"] += time.perf_counter() - t0

    hydrology._march_glacier = timed_march
    hydrology._march_sea_level = timed_sea
    return clock


def _step_record(i: int, world, wall_s: float, clock: dict) -> tuple[dict, dict[str, np.ndarray]]:
    hydro = world.hydrology_cache
    land = hydro.land_water_ledger
    ice_step = hydro.ice
    ice = ice_step.ledger
    areas = np.asarray(clock["areas"], dtype=float)
    depth = np.asarray(hydro.glacier_depth, dtype=float)
    sliding = np.asarray(ice_step.sliding_speed_m_per_yr, dtype=float)
    abrasion = np.asarray(getattr(ice_step, "abrasion_depth_m", np.zeros_like(depth)), dtype=float)
    ice_rel = np.asarray(getattr(ice_step, "ice_release_depth_m", np.zeros_like(depth)), dtype=float)
    bare_sm = np.asarray(getattr(ice_step, "bare_snowmelt_depth_m", np.zeros_like(depth)), dtype=float)
    fp = ice_step.frozen_precipitation

    external = land.rain_m3 + land.meltwater_m3
    march = dict(ice_sheet.MARCH_LOG[-1]) if ice_sheet.MARCH_LOG else {}
    march.pop("volume_path_km3", None)
    loss = ice.surface_melt_m3 + ice.basal_melt_m3 + ice.calved_m3 + ice.overflow_m3 + ice.capped_m3

    rec = {
        "step": i,
        "wall_s": round(wall_s, 3),
        "march_s": round(clock["march_s"], 3),
        "sea_level_s": round(clock["sea_level_s"], 3),
        "march": march,
        "ice_opening_km3": ice.opening_m3 / 1e9,
        "ice_closing_km3": ice.closing_m3 / 1e9,
        "ice_area_km2": float(np.sum(areas[depth > 0.0])) / 1e6 if len(areas) == len(depth) else None,
        "ice_accumulation_km3": ice.accumulation_m3 / 1e9,
        "ice_loss_km3": loss / 1e9,
        "ice_residual_km3": ice.residual_m3 / 1e9,
        "ice_closure": abs(ice.residual_m3) / max(ice.accumulation_m3, 1.0),
        "land_closure": abs(land.residual_m3) / max(external, 1.0),
        "sea_level_m": float(world.sea_level_m),
        "abrasion_m3": float(np.dot(abrasion, areas)),
        "ice_release_m3": float(np.dot(ice_rel, areas)),
        "bare_snowmelt_m3": float(np.dot(bare_sm, areas)),
        "frozen_land_m3": float(fp.land_m3),
        "frozen_retained_m3": float(fp.retained_m3),
        "frozen_bare_melted_m3": float(fp.bare_melted_m3),
    }
    arrays = {
        f"step{i}_depth": depth,
        f"step{i}_sliding": sliding,
        f"step{i}_abrasion": abrasion,
        f"step{i}_ice_release": ice_rel,
        f"step{i}_bare_snowmelt": bare_sm,
        f"step{i}_areas": areas,
    }
    return rec, arrays


def _parse_profile_stderr(text: str) -> dict:
    keys = ["setup_us", "comp_us", "dist_us", "dom_us", "solve_scatter_us", "nbodies", "dom_nodes"]
    ext_keys = ["builds", "flotation_passes", "pred_hits", "secant_hits", "fallbacks"]
    rows: dict[str, list[int]] = {k: [] for k in keys + ext_keys + ["final_us"]}
    for line in text.splitlines():
        m = _STAGE_RE.search(line)
        if m:
            for idx, k in enumerate(keys, start=1):
                rows[k].append(int(m.group(idx)))
            if m.group(8) is not None:
                for idx, k in enumerate(ext_keys, start=8):
                    rows[k].append(int(m.group(idx)))
            continue
        mf = _FINAL_RE.search(line)
        if mf:
            rows["final_us"].append(int(mf.group(1)))
    calls = len(rows["setup_us"])
    if calls == 0:
        return {"calls": 0}
    summary: dict[str, object] = {"calls": calls}
    for k in ("setup_us", "comp_us", "dist_us", "dom_us", "solve_scatter_us", "final_us"):
        vals = rows[k]
        if vals:
            summary[f"{k[:-3]}_ms_mean"] = round(sum(vals) / len(vals) / 1e3, 3)
            summary[f"{k[:-3]}_s_sum"] = round(sum(vals) / 1e6, 3)
    summary["nbodies_mean"] = round(sum(rows["nbodies"]) / calls, 2)
    summary["dom_nodes_mean"] = round(sum(rows["dom_nodes"]) / calls, 1)
    if rows["builds"]:
        total_bodies = max(sum(rows["nbodies"]), 1)
        summary["builds_total"] = sum(rows["builds"])
        summary["builds_per_body"] = round(sum(rows["builds"]) / total_bodies, 2)
        summary["flotation_passes_total"] = sum(rows["flotation_passes"])
        summary["pred_hits_total"] = sum(rows["pred_hits"])
        summary["secant_hits_total"] = sum(rows["secant_hits"])
        summary["fallbacks_total"] = sum(rows["fallbacks"])
    return summary


def _run_profile_wrapper(argv: list[str], out_path: Path) -> None:
    cmd = [sys.executable, str(Path(__file__).resolve())] + [a for a in argv if a != "--profile-stages"]
    env = dict(os.environ)
    env["MANTLE_BLOOM_ICE_PROFILE"] = "1"
    proc = subprocess.run(cmd, env=env, stderr=subprocess.PIPE, text=True, check=True)
    profile = _parse_profile_stderr(proc.stderr)
    data = json.loads(out_path.read_text())
    data["ice_profile"] = profile
    out_path.write_text(json.dumps(data, indent=1) + "\n")
    print(f"profile summary: {json.dumps(profile)}")


def _rel_l1(a: np.ndarray, b: np.ndarray, areas: np.ndarray) -> float:
    num = float(np.dot(np.abs(a - b), areas))
    den = float(np.dot(np.abs(b), areas))
    if den < 1e-12:
        return 0.0 if num < 1e-12 else float("inf")
    return num / den


def _rel_diff(a: float, b: float) -> float:
    return (a - b) / max(abs(b), 1e-12)


def _compare_pair(arm_data: dict, arm_npz, ref_data: dict, ref_npz) -> dict:
    s0, r0 = arm_data["per_step"][0], ref_data["per_step"][0]
    areas = ref_npz["step0_areas"]
    d_arm, d_ref = arm_npz["step0_depth"], ref_npz["step0_depth"]
    ext_arm, ext_ref = d_arm > 0.0, d_ref > 0.0
    union_area = float(np.sum(areas[ext_arm | ext_ref]))
    xor_area = float(np.sum(areas[ext_arm ^ ext_ref]))
    march_arm = sum(s["march_s"] for s in arm_data["per_step"])
    march_ref = sum(s["march_s"] for s in ref_data["per_step"])
    wall_arm = sum(s["wall_s"] for s in arm_data["per_step"])
    wall_ref = sum(s["wall_s"] for s in ref_data["per_step"])
    return {
        "march_ratio": round(march_arm / max(march_ref, 1e-9), 3),
        "wall_ratio": round(wall_arm / max(wall_ref, 1e-9), 3),
        "ice_rel": _rel_diff(s0["ice_closing_km3"], r0["ice_closing_km3"]),
        "depth_l1": _rel_l1(d_arm, d_ref, areas),
        "extent_symdiff": xor_area / max(union_area, 1.0),
        "sea_m": s0["sea_level_m"] - r0["sea_level_m"],
        "sliding_l1": _rel_l1(arm_npz["step0_sliding"], ref_npz["step0_sliding"], areas),
        "abrasion_rel": _rel_diff(s0["abrasion_m3"], r0["abrasion_m3"]),
        "abrasion_l1": _rel_l1(arm_npz["step0_abrasion"], ref_npz["step0_abrasion"], areas),
        "melt_rel": _rel_diff(
            s0["ice_release_m3"] + s0["bare_snowmelt_m3"],
            r0["ice_release_m3"] + r0["bare_snowmelt_m3"],
        ),
        "frozen_ret_rel": _rel_diff(s0["frozen_retained_m3"], r0["frozen_retained_m3"]),
    }


def _summarize(directory: Path, worlds: list[str], arms: list[str], out_json: Path | None) -> None:
    rows = []
    for w in worlds:
        refs = {}
        for rname in ("trend-1k", "d2", "d2-125"):
            p = directory / f"{w}-{rname}.json"
            if p.exists():
                refs[rname] = (json.loads(p.read_text()), np.load(p.with_suffix(".npz")))
        if not refs:
            continue
        for arm in arms:
            p = directory / f"{w}-{arm}.json"
            if not p.exists():
                continue
            data = json.loads(p.read_text())
            npz = np.load(p.with_suffix(".npz"))
            marches = [s["march"] or {} for s in data["per_step"]]
            row = {
                "world": w,
                "arm": arm,
                "march_s": round(sum(s["march_s"] for s in data["per_step"]), 2),
                "wall_s": round(sum(s["wall_s"] for s in data["per_step"]), 2),
                "sea_level_s": round(sum(s["sea_level_s"] for s in data["per_step"]), 2),
                "substeps": [m.get("substeps") for m in marches],
                "held_years": [round(float(m.get("held_years") or 0.0), 0) for m in marches],
                "settled": [bool(m.get("settled")) for m in marches],
                "worst_move": max(float(m.get("worst_substep_move") or 0.0) for m in marches),
                "ice_closure_max": max(s["ice_closure"] for s in data["per_step"]),
                "land_closure_max": max(s["land_closure"] for s in data["per_step"]),
                "peak_rss_gb": data["peak_rss_gb"],
            }
            for rname, (rd, rn) in refs.items():
                row[f"vs_{rname}"] = _compare_pair(data, npz, rd, rn)
            rows.append(row)

    print("| World | Arm | March s | vs trend-1k | Ice vs trend | L1 vs trend | Ice vs d2 | L1 vs d2 | Abrasion vs trend | Melt vs trend | Worst move | Ice clos | Substeps |")
    print("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|")
    for r in rows:
        vt = r.get("vs_trend-1k", {})
        vd = r.get("vs_d2", {})
        fmt_p = lambda v: f"{100 * v:+.2f}%" if isinstance(v, (int, float)) else "—"
        fmt_u = lambda v: f"{100 * v:.2f}%" if isinstance(v, (int, float)) else "—"
        mr = f"{vt['march_ratio']:.2f}x" if "march_ratio" in vt else "—"
        print(
            f"| {r['world']} | {r['arm']} | {r['march_s']:.2f} | {mr} "
            f"| {fmt_p(vt.get('ice_rel'))} | {fmt_u(vt.get('depth_l1'))} "
            f"| {fmt_p(vd.get('ice_rel'))} | {fmt_u(vd.get('depth_l1'))} "
            f"| {fmt_p(vt.get('abrasion_rel'))} | {fmt_p(vt.get('melt_rel'))} "
            f"| {100 * r['worst_move']:.1f}% | {r['ice_closure_max']:.1e} "
            f"| {'/'.join(str(s) for s in r['substeps'])} |"
        )
    if out_json is not None:
        out_json.parent.mkdir(parents=True, exist_ok=True)
        out_json.write_text(json.dumps(rows, indent=1) + "\n")
        print(f"wrote {out_json}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("save", type=Path, nargs="?")
    parser.add_argument("--generate", help="JSON generate_world options incl. seed; writes --write-save")
    parser.add_argument("--warmup-myr", type=float, help="optional trend-1k warmup step before saving")
    parser.add_argument("--write-save", type=Path)
    parser.add_argument("--preset", default="trend-1k", choices=sorted(ice_sheet.MARCH_COST_PRESETS))
    parser.add_argument("--set", action="append", default=[], metavar="FIELD=VALUE")
    parser.add_argument("--steps", type=int, default=1)
    parser.add_argument("--myr", type=float, default=0.25)
    parser.add_argument("--substep-years", type=float)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--profile-stages", action="store_true", help="re-exec with MANTLE_BLOOM_ICE_PROFILE=1")
    parser.add_argument("--summarize", type=Path, help="summarize directory of run JSONs")
    parser.add_argument("--worlds", nargs="+", default=[])
    parser.add_argument("--arms", nargs="+", default=[])
    parser.add_argument("--json", type=Path)
    ns = parser.parse_args()

    if ns.summarize is not None:
        _summarize(ns.summarize, ns.worlds, ns.arms, ns.json)
        return
    if ns.generate:
        if ns.write_save is None:
            raise SystemExit("--generate needs --write-save")
        _generate(ns.generate, ns.write_save, ns.warmup_myr)
        return
    if ns.save is None or ns.out is None:
        raise SystemExit("a save and --out are required")
    if ns.profile_stages:
        _run_profile_wrapper(sys.argv[1:], ns.out)
        return

    cost = dataclasses.replace(ice_sheet.march_cost(ns.preset), **dict(_parse_override(t) for t in ns.set))
    ice_sheet.MARCH_COST = cost
    if ns.substep_years is not None:
        ice_sheet.MARCH_SUBSTEP_YEARS = ns.substep_years
    raw = ns.save.read_bytes()
    world = _load_world_compat(raw)
    ice_sheet.MARCH_LOG.clear()
    clock = _install_timers()

    steps, arrays = [], {}
    for i in range(ns.steps):
        clock["march_s"] = 0.0
        clock["sea_level_s"] = 0.0
        t0 = time.perf_counter()
        world_mod.step_world(world, ns.myr * 1e6)
        wall_s = time.perf_counter() - t0
        rec, step_arrs = _step_record(i, world, wall_s, clock)
        steps.append(rec)
        arrays.update(step_arrs)
        m = rec["march"]
        print(
            f"[{ns.preset}] step {i}: wall={wall_s:.2f}s march={rec['march_s']:.2f}s "
            f"sea={rec['sea_level_s']:.2f}s substeps={m.get('substeps')} held={m.get('held_years', 0):.0f} "
            f"settled={m.get('settled')} ice={rec['ice_closing_km3']:.1f}km3 clos={rec['ice_closure']:.1e}",
            flush=True,
        )

    ns.out.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(ns.out.with_suffix(".npz"), **arrays)
    peak_gb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e9
    ns.out.write_text(json.dumps({
        "save": ns.save.name,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "preset": ns.preset,
        "substep_years": ice_sheet.MARCH_SUBSTEP_YEARS,
        "cost": dataclasses.asdict(cost),
        "steps": ns.steps,
        "myr_per_step": ns.myr,
        "peak_rss_gb": round(peak_gb, 2),
        "per_step": steps,
    }, indent=1) + "\n")
    print(f"wrote {ns.out} peak_rss_gb={peak_gb:.2f}")


if __name__ == "__main__":
    main()
