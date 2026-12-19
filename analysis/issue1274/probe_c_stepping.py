"""Probe C (#1274): which part of a step creates the hollows that appear while generated worlds run.

Scratch instrumentation, no model change. Records each node's elevation change per phase
(tectonic: before erosion; erosion: the apply_erosion call; post: after it), then at
checkpoints recomputes the ponded area with one phase's accumulated change undone. Also
records how much generation's drain_land raised each node (H7). See the preregistration
on #1274.

Usage:
  backend/.venv/bin/python analysis/issue1274/probe_c_stepping.py --out OUT.jsonl \
      [--arms control,frozen] [--seeds ...] [--steps 100] [--report-at 1,10,100]
"""

from __future__ import annotations

import argparse
import gc
import json
import sys
import time
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "backend"))
sys.path.insert(0, str(HERE))

from app import synthetic_relief, world as world_mod  # noqa: E402
from app.elevation_lines import line_spacing_rad  # noqa: E402
from app.hydroclimate import hydrology, hydrology_routing  # noqa: E402
from app.plates import collect_all_accounting_areas_m2, collect_all_channel_depth, collect_all_elevation, gather_node_positions  # noqa: E402
from coarse_fill import coarse_outlet_levels  # noqa: E402

SEEDS = (1180873694, 1456841831, 2025224344, 204924154, 751460621, 825170081)
PONDED_DEPTH_M = 1.0
RAISED_M = 1.0
STEP_YEARS = 10_000.0
PHASES = ("tectonic", "erosion", "post")
KEY_DTYPE = np.dtype((np.void, 24))


def node_keys(plates) -> np.ndarray:
    parts = []
    for p in plates:
        ids = np.asarray(p.surface_nodes().node_ids, dtype=np.uint64)
        parts.append(np.column_stack([np.full(len(ids), p.plate_id, dtype=np.uint64), ids]))
    return np.ascontiguousarray(np.concatenate(parts)).view(KEY_DTYPE).ravel()


def snapshot(world) -> tuple[np.ndarray, np.ndarray]:
    _, plates = gather_node_positions(world.plates)
    k = node_keys(plates)
    z = collect_all_elevation(plates)
    order = np.argsort(k)
    return k[order], np.asarray(z, dtype=float)[order]


def lookup(sorted_keys: np.ndarray, keys: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    idx = np.searchsorted(sorted_keys, keys)
    idx_c = np.minimum(idx, len(sorted_keys) - 1)
    found = sorted_keys[idx_c] == keys
    return idx_c, found


class Tracker:
    def __init__(self, keys: np.ndarray):
        self.keys = keys
        self.delta = np.zeros((len(keys), 3))
        self.max_residual = 0.0

    def add(self, phase: int, a, b) -> None:
        common, ia, ib = np.intersect1d(a[0], b[0], assume_unique=True, return_indices=True)
        idx, found = lookup(self.keys, common)
        np.add.at(self.delta[:, phase], idx[found], (b[1][ib] - a[1][ia])[found])

    def check_sum(self, s0, s1, s2, s3) -> None:
        common = s0[0]
        for s in (s1, s2, s3):
            common = np.intersect1d(common, s[0], assume_unique=True)
        z = [s[1][lookup(s[0], common)[0]] for s in (s0, s1, s2, s3)]
        resid = (z[3] - z[0]) - ((z[1] - z[0]) + (z[2] - z[1]) + (z[3] - z[2]))
        if len(resid):
            self.max_residual = max(self.max_residual, float(np.abs(resid).max()))


def fill_ponded(points, z_rel, nbr, areas_km2, edges) -> tuple[np.ndarray, np.ndarray]:
    a, b = edges
    ocean = hydrology.connected_ocean_mask(points, z_rel, 0.0, nbr, areas_m2=areas_km2 * 1e6)
    level = coarse_outlet_levels(len(z_rel), a, b, np.maximum(z_rel[a], z_rel[b]), ocean)
    return ~ocean & (level > z_rel + PONDED_DEPTH_M), ocean


def lake_area_km2(world) -> float:
    h = world.hydrology_cache
    ocean = np.asarray(h.is_ocean, dtype=bool)
    area = np.asarray(h.hypsometry.area_m2, dtype=float)
    wet = (np.asarray(h.lake_depth) > hydrology.LAKE_MIN_VISIBLE_DEPTH_M) & ~ocean
    return float(area[wet].sum() / 1e6)


def generate(seed: int):
    captured = {}
    original = synthetic_relief.drain_land

    def wrapped(points, elevation, land, *args, **kwargs):
        out = original(points, elevation, land, *args, **kwargs)
        raise_m = np.where(land, np.nan_to_num(out) - np.nan_to_num(elevation), 0.0)
        captured["points"] = points / np.linalg.norm(points, axis=1, keepdims=True)
        captured["raise"] = raise_m
        return out

    synthetic_relief.drain_land = wrapped
    try:
        world = world_mod.generate_world(seed, cratons_first=True, synthetic_relief=True, node_density=1.0)
    finally:
        synthetic_relief.drain_land = original
    return world, captured


def checkpoint(world, step, tracker, ponded0_by_key, raised_by_key, lake_km2) -> dict:
    points, plates = gather_node_positions(world.plates)
    z = collect_all_elevation(plates) - world.sea_level_m
    keys = node_keys(plates)
    areas = collect_all_accounting_areas_m2(plates, line_spacing_rad(world.node_density)) / 1e6
    nbr = hydrology._build_neighbor_graph(points, world=world)
    n = len(z)
    ea = np.repeat(np.arange(n), nbr.shape[1])
    eb = nbr.ravel()
    key = np.unique(np.minimum(ea, eb).astype(np.int64) * n + np.maximum(ea, eb))
    edges = (key // n, key % n)

    idx, tracked = lookup(tracker.keys, keys)
    pond, ocean = fill_ponded(points, z, nbr, areas, edges)
    land = ~ocean
    land_km2 = float(areas[land].sum())
    was_ponded = np.where(tracked, ponded0_by_key[idx], False)
    new = pond & tracked & ~was_ponded
    new_km2 = float(areas[new].sum())
    channel = collect_all_channel_depth(plates)
    minima = int(np.sum((hydrology_routing._downhill_flow_target(z, ocean, nbr, channel) < 0) & land))

    row = {
        "step": step,
        "land_km2": land_km2,
        "ponded_share": float(areas[pond].sum() / land_km2),
        "new_ponded_share": new_km2 / land_km2,
        "minima_per_Mkm2": minima / (land_km2 / 1e6),
        "lake_km2": lake_km2,
        "tracked_land_share": float(areas[land & tracked].sum() / land_km2),
        "phase_max_residual_m": tracker.max_residual,
    }
    raised = np.where(tracked, raised_by_key[idx], False)
    row["raised_share_of_land"] = float(areas[land & raised].sum() / land_km2)
    row["new_ponded_on_raised_share"] = float(areas[new & raised].sum() / new_km2) if new_km2 > 0 else None
    for p, name in enumerate(PHASES):
        z_cf = z - np.where(tracked, tracker.delta[idx, p], 0.0)
        pond_cf, _ = fill_ponded(points, z_cf, nbr, areas, edges)
        new_cf = pond_cf & tracked & ~was_ponded
        row[f"undo_{name}_ponded_share"] = float(areas[pond_cf].sum() / land_km2)
        row[f"undo_{name}_removes_new"] = (new_km2 - float(areas[new_cf].sum())) / new_km2 if new_km2 > 0 else None
        land_tracked = land & tracked
        row[f"mean_abs_{name}_change_m"] = float(np.average(np.abs(tracker.delta[idx, p][land_tracked]), weights=areas[land_tracked]))
    return row


def run_world(seed: int, arm: str, steps: int, report_at: set[int], out) -> None:
    t0 = time.time()
    world, captured = generate(seed)
    if arm == "frozen":
        world.simulate_plate_movement = False

    k0, z0 = snapshot(world)
    tracker = Tracker(k0)
    points, plates = gather_node_positions(world.plates)
    keys = node_keys(plates)
    z = collect_all_elevation(plates) - world.sea_level_m
    areas = collect_all_accounting_areas_m2(plates, line_spacing_rad(world.node_density)) / 1e6
    nbr = hydrology._build_neighbor_graph(points, world=world)
    n = len(z)
    ea = np.repeat(np.arange(n), nbr.shape[1])
    eb = nbr.ravel()
    key = np.unique(np.minimum(ea, eb).astype(np.int64) * n + np.maximum(ea, eb))
    pond0, _ = fill_ponded(points, z, nbr, areas, (key // n, key % n))
    idx, _ = lookup(k0, keys)
    ponded0_by_key = np.zeros(len(k0), dtype=bool)
    ponded0_by_key[idx] = pond0
    unit = points / np.linalg.norm(points, axis=1, keepdims=True)
    dist, near = cKDTree(captured["points"]).query(unit)
    raised_by_key = np.zeros(len(k0), dtype=bool)
    raised_by_key[idx] = captured["raise"][near] > RAISED_M
    match_km = float(np.median(dist) * 6371.0)

    row0 = checkpoint(world, 0, tracker, ponded0_by_key, raised_by_key, float("nan"))
    row0.update({"arm": arm, "seed": seed, "drain_match_median_km": match_km})
    out.write(json.dumps(row0) + "\n")
    out.flush()

    from app.hydroclimate import erosion as erosion_mod
    original = erosion_mod.apply_erosion
    snaps: dict[str, tuple] = {}

    def wrapped(world_, *args, **kwargs):
        snaps["s1"] = snapshot(world_)
        result = original(world_, *args, **kwargs)
        snaps["s2"] = snapshot(world_)
        return result

    erosion_mod.apply_erosion = wrapped
    try:
        for step in range(1, steps + 1):
            snaps.clear()
            s0 = snapshot(world)
            world_mod.step_world(world, STEP_YEARS)
            s3 = snapshot(world)
            s1, s2 = snaps.get("s1", s3), snaps.get("s2", s3)
            tracker.add(0, s0, s1)
            tracker.add(1, s1, s2)
            tracker.add(2, s2, s3)
            tracker.check_sum(s0, s1, s2, s3)
            if step in report_at:
                row = checkpoint(world, step, tracker, ponded0_by_key, raised_by_key, lake_area_km2(world))
                row.update({"arm": arm, "seed": seed, "seconds": round(time.time() - t0, 1)})
                out.write(json.dumps(row) + "\n")
                out.flush()
                print(json.dumps({"arm": arm, "seed": seed, "step": step, "seconds": row["seconds"]}), flush=True)
    finally:
        erosion_mod.apply_erosion = original


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--arms", default="control,frozen")
    ap.add_argument("--seeds", default=",".join(map(str, SEEDS)))
    ap.add_argument("--steps", type=int, default=100)
    ap.add_argument("--report-at", default="1,10,100")
    args = ap.parse_args()
    report_at = {int(x) for x in args.report_at.split(",")}
    done = set()
    if args.out.exists():
        for line in args.out.read_text().splitlines():
            r = json.loads(line)
            if r["step"] == args.steps:
                done.add((r["arm"], r["seed"]))
    with args.out.open("a") as out:
        for arm in args.arms.split(","):
            for seed in map(int, args.seeds.split(",")):
                if (arm, seed) in done:
                    continue
                run_world(seed, arm, args.steps, report_at, out)
                gc.collect()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
