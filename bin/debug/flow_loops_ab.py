"""Measure flow loops, cycle settlement and Amazon discharge on one step of a save or generated world.

Usage:
    PYTHONPATH=backend backend/.venv/bin/python bin/debug/flow_loops_ab.py \\
        "<local-save>" --years 100000 --out "<scratch-output>.json"

    PYTHONPATH=backend backend/.venv/bin/python bin/debug/flow_loops_ab.py \\
        --generate-seed 42 --steps 2 --years 100000 --out "<scratch-output>.json"
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import resource
import sys
import time

import numpy as np

from app import persistence, world as world_mod
from app.elevation_lines import line_spacing_rad
from app.hydroclimate import hydrology, hydrology_routing
from app.plates import collect_all_accounting_areas_m2


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _peak_rss_mb() -> float:
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # macOS reports bytes; Linux reports kilobytes.
    return rss / (1024.0 * 1024.0) if sys.platform == "darwin" else rss / 1024.0


def _classify_destinations(hydro: hydrology.HydrologyFields) -> tuple[list[np.ndarray], np.ndarray, np.ndarray]:
    n = len(hydro.elevation)
    ft = hydro.flow_target
    is_ocean = hydro.is_ocean
    cycles = hydrology_routing.flow_cycles(ft)
    cycle_id = np.full(n, -1, dtype=np.int64)
    visited = np.zeros(n, dtype=bool)
    dest_kind = np.zeros(n, dtype=np.int8)  # 0=ocean, 1=sink, 2=loop
    dest_cycle = np.full(n, -1, dtype=np.int64)
    visited[is_ocean] = True
    for cid, cyc in enumerate(cycles):
        for u in cyc.tolist():
            visited[u] = True
            dest_kind[u] = 2
            dest_cycle[u] = cid
            cycle_id[u] = cid

    for start in range(n):
        if visited[start]:
            continue
        path = []
        x = start
        kind, cid = 1, -1
        while not visited[x]:
            visited[x] = True
            path.append(x)
            nxt = int(ft[x])
            if nxt < 0:
                kind, cid = 1, -1
                break
            if visited[nxt]:
                kind, cid = int(dest_kind[nxt]), int(dest_cycle[nxt])
                break
            x = nxt
        for u in path:
            dest_kind[u] = kind
            dest_cycle[u] = cid
    return cycles, dest_kind, dest_cycle


def _amazon_metrics(
    hydro: hydrology.HydrologyFields,
    areas: np.ndarray,
    dest_kind: np.ndarray,
    cycle_settlement_m3_s: np.ndarray,
) -> dict:
    lat = np.degrees(np.arcsin(np.clip(hydro.points[:, 2], -1.0, 1.0)))
    lon = np.degrees(np.arctan2(hydro.points[:, 1], hydro.points[:, 0]))
    land = ~hydro.is_ocean
    # Amazon basin bounding box (South America tropical east of Andes to Atlantic mouth).
    in_box = land & (lat >= -18.0) & (lat <= 5.0) & (lon >= -79.0) & (lon <= -48.0)
    manaus_box = land & (lat >= -6.0) & (lat <= 0.0) & (lon >= -64.0) & (lon <= -56.0)

    # Locate Amazon mouth among grouped rivers discharging into Atlantic near equator (-5 to +3 lat, -55 to -46 lon).
    rivers = hydrology.group_rivers(hydro)
    mouth_candidates = []
    for r in rivers:
        mlat = float(np.degrees(np.arcsin(np.clip(r.mouth_xyz[2], -1.0, 1.0))))
        mlon = float(np.degrees(np.arctan2(r.mouth_xyz[1], r.mouth_xyz[0])))
        if -4.0 <= mlat <= 3.0 and -55.0 <= mlon <= -46.0:
            mouth_candidates.append({
                "river_id": r.river_id,
                "mouth_kind": r.mouth_kind,
                "mouth_lat": round(mlat, 3),
                "mouth_lon": round(mlon, 3),
                "mouth_discharge_m3_s": round(float(r.mouth_flow), 1),
                "node_count": int(r.node_count),
            })
    mouth_candidates.sort(key=lambda d: -d["mouth_discharge_m3_s"])

    # Also check largest river anywhere inside Amazon box (even if ending in a lake/loop/sink).
    box_rivers = []
    for r in rivers:
        mlat = float(np.degrees(np.arcsin(np.clip(r.mouth_xyz[2], -1.0, 1.0))))
        mlon = float(np.degrees(np.arctan2(r.mouth_xyz[1], r.mouth_xyz[0])))
        if -18.0 <= mlat <= 5.0 and -79.0 <= mlon <= -48.0:
            box_rivers.append({
                "river_id": r.river_id,
                "mouth_kind": r.mouth_kind,
                "mouth_lat": round(mlat, 3),
                "mouth_lon": round(mlon, 3),
                "mouth_discharge_m3_s": round(float(r.mouth_flow), 1),
                "node_count": int(r.node_count),
            })
    box_rivers.sort(key=lambda d: -d["mouth_discharge_m3_s"])

    box_area = float(areas[in_box].sum())
    return {
        "box_land_nodes": int(np.count_nonzero(in_box)),
        "box_loop_area_pct": round(100.0 * float(areas[in_box & (dest_kind == 2)].sum()) / max(box_area, 1.0), 2),
        "box_ocean_area_pct": round(100.0 * float(areas[in_box & (dest_kind == 0)].sum()) / max(box_area, 1.0), 2),
        "box_cycle_settlement_m3_s": round(float(cycle_settlement_m3_s[in_box].sum()), 1),
        "manaus_box_cycle_settlement_m3_s": round(float(cycle_settlement_m3_s[manaus_box].sum()), 1),
        "atlantic_mouth_top": mouth_candidates[:3],
        "amazon_box_top_rivers": box_rivers[:5],
    }


def measure_world(w: world_mod.World, steps: int, years: float, *, include_amazon: bool) -> dict:
    t0 = time.perf_counter()
    for _ in range(steps):
        world_mod.step_world(w, years)
    elapsed_s = time.perf_counter() - t0
    hydro = w.hydrology_cache
    assert hydro is not None

    areas = collect_all_accounting_areas_m2(hydro.plates_in_order, line_spacing_rad(w.node_density))
    cycles, dest_kind, _ = _classify_destinations(hydro)
    ice_cycles = hydrology_routing.flow_cycles(hydro.ice_flow_target)

    land = ~hydro.is_ocean
    land_area = float(areas[land].sum())
    ocean_pct = 100.0 * float(areas[land & (dest_kind == 0)].sum()) / max(land_area, 1.0)
    sink_pct = 100.0 * float(areas[land & (dest_kind == 1)].sum()) / max(land_area, 1.0)
    loop_pct = 100.0 * float(areas[land & (dest_kind == 2)].sum()) / max(land_area, 1.0)

    # Measure physical cycle_settlement directly on hydro.flow_target using this step's steady sources.
    lake_elev = hydro.hypsometry.elevation if hydro.hypsometry is not None else hydro.elevation
    sources = getattr(hydro, "river_source_m3_per_yr", None)
    transit_loss = getattr(hydro, "river_transit_loss", None)
    if sources is not None:
        routed = hydrology_routing.route_downstream(
            lake_elev, hydro.is_ocean, hydro.flow_target, sources, loss_fraction=transit_loss,
        )
        cycle_m3_s = routed.cycle_settlement / hydrology_routing.SECONDS_PER_YEAR
    else:
        cycle_m3_s = np.zeros(len(hydro.elevation))

    report = {
        "nodes": int(len(hydro.elevation)),
        "elapsed_years": float(w.elapsed_years),
        "steps": int(steps),
        "step_years": float(years),
        "runtime_s": round(elapsed_s, 2),
        "peak_rss_mb": round(_peak_rss_mb(), 1),
        "flow_target_cycles": len(cycles),
        "flow_target_cycle_nodes": int(sum(len(c) for c in cycles)),
        "ice_flow_target_cycles": len(ice_cycles),
        "ice_flow_target_cycle_nodes": int(sum(len(c) for c in ice_cycles)),
        "land_area_ocean_pct": round(ocean_pct, 2),
        "land_area_sink_pct": round(sink_pct, 2),
        "land_area_loop_pct": round(loop_pct, 2),
        "global_cycle_settlement_m3_s": round(float(cycle_m3_s.sum()), 1),
        "land_ledger_residual_m3": (
            float(hydro.land_water_ledger.residual_m3) if hydro.land_water_ledger is not None else None
        ),
        "unlocated_ocean_export_m3": (
            float(hydro.river_water_ledger.unlocated_ocean_export_m3)
            if hydro.river_water_ledger is not None else None
        ),
    }
    if include_amazon:
        report["amazon"] = _amazon_metrics(hydro, areas, dest_kind, cycle_m3_s)
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("save", nargs="?", help="Path to a .bloom/.mbworld save file")
    parser.add_argument("--generate-seed", type=int, default=None, help="Generate a fresh world with this seed")
    parser.add_argument("--steps", type=int, default=1, help="Number of steps to advance")
    parser.add_argument("--years", type=float, default=100_000.0, help="Years per step")
    parser.add_argument("--amazon", action="store_true", help="Include Amazon basin & mouth metrics")
    parser.add_argument("--out", type=str, default=None, help="Optional JSON output path")
    args = parser.parse_args()

    if args.save:
        with open(args.save, "rb") as fh:
            w = persistence.load_world_file(fh)
        meta = {"save_name": os.path.basename(args.save), "save_sha256": _sha256(args.save)}
        include_amazon = args.amazon or ("earth" in os.path.basename(args.save).lower())
    elif args.generate_seed is not None:
        w = world_mod.generate_world(seed=args.generate_seed)
        meta = {"generated_seed": args.generate_seed}
        include_amazon = args.amazon
    else:
        parser.error("provide either a save path or --generate-seed")

    result = {**meta, **measure_world(w, args.steps, args.years, include_amazon=include_amazon)}
    text = json.dumps(result, indent=2)
    print(text)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")


if __name__ == "__main__":
    main()
