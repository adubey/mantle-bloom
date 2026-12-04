"""Try composite cratons, ocean-margin microplates and full synthetic world generation (#1135).

Run from the repo root after checking the compute budget. Run the baseline arm from an
isolated origin/main checkout with this script copied into its bin/debug directory.

    backend/.venv/bin/python bin/debug/probe_earthlike_generation.py \
        --variant margins --seeds 7 11 2024 --step-years 500000 --out /tmp/margins.json
    backend/.venv/bin/python bin/debug/probe_earthlike_generation.py \
        --variant margins --seeds 7 11 2024 --ocean-gap-km 300 \
        --continent-count-range 6 10 --min-emergent-share 0.45 \
        --step-years 500000 --out /tmp/margins-abc.json

The experiment uses the production world generator and stepper, with scoped overrides
for the layout. Synthetic relief is explicit. The normalized Euler poles are an offline
estimate in rad/yr.
"""

from __future__ import annotations

import argparse
import heapq
import json
import subprocess
import sys
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

import numpy as np
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from app import boundary, continent_layout, cratons, lithosphere_plate, mantle, plate_partition, synthetic_relief, torque  # noqa: E402
from app.elevation_lines import (  # noqa: E402
    NODE_DENSITY_CHOICES,
    PLANET_RADIUS_KM,
    effective_is_continental_from_codes,
    line_spacing_rad,
)
from app.hydroclimate import eustasy  # noqa: E402
from app.plates import DEFAULT_LAND_FRACTION  # noqa: E402
from app.world import generate_world, step_world  # noqa: E402
from earth_boundary_shares import wq  # noqa: E402
from render_craton_map import render  # noqa: E402

# The PB2002 microplate class is below 1 million km² (#995). Try the upper end first so
# each trial plate spans enough cells at density 1. The host retains the normal cell floor.
MICROPLATE_TARGETS_KM2 = (900_000, 850_000, 800_000, 750_000, 700_000, 650_000)
MICROPLATE_MIN_CELLS = 24
MICROPLATE_MIN_SEPARATION_KM = 1_200.0
EARTH_RMS_CM_PER_YR = 4.39  # NNR-MORVEL56, Argus et al. (2011), Table 1.


def grow_patch(lat, seed, eligible, target_km2):
    """Grow a connected patch of host ocean, in order of distance from the margin seed."""
    pending = [(0.0, seed)]
    seen = {seed}
    cells = []
    area = 0.0
    while pending and area < target_km2:
        _, cell = heapq.heappop(pending)
        cells.append(cell)
        area += lat.area_km2[cell]
        for neighbour in lat.adj_neighbours[lat.adj_offsets[cell]:lat.adj_offsets[cell + 1]]:
            if eligible[neighbour] and neighbour not in seen:
                seen.add(neighbour)
                heapq.heappush(pending, (1.0 - float(lat.xyz[seed] @ lat.xyz[neighbour]), int(neighbour)))
    return np.asarray(cells), area


def add_margin_plates(partition, lat, continent, node_density, rng):
    """Carve small oceanic plates out of existing margins while keeping both sides connected."""
    labels = partition.plate.copy()
    sites = list(partition.sites)
    original_count = len(sites)
    floor = plate_partition.node_floor(node_density)
    min_cells = int(np.ceil(MICROPLATE_MIN_CELLS * node_density))
    ocean = continent < 0
    rows, cols = lat.adj_rows, lat.adj_neighbours
    edge = labels[rows] != labels[cols]
    seeds = np.unique(rows[edge & ocean[rows]])
    spacing_cosine = np.cos(MICROPLATE_MIN_SEPARATION_KM / PLANET_RADIUS_KM)
    for target in MICROPLATE_TARGETS_KM2:
        for seed in rng.permutation(seeds)[:100]:
            host = labels[seed]
            if host >= original_count or any(lat.xyz[seed] @ site > spacing_cosine for site in sites[original_count:]):
                continue
            host_mask = labels == host
            # Preserve the host's frame seed even if the refinement put it near its edge.
            eligible = host_mask & ocean
            host_site = int(lat.tree.query(sites[host])[1])
            eligible[host_site] = False
            if not eligible[seed]:
                continue
            cells, area = grow_patch(lat, int(seed), eligible, target)
            if area < target or len(cells) < min_cells or np.count_nonzero(host_mask) - len(cells) < floor:
                continue
            labels[cells] = len(sites)
            if plate_partition.label_components(lat, labels) == len(sites) + 1:
                sites.append(lat.xyz[seed])
                break
            labels[cells] = host
    return replace(partition, plate=labels, sites=np.asarray(sites))


@contextmanager
def layout_trial(variant, seed, craton_share, args_config=None):
    """Capture the generated lattice and scope the experimental knobs to generation."""
    layouts = []
    ocean_gap_km = getattr(args_config, "ocean_gap_km", 0.0)
    continent_count_range = getattr(args_config, "continent_count_range", None)
    min_emergent_share = getattr(args_config, "min_emergent_share", 0.0)
    base_partition = plate_partition.partition_plates_with_fallback
    base_layout = lithosphere_plate.cratons_first_layout
    base_build_geography = continent_layout.build_geography
    base_target_elevation = synthetic_relief._target_elevation

    def build_geography(*args, **kwargs):
        return base_build_geography(*args, **kwargs, min_continent_gap_km=ocean_gap_km)

    def target_elevation(*args, **kwargs):
        return base_target_elevation(*args, **kwargs, min_emergent_share=min_emergent_share)

    def partition(rng, lat, num_plates, continent, core, belt, node_density, land):
        result = base_partition(rng, lat, num_plates, continent, core, belt, node_density, land)
        return add_margin_plates(result, lat, continent, node_density, np.random.default_rng(seed))

    def capture(*args, **kwargs):
        setup = base_layout(*args, **kwargs)
        layouts.append(setup.layout)
        return setup

    with ExitStack() as stack:
        if variant != "baseline":
            stack.enter_context(patch.object(continent_layout, "CONTINENT_SIZE_CONCENTRATION", 12.0))
            stack.enter_context(patch.object(continent_layout, "CRATON_CLUSTER_CONCENTRATION", 2.0))
        if craton_share is not None:
            stack.enter_context(patch.object(continent_layout, "CRATON_SHARE_OF_CONTINENT", craton_share))
        if ocean_gap_km > 0.0:
            stack.enter_context(patch.object(continent_layout, "build_geography", build_geography))
        if continent_count_range is not None:
            stack.enter_context(patch.object(continent_layout, "CONTINENT_COUNT_RANGE", tuple(continent_count_range)))
        if min_emergent_share > 0.0:
            stack.enter_context(patch.object(synthetic_relief, "_target_elevation", target_elevation))
        if variant == "margins":
            stack.enter_context(patch.object(plate_partition, "partition_plates_with_fallback", partition))
        stack.enter_context(patch.object(lithosphere_plate, "cratons_first_layout", capture))
        yield layouts


def component_summary(lattice, mask):
    indices = np.flatnonzero(mask)
    if not len(indices):
        areas = np.zeros(0)
    else:
        count, labels = connected_components(lattice.graph()[indices][:, indices], directed=False)
        areas = np.bincount(labels, weights=lattice.area_km2[indices], minlength=count)
    areas = np.sort(areas)[::-1]
    return {
        "areas_million_km2": (areas / 1e6).tolist(),
        "count_at_least_1_million_km2": int(np.count_nonzero(areas >= 1e6)),
        "count_at_least_5_million_km2": int(np.count_nonzero(areas >= 5e6)),
        "largest_share": float(areas[0] / areas.sum()) if len(areas) else 0.0,
    }


def geography_measures(layout):
    area = layout.lattice.area_km2
    actual_continent_areas = np.bincount(
        layout.continent[layout.is_continental], weights=area[layout.is_continental],
        minlength=len(layout.continent_area_km2),
    )
    continents = actual_continent_areas[actual_continent_areas > 0]
    cratons = np.bincount(layout.core[layout.is_core], weights=area[layout.is_core])
    cratons = np.sort(cratons[cratons > 0])[::-1]
    block_ids = np.unique(layout.continent[layout.is_continental])
    interblock_distances = []
    for i, continent_id in enumerate(block_ids):
        own = layout.continent == continent_id
        for other_id in block_ids[i + 1:]:
            other = layout.continent == other_id
            distance = continent_layout._nearest_km(layout.lattice.xyz[own], layout.lattice.xyz[other])
            interblock_distances.append({
                "continent_ids": [int(continent_id), int(other_id)],
                "minimum_crust_distance_km": float(np.min(distance)),
            })
    return {
        "continent_area_sorted_million_km2": (np.sort(continents)[::-1] / 1e6).tolist(),
        "continent_count": int(np.count_nonzero(continents)),
        "represented_continent_count": int(np.count_nonzero(continents)),
        "requested_continent_count": getattr(layout, "requested_continent_count", None),
        "placed_continent_count": len(layout.continent_area_km2),
        "continent_area_targets_million_km2": (layout.continent_area_km2 / 1e6).tolist(),
        "continent_area_actual_million_km2": (actual_continent_areas / 1e6).tolist(),
        "continent_area_shortfall_million_km2": (
            np.maximum(0.0, layout.continent_area_km2 - actual_continent_areas) / 1e6
        ).tolist(),
        "minimum_interblock_crust_distances": interblock_distances,
        "continental_crust_components": component_summary(layout.lattice, layout.is_continental),
        "preliminary_land_components": component_summary(layout.lattice, layout.land),
        "craton_area_sorted_million_km2": (cratons / 1e6).tolist(),
        "layout_craton_share_of_continental_area": float(cratons.sum() / continents.sum()),
        "layout_belt_share_of_continental_area": float(area[layout.belt].sum() / continents.sum()),
        "top_three_craton_share": float(cratons[:3].sum() / cratons.sum()) if len(cratons) else None,
    }


def motion_geometry(world):
    plates = [p for p in world.plates if p.node_count()]
    areas, tensors = [], []
    for plate in plates:
        xyz = plate.all_points_and_elevation()[0]
        weights = plate.node_areas_m2()
        area = weights.sum()
        areas.append(area)
        tensors.append(area * np.eye(3) - (xyz.T * weights) @ xyz)
    return plates, np.asarray(areas), np.asarray(tensors)


def summarize_speeds(omegas, areas, tensors):
    energy = np.einsum("pi,pij,pj->p", omegas, tensors, omegas).clip(min=0.0)
    speeds = mantle.rad_per_yr_to_cm_per_yr(np.sqrt(energy / areas))
    return speeds, float(mantle.rad_per_yr_to_cm_per_yr(np.sqrt(energy.sum() / areas.sum())))


def no_net_rotation(omegas, tensors):
    """Remove the common rotation that best fits the area-weighted surface velocities."""
    spin = np.linalg.solve(tensors.sum(axis=0), np.einsum("pij,pj->i", tensors, omegas))
    return omegas - spin


def boundary_measures(world, plates, omegas):
    """Measure both kinematics and the native slab classifier at the supplied motions."""
    spacing = line_spacing_rad(world.node_density)
    reach = torque.boundary_force_reach_rad(spacing)
    cache = world.boundary_search_cache
    forms = torque.force_forms(world)
    speeds, lengths, shares = [], [], {}
    positive_pull_shares = {}
    near_zero_normal_m = sliding_m = positive_pull_m = 0.0
    for plate in plates:
        neighbours = cache.neighbours(plate, plates, reach)
        inputs = torque.gather_boundary_force_inputs(plate, neighbours, spacing, reach, cache)
        torque.apply_force_forms(world, plate, neighbours, inputs, forms)
        band = (inputs.dist_to_neighbor <= reach) & (inputs.neighbor_plate_id >= 0)
        if not band.any():
            continue
        for other in neighbours:
            inputs.neighbor_omega[inputs.neighbor_plate_id == other.plate_id] = omegas[other.plate_id]
        omega = omegas[plate.plate_id]
        relative = np.cross(omega - inputs.neighbor_omega[band], inputs.own_points[band])
        speeds.append(mantle.rad_per_yr_to_cm_per_yr(np.linalg.norm(relative, axis=-1)))
        directions = inputs.direction_to_neighbor[band]
        normal = np.sum(relative * directions, axis=-1)
        sliding = np.linalg.norm(relative - normal[:, None] * directions, axis=-1)
        # Reuse the real mask without persisting either experimental omega or its neighbours.
        with patch.object(plate, "_omega", omega):
            pulled = torque.subducting_boundary_mask(plate, inputs, reach)
            positive_pull = torque.pulling_nodes(plate, inputs, pulled)
        length = torque.boundary_node_length_m(inputs, spacing)
        band_length = length[band]
        lengths.append(band_length)
        near_zero_normal_m += band_length[np.abs(normal) < boundary.TRANSFORM_RATE_THRESHOLD].sum()
        sliding_m += band_length[sliding > np.abs(normal)].sum()
        own_band_m = band_length.sum()
        own_positive_pull_m = length[band & positive_pull].sum()
        positive_pull_m += own_positive_pull_m
        positive_pull_shares[plate.plate_id] = float(own_positive_pull_m / own_band_m)
        shares[plate.plate_id] = float(length[band & pulled].sum() / own_band_m)
    speed = np.concatenate(speeds) if speeds else np.empty(0)
    weights = np.concatenate(lengths) if lengths else np.empty(0)
    total = weights.sum()
    return {
        "median_relative_boundary_cm_per_yr": float(np.median(speed)) if speeds else None,
        "length_weighted_median_relative_boundary_cm_per_yr": wq(speed, weights, 0.5) if total else None,
        "length_share_abs_normal_under_1_cm_per_yr": float(near_zero_normal_m / total) if total else None,
        "length_share_sliding_exceeds_normal": float(sliding_m / total) if total else None,
        "median_pulled_share": float(np.median(list(shares.values()))) if shares else None,
        "plates_under_5pct_pulled": sum(value < 0.05 for value in shares.values()),
        "pulled_share_by_plate": shares,
        "length_share_with_positive_pull": float(positive_pull_m / total) if total else None,
        "positive_pull_share_by_plate": positive_pull_shares,
    }


def sample(world, layout, min_emergent_share=0.0):
    solved = torque.solve_plates_quasistatic(world)
    plates, areas, tensors = motion_geometry(world)
    ids = [p.plate_id for p in plates]
    raw = np.array([solved[i] for i in ids])
    nnr = no_net_rotation(raw, tensors)
    speeds, rms = summarize_speeds(nnr, areas, tensors)
    _, raw_rms = summarize_speeds(raw, areas, tensors)
    scale = EARTH_RMS_CM_PER_YR / rms if rms > 0 else 1.0
    estimate = dict(zip(ids, nnr * scale))
    return {
        "age_myr": world.elapsed_years / 1e6,
        "steps": world.steps_taken,
        "raw_global_rms_cm_per_yr": raw_rms,
        "nnr_global_rms_cm_per_yr": rms,
        "estimate_scale": scale,
        "estimated_rms_quantiles_cm_per_yr": np.quantile(speeds * scale, [0.1, 0.5, 0.9]).tolist(),
        "raw_boundaries": boundary_measures(world, plates, solved),
        "estimated_boundaries": boundary_measures(world, plates, estimate),
        "surface_water": generated_surface(world, layout, min_emergent_share),
        "plates": [
            {"id": i, "cells": p.node_count(), "area_million_km2": a / 1e12,
             "estimated_nnr_rms_cm_per_yr": v, "estimated_nnr_omega_rad_per_yr": estimate[i].tolist()}
            for i, p, a, v in zip(ids, plates, areas, speeds * scale)
        ],
    }


def world_surface_fields(world, layout):
    """Project live plates to territory cells, taking the upper surface at overlaps."""
    world_elevation = np.full(layout.lattice.size, -np.inf)
    surface_plate = np.full(layout.lattice.size, -1, dtype=np.int64)
    covered = np.zeros(layout.lattice.size, dtype=bool)
    for plate in world.plates:
        if not plate.node_count():
            continue
        owned = plate.contains_batch(layout.lattice.xyz)
        if not np.any(owned):
            continue
        points = plate.all_points_and_elevation()[0]
        elevation = plate.collect("elevation")
        owned_indices = np.flatnonzero(owned)
        nearest = cKDTree(points).query(layout.lattice.xyz[owned], workers=-1)[1]
        higher = elevation[nearest] > world_elevation[owned_indices]
        higher_indices = owned_indices[higher]
        world_elevation[higher_indices] = elevation[nearest[higher]]
        surface_plate[higher_indices] = plate.plate_id
        covered |= owned
    # Plate territories can leave narrow gaps after rotation; use nearest live nodes only
    # in uncovered cells, never to dilate one plate across another's territory.
    uncovered = np.flatnonzero(~covered)
    if len(uncovered):
        pieces = [(plate, plate.all_points_and_elevation()[0], plate.collect("elevation"))
                  for plate in world.plates if plate.node_count()]
        points = np.concatenate([piece[1] for piece in pieces])
        elevation = np.concatenate([piece[2] for piece in pieces])
        plate_ids = np.concatenate([np.full(len(piece[2]), piece[0].plate_id, dtype=np.int64) for piece in pieces])
        nearest = cKDTree(points).query(layout.lattice.xyz[uncovered], workers=-1)[1]
        world_elevation[uncovered] = elevation[nearest]
        surface_plate[uncovered] = plate_ids[nearest]
    return world_elevation > world.sea_level_m, surface_plate


def generated_surface(world, layout, min_emergent_share=0.0):
    """Summarize the generated land, ocean, synthetic terrain, and water bootstrap."""
    plates = [plate for plate in world.plates if plate.node_count()]
    points = np.concatenate([plate.all_points_and_elevation()[0] for plate in plates])
    elevation = np.concatenate([plate.collect("elevation") for plate in plates])
    areas = np.concatenate([plate.node_areas_m2() for plate in plates])
    continental = np.concatenate([
        effective_is_continental_from_codes(plate.collect("crust_type_code"), plate.crust_type == "continental")
        for plate in plates
    ])
    craton = np.concatenate([plate.collect("craton_crust_m") > 0.0 for plate in plates])
    belt = np.concatenate([cratons.belt_mask(plate, world.elapsed_years) for plate in plates])
    land = elevation > world.sea_level_m
    lake_depth = np.concatenate([plate.collect("lake_depth") for plate in plates])
    lake_ice = np.concatenate([plate.collect("lake_ice_m") for plate in plates])
    glacier_depth = np.concatenate([plate.collect("glacier_depth") for plate in plates])
    channel_depth = np.concatenate([plate.collect("channel_depth") for plate in plates])
    river_water = np.concatenate([plate.collect("river_water_m") for plate in plates])
    lake_area = float(areas[lake_depth > 0.0].sum())
    accounting_areas = np.concatenate([plate.accounting_areas_m2(line_spacing_rad(world.node_density)) for plate in plates])
    ice_water_column = eustasy.ice_water_column_m(world)
    trapped_lake_liquid = np.where(lake_depth >= eustasy._LAKE_MIN_TRAPPED_DEPTH_M, lake_depth, 0.0)
    lake_ice_water = np.clip(lake_ice, 0.0, None)
    river_water = np.clip(river_water, 0.0, None)
    trapped_surface_water = eustasy.trapped_water_volume_m3(world)
    budget = float(world.ocean_water_volume_m3)
    reconstructed_budget = eustasy.water_volume_for_sea_level(world, world.sea_level_m) + eustasy.trapped_water_volume_m3(world)
    continent_id = layout.continent[layout.nearest(points)]
    layout_crust_area_km2 = np.bincount(
        layout.continent[layout.continent >= 0],
        weights=layout.lattice.area_km2[layout.continent >= 0],
        minlength=len(layout.continent_area_km2),
    )
    block_land_shares = None
    if world.elapsed_years == 0.0:
        block_land_shares = {}
        for continent in range(len(layout.continent_area_km2)):
            members = continental & (continent_id == continent)
            area = float(areas[members].sum())
            block_land_shares[str(continent)] = {
                "continental_area_m2": area,
                "dry_land_area_m2": float(areas[members & land].sum()),
                "dry_land_share": float(areas[members & land].sum() / area) if area > 0.0 else None,
                "meets_5_million_km2_floor_eligibility": bool(layout_crust_area_km2[continent] >= 5e6),
            }
    surface_land, surface_plate = world_surface_fields(world, layout)
    rows, cols = layout.lattice.adj_rows, layout.lattice.adj_neighbours
    boundary_edge = (surface_plate[rows] >= 0) & (surface_plate[cols] >= 0) & (surface_plate[rows] != surface_plate[cols])
    land_boundary_edge = boundary_edge & surface_land[rows] & surface_land[cols]
    coastal_boundary_edge = boundary_edge & (surface_land[rows] ^ surface_land[cols])
    edge_length = layout.lattice.adj_length_km
    boundary_length = float(edge_length[boundary_edge].sum())
    return {
        "surface_area_m2": float(areas.sum()),
        "continental_area_fraction": float(areas[continental].sum() / areas.sum()),
        "land_area_fraction": float(areas[land].sum() / areas.sum()),
        "land_on_oceanic_area_m2": float(areas[land & ~continental].sum()),
        "live_craton_area_fraction": float(areas[craton].sum() / areas.sum()),
        "live_belt_fraction_of_continental": float(areas[belt & continental].sum() / max(areas[continental].sum(), 1.0)),
        "dry_land_share_by_continent_at_generation": block_land_shares,
        "emergent_floor_applied_after_plate_partition": bool(min_emergent_share > 0.0),
        "dry_land_components": component_summary(layout.lattice, surface_land),
        "plate_boundary_length_share_land_on_both_sides": (
            float(edge_length[land_boundary_edge].sum() / boundary_length) if boundary_length > 0.0 else 0.0
        ),
        "coastal_plate_boundary_length_share": (
            float(edge_length[coastal_boundary_edge].sum() / boundary_length) if boundary_length > 0.0 else 0.0
        ),
        "land_elevation_m_q10_q50_q90": np.quantile(elevation[land] - world.sea_level_m, [0.1, 0.5, 0.9]).tolist(),
        "ocean_depth_m_q10_q50_q90": np.quantile(world.sea_level_m - elevation[~land], [0.1, 0.5, 0.9]).tolist(),
        "sea_level_m": float(world.sea_level_m),
        "ocean_water_budget_m3": budget,
        "eustasy_budget_reconstruction_delta_m3": float(reconstructed_budget - budget),
        "river_nodes_at_sample": int(np.count_nonzero(channel_depth > 0.0)),
        "lake_area_m2_at_sample": lake_area,
        "trapped_lake_liquid_m3_at_sample": float(np.dot(accounting_areas, trapped_lake_liquid)),
        "lake_ice_water_m3_at_sample": float(np.dot(accounting_areas, lake_ice_water)),
        "glacier_area_m2_at_sample": float(areas[glacier_depth > 0.0].sum()),
        "glacier_water_equivalent_m3_at_sample": float(np.dot(accounting_areas, ice_water_column)),
        "river_water_m3_at_sample": float(np.dot(accounting_areas, river_water)),
        "trapped_surface_water_m3_at_sample": trapped_surface_water,
        "trapped_water_breakdown_residual_m3_at_sample": float(
            np.dot(accounting_areas, trapped_lake_liquid + lake_ice_water + ice_water_column + river_water)
            - trapped_surface_water
        ),
        "land_water_ledger_residual_m3": (
            float(world.hydrology_cache.land_water_ledger.residual_m3)
            if world.hydrology_cache and world.hydrology_cache.land_water_ledger else None
        ),
        "glacier_water_ledger_residual_m3": (
            float(world.hydrology_cache.glacier_water_ledger.residual_m3)
            if world.hydrology_cache and world.hydrology_cache.glacier_water_ledger else None
        ),
    }


def run_seed(args, seed):
    start = perf_counter()
    with layout_trial(args.variant, seed, args.craton_share, args) as layouts:
        world = generate_world(seed, node_density=args.density, continental_fraction=args.continental_fraction,
                               land_fraction=DEFAULT_LAND_FRACTION, cratons_first=True, synthetic_relief=True)
    elapsed = perf_counter() - start
    if args.plates_only:
        world.simulate_climate_biomes = False
    layout, = layouts
    if args.maps:
        render(world, args.maps / f"{seed}-{args.variant}.png", 1000, None, f"Seed {seed} | {args.variant}",
               belt_at=lambda xyz: layout.belt[layout.nearest(xyz)])
    result = {
        "seed": seed,
        "generation_s": elapsed,
        "geography": geography_measures(layout),
        "synthetic_relief": True,
        "samples": [sample(world, layout, args.min_emergent_share)],
    }
    yield result
    for years in args.step_years:
        start = perf_counter()
        step_world(world, years)
        elapsed = perf_counter() - start
        result["samples"].append({"step_s": elapsed, **sample(world, layout, args.min_emergent_share)})
        yield result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variant", choices=("baseline", "cratons", "margins"), required=True)
    parser.add_argument("--seeds", nargs="+", type=int, required=True)
    parser.add_argument("--density", type=float, choices=NODE_DENSITY_CHOICES, default=1.0)
    parser.add_argument("--continental-fraction", type=float, help="override the continental-crust area target")
    parser.add_argument("--craton-share", type=float, help="override the craton share of continental crust")
    parser.add_argument("--ocean-gap-km", type=float, default=0.0, help="minimum diagnostic separation between continental crust blocks")
    parser.add_argument("--continent-count-range", nargs=2, type=int, metavar=("MIN", "MAX"), help="override the craton-layout continent count range")
    parser.add_argument("--min-emergent-share", type=float, default=0.0, help="minimum dry-land share on continental blocks of at least 5 million km²")
    parser.add_argument("--plates-only", action="store_true", help="turn off climate and biomes during steps")
    parser.add_argument("--step-years", nargs="+", type=float, default=[])
    parser.add_argument("--maps", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.ocean_gap_km < 0.0:
        parser.error("--ocean-gap-km must be nonnegative")
    if not 0.0 <= args.min_emergent_share <= 1.0:
        parser.error("--min-emergent-share must be between 0 and 1")
    if args.continent_count_range is not None and (args.continent_count_range[0] < 1 or args.continent_count_range[1] < args.continent_count_range[0]):
        parser.error("--continent-count-range must be positive and ordered")
    git_root = Path(__file__).resolve().parents[2]
    report = {"variant": args.variant, "density": args.density, "continental_fraction": args.continental_fraction,
              "craton_share": args.craton_share, "initial_land_fraction": DEFAULT_LAND_FRACTION,
              "synthetic_relief": True, "plates_only": args.plates_only,
              "git_sha": subprocess.run(
                  ["git", "rev-parse", "HEAD"], cwd=git_root,
                  capture_output=True, text=True, check=False,
              ).stdout.strip() or None,
              "git_dirty": bool(subprocess.run(
                  ["git", "status", "--porcelain"], cwd=git_root,
                  capture_output=True, text=True, check=False,
              ).stdout.strip()),
              "seed_validation_role": "unspecified; select a held-out cohort separately",
              "available_variant_controls": ["baseline", "cratons", "margins"],
              "hypotheses": {"ocean_gap_km": args.ocean_gap_km,
                             "continent_count_range": args.continent_count_range,
                             "min_emergent_share": args.min_emergent_share}, "worlds": []}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    for seed in args.seeds:
        report["worlds"].append(None)
        for result in run_seed(args, seed):
            report["worlds"][-1] = result
            args.out.write_text(json.dumps(report, indent=1, allow_nan=False) + "\n")
        print(f"{args.variant}: seed {seed} finished", flush=True)


if __name__ == "__main__":
    main()
