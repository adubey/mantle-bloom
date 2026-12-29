"""Compare #1442 spill rules on the #1438 graph, then audit actual margin delivery.

    backend/.venv/bin/python bin/debug/probe_cold_fallback.py candidates SETTLED.bloom \
        --ppm 400 --years 100 --control CONTROL --out OUT
    # Repeat with fixed in place of candidates. See analysis/issue1442 for the matrix.
    backend/.venv/bin/python bin/debug/probe_cold_fallback.py compare OUT --control CONTROL --reference ARCHIVE
"""
import argparse
import json
from pathlib import Path
from unittest.mock import patch

import numpy as np

import probe_cold_drainage as probe
from app.hydroclimate import hydrology as h, lakes


def trace(start, on_ice, marine, targets, levels):
    """Follow the actual edges through thawed beds, independently of routing order."""
    path = [int(start)]
    while on_ice[path[-1]]:
        node = path[-1]
        if not np.isfinite(levels[node]):
            raise ValueError(f"unresolved successor on {path}")
        dest = int(targets[node])
        if dest == -1 and marine[node]:
            break
        if not 0 <= dest < len(targets):
            raise ValueError(f"invalid terminal on {path}")
        if dest in path:
            raise ValueError(f"cycle on {path}")
        path.append(dest)
    return path


def audit_delivery(source, on_ice, targets, levels, marine, deposits):
    expected = np.where(on_ice & np.isfinite(levels), 0., source)
    nodes = np.flatnonzero(on_ice & np.isfinite(levels) & (source > 0))
    for node in nodes:
        path = trace(node, on_ice, marine, targets, levels)
        expected[path[-1]] += source[node]
    np.testing.assert_allclose(deposits, expected, rtol=1e-12)
    return len(nodes)


def basin_gate(body, elevation, opening, terrain, rim):
    if lakes._ice_only(body, terrain):
        return "covered", None
    exposed = body.members
    if terrain.glacier_mask is not None:
        exposed = exposed[~terrain.glacier_mask[exposed]]
    # The main pool is at the exposed floor. A perched wet cell above
    # the rim cannot open it. Reject ambiguous ties conservatively.
    floors = exposed[elevation[exposed] == elevation[exposed].min()]
    if np.any(opening[floors] <= 0):
        return "dry", None
    level = float(terrain.level_from_depth(opening[floors], floors).min())
    return ("full" if level >= rim else "below"), level


def basin_spills(pits, lake_args, on_ice, marine, targets, levels):
    forest, elevation, opening, _, _, terrain = lake_args
    rims, outlets, _ = lakes.compute_spill_routing(forest, elevation, opening, terrain)
    rows = {}
    for body in lakes.governing_bodies(forest, elevation, opening, terrain):
        for pit in pits.intersection(lakes.leaf_sinks(body)):
            rim, dest = float(rims[pit]), int(outlets[pit])
            state, level = basin_gate(body, elevation, opening, terrain, rim)
            drains = dest >= 0 and (not on_ice[dest] or np.isfinite(levels[dest]))
            path = [int(pit)] + trace(dest, on_ice, marine, targets, levels) if drains else []
            rows[pit] = dict(gate=state, opening_m=level, outlet=dest, path=path,
                             allowed=bool(drains and state in ("full", "covered")),
                             rise_m=float(rim - elevation[pit]) if np.isfinite(rim) else None)
    return rows


def compare_paths(row, lake_args, graph, route, marine, fill):
    bed, thickness, _, warm, neighbors = graph[:5]
    source, on_ice, targets, levels = route
    pits = {p["path"][-1] for p in row["paths"]}
    basins = basin_spills(pits, lake_args, on_ice, marine, targets, levels)
    surface = bed + thickness
    edges, height = targets.copy(), levels.copy()
    fill(surface, on_ice, warm, neighbors, edges, height)
    routes = {}
    for p in row["paths"]:
        i = p["node"]
        routes[i] = trace(i, on_ice, marine, edges, height) if np.isfinite(height[i]) else []
    row["candidates"] = {
        pit: dict(basin=basins[pit], rise_m=float(height[pit] - surface[pit]) if routes[pit] else None,
                  surface={p["node"]: routes[p["node"]] for p in row["paths"] if p["path"][-1] == pit})
        for pit in sorted(pits)
    }
    deposits = h._route_glacier_water_to_margin(source, on_ice, edges, height)
    audit_delivery(source, on_ice, edges, height, marine, deposits)


def run(args):
    # The first flood's outputs are a same-geometry control, even after
    # water feedback has changed the fixed arm's later ice geometry.
    fill = h._fill_cold_depressions
    fixed = args.arm == "fixed"
    original = []

    def observe_fill(surface, on_ice, warm, neighbors, targets, levels):
        if fixed:
            original.append((targets.copy(), levels.copy()))
            fill(surface, on_ice, warm, neighbors, targets, levels)

    def inspect_step(graph, route, deposits, lake_args, row):
        bed, thickness, depth, warm, neighbors, ground, ocean, _ = graph
        cold = h._ice_surface_flow_target(bed + thickness, neighbors, depth, ground)
        marine = ocean & ~warm & (cold < 0)
        if fixed:
            old, head = original.pop()
            keep = np.isfinite(head) | warm
            np.testing.assert_array_equal(route[2][keep], old[keep])
            np.testing.assert_array_equal(route[3][keep], head[keep])
            row["checked"] = audit_delivery(*route, marine, deposits)
        else:
            compare_paths(row, lake_args, graph, route, marine, fill)

    with patch.object(h, "_fill_cold_depressions", side_effect=observe_fill):
        result = probe.run(args, inspect_step)
    density, = [d for d, digest in probe.SAVES.items() if digest == result["sha256"]]
    control = read(args.control, density, args.years, args.ppm, "control")
    verify_pair(control, result)


def read(directory, density, years, ppm, arm):
    return json.loads((directory / f"{density}-{years}-{ppm}-{arm}.json").read_text())


def verify_pair(control, run):
    for name in ("sha256", "ppm", "years", "opening", "climate"):
        if run[name] != control[name]:
            raise ValueError(f"different {name}")
    if run["arm"] == "candidates":
        step = run["steps"][0]
        for key in ("year", "paths", "unresolved", "level", "resolved_sha", "glacier", "lake"):
            if step[key] != control["steps"][0][key]:
                raise ValueError(f"candidate control mismatch: {key}")


def checkpoint(steps, opening, year):
    if any(s["year"] != year for s in steps):
        raise ValueError(f"missing checkpoint at {year}")
    if any(s["unresolved"] or s["paths"] or not s["checked"] for s in steps[1::2]):
        raise ValueError(f"incomplete fixed delivery at {year}")
    a, b, c, d = [s["level"] for s in steps]
    return dict(year=year, unresolved_nodes=[len(s["paths"]) for s in steps],
                unresolved_km3=[s["unresolved"] for s in steps],
                audited_nodes=[s["checked"] for s in steps[1::2]],
                drift_m=[a-opening, b-opening], gap_m=[c-a, d-b],
                level_change_mm=[1000*(b-a), 1000*(d-c)], gap_change_mm=1000*((d-b)-(c-a)))


def compare(directory, control_dir, reference):
    report = {}
    for density, digest in probe.SAVES.items():
        for years in (100, 250):
            runs, candidates = [], {}
            for ppm in (400, 800):
                control = read(control_dir, density, years, ppm, "control")
                trial, fixed = [read(directory, density, years, ppm, arm) for arm in ("candidates", "fixed")]
                probe.verify_control(control, reference if density == 4 else reference / "d2")
                verify_pair(control, trial)
                verify_pair(control, fixed)
                candidates[ppm] = trial["steps"][0]["candidates"]
                runs.extend([control, fixed])
            opening = runs[0]["opening"]["level"]
            if any(run["sha256"] != digest or run["opening"]["level"] != opening for run in runs):
                raise ValueError("different start")
            rows = [checkpoint(steps, opening, year) for year, *steps in
                    zip(range(years, 1001, years), *(run["steps"] for run in runs), strict=True)]
            report[f"{density}-{years}"] = dict(
                opening_m=opening, tolerance_m=runs[0]["tolerance_m"], candidates=candidates, checkpoints=rows,
                max_errors_m3=[probe.max_errors(run) for run in runs],
                max_inventory_m=[max(abs(s["error_m"]) for s in run["steps"]) for run in runs],
                first_source_km3=[run["steps"][0]["glacier"] for run in runs],
            )
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("arm", choices=("candidates", "fixed", "compare"))
    parser.add_argument("save", type=Path)
    parser.add_argument("--control", type=Path, required=True)
    parser.add_argument("--reference", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--ppm", type=int, choices=(400, 800))
    parser.add_argument("--years", type=int, choices=(100, 250))
    args = parser.parse_args()
    if args.arm == "compare":
        print(json.dumps(compare(args.save, args.control, args.reference), allow_nan=False))
    else:
        run(args)


if __name__ == "__main__":
    main()
