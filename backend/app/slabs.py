"""Slab ribbons, the slab inventory and their live ledger (RFC 0023, Stage 1a; #1174, #1271).

A trench's subducted ocean floor stays in the model instead of leaving it. Three flat-array tables hold it, so a
save carries them as a handful of `.npy` entries (`npz_save` packs a dataclass of arrays directly) and every later
stage reads fields that already exist (RFC 0023, "Runtime and saves"):

- `SlabRibbon`: one row per (front, 1 Myr entry window) of ocean floor that went down at a front's attached side:
  routed volume, consumed area, area-weighted floor age at entry, load `W_k` (N, never negative), the plateau and
  arc crust it carried, and frozen per-segment geometry (`down_dip_length_m`, `dip_shallow_rad`, `dip_deep_rad`).
- `SlabInventory`: parcels no longer attached to a plate (detached, below 660 km, or removed where no front was),
  each with a position, depth, volume, load and the world time and depth it was last placed at.
- `SlabLedger`: the live account `ribbons + inventory + assimilated == opening_balance + routed_subduction`.

Stage 1a records these tables unconditionally while Stage 2 force/flow flags remain `False`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from . import geometry, healpix_grid, lithosphere

# Entry windows are this long, so a 5 Myr step fills the same windows five 1 Myr steps would.
WINDOW_YEARS = 1_000_000.0

# `SlabInventory.origin` codes: where a parcel came from.
ORIGIN_UNFRONTED = 0  # removed where no front covered the cell
ORIGIN_CONTINENTAL = 1  # a continental cell's mantle lithosphere (#177 margins, or a continent following its slab)
ORIGIN_OTHER_SIDE = 2  # removed at the non-attached side of a front
ORIGIN_DETACHED = 3  # a ribbon that detached, died, was retired or lost its plate
ORIGIN_INITIAL = 4  # an initial slab (Stage 1a seeding)

# Relative closure the live identity must hold to.
LEDGER_RTOL = 1e-9

# Physical depth boundaries (m).
Z_DIP_TRANSITION_M = 125_000.0
Z_660_M = 660_000.0
Z_1700_M = 1_700_000.0
Z_CMB_M = 2_890_000.0


def depth_scale(world) -> float:
    """Radius ratio scaling Earth reference interior depths (RFC 0025 §1)."""
    from . import planet

    return planet.radius_km(world) / planet.EARTH_RADIUS_KM


def z_660_m(world) -> float:
    return depth_scale(world) * Z_660_M


def z_cmb_m(world) -> float:
    return depth_scale(world) * Z_CMB_M

# Closed-form sinking speeds (m/yr) and safety assimilation cap (yr) (RFC 0023 Stage 1a).
V_UM_M_YR = 0.050
V_LM_660_M_YR = 0.025
V_LM_1700_M_YR = 0.012
S_LM_PER_YR = (V_LM_660_M_YR - V_LM_1700_M_YR) / (Z_1700_M - Z_660_M)
SAFETY_ASSIMILATION_YEARS = 500_000_000.0
INVENTORY_COALESCE_DEPTH_M = 25_000.0

# Lallemand et al. (2005) rung-1 dips (deg) and rung-2 fixed fallbacks.
DIP_SHALLOW_OCEANIC_DEG = 42.5
DIP_SHALLOW_CONTINENTAL_DEG = 27.5
DIP_DEEP_INTERCEPT_DEG = 58.0
DIP_DEEP_UPN_TERM_DEG = 10.0
DIP_MIN_DEG = 10.0
DIP_MAX_DEG = 80.0
DIP_RUNG2_SHALLOW_DEG = 32.0
DIP_RUNG2_DEEP_DEG = 58.0

# Flat-slab kink (plateau + arc thickness threshold, m; dip, deg).
H_FLAT_M = 3_000.0
DIP_FLAT_DEG = 10.0

# Jam break-off timing (van Hunen & Allen, 2011; RFC 0023 Stage 1a).
T_BREAK_MIN_YEARS = 10_000_000.0
T_BREAK_MAX_YEARS = 20_000_000.0
T_BREAK_AGE_MIN_YEARS = 20_000_000.0
T_BREAK_AGE_MAX_YEARS = 60_000_000.0
T_BREAK_UNDATED_AGE_YEARS = 40_000_000.0
NECKING_Z_MIN_M = 100_000.0
NECKING_Z_MAX_M = 300_000.0

# Spatial binning for SlabInventory and unfronted/non-attached surface removals (3,072 equal-area cells).
INVENTORY_HEALPIX_NSIDE = 16
INVENTORY_HEALPIX_ORDER = 4

# Fallback front length (m) when backfilling a legacy SlabRibbon row whose front_id is absent.
_BACKFILL_FALLBACK_LENGTH_M = 1_250_000.0

_EXTENSIVE = ("volume_m3", "area_m2", "load_n")
_INTENSIVE_ZERO = ("plateau_crust_m", "arc_crust_m")
_INTENSIVE_NAN = ("age_years", "dip_shallow_rad", "dip_deep_rad")
_RIBBON_FIELDS = (
    "front_id",
    "window",
    "volume_m3",
    "area_m2",
    "age_years",
    "load_n",
    "plateau_crust_m",
    "arc_crust_m",
    "down_dip_length_m",
    "dip_shallow_rad",
    "dip_deep_rad",
)


def _empty(dtype) -> np.ndarray:
    return np.zeros(0, dtype=dtype)


@dataclass
class SlabRibbon:
    """All fronts' ribbon segments as one table, sorted by (front_id, window)."""

    front_id: np.ndarray = field(default_factory=lambda: _empty(np.int64))
    window: np.ndarray = field(default_factory=lambda: _empty(np.int64))  # floor(entry time / WINDOW_YEARS)
    volume_m3: np.ndarray = field(default_factory=lambda: _empty(np.float64))  # Hm x area of the cells that went down
    area_m2: np.ndarray = field(default_factory=lambda: _empty(np.float64))
    age_years: np.ndarray = field(default_factory=lambda: _empty(np.float64))  # area-weighted floor age at entry, NaN undated
    load_n: np.ndarray = field(default_factory=lambda: _empty(np.float64))  # W_k = g (rho_m - rho_a) Hm x area, >= 0
    plateau_crust_m: np.ndarray = field(default_factory=lambda: _empty(np.float64))  # area-weighted mean thickness carried
    arc_crust_m: np.ndarray = field(default_factory=lambda: _empty(np.float64))
    down_dip_length_m: np.ndarray = field(default_factory=lambda: _empty(np.float64))  # frozen at entry as dA / L_front
    dip_shallow_rad: np.ndarray = field(default_factory=lambda: _empty(np.float64))  # frozen at entry from overriding crust
    dip_deep_rad: np.ndarray = field(default_factory=lambda: _empty(np.float64))  # NaN above 125 km, frozen once crossed

    def __len__(self) -> int:
        return len(self.front_id)


@dataclass
class SlabInventory:
    """Slab parcels with no plate to hang from, as flat arrays (Phase 3 coalesces and sinks them)."""

    position: np.ndarray = field(default_factory=lambda: np.zeros((0, 3), dtype=np.float64))  # unit vector, world frame
    depth_m: np.ndarray = field(default_factory=lambda: _empty(np.float64))
    volume_m3: np.ndarray = field(default_factory=lambda: _empty(np.float64))
    load_n: np.ndarray = field(default_factory=lambda: _empty(np.float64))
    age_years: np.ndarray = field(default_factory=lambda: _empty(np.float64))  # area/volume-weighted floor age, NaN undated
    placed_years: np.ndarray = field(default_factory=lambda: _empty(np.float64))  # world time of last placement
    placed_depth_m: np.ndarray = field(default_factory=lambda: _empty(np.float64))  # depth at that time
    origin: np.ndarray = field(default_factory=lambda: _empty(np.int8))
    front_id: np.ndarray = field(default_factory=lambda: _empty(np.int64))  # the front it left, -1 if none

    def __len__(self) -> int:
        return len(self.volume_m3)


@dataclass
class SlabLedger:
    """Cumulative volumes (m^3 of mantle lithosphere, Hm x area), booked as they happen.

    `routed_subduction_m3` is every cell `_retreat` sent down (`subducted = removed & ~donors`). The `routed_*`
    parts below it say where each went and add up to it."""

    opening_balance_m3: float = 0.0
    routed_subduction_m3: float = 0.0
    assimilated_m3: float = 0.0
    routed_ribbon_m3: float = 0.0  # oceanic cells at an attached side
    routed_other_side_m3: float = 0.0  # oceanic cells at a non-attached side
    routed_continental_m3: float = 0.0
    routed_unfronted_m3: float = 0.0


def ribbon_volume(ribbon: SlabRibbon, front_id: int | None = None) -> float:
    """Total routed volume held by one front's ribbon, or by all of them."""
    if front_id is None:
        return float(ribbon.volume_m3.sum())
    return float(ribbon.volume_m3[ribbon.front_id == front_id].sum())


def inventory_volume(inventory: SlabInventory) -> float:
    return float(inventory.volume_m3.sum())


def routed_total(ledger: SlabLedger) -> float:
    return (
        ledger.routed_ribbon_m3
        + ledger.routed_other_side_m3
        + ledger.routed_continental_m3
        + ledger.routed_unfronted_m3
    )


def ledger_residual(ribbon: SlabRibbon, inventory: SlabInventory, ledger: SlabLedger) -> float:
    """`(ribbons + inventory + assimilated) - (opening + routed)`, relative to the larger side (0 when both are 0)."""
    held = ribbon_volume(ribbon) + inventory_volume(inventory) + ledger.assimilated_m3
    booked = ledger.opening_balance_m3 + ledger.routed_subduction_m3
    scale = max(abs(held), abs(booked))
    return 0.0 if scale == 0.0 else (held - booked) / scale


def ledger_closes(ribbon: SlabRibbon, inventory: SlabInventory, ledger: SlabLedger) -> bool:
    if abs(ledger_residual(ribbon, inventory, ledger)) > LEDGER_RTOL:
        return False
    scale = max(abs(ledger.routed_subduction_m3), abs(routed_total(ledger)))
    if scale > 0.0 and abs(routed_total(ledger) - ledger.routed_subduction_m3) / scale > LEDGER_RTOL:
        return False
    return not len(inventory) or bool(np.all(inventory.placed_depth_m >= 0.0))


def stage2_enabled(world) -> bool:
    """Whether any Stage 2 force/coupling/flow flag is active on `world`."""
    return bool(
        getattr(world, "slab_pull_enabled", False)
        or getattr(world, "slab_couplings_enabled", False)
        or getattr(world, "slab_flow_enabled", False)
    )


# Stage 2a reference pull geometry & closed-form step-mean forecast bounds (#1277).
DELTA_REF_RAD = math.radians(58.0)
SIN_DELTA_REF = math.sin(DELTA_REF_RAD)
Z_PULL_DEFAULT_M = 212_000.0
STEP_MEAN_MAX_DT_YEARS = 2_000_000.0


@dataclass(frozen=True)
class FrontSolveValues:
    """Cached per-front Stage 2a pull/drag quantities for one solve or step.

    `f_line_n_per_m` is stored at unit `slab_pull_fraction` (`f_pull = 1.0`); `torque.slab_pull_force_n`
    scales by `inputs.forms.pull_fraction` so form overrides always apply cleanly.
    """

    attached_side: int
    f_line_n_per_m: float
    l_bar_m: float


def _mean_clipped_depth(u0: np.ndarray | float, advance_z: float, z_pull_m: float) -> np.ndarray:
    """Exact mean of `min(u, z_pull_m)` over `u in [u0, u0 + advance_z]` (`advance_z > 0`)."""
    u0_arr = np.asarray(u0, dtype=np.float64)
    mid_a = np.minimum(u0_arr, z_pull_m)
    mid_b = np.minimum(u0_arr + advance_z, z_pull_m)
    return (0.5 * (mid_b * mid_b - mid_a * mid_a) + z_pull_m * (advance_z - (mid_b - mid_a))) / advance_z


def _step_mean_ribbon_pull(
    segs: list,
    w_segs: np.ndarray,
    *,
    f_pull: float,
    z_pull_m: float,
    r_x_m_per_yr: float,
    s_in_rad: float,
    w_in_pa: float,
    dt_yr: float,
) -> tuple[float, float]:
    """Exact time-averaged `[0, dt_yr]` ribbon pull/length across `Z_DIP_TRANSITION_M` & `z_pull_m`."""
    adv_z = float(r_x_m_per_yr) * math.sin(float(s_in_rad)) * float(dt_yr)
    l_segs = np.array([s.l_m for s in segs], dtype=np.float64)
    sin_s = np.array([max(math.sin(s.dip_shallow_eff_rad), 1e-6) for s in segs], dtype=np.float64)
    sin_d = np.array([max(math.sin(s.dip_deep_eff_rad), 1e-6) for s in segs], dtype=np.float64)
    n_seg = len(segs)
    tol_m = 1e-6
    u = 0.0
    tot_f = 0.0
    tot_dz = 0.0
    while u < 1.0 - 1e-12:
        z = adv_z * u
        z_tops = np.empty(n_seg, dtype=np.float64)
        z_bots = np.empty(n_seg, dtype=np.float64)
        cross_du = 1.0 - u
        for m in range(n_seg):
            z_tops[m] = z
            above_125 = z < Z_DIP_TRANSITION_M - tol_m
            z = z + l_segs[m] * (sin_s[m] if above_125 else sin_d[m])
            z_bots[m] = z
            if above_125:
                cross_du = min(cross_du, (Z_DIP_TRANSITION_M - z_tops[m]) / adv_z)
        du = min(1.0 - u, max(cross_du, 1e-12))
        step_dz = adv_z * du
        mean_in = float(_mean_clipped_depth(adv_z * u, step_dz, z_pull_m))
        mean_segs = np.maximum(
            0.0,
            _mean_clipped_depth(z_bots, step_dz, z_pull_m) - _mean_clipped_depth(z_tops, step_dz, z_pull_m),
        )
        tot_f += du * (max(0.0, float(w_in_pa)) * mean_in + float(np.dot(w_segs, mean_segs)))
        tot_dz += du * (mean_in + float(np.sum(mean_segs)))
        u += du
    return max(0.0, float(f_pull) * tot_f / SIN_DELTA_REF), max(0.0, tot_dz / SIN_DELTA_REF)


def evaluate_front_ribbon_pull(
    rows: SlabRibbon,
    front_length_m: float,
    *,
    z_pull_m: float = Z_PULL_DEFAULT_M,
    f_pull: float = 1.0,
    mass_mode: bool = False,
    dt_yr: float = 0.0,
    r_x_m_per_yr: float = 0.0,
    s_in_rad: float | None = None,
    w_in_pa: float = 0.0,
    fallback_deep_rad: float | None = None,
    unjammed_at_commit: bool = True,
    non_diverging: bool = True,
) -> tuple[float, float]:
    """Return `(f_line_n_per_m, l_bar_m)` for one attached front's `SlabRibbon` rows.

    Evaluates instantaneous clipped vertical extent `[0, z_pull_m]`, or exact piecewise step-mean
    forecast over `t in [0, dt_yr]` when `0 < dt_yr <= 2 Myr`, `r_x > 0`, unjammed, and non-diverging.
    """
    if not len(rows) or z_pull_m <= 0.0:
        return 0.0, 0.0
    segs = walk_ribbon_geometry(rows, fallback_deep_rad=fallback_deep_rad)
    if not segs:
        return 0.0, 0.0
    z_tops = np.array([s.z_top_m for s in segs], dtype=np.float64)
    z_bots = np.array([s.z_bot_m for s in segs], dtype=np.float64)
    row_idx = np.array([s.row for s in segs], dtype=np.int64)
    areas = rows.area_m2[row_idx]
    loads = rows.load_n[row_idx]

    if mass_mode:
        dz_pull = np.maximum(0.0, np.minimum(z_bots, z_pull_m) - np.minimum(z_tops, z_pull_m))
        dz_seg = np.maximum(z_bots - z_tops, 1e-9)
        share_pull = dz_pull / dz_seg
        f_line = max(0.0, float(f_pull) * float(np.dot(loads, share_pull)) / max(float(front_length_m), 1.0))
        l_bar = max(0.0, float(np.sum(dz_pull)) / SIN_DELTA_REF)
        return f_line, l_bar

    w_segs = np.where(areas > 0.0, loads / np.where(areas > 0.0, areas, 1.0), 0.0)
    can_forecast = (
        0.0 < dt_yr <= STEP_MEAN_MAX_DT_YEARS
        and r_x_m_per_yr > 0.0
        and unjammed_at_commit
        and non_diverging
        and s_in_rad is not None
        and math.sin(s_in_rad) > 0.0
    )
    if not can_forecast:
        dz_pull = np.maximum(0.0, np.minimum(z_bots, z_pull_m) - np.minimum(z_tops, z_pull_m))
        f_line = max(0.0, float(f_pull) * float(np.dot(w_segs, dz_pull)) / SIN_DELTA_REF)
        l_bar = max(0.0, float(np.sum(dz_pull)) / SIN_DELTA_REF)
        return f_line, l_bar

    return _step_mean_ribbon_pull(
        segs, w_segs, f_pull=f_pull, z_pull_m=z_pull_m, r_x_m_per_yr=r_x_m_per_yr,
        s_in_rad=float(s_in_rad), w_in_pa=w_in_pa, dt_yr=dt_yr,
    )


def _front_overriding_is_continental(
    front,
    over_id: int,
    inputs_by_id: dict[int, object],
    plates_by_id: dict[int, object],
    reach_rad: float,
) -> bool:
    """Overriding crust type for dip lookup: majority by area of opponent band nodes on `front`, else plate type."""
    from . import torque

    over_plate = plates_by_id.get(over_id)
    if over_plate is None:
        return True
    over_inputs = inputs_by_id.get(over_id)
    if over_inputs is not None and getattr(over_inputs, "front_id", None) is not None:
        band = (
            (over_inputs.dist_to_neighbor <= reach_rad)
            & (over_inputs.front_id == front.front_id)
            & (over_inputs.front_neighbor_plate_id == over_inputs.neighbor_plate_id)
        )
        if np.any(band):
            cont = torque.own_is_continental(over_plate, over_inputs)[band]
            areas = over_plate.accounting_areas_m2(reach_rad / torque.BOUNDARY_FORCE_REACH_MULTIPLIER)[band]
            tot = float(areas.sum())
            if tot > 0.0:
                return float(areas[cont].sum()) >= 0.5 * tot
    return over_plate.crust_type == "continental"


def _attached_front_forecast_inputs(
    world,
    front,
    inputs_by_id: dict[int, object],
    plates_by_id: dict[int, object],
    spacing_rad: float,
    reach_rad: float,
) -> tuple[bool, bool, float, float, float]:
    """Return `(over_is_cont, non_diverging, r_x_m_per_yr, s_in_rad, w_in_pa)` for an attached front."""
    from . import torque

    a, b = front.plate_ids
    att_id = front.attached_side
    over_id = b if att_id == a else a
    over_is_cont = _front_overriding_is_continental(front, over_id, inputs_by_id, plates_by_id, reach_rad)
    s_in_rad, _ = compute_dips_rad(over_is_cont)
    r_x = front.consumption_rate_a_m_per_yr if att_id == a else front.consumption_rate_b_m_per_yr

    att_plate = plates_by_id.get(att_id)
    att_inputs = inputs_by_id.get(att_id)
    if att_plate is None or att_inputs is None or getattr(att_inputs, "front_id", None) is None:
        return over_is_cont, True, r_x, s_in_rad, 0.0

    band = (
        (att_inputs.dist_to_neighbor <= reach_rad)
        & (att_inputs.front_id == front.front_id)
        & (att_inputs.front_neighbor_plate_id == att_inputs.neighbor_plate_id)
    )
    if not np.any(band):
        return over_is_cont, False, r_x, s_in_rad, 0.0
    ds = torque.front_boundary_node_length_m(att_inputs, spacing_rad)
    jam_contact = torque._jam_contact(att_plate, att_inputs, reach_rad)
    total_ds = float(ds[band].sum())
    non_diverging = total_ds > 0.0 and float(ds[band & jam_contact].sum()) >= 0.5 * total_ds

    down_going = torque.down_going_crust(att_plate, att_inputs, reach_rad)
    buoyancy = np.maximum(
        0.0,
        torque.column_buoyancy_pa(
            torque.continental_crust_m(att_plate, att_inputs),
            att_inputs.column_hm,
            att_inputs.own_craton_m,
        ),
    )
    elig = band & jam_contact & down_going & (buoyancy > 0.0)
    w_sum = float(ds[elig].sum()) if np.any(elig) else 0.0
    w_in_pa = float(np.dot(buoyancy[elig], ds[elig]) / w_sum) if w_sum > 0.0 else 0.0
    return over_is_cont, non_diverging, r_x, s_in_rad, w_in_pa


def _ribbon_rows_by_front(ribbons: SlabRibbon) -> dict[int, SlabRibbon]:
    if not len(ribbons):
        return {}
    out: dict[int, SlabRibbon] = {}
    for fid in np.unique(ribbons.front_id):
        mask = ribbons.front_id == fid
        out[int(fid)] = _rows(ribbons, mask)
    return out


def prepare_solve_ribbon_cache(
    world,
    inputs_by_id: dict[int, object],
    dt_yr: float,
    *,
    reach_rad: float | None = None,
) -> dict[int, FrontSolveValues]:
    """Precompute per-front Stage 2a pull/drag values once per solve and stamp `ContactFront.l_bar_solve_*`."""
    from . import torque
    from .elevation_lines import line_spacing_rad

    spacing_rad = line_spacing_rad(world.node_density)
    reach = torque.boundary_force_reach_rad(spacing_rad) if reach_rad is None else reach_rad
    plates_by_id = {p.plate_id: p for p in world.plates if p.node_count() > 0}
    rows_by_fid = _ribbon_rows_by_front(world.slab_ribbons)
    z_pull_m = float(getattr(world, "z_pull_m", Z_PULL_DEFAULT_M))
    mass_mode = bool(getattr(world, "slab_pull_mass_mode", False))
    elapsed = float(getattr(world, "elapsed_years", 0.0))

    cache: dict[int, FrontSolveValues] = {}
    for front in getattr(world, "contact_fronts", ()):
        if not math.isnan(front.inactive_since_years) or front.attached_side < 0:
            front.l_bar_solve_a_m = 0.0
            front.l_bar_solve_b_m = 0.0
            continue
        rows = rows_by_fid.get(front.front_id)
        if rows is None or not len(rows):
            front.l_bar_solve_a_m = 0.0
            front.l_bar_solve_b_m = 0.0
            continue
        over_is_cont, non_diverging, r_x, s_in_rad, w_in_pa = _attached_front_forecast_inputs(
            world, front, inputs_by_id, plates_by_id, spacing_rad, reach
        )
        _, fallback_deep_rad = compute_dips_rad(over_is_cont)
        unjammed = not (math.isfinite(front.last_jam_years) and front.last_jam_years == elapsed)
        f_line_raw, l_bar = evaluate_front_ribbon_pull(
            rows,
            front.length_m,
            z_pull_m=z_pull_m,
            f_pull=1.0,
            mass_mode=mass_mode,
            dt_yr=dt_yr,
            r_x_m_per_yr=r_x,
            s_in_rad=s_in_rad,
            w_in_pa=w_in_pa,
            fallback_deep_rad=fallback_deep_rad,
            unjammed_at_commit=unjammed,
            non_diverging=non_diverging,
        )
        cache[front.front_id] = FrontSolveValues(front.attached_side, f_line_raw, l_bar)
        if dt_yr > 0.0:
            if front.attached_side == front.plate_ids[0]:
                front.l_bar_solve_a_m = l_bar
                front.l_bar_solve_b_m = 0.0
            else:
                front.l_bar_solve_a_m = 0.0
                front.l_bar_solve_b_m = l_bar

    if dt_yr > 0.0:
        world.slab_solve_cache = cache
    for inputs in inputs_by_id.values():
        inputs.slab_solve_cache = cache
    return cache


def front_solve_values_for_plate(
    world,
    plate,
    active_fronts: list,
    *,
    over_inputs: object | None = None,
    reach_rad: float | None = None,
) -> dict[int, FrontSolveValues]:
    """Uncached `dt_yr = 0.0` Stage 2a values from committed ribbons for callers outside a step."""
    from . import torque
    from .elevation_lines import line_spacing_rad

    ribbons = getattr(world, "slab_ribbons", None)
    if ribbons is None or not len(ribbons):
        return {}
    z_pull_m = float(getattr(world, "z_pull_m", Z_PULL_DEFAULT_M))
    mass_mode = bool(getattr(world, "slab_pull_mass_mode", False))
    plates_by_id = {p.plate_id: p for p in getattr(world, "plates", ())}
    reach = (
        torque.boundary_force_reach_rad(line_spacing_rad(world.node_density))
        if reach_rad is None
        else reach_rad
    )
    out: dict[int, FrontSolveValues] = {}
    for front in active_fronts:
        if front.attached_side != plate.plate_id:
            continue
        rows = _rows(ribbons, ribbons.front_id == front.front_id)
        if not len(rows):
            continue
        a, b = front.plate_ids
        over_id = b if front.attached_side == a else a
        inputs_map = {over_id: over_inputs} if over_inputs is not None else {}
        over_is_cont = _front_overriding_is_continental(front, over_id, inputs_map, plates_by_id, reach)
        _, fallback_deep_rad = compute_dips_rad(over_is_cont)
        f_line_raw, l_bar = evaluate_front_ribbon_pull(
            rows,
            front.length_m,
            z_pull_m=z_pull_m,
            f_pull=1.0,
            mass_mode=mass_mode,
            dt_yr=0.0,
            fallback_deep_rad=fallback_deep_rad,
        )
        out[front.front_id] = FrontSolveValues(front.attached_side, f_line_raw, l_bar)
    return out


def validate_slab_flow_startup(world) -> None:
    """Reject degenerate `(f_seed == 0, mantle_flow_multiplier == 0, effective_k_warm == 0)` under `slab_flow_enabled`."""
    from . import mantle

    if not getattr(world, "simulate_plate_movement", True):
        return
    if not getattr(world, "slab_flow_enabled", False) or getattr(world, "slab_flow_allow_null_control", False):
        return
    effective_k_warm = mantle.effective_warmup_k(world)
    if (
        float(getattr(world, "mantle_flow_multiplier", 1.0)) == 0.0
        and effective_k_warm == 0.0
        and len(getattr(world, "slab_ribbons", ())) == 0
        and len(getattr(world, "slab_inventory", ())) == 0
    ):
        raise ValueError(
            "slab_flow_enabled with zero slabs, mantle_flow_multiplier=0, and warmup_k=0 has zero driving force at t=0"
        )


def extract_slab_flow_sources(world) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Extract `(positions_xyz, depths_m, loads_n, is_initial)` for Stage 2b slab-driven mantle flow."""
    from . import contact_fronts

    pos_chunks: list[np.ndarray] = []
    depth_chunks: list[np.ndarray] = []
    load_chunks: list[np.ndarray] = []
    init_chunks: list[np.ndarray] = []

    inv = getattr(world, "slab_inventory", None)
    if inv is not None and len(inv):
        keep = (inv.load_n > 0.0) & np.isfinite(inv.depth_m)
        if np.any(keep):
            pos_chunks.append(np.asarray(inv.position[keep], dtype=np.float64))
            depth_chunks.append(np.asarray(inv.depth_m[keep], dtype=np.float64))
            load_chunks.append(np.asarray(inv.load_n[keep], dtype=np.float64))
            init_chunks.append(np.asarray(inv.origin[keep] == ORIGIN_INITIAL, dtype=bool))

    mode = str(getattr(world, "slab_attached_flow", "split"))
    if mode not in ("split", "pull_only", "all"):
        raise ValueError(f"unknown slab_attached_flow {mode!r}")

    ribbons = getattr(world, "slab_ribbons", None)
    if mode != "pull_only" and ribbons is not None and len(ribbons):
        z_pull_m = float(getattr(world, "z_pull_m", Z_PULL_DEFAULT_M))
        plates_by_id = {p.plate_id: p for p in getattr(world, "plates", ()) if p.node_count() > 0}
        rows_by_fid = _ribbon_rows_by_front(ribbons)
        rib_pos, rib_depth, rib_load, rib_init = [], [], [], []
        for front in getattr(world, "contact_fronts", ()):
            if not math.isnan(front.inactive_since_years) or front.attached_side < 0:
                continue
            rows = rows_by_fid.get(front.front_id)
            if rows is None or not len(rows):
                continue
            midpoint, upper_normal = contact_fronts.front_world_midpoint_and_upper_normal(front, plates_by_id)
            if upper_normal is None:
                continue
            a, b = front.plate_ids
            over_plate = plates_by_id.get(b if front.attached_side == a else a)
            over_is_cont = True if over_plate is None else (over_plate.crust_type == "continental")
            _, fallback_deep_rad = compute_dips_rad(over_is_cont)
            for seg in walk_ribbon_geometry(rows, fallback_deep_rad=fallback_deep_rad):
                ri = seg.row
                load = float(rows.load_n[ri])
                dz_seg = seg.z_bot_m - seg.z_top_m
                if load <= 0.0 or dz_seg <= 0.0:
                    continue
                if mode == "split":
                    z_lo = max(seg.z_top_m, z_pull_m)
                    if seg.z_bot_m <= z_lo:
                        continue
                    share_flow = (seg.z_bot_m - z_lo) / dz_seg
                    w_flow = load * share_flow
                    z_src = 0.5 * (z_lo + seg.z_bot_m)
                    dip = seg.dip_deep_eff_rad if seg.z_top_m >= Z_DIP_TRANSITION_M else seg.dip_shallow_eff_rad
                    x_src = seg.x_top_m + ((z_src - seg.z_top_m) / max(math.sin(dip), 1e-6)) * math.cos(dip)
                    pos = project_along_great_circle(midpoint, upper_normal, x_src)
                else:
                    w_flow = load
                    z_src = seg.z_mid_m
                    pos = project_along_great_circle(midpoint, upper_normal, seg.x_mid_m)
                rib_pos.append(pos)
                rib_depth.append(z_src)
                rib_load.append(w_flow)
                rib_init.append(int(rows.window[ri]) < 0)
        if rib_load:
            pos_chunks.append(np.asarray(rib_pos, dtype=np.float64))
            depth_chunks.append(np.asarray(rib_depth, dtype=np.float64))
            load_chunks.append(np.asarray(rib_load, dtype=np.float64))
            init_chunks.append(np.asarray(rib_init, dtype=bool))

    if not load_chunks:
        return (
            np.zeros((0, 3), dtype=np.float64),
            np.zeros(0, dtype=np.float64),
            np.zeros(0, dtype=np.float64),
            np.zeros(0, dtype=bool),
        )
    return (
        np.concatenate(pos_chunks, axis=0),
        np.concatenate(depth_chunks, axis=0),
        np.concatenate(load_chunks, axis=0),
        np.concatenate(init_chunks, axis=0),
    )


def begin_slab_step_caches(world) -> None:
    """Prepare step-scoped slab caches before `shift_plates_quasistatic`."""
    from . import mantle

    world.slab_solve_cache = None
    world.slab_flow_snapshot = (
        mantle.build_slab_flow_snapshot(world, count_step=True)
        if getattr(world, "slab_flow_enabled", False)
        else None
    )


def clear_slab_step_caches(world) -> None:
    """Clear step-scoped slab solve and flow caches on `step_world_progress` exit."""
    world.slab_solve_cache = None
    world.slab_flow_snapshot = None
    for front in getattr(world, "contact_fronts", ()):
        front.l_bar_solve_a_m = 0.0
        front.l_bar_solve_b_m = 0.0


def compute_dips_rad(
    overriding_is_continental: bool,
    v_up_cm_per_yr: float = 0.0,
    *,
    k_v: float = 0.0,
    rung: int = 1,
) -> tuple[float, float]:
    """`(shallow_dip_rad, deep_dip_rad)` from Lallemand et al. (2005) rung 1 or fixed rung 2."""
    if rung == 2:
        return math.radians(DIP_RUNG2_SHALLOW_DEG), math.radians(DIP_RUNG2_DEEP_DEG)
    u = -1.0 if overriding_is_continental else 1.0
    deep_deg = DIP_DEEP_INTERCEPT_DEG + DIP_DEEP_UPN_TERM_DEG * u + k_v * v_up_cm_per_yr
    deep_deg = min(max(deep_deg, DIP_MIN_DEG), DIP_MAX_DEG)
    shallow_deg = DIP_SHALLOW_CONTINENTAL_DEG if overriding_is_continental else DIP_SHALLOW_OCEANIC_DEG
    shallow_deg = min(max(shallow_deg, DIP_MIN_DEG), deep_deg)
    return math.radians(shallow_deg), math.radians(deep_deg)


def xyz_to_healpix_nside16(xyz: np.ndarray) -> np.ndarray:
    """Vectorized nested-scheme HEALPix pixel index (`nside=16`, 3,072 equal-area cells) for unit vectors `xyz`."""
    pts = np.asarray(xyz, dtype=np.float64).reshape(-1, 3)
    if len(pts) == 0:
        return _empty(np.int64)
    lat_rad, lon_rad = geometry.xyz_to_latlon(pts)
    lon_rad = np.ascontiguousarray(lon_rad, dtype=np.float64)
    lat_rad = np.ascontiguousarray(lat_rad, dtype=np.float64)
    rust = healpix_grid._rust_healpix
    if (
        rust is not None
        and hasattr(rust, "healpix_ang2pix_rs")
        and np.isfinite(lon_rad).all()
        and np.isfinite(lat_rad).all()
    ):
        return np.asarray(
            rust.healpix_ang2pix_rs(INVENTORY_HEALPIX_NSIDE, INVENTORY_HEALPIX_ORDER, lon_rad, lat_rad),
            dtype=np.int64,
        )
    return healpix_grid._ang2pix_nested_kernel(INVENTORY_HEALPIX_NSIDE, INVENTORY_HEALPIX_ORDER, lon_rad, lat_rad)


# --- Ribbon table operations -----------------------------------------------------------------


def _rows(ribbon: SlabRibbon, keep: np.ndarray) -> SlabRibbon:
    return SlabRibbon(*(getattr(ribbon, f)[keep] for f in _RIBBON_FIELDS))


def _concat(tables: list[SlabRibbon]) -> SlabRibbon:
    return SlabRibbon(*(np.concatenate([getattr(t, f) for t in tables]) for f in _RIBBON_FIELDS))


def _weighted_mean_column(values: np.ndarray, areas: np.ndarray, starts: np.ndarray, empty_value: float) -> np.ndarray:
    dated = np.isfinite(values) & (areas > 0.0)
    w = np.where(dated, areas, 0.0)
    wsum = np.add.reduceat(w, starts)
    mean = np.add.reduceat(np.where(dated, values, 0.0) * w, starts) / np.where(wsum > 0.0, wsum, 1.0)
    return np.where(wsum > 0.0, mean, empty_value)


def coalesce(ribbon: SlabRibbon, *, sum_down_dip: bool = False) -> SlabRibbon:
    """One row per (front, window), sorted by (front, window).

    `volume_m3`, `area_m2` and `load_n` always sum. Intensive fields (`age_years`, crust thicknesses, dips)
    take area-weighted means (preserving `NaN` for `age_years`, `dip_shallow_rad`, and `dip_deep_rad`).
    `down_dip_length_m` is summed for temporal accumulation within the same window (`sum_down_dip=True`,
    used by `ribbon_add`) and area-weighted for along-strike merges (`sum_down_dip=False`, default), so two
    equal fronts merging never double slab depth (RFC 0023 Stage 1a, #1271).
    """
    if not len(ribbon):
        return SlabRibbon()
    order = np.lexsort((ribbon.window, ribbon.front_id))
    t = _rows(ribbon, order)
    new = np.concatenate([[True], (t.front_id[1:] != t.front_id[:-1]) | (t.window[1:] != t.window[:-1])])
    starts = np.flatnonzero(new)
    out = {"front_id": t.front_id[starts], "window": t.window[starts]}
    for name in _EXTENSIVE:
        out[name] = np.add.reduceat(getattr(t, name), starts)
    for name in _INTENSIVE_ZERO:
        out[name] = _weighted_mean_column(getattr(t, name), t.area_m2, starts, 0.0)
    for name in _INTENSIVE_NAN:
        out[name] = _weighted_mean_column(getattr(t, name), t.area_m2, starts, math.nan)
    if sum_down_dip:
        out["down_dip_length_m"] = np.add.reduceat(t.down_dip_length_m, starts)
    else:
        out["down_dip_length_m"] = _weighted_mean_column(t.down_dip_length_m, t.area_m2, starts, 0.0)
    return SlabRibbon(**{f: out[f] for f in _RIBBON_FIELDS})


def window_split(t0_years: float, t1_years: float) -> tuple[np.ndarray, np.ndarray]:
    """The entry windows a step `[t0, t1]` overlaps and the share of its removals each gets, in proportion to time.
    A zero-length step lands in the window holding `t0`."""
    if t1_years <= t0_years:
        return np.array([int(np.floor(t0_years / WINDOW_YEARS))], dtype=np.int64), np.ones(1)
    first = int(np.floor(t0_years / WINDOW_YEARS))
    last = int(np.ceil(t1_years / WINDOW_YEARS)) - 1
    windows = np.arange(first, last + 1, dtype=np.int64)
    lo = np.maximum(windows * WINDOW_YEARS, t0_years)
    hi = np.minimum((windows + 1) * WINDOW_YEARS, t1_years)
    share = np.clip(hi - lo, 0.0, None)
    return windows, share / share.sum()


def ribbon_add(
    ribbon: SlabRibbon,
    front_id: int,
    t0_years: float,
    t1_years: float,
    volume_m3: float,
    area_m2: float,
    age_years: float,
    load_n: float,
    plateau_crust_m: float = 0.0,
    arc_crust_m: float = 0.0,
    *,
    down_dip_length_m: float = 0.0,
    dip_shallow_rad: float = math.nan,
    dip_deep_rad: float = math.nan,
) -> SlabRibbon:
    """`ribbon` plus one step's removals at `front_id`, spread over the entry windows the step overlaps by time.
    `volume_m3`, `area_m2`, `load_n` and `down_dip_length_m` split in proportion and sum within the same window;
    age, crust thicknesses and frozen dips are intensive and repeat. Returns the new table."""
    windows, share = window_split(t0_years, t1_years)
    n = len(windows)
    new = SlabRibbon(
        front_id=np.full(n, front_id, dtype=np.int64),
        window=windows,
        volume_m3=volume_m3 * share,
        area_m2=area_m2 * share,
        age_years=np.full(n, age_years, dtype=np.float64),
        load_n=load_n * share,
        plateau_crust_m=np.full(n, plateau_crust_m, dtype=np.float64),
        arc_crust_m=np.full(n, arc_crust_m, dtype=np.float64),
        down_dip_length_m=down_dip_length_m * share,
        dip_shallow_rad=np.full(n, dip_shallow_rad, dtype=np.float64),
        dip_deep_rad=np.full(n, dip_deep_rad, dtype=np.float64),
    )
    return coalesce(_concat([ribbon, new]), sum_down_dip=True)


def ribbon_pop(ribbon: SlabRibbon, front_id: int) -> tuple[SlabRibbon, SlabRibbon]:
    """`(rest, rows)`: the table without `front_id`'s rows, and those rows."""
    mine = ribbon.front_id == front_id
    return _rows(ribbon, ~mine), _rows(ribbon, mine)


def ribbon_scaled(rows: SlabRibbon, share: float, front_id: int | None = None) -> SlabRibbon:
    """`rows` with `volume_m3`, `area_m2` and `load_n` multiplied by `share` (an along-strike share: ribbon volume
    is divided, never copied), keeping `down_dip_length_m` and frozen dips unchanged, optionally relabelled."""
    out = SlabRibbon(*(getattr(rows, f).copy() for f in _RIBBON_FIELDS))
    for name in _EXTENSIVE:
        setattr(out, name, getattr(out, name) * share)
    if front_id is not None:
        out.front_id = np.full(len(out), front_id, dtype=np.int64)
    return out


def ribbon_append(ribbon: SlabRibbon, rows: SlabRibbon, *, sum_down_dip: bool = False) -> SlabRibbon:
    """`ribbon` plus `rows`, coalesced by entry window (along-strike merge by default)."""
    return coalesce(_concat([ribbon, rows]), sum_down_dip=sum_down_dip) if len(rows) else ribbon


def _backfill_overriding_is_continental(front, plates_by_id: dict) -> bool:
    """Determine overriding crust type for a legacy ribbon backfill (deterministic continental fallback)."""
    if front is None or getattr(front, "attached_side", -1) < 0:
        return True
    a, b = front.plate_ids
    over_id = b if front.attached_side == a else a
    plate = plates_by_id.get(over_id)
    if plate is None:
        return True
    return plate.crust_type == "continental"


@dataclass
class RibbonSegmentGeometry:
    """Cumulative 3-D cross-sectional geometry of one `SlabRibbon` row walked from the trench."""

    row: int
    z_top_m: float
    z_bot_m: float
    z_mid_m: float
    x_top_m: float
    x_bot_m: float
    x_mid_m: float
    l_m: float
    is_flat: bool
    dip_shallow_eff_rad: float
    dip_deep_eff_rad: float


def project_along_great_circle(
    midpoint: np.ndarray, upper_normal: np.ndarray, run_m: float,
    planet_radius_m: float = lithosphere.PLANET_RADIUS_M,
) -> np.ndarray:
    """Project `midpoint` along tangent-projected `upper_normal` by horizontal arc length `run_m` (m)."""
    mid = np.asarray(midpoint, dtype=np.float64)
    mid_norm = float(np.linalg.norm(mid))
    if mid_norm <= 1e-12:
        return np.array([1.0, 0.0, 0.0])
    m_unit = mid / mid_norm
    if abs(run_m) <= 0.0:
        return m_unit
    un = np.asarray(upper_normal, dtype=np.float64)
    tangent = un - float(np.dot(un, m_unit)) * m_unit
    t_norm = float(np.linalg.norm(tangent))
    if t_norm <= 1e-12:
        return m_unit
    theta = run_m / float(planet_radius_m)
    out = math.cos(theta) * m_unit + math.sin(theta) * (tangent / t_norm)
    out_norm = float(np.linalg.norm(out))
    return out / out_norm if out_norm > 0.0 else m_unit


def _advance_segment(
    x: float,
    z: float,
    l_seg: float,
    s_eff: float,
    d_eff: float,
    z_dip_transition_m: float = Z_DIP_TRANSITION_M,
) -> tuple[float, float, float, float]:
    """Advance `(x, z)` down-dip by `l_seg` using one frozen dip per segment.

    Per RFC 0023 (§"What each segment holds"), a segment uses `dip_shallow_rad` while its top sits
    above `Z_DIP_TRANSITION_M` (125 km) and switches to its frozen `dip_deep_rad` once its top passes
    125 km. This avoids recomputing the 125 km kink through already-buried segments when a steeper
    incoming segment arrives (#1273 review).
    """
    dip = d_eff if z >= float(z_dip_transition_m) else s_eff
    sin_dip = max(math.sin(dip), 1e-6)
    cos_dip = math.cos(dip)
    s_mid = 0.5 * l_seg
    return x + l_seg * cos_dip, z + l_seg * sin_dip, x + s_mid * cos_dip, z + s_mid * sin_dip


def walk_ribbon_geometry(
    rows: SlabRibbon,
    *,
    fallback_deep_rad: float | None = None,
    planet_radius_m: float = lithosphere.PLANET_RADIUS_M,
) -> list[RibbonSegmentGeometry]:
    """Walk one front's `SlabRibbon` rows youngest-first (descending `window`) from `(x=0, z=0)`.

    Uses each segment's own frozen `down_dip_length_m` and frozen dips (`DIP_FLAT_DEG` for flat
    segments with `plateau_crust_m + arc_crust_m > H_FLAT_M`), never retroactively re-dipping
    already-frozen segments.
    """
    n = len(rows)
    if n == 0:
        return []
    scale = float(planet_radius_m) / lithosphere.PLANET_RADIUS_M
    z_dip = Z_DIP_TRANSITION_M * scale
    default_s, default_d = compute_dips_rad(True)
    fallback_d = default_d if (fallback_deep_rad is None or not math.isfinite(fallback_deep_rad)) else float(fallback_deep_rad)
    flat_rad = math.radians(DIP_FLAT_DEG)

    order = np.argsort(-rows.window, kind="stable")
    out: list[RibbonSegmentGeometry] = []
    x = 0.0
    z = 0.0
    for row in order:
        ri = int(row)
        l_seg = max(float(rows.down_dip_length_m[ri]), 0.0)
        is_flat = float(rows.plateau_crust_m[ri] + rows.arc_crust_m[ri]) > H_FLAT_M
        raw_s = float(rows.dip_shallow_rad[ri])
        raw_d = float(rows.dip_deep_rad[ri])
        s_eff = flat_rad if is_flat else (raw_s if math.isfinite(raw_s) else default_s)
        d_eff = flat_rad if is_flat else (raw_d if math.isfinite(raw_d) else fallback_d)
        x_bot, z_bot, x_mid, z_mid = _advance_segment(x, z, l_seg, s_eff, d_eff, z_dip)
        out.append(
            RibbonSegmentGeometry(
                row=ri,
                z_top_m=z,
                z_bot_m=z_bot,
                z_mid_m=z_mid,
                x_top_m=x,
                x_bot_m=x_bot,
                x_mid_m=x_mid,
                l_m=l_seg,
                is_flat=is_flat,
                dip_shallow_eff_rad=s_eff,
                dip_deep_eff_rad=d_eff,
            )
        )
        x, z = x_bot, z_bot
    return out


def _copy_single_row(rows: SlabRibbon, row: int, scale: float = 1.0, length_override: float | None = None) -> SlabRibbon:
    data = {f: np.array([getattr(rows, f)[row]]) for f in _RIBBON_FIELDS}
    if scale != 1.0:
        for name in _EXTENSIVE:
            data[name] = data[name] * scale
    if length_override is not None:
        data["down_dip_length_m"] = np.array([length_override], dtype=np.float64)
    return SlabRibbon(**data)


def _segment_660_split(
    seg: RibbonSegmentGeometry, planet_radius_m: float = lithosphere.PLANET_RADIUS_M,
) -> tuple[float, float, float, float]:
    """For a segment straddling the scaled 660 km horizon, return `(l_keep, f_keep, x_drop_mid, z_drop_mid)`."""
    scale = float(planet_radius_m) / lithosphere.PLANET_RADIUS_M
    z_dip = Z_DIP_TRANSITION_M * scale
    z_660 = Z_660_M * scale
    dip = seg.dip_deep_eff_rad if seg.z_top_m >= z_dip else seg.dip_shallow_eff_rad
    sin_dip = max(math.sin(dip), 1e-6)
    cos_dip = math.cos(dip)
    l_keep = min(max((z_660 - seg.z_top_m) / sin_dip, 0.0), seg.l_m)
    l_drop = seg.l_m - l_keep
    x_660 = seg.x_top_m + l_keep * cos_dip
    f_keep = l_keep / seg.l_m if seg.l_m > 0.0 else 1.0
    x_drop_mid = x_660 + 0.5 * l_drop * cos_dip
    z_drop_mid = 0.5 * (z_660 + seg.z_bot_m)
    return l_keep, f_keep, x_drop_mid, z_drop_mid


def freeze_dips_and_transfer_660(
    rows: SlabRibbon,
    inventory: SlabInventory,
    deep_dip_now_rad: float,
    midpoint: np.ndarray,
    upper_normal: np.ndarray,
    now_years: float,
    front_id: int,
    *,
    planet_radius_m: float = lithosphere.PLANET_RADIUS_M,
) -> tuple[SlabRibbon, SlabInventory]:
    """Freeze `dip_deep_rad` once a segment's top passes 125 km and transfer sub-660 km portions conservatively.

    Already-finite `dip_deep_rad` values are never overwritten. Straddling segments split by down-dip
    length fraction (with a 1 m roundoff tolerance so silent fronts never shed phantom parcels) so
    the kept ribbon ends at exact 660 km and the dropped parcel lands at its true 3-D projection and depth.
    """
    if not len(rows):
        return rows, inventory
    scale = float(planet_radius_m) / lithosphere.PLANET_RADIUS_M
    z_dip = Z_DIP_TRANSITION_M * scale
    z_660 = Z_660_M * scale
    segs = walk_ribbon_geometry(rows, fallback_deep_rad=deep_dip_now_rad, planet_radius_m=planet_radius_m)
    updated_deep = rows.dip_deep_rad.copy()
    flat_rad = math.radians(DIP_FLAT_DEG)
    kept_tables: list[SlabRibbon] = []

    for seg in segs:
        ri = seg.row
        if seg.z_top_m >= z_dip and not math.isfinite(updated_deep[ri]):
            updated_deep[ri] = flat_rad if seg.is_flat else float(deep_dip_now_rad)
        # Build a row view carrying the newly frozen deep dip.
        row_view = SlabRibbon(
            **{f: (updated_deep if f == "dip_deep_rad" else getattr(rows, f)) for f in _RIBBON_FIELDS}
        )
        if seg.z_top_m >= z_660:
            pos = project_along_great_circle(
                midpoint, upper_normal, seg.x_mid_m, planet_radius_m=planet_radius_m,
            )
            origin = ORIGIN_INITIAL if int(rows.window[ri]) < 0 else ORIGIN_DETACHED
            inventory = inventory_add(
                inventory, pos, float(rows.volume_m3[ri]), float(rows.load_n[ri]),
                float(rows.age_years[ri]), now_years, origin, front_id, depth_m=seg.z_mid_m,
            )
        elif seg.z_bot_m > z_660 + 1.0 and seg.l_m > 0.0:
            l_keep, f_keep, x_drop_mid, z_drop_mid = _segment_660_split(seg, planet_radius_m)
            l_drop = seg.l_m - l_keep
            f_drop = 1.0 - f_keep
            if l_drop > 1.0:
                if f_keep > 0.0:
                    kept_tables.append(_copy_single_row(row_view, ri, scale=f_keep, length_override=l_keep))
                pos = project_along_great_circle(
                    midpoint, upper_normal, x_drop_mid, planet_radius_m=planet_radius_m,
                )
                origin = ORIGIN_INITIAL if int(rows.window[ri]) < 0 else ORIGIN_DETACHED
                inventory = inventory_add(
                    inventory, pos, float(rows.volume_m3[ri]) * f_drop, float(rows.load_n[ri]) * f_drop,
                    float(rows.age_years[ri]), now_years, origin, front_id, depth_m=z_drop_mid,
                )
            else:
                kept_tables.append(_copy_single_row(row_view, ri))
        else:
            kept_tables.append(_copy_single_row(row_view, ri))

    kept = _concat(kept_tables) if kept_tables else SlabRibbon()
    return kept, inventory


def backfill_ribbon_geometry(
    ribbon: SlabRibbon, contact_fronts: list, plates_by_id: dict,
    *, planet_radius_m: float = lithosphere.PLANET_RADIUS_M,
) -> SlabRibbon:
    """Backfill missing/short Stage 1a geometry columns on a legacy `SlabRibbon` in place (#1271).

    Initializes absent pickle attributes before checking row count so even empty pre-change
    pickled tables survive v5 resaving. Order matters: `down_dip_length_m` first, then
    `dip_shallow_rad`, then a youngest-to-oldest walk to decide which segments reached/crossed
    `Z_DIP_TRANSITION_M` (125 km) for `dip_deep_rad`. Any column whose length already matches
    `len(ribbon)` is left untouched.
    """
    for attr in ("down_dip_length_m", "dip_shallow_rad", "dip_deep_rad"):
        if not hasattr(ribbon, attr):
            setattr(ribbon, attr, _empty(np.float64))
    n = len(ribbon)
    if n == 0:
        return ribbon
    need_len = len(ribbon.down_dip_length_m) != n
    need_shallow = len(ribbon.dip_shallow_rad) != n
    need_deep = len(ribbon.dip_deep_rad) != n
    if not (need_len or need_shallow or need_deep):
        return ribbon

    front_by_id = {int(f.front_id): f for f in contact_fronts}
    down_dip = ribbon.down_dip_length_m.copy() if not need_len else np.zeros(n, dtype=np.float64)
    dip_s = ribbon.dip_shallow_rad.copy() if not need_shallow else np.full(n, math.nan, dtype=np.float64)
    dip_d = ribbon.dip_deep_rad.copy() if not need_deep else np.full(n, math.nan, dtype=np.float64)
    flat_rad = math.radians(DIP_FLAT_DEG)
    scale = float(planet_radius_m) / lithosphere.PLANET_RADIUS_M
    z_dip = Z_DIP_TRANSITION_M * scale

    for fid in np.unique(ribbon.front_id):
        front = front_by_id.get(int(fid))
        front_len = max(float(front.length_m), 1.0) if front is not None else _BACKFILL_FALLBACK_LENGTH_M
        over_cont = _backfill_overriding_is_continental(front, plates_by_id)
        default_s, default_d = compute_dips_rad(over_cont)
        idx = np.flatnonzero(ribbon.front_id == fid)
        # Youngest-first (descending window) from surface z = 0 downward.
        idx = idx[np.argsort(-ribbon.window[idx], kind="stable")]
        z = 0.0
        for row in idx:
            if need_len:
                down_dip[row] = max(float(ribbon.area_m2[row]), 0.0) / front_len
            is_flat = float(ribbon.plateau_crust_m[row] + ribbon.arc_crust_m[row]) > H_FLAT_M
            if need_shallow:
                dip_s[row] = flat_rad if is_flat else default_s
            l_seg = max(float(down_dip[row]), 0.0)
            raw_s = float(dip_s[row])
            s_eff = flat_rad if is_flat else (raw_s if math.isfinite(raw_s) else default_s)
            d_eff = flat_rad if is_flat else default_d
            if need_deep and z >= z_dip:
                dip_d[row] = d_eff
            _, z_next, _, _ = _advance_segment(0.0, z, l_seg, s_eff, d_eff, z_dip)
            z = z_next

    ribbon.down_dip_length_m = down_dip
    ribbon.dip_shallow_rad = dip_s
    ribbon.dip_deep_rad = dip_d
    return ribbon


# --- Inventory operations --------------------------------------------------------------------

_INVENTORY_FIELDS = (
    "position", "depth_m", "volume_m3", "load_n", "age_years", "placed_years", "placed_depth_m", "origin", "front_id",
)


def inventory_add(
    inventory: SlabInventory,
    position: np.ndarray,
    volume_m3: float,
    load_n: float,
    age_years: float,
    placed_years: float,
    origin: int,
    front_id: int = -1,
    depth_m: float = 0.0,
) -> SlabInventory:
    """`inventory` plus one parcel at `position` (normalized here). Zero-volume parcels are dropped."""
    if volume_m3 <= 0.0 and load_n <= 0.0:
        return inventory
    pos = np.asarray(position, dtype=np.float64).reshape(1, 3)
    norm = float(np.linalg.norm(pos))
    pos = pos / norm if norm > 0.0 else pos
    rows = {
        "position": pos,
        "depth_m": np.array([depth_m]),
        "volume_m3": np.array([volume_m3]),
        "load_n": np.array([load_n]),
        "age_years": np.array([age_years]),
        "placed_years": np.array([placed_years]),
        "placed_depth_m": np.array([depth_m]),
        "origin": np.array([origin], dtype=np.int8),
        "front_id": np.array([front_id], dtype=np.int64),
    }
    return SlabInventory(*(np.concatenate([getattr(inventory, f), rows[f]]) for f in _INVENTORY_FIELDS))


def jam_break_time_years(age_years: float) -> float:
    """Break-off time `T_break(a)`: linear from 10 Myr (`a <= 20 Myr`) to 20 Myr (`a >= 60 Myr`).
    Undated (`NaN`/non-finite) age falls back to 40 Myr (`T_break = 15 Myr`)."""
    a = age_years if math.isfinite(age_years) else T_BREAK_UNDATED_AGE_YEARS
    if a <= T_BREAK_AGE_MIN_YEARS:
        return T_BREAK_MIN_YEARS
    if a >= T_BREAK_AGE_MAX_YEARS:
        return T_BREAK_MAX_YEARS
    frac = (a - T_BREAK_AGE_MIN_YEARS) / (T_BREAK_AGE_MAX_YEARS - T_BREAK_AGE_MIN_YEARS)
    return T_BREAK_MIN_YEARS + frac * (T_BREAK_MAX_YEARS - T_BREAK_MIN_YEARS)


def ribbon_necking_age_years(rows: SlabRibbon) -> float:
    """Area-weighted entry age of segments overlapping `[100, 300] km` (whole ribbon if none lie
    in that band; `T_BREAK_UNDATED_AGE_YEARS` if all contributing rows are undated)."""
    if not len(rows):
        return T_BREAK_UNDATED_AGE_YEARS
    segs = walk_ribbon_geometry(rows)
    band = [s.row for s in segs if s.z_bot_m > NECKING_Z_MIN_M and s.z_top_m < NECKING_Z_MAX_M]
    target = band if band else [s.row for s in segs]
    idx = np.array(target, dtype=np.int64)
    ages = rows.age_years[idx]
    areas = rows.area_m2[idx]
    dated = np.isfinite(ages) & (areas > 0.0)
    if not np.any(dated):
        return T_BREAK_UNDATED_AGE_YEARS
    w = areas[dated]
    return float(np.dot(ages[dated], w) / w.sum())


def detach_ribbon_rows_3d(
    rows: SlabRibbon,
    inventory: SlabInventory,
    midpoint: np.ndarray,
    upper_normal: np.ndarray | None,
    now_years: float,
    front_id: int,
    *,
    planet_radius_m: float = lithosphere.PLANET_RADIUS_M,
) -> SlabInventory:
    """Book every positive-volume/load segment of `rows` into `inventory` at its true 3-D surface
    projection and depth `z_mid_m` (never collapsing buried segments to `depth_m = 0`)."""
    if not len(rows):
        return inventory
    segs = walk_ribbon_geometry(rows, planet_radius_m=planet_radius_m)
    use_offset = upper_normal is not None and float(np.linalg.norm(upper_normal)) > 1e-12
    for seg in segs:
        ri = seg.row
        vol = float(rows.volume_m3[ri])
        load = float(rows.load_n[ri])
        if vol <= 0.0 and load <= 0.0:
            continue
        pos = (
            project_along_great_circle(midpoint, upper_normal, seg.x_mid_m, planet_radius_m=planet_radius_m)
            if use_offset else midpoint
        )
        origin = ORIGIN_INITIAL if int(rows.window[ri]) < 0 else ORIGIN_DETACHED
        inventory = inventory_add(
            inventory,
            pos,
            vol,
            load,
            float(rows.age_years[ri]),
            now_years,
            origin,
            front_id,
            depth_m=seg.z_mid_m,
        )
    return inventory


def inventory_concat(tables: list[SlabInventory]) -> SlabInventory:
    """Concatenate a list of `SlabInventory` tables in one allocation."""
    non_empty = [t for t in tables if len(t)]
    if not non_empty:
        return SlabInventory()
    if len(non_empty) == 1:
        return non_empty[0]
    return SlabInventory(*(np.concatenate([getattr(t, f) for t in non_empty]) for f in _INVENTORY_FIELDS))


def lower_mantle_travel_time_years(
    z_start_m: float, z_end_m: float, planet_radius_m: float = lithosphere.PLANET_RADIUS_M,
) -> float:
    """Exact travel time (yr) from `z_start_m` to `z_end_m` under the piecewise autonomous ODE
    (`50 mm/yr` above 660 km, linear `25 -> 12 mm/yr` on 660-1,700 km, `12 mm/yr` to 2,890 km),
    with the reference horizons scaled to the world's radius. The piecewise velocities stay
    fixed, so a larger world takes proportionally longer to sink a self-similar slab; RFC 0025
    §1 treats this as the documented constant-mm/yr interior scaling choice."""
    scale = float(planet_radius_m) / lithosphere.PLANET_RADIUS_M
    z0 = max(0.0, min(float(z_start_m) / scale, Z_CMB_M))
    z1 = max(0.0, min(float(z_end_m) / scale, Z_CMB_M))
    if z1 <= z0:
        return 0.0
    total = 0.0
    if z0 < Z_660_M:
        hi = min(z1, Z_660_M)
        total += (hi - z0) / V_UM_M_YR
        z0 = hi
    if z0 < Z_1700_M and z1 > z0:
        hi = min(z1, Z_1700_M)
        v0 = V_LM_660_M_YR - S_LM_PER_YR * (z0 - Z_660_M)
        v1 = V_LM_660_M_YR - S_LM_PER_YR * (hi - Z_660_M)
        total += math.log(v0 / v1) / S_LM_PER_YR
        z0 = hi
    if z1 > z0:
        total += (z1 - z0) / V_LM_1700_M_YR
    return total * scale


def sink_depth_m(
    z_start_m: float, dt_years: float, planet_radius_m: float = lithosphere.PLANET_RADIUS_M,
) -> float:
    """Exact closed-form depth (m) after sinking for `dt_years` from `z_start_m` (semigroup-exact)."""
    scale = float(planet_radius_m) / lithosphere.PLANET_RADIUS_M
    z = max(0.0, min(float(z_start_m) / scale, Z_CMB_M))
    dt = float(dt_years) / scale
    if dt <= 0.0 or z >= Z_CMB_M:
        return z * scale
    if z < Z_660_M:
        t_um = (Z_660_M - z) / V_UM_M_YR
        if dt <= t_um:
            return (z + V_UM_M_YR * dt) * scale
        z = Z_660_M
        dt -= t_um
    if z < Z_1700_M:
        v0 = V_LM_660_M_YR - S_LM_PER_YR * (z - Z_660_M)
        t_mid = math.log(v0 / V_LM_1700_M_YR) / S_LM_PER_YR
        if dt <= t_mid:
            return (Z_660_M + (V_LM_660_M_YR - v0 * math.exp(-S_LM_PER_YR * dt)) / S_LM_PER_YR) * scale
        z = Z_1700_M
        dt -= t_mid
    return min(Z_CMB_M, z + V_LM_1700_M_YR * dt) * scale


def _sink_depths_array(
    depths_m: np.ndarray, dt_years: np.ndarray,
    planet_radius_m: float = lithosphere.PLANET_RADIUS_M,
) -> np.ndarray:
    """Vectorized closed-form sinking matching `sink_depth_m` elementwise."""
    scale = float(planet_radius_m) / lithosphere.PLANET_RADIUS_M
    z = np.clip(depths_m.astype(np.float64, copy=True) / scale, 0.0, Z_CMB_M)
    dt = np.maximum(dt_years.astype(np.float64, copy=True) / scale, 0.0)
    # Region 1: upper mantle (0 .. 660 km).
    um = (z < Z_660_M) & (dt > 0.0)
    if np.any(um):
        t_um = (Z_660_M - z[um]) / V_UM_M_YR
        stay = dt[um] <= t_um
        z_new = np.where(stay, z[um] + V_UM_M_YR * dt[um], Z_660_M)
        dt_new = np.where(stay, 0.0, dt[um] - t_um)
        z[um] = z_new
        dt[um] = dt_new
    # Region 2: upper lower mantle (660 .. 1,700 km, linear velocity taper).
    mid = (z >= Z_660_M) & (z < Z_1700_M) & (dt > 0.0)
    if np.any(mid):
        v0 = V_LM_660_M_YR - S_LM_PER_YR * (z[mid] - Z_660_M)
        t_mid = np.log(v0 / V_LM_1700_M_YR) / S_LM_PER_YR
        stay = dt[mid] <= t_mid
        z_stay = Z_660_M + (V_LM_660_M_YR - v0 * np.exp(-S_LM_PER_YR * np.where(stay, dt[mid], 0.0))) / S_LM_PER_YR
        z[mid] = np.where(stay, z_stay, Z_1700_M)
        dt[mid] = np.where(stay, 0.0, dt[mid] - t_mid)
    # Region 3: deep lower mantle (1,700 .. 2,890 km, constant velocity).
    deep = (z >= Z_1700_M) & (z < Z_CMB_M) & (dt > 0.0)
    if np.any(deep):
        z[deep] = np.minimum(Z_CMB_M, z[deep] + V_LM_1700_M_YR * dt[deep])
    return z * scale


def coalesce_inventory(
    inventory: SlabInventory, planet_radius_m: float = lithosphere.PLANET_RADIUS_M,
) -> SlabInventory:
    """Deterministically coalesce parcels sharing `(hpix_nside16, depth_bin_25km, is_initial)` using fixed
    `floor(depth_m / 25 km)` bins (avoiding chained merges across a continuous sinking column).
    `ORIGIN_INITIAL` never mixes with non-initial parcels, conserving initial load attribution.
    Representative `(origin, front_id)` follows `(-volume_m3, origin, front_id, row_index)`.
    `placed_years` takes `min(placed_years)` (earliest constituent placement) to preserve the 500 Myr cap."""
    n = len(inventory)
    if n <= 1:
        return inventory
    hpix = xyz_to_healpix_nside16(inventory.position)
    depth_scale = float(planet_radius_m) / lithosphere.PLANET_RADIUS_M
    depth_bin = np.floor(inventory.depth_m / (INVENTORY_COALESCE_DEPTH_M * depth_scale)).astype(np.int64)
    is_initial = (inventory.origin == ORIGIN_INITIAL).astype(np.int8)
    row_idx = np.arange(n, dtype=np.int64)
    order = np.lexsort((row_idx, inventory.front_id, inventory.origin, -inventory.volume_m3, is_initial, depth_bin, hpix))
    hpix_s, dbin_s, init_s = hpix[order], depth_bin[order], is_initial[order]
    new_group = np.ones(n, dtype=bool)
    new_group[1:] = (hpix_s[1:] != hpix_s[:-1]) | (dbin_s[1:] != dbin_s[:-1]) | (init_s[1:] != init_s[:-1])
    starts = np.flatnonzero(new_group)
    if len(starts) == n:
        return inventory

    pos_s = inventory.position[order]
    dep_s = inventory.depth_m[order]
    vol_s = inventory.volume_m3[order]
    load_s = inventory.load_n[order]
    age_s = inventory.age_years[order]
    py_s = inventory.placed_years[order]
    pd_s = inventory.placed_depth_m[order]
    ori_s = inventory.origin[order]
    fid_s = inventory.front_id[order]

    vol_sum = np.add.reduceat(vol_s, starts)
    load_sum = np.add.reduceat(load_s, starts)
    # Fallback to uniform count weights inside any zero-volume group so positions/depths stay finite.
    safe_w = np.where(vol_s > 0.0, vol_s, 0.0)
    w_sum = np.add.reduceat(safe_w, starts)
    cnt = np.diff(np.append(starts, n)).astype(np.float64)
    has_vol = w_sum > 0.0
    denom = np.where(has_vol, w_sum, cnt)
    w_eff = safe_w if np.all(has_vol) else np.where(np.repeat(has_vol, cnt.astype(np.int64)), safe_w, 1.0)

    pos_sum = np.add.reduceat(pos_s * w_eff[:, None], starts, axis=0)
    norms = np.linalg.norm(pos_sum, axis=1, keepdims=True)
    pos_out = np.where(norms > 0.0, pos_sum / np.where(norms > 0.0, norms, 1.0), pos_s[starts])
    dep_out = np.add.reduceat(dep_s * w_eff, starts) / denom
    pd_out = np.add.reduceat(pd_s * w_eff, starts) / denom
    py_out = np.minimum.reduceat(py_s, starts)

    dated = np.isfinite(age_s) & (w_eff > 0.0)
    age_w = np.where(dated, w_eff, 0.0)
    age_w_sum = np.add.reduceat(age_w, starts)
    age_num = np.add.reduceat(np.where(dated, age_s * age_w, 0.0), starts)
    age_out = np.where(age_w_sum > 0.0, age_num / np.where(age_w_sum > 0.0, age_w_sum, 1.0), np.nan)

    return SlabInventory(
        position=pos_out,
        depth_m=dep_out,
        volume_m3=vol_sum,
        load_n=load_sum,
        age_years=age_out,
        placed_years=py_out,
        placed_depth_m=pd_out,
        origin=ori_s[starts],
        front_id=fid_s[starts],
    )


def advance_inventory(
    inventory: SlabInventory,
    ledger: SlabLedger,
    t1_years: float,
    dt_years: float,
    planet_radius_m: float = lithosphere.PLANET_RADIUS_M,
) -> SlabInventory:
    """Sink parcels to `t1_years`, assimilate those at CMB or `>= 500 Myr`, and coalesce deterministically."""
    if not len(inventory):
        return inventory
    dt_eff = np.minimum(float(dt_years), np.maximum(0.0, float(t1_years) - inventory.placed_years))
    new_depth = _sink_depths_array(inventory.depth_m, dt_eff, planet_radius_m)
    z_cmb = Z_CMB_M * float(planet_radius_m) / lithosphere.PLANET_RADIUS_M
    assimilate = (new_depth >= z_cmb) | ((float(t1_years) - inventory.placed_years) >= SAFETY_ASSIMILATION_YEARS)
    if np.any(assimilate):
        ledger.assimilated_m3 += float(inventory.volume_m3[assimilate].sum())
        keep = ~assimilate
        if not np.any(keep):
            return SlabInventory()
        sunk = SlabInventory(
            position=inventory.position[keep],
            depth_m=new_depth[keep],
            volume_m3=inventory.volume_m3[keep],
            load_n=inventory.load_n[keep],
            age_years=inventory.age_years[keep],
            placed_years=inventory.placed_years[keep],
            placed_depth_m=inventory.placed_depth_m[keep],
            origin=inventory.origin[keep],
            front_id=inventory.front_id[keep],
        )
    else:
        sunk = SlabInventory(
            position=inventory.position,
            depth_m=new_depth,
            volume_m3=inventory.volume_m3,
            load_n=inventory.load_n,
            age_years=inventory.age_years,
            placed_years=inventory.placed_years,
            placed_depth_m=inventory.placed_depth_m,
            origin=inventory.origin,
            front_id=inventory.front_id,
        )
    return coalesce_inventory(sunk, planet_radius_m)


def detach_ribbon(
    ribbon: SlabRibbon,
    inventory: SlabInventory,
    front_id: int,
    position: np.ndarray,
    now_years: float,
    share: float = 1.0,
    *,
    upper_normal: np.ndarray | None = None,
    planet_radius_m: float = lithosphere.PLANET_RADIUS_M,
) -> tuple[SlabRibbon, SlabInventory]:
    """Move `share` of `front_id`'s ribbon into the inventory at each segment's true 3-D surface
    projection and depth, stamped with the detachment time. The ledger is untouched."""
    rest, rows = ribbon_pop(ribbon, front_id)
    if not len(rows):
        return ribbon, inventory
    moved = ribbon_scaled(rows, share)
    kept = ribbon_scaled(rows, 1.0 - share)
    if share < 1.0:
        rest = ribbon_append(rest, kept)
    inventory = detach_ribbon_rows_3d(
        moved, inventory, position, upper_normal, now_years, front_id,
        planet_radius_m=planet_radius_m,
    )
    return rest, inventory
