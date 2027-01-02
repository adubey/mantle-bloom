"""Initial slab seeding at world generation (RFC 0023, Stage 1a; #1180, #1271).

Reuses the world's starting `contact_fronts` read-only (never re-calling `update_fronts` or
mutating `world.boundary_search_cache`), selects a concentrated set of non-diverging subduction
trenches up to `f_seed` of total front length (grouped into contiguous trench systems), marks
them mature (`C_0 = L_sink`), and back-fills each system's initial age `a_0` at `V_SEED_M_YR`:
- Slices above 660 km enter `world.slab_ribbons` with frozen per-segment geometry
  (`down_dip_length_m`, `dip_shallow_rad`, `dip_deep_rad`), respecting flat slabs.
- Slices straddling 660 km split conservatively by down-dip fraction so the ribbon ends at
  exact 660 km.
- Older slices enter `world.slab_inventory` at the 660 km horizontal projection (`x_660`) and
  their closed-form `slabs.sink_depth_m` depth, conservatively trimmed at 2,890 km (CMB).
- Slices already past 2,890 km are assimilated and excluded from `opening_balance_m3`.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from collections.abc import Sequence
from typing import Any, Protocol

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

from . import (
    contact_fronts,
    geometry,
    initial_rock_ages,
    lithosphere,
    mantle,
    rift_strength,
    slabs,
    terranes,
    torque,
)
from .elevation_lines import effective_is_continental_from_codes, line_spacing_rad
from .surface_fields import SURFACE_FIELDS


class SlabSeedingHost(Protocol):
    """Minimum host surface used by slab_seeding."""

    age_force_column: Any
    boundary_search_cache: Any
    contact_fronts: Any
    elapsed_years: float
    node_density: float
    plates: Sequence[Any]
    seed: int
    slab_inventory: Any
    slab_ledger: Any
    slab_ribbons: Any
    slab_step: int
    warmup_centres: Any


INITIAL_SLAB_STREAM = 2301
F_SEED_DEFAULT = 0.20
V_SEED_M_YR = 0.05  # 5 cm/yr
A0_MEDIAN_MYR = 66.0
A0_CLIP_MYR = (10.0, 200.0)


@dataclass
class _SideOceanicStats:
    has_oceanic: bool
    oceanic_area_m2: float
    b4b_age_yr: float
    mean_hm_m: float
    mean_force_hm_m: float
    mean_age_yr: float
    mean_plateau_m: float
    mean_arc_m: float
    is_continental_majority: bool


@dataclass
class _Candidate:
    front: contact_fronts.ContactFront
    downgoing_id: int
    overriding_id: int
    overriding_is_continental: bool
    closing_m_per_s: float
    rank_age_yr: float
    midpoint: np.ndarray
    upper_normal: np.ndarray
    side: _SideOceanicStats
    system_id: int = -1
    trace_pos: float = 0.0
    overriding_v_up_cm_per_yr: float = 0.0


def _plate_force_hm(world: SlabSeedingHost, plate, hm: np.ndarray, age_yr: np.ndarray) -> np.ndarray:
    if not getattr(world, "age_force_column", False):
        return hm
    params = rift_strength.RiftLineParams.with_overrides(getattr(world, "rift_line_params", {}))
    law = rift_strength.RiftLineParams(
        ocean_cooling_m_per_sqrt_myr=params.ocean_cooling_m_per_sqrt_myr,
        ocean_plate_thickness_m=params.ocean_plate_thickness_m,
    )
    return rift_strength.oceanic_strength_hm(plate.collect("crustal_thickness_m"), hm, age_yr, 0.0, law)


def _gather_plate_fields(world: SlabSeedingHost, plates_by_id: dict[int, object], spacing_rad: float) -> dict[int, dict]:
    sentinel = SURFACE_FIELDS["node_created_years"].sentinel
    out: dict[int, dict] = {}
    for pid, plate in plates_by_id.items():
        codes = plate.collect("crust_type_code")
        continental = effective_is_continental_from_codes(codes, plate.crust_type == "continental")
        areas = plate.accounting_areas_m2(spacing_rad)
        hm = plate.collect("mantle_lithosphere_thickness_m")
        created = plate.collect("node_created_years")
        age_yr = np.where(created == sentinel, math.nan, world.elapsed_years - created)
        force_hm = _plate_force_hm(world, plate, hm, age_yr)
        plateau, arc, _ = terranes.plate_tracers(plate)
        out[pid] = {
            "continental": continental,
            "areas": areas,
            "hm": hm,
            "force_hm": force_hm,
            "age_yr": age_yr,
            "plateau": plateau,
            "arc": arc,
        }
    return out


def _side_stats(fields: dict, mask: np.ndarray, plate_is_continental: bool) -> _SideOceanicStats:
    total_area = float(fields["areas"][mask].sum()) if np.any(mask) else 0.0
    cont_area = float(fields["areas"][mask & fields["continental"]].sum()) if np.any(mask) else 0.0
    is_cont_maj = (cont_area > 0.5 * total_area) if total_area > 0.0 else plate_is_continental

    ocn = mask & ~fields["continental"]
    if not np.any(ocn):
        return _SideOceanicStats(False, 0.0, math.inf, 0.0, 0.0, math.nan, 0.0, 0.0, is_cont_maj)

    w = fields["areas"][ocn]
    area = float(w.sum())
    if area <= 0.0:
        return _SideOceanicStats(False, 0.0, math.inf, 0.0, 0.0, math.nan, 0.0, 0.0, is_cont_maj)

    ages = fields["age_yr"][ocn]
    dated = np.isfinite(ages)
    dated_w = float(w[dated].sum()) if np.any(dated) else 0.0
    mean_age = float(np.dot(ages[dated], w[dated]) / dated_w) if dated_w > 0.0 else math.nan
    b4b_age = mean_age if math.isfinite(mean_age) else math.inf
    return _SideOceanicStats(
        has_oceanic=True,
        oceanic_area_m2=area,
        b4b_age_yr=b4b_age,
        mean_hm_m=float(np.dot(fields["hm"][ocn], w) / area),
        mean_force_hm_m=float(np.dot(fields["force_hm"][ocn], w) / area),
        mean_age_yr=mean_age,
        mean_plateau_m=float(np.dot(fields["plateau"][ocn], w) / area),
        mean_arc_m=float(np.dot(fields["arc"][ocn], w) / area),
        is_continental_majority=is_cont_maj,
    )


def _evaluate_candidate(
    front: contact_fronts.ContactFront,
    plates_by_id: dict[int, object],
    plate_fields: dict[int, dict],
    node_front_id: dict[int, np.ndarray],
    omegas: dict[int, np.ndarray],
    lower_id: int | None = None,
) -> _Candidate | None:
    """Evaluate one `ContactFront` as an initial-slab candidate (`None` if purely continental or diverging)."""
    a, b = front.plate_ids
    if a not in plates_by_id or b not in plates_by_id or a not in omegas or b not in omegas:
        return None
    plate_a, plate_b = plates_by_id[a], plates_by_id[b]
    midpoint = contact_fronts._front_world_midpoint(front, plate_a, plate_b)
    v_rel = np.cross(omegas[a] - omegas[b], midpoint)
    radius_m = float(getattr(plate_a, "planet_radius_m", lithosphere.PLANET_RADIUS_M))
    closing = float(np.dot(v_rel, front.normal)) * radius_m / torque.SECONDS_PER_YEAR
    if closing < -torque.BOUNDARY_TRANSFORM_RATE_M_PER_S:
        return None

    stats_a = _side_stats(plate_fields[a], node_front_id[a] == front.front_id, plate_a.crust_type == "continental")
    stats_b = _side_stats(plate_fields[b], node_front_id[b] == front.front_id, plate_b.crust_type == "continental")
    if not stats_a.has_oceanic and not stats_b.has_oceanic:
        return None

    if lower_id is not None:
        if lower_id not in (a, b) or not (stats_a if lower_id == a else stats_b).has_oceanic:
            return None
        pick_a = lower_id == a
    elif stats_a.has_oceanic and not stats_b.has_oceanic:
        pick_a = True
    elif stats_b.has_oceanic and not stats_a.has_oceanic:
        pick_a = False
    elif not math.isclose(stats_a.b4b_age_yr, stats_b.b4b_age_yr, rel_tol=1e-9, abs_tol=1.0):
        pick_a = stats_a.b4b_age_yr > stats_b.b4b_age_yr
    else:
        pick_a = stats_a.oceanic_area_m2 >= stats_b.oceanic_area_m2

    if pick_a:
        down_id, over_id, down_stats, over_stats = a, b, stats_a, stats_b
        upper_normal = front.normal.copy()
    else:
        down_id, over_id, down_stats, over_stats = b, a, stats_b, stats_a
        upper_normal = -front.normal.copy()

    rank_age = (
        down_stats.mean_age_yr
        if math.isfinite(down_stats.mean_age_yr)
        else initial_rock_ages.OCEANIC_MAX_AGE_YEARS
    )
    v_over = np.cross(omegas[over_id], midpoint) * radius_m
    v_up_cm_per_yr = float(np.dot(v_over, upper_normal)) * 100.0
    return _Candidate(
        front=front,
        downgoing_id=down_id,
        overriding_id=over_id,
        overriding_is_continental=over_stats.is_continental_majority,
        closing_m_per_s=closing,
        rank_age_yr=rank_age,
        midpoint=midpoint,
        upper_normal=upper_normal,
        side=down_stats,
        overriding_v_up_cm_per_yr=v_up_cm_per_yr,
    )


def _group_trench_systems(
    candidates: list[_Candidate],
    plates_by_id: dict[int, object],
    spacing_rad: float,
) -> list[list[_Candidate]]:
    """Group neighbouring candidates of the same plate pair into trench systems, ordered along each system's trace."""
    by_pair: dict[tuple[int, int], list[_Candidate]] = defaultdict(list)
    for c in candidates:
        by_pair[c.front.plate_ids].append(c)

    link_rad = contact_fronts.LINK_SPACINGS * spacing_rad
    systems: list[list[_Candidate]] = []
    for pair in sorted(by_pair):
        group = by_pair[pair]
        if len(group) == 1:
            group[0].system_id = len(systems)
            group[0].trace_pos = 0.0
            systems.append(group)
            continue

        plate_a, plate_b = plates_by_id[pair[0]], plates_by_id[pair[1]]
        pts_list, owner_list = [], []
        for idx, c in enumerate(group):
            pa = (
                geometry.to_world(plate_a.frame, c.front.side_a_points)
                if len(c.front.side_a_points)
                else np.empty((0, 3))
            )
            pb = (
                geometry.to_world(plate_b.frame, c.front.side_b_points)
                if len(c.front.side_b_points)
                else np.empty((0, 3))
            )
            pts = np.vstack([pa, pb]) if (len(pa) or len(pb)) else c.midpoint[None, :]
            pts_list.append(pts)
            owner_list.append(np.full(len(pts), idx, dtype=np.int64))

        all_pts = np.vstack(pts_list)
        all_owner = np.concatenate(owner_list)
        pairs_ij = cKDTree(all_pts).query_pairs(link_rad, output_type="ndarray")
        n = len(group)
        if len(pairs_ij):
            oa, ob = all_owner[pairs_ij[:, 0]], all_owner[pairs_ij[:, 1]]
            diff = oa != ob
            graph = coo_matrix((np.ones(int(np.count_nonzero(diff))), (oa[diff], ob[diff])), shape=(n, n))
        else:
            graph = coo_matrix((n, n))
        _, labels = connected_components(graph, directed=False)

        for lab in np.unique(labels):
            members = [group[i] for i in np.flatnonzero(labels == lab)]
            if len(members) > 1:
                mids = np.array([m.midpoint for m in members])
                centre = mids.mean(axis=0)
                up = centre / max(float(np.linalg.norm(centre)), 1e-30)
                flat = mids - np.outer(mids @ up, up)
                flat -= flat.mean(axis=0)
                _, vecs = np.linalg.eigh(flat.T @ flat)
                tangent = vecs[:, -1]
                for m, coord in zip(members, flat @ tangent):
                    m.trace_pos = float(coord)
                members.sort(key=lambda m: (m.trace_pos, m.front.front_id))
            sys_id = len(systems)
            for m in members:
                m.system_id = sys_id
            systems.append(members)
    return systems


def _select_systems(
    systems: list[list[_Candidate]],
    target_length_m: float,
    rng: np.random.Generator,
    is_premade_or_painted: bool,
) -> list[tuple[_Candidate, float]]:
    if target_length_m <= 0.0 or not systems:
        return []

    if is_premade_or_painted:
        ordered_cands = sorted(
            (c for s in systems for c in s),
            key=lambda c: (c.front.plate_ids[0], c.front.plate_ids[1], c.system_id, c.trace_pos, c.front.front_id),
        )
        key_of: dict[int, float] = {}
        for c in ordered_cands:
            u = max(float(rng.random()), 1e-15)
            w = c.front.length_m * max(c.closing_m_per_s, 0.0)
            # Use log(u) / w instead of u ** (1 / w) so small SI weights never underflow to 0 (#1273).
            key_of[c.front.front_id] = (math.log(u) / w) if w > 0.0 else -math.inf
        ranked_systems = sorted(
            systems,
            key=lambda s: (-max(key_of[c.front.front_id] for c in s), s[0].system_id),
        )
    else:
        ranked_systems = sorted(
            systems,
            key=lambda s: (
                -max(c.rank_age_yr * c.front.length_m for c in s),
                -max(c.closing_m_per_s for c in s),
                s[0].system_id,
            ),
        )

    a0_scale_yr = (A0_MEDIAN_MYR * 1e6) / math.log(2.0)
    a0_lo_yr, a0_hi_yr = A0_CLIP_MYR[0] * 1e6, A0_CLIP_MYR[1] * 1e6
    selected: list[tuple[_Candidate, float]] = []
    seeded_len = 0.0
    for sys_fronts in ranked_systems:
        a0_years = float(np.clip(rng.exponential(scale=a0_scale_yr), a0_lo_yr, a0_hi_yr))
        for cand in sys_fronts:
            selected.append((cand, a0_years))
            seeded_len += cand.front.length_m
            if seeded_len >= target_length_m:
                return selected
    return selected


def _append_lm_slice(
    inv_rows: dict[str, list],
    pos_660: np.ndarray,
    cand: _Candidate,
    t_lm_lo: float,
    t_lm_hi: float,
    total_vol: float,
    total_load: float,
    now_years: float,
    t_660_to_cmb: float,
    planet_radius_m: float = lithosphere.PLANET_RADIUS_M,
) -> float:
    """Book the non-assimilated portion of a lower-mantle slice spanning `[t_lm_lo, t_lm_hi]`
    since crossing 660 km, trimming conservatively at `Z_CMB_M`."""
    dt_lm = t_lm_hi - t_lm_lo
    if dt_lm <= 0.0 or t_lm_lo >= t_660_to_cmb:
        return 0.0
    keep_hi = min(t_lm_hi, t_660_to_cmb)
    frac_keep = (keep_hi - t_lm_lo) / dt_lm
    vol = total_vol * frac_keep
    load = total_load * frac_keep
    if vol <= 0.0 and load <= 0.0:
        return 0.0
    t_mid = 0.5 * (t_lm_lo + keep_hi)
    z_660 = slabs.Z_660_M * float(planet_radius_m) / lithosphere.PLANET_RADIUS_M
    depth_m = slabs.sink_depth_m(z_660, t_mid, planet_radius_m=planet_radius_m)
    inv_rows["position"].append(pos_660)
    inv_rows["depth_m"].append(depth_m)
    inv_rows["volume_m3"].append(vol)
    inv_rows["load_n"].append(load)
    inv_rows["age_years"].append(cand.side.mean_age_yr)
    inv_rows["placed_years"].append(now_years)
    inv_rows["placed_depth_m"].append(depth_m)
    inv_rows["origin"].append(slabs.ORIGIN_INITIAL)
    inv_rows["front_id"].append(cand.front.front_id)
    return vol


def _backfill_front(
    world: SlabSeedingHost,
    cand: _Candidate,
    a0_years: float,
    l_sink_m: float,
    ribbon_rows: list[slabs.SlabRibbon],
    inv_rows: dict[str, list],
) -> float:
    front = cand.front
    front.attached_side = cand.downgoing_id
    front.set_side_c(cand.downgoing_id, l_sink_m)
    front.set_side_c(cand.overriding_id, 0.0)
    now_years = float(world.elapsed_years)
    if cand.downgoing_id == front.plate_ids[0]:
        front.initial_slab_a = True
        front.onset_a_years = now_years
        front.last_consumption_a_years = now_years
    else:
        front.initial_slab_b = True
        front.onset_b_years = now_years
        front.last_consumption_b_years = now_years

    is_flat = cand.side.mean_plateau_m + cand.side.mean_arc_m > slabs.H_FLAT_M
    if is_flat:
        dip_s = dip_d = math.radians(slabs.DIP_FLAT_DEG)
    else:
        k_v = float(getattr(world, "slab_dip_kv", 0.0))
        dip_s, dip_d = slabs.compute_dips_rad(cand.overriding_is_continental, cand.overriding_v_up_cm_per_yr, k_v=k_v)
    sin_s, cos_s = math.sin(dip_s), math.cos(dip_s)
    sin_d, cos_d = math.sin(dip_d), math.cos(dip_d)
    radius_m = float(getattr(world, "planet_radius_km", lithosphere.PLANET_RADIUS_KM)) * 1000.0
    depth_scale = slabs.depth_scale(world)
    z_dip = slabs.Z_DIP_TRANSITION_M * depth_scale
    z_660 = slabs.z_660_m(world)
    t_660_to_cmb = slabs.lower_mantle_travel_time_years(
        z_660, slabs.z_cmb_m(world), planet_radius_m=radius_m,
    )

    g_drho = float(getattr(world, "surface_gravity_m_s2", lithosphere.GRAVITY_M_S2)) * (
        lithosphere.RHO_LITHOSPHERE_MANTLE - lithosphere.RHO_ASTHENOSPHERE
    )
    n_slices = max(1, int(math.ceil(a0_years / slabs.WINDOW_YEARS)))
    rib_fids, rib_win, rib_vol, rib_area, rib_load, rib_len, rib_dd = [], [], [], [], [], [], []
    opened_vol = 0.0
    # Track exact per-segment `(x, z)` using the same `z_top >= Z_DIP_TRANSITION_M` single-dip rule
    # as `slabs.walk_ribbon_geometry` so the seeded ribbon terminates at exact `Z_660_M`.
    x_cur = 0.0
    z_cur = 0.0
    crossed_660 = False
    t_660_yr = math.inf
    pos_660 = cand.midpoint

    for k in range(n_slices):
        t_lo = k * slabs.WINDOW_YEARS
        t_hi = min((k + 1) * slabs.WINDOW_YEARS, a0_years)
        dt_slice = t_hi - t_lo
        if dt_slice <= 0.0:
            continue
        seg_len = dt_slice * V_SEED_M_YR
        area_m2 = front.length_m * seg_len
        vol_m3 = cand.side.mean_hm_m * area_m2
        load_n = g_drho * max(cand.side.mean_force_hm_m, 0.0) * area_m2

        if crossed_660:
            opened_vol += _append_lm_slice(
                inv_rows, pos_660, cand, t_lo - t_660_yr, t_hi - t_660_yr, vol_m3, load_n,
                now_years, t_660_to_cmb, planet_radius_m=radius_m,
            )
            continue

        use_deep = z_cur >= z_dip
        sin_eff, cos_eff = (sin_d, cos_d) if use_deep else (sin_s, cos_s)
        z_next = z_cur + seg_len * sin_eff
        x_next = x_cur + seg_len * cos_eff
        if z_next <= z_660:
            rib_fids.append(front.front_id)
            rib_win.append(-(k + 1))
            rib_vol.append(vol_m3)
            rib_area.append(area_m2)
            rib_load.append(load_n)
            rib_len.append(seg_len)
            rib_dd.append(dip_d if use_deep else math.nan)
            opened_vol += vol_m3
            x_cur, z_cur = x_next, z_next
            if z_next == z_660:
                crossed_660 = True
                t_660_yr = t_hi
                pos_660 = slabs.project_along_great_circle(
                    cand.midpoint, cand.upper_normal, x_next, planet_radius_m=radius_m,
                )
        else:
            f_keep = (z_660 - z_cur) / (z_next - z_cur)
            f_drop = 1.0 - f_keep
            x_660_m = x_cur + f_keep * (x_next - x_cur)
            t_660_yr = t_lo + f_keep * dt_slice
            pos_660 = slabs.project_along_great_circle(
                cand.midpoint, cand.upper_normal, x_660_m, planet_radius_m=radius_m,
            )
            rib_fids.append(front.front_id)
            rib_win.append(-(k + 1))
            rib_vol.append(vol_m3 * f_keep)
            rib_area.append(area_m2 * f_keep)
            rib_load.append(load_n * f_keep)
            rib_len.append(seg_len * f_keep)
            rib_dd.append(dip_d if use_deep else math.nan)
            opened_vol += vol_m3 * f_keep
            opened_vol += _append_lm_slice(
                inv_rows, pos_660, cand, 0.0, t_hi - t_660_yr, vol_m3 * f_drop, load_n * f_drop,
                now_years, t_660_to_cmb, planet_radius_m=radius_m,
            )
            crossed_660 = True
            x_cur, z_cur = x_660_m, z_660

    if rib_fids:
        n_rib = len(rib_fids)
        ribbon_rows.append(
            slabs.SlabRibbon(
                front_id=np.array(rib_fids, dtype=np.int64),
                window=np.array(rib_win, dtype=np.int64),
                volume_m3=np.array(rib_vol, dtype=np.float64),
                area_m2=np.array(rib_area, dtype=np.float64),
                age_years=np.full(n_rib, cand.side.mean_age_yr, dtype=np.float64),
                load_n=np.array(rib_load, dtype=np.float64),
                plateau_crust_m=np.full(n_rib, cand.side.mean_plateau_m, dtype=np.float64),
                arc_crust_m=np.full(n_rib, cand.side.mean_arc_m, dtype=np.float64),
                down_dip_length_m=np.array(rib_len, dtype=np.float64),
                dip_shallow_rad=np.full(n_rib, dip_s, dtype=np.float64),
                dip_deep_rad=np.array(rib_dd, dtype=np.float64),
            )
        )
    return opened_vol


def _collect_node_front_ids(
    world: SlabSeedingHost,
    plates: list,
    spacing_rad: float,
    reach_rad: float,
) -> dict[int, np.ndarray]:
    """Map each plate's nodes to `world.contact_fronts` read-only using a local search cache."""
    local_cache = torque.BoundarySearchCache()
    node_front_id: dict[int, np.ndarray] = {}
    for plate in plates:
        neighbours = local_cache.neighbours(plate, plates, reach_rad)
        inputs = torque.gather_boundary_force_inputs(plate, neighbours, spacing_rad, reach_rad, local_cache)
        contact_fronts.attach_fronts_to_inputs(world, plate, inputs, reach_rad=reach_rad)
        node_front_id[plate.plate_id] = inputs.front_id
    return node_front_id


def seed_initial_slabs(
    world: SlabSeedingHost,
    *,
    omegas: dict[int, np.ndarray] | None = None,
    age_force_column: bool = False,
    f_seed: float = F_SEED_DEFAULT,
    use_warmup: bool = False,
    is_premade_or_painted: bool = False,
    seed_all_candidates: bool = False,
    trench_sides: dict[int, int] | None = None,
) -> None:
    """Seed mature slabs without rebuilding contacts or changing the boundary search cache.

    With `trench_sides`, seed eligible listed fronts only. The mapping supplies the
    downgoing plate ID and replaces random trench selection for the 200 Ma preset.
    """
    if age_force_column:
        world.age_force_column = True

    plates = sorted((p for p in world.plates if p.node_count() > 0), key=lambda p: p.plate_id)
    if not plates:
        return

    if not world.contact_fronts:
        contact_fronts.ensure_fronts(world)
    if not world.contact_fronts:
        return

    if omegas is None:
        saved_cache = world.boundary_search_cache
        saved_step = world.slab_step
        world.boundary_search_cache = None
        try:
            omegas = torque.solve_plates_quasistatic(world)
        finally:
            world.boundary_search_cache = saved_cache
            world.slab_step = saved_step

    spacing_rad = line_spacing_rad(world.node_density)
    reach_rad = torque.boundary_force_reach_rad(spacing_rad)
    node_front_id = _collect_node_front_ids(world, plates, spacing_rad, reach_rad)

    plates_by_id = {p.plate_id: p for p in plates}
    plate_fields = _gather_plate_fields(world, plates_by_id, spacing_rad)

    candidates: list[_Candidate] = []
    for front in world.contact_fronts:
        if trench_sides is not None and front.front_id not in trench_sides:
            continue
        lower = trench_sides[front.front_id] if trench_sides is not None else None
        cand = _evaluate_candidate(front, plates_by_id, plate_fields, node_front_id, omegas, lower)
        if cand is not None:
            candidates.append(cand)

    if trench_sides is not None:
        # Reconstruction supplies placement and polarity but no slab history (#1191).
        selected = [(cand, A0_MEDIAN_MYR * 1e6) for cand in candidates]
    else:
        total_length = sum(f.length_m for f in world.contact_fronts)
        systems = _group_trench_systems(candidates, plates_by_id, spacing_rad)
        rng = np.random.default_rng([int(world.seed), INITIAL_SLAB_STREAM])
        target = math.inf if seed_all_candidates else float(f_seed) * total_length
        selected = _select_systems(systems, target, rng, is_premade_or_painted)

    l_sink_m = float(getattr(world, "slab_l_sink_m", torque.SUBDUCTION_LSINK_M))
    radius_m = float(getattr(world, "planet_radius_km", lithosphere.PLANET_RADIUS_KM)) * 1000.0
    ribbon_rows: list[slabs.SlabRibbon] = []
    inv_rows: dict[str, list] = {f: [] for f in slabs._INVENTORY_FIELDS}
    opened_vol = 0.0
    for cand, a0_years in selected:
        opened_vol += _backfill_front(world, cand, a0_years, l_sink_m, ribbon_rows, inv_rows)

    if ribbon_rows:
        world.slab_ribbons = slabs.ribbon_append(world.slab_ribbons, slabs._concat(ribbon_rows))
    if inv_rows["volume_m3"]:
        new_inv = slabs.SlabInventory(
            position=np.asarray(inv_rows["position"], dtype=np.float64),
            depth_m=np.array(inv_rows["depth_m"], dtype=np.float64),
            volume_m3=np.array(inv_rows["volume_m3"], dtype=np.float64),
            load_n=np.array(inv_rows["load_n"], dtype=np.float64),
            age_years=np.array(inv_rows["age_years"], dtype=np.float64),
            placed_years=np.array(inv_rows["placed_years"], dtype=np.float64),
            placed_depth_m=np.array(inv_rows["placed_depth_m"], dtype=np.float64),
            origin=np.array(inv_rows["origin"], dtype=np.int8),
            front_id=np.array(inv_rows["front_id"], dtype=np.int64),
        )
        world.slab_inventory = slabs.coalesce_inventory(
            slabs.inventory_concat([world.slab_inventory, new_inv]), planet_radius_m=radius_m,
        )
    world.slab_ledger.opening_balance_m3 += opened_vol

    if use_warmup and not is_premade_or_painted and selected:
        mids = np.array([c.midpoint for c, _ in selected], dtype=np.float64)
        normals = np.array([c.upper_normal for c, _ in selected], dtype=np.float64)
        lengths = np.array([c.front.length_m for c, _ in selected], dtype=np.float64)
        k_warm = float(getattr(world, "warmup_k", mantle.WARMUP_K_DEFAULT))
        falloff_rad = float(getattr(world, "warmup_falloff_rad", mantle.WARMUP_FALLOFF_RAD))
        world.warmup_centres = mantle.build_warmup_centres(
            mids, normals, lengths, k_warm=k_warm, falloff_rad=falloff_rad,
            planet_radius_m=float(getattr(world, "planet_radius_km", lithosphere.PLANET_RADIUS_KM)) * 1000.0,
        )
    else:
        world.warmup_centres = []
