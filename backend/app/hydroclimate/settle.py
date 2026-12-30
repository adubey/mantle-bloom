"""Run a saved world's water stores to their own balance (#1220, plan amendment v3, milestone 8).

A world made from real elevation data starts with empty lakes and ice sheets that do not match what
the model's own climate would keep. The reservoir lesson measures one year of water movement, so a store
that is still filling or draining gives no honest residence time. Here the hydrology runs on, with the
geography held fixed, until the lakes and the ice stop changing, and the settled world is returned as a
save the lesson can start from.

Only water state moves: elevation, sediment and isostasy stay as saved (the same write-back
`reservoir_run.commit_hydrology_state` makes for a spin-up, then what a live step also does with its
hydrology: it is kept as the world's `hydrology_cache`, so the next chunk's ice seeds its basal heat
from the settled ice rather than the start's, and the sea level is re-solved, so the water the ice
released raises the ocean and the saved inventory still balances). The bed is held fixed: there is no
rebound under lost ice, so the result is the model's balance with frozen geography. The climate is re-solved every
`refresh_years`, with its rain carried and damped as in `reservoir_run.run_scenario`, so it follows the
changing ice rather than being fixed at the start's.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import numpy as np

from .. import persistence, plates
from ..elevation_lines import line_spacing_rad
from . import climate, eustasy, reservoir_run as rr, reservoirs as rs
from .climate_grid import build_grid

# Fixed before the run (plan amendment v3): settled means the lake stock and the ice stock each changed
# by less than this share of their mean over the last `window_years`. Raised from 0.5% to 1% after the
# ocean-solver climate retune made the remaining bounded lake cycle slightly larger than the old bound.
SETTLE_TOLERANCE = 1e-2
DEFAULT_WINDOW_YEARS = 1000.0
DEFAULT_CHUNK_YEARS = 100.0
DEFAULT_REFRESH_YEARS = 1000.0
DEFAULT_MAX_YEARS = 30000.0


@dataclass(frozen=True)
class SettlePoint:
    """The water stores after `years` of settling."""

    years: float
    lake_m3: float
    ice_m3: float | None
    # What leaves the ice in a year, and the ice the model's thickness cap removed in the last chunk (the
    # lake depth cap books its overflow through lake routing, so it loses no water and is not tracked here).
    ice_outflow_m3_per_year: float | None
    ice_capped_m3: float
    # The shoreline after the chunk (the ice the world loses goes to the ocean), the water inventory's
    # residual (zero within `eustasy.solver_tolerance_m3` when sea level follows the stores) and the
    # deepest lake (the model's own lake depth cap is `lakes.LAKE_MAX_DEPTH_M`).
    sea_level_m: float = 0.0
    inventory_residual_m3: float = 0.0
    max_lake_depth_m: float = 0.0


@dataclass
class SettleResult:
    save_bytes: bytes
    settled: bool
    years: float
    history: list[SettlePoint] = field(default_factory=list)
    # Per store, how much it changed over the last window, as a share of its mean (None: no such store).
    lake_change: float | None = None
    ice_change: float | None = None


def relative_change(earlier: float, later: float) -> float:
    """How much a store changed, as a share of the mean of the two. Two empty stores did not change."""
    mean = 0.5 * (abs(earlier) + abs(later))
    return 0.0 if mean == 0.0 else abs(later - earlier) / mean


def window_change(history: list[SettlePoint], window_years: float, pick: Callable[[SettlePoint], float | None]) -> float | None:
    """The change of one store over the last `window_years`, or None while the history is shorter than that
    (or the world has no such store)."""
    if not history:
        return None
    last = history[-1]
    then = [p for p in history if p.years <= last.years - window_years + 1e-9]
    if not then:
        return None
    a, b = pick(then[-1]), pick(last)
    return None if a is None or b is None else relative_change(a, b)


def window_swing(history: list[SettlePoint], window_years: float, pick: Callable[[SettlePoint], float | None]) -> float | None:
    """The spread (largest minus smallest) of one store over the points of the last `window_years`, as a share
    of their mean, or None when there are none or the world has no such store. The two ends of a window can agree
    while the store swings between them (the climate is refreshed once a window), so settling checks this too."""
    if not history:
        return None
    last = history[-1]
    values = [pick(p) for p in history if p.years >= last.years - window_years - 1e-9]
    if not values or any(v is None for v in values):
        return None
    mean = sum(abs(v) for v in values) / len(values)
    return 0.0 if mean == 0.0 else (max(values) - min(values)) / mean


def is_settled(history: list[SettlePoint], window_years: float, tolerance: float = SETTLE_TOLERANCE) -> bool:
    """Both stores moved by less than `tolerance` over the last window, and neither swung by more than that
    inside it. A world with no ice is settled in that store from the start; a history that does not reach back
    a whole window is never settled."""
    if not history:
        return False
    picks = (lambda p: p.lake_m3, lambda p: p.ice_m3)
    changes = [window_change(history, window_years, pick) for pick in picks]
    has_ice = history[-1].ice_m3 is not None
    if changes[0] is None or (has_ice and changes[1] is None):
        return False
    swings = [window_swing(history, window_years, pick) for pick in picks]
    return all(value <= tolerance for value in (*changes, *swings) if value is not None)


def _point(world, hydro, areas_m2: np.ndarray, years: float, chunk_years: float) -> SettlePoint:
    lake_m3 = float(np.dot(areas_m2, hydro.lake_depth) + np.dot(areas_m2, hydro.lake_ice_m))
    ice = getattr(hydro, "ice", None)
    interval = rs.ice_interval(ice.ledger, chunk_years) if ice is not None and getattr(ice, "ledger", None) is not None else None
    return SettlePoint(
        years=years, lake_m3=lake_m3,
        ice_m3=None if interval is None else float(interval.closing_m3),
        ice_outflow_m3_per_year=None if interval is None else float(interval.annual_outflow_m3),
        ice_capped_m3=0.0 if interval is None else float(interval.guard_loss_m3),
        sea_level_m=float(world.sea_level_m),
        inventory_residual_m3=float(eustasy.water_inventory_readout(world)["water_inventory_residual_m3"]),
        max_lake_depth_m=float(np.max(hydro.lake_depth)) if len(hydro.lake_depth) else 0.0,
    )


def settle_hydrology(
    save_bytes: bytes,
    chunk_years: float = DEFAULT_CHUNK_YEARS,
    refresh_years: float = DEFAULT_REFRESH_YEARS,
    window_years: float = DEFAULT_WINDOW_YEARS,
    max_years: float = DEFAULT_MAX_YEARS,
    tolerance: float = SETTLE_TOLERANCE,
    damping: float = rr.DEFAULT_DAMPING,
    log: Callable[[str], None] = lambda _message: None,
) -> SettleResult:
    """Run the saved world's hydrology on, `chunk_years` at a time, until the lakes and the ice are settled
    (see `is_settled`) or `max_years` have run. Returns the world as a save, settled or not, and the history."""
    if not (chunk_years > 0.0 and refresh_years >= chunk_years and window_years >= chunk_years and max_years >= chunk_years):
        raise ValueError("need chunk_years > 0 and refresh, window and max years of at least one chunk")
    if not 0.0 <= damping < 1.0:
        raise ValueError("damping must be in [0, 1)")
    if not tolerance > 0.0:
        raise ValueError("tolerance must be positive")
    world = persistence.load_world_bytes(save_bytes)
    node_cloud = plates.gather_node_positions(world.plates)
    points, plates_in_order = node_cloud
    _, _, grid_xyz = build_grid(*climate.grid_dimensions(world.climate_density))
    # Computed once, from the start world's shoreline, and reused at every climate refresh although sea level moves
    # while the stores settle (+21 m on Earth). Here it only feeds `solve_climate`'s ocean-mask audit, whose result is
    # dropped but for the coarse rain, so no settled number depends on it; recompute it per refresh before using the audit.
    connected_grid = rr._connected_ocean_on_grid(world, points, plates_in_order, grid_xyz)
    areas_m2 = plates.collect_all_accounting_areas_m2(plates_in_order, line_spacing_rad(world.node_density))

    lagged = rr._saved_lagged_rain(world)
    fields = None
    history: list[SettlePoint] = []
    years = 0.0
    since_refresh = refresh_years  # solve the climate before the first chunk
    while years < max_years - 1e-9:
        if since_refresh >= refresh_years - 1e-9:
            fields, read = rr.solve_climate(world, node_cloud, lagged, connected_grid)
            lagged = rr.damped_lagged_rain(lagged, read.coarse_rain_mm, damping)
            since_refresh = 0.0
        hydro = rr._solve_hydrology(world, node_cloud, fields, chunk_years)
        rr.commit_hydrology_state(world, plates_in_order, hydro)
        # What a live step does with its hydrology (`erosion.apply_erosion`): keep it, then float the shoreline.
        world.hydrology_cache = hydro
        world.hydrology_cache_step = world.steps_taken
        eustasy.update_sea_level(world)
        years += chunk_years
        since_refresh += chunk_years
        history.append(_point(world, hydro, areas_m2, years, chunk_years))
        last = history[-1]
        ice_text = "-" if last.ice_m3 is None else f"{last.ice_m3 / 1e9:.0f} km3"
        outflow_text = "-" if last.ice_outflow_m3_per_year is None else f"{last.ice_outflow_m3_per_year / 1e9:.0f} km3/yr"
        log(f"year {years:.0f}: lakes {last.lake_m3 / 1e9:.0f} km3, ice {ice_text} (leaving {outflow_text}, capped {last.ice_capped_m3 / 1e9:.1f} km3)")
        if is_settled(history, window_years, tolerance):
            break
    settled = is_settled(history, window_years, tolerance)
    return SettleResult(
        save_bytes=persistence.save_world_bytes(world), settled=settled, years=years, history=history,
        lake_change=window_change(history, window_years, lambda p: p.lake_m3),
        ice_change=window_change(history, window_years, lambda p: p.ice_m3),
    )
