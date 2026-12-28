"""A/B physical-parity and marker-density check for #1316 (`volcano_marker`).

Usage:
  backend/.venv/bin/python bin/debug/volcano_marker_parity.py run \\
    --load <save.mbworld> --split-method great_circle|rift_lines \\
    --steps 200 --step-years 100000 --checkpoint-every 100 \\
    --arm baseline|branch --out <dir>

  backend/.venv/bin/python bin/debug/volcano_marker_parity.py compare <base_dir> <branch_dir>

For #1415 add --sources to both runs. This enables phase diagnostics and
compares marker placement too, excluding only the producer history byte.
Use a pre-marker lesson save with physical vents.

Set ``MANTLE_BLOOM_BACKEND=<worktree>/backend`` when running the detached baseline arm
so each arm imports its own ``app`` package and compiled Rust extension.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import os
import resource
import sys
import time
from pathlib import Path

import numpy as np


def _bootstrap_backend() -> None:
    backend = os.environ.get("MANTLE_BLOOM_BACKEND")
    if not backend:
        backend = str(Path(__file__).resolve().parents[2] / "backend")
    if backend not in sys.path:
        sys.path.insert(0, backend)


def _normalize_ledger(value):
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return _normalize_ledger(dataclasses.asdict(value))
    if isinstance(value, np.ndarray):
        return _normalize_ledger(value.tolist())
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, dict):
        return {str(k): _normalize_ledger(v) for k, v in sorted(value.items())}
    if isinstance(value, (list, tuple)):
        return [_normalize_ledger(v) for v in value]
    return value


def _ledger_snapshot(world) -> dict:
    names = (
        "continental_material_ledger",
        "craton_ledger",
        "buoyant_crust_ledger",
        "mobile_cover_ledger",
        "hm_source_sink_ledger",
        "orogenic_relief_budget",
        "slab_ledger",
    )
    out: dict = {}
    for name in names:
        raw = getattr(world, name, None)
        if raw is not None:
            out[name] = _normalize_ledger(raw)
    return out


def _plume_digest(world) -> str:
    payload = [
        _normalize_ledger(dataclasses.asdict(p)) if dataclasses.is_dataclass(p) else repr(p)
        for p in sorted(world.mantle_plumes, key=lambda pl: int(pl.plume_id))
    ]
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def _pending_magma_digest(world) -> str:
    parcels = getattr(world, "pending_magma_parcels", ()) or ()
    payload = [
        _normalize_ledger(dataclasses.asdict(p)) if dataclasses.is_dataclass(p) else repr(p)
        for p in parcels
    ]
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def _cell_keys_digest(world) -> str:
    h = hashlib.sha256()
    for p in sorted(world.plates, key=lambda pl: pl.plate_id):
        h.update(np.int64([p.plate_id, p.node_count()]).tobytes())
        keys = getattr(p, "cell_keys", None)
        if keys is not None and p.node_count() > 0:
            h.update(np.ascontiguousarray(keys, dtype=np.int64).tobytes())
    return h.hexdigest()


def _events_digest(world) -> str:
    events = getattr(world, "events", ()) or ()
    return hashlib.sha256(json.dumps([repr(e) for e in events]).encode("utf-8")).hexdigest()


def _marker_metrics(world, counts: dict[str, int]) -> dict[str, float | int]:
    from app.elevation_lines import effective_is_continental_from_codes, line_spacing_rad
    from app.surface_fields import SURFACE_FIELDS

    if "volcano_marker" not in SURFACE_FIELDS:
        return {
            "has_field": 0,
            "marked_cells": 0,
            "physical_volcanoes": 0,
            "marked_cont_area_frac": 0.0,
            "arc_band_marked_frac": 0.0,
            "arc_added": 0,
            "tail_added": 0,
        }

    spacing = line_spacing_rad(world.node_density)
    marked_cells = 0
    physical_volcanoes = 0
    total_cont_area = 0.0
    marked_cont_area = 0.0
    for plate in world.plates:
        if plate.node_count() == 0:
            continue
        marker = plate.collect("volcano_marker").astype(bool)
        physical = plate.collect("is_volcano").astype(bool)
        codes = plate.collect("crust_type_code")
        cont = effective_is_continental_from_codes(codes, plate.crust_type == "continental")
        areas = np.asarray(plate.accounting_areas_m2(spacing), dtype=float)
        marked_cells += int(marker.sum())
        physical_volcanoes += int(physical.sum())
        total_cont_area += float(areas[cont].sum())
        marked_cont_area += float(areas[cont & marker].sum())
    frac = (marked_cont_area / total_cont_area) if total_cont_area > 0.0 else 0.0
    band_total = counts.get("arc_band_cells", 0)
    band_frac = (counts.get("arc_band_marked", 0) / band_total) if band_total > 0 else 0.0
    return {
        "has_field": 1,
        "marked_cells": marked_cells,
        "physical_volcanoes": physical_volcanoes,
        "marked_cont_area_frac": frac,
        "arc_band_marked_frac": band_frac,
        "arc_added": counts.get("arc", 0),
        "tail_added": counts.get("tail", 0),
    }


def _source_counts(world) -> dict[str, int]:
    from app import plates, volcano_sources as vs

    visible, active, bits = plates.volcano_inspection([plates.ReadOnlyPlate(p) for p in world.plates])
    return {
        "arc": int(np.count_nonzero(bits & vs.ARC)),
        "tail": int(np.count_nonzero(bits & vs.TAIL)),
        "unknown_marker": int(np.count_nonzero(bits & vs.UNKNOWN_MARKER)),
        "unknown_vent": int(np.count_nonzero(bits & vs.UNKNOWN_VENT)),
        "known_vent": int(np.count_nonzero(bits & (vs.MELT | vs.EARLY_RIFT | vs.OPENING))),
        "both_markers": int(np.count_nonzero((bits & (vs.ARC | vs.TAIL)) == (vs.ARC | vs.TAIL))),
        "visible": int(visible.sum()),
        "active": int(active.sum()),
    }


def _step_record(world, step: int, arm: str, wall_s: float, topo_bumps: int, counts: dict[str, int],
                 *, sources: bool = False) -> dict:
    from app import surface_parity as sp
    from app.surface_fields import SURFACE_FIELDS

    # The original #1316 control predates both marker and producer metadata.
    exclude = tuple(k for k in ("volcano_marker", "volcano_sources") if k in SURFACE_FIELDS) if arm == "branch" else ()
    ledgers = _ledger_snapshot(world)
    evidence = {}
    if sources:
        exclude = ("volcano_sources",) if arm == "branch" else ()
        for name in ("phase_budget", "hm_suture_budget", "ocean_water_volume_m3",
                     "reference_water_volume_m3", "glacier_water_account_m3"):
            ledgers[name] = _normalize_ledger(getattr(world, name))
        if arm == "branch":
            evidence = _source_counts(world)
    plate_summary = [
        [int(p.plate_id), int(p.node_count()), int(getattr(p, "topology_revision", 0))]
        for p in sorted(world.plates, key=lambda pl: pl.plate_id)
    ]
    markers = _marker_metrics(world, counts)
    if sources:
        # #1316's transition spies are disabled in provenance runs.
        for name in ("arc_added", "tail_added", "arc_band_marked_frac"):
            del markers[name]
    return {
        "step": step,
        "elapsed_years": float(world.elapsed_years),
        "state_hash": sp.state_hash(world, exclude=exclude) if exclude else sp.state_hash(world),
        "cell_keys_digest": _cell_keys_digest(world),
        "plates": plate_summary,
        "plume_count": len(world.mantle_plumes),
        "plume_heads_emplaced": int(getattr(world, "plume_heads_emplaced", 0)),
        "plume_digest": _plume_digest(world),
        "pending_magma": len(getattr(world, "pending_magma_parcels", ()) or ()),
        "pending_magma_digest": _pending_magma_digest(world),
        "event_count": len(getattr(world, "events", ()) or ()),
        "events_digest": _events_digest(world),
        "topo_bumps": topo_bumps,
        "ledgers": ledgers,
        "sources": evidence,
        "markers": markers,
        "wall_s": wall_s,
    }


def _install_source_spies(counts: dict[str, int]) -> None:
    from app import lithosphere_plate, plumes

    orig_arc = lithosphere_plate._mark_arc_volcanoes
    orig_tail = plumes._mark_hotspot_tail

    def spy_arc(plate, ctx, existing_marker, continental0, years):
        before = int(np.asarray(existing_marker, dtype=bool).sum())
        out = orig_arc(plate, ctx, existing_marker, continental0, years)
        counts["arc"] += max(0, int(out.sum()) - before)
        band = ctx.arc_band & continental0
        counts["arc_band_cells"] += int(band.sum())
        counts["arc_band_marked"] += int((band & out).sum())
        return out

    def spy_tail(candidates):
        if candidates:
            _d, _pid, _key, entry, idx = min(candidates, key=lambda c: c[:3])
            was_marked = bool(entry["volcano_marker"][idx])
            out = orig_tail(candidates)
            if not was_marked and bool(entry["volcano_marker"][idx]):
                counts["tail"] += 1
            return out
        return orig_tail(candidates)

    lithosphere_plate._mark_arc_volcanoes = spy_arc
    plumes._mark_hotspot_tail = spy_tail


def cmd_run(args: argparse.Namespace) -> int:
    _bootstrap_backend()
    from app import persistence
    from app import world as world_mod
    from app.surface_fields import SURFACE_FIELDS

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    data = Path(args.load).read_bytes()
    save_sha = hashlib.sha256(data).hexdigest()
    world = persistence.load_world_bytes(data)
    del data
    if args.sources:
        world.debug_diagnostics = True
    world.split_method = args.split_method
    world.simulate_climate_biomes = False

    counts = {"arc": 0, "tail": 0, "arc_band_cells": 0, "arc_band_marked": 0}
    if not args.sources and args.arm == "branch" and "volcano_marker" in SURFACE_FIELDS:
        _install_source_spies(counts)

    prev_revs = {p.plate_id: int(getattr(p, "topology_revision", 0)) for p in world.plates}
    records = [_step_record(world, 0, args.arm, 0.0, 0, counts, sources=args.sources)]
    checkpoints = [0]
    total_wall = 0.0
    total_topo_bumps = 0
    for step in range(1, args.steps + 1):
        counts["arc_band_cells"] = 0
        counts["arc_band_marked"] = 0
        t0 = time.perf_counter()
        world_mod.step_world(world, args.step_years)
        dt = time.perf_counter() - t0
        total_wall += dt
        cur_revs = {p.plate_id: int(getattr(p, "topology_revision", 0)) for p in world.plates}
        bumps = sum(
            1 for pid, rev in cur_revs.items() if pid not in prev_revs or rev != prev_revs[pid]
        ) + sum(1 for pid in prev_revs if pid not in cur_revs)
        total_topo_bumps += bumps
        prev_revs = cur_revs
        records.append(_step_record(world, step, args.arm, dt, bumps, counts, sources=args.sources))
        if args.checkpoint_every > 0 and step % args.checkpoint_every == 0:
            checkpoints.append(step)

    raw_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    peak_rss_mb = raw_rss / (1024 * 1024) if sys.platform == "darwin" else raw_rss / 1024.0
    summary = {
        "arm": args.arm,
        "compare_sources": args.sources,
        "save_sha256": save_sha,
        "split_method": args.split_method,
        "steps": args.steps,
        "step_years": args.step_years,
        "checkpoint_every": args.checkpoint_every,
        "checkpoints": checkpoints,
        "total_wall_s": total_wall,
        "total_topo_bumps": total_topo_bumps,
        "peak_rss_mb": peak_rss_mb,
        "records": records,
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    final_m = records[-1]["markers"]
    detail = ""
    if not args.sources:
        detail = f" (arc+={final_m['arc_added']}, tail+={final_m['tail_added']})"
    elif evidence := records[-1]["sources"]:
        detail = f" (arc={evidence['arc']}, tail={evidence['tail']})"
    print(
        f"{args.arm} ({args.split_method}): {args.steps} steps, wall={total_wall:.2f}s, "
        f"topo_bumps={total_topo_bumps}, final_markers={final_m['marked_cells']}{detail}, "
        f"cont_frac={final_m['marked_cont_area_frac']:.5f}, peak_rss={peak_rss_mb:.1f} MB"
    )
    return 0


def _check_sources(base, branch, failures):
    if not base.get("compare_sources") or not branch.get("compare_sources"):
        failures.append("Both arms must use --sources.")
        return
    if not base.get("save_sha256") or base["save_sha256"] != branch.get("save_sha256"):
        failures.append("Different or missing input save checksums.")
    if base["steps"] != branch["steps"]:
        failures.append("Different requested horizons.")
    for arm in (base, branch):
        if [r["step"] for r in arm["records"]] != list(range(branch["steps"] + 1)):
            failures.append("Missing steps.")
        accounts = {"phase_budget", "hm_suture_budget", "ocean_water_volume_m3",
                    "reference_water_volume_m3", "glacier_water_account_m3"}
        if any(not accounts.issubset(r["ledgers"]) for r in arm["records"]):
            failures.append("Missing diagnostic or water accounts.")
        if not arm["records"][-1]["ledgers"].get("phase_budget"):
            failures.append("Phase diagnostics missing.")
    start = branch["records"][0]
    vents = start["markers"]["physical_volcanoes"]
    if not vents or start["sources"]["unknown_vent"] != vents or start["sources"]["known_vent"]:
        failures.append("Expected only unclassified physical vents on load.")
    for key in ("arc", "tail", "known_vent"):
        if not any(r["sources"][key] for r in branch["records"][1:]):
            failures.append(f"No recorded {key} evidence.")
    for record in branch["records"]:
        observed = record["sources"]
        classified = observed["arc"] + observed["tail"] - observed["both_markers"]
        if classified != record["markers"]["marked_cells"]:
            failures.append(f"Step {record['step']}: source counts do not cover all markers.")
    if any(r["sources"]["unknown_marker"] for r in branch["records"]):
        failures.append("Unclassified marker on a replay that started without markers.")


def cmd_compare(args: argparse.Namespace) -> int:
    base = json.loads((Path(args.base_dir) / "summary.json").read_text(encoding="utf-8"))
    branch = json.loads((Path(args.branch_dir) / "summary.json").read_text(encoding="utf-8"))
    failures: list[str] = []

    if base.get("arm") != "baseline" or branch.get("arm") != "branch":
        failures.append("Invalid arm metadata (expected baseline vs branch).")
    if base.get("split_method") != branch.get("split_method"):
        failures.append("Split method mismatch between baseline and branch.")
    if base.get("step_years") != branch.get("step_years"):
        failures.append("Step length mismatch between baseline and branch.")
    if len(base["records"]) != len(branch["records"]):
        failures.append("Step count mismatch between baseline and branch.")

    sources = base.get("compare_sources") or branch.get("compare_sources")
    if sources:
        _check_sources(base, branch, failures)
    required_fields = (
        "step", "elapsed_years",
        "state_hash",
        "cell_keys_digest",
        "plates",
        "plume_count",
        "plume_heads_emplaced",
        "plume_digest",
        "pending_magma",
        "pending_magma_digest",
        "event_count",
        "events_digest",
        "ledgers",
    )
    for b, n in zip(base["records"], branch["records"]):
        step = b["step"]
        for field in required_fields:
            if field not in b or field not in n:
                failures.append(f"Step {step}: missing required field {field!r} in summary.")
            elif b[field] != n[field]:
                failures.append(f"Step {step}: physical field {field!r} diverged.")
        if sources:
            continue
        m = n.get("markers", {})
        if "marked_cont_area_frac" not in m or "arc_band_marked_frac" not in m:
            failures.append(f"Step {step}: missing required marker density metrics.")
            continue
        if m["marked_cont_area_frac"] > 0.03:
            failures.append(
                f"Step {step}: marked continental area {m['marked_cont_area_frac']:.4f} > 0.03"
            )
        if m["arc_band_marked_frac"] > 0.35:
            failures.append(
                f"Step {step}: active arc-band coverage {m['arc_band_marked_frac']:.4f} > 0.35"
            )

    if branch["records"][0]["markers"]["marked_cells"] != 0:
        failures.append("Step 0: expected 0 additional markers on pre-marker save.")
    final_m = branch["records"][-1]["markers"]
    if not final_m.get("has_field"):
        failures.append("Branch is missing volcano_marker field.")
    if not sources and final_m.get("arc_added", 0) <= 0:
        failures.append("Coverage gate failed: zero arc markers added during replay.")
    if not sources and final_m.get("tail_added", 0) <= 0:
        failures.append("Coverage gate failed: zero hotspot-tail markers added during replay.")
    if branch.get("total_topo_bumps", 0) <= 0:
        failures.append("Coverage gate failed: zero topology changes observed during replay.")

    wall_diff_pct = (
        100.0 * (branch["total_wall_s"] - base["total_wall_s"]) / max(base["total_wall_s"], 1e-9)
    )
    if sources:
        # #1316's transition spies are off here. Don't report their default
        # zeros as measured additions or arc density (#1415).
        final_m = {k: final_m[k] for k in ("marked_cells", "physical_volcanoes", "marked_cont_area_frac")}
    report = {
        "split_method": branch["split_method"],
        "steps": branch["steps"],
        "base_wall_s": round(base["total_wall_s"], 3),
        "branch_wall_s": round(branch["total_wall_s"], 3),
        "wall_diff_pct": round(wall_diff_pct, 2),
        "topo_bumps": branch["total_topo_bumps"],
        "final_markers": final_m,
        "initial_sources": branch["records"][0].get("sources"),
        "final_sources": branch["records"][-1].get("sources"),
        "peak_rss_mb": {"base": round(base["peak_rss_mb"], 1), "branch": round(branch["peak_rss_mb"], 1)},
        "passed": not failures,
        "failures": failures,
    }
    print(json.dumps(report, indent=2))
    return 0 if not failures else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    run_p = sub.add_parser("run")
    run_p.add_argument("--sources", action="store_true")
    run_p.add_argument("--load", required=True)
    run_p.add_argument("--split-method", choices=("great_circle", "rift_lines"), required=True)
    run_p.add_argument("--steps", type=int, default=200)
    run_p.add_argument("--step-years", type=float, default=100_000.0)
    run_p.add_argument("--checkpoint-every", type=int, default=100)
    run_p.add_argument("--arm", choices=("baseline", "branch"), required=True)
    run_p.add_argument("--out", required=True)
    run_p.set_defaults(func=cmd_run)

    cmp_p = sub.add_parser("compare")
    cmp_p.add_argument("base_dir")
    cmp_p.add_argument("branch_dir")
    cmp_p.set_defaults(func=cmd_compare)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
