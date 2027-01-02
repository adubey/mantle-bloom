"""Generation-time relief and drainage seeded from the world's initial tectonic state.

The first plate-motion prediction is deliberately read-only: it gives generation a plausible
convergent-boundary map without advancing the tectonic clock. The resulting terrain then gets
one short climate/hydrology bootstrap so saved worlds already have a routed river graph.
"""

from __future__ import annotations

import numpy as np
from collections.abc import Sequence
from typing import Any, Protocol


class InitialTerrainHost(Protocol):
    """Minimum host surface read/updated by initial terrain and drainage setup."""

    climate_density: float
    hydrology_cache: Any
    hydrology_cache_step: int
    node_density: float
    plates: Sequence[Any]
    sea_level_m: float
    seed: int
    steps_taken: int

from . import geometry, lithosphere, noise, planet, torque, trace
from .elevation_lines import effective_is_continental_from_codes, line_spacing_rad
from .hydroclimate import biomes, climate, hydrology
from .plates import PLANET_RADIUS_KM, collect_all_elevation, gather_node_positions
from .hydroclimate.erosion import MAX_CHANNEL_DEPTH_M, climate_grid_indices, glacier_bed_temperature


INITIAL_GLACIER_DEPTH_M = 150.0
INITIAL_GLACIER_MIN_ELEVATION_M = 2_500.0
INITIAL_GLACIER_MAX_TEMPERATURE_C = -3.0
# The drainage history the generated terrain stands for, in the bootstrap's breach budget and
# basin filling (`hydrology.compute_hydrology`'s `history_years`). One long step's worth: the
# saves we measured drain like Earth after a single 1 Myr step, while the zero-duration
# bootstrap left 50-65% of unfrozen land draining to closed sinks (#218).
INITIAL_DRAINAGE_HISTORY_YEARS = 1_000_000.0
OROGEN_SEARCH_RADIUS_KM = 250.0
OROGEN_SECTION_LENGTH_KM = 1_000.0
OROGEN_MAX_RELIEF_M = 3_200.0
OROGEN_WIDTH_KM = 65.0
OROGEN_OFFSET_SIGMA_KM = 90.0
OROGEN_MAX_OFFSET_KM = 200.0
OROGEN_CRATON_SCALE_M = 2_000.0
OROGEN_MIN_BOUNDARY_SAMPLES = 6
OROGEN_MAX_STRAIGHTNESS_RESIDUAL_KM = 100.0
CHANNEL_LINEAR_LIMIT_KM = 400.0
CHANNEL_TURN_LIMIT_DEG = 10.0
LOWLAND_RELIEF_AMPLITUDE_M = 225.0
LOWLAND_RELIEF_BASE_FREQUENCY = 40.0
LOWLAND_RELIEF_OCTAVES = 3
LOWLAND_RELIEF_COAST_FADE_M = 400.0
LOWLAND_RELIEF_FULL_STRENGTH_TO_M = 1_400.0
LOWLAND_RELIEF_FADE_TO_M = 5_000.0


def apply_lowland_spherical_relief(world: InitialTerrainHost) -> None:
    """Add one deterministic, lowland-tapered spherical relief field to generated land.

    The field is shared across plates and keyed independently from every other world RNG
    stream. It changes only initially dry continental nodes, fades out at coasts and above
    5 km, and is backed by crustal thickness through the isostatic helper.
    """
    relief_noise = noise.SphereNoise(
        np.random.default_rng((world.seed, 0x4C4F5752)),
        octaves=LOWLAND_RELIEF_OCTAVES,
        base_freq=LOWLAND_RELIEF_BASE_FREQUENCY,
    )
    for plate in world.plates:
        points, elevation = plate.all_points_and_elevation()
        if not len(points):
            continue
        continental = effective_is_continental_from_codes(
            plate.collect("crust_type_code"), plate.crust_type == "continental"
        )
        land = continental & (elevation > world.sea_level_m)
        if not np.any(land):
            continue

        gain = _lowland_relief_gain(elevation, world.sea_level_m, relief_noise.sample(points), land)
        changed = land & (gain != 0.0)
        if not np.any(changed):
            continue
        hc, new_elevation = lithosphere.back_elevation_gain_fields(
            elevation,
            plate.collect("crustal_thickness_m"),
            plate.collect("mantle_lithosphere_thickness_m"),
            plate.collect("crust_type_code"),
            plate.crust_type,
            gain,
            changed,
            gravity_m_s2=planet.gravity_m_s2(world),
        )
        plate.set_fields_on_plate(crustal_thickness_m=hc, elevation=new_elevation)


def _smoothstep(value: np.ndarray) -> np.ndarray:
    """Cubic [0, 1] taper with zero slope at both ends."""
    return value * value * (3.0 - 2.0 * value)


def _lowland_relief_gain(
    elevation: np.ndarray, sea_level_m: float, noise_sample: np.ndarray, eligible: np.ndarray
) -> np.ndarray:
    coast_fraction = np.clip((elevation - sea_level_m) / LOWLAND_RELIEF_COAST_FADE_M, 0.0, 1.0)
    coast_taper = _smoothstep(coast_fraction)
    highland_fraction = np.clip(
        (elevation - LOWLAND_RELIEF_FULL_STRENGTH_TO_M)
        / (LOWLAND_RELIEF_FADE_TO_M - LOWLAND_RELIEF_FULL_STRENGTH_TO_M),
        0.0,
        1.0,
    )
    highland_taper = 1.0 - _smoothstep(highland_fraction)
    taper = np.clip(coast_taper * highland_taper, 0.0, 1.0)
    gain = LOWLAND_RELIEF_AMPLITUDE_M * noise_sample * taper
    # Keep every initially dry cell dry. The isostatic helper applies the corresponding
    # crustal-thickness change and preserves any pre-existing elevation/isostasy offset.
    return np.where(eligible, np.maximum(gain, sea_level_m + 1e-6 - elevation), 0.0)


def apply_predicted_orogens(world: InitialTerrainHost) -> None:
    """Seed narrow, high ridges on weak land beside initially converging contacts."""
    spacing = line_spacing_rad(world.node_density)
    radius_km = planet.radius_km(world)
    reach = OROGEN_SEARCH_RADIUS_KM / radius_km
    predicted = torque.solve_plates_quasistatic(world)
    relief_by_plate = {
        plate.plate_id: np.zeros(len(plate.cell_keys), dtype=float) for plate in world.plates
    }
    plate_by_id = {plate.plate_id: plate for plate in world.plates}
    for plate in world.plates:
        points, elevation = plate.all_points_and_elevation()
        if not len(points):
            continue
        neighbours = plate.get_neighbours(world.plates, threshold_rad=reach)
        inputs = torque.gather_boundary_force_inputs(plate, neighbours, spacing, reach)
        if not neighbours:
            continue
        closing = torque.closing_rate_under(predicted, plate, neighbours, inputs)
        continental = effective_is_continental_from_codes(
            inputs.own_crust_type_codes, plate.crust_type == "continental"
        )
        own_craton = plate.collect("craton_crust_m")
        candidates = (
            (inputs.dist_to_neighbor <= reach)
            & (closing > torque.BOUNDARY_TRANSFORM_RATE_M_PER_S)
            & continental
            & (elevation > world.sea_level_m)
            & (inputs.neighbor_plate_id >= 0)
            & (inputs.neighbor_node_index >= 0)
        )
        for neighbour_id in np.unique(inputs.neighbor_plate_id[candidates]):
            # Visit each contact once; the lower id supplies the boundary samples.
            if plate.plate_id >= int(neighbour_id):
                continue
            neighbour = plate_by_id[int(neighbour_id)]
            neighbour_points, neighbour_elevation = neighbour.all_points_and_elevation()
            neighbour_craton = neighbour.collect("craton_crust_m")
            neighbour_continental = effective_is_continental_from_codes(
                neighbour.collect("crust_type_code"), neighbour.crust_type == "continental"
            )
            pair_mask = candidates & (inputs.neighbor_plate_id == neighbour_id)
            own_indices = np.flatnonzero(pair_mask)
            other_indices = inputs.neighbor_node_index[own_indices]
            land_contact = (
                (neighbour_elevation[other_indices] > world.sea_level_m)
                & neighbour_continental[other_indices]
            )
            own_indices = own_indices[land_contact]
            other_indices = other_indices[land_contact]
            if len(own_indices) < OROGEN_MIN_BOUNDARY_SAMPLES:
                continue

            boundary_xyz = geometry.normalize(points[own_indices] + neighbour_points[other_indices])
            mean_craton_own = float(np.mean(own_craton[own_indices]))
            mean_craton_other = float(np.mean(neighbour_craton[other_indices]))
            use_own = mean_craton_own <= mean_craton_other
            weak_plate = plate if use_own else neighbour
            weak_points = points[own_indices] if use_own else neighbour_points[other_indices]
            weak_craton_m = mean_craton_own if use_own else mean_craton_other
            seed_key = (world.seed, plate.plate_id, neighbour.plate_id, 0x4F524F)
            rng = np.random.default_rng(seed_key)
            ridge = _initial_ridge(
                boundary_xyz, weak_points, rng, closing[own_indices], weak_craton_m,
                planet_radius_km=radius_km,
            )
            if ridge is None:
                continue
            origin_xyz, center_xy, tangent, normal, half_length_km, peak_m = ridge
            target_points, target_elevation = weak_plate.all_points_and_elevation()
            xy = _local_xy(origin_xyz, target_points, radius_km) - center_xy
            along = xy @ tangent
            across = xy @ normal
            beyond = np.maximum(np.abs(along) - half_length_km, 0.0)
            distance = np.hypot(across, beyond)
            land = target_elevation > world.sea_level_m
            gain = peak_m * np.exp(-0.5 * (distance / OROGEN_WIDTH_KM) ** 2)
            gain *= np.clip((half_length_km + OROGEN_WIDTH_KM - np.abs(along)) / OROGEN_WIDTH_KM, 0.0, 1.0)
            gain = np.where(land, gain, 0.0)
            relief_by_plate[weak_plate.plate_id] = np.maximum(relief_by_plate[weak_plate.plate_id], gain)

    for plate in world.plates:
        gain = relief_by_plate[plate.plate_id]
        if not np.any(gain > 0.0):
            continue
        points, elevation = plate.all_points_and_elevation()
        hc, elevation = lithosphere.back_elevation_gain_fields(
            elevation,
            plate.collect("crustal_thickness_m"),
            plate.collect("mantle_lithosphere_thickness_m"),
            plate.collect("crust_type_code"),
            plate.crust_type,
            gain,
            gain > 0.0,
            gravity_m_s2=planet.gravity_m_s2(world),
        )
        plate.set_fields_on_plate(crustal_thickness_m=hc, elevation=elevation)


def _local_xy(
    origin_xyz: np.ndarray, points_xyz: np.ndarray, planet_radius_km: float = PLANET_RADIUS_KM,
) -> np.ndarray:
    east, north = geometry.local_tangent_basis(origin_xyz)
    return geometry.azimuthal_equidistant_forward(origin_xyz, east, north, points_xyz) * float(planet_radius_km)


def _initial_ridge(
    boundary_xyz, weak_points, rng, closing_rates, weak_craton_m,
    planet_radius_km: float = PLANET_RADIUS_KM,
):
    """Fit a straight contact section, then offset and rotate its narrow ridge trace."""
    origin_xyz = geometry.normalize(boundary_xyz.mean(axis=0))
    boundary_xy = _local_xy(origin_xyz, boundary_xyz, planet_radius_km)
    weak_xy = _local_xy(origin_xyz, weak_points, planet_radius_km)
    centered = boundary_xy - boundary_xy.mean(axis=0)
    _, _, axes = np.linalg.svd(centered, full_matrices=False)
    principal = axes[0]
    projection = boundary_xy @ principal
    section_length = min(OROGEN_SECTION_LENGTH_KM, float(np.ptp(projection)))
    if section_length <= 0.0:
        return None
    best = None
    starts = np.linspace(float(projection.min()), float(projection.max() - section_length), 7)
    for start in starts:
        selected = (projection >= start) & (projection <= start + section_length)
        if np.count_nonzero(selected) < OROGEN_MIN_BOUNDARY_SAMPLES:
            continue
        section = boundary_xy[selected]
        center = section.mean(axis=0)
        _, _, local_axes = np.linalg.svd(section - center, full_matrices=False)
        tangent = local_axes[0]
        normal = np.array([-tangent[1], tangent[0]])
        residual = float(np.sqrt(np.mean(((section - center) @ normal) ** 2)))
        score = residual - min(np.count_nonzero(selected), 30) * 0.25
        if best is None or score < best[0]:
            best = (score, center, tangent, normal, section)
    if best is None:
        return None
    residual, center, tangent, normal, section = best
    if residual > OROGEN_MAX_STRAIGHTNESS_RESIDUAL_KM:
        return None
    half_length = min(OROGEN_SECTION_LENGTH_KM / 2.0, float(np.ptp(section @ tangent)) / 2.0)
    if half_length < 100.0:
        return None
    weak_direction = weak_xy.mean(axis=0) - boundary_xy.mean(axis=0)
    if np.dot(weak_direction, normal) < 0.0:
        normal = -normal
    offset = min(abs(float(rng.normal(0.0, OROGEN_OFFSET_SIGMA_KM))), OROGEN_MAX_OFFSET_KM)
    center = center + normal * offset
    angle = np.radians(float(rng.uniform(2.0, 10.0)) * rng.choice([-1.0, 1.0]))
    cosine, sine = np.cos(angle), np.sin(angle)
    tangent = np.array([cosine * tangent[0] - sine * tangent[1], sine * tangent[0] + cosine * tangent[1]])
    normal = np.array([-tangent[1], tangent[0]])
    if np.dot(weak_direction, normal) < 0.0:
        normal = -normal
    speed = float(np.clip(np.mean(closing_rates) / (5.0 * torque.BOUNDARY_TRANSFORM_RATE_M_PER_S), 0.25, 1.0))
    craton_factor = float(np.exp(-max(0.0, weak_craton_m) / OROGEN_CRATON_SCALE_M))
    return origin_xyz, center, tangent, normal, half_length, OROGEN_MAX_RELIEF_M * speed * craton_factor


def _turn_angle_deg(previous: np.ndarray, current: np.ndarray, following: np.ndarray) -> float:
    incoming = geometry.normalize(current - np.dot(previous, current) * current)
    outgoing = geometry.normalize(following - np.dot(following, current) * current)
    return float(np.degrees(np.arccos(np.clip(np.dot(incoming, outgoing), -1.0, 1.0))))


def _reject_long_straight_channel_nodes(
    fields: hydrology.HydrologyFields, planet_radius_km: float = PLANET_RADIUS_KM,
) -> np.ndarray:
    """Return river nodes in any route that stays nearly straight for over 400 km."""
    river = fields.is_river.copy()
    flow = fields.flow_target
    upstream_count = np.zeros(len(river), dtype=np.int32)
    sources = np.flatnonzero(river & (flow >= 0))
    np.add.at(upstream_count, flow[sources], 1)
    heads = np.flatnonzero(river & (upstream_count == 0))
    rejected = np.zeros(len(river), dtype=bool)
    for head in heads:
        path = [int(head)]
        seen = {int(head)}
        node = int(head)
        while flow[node] >= 0:
            node = int(flow[node])
            if node in seen or not river[node]:
                break
            path.append(node)
            seen.add(node)
        if len(path) < 4:
            continue
        run_start = 0
        run_distance = 0.0
        for i in range(1, len(path) - 1):
            prev, cur, nxt = (fields.points[path[j]] for j in (i - 1, i, i + 1))
            angle = _turn_angle_deg(prev, cur, nxt)
            edge_km = float(geometry.angular_distance(cur, nxt) * float(planet_radius_km))
            if angle <= CHANNEL_TURN_LIMIT_DEG:
                run_distance += edge_km
                if run_distance > CHANNEL_LINEAR_LIMIT_KM:
                    rejected[path[run_start : i + 2]] = True
            else:
                run_start = i
                run_distance = 0.0
    return rejected


def reset_bootstrap_channels(world: InitialTerrainHost) -> None:
    """Zero the channel depth, width and breach notch a previous bootstrap wrote, so a second
    bootstrap on changed terrain solves from a fresh state and does not read the first
    solve's cuts as persisted history (which would zero its own new cut and re-close a
    passage the first solve had opened)."""
    for plate in world.plates:
        count = len(plate.cell_keys)
        plate.set_fields_on_plate(
            channel_depth=np.zeros(count), channel_width=np.zeros(count),
            breach_notch_depth_m=np.zeros(count),
        )


@trace.traced("Seeding rivers and glaciers", trace.SEEDING, user=True)
def initialize_river_channels(world: InitialTerrainHost, *, supplied_ice: bool = False) -> None:
    """Run one zero-duration routing bootstrap, then seed only curved river channels."""
    node_cloud = gather_node_positions(world.plates)
    climate_fields = climate.compute_climate(
        world, *climate.grid_dimensions(world.climate_density), node_cloud=node_cloud
    )
    points, plates_in_order = node_cloud
    rows, cols = climate_grid_indices(points, *climate_fields.precipitation_mm.shape)
    precipitation = climate_fields.precipitation_mm[rows, cols]
    elevation = collect_all_elevation(plates_in_order)
    temperature = np.where(
        elevation <= world.sea_level_m,
        climate_fields.ocean_temperature_c[rows, cols],
        climate_fields.air_temperature_c[rows, cols],
    )
    glacier_air = glacier_bed_temperature(climate_fields, rows, cols, elevation)
    # A measured zero is meaningful, even on a cold summit (#1485).
    initial_ice = (
        (not supplied_ice)
        & (elevation >= INITIAL_GLACIER_MIN_ELEVATION_M)
        & (glacier_air <= INITIAL_GLACIER_MAX_TEMPERATURE_C)
        & (elevation > world.sea_level_m)
    )
    # The initial ice draws on the existing water store. Only non-default
    # inventories need this affordability check (a dry world cannot pay).
    if float(getattr(world, "water_inventory_multiplier", 1.0)) != 1.0 and np.any(initial_ice):
        from .hydroclimate import eustasy
        from .plates import collect_all_accounting_areas_m2

        areas = collect_all_accounting_areas_m2(plates_in_order, line_spacing_rad(world.node_density))
        ice_water_m3 = float(
            np.dot(
                areas[initial_ice],
                np.full(int(initial_ice.sum()), INITIAL_GLACIER_DEPTH_M * eustasy._ICE_WATER_EQUIVALENT),
            )
        )
        budget = max(float(getattr(world, "ocean_water_volume_m3", 0.0) or 0.0), 0.0)
        if ice_water_m3 > budget:
            initial_ice = np.zeros_like(initial_ice)
    offset = 0
    for plate in plates_in_order:
        count = len(plate.cell_keys)
        plate.set_fields_on_plate(
            glacier_depth=np.where(
                initial_ice[offset : offset + count], INITIAL_GLACIER_DEPTH_M,
                plate.collect("glacier_depth"),
            )
        )
        offset += count
    forcing = climate.forcing_for_fields(world, climate_fields)
    seasonal = biomes.seasonal_temp_amplitude(
        climate_fields.lat_deg[rows], biomes.grid_continentality(climate_fields.is_ocean)[rows, cols],
        forcing.effective_axial_tilt_deg,
        **forcing.seasonal_kwargs("land"),
    )
    fields = hydrology.compute_hydrology(
        world, precipitation, temperature, 0.0, node_cloud=node_cloud,
        seasonal_amplitude_at_nodes=seasonal, history_years=INITIAL_DRAINAGE_HISTORY_YEARS,
        preserve_inventory=supplied_ice, glacier_temperature_at_nodes=glacier_air,
        ocean_temperature_at_nodes=climate_fields.ocean_temperature_c[rows, cols],
    )
    discharge = fields.discharge_m3_s if fields.discharge_m3_s is not None else np.zeros(len(points))
    rejected_straight = _reject_long_straight_channel_nodes(fields, planet.radius_km(world))
    fields.is_river[rejected_straight] = False
    climate.publish_climate(world, climate_fields)
    world.hydrology_cache = fields
    world.hydrology_cache_step = world.steps_taken
    # The bootstrap's breach notches persist like a step's (erosion.py), so the first step's
    # passages still drain the pits the bootstrap cut through.
    notch = fields.breach_notch_m if len(fields.breach_notch_m) == len(points) else np.zeros(len(points))
    per_node = {
        "glacier_depth": fields.glacier_depth,
        "lake_depth": fields.lake_depth,
        "breach_notch_depth_m": np.where(fields.is_ocean, 0.0, np.clip(notch, 0.0, MAX_CHANNEL_DEPTH_M)),
    }
    eligible = fields.is_river
    if np.any(eligible):
        river_discharge = discharge[eligible]
        rank = np.zeros(len(points))
        order = np.argsort(river_discharge, kind="stable")
        rank[np.flatnonzero(eligible)[order]] = np.linspace(0.0, 1.0, len(order))
        per_node["channel_depth"] = np.where(eligible, 20.0 + 100.0 * rank**1.7, 0.0)
        per_node["channel_width"] = fields.channel_width = np.where(eligible, 80.0 + 1_200.0 * rank**1.4, 0.0)
    offset = 0
    for plate in plates_in_order:
        count = len(plate.cell_keys)
        plate.set_fields_on_plate(**{name: values[offset : offset + count] for name, values in per_node.items()})
        offset += count
