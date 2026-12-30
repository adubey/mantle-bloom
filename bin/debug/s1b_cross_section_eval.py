"""Gate S1b evaluation script for RFC 0023 Stage 1b zoomable slab cross-section (#1272).

Runs on development seed 591453549 only (f_seed=0.20, 50 x 1 Myr plates-only steps;
never touches held-out seeds or seed 1208867245).

Usage:
  PYTHONPATH=backend backend/.venv/bin/python bin/debug/s1b_cross_section_eval.py \
    --baseline-dir /path/to/issue-1272-baseline \
    --out-json analysis/issue1272/s1b-evaluation.json \
    --captures-dir ~/mantle-bloom-captures/issue-1272
"""

from __future__ import annotations

import argparse
import base64
import copy
import hashlib
import io
import json
import math
import os
import resource
import statistics
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image

from app import cross_section, persistence, slabs, world as world_mod

DEV_SEED = 591453549
PLANE_ANGLES = (0.0, 30.0, 60.0, 90.0, -30.0, -60.0)
WIDTH = 1100
HEIGHT = 611
LATENCY_DEPTHS = (350.0, 700.0, 1400.0, 2890.0)
MIN_DIFF_PIXELS = 20
MAX_LATENCY_RATIO = 1.5


def _decode_rgb(b64: str) -> np.ndarray:
    return np.asarray(Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGB"))


def _peak_rss_mb() -> float:
    usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # macOS reports bytes; Linux reports kilobytes.
    return float(usage) / (1024.0 * 1024.0) if sys.platform == "darwin" else float(usage) / 1024.0


def _evolve_dev_world(seed: int, density: float, f_seed: float, steps: int):
    w = world_mod.generate_world(
        seed=seed,
        node_density=density,
        climate_density=0.5,
        fluid_density=0.5,
        slab_f_seed=f_seed,
    )
    w.simulate_climate_biomes = False
    for _ in range(steps):
        world_mod.step_world(w, 1_000_000.0)
    return w


def _data_precheck(w) -> dict:
    attached = [f for f in (getattr(w, "contact_fronts", ()) or ()) if getattr(f, "attached_side", -1) >= 0]
    ribbons = getattr(w, "slab_ribbons", None) or slabs.SlabRibbon()
    inv = getattr(w, "slab_inventory", None) or slabs.SlabInventory()
    depths_km = np.asarray(inv.depth_m, dtype=float) / 1000.0
    vols = np.asarray(inv.volume_m3, dtype=float)

    def _band(lo: float, hi: float, inclusive_hi: bool = False) -> dict:
        mask = (depths_km >= lo) & (depths_km <= hi if inclusive_hi else depths_km < hi)
        return {
            "count": int(np.count_nonzero(mask)),
            "volume_m3": float(np.sum(vols[mask])) if np.any(mask) else 0.0,
        }

    bands = {
        "0_660_km": _band(0.0, 660.0),
        "660_1700_km": _band(660.0, 1700.0),
        "1700_2890_km": _band(1700.0, 2890.0, inclusive_hi=True),
    }
    return {
        "attached_front_count": len(attached),
        "ribbon_row_count": len(ribbons),
        "ribbon_volume_m3": float(np.sum(ribbons.volume_m3)) if len(ribbons) else 0.0,
        "inventory_parcel_count": len(inv),
        "inventory_volume_m3": float(np.sum(vols)) if len(inv) else 0.0,
        "inventory_max_depth_km": float(np.max(depths_km)) if len(depths_km) else 0.0,
        "inventory_bands": bands,
        "has_deep_1700_plus_data": bands["1700_2890_km"]["count"] > 0,
    }


def _scan_coverage(w) -> tuple[dict, dict]:
    total = len(PLANE_ANGLES) * cross_section.ARC_POSITION_COUNT
    attached_hits = 0
    inv_hits = 0
    best_350 = None
    best_1000 = None
    best_2890 = None

    frame_350 = {}
    frame_1000 = {}
    frame_2890 = {}
    for angle in PLANE_ANGLES:
        for pos in range(cross_section.ARC_POSITION_COUNT):
            f350 = cross_section._build_section_frame(angle, pos, WIDTH, HEIGHT, 350.0, line=1)
            f1000 = cross_section._build_section_frame(angle, pos, WIDTH, HEIGHT, 1000.0, line=1)
            f2890 = cross_section._build_section_frame(angle, pos, WIDTH, HEIGHT, 2890.0, line=1)
            segs_350 = cross_section._ribbon_section_segments(w, f350)
            segs_1000 = cross_section._ribbon_section_segments(w, f1000)
            parcels_1000 = cross_section._project_inventory_parcels(w, f1000)
            parcels_2890 = cross_section._project_inventory_parcels(w, f2890)
            if segs_350:
                attached_hits += 1
            if parcels_2890:
                inv_hits += 1

            # 350 km: prefer |cos theta| >= 0.7 and deep visible extent.
            if segs_350:
                max_cos = max(abs(s.cos_theta) for s in segs_350)
                max_z = max(s.z_bot_km for s in segs_350)
                score = (1 if max_cos >= 0.7 else 0, len(segs_350), max_z, max_cos)
                if best_350 is None or score > best_350[0]:
                    best_350 = (score, angle, pos, max_cos, max_z, len(segs_350))

            # 1,000 km: prefer |cos theta| >= 0.7 + segments/parcels straddling 560..760 km.
            straddle_segs = [s for s in segs_1000 if s.z_bot_km >= 560.0 and s.z_top_km <= 760.0]
            straddle_parcels = [p for p in parcels_1000 if 560.0 <= p.depth_km <= 760.0]
            if straddle_segs or straddle_parcels:
                max_cos = max((abs(s.cos_theta) for s in segs_1000), default=0.0)
                gap_km, per_front_gaps = _ribbon_660_gap_km(segs_1000, parcels_1000)
                score = (
                    1 if max_cos >= 0.7 else 0,
                    len(straddle_segs),
                    len(straddle_parcels),
                    max_cos,
                )
                if best_1000 is None or score > best_1000[0]:
                    best_1000 = (score, angle, pos, max_cos, gap_km, per_front_gaps, [p.depth_km for p in straddle_parcels])

            # 2,890 km: prefer deepest in-corridor parcel (esp. >= 1,700 km).
            if parcels_2890:
                deepest = max(p.depth_km for p in parcels_2890)
                deep_count = sum(1 for p in parcels_2890 if p.depth_km >= 1700.0)
                score = (deep_count, deepest, len(parcels_2890))
                if best_2890 is None or score > best_2890[0]:
                    best_2890 = (score, angle, pos, deepest, deep_count, [p.depth_km for p in parcels_2890])

    if best_350 is not None:
        _, a, p, mc, mz, ns = best_350
        frame_350 = {"plane_angle_deg": a, "position_index": p, "max_abs_cos_theta": mc, "max_z_km": mz, "segment_count": ns}
    if best_1000 is not None:
        _, a, p, mc, gap, per_front_gaps, pd = best_1000
        frame_1000 = {
            "plane_angle_deg": a, "position_index": p, "max_abs_cos_theta": mc,
            "ribbon_660_to_parcel_gap_km": gap,
            "ribbon_660_gaps_by_front_km": per_front_gaps,
            "straddle_parcel_depths_km": sorted(pd)[:8],
        }
    if best_2890 is not None:
        _, a, p, dp, dc, pd = best_2890
        frame_2890 = {
            "plane_angle_deg": a, "position_index": p, "deepest_parcel_km": dp,
            "deep_1700_plus_parcel_count": dc, "sample_parcel_depths_km": sorted(pd, reverse=True)[:8],
        }

    coverage = {
        "cuts_scanned": total,
        "plane_angles_deg": list(PLANE_ANGLES),
        "attached_cut_count": attached_hits,
        "attached_cut_fraction": attached_hits / max(total, 1),
        "inventory_cut_count": inv_hits,
        "inventory_cut_fraction": inv_hits / max(total, 1),
    }
    return coverage, {"350": frame_350, "1000": frame_1000, "2890": frame_2890}


def _ribbon_660_gap_km(segs, parcels) -> tuple[float | None, dict[str, float]]:
    """Measure sea-level-datum distance from each front's terminal row (>= 560 km) to the nearest sub-660 parcel."""
    sub660 = [p for p in parcels if p.depth_km >= 660.0]
    if not sub660 or not segs:
        return None, {}
    # Pick the terminal (deepest) segment per front reaching the 660 handoff zone (#1275 review).
    terminals = {}
    for s in segs:
        z_sea_km = s.z_bot_km - s.elev_offset_km
        if z_sea_km < 560.0:
            continue
        prev = terminals.get(s.front_id)
        if prev is None or z_sea_km > (prev.z_bot_km - prev.elev_offset_km):
            terminals[s.front_id] = s
    if not terminals:
        return None, {}
    per_front: dict[str, float] = {}
    for fid, s in sorted(terminals.items()):
        z_sea_km = s.z_bot_km - s.elev_offset_km
        d_min = min(math.hypot(s.arc_end_km - p.arc_dist_km, z_sea_km - p.depth_km) for p in sub660)
        per_front[str(fid)] = round(d_min, 3)
    return min(per_front.values()), per_front


def _diff_pixels_in_depth_band(
    arr_on: np.ndarray,
    arr_off: np.ndarray,
    frame,
    depth_lo_km: float,
    depth_hi_km: float,
) -> int:
    diff = np.any(arr_on != arr_off, axis=-1)
    ys, xs = np.nonzero(diff)
    if len(ys) == 0:
        return 0
    count = 0
    for y, x in zip(ys.tolist(), xs.tolist()):
        _, d = cross_section._inverse_project_arc_depth(frame, x + 0.5, y + 0.5)
        if depth_lo_km <= d <= depth_hi_km:
            count += 1
    return count


def _clone_with(w, *, keep_ribbons: bool, keep_inventory: bool):
    clone = copy.copy(w)
    if not keep_ribbons:
        clone.slab_ribbons = slabs.SlabRibbon()
    if not keep_inventory:
        clone.slab_inventory = slabs.SlabInventory()
    return clone


def _run_pixel_checks(w, cuts: dict, precheck: dict, captures_dir: Path | None) -> dict:
    if captures_dir is not None:
        captures_dir.mkdir(parents=True, exist_ok=True)
    empty_w = _clone_with(w, keep_ribbons=False, keep_inventory=False)
    no_ribbons_w = _clone_with(w, keep_ribbons=False, keep_inventory=True)
    no_inventory_w = _clone_with(w, keep_ribbons=True, keep_inventory=False)
    results = {}

    specs = (
        ("350", 350.0, 0.0, 350.0, True),
        ("1000", 1000.0, 560.0, 760.0, True),
        ("2890", 2890.0, 1700.0, 2890.0, precheck["has_deep_1700_plus_data"]),
    )
    for key, depth_km, lo_km, hi_km, required in specs:
        cut = cuts.get(key)
        if not cut:
            results[key] = {"cut": None, "required": required, "pass": not required, "reason": "no matching cut"}
            continue
        angle, pos = cut["plane_angle_deg"], cut["position_index"]
        b64_on, _ = cross_section.render_png_base64(w, angle, pos, WIDTH, HEIGHT, depth_km=depth_km, show_slabs=True)
        b64_off, _ = cross_section.render_png_base64(w, angle, pos, WIDTH, HEIGHT, depth_km=depth_km, show_slabs=False)
        b64_emp, _ = cross_section.render_png_base64(empty_w, angle, pos, WIDTH, HEIGHT, depth_km=depth_km, show_slabs=True)
        b64_norib, _ = cross_section.render_png_base64(no_ribbons_w, angle, pos, WIDTH, HEIGHT, depth_km=depth_km, show_slabs=True)
        b64_noinv, _ = cross_section.render_png_base64(no_inventory_w, angle, pos, WIDTH, HEIGHT, depth_km=depth_km, show_slabs=True)
        arr_on = _decode_rgb(b64_on)
        arr_off = _decode_rgb(b64_off)
        arr_emp = _decode_rgb(b64_emp)
        arr_norib = _decode_rgb(b64_norib)
        arr_noinv = _decode_rgb(b64_noinv)
        total_diff = int(np.count_nonzero(np.any(arr_on != arr_off, axis=-1)))
        frame = cross_section._build_section_frame(angle, pos, WIDTH, HEIGHT, depth_km, line=1)
        band_diff = _diff_pixels_in_depth_band(arr_on, arr_off, frame, lo_km, hi_km)
        # Separate ribbon vs. inventory contributions so parcels cannot mask missing ribbons (#1275 review).
        ribbon_band_diff = _diff_pixels_in_depth_band(arr_on, arr_norib, frame, lo_km, hi_km)
        parcel_band_diff = _diff_pixels_in_depth_band(arr_on, arr_noinv, frame, lo_km, hi_km)
        parity_diff = int(np.count_nonzero(np.any(arr_off != arr_emp, axis=-1)))
        if captures_dir is not None:
            Image.fromarray(arr_on).save(captures_dir / f"s1b-{key}km-slabs-on.png")
            Image.fromarray(arr_off).save(captures_dir / f"s1b-{key}km-slabs-off.png")
        if key == "350":
            population_ok = ribbon_band_diff >= MIN_DIFF_PIXELS
        elif key == "1000":
            population_ok = ribbon_band_diff >= MIN_DIFF_PIXELS and parcel_band_diff >= MIN_DIFF_PIXELS
        else:
            population_ok = (not required) or (parcel_band_diff >= MIN_DIFF_PIXELS)
        passed = (parity_diff == 0) and population_ok
        results[key] = {
            "cut": cut,
            "required": required,
            "band_km": [lo_km, hi_km],
            "total_diff_pixels": total_diff,
            "band_diff_pixels": band_diff,
            "ribbon_band_diff_pixels": ribbon_band_diff,
            "parcel_band_diff_pixels": parcel_band_diff,
            "parity_diff_pixels": parity_diff,
            "pass": passed,
        }
    return results


def _measure_branch_latency(w, angle: float, pos: int, repeats: int = 5) -> dict:
    out = {}
    for depth_km in LATENCY_DEPTHS:
        cross_section.render_png_base64(w, angle, pos, WIDTH, HEIGHT, depth_km=depth_km, show_slabs=True)
        times_ms = []
        for _ in range(repeats):
            t0 = time.perf_counter()
            cross_section.render_png_base64(w, angle, pos, WIDTH, HEIGHT, depth_km=depth_km, show_slabs=True)
            times_ms.append((time.perf_counter() - t0) * 1000.0)
        out[str(int(depth_km))] = {
            "samples_ms": [round(x, 2) for x in times_ms],
            "median_ms": round(statistics.median(times_ms), 2),
            "mean_ms": round(statistics.fmean(times_ms), 2),
        }
    return out


def _cmd_baseline(args: argparse.Namespace) -> None:
    w = persistence.load_world_bytes(Path(args.world_path).read_bytes())
    cross_section.render_png_base64(w, args.angle, args.pos, WIDTH, HEIGHT)
    times_ms = []
    for _ in range(args.repeats):
        t0 = time.perf_counter()
        cross_section.render_png_base64(w, args.angle, args.pos, WIDTH, HEIGHT)
        times_ms.append((time.perf_counter() - t0) * 1000.0)
    print(json.dumps({
        "samples_ms": [round(x, 2) for x in times_ms],
        "median_ms": round(statistics.median(times_ms), 2),
        "mean_ms": round(statistics.fmean(times_ms), 2),
    }))


def _measure_baseline(baseline_dir: Path, world_path: Path, angle: float, pos: int, repeats: int) -> dict:
    py = baseline_dir / "backend" / ".venv" / "bin" / "python"
    env = dict(os.environ)
    env["PYTHONPATH"] = str(baseline_dir / "backend")
    script = Path(__file__).resolve()
    proc = subprocess.run(
        [
            str(py), str(script), "baseline",
            "--world-path", str(world_path),
            "--angle", str(angle),
            "--pos", str(pos),
            "--repeats", str(repeats),
        ],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(proc.stdout.strip().splitlines()[-1])


def _load_or_evolve_world(args: argparse.Namespace, captures_dir: Path | None) -> tuple[object, Path, str]:
    name = f"world-{args.seed}-d{args.density}-f{args.f_seed}-{args.steps}myr.mbworld"
    world_path = Path(args.world_path).expanduser() if args.world_path else (
        (captures_dir / name) if captures_dir else Path(f"/tmp/{name}")
    )
    meta_path = world_path.with_suffix(".meta.json")
    if args.reuse_world and world_path.exists():
        raw = world_path.read_bytes()
        sha = hashlib.sha256(raw).hexdigest()
        w = persistence.load_world_bytes(raw)
        if int(getattr(w, "seed", -1)) != args.seed:
            raise SystemExit(f"World seed mismatch: file has {getattr(w, 'seed', None)}, expected {args.seed}")
        if float(getattr(w, "node_density", -1.0)) != args.density:
            raise SystemExit(f"World density mismatch: file has {getattr(w, 'node_density', None)}, expected {args.density}")
        if int(getattr(w, "steps_taken", -1)) != args.steps:
            raise SystemExit(f"World steps mismatch: file has {getattr(w, 'steps_taken', None)}, expected {args.steps}")
        if meta_path.exists():
            meta = json.loads(meta_path.read_text())
            if meta.get("sha256") != sha or meta.get("f_seed") != args.f_seed:
                raise SystemExit(f"World provenance mismatch in {meta_path}")
        return w, world_path, sha

    w = _evolve_dev_world(args.seed, args.density, args.f_seed, args.steps)
    raw = persistence.save_world_bytes(w)
    sha = hashlib.sha256(raw).hexdigest()
    world_path.parent.mkdir(parents=True, exist_ok=True)
    world_path.write_bytes(raw)
    meta_path.write_text(json.dumps({
        "seed": args.seed,
        "node_density": args.density,
        "f_seed": args.f_seed,
        "steps_1myr": args.steps,
        "sha256": sha,
    }, indent=2) + "\n")
    return w, world_path, sha


def _cmd_eval(args: argparse.Namespace) -> None:
    t_start = time.perf_counter()
    captures_dir = Path(args.captures_dir).expanduser() if args.captures_dir else None
    if captures_dir is not None:
        captures_dir.mkdir(parents=True, exist_ok=True)

    w, world_path, world_sha = _load_or_evolve_world(args, captures_dir)

    precheck = _data_precheck(w)
    coverage, cuts = _scan_coverage(w)
    pixel_checks = _run_pixel_checks(w, cuts, precheck, captures_dir)

    lat_cut = cuts.get("2890") or cuts.get("1000") or cuts.get("350") or {"plane_angle_deg": 0.0, "position_index": 0}
    branch_lat = _measure_branch_latency(w, lat_cut["plane_angle_deg"], lat_cut["position_index"], repeats=args.repeats)
    baseline_lat = None
    ratio_2890 = None
    latency_pass = None
    latency_status = "unmeasured"
    if args.baseline_dir:
        baseline_lat = _measure_baseline(
            Path(args.baseline_dir), world_path, lat_cut["plane_angle_deg"], lat_cut["position_index"], args.repeats,
        )
        ratio_2890 = branch_lat["2890"]["median_ms"] / max(baseline_lat["median_ms"], 1e-6)
        latency_pass = ratio_2890 <= MAX_LATENCY_RATIO
        latency_status = "pass" if latency_pass else "fail"

    prefetch_est = {
        "shallow_120_frames_s": round(120 * branch_lat["350"]["median_ms"] / 1000.0, 2),
        "deep_24_frames_s": round(24 * branch_lat["2890"]["median_ms"] / 1000.0, 2),
    }

    checks_ok = all(item["pass"] for item in pixel_checks.values())
    # Require a measured origin/main baseline for Gate S1b overall_pass (#1275 review).
    overall_pass = checks_ok and (latency_pass is True)
    report = {
        "seed": args.seed,
        "node_density": args.density,
        "f_seed": args.f_seed,
        "steps_1myr": args.steps,
        "world_sha256": world_sha,
        "wall_seconds": round(time.perf_counter() - t_start, 2),
        "peak_rss_mb": round(_peak_rss_mb(), 1),
        "data_precheck": precheck,
        "coverage": coverage,
        "pixel_checks": pixel_checks,
        "latency_cut": {"plane_angle_deg": lat_cut["plane_angle_deg"], "position_index": lat_cut["position_index"]},
        "branch_latency_ms": branch_lat,
        "baseline_350_ms": baseline_lat,
        "ratio_2890_vs_baseline_350": round(ratio_2890, 3) if ratio_2890 is not None else None,
        "latency_pass_bar": MAX_LATENCY_RATIO,
        "latency_pass": latency_pass,
        "latency_status": latency_status,
        "prefetch_batch_estimate_s": prefetch_est,
        "overall_pass": overall_pass,
    }
    text = json.dumps(report, indent=2)
    if args.out_json:
        out_path = Path(args.out_json)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text + "\n")
    print(text)
    if not overall_pass:
        raise SystemExit(1)


def main() -> None:
    parser = argparse.ArgumentParser(description="Gate S1b evaluation (#1272)")
    sub = parser.add_subparsers(dest="cmd", required=False)

    p_eval = sub.add_parser("eval", help="Evolve dev world and run Gate S1b checks")
    p_eval.add_argument("--seed", type=int, default=DEV_SEED)
    p_eval.add_argument("--density", type=float, default=1.0)
    p_eval.add_argument("--f-seed", type=float, default=0.20)
    p_eval.add_argument("--steps", type=int, default=50)
    p_eval.add_argument("--repeats", type=int, default=5)
    p_eval.add_argument("--baseline-dir", type=str, default="")
    p_eval.add_argument("--world-path", type=str, default="")
    p_eval.add_argument("--reuse-world", action="store_true")
    p_eval.add_argument("--out-json", type=str, default="analysis/issue1272/s1b-evaluation.json")
    p_eval.add_argument("--captures-dir", type=str, default="~/mantle-bloom-captures/issue-1272")

    p_base = sub.add_parser("baseline", help="Time origin/main 350 km render on a saved world")
    p_base.add_argument("--world-path", required=True)
    p_base.add_argument("--angle", type=float, required=True)
    p_base.add_argument("--pos", type=int, required=True)
    p_base.add_argument("--repeats", type=int, default=5)

    args = parser.parse_args()
    if args.cmd == "baseline":
        _cmd_baseline(args)
    else:
        if args.cmd is None:
            args = parser.parse_args(["eval"])
        _cmd_eval(args)


if __name__ == "__main__":
    main()
