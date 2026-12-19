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

from . import geometry, healpix_grid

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


def backfill_ribbon_geometry(ribbon: SlabRibbon, contact_fronts: list, plates_by_id: dict) -> SlabRibbon:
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
            s_eff = flat_rad if is_flat else float(dip_s[row])
            d_eff = flat_rad if is_flat else default_d
            sin_s = max(math.sin(s_eff), 1e-6)
            sin_d = max(math.sin(d_eff), 1e-6)
            if z < Z_DIP_TRANSITION_M:
                z_end_shallow = z + l_seg * sin_s
                if z_end_shallow <= Z_DIP_TRANSITION_M:
                    z = z_end_shallow
                else:
                    l_above = (Z_DIP_TRANSITION_M - z) / sin_s
                    z = Z_DIP_TRANSITION_M + (l_seg - l_above) * sin_d
                    if need_deep:
                        dip_d[row] = d_eff
            else:
                z += l_seg * sin_d
                if need_deep:
                    dip_d[row] = d_eff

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


def ribbon_totals(rows: SlabRibbon) -> tuple[float, float, float]:
    """`(volume, load, area-weighted age)` of a set of ribbon rows; age NaN if no row is dated."""
    volume, load = float(rows.volume_m3.sum()), float(rows.load_n.sum())
    dated = np.isfinite(rows.age_years) & (rows.area_m2 > 0.0)
    w = rows.area_m2[dated]
    age = float(np.dot(rows.age_years[dated], w) / w.sum()) if w.sum() > 0.0 else float("nan")
    return volume, load, age


def detach_ribbon(
    ribbon: SlabRibbon,
    inventory: SlabInventory,
    front_id: int,
    position: np.ndarray,
    now_years: float,
    share: float = 1.0,
) -> tuple[SlabRibbon, SlabInventory]:
    """Move `share` of `front_id`'s ribbon into the inventory as one parcel at `position`, at the surface, stamped with
    the detachment time. The volume leaves one reservoir and enters the other whole, so the ledger is untouched."""
    rest, rows = ribbon_pop(ribbon, front_id)
    if not len(rows):
        return ribbon, inventory
    moved = ribbon_scaled(rows, share)
    kept = ribbon_scaled(rows, 1.0 - share)
    if share < 1.0:
        rest = ribbon_append(rest, kept)
    volume, load, age = ribbon_totals(moved)
    inventory = inventory_add(inventory, position, volume, load, age, now_years, ORIGIN_DETACHED, front_id)
    return rest, inventory
