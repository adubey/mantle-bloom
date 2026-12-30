"""Diagnose the two settled ETOPO inputs from #1436 without editing the world on disk.

    backend/.venv/bin/python bin/debug/probe_cold_drainage.py run SETTLED.bloom \
        --ppm 400 --years 100 --arm control --out "$OUT"
    backend/.venv/bin/python bin/debug/probe_cold_drainage.py compare "$OUT"

Run both saves × 400/800 ppm × 100/250 years × control/ocean in fresh processes.
Use a private output directory. The first-step overflow network is large. See
analysis/issue1438 for the predeclared intervention, checks and attribution limits.
"""
import argparse
from contextlib import ExitStack
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from app import geometry, persistence, planet, plates
from app.hydroclimate import climate, eustasy, hydrology as h, ice_sheet, lakes, reservoir_run

SAVES = {
    4: "ff75a303ae9484dcc8b2e4659da56f0f64c2e9e17ca33f238a7c760ad8546bba",
    2: "b5d62db4676768e8ae3aae92021042356892771b8e168e447a9975d8b2bedcb0",
}
AREA = 3.6e14  # m², reporting scale only
KM3 = 1e9


def check(error, scale, label, tolerance=1e-9):
    if not abs(error) <= tolerance * max(scale, 1.0):
        raise ValueError(f"{label}: {error} on {scale}")


def volumes(ledger):
    return {key.removesuffix("_m3"): value / KM3 for key, value in asdict(ledger).items()}


def walk(start, edges, on_ice, warm, ocean, surface, neighbors):
    """A pit can start a cycle. Continue through its actual ground fallback (#1438)."""
    path, pits = [], {}
    node = int(start)
    while node >= 0:
        if node in path:
            return path + [node], pits, "cycle"
        path.append(node)
        if not on_ice[node]:
            return path, pits, "margin"
        if warm[node]:
            return path, pits, "thawed"
        rise = float(surface[neighbors[node]].min(initial=np.inf) - surface[node])
        if rise >= 0:
            pits[node] = "flat" if rise == 0 else "pit"
        if edges[node] < 0 and ocean[node]:
            return path, pits, "marine"
        node = int(edges[node])
    return path, pits, "missing"


def ice_paths(graph, source, mask, on_ice, targets, levels, years):
    bed, thickness, depth, warm, neighbors, ground, ocean, points = graph
    surface = bed + thickness
    edges = h._ice_surface_flow_target(surface, neighbors, depth, ground)
    nodes = np.flatnonzero(mask & (source > 0))
    lat, lon = np.degrees(geometry.xyz_to_latlon(points[nodes]))
    paths, cells = [], {}
    for i, y, x in zip(nodes, lat, lon, strict=True):
        path, pits, end = walk(i, edges, on_ice, warm, ocean, surface, neighbors)
        if end in ("marine", "margin") or any(np.isfinite(levels[path])):
            raise ValueError(f"unexpected resolved edge on {path}")
        paths.append(dict(node=int(i), lat=float(y), lon=float(x), path=path,
                          end=end, km3=float(source[i] * years / KM3)))
        for j in path:
            cells[j] = dict(warm=bool(warm[j]), surface=float(surface[j]),
                            lake_bed=float(bed[j] + depth[j]), ground=int(ground[j]),
                            edge=int(edges[j]), target=int(targets[j]), low=pits.get(j),
                            min_neighbor=float(surface[neighbors[j]].min()),
                            off_ice=int((~on_ice[neighbors[j]]).sum()))
    return paths, cells


def spill_gates(cells, flow_args, on_ice, levels):
    """Observe the opening spill decision before the final lake solve redirects outlets."""
    elevation, ocean, neighbors, offset, filled, spill, _ = flow_args
    for i, cell in cells.items():
        if not cell["low"]:
            continue
        j = int(spill[i])
        cell.update(filled=float(filled[i]) if np.isfinite(filled[i]) else None,
                    offset=float(offset[i]), spill=j, ocean=bool(ocean[i]),
                    min_ground=float(elevation[neighbors[i]].min()),
                    spill_on_ice=bool(on_ice[j]) if j >= 0 else None,
                    spill_resolved=bool(np.isfinite(levels[j])) if j >= 0 and on_ice[j] else None)


def partition(source, on_ice, targets, levels, diverted, route=h._route_glacier_water_to_margin):
    deposited = route(source, on_ice, targets, levels)
    mask = on_ice & ~np.isfinite(levels)
    # An upstream source with no finite route also deposits locally. Never sum
    # throughput along the rejected path or remove a resolved marine terminal.
    np.testing.assert_array_equal(targets[mask], -1)
    np.testing.assert_array_equal(deposited[mask], source[mask])
    tag = np.where(mask, deposited, 0.0)
    return deposited - tag if diverted else deposited, tag


def ground_path(node, ocean, targets):
    # The river sweep cuts every member of a cycle. Stop at the first such member.
    path = [node]
    while not ocean[node] and targets[node] >= 0:
        node = int(targets[node])
        if node in path:
            return path[:path.index(node) + 1]
        path.append(node)
    return path


def split_ledger(args, tag, total):
    """Attribute at the observed discharge. Recomputing Q changes residence times."""
    deposits, loss, points, elevation, ocean, targets, reach, q, years, owned = args

    def ledger(rates):
        return h._meltwater_source_ledger(
            rates, *args[1:], input_m3_per_yr=float(rates.sum()),
            ocean_source_m3_per_yr=float(rates[ocean].sum()),
        )

    tagged = ledger(tag)
    rest = ledger(deposits - tag)
    for name, value in asdict(total).items():
        check(getattr(tagged, name) + getattr(rest, name) - value, value, name)
    check(tagged.residual_m3, tagged.input_m3, "tag")
    zeros = np.zeros_like(tag)
    routed = h.route_river_reservoirs(points, elevation, ocean, targets, reach, zeros, tag,
                                      zeros, q, years, loss, loss)
    settled = routed.settled_meltwater_m3
    check(settled[owned & ~ocean].sum() - tagged.lake_supply_m3, tagged.input_m3, "lake tag")
    return volumes(tagged), settled * (owned & ~ocean), routed.cycle_settlement_m3.sum() / KM3


def receivers(lake_args, trace, settled):
    forest, elevation, opening, _, _, terrain = lake_args
    bodies = []
    for body in lakes.governing_bodies(forest, elevation, opening, terrain):
        idx = body.members
        supply = float(settled[idx].sum())
        if supply <= 0:
            continue
        outgoing = [t for t in trace.transfers if t.source_lake_id == body.lake_id]
        wet = idx[opening[idx] > 0]
        if terrain.glacier_mask is not None:
            wet = wet[~terrain.glacier_mask[wet]]
        levels = terrain.level_from_depth(opening[wet], wet)
        bodies.append(dict(
            rim_m=float(body.max_depth) if body.max_depth is not None else None,
            wet_levels_m=[float(levels.min()), float(levels.max())] if len(wet) else [],
            lake=int(body.lake_id), ice_only=bool(lakes._ice_only(body, terrain)),
            sinks=idx[settled[idx] > 0].tolist(), tagged=supply / KM3,
            external=float(trace.external_supply_m3[idx].sum()) / KM3,
            transfers=[[t.receiver_lake_id, t.target_node_idx, t.volume_m3 / KM3] for t in outgoing],
        ))
    check(sum(b["tagged"] for b in bodies) * KM3 - settled.sum(), settled.sum(), "lake handoff")
    return bodies


def audit(hydro, diverted, years):
    glacier, land = hydro.glacier_meltwater_ledger, hydro.land_water_ledger
    frozen, lake, river = hydro.glacier_water_ledger, hydro.lake_water_ledger, hydro.river_water_ledger
    ice = hydro.ice.ledger
    check(glacier.residual_m3 - diverted, glacier.input_m3, "glacier source")
    check(land.residual_m3 - diverted, land.rain_m3 + land.meltwater_m3, "land")
    check(frozen.residual_m3, frozen.opening_m3 + frozen.external_input_m3, "frozen")
    check(lake.residual_m3, lake.external_supply_m3, "lake")
    check(river.residual_m3, river.input_m3 + river.initial_storage_m3, "river")
    check(ice.residual_m3, ice.opening_m3 + ice.accumulation_m3, "ice", 1e-6)
    if ice.capped_nodes or ice_sheet.MARCH_LOG[-1]["marched_years"] != years:
        raise ValueError("clipping or incomplete march")
    return dict(glacier_error=glacier.residual_m3 - diverted, land_error=land.residual_m3 - diverted,
                ice_error=ice.residual_m3, river_error=river.residual_m3, lake_error=lake.residual_m3)


def save_network(file, call, control):
    points, elevation, ocean, targets, reach, _, overflow, _, q, years, _, loss = call.args
    network = dict(points=points, elevation=elevation, ocean=ocean, targets=targets, reach=reach,
                   q=q, years=years, loss=loss, radius=call.kwargs["planet_radius_m"])
    np.savez(file, overflow=overflow, **(network if control else {}))


def observe(solve, areas, years, control, network=None, inspect_step=None):
    graph = []
    original = h._glacier_water_targets

    def snapshot(*args, **kwargs):
        # A later lake-cap transfer can mutate these two inputs in place.
        graph.extend([args[0], args[1].copy(), args[2].copy(), *args[3:]])
        return original(*args, **kwargs)

    def handoff(*args):
        deposits, tag = partition(*args, diverted=not control)
        observed["tag"] = tag
        return deposits

    observed = {}
    with ExitStack() as stack:
        def watch(name, **kwargs):
            return stack.enter_context(patch.object(h, name, **(kwargs or {"wraps": getattr(h, name)})))

        stack.enter_context(patch.dict(os.environ, MANTLE_BLOOM_LAKE_LINEAGE_TRACE="1"))
        flow = watch("_compute_flow_direction")
        targets = watch("_glacier_water_targets", side_effect=snapshot)
        route = watch("_route_glacier_water_to_margin", side_effect=handoff)
        sources = watch("_meltwater_source_ledger")
        rain = watch("glacier_rain_partition_mm")
        lake = watch("_solve_lakes_self_consistent_temp")
        river = watch("route_river_reservoirs")
        hydro = solve()

    for spy in (flow, targets, route, rain, lake):
        spy.assert_called_once()
    if sources.call_count != 2 or river.call_count != 2:
        raise ValueError("expected glacier and snow ledgers, supply and overflow passes")
    glacier, = [c for c in sources.call_args_list if c.kwargs.get("input_m3_per_yr") is not None]
    source, on_ice, edges, levels = route.call_args.args
    mask = on_ice & ~np.isfinite(levels)
    tag = observed["tag"]
    volume = float(tag.sum() * years)
    check(volume - hydro.glacier_drainage.unresolved_m3, volume, "unresolved")
    diverted = 0.0 if control else volume
    row = audit(hydro, diverted, years)
    paths, cells = ice_paths(graph, source, mask, on_ice, edges, levels, years)
    if control and years == 100:
        spill_gates(cells, flow.call_args.args, on_ice, levels)
    rain_rate = h.glacier_rain_partition_mm(*rain.call_args.args, **rain.call_args.kwargs)[2] / 1000 * areas
    release = h.meltwater_m3_per_yr(hydro.ice.ice_release_depth_m, areas, years)
    np.testing.assert_allclose(source, rain_rate + release, rtol=1e-12)
    for item in paths:
        i = item["node"]
        item["ground_path"] = ground_path(i, glacier.args[4], glacier.args[5])
        item.update(rain=rain_rate[i] * years / KM3, release=release[i] * years / KM3)
    row.update(paths=paths, cells=cells, unresolved=volume / KM3, diverted=diverted / KM3,
               rain=rain_rate.sum() * years / KM3, release=release.sum() * years / KM3,
               glacier=volumes(hydro.glacier_meltwater_ledger), lake=volumes(hydro.lake_water_ledger),
               unlocated=hydro.river_water_ledger.unlocated_ocean_export_m3 / KM3)
    if network is not None:
        resolved = glacier.args[0] - tag if control else glacier.args[0]
        row["resolved_sha"] = hashlib.sha256(resolved.tobytes()).hexdigest()
        save_network(network, river.call_args, control)
        if control:
            budget, settled, cycles = split_ledger(glacier.args, tag, hydro.glacier_meltwater_ledger)
            row.update(tag=budget, cycle_km3=cycles,
                       receivers=receivers(lake.call_args.args, hydro.lake_solve_trace, settled))
    if inspect_step is not None:
        inspect_step(graph, route.call_args.args, glacier.args[0], lake.call_args.args, row)
    return hydro, row


def inventory(world, areas, total):
    readout = eustasy.water_inventory_readout(world)
    error = readout["water_inventory_residual_m3"]
    if readout["ocean_water_volume_m3"] != total or not abs(error / AREA) <= 0.01:
        raise ValueError("water inventory")
    ice = float(eustasy.ice_water_column_m(world) @ areas)
    return dict(level=world.sea_level_m, ice=ice / KM3, error_m=error / AREA,
                other=(readout["trapped_water_volume_m3"] - ice) / KM3,
                liquid=readout["liquid_ocean_water_volume_m3"] / KM3)


def run(args, inspect_step=None):
    data = args.save.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    density, = [d for d, expected in SAVES.items() if digest == expected]
    world = persistence.load_world_bytes(data)
    world.simulate_glacier_march = True
    world.glacier_step_years = args.years
    world.ice_age_period_years = 0.0
    world.atmosphere_mode = "composition"
    world.background_pressure_bar = planet.EARTH_BACKGROUND_PRESSURE_BAR
    world.co2_ppm = args.ppm
    cloud = plates.gather_node_positions(world.plates)
    _, areas = eustasy.hypsometry(world)
    total = world.ocean_water_volume_m3
    eustasy.update_sea_level(world, partial_fill=True)
    opening = inventory(world, areas, total)
    fields = climate.compute_climate(world, *climate.grid_dimensions(world.climate_density),
                                     node_cloud=cloud, moisture_warm_start=False)
    climate_hash = hashlib.sha256()
    for values in (fields.air_temperature_c, fields.land_temperature_c, fields.ocean_temperature_c,
                   fields.precipitation_mm):
        climate_hash.update(values.tobytes())
    args.out.mkdir(parents=True, exist_ok=True)
    name = args.out / f"{density}-{args.years}-{args.ppm}-{args.arm}"
    steps = []
    stop = args.years if args.arm == "candidates" else 1000
    for year in range(args.years, stop + 1, args.years):
        hydro, row = observe(
            lambda: reservoir_run._solve_hydrology(world, cloud, fields, args.years),
            areas, args.years, args.arm != "ocean", None if steps else name.with_suffix(".npz"), inspect_step,
        )
        reservoir_run.commit_hydrology_state(world, cloud[1], hydro)
        world.hydrology_cache = hydro  # Carry basal heat as in #1436.
        eustasy.update_sea_level(world, partial_fill=True)
        steps.append(dict(year=year, **row, **inventory(world, areas, total)))
    result = dict(sha256=digest, climate=climate_hash.hexdigest(), ppm=args.ppm, years=args.years, arm=args.arm, opening=opening,
                  tolerance_m=eustasy.solver_tolerance_m3(world) / AREA, steps=steps)
    name.with_suffix(".json").write_text(json.dumps(result, allow_nan=False) + "\n")
    return result


def replay_overflow(net, rate):
    """Use the control overflow pass, including its credit for unowned land sinks."""
    zeros = np.zeros_like(rate)
    ocean, years = net["ocean"], float(net["years"])
    routed = h.route_river_reservoirs(
        net["points"], net["elevation"], ocean, net["targets"], net["reach"], zeros,
        rate, zeros, net["q"], years, net["loss"], net["loss"], planet_radius_m=float(net["radius"]),
    )
    h._deliver_unowned_river_overflow_to_ocean(routed, ocean)
    ledger = routed.ledger
    direct = rate[ocean].sum() * years
    check(ledger.residual_m3, ledger.input_m3, "overflow")
    return dict(input=rate.sum() * years / KM3, storage=ledger.final_storage_m3 / KM3,
                loss=ledger.evaporation_m3 / KM3, unlocated=ledger.unlocated_ocean_export_m3 / KM3,
                ocean=(ledger.ocean_export_m3 + direct) / KM3)


def ice_only_export(net, bodies):
    """Only propagate a tag past a lake with no storage, one exit and complete pass-through."""
    rate = np.zeros_like(net["overflow"])
    for body in bodies:
        if not body["ice_only"]:
            continue
        (receiver, node, volume), = body["transfers"]
        if receiver is not None or node < 0:
            raise ValueError("expected direct overflow from ice-only receiver")
        check(volume - body["external"], volume, "ice-only throughflow")
        rate[node] += body["tagged"] * KM3 / net["years"]
    if np.any(rate > net["overflow"] * (1 + 1e-9)):
        raise ValueError("tag exceeds observed overflow")
    return replay_overflow(net, rate)


def overflow_delta(net, alternative):
    change = net["overflow"] - alternative
    return {sign: replay_overflow(net, np.maximum(0, factor * change))
            for sign, factor in (("increase", 1), ("decrease", -1))}


def handoff_delta(directory, stem, control, ocean):
    if control["resolved_sha"] != ocean["resolved_sha"] or control["paths"] != ocean["paths"]:
        raise ValueError(f"{stem} different first-step sources or resolved deposits")
    lake = {k: v - ocean["lake"][k] for k, v in control["lake"].items()}
    with np.load(directory / f"{stem}-control.npz") as net, np.load(directory / f"{stem}-ocean.npz") as alt:
        overflow = overflow_delta(net, alt["overflow"])
        tagged = ice_only_export(net, control["receivers"])
    check(lake["overflow_out"] - overflow["increase"]["input"] + overflow["decrease"]["input"],
          control["unresolved"], "signed overflow")
    return dict(lake=lake, overflow=overflow, ice_only=tagged, unlocated=control["unlocated"] - ocean["unlocated"])


def read_run(directory, density, years, ppm, arm):
    """Verify each file independently, as both arms could be mislabeled (#1442)."""
    path = directory / f"{density}-{years}-{ppm}-{arm}.json"
    data = json.loads(path.read_text())
    if (data["sha256"], data["ppm"], data["years"], data["arm"]) != (SAVES[density], ppm, years, arm):
        raise ValueError(f"capture labels disagree with {path.name}")
    return data


def load_pair(directory, density, years, ppm):
    stem = f"{density}-{years}-{ppm}"
    runs = []
    for arm in ("control", "ocean"):
        data = read_run(directory, density, years, ppm, arm)
        if [s["year"] for s in data["steps"]] != list(range(years, 1001, years)):
            raise ValueError("missing checkpoint")
        runs.append(data)
    if runs[0]["climate"] != runs[1]["climate"]:
        raise ValueError(f"{stem} different forcing")
    a, b = (r["steps"][0] for r in runs)
    delta = handoff_delta(directory, stem, a, b)
    return runs, delta


def verify_control(run, directory):
    """Check the #1436 archive at its recorded precision, before interpreting any gap."""
    years, ppm = run["years"], run["ppm"]
    old = json.loads((directory / f"run-{years}-{ppm}.json").read_text())
    if old["sha256"] != run["sha256"]:
        raise ValueError("different reference input")
    for new, ref in zip([run["opening"], *run["steps"]], [old["opening"], *old["steps"]], strict=True):
        for key, other, digits in (("level", "level_m", 5), ("ice", "ice_we_km3", 2),
                                   ("other", "other_km3", 2), ("liquid", "ocean_km3", 2)):
            if round(new[key], digits) != ref[other]:
                raise ValueError(f"control {key} at {ref.get('year', 0)}: {new[key]} vs {ref[other]}")
        if "year" in ref and (new["year"] != ref["year"]
                              or round(new["unresolved"], 3) != ref["unresolved_drainage_km3"]):
            raise ValueError(f"control drainage at {ref['year']}")
    if years == 100:
        before = json.loads((directory / f"diagnostic-{ppm}.json").read_text())
        for path, node in zip(run["steps"][0]["paths"], before["nodes"], strict=True):
            if path["node"] != node["index"]:
                raise ValueError("different source index")
            check(path["km3"] - node["km3"], node["km3"], "source volume")


def check_paths(steps, reference):
    """Fail visibly if a later interval no longer fits the five-pit finding."""
    sources = {p["node"] for p in reference["paths"]}
    pits = {i for i, c in reference["cells"].items() if c["low"] == "pit"}
    for step in steps:
        cells = step["cells"]
        if {p["node"] for p in step["paths"]} != sources:
            raise ValueError("unresolved sources changed")
        if any(c["warm"] or c["low"] == "flat" for c in cells.values()):
            raise ValueError("unexpected thawed or flat cell")
        if any(p["end"] != "missing" for p in step["paths"]):
            raise ValueError("unexpected ice path ending")
        if {str(p["path"][-1]) for p in step["paths"]} != pits:
            raise ValueError("path terminals changed")
        if {i for i, c in cells.items() if c["low"] == "pit"} != pits:
            raise ValueError("surface pits changed")


def first_interval(step):
    return {key: step[key] for key in ("rain", "release", "glacier", "tag", "cycle_km3",
                                       "paths", "cells", "receivers")}


def max_errors(run):
    return {name: max(abs(s[name]) for s in run["steps"]) for name in
            ("glacier_error", "land_error", "lake_error", "river_error", "ice_error")}


def compare(directory, reference=None):
    for_grid = {}
    for density in SAVES:
        reference_step = None
        for years in (100, 250):
            cold, cold_delta = load_pair(directory, density, years, 400)
            warm, warm_delta = load_pair(directory, density, years, 800)
            if reference:
                for control in (cold[0], warm[0]):
                    verify_control(control, reference if density == 4 else reference / "d2")
            runs = cold + warm
            reference_step = reference_step or cold[0]["steps"][0]
            for run_data in runs:
                check_paths(run_data["steps"], reference_step)
            opening = cold[0]["opening"]
            if any(r["opening"] != opening for r in runs):
                raise ValueError("different openings")
            rows = []
            for steps in zip(*(r["steps"] for r in runs), strict=True):
                a, b, c, d = [s["level"] for s in steps]
                rows.append(dict(year=steps[0]["year"], control=c-a, ocean=d-b, effect=(d-b)-(c-a),
                                 drift=a-opening["level"], errors=[s["error_m"] for s in steps],
                                 levels=[a, b, c, d], ice=[s["ice"] for s in steps],
                                 other=[s["other"] for s in steps],
                                 lake_liquid_change=[s["lake"]["storage_change"] for s in steps]))
            for_grid[f"{density}-{years}"] = dict(
                save_sha256=SAVES[density], reference_engine="a6e1970341a531a999729157b77635303e7490d2",
                max_errors_m3=[max_errors(r) for r in runs],
                opening=opening, tolerance=cold[0]["tolerance_m"], checkpoints=rows,
                handoff=[cold_delta, warm_delta],
                first_controls=[first_interval(r["steps"][0]) for r in (cold[0], warm[0])],
                cumulative_km3=[sum(s["unresolved"] for s in r["steps"]) for r in runs],
            )
    return for_grid


def compact(report):
    """One record per line for review. The 250-year repeats retain the source budgets."""
    rows = []
    for grid, data in report.items():
        def add(kind, **values):
            rows.append(json.dumps(dict(grid=grid, kind=kind, **values), allow_nan=False))

        add("summary", **{k: v for k, v in data.items() if k not in ("first_controls", "handoff", "checkpoints")})
        for checkpoint in data["checkpoints"]:
            add("checkpoint", **checkpoint)
        for ppm, first, delta in zip((400, 800), data["first_controls"], data["handoff"], strict=True):
            add("budget", ppm=ppm, **{k: v for k, v in first.items() if k not in ("cells", "paths")})
            add("handoff", ppm=ppm, **delta)
            if grid.endswith("-100"):
                for path in first["paths"]:
                    add("source", ppm=ppm, **path, **first["cells"][str(path["node"])])
    return "[\n" + ",\n".join(rows) + "\n]"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="cmd", required=True)
    replay = commands.add_parser("run")
    replay.add_argument("save", type=Path)
    replay.add_argument("--ppm", type=int, choices=(400, 800), required=True)
    replay.add_argument("--years", type=int, choices=(100, 250), required=True)
    replay.add_argument("--arm", choices=("control", "ocean"), required=True)
    replay.add_argument("--out", type=Path, required=True)
    report = commands.add_parser("compare")
    report.add_argument("directory", type=Path)
    report.add_argument("--compact", action="store_true", help="write the checked-in evidence format")
    report.add_argument("--reference", type=Path, help="optional #1436 control archive including d2/")
    args = parser.parse_args()
    if args.cmd == "run":
        # Preserve the #1438 control and diversion after #1442.
        with patch.object(h, "_fill_cold_depressions", return_value=None):
            run(args)
    else:
        data = compare(args.directory, args.reference)
        print(compact(data) if args.compact else json.dumps(data, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
