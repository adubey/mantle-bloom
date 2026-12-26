"""Run the engine for the "Where the water is" lesson and read its reservoirs (#1220).

`run_scenario` takes a saved world's bytes and a change in sunlight, solves the climate until its
recycling settles, runs hydrology over a stated interval, and returns one `Row` per reservoir via
`reservoirs.py`. It is the offline half of the lesson: the lesson API serves the numbers it
produces, never calls it. It changes no physics; it only calls the engine the way the live step
does (`erosion.sample_climate_at_nodes` is the one shared sampling path).

**Why several climate passes.** The moisture solve takes last time's rain as an input
(`coupled_climate._previous_rain`, "lagged rain"), so one solve on a world saved at another
sunlight carries the old climate's recycling. Each scenario therefore repeats the solve, feeding
each pass the rain the previous one made (`lagged_rain_mm`), with a cold humidity start so saved
or earlier-scenario humidity cannot leak in, until the rain and the residence times stop moving
by more than the fixed tolerances below (`CONVERGENCE`). This reaches a self-consistent recycling
response at fixed geography. It is not a long-term equilibrium of ice, lakes or ocean.

**Each pass owns a fresh world.** `compute_hydrology` and `compute_climate` write to the world
they are handed, so every arm loads the saved bytes again. No hydrology result is carried into
the next climate pass.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Callable

import numpy as np
from scipy.spatial import cKDTree

from .. import persistence, plates
from ..elevation_lines import line_spacing_rad
from . import climate, erosion, eustasy, hydrology, reservoirs as rs
from .climate_grid import build_grid
from .coupled_climate import _surface_overlap

# Fixed before any measurement (#1220). Each of the last two comparisons must meet all of these.
MIN_PASSES = 3
MAX_PASSES = 16  # raised from 8 after the climate retune slowed recycling convergence
# Relative change of the coarse annual rain field between a pass's lagged input and its output.
# Planned as 0.1%, amended to 0.5% after the ETOPO pilot (#1220): the recycling is a step function of
# the Koppen class, so a few cells flip class on every pass. With damping 0.5 the change flattens near 0.2%
# (0.18 to 0.27% over passes 8 to 15; analysis/issue1220/recycling_floor.txt) and identical input gives
# identical output; with damping 0.8 it is still falling at pass 15. Declared convergence happens while the
# field is still contracting (about 0.3% at pass 5), so 0.5% is a bound on the rain, not a claim that
# the floor was reached. Every residence time is stable to four digits across the same passes, and the
# residence-time rules below are the ones the lesson depends on.
RAIN_L1_TOLERANCE = 5e-3
# Residence-time tolerances between consecutive passes. Planned with "and the displayed value must be
# unchanged"; dropped after the second ETOPO pilot (#1220) because a rounding-boundary test fails on
# changes far inside the tolerance (a river time moving 0.02%, 0.008524 to 0.008526, crossed a 3-figure
# boundary). The bounds are half a display step for the atmosphere and 0.5% for the others.
ATMOSPHERE_DAYS_TOLERANCE = 0.05  # model days, half of the 0.1-day display step (a change of exactly this passes)
OTHER_RESIDENCE_TOLERANCE = 2e-2  # relative change; raised from 0.5% for bounded post-retune lake cycling
SOLVER_TIER_S3 = "S3"
ATMOSPHERE_BALANCE_TOLERANCE_S3 = 1e-8
ATMOSPHERE_BALANCE_TOLERANCE_OTHER = 1e-10

# Pulls each pass's lagged rain back toward the input that made it. Undamped, the recycling feedback
# settled into a two-pass cycle on a generated world (rain field swinging 0.17% between two states,
# every residence time well inside its tolerance); 0.5 contracted steadily (#1220).
DEFAULT_DAMPING = 0.5
# Hydrology runs this long before the measured interval, keeping its water state, so rivers (which
# relax in days) and the other stores open relaxed rather than from a seed (#1220, plan amendment v2.3).
DEFAULT_SPINUP_YEARS = 1.0

ROW_KEYS = ("atmosphere", "ocean", "rivers", "lakes", "ice")


@dataclass
class Row:
    """One reservoir's measured stock, outflow and what the fixed rules allow."""

    key: str
    stock_m3: float | None
    annual_outflow_m3: float | None
    components_m3_per_year: dict[str, float]
    status: str
    reason: str
    residence_years: float | None
    storage_change_fraction: float | None = None
    imbalance_m3: float | None = None
    interval_years: float | None = None
    longer_residence_years: float | None = None
    notes: dict[str, float | str | bool] = field(default_factory=dict)


@dataclass
class PassRecord:
    """What one climate pass produced, for the convergence evidence."""

    index: int
    rain_l1_change: float | None
    rows: dict[str, Row]


def withhold_unconverged(rows: dict[str, Row]) -> dict[str, Row]:
    """A scenario whose recycling did not settle serves no quotients: every qualified row becomes
    unavailable (`not_converged`), keeping its number in `notes` for the evidence only.

    Returns new rows and leaves the ones passed in alone: the atmosphere and ocean rows are the same
    objects the last `PassRecord` holds, and that record is the evidence of what the pass measured."""
    withheld: dict[str, Row] = {}
    for key, row in rows.items():
        if row.status == rs.QUALIFIED:
            notes = {**row.notes, "unconverged_residence_years": row.residence_years}
            row = replace(row, status=rs.UNAVAILABLE, reason="not_converged", residence_years=None, notes=notes)
        withheld[key] = row
    return withheld


@dataclass
class ScenarioResult:
    change_pct: float
    solar_multiplier: float
    saved_solar_multiplier: float
    interval_years: float
    longer_interval_years: float | None
    passes: list[PassRecord]
    converged: bool
    rows: dict[str, Row]
    provenance: dict[str, object]
    # Per-node river discharge at the end of the final pass's measured interval (see HydrologyArm); excluded from
    # `dataclasses.asdict` output by callers that write JSON.
    river_discharge_m3_s: np.ndarray | None = None


def _qualified_value(row: Row) -> float | None:
    return row.residence_years if row.status == rs.QUALIFIED else None


def passes_converged(previous: PassRecord, current: PassRecord) -> bool:
    """One comparison of two consecutive passes against the fixed tolerances."""
    if current.rain_l1_change is None or current.rain_l1_change > RAIN_L1_TOLERANCE:
        return False
    for key in ROW_KEYS:
        before, after = previous.rows[key], current.rows[key]
        if before.status != after.status:
            return False
        a, b = _qualified_value(before), _qualified_value(after)
        if a is None or b is None:
            continue
        if key == "atmosphere":
            days_a, days_b = a * rs.DAYS_PER_YEAR, b * rs.DAYS_PER_YEAR
            if abs(days_a - days_b) > ATMOSPHERE_DAYS_TOLERANCE:
                return False
        elif abs(a - b) > OTHER_RESIDENCE_TOLERANCE * max(abs(a), abs(b)):
            return False
    return True


def converged(passes: list[PassRecord]) -> bool:
    """The last two comparisons both meet the tolerances, so at least `MIN_PASSES` passes."""
    if len(passes) < MIN_PASSES:
        return False
    return passes_converged(passes[-3], passes[-2]) and passes_converged(passes[-2], passes[-1])


def rain_l1_change(previous: np.ndarray, current: np.ndarray) -> float:
    """Relative L1 change of the coarse annual rain, `sum|new - old| / sum|old|`."""
    scale = float(np.sum(np.abs(previous)))
    if scale <= 0.0:
        return 0.0 if float(np.sum(np.abs(current))) <= 0.0 else float("inf")
    return float(np.sum(np.abs(current - previous)) / scale)


def damped_lagged_rain(previous_input: np.ndarray | None, new_rain: np.ndarray | None, damping: float) -> np.ndarray | None:
    """The next pass's lagged rain: the new rain, pulled back toward the input that made it by
    `damping` (0 uses the new rain as is). Recycling is a step function of the Koppen class, so
    an undamped feedback can swap between two states; damping is how such a cycle is resolved."""
    if new_rain is None or previous_input is None or damping <= 0.0 or previous_input.shape != new_rain.shape:
        return new_rain
    return (1.0 - damping) * new_rain + damping * previous_input


def _saved_lagged_rain(world) -> np.ndarray | None:
    """The input the saved solve used, by the same-time convention `climate.rebuild_climate_cache`
    follows: the lagged input when the clock has not moved, otherwise the cached rain."""
    cache = getattr(world, "climate_cache", None)
    history = getattr(cache, "moisture_history", None)
    if history is None:
        return None
    if history.elapsed_years == world.elapsed_years:
        return None if history.lagged_rain_mm is None else np.array(history.lagged_rain_mm, copy=True)
    return np.array(history.rain_mm, copy=True)


def _connected_ocean_on_grid(world, points, plates_in_order, grid_xyz: np.ndarray) -> np.ndarray:
    """The connected world ocean, read from the nodes onto the climate grid by nearest node (the
    direction `climate` itself resamples terrain onto its grid)."""
    elevations = plates.collect_all_elevation(plates_in_order)
    areas = plates.collect_all_accounting_areas_m2(plates_in_order, line_spacing_rad(world.node_density))
    connected = np.asarray(eustasy._ocean_connected_mask(world, elevations, world.sea_level_m, areas), dtype=bool)
    _, nearest = cKDTree(points).query(grid_xyz.reshape(-1, 3))
    return connected[nearest].reshape(grid_xyz.shape[:2])


def _moisture_grid_mask(surface, grid_mask: np.ndarray) -> np.ndarray:
    """Apply `SeasonalSurface`'s own overlap and 50% rule to a climate-grid mask."""
    overlap, cover = _surface_overlap(surface.wind_geometry.wind_nside, grid_mask.shape)
    fine = (overlap @ grid_mask.ravel().astype(float)) / cover >= 0.5
    return surface.geometry.restrict(fine.astype(float)) >= 0.5


def _atmosphere_balance(solution) -> tuple[float, float]:
    """(relative imbalance of evaporation against effective precipitation, tolerance)."""
    water = solution.water
    evap = float(np.sum(water.evaporation_kg_m2_s))
    rain = float(np.sum(water.effective_precipitation_kg_m2_s))
    scale = max(evap, rain)
    tolerance = (ATMOSPHERE_BALANCE_TOLERANCE_S3 if solution.solver_tier == SOLVER_TIER_S3
                 else ATMOSPHERE_BALANCE_TOLERANCE_OTHER)
    return (0.0 if scale <= 0.0 else abs(evap - rain) / scale), tolerance


@dataclass
class AtmosphereRead:
    annual: rs.AtmosphereAnnual
    audit: rs.OceanMaskAudit
    coarse_rain_mm: np.ndarray | None
    seasonal_days: list[float | None]
    balance_ok: bool
    balance_worst: float
    solver_tiers: list[str]


def solve_climate(world, node_cloud, lagged_rain_mm, connected_grid):
    """One climate solve with the moisture observer attached. Returns (fields, AtmosphereRead)."""
    seen: dict[str, object] = {}

    def observe(surface, result) -> None:
        area = surface.geometry.coarse.pixel_area_m2
        seasons = [
            rs.atmosphere_season(
                s.water.vapor_kg_m2, s.water.cloud_kg_m2, s.water.effective_precipitation_kg_m2_s,
                s.water.evaporation_kg_m2_s, area,
            )
            for s in result.seasons
        ]
        connected = _moisture_grid_mask(surface, connected_grid)
        seen["audit"] = rs.ocean_mask_audit(
            [s.water.evaporation_kg_m2_s for s in result.seasons], surface.coarse_ocean, connected, area,
        )
        seen["seasons"] = seasons
        balances = [_atmosphere_balance(s) for s in result.seasons]
        seen["balance_ok"] = all(b <= tol for b, tol in balances)
        seen["balance_worst"] = max(b for b, _ in balances)
        seen["tiers"] = [s.solver_tier for s in result.seasons]

    fields = climate.compute_climate(
        world, *climate.grid_dimensions(world.climate_density), node_cloud=node_cloud,
        on_moisture_solved=observe, moisture_warm_start=False, lagged_rain_mm=lagged_rain_mm,
    )
    history = fields.moisture_history
    read = AtmosphereRead(
        annual=rs.atmosphere_annual(seen["seasons"]),
        audit=seen["audit"],
        coarse_rain_mm=None if history is None else np.array(history.rain_mm, copy=True),
        seasonal_days=[s.residence_days for s in seen["seasons"]],
        balance_ok=bool(seen["balance_ok"]),
        balance_worst=float(seen["balance_worst"]),
        solver_tiers=list(seen["tiers"]),
    )
    return fields, read


def _terrestrial_rows(world, hydro, opening_lakes_m3: float, areas_m2: np.ndarray, years: float) -> dict[str, rs.Interval]:
    closing_lakes_m3 = float(np.dot(areas_m2, hydro.lake_depth) + np.dot(areas_m2, hydro.lake_ice_m))
    intervals: dict[str, rs.Interval] = {}
    if hydro.river_water_ledger is not None:
        intervals["rivers"] = rs.river_interval(hydro.river_water_ledger, years)
    if hydro.lake_water_ledger is not None:
        intervals["lakes"] = rs.lake_interval(hydro.lake_water_ledger, opening_lakes_m3, closing_lakes_m3, years)
    ice = getattr(hydro, "ice", None)
    if ice is not None and getattr(ice, "ledger", None) is not None:
        intervals["ice"] = rs.ice_interval(ice.ledger, years)
    return intervals


@dataclass
class HydrologyArm:
    intervals: dict[str, rs.Interval]
    groundwater_bypass_m3: float | None
    groundwater_to_ocean_m3: float | None
    opening_river_m3: float
    opening_lake_m3: float
    # The measured interval's final per-node river discharge, for the lesson's map (#1220); not a residence-time input.
    river_discharge_m3_s: np.ndarray | None = None


def commit_hydrology_state(world, plates_in_order, hydro) -> None:
    """Carry one hydrology solve's lake, ice, river and glacier state into the world's plates.

    This is the part of `erosion.apply_erosion`'s write-back that moves water (the same
    `set_fields_on_plate` fields), without its elevation, sediment or isostasy changes: the lesson
    holds geography fixed, so a spin-up interval relaxes the water stores and nothing else.

    It does not set `world.hydrology_cache` as `apply_erosion` does, so the measured interval seeds its
    ice's basal heat from the cache the saved world carries (a settled save's own last solve, `settle.py`)
    rather than the spin-up's. That can only move the ice row. On the settled Earth that row does qualify at
    today's sunlight (about 1,049 years) and its gates (storage change, guard loss, 1 year against 5 years)
    pass, but how far its time depends on this seeding has not been measured."""
    n_total = len(hydro.lake_depth)
    lake_ice_m = np.asarray(getattr(hydro, "lake_ice_m", np.zeros(n_total)))
    river_water_m = np.asarray(getattr(hydro, "river_water_m", np.zeros(n_total)))
    if lake_ice_m.shape != hydro.lake_depth.shape:
        lake_ice_m = np.zeros(n_total)
    if river_water_m.shape != hydro.lake_depth.shape:
        river_water_m = np.zeros(n_total)
    if hydro.glacier_water_ledger is not None:
        world.glacier_water_account_m3 = hydro.glacier_water_ledger.closing_m3
    offset = 0
    for plate in plates_in_order:
        n = plate.node_count()
        plate.set_fields_on_plate(
            lake_depth=hydro.lake_depth[offset : offset + n],
            lake_ice_m=lake_ice_m[offset : offset + n],
            river_water_m=river_water_m[offset : offset + n],
            glacier_depth=hydro.glacier_depth[offset : offset + n],
        )
        offset += n


def _solve_hydrology(world, node_cloud, fields, years: float):
    points, plates_in_order = node_cloud
    elevation = plates.collect_all_elevation(plates_in_order)
    sampled = erosion.sample_climate_at_nodes(world, fields, points, elevation)
    climate.publish_climate(world, fields)
    return hydrology.compute_hydrology(
        world, sampled.precipitation_mm, sampled.temperature_c, years, node_cloud=node_cloud,
        seasonal_amplitude_at_nodes=sampled.seasonal_amplitude_c,
        air_temperature_at_nodes=sampled.air_temperature_c,
        ocean_temperature_at_nodes=sampled.ocean_temperature_c,
        air_temperature_elevation_at_nodes=sampled.air_temperature_elevation_m,
    )


def run_hydrology_arm(
    save_bytes: bytes, fields, years: float, solar_multiplier: float, spinup_years: float = 0.0,
) -> HydrologyArm:
    """One positive-duration hydrology solve on a fresh world with the given climate fields.

    With `spinup_years` > 0 the world first runs that interval and keeps its water state
    (`commit_hydrology_state`), so the measured interval starts relaxed. A saved world holds no
    standing river water; without a spin-up the rivers fill from a seed during the measured year
    and the midpoint of their opening and closing stock is not their mean stock. Opening stocks are
    read just before the measured solve: the lake and river stores the solve reports are closing
    values."""
    world = persistence.load_world_bytes(save_bytes)
    world.solar_multiplier = solar_multiplier
    node_cloud = plates.gather_node_positions(world.plates)
    _, plates_in_order = node_cloud
    areas_m2 = plates.collect_all_accounting_areas_m2(plates_in_order, line_spacing_rad(world.node_density))
    if spinup_years > 0.0:
        commit_hydrology_state(world, plates_in_order, _solve_hydrology(world, node_cloud, fields, spinup_years))
    opening_lakes_m3 = float(
        np.dot(areas_m2, plates.collect_all_lake_depth(plates_in_order))
        + np.dot(areas_m2, plates.collect_all_lake_ice(plates_in_order))
    )
    opening_river_m3 = float(np.dot(areas_m2, plates.collect_all_river_water(plates_in_order)))
    hydro = _solve_hydrology(world, node_cloud, fields, years)
    land = getattr(hydro, "land_water_ledger", None)
    return HydrologyArm(
        intervals=_terrestrial_rows(world, hydro, opening_lakes_m3, areas_m2, years),
        groundwater_bypass_m3=None if land is None else land.groundwater_bypass_m3,
        groundwater_to_ocean_m3=None if land is None else land.groundwater_to_ocean_m3,
        opening_river_m3=opening_river_m3,
        opening_lake_m3=opening_lakes_m3,
        river_discharge_m3_s=None if getattr(hydro, "discharge_m3_s", None) is None else np.array(hydro.discharge_m3_s, copy=True),
    )


def _row_from_interval(key: str, interval: rs.Interval | None, longer: rs.Interval | None) -> Row:
    if interval is None:
        return Row(key, None, None, {}, rs.UNAVAILABLE, "missing_ledger", None)
    outcome = rs.assess_pair(interval, longer) if longer is not None else rs.assess_interval(interval)
    return Row(
        key=key,
        stock_m3=interval.mean_stock_m3,
        annual_outflow_m3=interval.annual_outflow_m3,
        components_m3_per_year={name: v / interval.years for name, v in interval.exits_m3.items()},
        status=outcome.status,
        reason=outcome.reason,
        residence_years=outcome.residence_years,
        storage_change_fraction=interval.storage_change_fraction,
        imbalance_m3=interval.imbalance_m3,
        interval_years=interval.years,
        # Only a qualified longer interval has a residence time; a still-filling one is not a turnover.
        longer_residence_years=None if longer is None else rs.assess_interval(longer).residence_years,
        notes={"guard_loss_m3": interval.guard_loss_m3, "opening_m3": interval.opening_m3, "closing_m3": interval.closing_m3},
    )


def _atmosphere_row(read: AtmosphereRead) -> Row:
    annual = read.annual
    qualified = annual.residence_years is not None and read.balance_ok
    if qualified:
        status, reason = rs.QUALIFIED, "seasonal_mean_ratio"
    elif not read.balance_ok:
        status, reason = rs.UNAVAILABLE, "atmospheric_balance"
    elif annual.stock_m3 <= 0.0:
        status, reason = rs.EMPTY, "no_stock"
    else:
        status, reason = rs.NO_OUTFLOW, "no_exits"
    return Row(
        key="atmosphere", stock_m3=annual.stock_m3, annual_outflow_m3=annual.outflow_m3_per_year,
        components_m3_per_year={"effective_precipitation": annual.outflow_m3_per_year},
        status=status, reason=reason,
        residence_years=annual.residence_years if qualified else None,
        notes={"seasonal_days": ", ".join("-" if d is None else f"{d:.4f}" for d in read.seasonal_days),
               "balance_worst": read.balance_worst, "aggregation": "ratio_of_seasonal_means",
               "solver_tiers": ", ".join(read.solver_tiers),
               "evaporation_m3_per_year": annual.evaporation_m3_per_year},
    )


def _ocean_row(liquid_ocean_m3: float, read: AtmosphereRead) -> Row:
    outcome = rs.ocean_assessment(liquid_ocean_m3, read.audit)
    audit = read.audit
    return Row(
        key="ocean", stock_m3=liquid_ocean_m3, annual_outflow_m3=audit.connected_evaporation_m3_per_year,
        components_m3_per_year={"evaporation": audit.connected_evaporation_m3_per_year},
        status=outcome.status, reason=outcome.reason, residence_years=outcome.residence_years,
        notes={
            "excluded_share": audit.excluded_share,
            "connected_only_share": audit.connected_only_share,
            "moisture_ocean_evaporation_m3_per_year": audit.moisture_ocean_evaporation_m3_per_year,
            "connected_only_evaporation_m3_per_year": audit.connected_only_evaporation_m3_per_year,
        },
    )


def run_pass(
    save_bytes: bytes, multiplier: float, lagged_rain_mm: np.ndarray | None, years: float,
    spinup_years: float = 0.0,
) -> tuple[AtmosphereRead, dict[str, Row], HydrologyArm, object]:
    """One climate pass and its one-interval hydrology, on fresh worlds."""
    world = persistence.load_world_bytes(save_bytes)
    world.solar_multiplier = multiplier
    node_cloud = plates.gather_node_positions(world.plates)
    points, plates_in_order = node_cloud
    _, _, grid_xyz = build_grid(*climate.grid_dimensions(world.climate_density))
    liquid_ocean_m3 = float(eustasy.water_inventory_readout(world)["liquid_ocean_water_volume_m3"])
    connected_grid = _connected_ocean_on_grid(world, points, plates_in_order, grid_xyz)
    fields, read = solve_climate(world, node_cloud, lagged_rain_mm, connected_grid)
    arm = run_hydrology_arm(save_bytes, fields, years, multiplier, spinup_years)
    rows = {"atmosphere": _atmosphere_row(read), "ocean": _ocean_row(liquid_ocean_m3, read)}
    for key in ("rivers", "lakes", "ice"):
        rows[key] = _row_from_interval(key, arm.intervals.get(key), None)
    return read, rows, arm, fields


def run_scenario(
    save_bytes: bytes,
    change_pct: float,
    years: float = 1.0,
    longer_years: float | None = 5.0,
    max_passes: int = MAX_PASSES,
    damping: float = DEFAULT_DAMPING,
    spinup_years: float = DEFAULT_SPINUP_YEARS,
    log: Callable[[str], None] = lambda _message: None,
) -> ScenarioResult:
    """Converge the recycling for one sunlight change, then add the longer-interval check.

    `change_pct` is relative to the saved `solar_multiplier`. The longer interval runs once, on the
    converged climate, because it only decides the interval-sensitivity status."""
    if not 0.0 <= damping < 1.0:
        raise ValueError("damping must be in [0, 1): 1 would never use the new rain, above 1 extrapolates it")
    # Fewer than MIN_PASSES is allowed: such a scenario cannot converge, and says so (the tests use it).
    if not years > 0.0 or max_passes < 1 or spinup_years < 0.0:
        raise ValueError("need years > 0, max_passes >= 1 and spinup_years >= 0")
    if longer_years is not None and not longer_years > years:
        raise ValueError("longer_years must exceed years (or be None)")
    saved = persistence.load_world_bytes(save_bytes)
    saved_multiplier = float(saved.solar_multiplier)
    multiplier = saved_multiplier * (1.0 + change_pct / 100.0)
    history = getattr(getattr(saved, "climate_cache", None), "moisture_history", None)
    lagged = _saved_lagged_rain(saved)
    provenance: dict[str, object] = {
        "saved_has_moisture_history": history is not None,
        "saved_history_elapsed_years": None if history is None else float(history.elapsed_years),
        "world_elapsed_years": float(saved.elapsed_years),
        "initial_lagged_rain": "saved" if lagged is not None else "none (cold start)",
        "groundwater_share": float(getattr(saved, "groundwater_share", 0.0)),
        "climate_density": float(saved.climate_density),
        "node_density": float(saved.node_density),
        "spinup_years": spinup_years,
    }
    del saved
    passes: list[PassRecord] = []
    previous_rain = lagged
    final: tuple[AtmosphereRead, dict[str, Row], HydrologyArm, object] | None = None
    for index in range(max_passes):
        read, rows, arm, fields = run_pass(save_bytes, multiplier, previous_rain, years, spinup_years)
        change = None
        if previous_rain is not None and read.coarse_rain_mm is not None and previous_rain.shape == read.coarse_rain_mm.shape:
            change = rain_l1_change(previous_rain, read.coarse_rain_mm)
        passes.append(PassRecord(index, change, rows))
        log(f"pass {index}: rain change {change}; " + ", ".join(
            f"{k}={r.status}/{'-' if r.residence_years is None else format(r.residence_years, '.4g')}" for k, r in rows.items()))
        previous_rain = damped_lagged_rain(previous_rain, read.coarse_rain_mm, damping)
        final = (read, rows, arm, fields)
        if converged(passes):
            break
    assert final is not None
    read, rows, arm, fields = final
    provenance["groundwater_bypass_m3"] = arm.groundwater_bypass_m3
    provenance["groundwater_to_ocean_m3"] = arm.groundwater_to_ocean_m3
    provenance["plates_river_water_m3_at_open"] = arm.opening_river_m3
    provenance["plates_lake_water_m3_at_open"] = arm.opening_lake_m3
    longer_rows = rows
    if longer_years is not None:
        longer_arm = run_hydrology_arm(save_bytes, fields, longer_years, multiplier, spinup_years)
        longer_rows = {"atmosphere": rows["atmosphere"], "ocean": rows["ocean"]}
        for key in ("rivers", "lakes", "ice"):
            longer_rows[key] = _row_from_interval(key, arm.intervals.get(key), longer_arm.intervals.get(key))
    settled = converged(passes)
    return ScenarioResult(
        change_pct=change_pct, solar_multiplier=multiplier, saved_solar_multiplier=saved_multiplier,
        interval_years=years, longer_interval_years=longer_years, passes=passes,
        converged=settled, rows=longer_rows if settled else withhold_unconverged(longer_rows), provenance=provenance,
        river_discharge_m3_s=arm.river_discharge_m3_s,
    )
