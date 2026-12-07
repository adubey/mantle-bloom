"""Slab ribbons, the slab inventory and their live ledger (RFC 0023, Phase 1a; #1174).

A trench's subducted ocean floor stays in the model instead of leaving it. Three flat-array tables hold it, so a
save carries them as a handful of `.npy` entries (`npz_save` packs a dataclass of arrays directly) and every later
phase reads fields that already exist (RFC 0023, "Runtime and saves"):

- `SlabRibbon`: one row per (front, 1 Myr entry window) of ocean floor that went down at a front's attached side:
  routed volume, consumed area, area-weighted floor age at entry, load `W_k` (N, never negative), and the plateau and
  arc crust it carried. Volume, area and load are additive; age and crust thickness are area-weighted means.
- `SlabInventory`: parcels no longer attached to a plate (detached, below 660 km, or removed where no front was),
  each with a position, depth, volume, load and the world time and depth it was last placed at.
- `SlabLedger`: the live account `ribbons + inventory + assimilated == opening_balance + routed_subduction`.

Nothing here reads a force. In Phase 1a the tables are written beside the unchanged model, only when
`World.slab_memory` or `World.slab_diagnostics` is on, and no consumer reads them.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

# Entry windows are this long, so a 5 Myr step fills the same windows five 1 Myr steps would.
WINDOW_YEARS = 1_000_000.0

# `SlabInventory.origin` codes: where a parcel came from.
ORIGIN_UNFRONTED = 0  # removed where no front covered the cell
ORIGIN_CONTINENTAL = 1  # a continental cell's mantle lithosphere (#177 margins, or a continent following its slab)
ORIGIN_OTHER_SIDE = 2  # removed at the non-attached side of a front
ORIGIN_DETACHED = 3  # a ribbon that detached, died, was retired or lost its plate
ORIGIN_INITIAL = 4  # an initial slab (Phase 1c)

# Relative closure the live identity must hold to.
LEDGER_RTOL = 1e-9

_INTENSIVE = ("age_years", "plateau_crust_m", "arc_crust_m")
_EXTENSIVE = ("volume_m3", "area_m2", "load_n")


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


# --- Ribbon table operations -----------------------------------------------------------------


def _rows(ribbon: SlabRibbon, keep: np.ndarray) -> SlabRibbon:
    return SlabRibbon(*(getattr(ribbon, f)[keep] for f in _RIBBON_FIELDS))


_RIBBON_FIELDS = ("front_id", "window", "volume_m3", "area_m2", "age_years", "load_n", "plateau_crust_m", "arc_crust_m")


def _concat(tables: list[SlabRibbon]) -> SlabRibbon:
    return SlabRibbon(*(np.concatenate([getattr(t, f) for t in tables]) for f in _RIBBON_FIELDS))


def coalesce(ribbon: SlabRibbon) -> SlabRibbon:
    """One row per (front, window): volumes, areas and loads summed, age and crust thickness area-weighted, sorted by
    (front, window). Two equal fronts merging therefore do not double a slab's depth (RFC 0023, Phase 2 ribbon)."""
    if not len(ribbon):
        return SlabRibbon()
    order = np.lexsort((ribbon.window, ribbon.front_id))
    t = _rows(ribbon, order)
    new = np.concatenate([[True], (t.front_id[1:] != t.front_id[:-1]) | (t.window[1:] != t.window[:-1])])
    starts = np.flatnonzero(new)
    out = {"front_id": t.front_id[starts], "window": t.window[starts]}
    for name in _EXTENSIVE:
        out[name] = np.add.reduceat(getattr(t, name), starts)
    for name in _INTENSIVE:
        values = getattr(t, name)
        # An undated window (NaN age) stays NaN; a mixed one averages what is dated.
        dated = np.isfinite(values) & (t.area_m2 > 0.0)
        w = np.where(dated, t.area_m2, 0.0)
        wsum = np.add.reduceat(w, starts)
        mean = np.add.reduceat(np.where(dated, values, 0.0) * w, starts) / np.where(wsum > 0.0, wsum, 1.0)
        out[name] = np.where(wsum > 0.0, mean, np.nan if name == "age_years" else 0.0)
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
) -> SlabRibbon:
    """`ribbon` plus one step's removals at `front_id`, spread over the entry windows the step overlaps by time. Volume,
    area and load split in proportion; age and crust thickness are intensive and repeat. Returns the new table."""
    windows, share = window_split(t0_years, t1_years)
    n = len(windows)
    new = SlabRibbon(
        front_id=np.full(n, front_id, dtype=np.int64),
        window=windows,
        volume_m3=volume_m3 * share,
        area_m2=area_m2 * share,
        age_years=np.full(n, age_years),
        load_n=load_n * share,
        plateau_crust_m=np.full(n, plateau_crust_m),
        arc_crust_m=np.full(n, arc_crust_m),
    )
    return coalesce(_concat([ribbon, new]))


def ribbon_pop(ribbon: SlabRibbon, front_id: int) -> tuple[SlabRibbon, SlabRibbon]:
    """`(rest, rows)`: the table without `front_id`'s rows, and those rows."""
    mine = ribbon.front_id == front_id
    return _rows(ribbon, ~mine), _rows(ribbon, mine)


def ribbon_scaled(rows: SlabRibbon, share: float, front_id: int | None = None) -> SlabRibbon:
    """`rows` with volume, area and load multiplied by `share` (an along-strike share: ribbon volume is divided, never
    copied), optionally relabelled to `front_id`."""
    out = SlabRibbon(*(getattr(rows, f).copy() for f in _RIBBON_FIELDS))
    for name in _EXTENSIVE:
        setattr(out, name, getattr(out, name) * share)
    if front_id is not None:
        out.front_id = np.full(len(out), front_id, dtype=np.int64)
    return out


def ribbon_append(ribbon: SlabRibbon, rows: SlabRibbon) -> SlabRibbon:
    """`ribbon` plus `rows`, coalesced by entry window."""
    return coalesce(_concat([ribbon, rows])) if len(rows) else ribbon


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
