"""Reservoir stocks, outward flows and residence times from the engine's own ledgers (#1220).

The "Where the water is" lesson teaches residence time = stored volume / annual outward flow.
This module turns what the engine already reports (the atmosphere's seasonal moisture solve, the
whole-network river ledger, the lake ledger and the physical ice ledger, plus the measured liquid
ocean) into one stock and one outward flow per reservoir, in water-equivalent m^3 and m^3 per
model year, and says honestly when a quotient is not supported. It adds no physics and reads
nothing it was not handed: every function takes plain numbers or arrays, so it runs without a
world and is unit-tested against hand-built budgets.

**Boundaries.** A residence time is only meaningful when the stock and the flow cross the same
boundary and the stock is not still filling or draining. Each reservoir therefore carries the
flows that leave its boundary and nothing else:

- rivers: evaporation, ocean export and settlement on land. `gross_outflow_m3` counts water again
  at every reach it crosses, so it is never used.
- lakes (liquid plus ice cover as one reservoir): evaporation, sublimation, overflow out of the
  lake and melt handed to glacier ice. Freezing and melting cancel inside the combined boundary.
  `overflow_to_ocean_m3` is measured farther downstream, after routing losses, so it is not used.
- glacier ice: surface melt, basal melt, calving and overflow. Snow that melted on bare ground
  never entered the ice. Ice shed at the depth guard (`capped_m3`) is accounted separately and must
  stay a negligible share of the exits.
- atmosphere: effective precipitation (rain left after the share that recycles straight back).

The atmosphere, the liquid ocean and the terrestrial ledgers have different accounting
boundaries, so their numbers are never asked to sum to one closed global budget.

**Steady turnover.** A land reservoir that is still filling or draining gets no quotient. That has two
tests, because each misses the other's case: its stock changed by more than `STEADY_STORAGE_CHANGE` of
the water that left it (catches a slow reservoir that is far from balance), or by more than
`STEADY_STOCK_CHANGE` of its own mean stock (catches a fast reservoir, such as rivers, whose annual
throughput dwarfs any change in what it holds; the midpoint of its opening and closing stock is then not
its time-mean stock). A quotient is also withheld when the estimate moves by more than
`INTERVAL_RATIO_MAX` between a one-year and a longer interval. The first and third thresholds were fixed
before any measurement; the second was added after a review showed the rivers' midpoint stock biased about
20% low (#1220, plan amendment v2.3).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math

import numpy as np

from .. import lithosphere
from .climate_moisture import SECONDS_PER_YEAR

SECONDS_PER_DAY = 86400.0
DAYS_PER_YEAR = SECONDS_PER_YEAR / SECONDS_PER_DAY

# A reservoir whose stock changed by more than this share of what left it over the interval is
# "still filling" or "still draining", not in turnover (fixed in advance, #1220).
STEADY_STORAGE_CHANGE = 0.10
# ...and the same, as a share of the reservoir's own mean stock. The midpoint of opening and closing stock
# stands in for the time-mean stock only while the stock barely moves.
STEADY_STOCK_CHANGE = 0.10
# The residence time from the longer interval may differ from the one-year value by at most this
# factor before the estimate is called interval-sensitive.
INTERVAL_RATIO_MAX = 1.25
# Ice shed at the depth guard, as a share of the physical exits, above which the glacier row is
# unavailable: the guard hides a missing sink (see `ice_sheet.IceLedger.capped_m3`).
GUARD_LOSS_MAX_FRACTION = 0.001
# Independent re-derivation of a ledger balance must agree to this share of its throughput (or 1 m^3).
BALANCE_RELATIVE_TOLERANCE = 1e-8
BALANCE_ABSOLUTE_TOLERANCE_M3 = 1.0
# The ocean-evaporation mask built from the moisture grid may exclude at most this share of its
# evaporation (enclosed basins that the connected-ocean flood does not call ocean).
OCEAN_MASK_MISMATCH_MAX = 0.01

ICE_TO_WATER = lithosphere.RHO_ICE / lithosphere.RHO_WATER

# Row statuses a reservoir can carry. Only QUALIFIED has a residence time.
QUALIFIED = "qualified"
STILL_FILLING = "still_filling"
STILL_DRAINING = "still_draining"
INTERVAL_SENSITIVE = "interval_sensitive"
EMPTY = "empty"
NO_OUTFLOW = "no_outflow"
UNAVAILABLE = "unavailable"


def balance_tolerance_m3(inputs_m3: float, exits_m3: float) -> float:
    """The most a re-derived budget may be off: `BALANCE_RELATIVE_TOLERANCE` of its throughput."""
    return max(BALANCE_ABSOLUTE_TOLERANCE_M3, BALANCE_RELATIVE_TOLERANCE * max(inputs_m3, exits_m3))


@dataclass(frozen=True)
class Interval:
    """One reservoir's budget over a positive interval, water-equivalent m^3 over `years`.

    `exits_m3` holds only what leaves the reservoir's boundary, by component. `guard_loss_m3` is
    water removed by a numerical guard rather than by a physical process. `imbalance_m3` is
    opening + inputs - exits - guard loss - closing, re-derived here (the sign is the engine's
    shortfall, zero for a closed budget)."""

    years: float
    opening_m3: float
    closing_m3: float
    inputs_m3: float
    exits_m3: dict[str, float]
    guard_loss_m3: float = 0.0

    @property
    def mean_stock_m3(self) -> float:
        return 0.5 * (self.opening_m3 + self.closing_m3)

    @property
    def total_exits_m3(self) -> float:
        return float(sum(self.exits_m3.values()))

    @property
    def annual_outflow_m3(self) -> float:
        return self.total_exits_m3 / self.years

    @property
    def imbalance_m3(self) -> float:
        return (
            self.opening_m3 + self.inputs_m3 - self.total_exits_m3 - self.guard_loss_m3 - self.closing_m3
        )

    @property
    def storage_change_fraction(self) -> float | None:
        """|closing - opening| over what left, or None when nothing left."""
        if self.total_exits_m3 <= 0.0:
            return None
        return abs(self.closing_m3 - self.opening_m3) / self.total_exits_m3

    @property
    def residence_years(self) -> float | None:
        if self.mean_stock_m3 <= 0.0 or self.annual_outflow_m3 <= 0.0:
            return None
        return self.mean_stock_m3 / self.annual_outflow_m3


def river_interval(ledger, years: float) -> Interval:
    """The whole-network river budget as one reservoir. `lake_overflow_m3` is water the lake
    ledger already debited as it left, so it is an input here and an exit there."""
    return Interval(
        years=years,
        opening_m3=ledger.initial_storage_m3,
        closing_m3=ledger.final_storage_m3,
        inputs_m3=ledger.input_m3 + ledger.lake_overflow_m3,
        exits_m3={
            "evaporation": ledger.evaporation_m3,
            "ocean_export": ledger.ocean_export_m3,
            "land_settlement": ledger.land_settlement_m3,
        },
    )


def lake_interval(ledger, opening_m3: float, closing_m3: float, years: float) -> Interval:
    """Lakes with their ice cover as one reservoir. The caller integrates the opening and closing
    liquid-plus-ice depth over the node areas (independently of the ledger), so the balance check
    compares two separate measurements of the same change."""
    return Interval(
        years=years,
        opening_m3=opening_m3,
        closing_m3=closing_m3,
        inputs_m3=ledger.external_supply_m3,
        exits_m3={
            "evaporation": ledger.evaporation_m3,
            "sublimation": ledger.sublimation_m3,
            "overflow": ledger.overflow_out_m3,
            "to_glacier": ledger.glacier_transfer_m3,
        },
    )


def ice_interval(ledger, years: float) -> Interval:
    """Glacier and ice-sheet ice in water equivalent. `snow_melted_m3` is excluded: it fell on
    bare ground and never joined the ice."""
    return Interval(
        years=years,
        opening_m3=ledger.opening_m3 * ICE_TO_WATER,
        closing_m3=ledger.closing_m3 * ICE_TO_WATER,
        inputs_m3=(ledger.accumulation_m3 + ledger.lake_cap_transfer_m3) * ICE_TO_WATER,
        exits_m3={
            "surface_melt": ledger.surface_melt_m3 * ICE_TO_WATER,
            "basal_melt": ledger.basal_melt_m3 * ICE_TO_WATER,
            "calving": ledger.calved_m3 * ICE_TO_WATER,
            "overflow": ledger.overflow_m3 * ICE_TO_WATER,
        },
        guard_loss_m3=ledger.capped_m3 * ICE_TO_WATER,
    )


@dataclass(frozen=True)
class Assessment:
    """What one interval supports: a status, and the quotient only when the status is QUALIFIED."""

    status: str
    reason: str
    residence_years: float | None


def assess_interval(interval: Interval) -> Assessment:
    """Apply the fixed suitability rules, in order, to one interval."""
    values = [interval.opening_m3, interval.closing_m3, interval.inputs_m3, interval.guard_loss_m3,
              *interval.exits_m3.values()]
    if not interval.years > 0.0 or not all(math.isfinite(v) and v >= 0.0 for v in values):
        return Assessment(UNAVAILABLE, "non_finite_or_negative", None)
    if abs(interval.imbalance_m3) > balance_tolerance_m3(interval.inputs_m3, interval.total_exits_m3):
        return Assessment(UNAVAILABLE, "accounting", None)
    if interval.mean_stock_m3 <= 0.0:
        return Assessment(EMPTY, "no_stock", None)
    if interval.total_exits_m3 <= 0.0:
        return Assessment(NO_OUTFLOW, "no_exits", None)
    if interval.guard_loss_m3 > GUARD_LOSS_MAX_FRACTION * interval.total_exits_m3:
        return Assessment(UNAVAILABLE, "guard_loss", None)
    change = interval.closing_m3 - interval.opening_m3
    if abs(change) > STEADY_STORAGE_CHANGE * interval.total_exits_m3 or abs(change) > STEADY_STOCK_CHANGE * interval.mean_stock_m3:
        return Assessment(STILL_FILLING if change > 0.0 else STILL_DRAINING, "storage_change", None)
    return Assessment(QUALIFIED, "steady", interval.residence_years)


def assess_pair(one_year: Interval, longer: Interval) -> Assessment:
    """A land reservoir qualifies only if both intervals do and their residence times agree to
    within `INTERVAL_RATIO_MAX`. The displayed value is the one-year result."""
    first = assess_interval(one_year)
    if first.status != QUALIFIED:
        return first
    second = assess_interval(longer)
    if second.status != QUALIFIED:
        return second
    low, high = sorted((first.residence_years, second.residence_years))
    if high / low > INTERVAL_RATIO_MAX:
        return Assessment(INTERVAL_SENSITIVE, "interval_ratio", None)
    return first


# --- atmosphere and ocean -------------------------------------------------------------------


@dataclass(frozen=True)
class AtmosphereSeason:
    """One season's moisture solve integrated over the equal-area grid, water-equivalent."""

    stock_m3: float
    outflow_m3_per_year: float
    evaporation_m3_per_year: float

    @property
    def residence_days(self) -> float | None:
        if self.outflow_m3_per_year <= 0.0:
            return None
        return self.stock_m3 / self.outflow_m3_per_year * DAYS_PER_YEAR


def atmosphere_season(
    vapor_kg_m2: np.ndarray,
    cloud_kg_m2: np.ndarray,
    effective_precipitation_kg_m2_s: np.ndarray,
    evaporation_kg_m2_s: np.ndarray,
    pixel_area_m2: float,
) -> AtmosphereSeason:
    """Vapor plus cloud water, and the effective-precipitation outflow, over equal-area pixels.

    Effective precipitation is the rain left after the share that recycles straight back into the
    air, which is the flow the existing RFC 0022 diagnostic divides by (`season_water_budget`)."""
    to_m3 = pixel_area_m2 / lithosphere.RHO_WATER
    return AtmosphereSeason(
        stock_m3=float((np.sum(vapor_kg_m2) + np.sum(cloud_kg_m2)) * to_m3),
        outflow_m3_per_year=float(np.sum(effective_precipitation_kg_m2_s) * to_m3 * SECONDS_PER_YEAR),
        evaporation_m3_per_year=float(np.sum(evaporation_kg_m2_s) * to_m3 * SECONDS_PER_YEAR),
    )


@dataclass(frozen=True)
class AtmosphereAnnual:
    """Annual atmosphere: the ratio of the seasonal means (not the mean of seasonal ratios)."""

    stock_m3: float
    outflow_m3_per_year: float
    seasons: tuple[AtmosphereSeason, ...] = field(default=())

    @property
    def residence_years(self) -> float | None:
        if self.stock_m3 <= 0.0 or self.outflow_m3_per_year <= 0.0:
            return None
        return self.stock_m3 / self.outflow_m3_per_year

    @property
    def evaporation_m3_per_year(self) -> float:
        """Mean evaporation into the air, reported beside the outflow it balances."""
        return float(np.mean([s.evaporation_m3_per_year for s in self.seasons])) if self.seasons else 0.0

    @property
    def residence_days(self) -> float | None:
        years = self.residence_years
        return None if years is None else years * DAYS_PER_YEAR


def atmosphere_annual(seasons: list[AtmosphereSeason] | tuple[AtmosphereSeason, ...]) -> AtmosphereAnnual:
    """Mean stock over mean outflow. Averaging the seasonal residence times instead would weight
    a dry season as heavily as a wet one, so the two differ whenever the flows differ."""
    if not seasons:
        raise ValueError("an annual atmosphere needs at least one season")
    return AtmosphereAnnual(
        stock_m3=float(np.mean([s.stock_m3 for s in seasons])),
        outflow_m3_per_year=float(np.mean([s.outflow_m3_per_year for s in seasons])),
        seasons=tuple(seasons),
    )


@dataclass(frozen=True)
class OceanMaskAudit:
    """How well the moisture grid's ocean agrees with the connected ocean that holds the stock.

    `connected_evaporation` uses the intersection of the two masks: only ocean the flood calls
    connected. `excluded_share` is the part of the moisture-ocean evaporation that the connected
    mask leaves out (an enclosed below-sea-level basin evaporates in the moisture solve but is
    trapped water, not ocean, in the inventory). `connected_only_share` is the opposite miss: connected
    ocean the moisture grid calls land, whose evaporation the intersection drops."""

    connected_evaporation_m3_per_year: float
    moisture_ocean_evaporation_m3_per_year: float
    excluded_evaporation_m3_per_year: float
    connected_only_evaporation_m3_per_year: float

    @property
    def excluded_share(self) -> float:
        total = self.moisture_ocean_evaporation_m3_per_year
        return 0.0 if total <= 0.0 else self.excluded_evaporation_m3_per_year / total

    @property
    def connected_only_share(self) -> float:
        """Share of the connected ocean's evaporation that falls on pixels the moisture grid calls
        land: the flow integrates only the intersection, so this much of the connected ocean's flow
        is missing from the quotient while its stock is whole."""
        total = self.connected_evaporation_m3_per_year + self.connected_only_evaporation_m3_per_year
        return 0.0 if total <= 0.0 else self.connected_only_evaporation_m3_per_year / total

    @property
    def passes(self) -> bool:
        """Both directions of mismatch must stay within `OCEAN_MASK_MISMATCH_MAX`."""
        return self.excluded_share <= OCEAN_MASK_MISMATCH_MAX and self.connected_only_share <= OCEAN_MASK_MISMATCH_MAX


def ocean_mask_audit(
    evaporation_kg_m2_s_by_season: list[np.ndarray],
    moisture_ocean: np.ndarray,
    connected_ocean: np.ndarray,
    pixel_area_m2: float,
) -> OceanMaskAudit:
    """Integrate seasonal-mean evaporation over the moisture ocean, the connected ocean, their
    intersection and their difference. Masks are boolean arrays on the moisture grid."""
    if not evaporation_kg_m2_s_by_season:
        raise ValueError("an ocean audit needs at least one season")
    mean_evap = np.mean(np.stack([np.asarray(e, dtype=float) for e in evaporation_kg_m2_s_by_season]), axis=0)
    to_m3_per_year = pixel_area_m2 / lithosphere.RHO_WATER * SECONDS_PER_YEAR
    moisture_ocean = np.asarray(moisture_ocean, dtype=bool)
    connected_ocean = np.asarray(connected_ocean, dtype=bool)
    both = moisture_ocean & connected_ocean
    return OceanMaskAudit(
        connected_evaporation_m3_per_year=float(mean_evap[both].sum() * to_m3_per_year),
        moisture_ocean_evaporation_m3_per_year=float(mean_evap[moisture_ocean].sum() * to_m3_per_year),
        excluded_evaporation_m3_per_year=float(mean_evap[moisture_ocean & ~connected_ocean].sum() * to_m3_per_year),
        connected_only_evaporation_m3_per_year=float(mean_evap[connected_ocean & ~moisture_ocean].sum() * to_m3_per_year),
    )


def ocean_assessment(liquid_ocean_m3: float, audit: OceanMaskAudit) -> Assessment:
    """The ocean's turnover estimate: opening liquid inventory over connected-ocean evaporation.

    This is a model turnover estimate, not a measured storage change: the climate solve gives no
    closing ocean ledger. A mask mismatch above `OCEAN_MASK_MISMATCH_MAX` withholds the quotient."""
    if not math.isfinite(liquid_ocean_m3) or liquid_ocean_m3 < 0.0:
        return Assessment(UNAVAILABLE, "non_finite_or_negative", None)
    if liquid_ocean_m3 == 0.0:
        return Assessment(EMPTY, "no_stock", None)
    if audit.connected_evaporation_m3_per_year <= 0.0:
        return Assessment(NO_OUTFLOW, "no_exits", None)
    if not audit.passes:
        return Assessment(UNAVAILABLE, "ocean_mask_mismatch", None)
    return Assessment(QUALIFIED, "turnover_estimate", liquid_ocean_m3 / audit.connected_evaporation_m3_per_year)
