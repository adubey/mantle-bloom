"""Fill overflowing closed basins at generation (#1285, probe B of #1279).

A generated world's relief leaves many closed depressions that would hold huge lakes. Real
basins that receive more water than they lose do not stay closed: they overflow, cut an outlet
and fill with sediment until they drain. `synthetic_relief.drain_land` already does this for
the basins it decides to open; this pass opens the rest that would overflow in the first step,
by the same priority flood (a drainage gradient of 0.01 m/km), raising the ground the way
sediment raises it: the raise is booked as mobile cover on the crust through isostatic
backing (`lithosphere.crustal_thickness_for_elevation`), so Hc, cover and elevation stay
consistent and the stress invariants hold.

Whether a basin overflows uses the water balance the lakes will see, as an approximation: rain
on the full lake plus the runoff of the rest of its catchment that stays on the surface, less
open-water evaporation (Fu-Budyko runoff against `breaching.open_water_evaporation_mm`, as the
lake supply pairs them). It ignores snow and glacier melt, the ice-free fraction, sublimation and
sub-cell hypsometry, which mostly make it fill less, not more. `overflow_fill` takes a groundwater
share and counts only `1 - share` of the catchment runoff (D7 of the #1285 plan), but generation runs the
fill with the bypass off (the world's share is switched on afterwards): the fill sizes basins
against the full runoff of the early, wet climate that carved them. Validated on 10 worlds: the
bypass applied afterwards cuts step-20 lake area by 15% more than a fill computed with it on.

The raise creates crustal volume at generation with no source reservoir: it is part of the
generated initial state, not a step's flux. `finish_generation` seeds the continental-ledger
baseline after the fill, so step ledgers start from the filled world.
"""

from dataclasses import asdict, dataclass, field
from collections.abc import Sequence
from typing import Any, Protocol


class BasinFillHost(Protocol):
    """Minimum host surface read/updated by overflowing basin fill."""

    plates: Sequence[Any]
    sea_level_m: float
    climate_cache: Any
    hydrology_cache: Any

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from . import lithosphere, planet, synthetic_relief
from .elevation_lines import effective_is_continental_from_codes
from .hydroclimate import breaching, lakes
from .hydroclimate.erosion import climate_grid_indices
from .plates import gather_node_positions


# Passes of "find overflowing basins, flood them" before giving up; filling one basin can
# change the catchment of its neighbours, so the pass repeats until none overflows.
MAX_PASSES = 20
# Raises below this are numerical noise and are not written (m).
MIN_RAISE_M = 1e-6


@dataclass
class FillReport:
    """What the fill did, for the generation log and the #1285 validation."""

    converged: bool = True
    raised_share_of_land: float = 0.0
    mean_raise_m: float = 0.0
    max_raise_m: float = 0.0
    fill_volume_km3: float = 0.0
    backing_error_m_p95: float = 0.0
    backing_error_m_max: float = 0.0
    land_area_ratio: float = 1.0
    depression_share_before: dict = field(default_factory=dict)
    depression_share_after: dict = field(default_factory=dict)
    pass_log: list = field(default_factory=list)

    @property
    def passes(self) -> int:
        return len(self.pass_log)

    def summary(self) -> str:
        """One line for the generation log, so the terrain cost travels with the saved world."""
        before, after = self.depression_share_before, self.depression_share_after
        return (
            f"Filled overflowing closed basins: {100.0 * self.raised_share_of_land:.1f}% of land raised "
            f"by {self.mean_raise_m:.0f} m on average (up to {self.max_raise_m:.0f} m, "
            f"{self.fill_volume_km3:,.0f} km3, {self.passes} passes, backing error "
            f"p95 {self.backing_error_m_p95:.1e}, max {self.backing_error_m_max:.1e} m); land above sea level x{self.land_area_ratio:.4f}; "
            f"{'' if self.converged else 'NOT CONVERGED after the pass limit; '}"
            f"closed depressions over 100 m deep {100.0 * before.get('100', 0.0):.1f}% -> "
            f"{100.0 * after.get('100', 0.0):.1f}% of land."
        )

    def to_dict(self) -> dict:
        return {**asdict(self), "passes": self.passes}


def _graphs(points: np.ndarray, neighbor_idx: np.ndarray, radius_km: float):
    """Reverse adjacency weighted by great-circle km (water reaching i came from a node listing
    i) and the undirected unweighted graph."""
    n, k = neighbor_idx.shape
    src = np.repeat(np.arange(n), k)
    dst = neighbor_idx.ravel()
    ok = dst >= 0
    chord = np.linalg.norm(points[src[ok]] - points[dst[ok]], axis=1)
    km = 2.0 * np.arcsin(np.clip(chord / 2.0, 0.0, 1.0)) * radius_km
    reverse = coo_matrix((km, (dst[ok], src[ok])), shape=(n, n)).tocsr()
    reverse.sort_indices()
    undirected = coo_matrix((np.ones(ok.sum()), (src[ok], dst[ok])), shape=(n, n)).tocsr()
    return reverse, (undirected + undirected.T).tocsr()


def _chain_end(nxt: np.ndarray) -> np.ndarray:
    """Last node of each chain node -> nxt[node] (-1 ends a chain), by pointer doubling."""
    jump = np.where(nxt >= 0, nxt, np.arange(len(nxt)))
    for _ in range(40):
        nj = jump[jump]
        if np.array_equal(nj, jump):
            break
        jump = nj
    return jump


def _descent_sink(z: np.ndarray, neighbor_idx: np.ndarray, ocean: np.ndarray) -> np.ndarray:
    """Steepest-descent end node for every node (an ocean node or a pit)."""
    rows = np.arange(len(z))
    zn = np.where(neighbor_idx >= 0, z[np.clip(neighbor_idx, 0, None)], np.inf)
    j = np.argmin(zn, axis=1)
    lower = zn[rows, j] < z
    return _chain_end(np.where(lower & ~ocean, neighbor_idx[rows, j], -1))


def depression_share(
    reverse, z: np.ndarray, ocean: np.ndarray, area_km2: np.ndarray, thresholds=(1.0, 100.0)
) -> dict:
    """Share of land more than each threshold (m) below the level water must reach to leave."""
    level = synthetic_relief._flood(reverse, np.where(ocean, z, np.inf), z, None)
    depth = np.where(np.isfinite(level), level - z, 0.0)
    land = ~ocean
    total = float(area_km2[land].sum())
    if total <= 0.0:
        return {str(int(t)): 0.0 for t in thresholds}
    return {str(int(t)): float(area_km2[land & (depth > t)].sum() / total) for t in thresholds}


def overflow_fill(
    z0: np.ndarray,
    ocean: np.ndarray,
    neighbor_idx: np.ndarray,
    reverse,
    undirected,
    area_km2: np.ndarray,
    precipitation_mm: np.ndarray,
    pet_mm: np.ndarray,
    groundwater_share: float,
    sea_level_m: float,
) -> tuple[np.ndarray, list[dict], bool]:
    """Return the filled elevation, a per-pass log and whether the loop settled (no closed basin
    overflowed) before `MAX_PASSES`.

    Each pass finds the closed land components, sums the water each would see (rain on its
    full surface plus the surface share of its catchment's runoff) against open-water
    evaporation over that surface, and floods the overflowing ones. A component holding a node
    at or below sea level stays closed, as in `drain_land`.
    """
    land = ~ocean
    runoff = breaching.runoff_mm(precipitation_mm, pet_mm) * (1.0 - groundwater_share)
    z = z0.copy()
    log: list[dict] = []
    converged = False
    for iteration in range(MAX_PASSES):
        spill = synthetic_relief._flood(reverse, np.where(ocean, z, np.inf), z, None)
        closed = land & np.isfinite(spill) & (spill > z + MIN_RAISE_M)
        if not closed.any():
            converged = True
            break
        idx = np.flatnonzero(closed)
        ncomp, comp = connected_components(undirected[closed][:, closed], directed=False)
        label = np.full(len(z), -1)
        label[idx] = comp
        in_comp = label >= 0
        catch = np.where(land, label[_descent_sink(z, neighbor_idx, ocean)], -1)
        outside = (catch >= 0) & ~in_comp
        # bincount of an empty selection is integer-typed, so build supply as a float array.
        supply = np.bincount(catch[outside], weights=(runoff * area_km2)[outside], minlength=ncomp).astype(float)
        supply += np.bincount(label[in_comp], weights=(precipitation_mm * area_km2)[in_comp], minlength=ncomp)
        loss = np.bincount(label[in_comp], weights=(pet_mm * area_km2)[in_comp], minlength=ncomp)
        holed = np.bincount(label[in_comp], weights=(z[in_comp] <= sea_level_m).astype(float), minlength=ncomp) > 0
        overflow = (supply > loss) & ~holed
        comp_area = np.bincount(label[in_comp], weights=area_km2[in_comp], minlength=ncomp)
        log.append({
            "pass": iteration, "closed_basins": int(ncomp), "overflowing": int(overflow.sum()),
            "overflowing_km2": float(comp_area[overflow].sum()), "kept_km2": float(comp_area[~overflow].sum()),
            "holed": int(holed.sum()),
        })
        if not overflow.any():
            converged = True
            break
        # Every node of a basin that stays closed is a flood seed at its own height, so the flood
        # neither raises it nor routes another basin's outlet across it.
        seeds = np.where(ocean, z, np.inf)
        kept = in_comp & ~overflow[np.where(in_comp, label, 0)]
        seeds[kept] = z[kept]
        level = synthetic_relief._flood(reverse, seeds, z, synthetic_relief.DRAIN_GRADIENT_M_PER_KM * reverse.data)
        z = np.where(land & np.isfinite(level), np.maximum(z, level), z)
    return z, log, converged


def write_raise(world: BasinFillHost, z_target: np.ndarray) -> None:
    """Raise each plate's columns to `z_target` where it is higher, booking the raise as
    mobile cover (continental) backed by the inverse isostasy of the column."""
    _, plates = gather_node_positions(world.plates)
    offset = 0
    for plate in plates:
        n = len(plate.cell_keys)
        sl = slice(offset, offset + n)
        offset += n
        z_old = plate.collect("elevation")
        up = z_target[sl] > z_old + MIN_RAISE_M
        if not up.any():
            continue
        hm = plate.collect("mantle_lithosphere_thickness_m")
        rho = lithosphere.node_crust_density(plate.collect("crust_type_code"), plate.crust_type)
        hc_old = plate.collect("crustal_thickness_m")
        # Shift Hc by the inverse-isostasy difference, which cancels any offset (such as ice-load
        # deflection) between the stored elevation and the bare column's.
        d_hc = (
            lithosphere.crustal_thickness_for_elevation(np.where(up, z_target[sl], z_old), hm, rho)
            - lithosphere.crustal_thickness_for_elevation(z_old, hm, rho)
        )
        d_hc = np.where(up, np.maximum(d_hc, 0.0), 0.0)
        # Never push Hc past the gravity-dependent cap (the step clamp would otherwise remove it
        # after the ledgers are seeded); a node near the cap takes only the headroom it has, and
        # the report measures the terrain actually achieved.
        cap_hc = lithosphere.max_crustal_thickness_m(float(getattr(plate, "surface_gravity_m_s2", lithosphere.GRAVITY_M_S2)))
        d_hc = np.minimum(d_hc, np.maximum(cap_hc - hc_old, 0.0))
        # Only continental crust's raise is continental-derived cover; an oceanic-coded node is
        # booked as plain cover.
        continental = effective_is_continental_from_codes(
            plate.collect("crust_type_code"), plate.crust_type == "continental"
        )
        plate.set_fields_on_plate(
            crustal_thickness_m=hc_old + d_hc,
            mobile_cover_m=plate.collect("mobile_cover_m") + d_hc,
            mobile_cover_continental_m=plate.collect("mobile_cover_continental_m") + np.where(continental, d_hc, 0.0),
        )
        lithosphere.sync_plate_elevation(plate)


def fill_overflowing_basins(world: BasinFillHost) -> FillReport:
    """Fill every closed basin that would overflow, in place, from the world's hydrology cache.

    Needs `world.hydrology_cache` and `world.climate_cache` (generation has both after its
    river bootstrap). Returns a `FillReport`; a world with nothing to fill is untouched.
    """
    cache = world.hydrology_cache
    climate_cache = world.climate_cache
    points = np.asarray(cache.points)
    neighbor_idx = np.asarray(cache.neighbor_idx)
    ocean = np.asarray(cache.is_ocean)
    hypsometry = cache.hypsometry or lakes.CellHypsometry.whole_cells(cache.elevation, planet.radius_km(world))
    area_km2 = np.asarray(hypsometry.area_m2) / 1e6
    reverse, undirected = _graphs(points, neighbor_idx, planet.radius_km(world))
    rows, cols = climate_grid_indices(points, *climate_cache.precipitation_mm.shape)
    precipitation_mm = np.asarray(climate_cache.precipitation_mm)[rows, cols]
    pet_mm = breaching.open_water_evaporation_mm(np.asarray(climate_cache.air_temperature_c)[rows, cols])
    z_before = np.asarray(cache.elevation, dtype=float)
    land = ~ocean
    report = FillReport(depression_share_before=depression_share(reverse, z_before, ocean, area_km2))
    z_fill, log, converged = overflow_fill(
        z_before, ocean, neighbor_idx, reverse, undirected, area_km2, precipitation_mm, pet_mm,
        float(getattr(world, "groundwater_share", 0.0)), float(world.sea_level_m),
    )
    report.pass_log = log
    report.converged = converged
    raised = land & (z_fill > z_before + MIN_RAISE_M)
    # If nothing is raised, the after-fill share is the before-fill share.
    report.depression_share_after = report.depression_share_before
    if not raised.any():
        return report
    write_raise(world, z_fill)
    _, plates = gather_node_positions(world.plates)
    z_after = np.concatenate([p.collect("elevation") for p in plates])
    err = np.abs(z_after - z_fill)[raised]  # a raise the crust cap cut short shows up here
    # The terrain cost is what was realized, not what was asked for.
    realized = land & (z_after > z_before + MIN_RAISE_M)
    land_km2 = float(area_km2[land].sum())
    if realized.any():
        delta = (z_after - z_before)[realized]
        realized_km2 = float(area_km2[realized].sum())
        report.raised_share_of_land = realized_km2 / land_km2
        report.mean_raise_m = float(np.dot(delta, area_km2[realized]) / realized_km2)
        report.max_raise_m = float(delta.max())
        report.fill_volume_km3 = float(np.dot(delta, area_km2[realized]) / 1e3)
    report.backing_error_m_p95 = float(np.percentile(err, 95))
    report.backing_error_m_max = float(err.max())
    report.depression_share_after = depression_share(reverse, z_after, ocean, area_km2)
    above_before = float(area_km2[land & (z_before > world.sea_level_m)].sum())
    above_after = float(area_km2[land & (z_after > world.sea_level_m)].sum())
    report.land_area_ratio = above_after / above_before if above_before > 0.0 else 1.0
    return report
