#!/usr/bin/env python3
"""#1208 revisit: groundwater as a slow river that can skip lakes, lake seepage, and mesh lake geometry.

Scratch diagnostic, not a candidate model. Same frame as #1208's last probes: the Earth map, ten
1,000-year water steps (plates off), 100-year lake slices without early stop. One arm per process:

    backend/.venv/bin/python -I analysis/issue1208/slow_river_probe.py --arm ARM --save <earth.bloom> --out <dir> [--dump]

ARM is `control` or parts joined by `+`:
  bypass:F:L    a share F of dry-area runoff is groundwater. It follows the depression-filled surface
                toward the sea and re-emerges as runoff at the first node whose surface path reaches the
                sea without passing a pit, if that node is within L km along the path ("inf" = no limit);
                otherwise it emerges where it fell. Volume is conserved; only where it enters rivers moves.
  seep:T        each depression loses T * (H / l) * W m^3 per unit time through its bed (RFC 0016 Part 2's
                lateral law, T in m^2/s): H is the basin's rim level minus the lowest ground two to three
                rings outside it, l the distance to that node, W the perimeter of a circle of the basin's
                area. Applied as an extra loss rate on wet area (booked as evaporation, not returned).
  mesh          the lake hypsometry of each cell comes from a triangle mesh between nodes instead of the
                uniform z +/- r spread (see mesh_hypsometry below).
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import sys
import time
from pathlib import Path

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "bin" / "debug"))
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "analysis" / "issue1274"))

import probe_arms  # noqa: E402
from coarse_fill import coarse_outlet_levels  # noqa: E402

from app import persistence  # noqa: E402
from app import world as world_mod  # noqa: E402
from app.hydroclimate import hydrology, lakes  # noqa: E402

STEPS, STEP_YEARS = 10, 1000.0
CHECKPOINTS = (1, 5, 10)
R_M = 6.371e6
SECONDS_PER_YEAR = 3.15576e7
DEPRESSION_EPS_M = 0.01

CTX: dict = {"bypass": None, "seep": None, "mesh": False, "calls": []}


def parse_arm(arm: str) -> None:
    if arm == "control":
        return
    for part in arm.split("+"):
        bits = part.split(":")
        if bits[0] == "bypass":
            CTX["bypass"] = (float(bits[1]), float("inf") if bits[2] == "inf" else float(bits[2]))
        elif bits[0] == "seep":
            CTX["seep"] = float(bits[1])
        elif bits[0] == "mesh":
            CTX["mesh"] = True
        else:
            raise SystemExit(f"unknown arm part {part}")


def edges_of(neighbors: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    n = len(neighbors)
    a = np.repeat(np.arange(n), neighbors.shape[1])
    b = neighbors.ravel()
    ok = (b >= 0) & (b != a)
    key = np.unique(np.minimum(a[ok], b[ok]).astype(np.int64) * n + np.maximum(a[ok], b[ok]))
    return key // n, key % n


def arc_m(points: np.ndarray, i: np.ndarray, j: np.ndarray) -> np.ndarray:
    u = points / np.linalg.norm(points, axis=1, keepdims=True)
    chord = np.linalg.norm(u[i] - u[j], axis=1)
    return 2.0 * R_M * np.arcsin(np.clip(chord / 2.0, 0.0, 1.0))


def flood_with_parent(z: np.ndarray, ocean: np.ndarray, neighbors: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Minimax outlet level of every node and the next node on its path to the sea (priority flood)."""
    import heapq

    n = len(z)
    level = np.full(n, np.inf)
    parent = np.full(n, -1, dtype=np.int64)
    done = np.zeros(n, dtype=bool)
    heap = [(float(z[i]), int(i)) for i in np.flatnonzero(ocean)]
    for _, i in heap:
        level[i] = z[i]
    heapq.heapify(heap)
    nb = neighbors.tolist()
    zl = z.tolist()
    while heap:
        lv, i = heapq.heappop(heap)
        if done[i]:
            continue
        done[i] = True
        for j in nb[i]:
            if j < 0 or done[j]:
                continue
            cand = lv if zl[j] < lv else zl[j]
            if cand < level[j]:
                level[j] = cand
                parent[j] = i
                heapq.heappush(heap, (cand, j))
    return level, parent


def emergence_nodes(z, ocean, neighbors, points, limit_km) -> np.ndarray:
    """Where each node's groundwater re-emerges (see the module docstring)."""
    n = len(z)
    level, parent = flood_with_parent(z, ocean, neighbors)
    # Surface steepest descent on the same graph: a node is "clean" if it reaches the sea downhill.
    nz = np.where(neighbors >= 0, z[np.maximum(neighbors, 0)], np.inf)
    k = np.argmin(nz, axis=1)
    target = np.where(nz[np.arange(n), k] < z, neighbors[np.arange(n), k], -1)
    clean = ocean.copy()
    for i in np.argsort(z):
        if not ocean[i] and target[i] >= 0:
            clean[i] = clean[target[i]]
    emerge = np.arange(n)
    cur = np.arange(n)
    dist = np.zeros(n)
    found = clean.copy()
    emerge[found] = cur[found]
    limit_m = limit_km * 1000.0
    for _ in range(4000):
        active = ~found & (parent[cur] >= 0)
        if not active.any():
            break
        nxt = parent[cur[active]]
        dist[active] += arc_m(points, cur[active], nxt)
        cur[active] = nxt
        over = active & (dist > limit_m)
        hit = active & ~over & clean[cur]
        emerge[hit] = cur[hit]
        found |= hit | over
    # Never emerge into the sea itself (a coastal land node on the path is always clean first).
    return np.where(ocean[emerge], np.arange(n), emerge)


def seepage_rates(z, ocean, neighbors, points, areas, transmissivity) -> tuple[np.ndarray, dict]:
    """Per-node loss rate (m/yr) on wet area for each closed depression, at its rim level."""
    n = len(z)
    a, b = edges_of(neighbors)
    level = coarse_outlet_levels(n, a, b, np.maximum(z[a], z[b]), ocean)
    dep = ~ocean & (level > z + DEPRESSION_EPS_M)
    same = dep[a] & dep[b] & (np.abs(level[a] - level[b]) < 1e-6)
    g = coo_matrix((np.ones(same.sum()), (a[same], b[same])), shape=(n, n))
    _, lab = connected_components(g, directed=False)
    rate = np.zeros(n)
    stats = []
    order = np.argsort(lab[dep], kind="stable")
    dep_idx = np.flatnonzero(dep)[order]
    bounds = np.flatnonzero(np.diff(lab[dep_idx])) + 1
    for comp in np.split(dep_idx, bounds):
        inside = np.zeros(n, bool)
        inside[comp] = True
        seen = inside.copy()
        frontier = comp
        pool = []
        for ring in (1, 2, 3):
            nxt = np.unique(neighbors[frontier].ravel())
            nxt = nxt[(nxt >= 0) & ~seen[nxt]]
            if len(nxt) == 0:
                break
            seen[nxt] = True
            frontier = nxt
            if ring >= 2:
                pool.append(nxt)
        if not pool:
            continue
        pool = np.concatenate(pool)
        lo = pool[np.argmin(z[pool])]
        head = float(level[comp[0]] - z[lo])
        if head <= 0.0:
            continue
        ell = float(arc_m(points, comp, np.full(len(comp), lo)).min())
        area = float(areas[comp].sum())
        perimeter = 2.0 * np.sqrt(np.pi * area)
        q = transmissivity * SECONDS_PER_YEAR * head / ell * perimeter  # m^3/yr at the rim level
        rate[comp] = q / area
        stats.append((area, q / area))
    s = np.array(stats) if stats else np.zeros((0, 2))
    summary = {"depressions": len(s), "rate_m_yr_area_weighted_median": float(np.median(s[:, 1])) if len(s) else 0.0,
               "rate_m_yr_p90": float(np.percentile(s[:, 1], 90)) if len(s) else 0.0}
    return rate, summary


def install() -> None:
    build_graph, ocean_mask = hydrology._build_neighbor_graph, hydrology.connected_ocean_mask
    strait = hydrology.force_earth_strait_connections
    glacier_partition, partition = hydrology.glacier_rain_partition_mm, hydrology._partition_precipitation_sources
    lake_terrain, lake_climate = hydrology._lake_terrain, lakes.LakeClimate

    def graph(points, *args, **kw):
        out = build_graph(points, *args, **kw)
        CTX["points"], CTX["neighbors"] = np.asarray(points, dtype=float), np.asarray(out)
        return out

    def ocean(points, elevation, sea_level, *args, **kw):
        out = ocean_mask(points, elevation, sea_level, *args, **kw)
        CTX["is_ocean"], CTX["elevation"], CTX["sea_level"] = np.asarray(out, bool), np.asarray(elevation, float), float(sea_level)
        CTX["areas"] = np.asarray(kw.get("areas_m2"), float) if kw.get("areas_m2") is not None else None
        CTX.pop("emerge", None)
        CTX.pop("seep_rate", None)
        return out

    def straits(points, is_ocean, *args, **kw):
        out = strait(points, is_ocean, *args, **kw)
        CTX["is_ocean"] = np.asarray(out, dtype=bool)
        return out

    def glaciers(precip, wet_fraction, ice_cover_open, *args, **kw):
        CTX["bare_share"] = np.clip(1.0 - np.asarray(wet_fraction, float), 0.0, 1.0) * (1.0 - np.asarray(ice_cover_open, float))
        return glacier_partition(precip, wet_fraction, ice_cover_open, *args, **kw)

    def part(rain_mm, pet_mm, areas, wet_fraction):
        direct, runoff, et = partition(rain_mm, pet_mm, areas, wet_fraction)
        if CTX["bypass"] is None:
            return direct, runoff, et
        share, limit_km = CTX["bypass"]
        z, oc = CTX["elevation"] - CTX["sea_level"], CTX["is_ocean"]
        if "emerge" not in CTX:
            CTX["emerge"] = emergence_nodes(z, oc, CTX["neighbors"], CTX["points"], limit_km)
        emerge = CTX["emerge"]
        bare = CTX["bare_share"]
        gw = np.where(oc, 0.0, share * runoff * bare)  # m^3/yr actually leaving each node's cell
        moved = emerge != np.arange(len(z))
        can = moved & (bare[emerge] > 1e-6)
        arrive = np.zeros(len(z))
        np.add.at(arrive, emerge[can], gw[can])
        new_runoff = runoff - np.where(can, gw, 0.0) / np.maximum(bare, 1e-12) + arrive / np.maximum(bare, 1e-12)
        before, after = float((runoff * bare)[~oc].sum()), float((new_runoff * bare)[~oc].sum())
        CTX["calls"].append({"gw_m3_yr": float(gw[~oc].sum()), "bypassed_m3_yr": float(gw[can].sum()),
                             "runoff_conservation": (after - before) / max(before, 1.0),
                             "moved_share_of_land_nodes": float(moved[~oc].mean())})
        return direct, new_runoff, et

    def terrain(bed, glacier_depth, areas, neighbor_idx):
        hy = lake_terrain(bed, glacier_depth, areas, neighbor_idx)
        if CTX["mesh"]:
            import mesh_hypsometry
            hy = mesh_hypsometry.replace_relief(hy, CTX["points"], neighbor_idx)
        return hy

    def climate(*args, **kw):
        c = lake_climate(*args, **kw)
        if CTX["seep"] is None:
            return c
        if "seep_rate" not in CTX:
            z, oc = CTX["elevation"] - CTX["sea_level"], CTX["is_ocean"]
            areas = CTX["areas"] if CTX["areas"] is not None else np.full(len(z), 4.0 * np.pi * R_M**2 / len(z))
            CTX["seep_rate"], CTX["seep_summary"] = seepage_rates(z, oc, CTX["neighbors"], CTX["points"], areas, CTX["seep"])
        return dataclasses.replace(c, evaporation_m_per_yr=c.evaporation_m_per_yr + CTX["seep_rate"])

    hydrology._build_neighbor_graph = graph
    hydrology.connected_ocean_mask = ocean
    hydrology.force_earth_strait_connections = straits
    hydrology.glacier_rain_partition_mm = glaciers
    hydrology._partition_precipitation_sources = part
    hydrology._lake_terrain = terrain
    lakes.LakeClimate = climate


def lake_budget(world) -> dict:
    h = world.hydrology_cache
    led = h.lake_water_ledger
    hy = h.hypsometry
    wet = (h.lake_depth > 0.0) & ~h.is_ocean
    idx = np.flatnonzero(wet)
    level = hy.level_from_depth(h.lake_depth[idx], idx)
    frac = np.array([hy.wet_fraction(level[k], idx[k:k + 1])[0] for k in range(len(idx))])
    out = {"wet_area_hyps_mkm2": float((frac * hy.area_m2[idx]).sum() / 1e12)}
    if led is not None:
        out.update({k: float(getattr(led, k)) / 1e9 for k in ("external_supply_m3", "evaporation_m3", "overflow_to_ocean_m3",
                                                                "overflow_out_m3", "sublimation_m3", "residual_m3")})
    if CTX["seep"] is not None and "seep_rate" in CTX:
        out["seep_end_rate_km3_yr"] = float((CTX["seep_rate"][idx] * frac * hy.area_m2[idx]).sum() / 1e9)
        out["seep_summary"] = CTX.get("seep_summary")
    if CTX["calls"]:
        out["bypass_last_call"] = CTX["calls"][-1]
        out["bypass_max_abs_conservation"] = max(abs(c["runoff_conservation"]) for c in CTX["calls"])
    return out


def dump(world, path: Path) -> None:
    h = world.hydrology_cache
    hy = h.hypsometry
    pts = np.asarray(h.points, float)
    pts = pts / np.linalg.norm(pts, axis=1, keepdims=True)
    glacier = np.zeros(len(pts), bool) if hy.glacier_mask is None else np.asarray(hy.glacier_mask, bool)
    np.savez_compressed(path, points=pts, ocean=np.asarray(h.is_ocean, bool), lake_depth=np.asarray(h.lake_depth, float),
                        hyps_z=np.asarray(hy.elevation, float) - world.sea_level_m, relief=np.asarray(hy.relief_m, float),
                        area_m2=np.asarray(hy.area_m2, float), glacier=glacier, neighbor_idx=np.asarray(h.neighbor_idx))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--arm", required=True)
    ap.add_argument("--save", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--steps", type=int, default=STEPS)
    ap.add_argument("--dump", action="store_true")
    args = ap.parse_args()
    parse_arm(args.arm)
    install()
    data = args.save.read_bytes()
    world = persistence.load_world_bytes(data)
    world.simulate_plate_movement = False
    world.lake_step_years = 100.0
    world.lake_stop_mode = "exhaust"
    rows = []
    t0 = time.perf_counter()
    for step in range(1, args.steps + 1):
        world_mod.step_world(world, STEP_YEARS)
        if step not in CHECKPOINTS:
            continue
        m = probe_arms.metrics(world)
        m.update(lake_budget(world))
        m["step"] = step
        rows.append(m)
        print(args.arm, step, round(m["land_lake_area_mkm2"], 3), m["bodies_land"], round(m["wet_area_hyps_mkm2"], 3),
              round(m["volume_km3_total"]), round(time.perf_counter() - t0), "s", flush=True)
    args.out.mkdir(parents=True, exist_ok=True)
    name = args.arm.replace(":", "_").replace("+", "__")
    (args.out / f"{name}.json").write_text(json.dumps({"arm": args.arm, "save_sha256": hashlib.sha256(data).hexdigest(),
                                                       "step_years": STEP_YEARS, "seconds": round(time.perf_counter() - t0, 1),
                                                       "checkpoints": rows}, indent=1, default=float) + "\n")
    if args.dump:
        dump(world, args.out / f"{name}_state.npz")


if __name__ == "__main__":
    main()
