"""Glacier ice: volume conserved per ice body, shaped by a plastic ice-sheet approximation
(issue #353).

Explicit shallow-ice flow is far too stiff for 100 kyr-Myr steps, so ice does not *flow* here
in the time-stepping sense. Each step instead:

1. **Groups ice into bodies**: connected components, over the symmetrised hydrology graph, of
   nodes that hold ice or have positive surface balance at the reference surface (bed + last
   step's ice).
2. **Conserves each body's volume** with a backward-Euler update, V(d) = V_open + dt * B(d),
   solved for `d`, the position of the body's margin in a nested family of extents (signed
   graph distance from the positive-balance area). B is evaluated on the solved surface, with
   temperature lapse-corrected up to the ice surface, so accumulation magnitude matters (not
   just its sign), and the higher-is-colder feedback gives Weertman (1961) hysteresis. The
   root nearest last step's extent is kept.
3. **Shapes the volume** with Nye's (1952) perfectly plastic profile, |grad s| = c / H with
   c = tau_b / (rho_i g), solved by a monotone, causal ordered-upwind (fast-marching-style)
   sweep on the irregular graph. The profile is a geometry approximation only, as ICESHEET
   (Gowan et al. 2016) uses it for reconstruction; how much ice exists comes from step 2.
4. **Diagnoses flux and sliding**: balance flux routed down the ice surface with
   multiple-direction weights (Le Brocq et al. 2006), turned into a depth-averaged velocity
   and a basal sliding speed on warm-based beds, which erosion.py's glacial abrasion reads.

Glacier mass balance is in physical units (RFC 0015 D1, #789): snowfall builds ice by mass,
degree-day melt ablates it, and basal melt follows the bed's energy balance. Fast ice reaches
its balance within a step, so each body marches there in fixed 250 yr substeps with its fast
inputs recomputed between them (RFC 0015 D2, #789). The velocities here are m/yr of real ice.
Nothing here is persisted: the opening volume comes from `glacier_depth`, the previous extent
from where that ice sits, and last step's frictional heat from the hydrology cache's IceStep
(0 where it is missing).
"""

from __future__ import annotations

import heapq
import logging
import math
from collections import deque
from dataclasses import dataclass, field

import numpy as np
from scipy.sparse import coo_matrix, csr_matrix
from scipy.sparse.csgraph import connected_components, dijkstra

from .. import geometry, trace
from ..elevation_lines import PLANET_RADIUS_KM
from ..lithosphere import GRAVITY_M_S2, RHO_ICE, RHO_WATER, floating_water_depth_m
from . import _glacier_rust, hydrology
from .climate import air_temperature_at_elevation

_logger = logging.getLogger(__name__)


def _stable_dot(a: np.ndarray, b: np.ndarray) -> float:
    """Sum glacier volume terms accurately across Python and Rust paths (#1046)."""
    products = np.asarray(a, dtype=float) * np.asarray(b, dtype=float)
    try:
        return math.fsum(products.tolist())
    except (OverflowError, ValueError):
        # Keep NumPy's NaN result for mixed positive and negative infinities.
        return float(np.dot(a, b))

# Basal yield stress (Pa) of the plastic profile. A frozen bed, or a thawed one on bare rock,
# holds about 100 kPa (Nye's classic value, and the upper range ice-sheet reconstructions use);
# a thawed bed on thick soft sediment yields far sooner, around 20-50 kPa. Between the two the
# yield stress is interpolated by how much mobile cover the bed carries, saturating at
# ICE_SOFT_BED_COVER_M.
ICE_YIELD_STRESS_HARD_PA = 100_000.0
ICE_YIELD_STRESS_SOFT_PA = 30_000.0
ICE_SOFT_BED_COVER_M = 20.0

# Thermal state of the bed: warm-based once steady conduction brings it to the pressure-melting
# point, T_s + G * H / k >= -ICE_PRESSURE_MELT_C_PER_M * H. Ignoring advection makes this
# generous; at T_s = -20 C it thaws under about 700 m of ice. G is a constant for now; coupling
# it to Hm is a follow-up (issue #353, out of scope).
ICE_GEOTHERMAL_FLUX_W_M2 = 0.06
ICE_THERMAL_CONDUCTIVITY_W_M_K = 2.1
ICE_PRESSURE_MELT_C_PER_M = 8.7e-4

# Physical mass balance (RFC 0015 D1, #789): every rate below is metres of ice per year,
# converted to m/Myr at the `rates()` interface its callers expect. Snowfall becomes ice by
# mass (1 mm/yr of water = 1000/917 mm/yr of ice); meltwater converts back the same way.
ICE_LATENT_HEAT_J_KG = 334_000.0
SECONDS_PER_YEAR = 3.15576e7
# Metres of ice melted per year by one W/m^2 of basal heat: Y / (rho_i L_f) ~ 0.103.
W_M2_TO_M_ICE_PER_YR = SECONDS_PER_YEAR / (RHO_ICE * ICE_LATENT_HEAT_J_KG)

# Degree-day melt factors (mm water equivalent per day per K) and the rain-snow threshold
# (C): G2 keeps the starting values (DDF_snow 4, DDF_ice 8, T_rs 1.0 C, #782).
DDF_SNOW_MM_WATER_PER_DAY_K = 4.0
DDF_ICE_MM_WATER_PER_DAY_K = 8.0
RAIN_SNOW_THRESHOLD_C = 1.0

# The end-of-step march (RFC 0015 D2, #789): fixed substep, settle-and-hold, and the hold
# window whose mean rates the rest of the step keeps.
MARCH_SUBSTEP_YEARS = 250.0
MARCH_SETTLE_TOLERANCE = 1.0e-3
MARCH_SETTLE_PATIENCE = 3
MARCH_HOLD_WINDOW = 6
# Below this step length the march is too quick to profile: at ~30ms a substep (#822),
# 5 kyr (~20 substeps, ~600ms) is where its phases earn spans in a recorded tree (#801).
MARCH_PROFILE_MIN_YEARS = 5_000.0


@dataclass(frozen=True)
class MarchCost:
    """Selectable cost reductions for the end-of-step march (#822).

    The defaults are the fixed-250-yr D2 march exactly (RFC 0015, #789). Every other value
    changes results or the cost structure and is an owner decision. The production default is
    the "approx-pred-tight" preset (#1263, PR #1319) and the alternatives are selected by preset
    (`MARCH_COST_PRESETS`) or by replacing `MARCH_COST`. They compose: a preset is just one
    combination.

    1. `max_substeps` records when the former D2 cost guard would have triggered.
       D3 cannot hold or fill the remainder with one endpoint solve without omitting
       within-step bed feedback. It leaves the current
       adaptive interval unchanged. `cap_fill` and the `cap-hold`/`cap-endpoint` names
       are retained for configuration compatibility; they do not bound D3 cost or alter
       its integration.
    2. Adaptive substeps (#806 latency review item 3): after each settle pair whose
       pair-mean change is below `adaptive_grow_below`, the substep grows by
       `adaptive_growth`, up to `adaptive_max_substep_years`; a pair change above
       `adaptive_shrink_above` drops it back to MARCH_SUBSTEP_YEARS. Both substeps of a
       pair always share one length, so the pair-mean still cancels the alternation.
    3. Cheaper substeps: `sea_level_skip_m` skips the sea-level re-solve while the ice
       debit has moved less than that many metres of sea level over the ocean since the
       last re-solve (0 re-solves every substep). `local_dijkstra` computes the inside
       distance on the positive set and its boundary only, which is exact (any shortest
       path from outside S into S can be cut at its last outside node); being exact, it
       is what every search does since #147, and the flag no longer selects anything.
       `dijkstra_limit_m` caps the outside distance's reach; a member it would cut off,
       or one past half the limit, falls back to the unlimited search. It also bounds
       each body's domain (the eligible nodes it reaches), which the plastic solve
       sweeps, so it cuts most of a substep's cost; it moves results, because a body's
       extent search bisects over its own domain's range of distances (#1100).

    Two extra settle tests run beside D2's pair test. Under D3 they report equilibrium and
    guide substep adaptation; they do not end the march early:

    - `recurrence`: the march settles once its depth field repeats itself, i.e. the
      area-weighted L1 distance to the state p substeps back is below `recurrence_tol`
      of the ice for some p <= `recurrence_max_period`, MARCH_SETTLE_PATIENCE substeps
      running with the same p. The never-settling marches sit on exact limit cycles
      (period 30 on the seed-5 world's 0.25 Myr step), which pair means can never
      settle. The detected period is retained in the march log.
    - `trend`: every `trend_window` substeps, the area-weighted L1 change between
      consecutive window-mean depth fields, as a fraction of the ice. While that change
      shrinks (ratio r < 1), the change still to come is ~ D r / (1 - r); otherwise it is
      D times the windows left. Below `trend_tol` the watch records a settle; still
      shrinking, the substep grows by `adaptive_growth` up to
      `trend_max_substep_years` (when `trend_grow`); a ratio above `trend_shrink_ratio`
      drops it back to MARCH_SUBSTEP_YEARS. A window that is a whole number of cycle
      periods cancels the cycle.
    """

    max_substeps: int | None = None
    cap_fill: str = "hold"
    adaptive: bool = False
    adaptive_max_substep_years: float = 4_000.0
    adaptive_growth: float = 2.0
    adaptive_grow_below: float = 1.0e-2
    adaptive_shrink_above: float = 5.0e-2
    sea_level_skip_m: float = 0.0
    local_dijkstra: bool = False
    dijkstra_limit_m: float | None = None
    recurrence: bool = False
    recurrence_max_period: int = 64
    recurrence_tol: float = 1.0e-6
    trend: bool = False
    trend_window: int = 30
    trend_tol: float = 1.0e-3
    trend_grow: bool = True
    trend_max_substep_years: float = 4_000.0
    trend_shrink_ratio: float = 1.5
    # #1263 Avenue A opt-in solver approximations (all off by default for bit-identical d2/trend-1k).
    root_tolerance_m: float | None = None
    trial_flotation_passes: int | None = None
    plastic_predictor_tol: float | None = None
    monotone_flotation: bool = False
    # #1263 Avenue B opt-in interval-count reductions (all off by default).
    bed_budget_max_cut_m: float = 0.0
    trend_fast_ramp: bool = False
    extrapolate_outer: bool = False

    def __post_init__(self):
        if self.trend and self.adaptive:
            raise ValueError("trend and adaptive both set the substep length; pick one")
        if self.trend_window < 2 or self.trend_window % 2:
            raise ValueError("trend_window must be even, so a window ends on a settle pair")
        if self.recurrence_max_period < 1:
            raise ValueError("recurrence_max_period must be at least 1")
        if self.cap_fill not in ("hold", "endpoint"):
            raise ValueError(f"cap_fill must be 'hold' or 'endpoint', not {self.cap_fill!r}")
        if self.max_substeps is not None and self.max_substeps < 2:
            raise ValueError("max_substeps must leave room for at least one settle pair")
        if self.root_tolerance_m is not None and self.root_tolerance_m <= 0.0:
            raise ValueError("root_tolerance_m must be positive")
        if self.trial_flotation_passes is not None and self.trial_flotation_passes < 0:
            raise ValueError("trial_flotation_passes must be nonnegative")
        if self.plastic_predictor_tol is not None and self.plastic_predictor_tol <= 0.0:
            raise ValueError("plastic_predictor_tol must be positive")
        if self.bed_budget_max_cut_m < 0.0:
            raise ValueError("bed_budget_max_cut_m must be nonnegative")


# Named combinations for probes and A/B runs (#822, #1263). "approx-pred-tight" is the
# production default (follow-up to PR #1319); "trend-1k" (#842, RFC 0015 D2) and "d2" (fixed-250 yr)
# stay selectable and bit-identical for accuracy and correctness checks.
MARCH_COST_PRESETS: dict[str, MarchCost] = {
    "d2": MarchCost(),
    "cap-hold": MarchCost(max_substeps=200),
    "cap-endpoint": MarchCost(max_substeps=200, cap_fill="endpoint"),
    "adaptive": MarchCost(adaptive=True),
    "cheap-substep": MarchCost(sea_level_skip_m=0.01, local_dijkstra=True),
    "cheap-substep-limited": MarchCost(sea_level_skip_m=0.01, local_dijkstra=True, dijkstra_limit_m=1_000_000.0),
    "cap-hold-recur": MarchCost(max_substeps=200, recurrence=True),
    "trend-adapt": MarchCost(trend=True),
    "trend-hold": MarchCost(trend=True, trend_grow=False),
    # Prior production default (#842): the trend march with a 1 kyr longest substep, as the
    # RFC 0015 D2 revision decided (inside #741's 0-of-12-drops range), with the distance
    # search's reach bounded at 2,000 km (#1100, owner decision): about half the cost of a
    # mature world's ice solves, for a 0.25% mean change in ice depth on its probe step.
    "trend-1k": MarchCost(trend=True, trend_max_substep_years=1_000.0, dijkstra_limit_m=2_000_000.0),
    # #1263 preregistered approximate arms ("approx-pred-tight" is now the production default;
    # the remaining arms stay opt-in investigation presets).
    "approx-root-loose": MarchCost(
        trend=True, trend_max_substep_years=1_000.0, dijkstra_limit_m=2_000_000.0,
        root_tolerance_m=2_000.0, trial_flotation_passes=1,
    ),
    "approx-pred": MarchCost(
        trend=True, trend_max_substep_years=1_000.0, dijkstra_limit_m=2_000_000.0,
        root_tolerance_m=2_000.0, trial_flotation_passes=1, plastic_predictor_tol=5.0e-3,
    ),
    "approx-bed-jump": MarchCost(
        trend=True, trend_max_substep_years=1_000.0, dijkstra_limit_m=2_000_000.0,
        recurrence=True, bed_budget_max_cut_m=5.0,
    ),
    "approx-fast-ramp": MarchCost(
        trend=True, trend_max_substep_years=1_000.0, dijkstra_limit_m=2_000_000.0,
        recurrence=True, bed_budget_max_cut_m=5.0, trend_fast_ramp=True,
    ),
    "approx-semi-2k": MarchCost(
        trend=True, trend_max_substep_years=2_000.0, dijkstra_limit_m=2_000_000.0,
        recurrence=True, bed_budget_max_cut_m=5.0, trend_fast_ramp=True, extrapolate_outer=True,
    ),
    "approx-combined": MarchCost(
        trend=True, trend_max_substep_years=1_000.0, dijkstra_limit_m=2_000_000.0,
        root_tolerance_m=2_000.0, trial_flotation_passes=1, plastic_predictor_tol=5.0e-3,
        recurrence=True, bed_budget_max_cut_m=5.0, trend_fast_ramp=True,
    ),
    # Round-2 refined arms after Round-1 diagnostics (#1263): exact 6-pass flotation with
    # monotone flotation inheritance, tight 3-point secant predictor, and area-weighted mean
    # bed-budget jumps.
    "approx-pred-tight": MarchCost(
        trend=True, trend_max_substep_years=1_000.0, dijkstra_limit_m=2_000_000.0,
        plastic_predictor_tol=5.0e-4, monotone_flotation=True,
    ),
    "approx-pred-v2": MarchCost(
        trend=True, trend_max_substep_years=1_000.0, dijkstra_limit_m=2_000_000.0,
        root_tolerance_m=500.0, plastic_predictor_tol=5.0e-4, monotone_flotation=True,
    ),
    "approx-bed-jump-v2": MarchCost(
        trend=True, trend_window=16, trend_max_substep_years=1_000.0, dijkstra_limit_m=2_000_000.0,
        recurrence=True, bed_budget_max_cut_m=5.0,
    ),
    "approx-combined-v2": MarchCost(
        trend=True, trend_window=16, trend_max_substep_years=1_000.0, dijkstra_limit_m=2_000_000.0,
        root_tolerance_m=500.0, plastic_predictor_tol=5.0e-4, monotone_flotation=True,
        recurrence=True, bed_budget_max_cut_m=5.0, trend_fast_ramp=True,
    ),
}
MARCH_COST = MARCH_COST_PRESETS["approx-pred-tight"]


def march_cost(preset: str) -> MarchCost:
    """The named march cost preset (#822); raises KeyError naming the known ones."""
    try:
        return MARCH_COST_PRESETS[preset]
    except KeyError:
        raise KeyError(f"unknown march cost preset {preset!r}; known: {sorted(MARCH_COST_PRESETS)}") from None

# The snowfall ramp (C) keeps the mass balance continuous where the seasonal amplitude
# vanishes, so the backward-Euler root find never lands on a jump (a jump in B is multiplied
# by dt, and a long step turns a small one into a large volume error).
ICE_SNOW_RAMP_C = 1.0


def snow_fraction(temperature_c: np.ndarray, amplitude_c: np.ndarray, threshold_c: float = RAIN_SNOW_THRESHOLD_C) -> np.ndarray:
    """Share of a sinusoidal year below the rain-snow threshold (RFC 0015 D1, #789).

    Assumes precipitation spreads evenly over the year. Where the amplitude vanishes (a
    zero-tilt world), falls back to the continuous ICE_SNOW_RAMP_C ramp around the
    threshold, so the root find never meets a jump. Tiny nonzero amplitudes are clamped
    to half the ramp width before the arcsin: at amplitude 0.01 C the unclamped form
    switches over 0.02 C, a near-step the response curve should not see (#806 review).
    """
    amp = np.asarray(amplitude_c, dtype=float)
    eff = np.maximum(amp, ICE_SNOW_RAMP_C / 2.0)
    ratio = np.clip((threshold_c - np.asarray(temperature_c, dtype=float)) / np.maximum(eff, 1e-6), -1.0, 1.0)
    seasonal = 0.5 + np.arcsin(ratio) / np.pi
    ramp = np.clip(0.5 + (threshold_c - np.asarray(temperature_c, dtype=float)) / ICE_SNOW_RAMP_C, 0.0, 1.0)
    return np.where(amp > 1e-3, seasonal, ramp)


def basal_heat_w_m2(thickness_m: np.ndarray, surface_c: np.ndarray, frictional_w_m2) -> np.ndarray:
    """Net basal heat (W/m^2): geothermal plus frictional heating, less the heat conducted
    up into colder ice (RFC 0015 D1, #789). Ice can't be warmer than its pressure-melting
    point, so a surface above it conducts nothing; the clamp also keeps the term bounded
    as H -> 0. Without ice the bed state is undefined (-inf: never thawed)."""
    h = np.asarray(thickness_m, dtype=float)
    t_pmp = -ICE_PRESSURE_MELT_C_PER_M * h
    conducted = ICE_THERMAL_CONDUCTIVITY_W_M_K * np.clip(t_pmp - np.asarray(surface_c, dtype=float), 0.0, None) / np.maximum(h, 1e-9)
    return np.where(h > 0.0, ICE_GEOTHERMAL_FLUX_W_M2 + np.asarray(frictional_w_m2, dtype=float) - conducted, -np.inf)


def frictional_heat_w_m2(tau_b_pa: np.ndarray, sliding_m_per_yr: np.ndarray) -> np.ndarray:
    """Frictional heating at the sliding base (W/m^2) from yield stress (Pa) times sliding
    speed (m/yr): J/m^2/yr divided by seconds per year (RFC 0015 D1, #789)."""
    return np.asarray(tau_b_pa, dtype=float) * np.asarray(sliding_m_per_yr, dtype=float) / SECONDS_PER_YEAR

# A plastic profile on one or two cells is meaningless: a body with room for fewer cells than
# this (its domain: its own nodes plus the ground it could advance onto) spreads its volume
# evenly over its own nodes, under the same volume contract. The test is the room, not the
# body's current size: a one- or two-node body can hold kilometres of ice (lake and river ice
# froze in place like that until #539), and held to its own nodes it saturates and sheds the
# excess as meltwater every step.
ICE_BODY_MIN_NODES = 3

# Basal sliding: a share of the depth-averaged balance velocity on a warm bed, none on a frozen
# one. Velocities divide by thickness, floored here so a thin margin doesn't blow up.
ICE_SLIDING_FRACTION = 0.7
ICE_VELOCITY_MIN_THICKNESS_M = 10.0

# Root find for the margin position d (metres of graph distance). The bracket is grown outward
# from last step's extent, starting at about one edge length; the margin is then located to
# ICE_ROOT_TOLERANCE_M, a fraction of a percent of a 60 km cell.
ICE_ROOT_TOLERANCE_M = 100.0
ICE_ROOT_MAX_ITERATIONS = 40
# How many times an evaluation re-solves after dropping marine nodes the ice can't ground.
ICE_FLOTATION_PASSES = 6

_FLOTATION_RATIO = RHO_WATER / RHO_ICE

# End-of-step march log (RFC 0015, #789): one entry per marched step, with substeps,
# marched/held years, whether an equilibrium diagnostic fired, the volume path, and any
# tipping-point growth. Under D3 `settled` is diagnostic only; it does not mean the march held.
# Bounded: a long-running server would otherwise grow this list forever, and readers only
# ever need the latest entry (#806 review).
MARCH_LOG: deque[dict] = deque(maxlen=64)


@dataclass
class SurfaceClimate:
    """Per-node climate the mass balance needs. `temperature_c` is the annual mean at the
    node's current (ice-free, already deflected) surface, so the ice surface sits
    the model's standard lapse rate above the bed."""

    precipitation_mm: np.ndarray
    temperature_c: np.ndarray
    seasonal_amplitude_c: np.ndarray
    is_frozen: np.ndarray
    # Last step's frictional heat (W/m^2), tau_b * u_b / Y, aligned with these nodes; 0
    # where the hydrology cache has nothing to read (RFC 0015 D1, #789). `is_frozen` is kept
    # so existing callers still construct: neither the snow switch nor the frozen-precipitation
    # account reads it anymore (both use snow shares).
    frictional_heat_w_m2: np.ndarray | None = None
    # Dry-share snowfall in whole-cell mm (the partition's ice-snow plus bare-snow parts),
    # so the frozen-precipitation account follows exactly the snow the partition booked
    # (#806 review). None where the caller predates the partition (direct unit fixtures):
    # the account then falls back to the ground-phase snow share.
    dry_snow_mm: np.ndarray | None = None
    # The wet share that fell as snow on a bed-frozen lake already has a phase (#1005).
    bed_frozen_snow_mm: np.ndarray | None = None
    # Star-colour exposed-ice melt contrast (RFC 0025 §4); 1.0 at 5772 K.
    ice_contrast: float = 1.0
    # Optional split snow melt gain (#1286 M4). When None, falls back to `ice_contrast`.
    snow_contrast: float | None = None

    @property
    def resolved_snow_contrast(self) -> float:
        return self.ice_contrast if self.snow_contrast is None else self.snow_contrast

    def subset(self, idx: np.ndarray) -> "SurfaceClimate":
        return SurfaceClimate(
            self.precipitation_mm[idx], self.temperature_c[idx], self.seasonal_amplitude_c[idx], self.is_frozen[idx],
            None if self.frictional_heat_w_m2 is None else self.frictional_heat_w_m2[idx],
            None if self.dry_snow_mm is None else self.dry_snow_mm[idx],
            None if self.bed_frozen_snow_mm is None else self.bed_frozen_snow_mm[idx],
            self.ice_contrast,
            self.snow_contrast,
        )

    def rates(self, thickness_m: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """(accumulation, surface melt, basal melt), metres of ice per Myr, under `thickness_m`
        of ice (RFC 0015 D1, #789; the m/yr physical rates times 10^6 at this one interface).

        Snowfall is the year's snow share `f_snow` of precipitation, on the lapse-corrected
        surface, by mass. Surface melt ablates that snow first at DDF_snow, then bare ice at
        DDF_ice with the degree-days left over. Basal melt is the net basal energy balance at
        the trial thickness, so melt is zero exactly at the thaw boundary and continuous
        across it. Every rate is >= 0."""
        thickness = np.clip(np.asarray(thickness_m, dtype=float), 0.0, None)
        surface_c = air_temperature_at_elevation(self.temperature_c, 0.0, thickness)
        to_ice = RHO_WATER / RHO_ICE
        snow_mm = snow_fraction(surface_c, self.seasonal_amplitude_c) * np.asarray(self.precipitation_mm, dtype=float)
        if self.bed_frozen_snow_mm is not None:
            snow_mm += self.bed_frozen_snow_mm
        snow_we = snow_mm * 1.0e-3
        pdd = 365.25 * hydrology.seasonal_positive_degrees(surface_c, self.seasonal_amplitude_c, 0.0)
        ddf_snow_m = DDF_SNOW_MM_WATER_PER_DAY_K * 1.0e-3 * self.resolved_snow_contrast
        snow_capacity = ddf_snow_m * pdd
        snow_melt = np.minimum(snow_we, snow_capacity)
        if ddf_snow_m > 0.0:
            pdd_left = np.maximum(pdd - snow_melt / ddf_snow_m, 0.0)
        else:
            # Zero snow melt gain: unmelted snow shields the underlying ice from ablation (#1286).
            pdd_left = np.where(snow_we > 0.0, 0.0, pdd)
        ice_melt = np.where(
            thickness > 0.0,
            DDF_ICE_MM_WATER_PER_DAY_K * 1.0e-3 * self.ice_contrast * pdd_left,
            0.0,
        )
        frictional = 0.0 if self.frictional_heat_w_m2 is None else self.frictional_heat_w_m2
        basal = W_M2_TO_M_ICE_PER_YR * np.clip(basal_heat_w_m2(thickness, surface_c, frictional), 0.0, None)
        return snow_we * to_ice * 1.0e6, (snow_melt + ice_melt) * to_ice * 1.0e6, basal * 1.0e6


def warm_based(
    thickness_m: np.ndarray, surface_temperature_c: np.ndarray, frictional_w_m2: np.ndarray | float | None = None
) -> np.ndarray:
    """Thawed bed under `thickness_m` of ice (RFC 0015 D1, #789): one thermal state, where
    the net basal heat with last step's frictional heat is >= 0. Each caller reads it at its
    own thickness (melt at the trial thickness inside `rates()`, membership at the opening
    thickness, the diagnostic at the closing one). 0 heat where the cache has nothing."""
    frictional = 0.0 if frictional_w_m2 is None else frictional_w_m2
    return basal_heat_w_m2(thickness_m, np.asarray(surface_temperature_c, dtype=float), frictional) >= 0.0


def yield_stress_pa(mobile_cover_m: np.ndarray, is_warm: np.ndarray) -> np.ndarray:
    """Basal yield stress: soft only where a thawed bed has sediment to deform."""
    softness = np.where(is_warm, np.clip(np.asarray(mobile_cover_m, dtype=float) / ICE_SOFT_BED_COVER_M, 0.0, 1.0), 0.0)
    return ICE_YIELD_STRESS_HARD_PA + (ICE_YIELD_STRESS_SOFT_PA - ICE_YIELD_STRESS_HARD_PA) * softness


def flotation_thickness_m(bed_m: np.ndarray, sea_level_m: float, is_ocean: np.ndarray) -> np.ndarray:
    """Ice thickness at which a column on `bed_m` just floats: 0 off the connected ocean, where
    there is no seawater to float it (#552)."""
    return _FLOTATION_RATIO * floating_water_depth_m(bed_m, sea_level_m, is_ocean)


def is_grounded(depth_m: np.ndarray, unloaded_bed_m: np.ndarray, sea_level_m: float, is_ocean: np.ndarray) -> np.ndarray:
    """Grounded ice, by exactly the test `lithosphere.grounded_ice_load_kg_m2` loads with: the
    ice outweighs the water it displaces on the unloaded bed, and ice off the connected ocean
    displaces none (#552)."""
    water_depth = floating_water_depth_m(unloaded_bed_m, sea_level_m, is_ocean)
    return RHO_ICE * np.clip(depth_m, 0.0, None) - RHO_WATER * water_depth > 0.0


def symmetric_graph(
    points: np.ndarray, neighbor_idx: np.ndarray, planet_radius_m: float = PLANET_RADIUS_KM * 1000.0,
) -> csr_matrix:
    """The k-NN graph made symmetric (k-NN isn't), weighted by great-circle edge length in
    metres."""
    n, k = neighbor_idx.shape
    rows = np.repeat(np.arange(n), k)
    cols = neighbor_idx.ravel()
    keep = rows != cols
    rows, cols = rows[keep], cols[keep]
    lo, hi = np.minimum(rows, cols), np.maximum(rows, cols)
    key = np.unique(lo.astype(np.int64) * n + hi)
    lo, hi = key // n, key % n
    length = np.maximum(
        geometry.angular_distance(points[lo], points[hi])
        * (float(planet_radius_m) / 1000.0) * 1000.0,
        1.0,
    )
    graph = coo_matrix(
        (np.concatenate([length, length]), (np.concatenate([lo, hi]), np.concatenate([hi, lo]))), shape=(n, n)
    )
    return graph.tocsr()


def _restrict_kernel(indptr, indices, data, keep):
    """CSR arrays of the edges whose two ends are both in `keep`, in their stored order."""
    n = indptr.shape[0] - 1
    out_indptr = np.zeros(n + 1, dtype=indptr.dtype)
    out_indices = np.empty(indices.shape[0], dtype=indices.dtype)
    out_data = np.empty(data.shape[0], dtype=data.dtype)
    m = 0
    for i in range(n):
        if keep[i]:
            for e in range(indptr[i], indptr[i + 1]):
                j = indices[e]
                if keep[j]:
                    out_indices[m] = j
                    out_data[m] = data[e]
                    m += 1
        out_indptr[i + 1] = m
    return out_indptr, out_indices[:m].copy(), out_data[:m].copy()


def median_edge_m(graph: csr_matrix) -> float:
    """The graph's typical edge length in metres: the step the margin root find resolves to."""
    return float(np.median(graph.data)) if graph.nnz else 1.0


def _restrict(graph: csr_matrix, keep: np.ndarray) -> csr_matrix:
    """`graph` with every edge touching a node outside `keep` removed (same shape).

    Filters the CSR rows directly (#147): the march calls this twice a substep, and the
    round trip through COO and back re-sorted every surviving edge each time. The stored
    edge order is the one that round trip gave, so searches over the result break ties
    the same way."""
    graph = graph.tocsr()
    if not graph.has_canonical_format:
        graph = graph.copy()
        graph.sum_duplicates()
    indptr, indices, data = _restrict_kernel(
        graph.indptr, graph.indices, graph.data, np.ascontiguousarray(keep, dtype=np.bool_)
    )
    return csr_matrix((data, indices, indptr), shape=graph.shape)


def _upwind(s_up: float, b_up: float, b_i: float, c_i: float, step_m: float) -> float:
    """Surface at node i from an accepted upwind point at distance `step_m`. Nye's relation
    with the edge's mean thickness, ((H_i + H_up) / 2) * (s_i - s_up) = c * step, which is
    exact along a straight flat-bed path (s^2 grows by 2 c dx). The one-point root of
    issue #353 uses H_i alone and under-reads the first cells off a margin by up to ~30%.

    Clamping the discriminant's linear term at zero keeps the update monotone (ds_i/ds_up in
    [0, 1)) and causal (s_i > s_up for step > 0), and it never divides by H, so an H = 0 margin
    is regular. The result is never below the bed: a bump that pokes through stays ice-free."""
    x = max(0.0, 2.0 * s_up - b_i - b_up)
    s = 0.5 * ((b_i + b_up) + np.sqrt(x * x + 8.0 * c_i * step_m))
    return max(s, b_i)


def _margin_point(i, e, j, phi, nbr_phi, nbr_bed, nbr_cap, nbr_ocean, ocean, bed, sea_level, d):
    """Where frontier edge e (active i, inactive j) puts the margin: fraction t of the edge
    from i, found by interpolating phi linearly to `d`, so the margin moves continuously with
    d. An edge toward a node the body can never occupy (a wall, or a domain node dropped as
    floating, marked by phi = -inf) stops at mid-edge. Returns (t, bed there, thickness
    there): zero, or the flotation thickness where the bed is below sea level and the edge
    ends at connected ocean (a grounding line; #552 -- an enclosed pit has no water to float
    ice, so its margin is a plain ice edge)."""
    if j >= 0 and phi[j] <= d:
        t = 0.5
    elif nbr_phi[e] > phi[i]:
        t = (d - phi[i]) / (nbr_phi[e] - phi[i])
    else:
        t = 1.0
    t = min(max(t, 0.0), nbr_cap[e])
    b_m = bed[i] + t * (nbr_bed[e] - bed[i])
    wet = nbr_ocean[e] or ocean[i]
    return t, b_m, (_FLOTATION_RATIO * max(0.0, sea_level - b_m) if wet else 0.0)


def _segment_mean(h0, h1):
    """Mean thickness along a segment whose H^2 runs linearly from h0^2 to h1^2 -- exactly
    Nye's flat-bed profile, so margin cells hold the right volume at 60-180 km spacing."""
    a = h0 * h0
    b = h1 * h1
    if abs(b - a) <= 1e-9 * (a + b) or a + b == 0.0:
        return 0.5 * (h0 + h1)
    return (2.0 / 3.0) * (b * np.sqrt(b) - a * np.sqrt(a)) / (b - a)


def _plastic_sweep(
    indptr, nbr, length, nbr_phi, nbr_bed, nbr_cap, nbr_ocean, ocean, phi, bed, c, sea_level, d, active, max_thickness
):
    """Ordered upwind sweep for the plastic surface over the `active` nodes of one domain.

    Frontier edges seed virtual margin points (`_margin_point`); nodes are then accepted in
    increasing surface order, each taking the lowest (earliest-arrival) update from its
    accepted neighbours.

    Cell contents come from the edges, not the node alone: each edge is split at its midpoint
    and each half belongs to the cell at that end, including the stretch of a frontier edge
    the margin has pushed past mid-edge, which lies over the outside node's cell. Along an
    edge H^2 is taken as linear. A cell's mean depth is the average over its edges of the ice
    on its halves, and its cover the average covered share. A node entering the extent takes
    over exactly the ice already on its half-edges, so the volume moves continuously with d.

    Thickness is capped at `max_thickness` (GLACIER_MAX_DEPTH_M) after the sweep: a sheet too
    big for the cap gets a flat top, and the volume it can't stack spreads its margin outward
    through the root find instead of being shed. The cap is a min of a monotone field, so V(d)
    keeps its order and continuity.

    Returns (surface, mean depth, cover)."""
    n = len(phi)
    surface = np.full(n, np.nan)
    tentative = np.full(n, np.inf)
    done = np.zeros(n, dtype=np.bool_)
    heap = [(0.0, np.int64(0))]
    heap.pop()
    for i in range(n):
        if not active[i]:
            continue
        best = np.inf
        for e in range(indptr[i], indptr[i + 1]):
            j = nbr[e]
            if j >= 0 and active[j]:
                continue
            t, b_m, h_m = _margin_point(i, e, j, phi, nbr_phi, nbr_bed, nbr_cap, nbr_ocean, ocean, bed, sea_level, d)
            best = min(best, _upwind(b_m + h_m, b_m, bed[i], c[i], t * length[e]))
        if best < np.inf:
            tentative[i] = best
            heapq.heappush(heap, (best, np.int64(i)))
    while len(heap) > 0:
        s, i = heapq.heappop(heap)
        if done[i] or s > tentative[i]:
            continue
        done[i] = True
        surface[i] = s
        for e in range(indptr[i], indptr[i + 1]):
            j = nbr[e]
            if j < 0 or not active[j] or done[j]:
                continue
            candidate = _upwind(s, bed[i], bed[j], c[j], length[e])
            if candidate < tentative[j]:
                tentative[j] = candidate
                heapq.heappush(heap, (candidate, np.int64(j)))
    for i in range(n):
        if active[i] and not done[i]:
            surface[i] = bed[i]  # an active patch with no margin at all: no profile to build
        elif active[i]:
            surface[i] = min(surface[i], bed[i] + max_thickness)
    depth = np.zeros(n)
    cover = np.zeros(n)
    for i in range(n):
        if not active[i]:
            continue
        h_i = max(surface[i] - bed[i], 0.0)
        degree = indptr[i + 1] - indptr[i]
        if degree == 0:
            depth[i] += h_i
            cover[i] += 1.0
            continue
        for e in range(indptr[i], indptr[i + 1]):
            j = nbr[e]
            if j >= 0 and active[j]:
                h_j = max(surface[j] - bed[j], 0.0)
                depth[i] += _segment_mean(h_i, np.sqrt(0.5 * (h_i * h_i + h_j * h_j))) / degree
                cover[i] += 1.0 / degree
                continue
            t, _, h_m = _margin_point(i, e, j, phi, nbr_phi, nbr_bed, nbr_cap, nbr_ocean, ocean, bed, sea_level, d)
            if t <= 0.5:
                depth[i] += 2.0 * t * _segment_mean(h_i, h_m) / degree
                cover[i] += 2.0 * t / degree
                continue
            # Past mid-edge: the far half (out to the margin) is over j's cell.
            h_half = np.sqrt(max(h_i * h_i + (0.5 / t) * (h_m * h_m - h_i * h_i), 0.0))
            depth[i] += _segment_mean(h_i, h_half) / degree
            cover[i] += 1.0 / degree
            degree_j = indptr[j + 1] - indptr[j]
            depth[j] += 2.0 * (t - 0.5) * _segment_mean(h_half, h_m) / degree_j
            cover[j] += 2.0 * (t - 0.5) / degree_j
    return surface, depth, cover


def _balance_flux(order, indptr, indices, length, surface, is_ice, source):
    """Accumulate `source` down the ice surface with multiple-direction weights proportional
    to each lower neighbour's surface slope (Le Brocq et al. 2006: single-direction routing
    streaks balance flux into lines). `order` lists ice nodes highest surface first, so each
    node is complete before it passes flux on. Negative accumulated flux is clipped to zero;
    flux leaving the ice (to a node not in `is_ice`) leaves the sum."""
    flux = np.zeros(len(surface))
    for k in range(len(order)):
        i = order[k]
        q = max(flux[i] + source[i], 0.0)
        flux[i] = q
        total = 0.0
        for e in range(indptr[i], indptr[i + 1]):
            j = indices[e]
            if is_ice[j] and surface[j] < surface[i]:
                total += (surface[i] - surface[j]) / length[e]
        if total <= 0.0 or q <= 0.0:
            continue
        for e in range(indptr[i], indptr[i + 1]):
            j = indices[e]
            if is_ice[j] and surface[j] < surface[i]:
                flux[j] += q * ((surface[i] - surface[j]) / length[e]) / total
    return flux


@dataclass
class BodyBalance:
    """One ice body's volume budget for the step (m^3). The contract is
    closing = opening + accumulation - surface_melt - basal_melt - calved - overflow - capped.
    `overflow_m3` is what a saturated body can't hold; `capped_m3` is ice shed at the
    GLACIER_MAX_DEPTH_M guard (see `IceLedger`)."""

    nodes: np.ndarray
    opening_m3: float
    accumulation_m3: float
    surface_melt_m3: float
    basal_melt_m3: float
    calved_m3: float
    overflow_m3: float
    closing_m3: float
    capped_m3: float = 0.0
    margin_m: float = 0.0  # the solved d (signed graph distance of the margin from S), metres
    saturated: bool = False
    # Every node whose ice this body sets: its own nodes, plus the ground it can advance onto.
    domain_nodes: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int64))

    @property
    def residual_m3(self) -> float:
        return (
            self.opening_m3 + self.accumulation_m3 - self.surface_melt_m3 - self.basal_melt_m3
            - self.calved_m3 - self.overflow_m3 - self.capped_m3 - self.closing_m3
        )


@dataclass
class IceLedger:
    """The world's glacier-ice budget for one step (m^3 of ice). `opening_m3` is last step's
    glacier_depth and `closing_m3` the ice after the solve, which is next step's opening.
    `snow_melted_m3` is snowfall on ice-free ground that melts within the step and never joins
    the ice. `lake_cap_transfer_m3` is physical ice added from a lake cap after the march (#990).

    `capped_m3` is ice shed as meltwater at the GLACIER_MAX_DEPTH_M guard, and
    `capped_nodes` how many nodes reached it (including sheets whose plastic profile was
    flattened there, which sheds nothing). Real ice spreads and melts at its base long before
    5 km, so either being nonzero means some sink or flow is missing for that ice, and it is
    logged as a warning (`warn_if_capped`)."""

    opening_m3: float = 0.0
    accumulation_m3: float = 0.0
    surface_melt_m3: float = 0.0
    basal_melt_m3: float = 0.0
    calved_m3: float = 0.0
    overflow_m3: float = 0.0
    closing_m3: float = 0.0
    snow_melted_m3: float = 0.0
    capped_m3: float = 0.0
    capped_nodes: int = 0
    lake_cap_transfer_m3: float = 0.0

    @property
    def meltwater_m3(self) -> float:
        """Ice that left as liquid water this step, the volume `step_ice`'s meltwater carries:
        surface and basal melt, overflow, ice shed at the depth guard, and snow that melted on
        bare ground. Calved ice isn't included because it goes to the ocean unrouted. See
        hydrology's "Water units" (issue #355)."""
        return self.surface_melt_m3 + self.basal_melt_m3 + self.overflow_m3 + self.capped_m3 + self.snow_melted_m3

    @property
    def residual_m3(self) -> float:
        return (
            self.opening_m3 + self.lake_cap_transfer_m3 + self.accumulation_m3
            - self.surface_melt_m3 - self.basal_melt_m3
            - self.calved_m3 - self.overflow_m3 - self.capped_m3 - self.closing_m3
        )


@dataclass
class FrozenPrecipitation:
    """Where one step's diagnostic frozen precipitation went, in physical m^3 of water (RFC 0016
    G0, #732). `land_m3` falls on land nodes. `retained_m3` entered the ice, on land or on the
    ocean; `ocean_retained_m3` is the ocean part, an input the land boundary would otherwise
    miss. `bare_melted_m3` fell on bare land and melted within the step."""

    land_m3: float
    ocean_retained_m3: float
    retained_m3: float
    bare_melted_m3: float


@dataclass
class GlacierWaterLedger:
    """RFC 0016 G0's interim glacier-water account for one step, in physical m^3 of water
    (#732). It is bookkeeping beside the ice: nothing in the model reads it, and its release is
    booked here but never routed, so closing it says nothing about where that water physically
    goes. Scaled ice volumes only ever set the release fraction; they are never subtracted from
    physical precipitation. RFC 0015's physical accounts replace it."""

    opening_m3: float
    frozen: FrozenPrecipitation
    melt_release_m3: float
    calving_release_m3: float
    overflow_release_m3: float
    guard_release_m3: float
    closing_m3: float
    # The opening came from the model ice this step, so it is initial state, not a prior closing.
    initialized_from_ice: bool
    lake_cap_transfer_m3: float = 0.0

    @property
    def release_m3(self) -> float:
        return self.melt_release_m3 + self.calving_release_m3 + self.overflow_release_m3 + self.guard_release_m3

    @property
    def external_input_m3(self) -> float:
        """Frozen precipitation entering the land boundary."""
        return self.frozen.land_m3 + self.frozen.ocean_retained_m3

    @property
    def outward_m3(self) -> float:
        """Water this account books as leaving: glacier release plus bare-ground snowmelt."""
        return self.release_m3 + self.frozen.bare_melted_m3

    @property
    def residual_m3(self) -> float:
        return self.closing_m3 - self.opening_m3 - self.frozen.retained_m3 - self.lake_cap_transfer_m3 + self.release_m3


def update_glacier_water_account(
    prior_balance_m3: float | None, ledger: IceLedger, frozen: FrozenPrecipitation
) -> GlacierWaterLedger:
    """One step of the account. The account releases the fraction of opening ice lost this
    step and so follows the ice history (RFC 0016). A save without a balance opens from its
    opening ice converted by mass (`RHO_ICE / RHO_WATER`, RFC 0015 D1, #789).
    With no opening ice the released fraction is zero."""
    initialized = prior_balance_m3 is None
    opening = (
        ledger.opening_m3 * RHO_ICE / RHO_WATER if initialized else prior_balance_m3
    )
    melt = ledger.surface_melt_m3 + ledger.basal_melt_m3
    lost = melt + ledger.calved_m3 + ledger.overflow_m3 + ledger.capped_m3
    fraction = min(lost / ledger.opening_m3, 1.0) if ledger.opening_m3 > 0.0 else 0.0
    balance = opening + frozen.retained_m3
    lake_cap_transfer_m3 = ledger.lake_cap_transfer_m3 * RHO_ICE / RHO_WATER
    per_ice_m3 = fraction * balance / lost if lost > 0.0 else 0.0
    released = {
        "melt_release_m3": per_ice_m3 * melt,
        "calving_release_m3": per_ice_m3 * ledger.calved_m3,
        "overflow_release_m3": per_ice_m3 * ledger.overflow_m3,
        "guard_release_m3": per_ice_m3 * ledger.capped_m3,
    }
    return GlacierWaterLedger(
        opening_m3=float(opening),
        frozen=frozen,
        closing_m3=float(max(balance - sum(released.values()), 0.0) + lake_cap_transfer_m3),
        initialized_from_ice=initialized,
        lake_cap_transfer_m3=lake_cap_transfer_m3,
        **{key: float(value) for key, value in released.items()},
    )


def warn_if_capped(ledger: IceLedger) -> None:
    """Log a warning when any ice reached GLACIER_MAX_DEPTH_M in the solve (see `IceLedger`)."""
    if ledger.capped_nodes == 0 and ledger.capped_m3 <= 0.0:
        return
    _logger.warning(
        "glacier ice reached GLACIER_MAX_DEPTH_M (%.0f m) at %d nodes, %.3g km^3 shed as meltwater: "
        "a missing sink or flow for ice this thick",
        hydrology.GLACIER_MAX_DEPTH_M, ledger.capped_nodes, ledger.capped_m3 / 1e9,
    )


@dataclass
class IceStep:
    """One glacier step's diagnostics, aligned with hydrology's node arrays and kept on
    `HydrologyFields.ice`, which keeps them available on save and reload.

    `thickness` is the plastic profile's ice thickness at each node and `covered` the cell's
    ice-covered fraction. `calved_m3` is ice that left for the ocean, unrouted. The sliding
    speed is reported in m/yr as a calibrated estimate from the model's mass-balance flux.
    D3's `abrasion_depth_m` is the material-limited depth fed back into the working bed;
    `raw_abrasion_depth_m` retains uncapped physical demand for the erosion budget.
    `ice_release_depth_m` and `bare_snowmelt_depth_m` give the two meltwater sources
    in metres of ice over each cell. `surface_melt_depth_m` is the surface-melt share
    of ice release. Older cached steps lack these diagnostics."""

    thickness: np.ndarray
    covered: np.ndarray
    warm_based: np.ndarray
    balance_flux_m3_per_yr: np.ndarray
    sliding_speed_m_per_yr: np.ndarray
    calved_m3: np.ndarray
    ledger: IceLedger
    bodies: list[BodyBalance] = field(default_factory=list)
    frozen_precipitation: FrozenPrecipitation | None = None
    abrasion_depth_m: np.ndarray | None = None
    raw_abrasion_depth_m: np.ndarray | None = None
    ice_release_depth_m: np.ndarray | None = None
    bare_snowmelt_depth_m: np.ndarray | None = None
    surface_melt_depth_m: np.ndarray | None = None


@dataclass
class _Domain:
    """One body's candidate nodes, as a local graph. Edges to nodes outside the domain are
    kept as walls (`nbr` = -1)."""

    nodes: np.ndarray
    indptr: np.ndarray
    nbr: np.ndarray
    length: np.ndarray
    nbr_phi: np.ndarray
    nbr_bed: np.ndarray
    nbr_cap: np.ndarray
    nbr_ocean: np.ndarray
    phi: np.ndarray
    bed: np.ndarray
    c: np.ndarray
    area: np.ndarray
    water_depth: np.ndarray
    ocean: np.ndarray
    climate: SurfaceClimate
    bare_rates: tuple[np.ndarray, np.ndarray, np.ndarray]


def _build_domain(graph, nodes, phi, bed, c, area, sea_level_m, is_ocean, climate) -> _Domain:
    local = np.full(graph.shape[0], -1, dtype=np.int64)
    local[nodes] = np.arange(len(nodes))
    sub = graph[nodes]
    cols = sub.indices
    nbr = local[cols]
    rows = np.repeat(np.arange(len(nodes)), np.diff(sub.indptr))
    wall = nbr < 0
    length = sub.data.astype(float)
    nbr_phi = np.where(wall, phi[nodes][rows] + length, phi[cols])
    sub_climate = climate.subset(nodes)
    return _Domain(
        nodes=nodes,
        indptr=sub.indptr.astype(np.int64),
        nbr=nbr,
        length=length,
        nbr_phi=nbr_phi,
        nbr_bed=bed[cols].astype(float),
        nbr_cap=np.where(wall, 0.5, 1.0),
        nbr_ocean=is_ocean[cols],
        phi=phi[nodes],
        bed=bed[nodes],
        c=c[nodes],
        area=area[nodes],
        water_depth=floating_water_depth_m(bed[nodes], sea_level_m, is_ocean[nodes]),
        ocean=is_ocean[nodes],
        climate=sub_climate,
        bare_rates=sub_climate.rates(np.zeros(len(nodes))),
    )


@dataclass
class _Shape:
    """One candidate sheet: the extent phi <= d, its surface and node thickness, and each
    cell's mean depth (what glacier_depth stores) and covered fraction."""

    d: float
    active: np.ndarray
    surface: np.ndarray
    thickness: np.ndarray
    depth: np.ndarray
    cover: np.ndarray
    volume: float
    rates: tuple[np.ndarray, np.ndarray, np.ndarray]

    def scaled(self, factor: float) -> "_Shape":
        return _Shape(
            self.d, self.active, self.surface, self.thickness * factor, self.depth * factor, self.cover,
            self.volume * factor, self.rates,
        )

    def budget_rates(self, dom: _Domain) -> tuple[float, float, float]:
        """Area-weighted (accumulation, surface melt, basal melt), m^3/Myr: the covered area at
        the solved thickness, plus positive-balance bare ground, whose snow feeds the body."""
        acc, sm, bm = self.rates
        acc0, sm0, _ = dom.bare_rates
        covered = self.cover * dom.area
        bare = (1.0 - np.minimum(self.cover, 1.0)) * dom.area * ((acc0 - sm0) > 0.0)
        return (
            float(_stable_dot(covered, acc) + _stable_dot(bare, acc0)),
            float(_stable_dot(covered, sm) + _stable_dot(bare, sm0)),
            float(_stable_dot(covered, bm)),
        )


def _shape(
    dom: _Domain, d: float, sea_level_m: float, max_flotation_passes: int = ICE_FLOTATION_PASSES,
    pre_dropped: np.ndarray | None = None,
) -> _Shape:
    """The plastic sheet filling the extent phi <= d, less marine cells it can't ground. A
    dropped cell becomes a wall, which can thin its neighbours enough to float them too, so
    this repeats; anything still afloat after the last pass is left bare."""
    active = dom.phi <= d
    phi = dom.phi.copy()
    if pre_dropped is not None:
        drop_here = active & pre_dropped
        active = active & ~drop_here
        phi[drop_here] = -np.inf
    converged = False
    for attempt in range(max_flotation_passes + 1):
        surface, depth, cover = _plastic_sweep(
            dom.indptr, dom.nbr, dom.length, dom.nbr_phi, dom.nbr_bed, dom.nbr_cap, dom.nbr_ocean, dom.ocean, phi, dom.bed, dom.c,
            sea_level_m, d, active,
            hydrology.GLACIER_MAX_DEPTH_M,
        )
        # Any cell holding ice it can't ground -- in the extent, or outside it under the margin
        # past mid-edge -- is dropped: it becomes a wall the ice stops half-way to.
        floating = (depth > 0.0) & (dom.water_depth > 0.0) & ~is_grounded(depth, dom.bed, sea_level_m, dom.ocean)
        if not np.any(floating):
            converged = True
            break
        active = active & ~floating
        if attempt < max_flotation_passes:
            phi[floating] = -np.inf
        else:
            depth = np.where(floating, 0.0, depth)
            cover = np.where(floating, 0.0, cover)
    # Outside nodes can hold the margin ice past mid-edge; dropped (floating) ones hold none.
    holds = active | ((cover > 0.0) & (phi > -np.inf))
    depth = np.where(holds, depth, 0.0)
    cover = np.where(holds, cover, 0.0)
    # The mass balance reads each cell's mean thickness where it's covered, not the node's: a
    # node joining the extent has zero thickness at its own margin, but the ice already over
    # its cell doesn't change, so the balance stays continuous in d.
    mean_thickness = np.divide(depth, cover, out=np.zeros_like(depth), where=cover > 0.0)
    thickness = np.where(active, np.clip(surface - dom.bed, 0.0, None), mean_thickness)
    surface = np.where(active, surface, np.nan)
    volume = float(_stable_dot(depth, dom.area))
    shape = _Shape(d, active, surface, thickness, depth, cover, volume, dom.climate.rates(mean_thickness))
    shape._exact_flotation = converged or max_flotation_passes >= ICE_FLOTATION_PASSES
    shape._dropped_floating = ((dom.phi <= d) & (phi == -np.inf)) if converged else None
    return shape


_DEFAULT_SHAPE = _shape


def _shape_is_custom() -> bool:
    """True when a test monkeypatched `_shape` (ignoring `trace.wrap` decorators from profiling)."""
    return _shape is not _DEFAULT_SHAPE and getattr(_shape, "__wrapped__", None) is not _DEFAULT_SHAPE


def _bracketed_root(f, lo: float, hi: float, f_lo: float, f_hi: float, tolerance: float):
    """Illinois false position on a bracket with f(lo) <= 0 < f(hi). Returns the final
    (lo, hi): f may jump (a node freezing over, a cell grounding), so the caller picks a side
    rather than trusting a point root."""
    side = 0
    for _ in range(ICE_ROOT_MAX_ITERATIONS):
        if hi - lo <= tolerance:
            break
        x = hi - f_hi * (hi - lo) / (f_hi - f_lo) if f_hi != f_lo else 0.5 * (lo + hi)
        if not lo < x < hi:
            x = 0.5 * (lo + hi)
        fx = f(x)
        if fx <= 0.0:
            lo, f_lo = x, fx
            if side == -1:
                f_hi *= 0.5
            side = -1
        else:
            hi, f_hi = x, fx
            if side == 1:
                f_lo *= 0.5
            side = 1
    return lo, hi


def _extract_shape_slopes(cache: dict[float, _Shape], dom: _Domain, d_center: float) -> tuple[float, float] | None:
    """Estimate (dV/dd, dB/dd) from two distinct cached shapes on the same substep (#1263)."""
    if len(cache) < 2:
        return None
    shapes = sorted(cache.values(), key=lambda s: abs(s.d - d_center))
    s0 = shapes[0]
    partner = next((s for s in shapes[1:] if abs(s.d - s0.d) >= 10.0), None)
    if partner is None:
        partner = next((s for s in shapes[1:] if abs(s.d - s0.d) >= 1.0), None)
    if partner is None:
        return None
    dd = partner.d - s0.d
    dv_dd = (partner.volume - s0.volume) / dd
    if not (dv_dd > 0.0 and math.isfinite(dv_dd)):
        return None
    a0, sm0, bm0 = s0.budget_rates(dom)
    a1, sm1, bm1 = partner.budget_rates(dom)
    db_dd = ((a1 - sm1 - bm1) - (a0 - sm0 - bm0)) / dd
    return (dv_dd, db_dd) if math.isfinite(db_dd) else None


def _finalize_plastic_shape(
    dom: _Domain, final: _Shape, opening_m3: float, dt_myr: float, saturated: bool, slopes: tuple[float, float] | None,
):
    r_acc, r_sm, r_bm = final.budget_rates(dom)
    unscaled_v = final.volume
    net_b = r_acc - r_sm - r_bm
    acc, sm, bm = dt_myr * r_acc, dt_myr * r_sm, dt_myr * r_bm
    target = opening_m3 + acc - sm - bm
    excess = 0.0
    if saturated:
        excess = max(target - final.volume, 0.0)
        target -= excess
    if target < 0.0:
        # The scaled-to side melted more than existed: melt only what there was.
        shortfall = -target
        sm_share = sm / max(sm + bm, 1e-30)
        sm -= shortfall * sm_share
        bm -= shortfall * (1.0 - sm_share)
        target = 0.0
    if final.volume > 0.0:
        final = final.scaled(target / final.volume)
    next_pred = (final.d, unscaled_v, net_b, slopes[0], slopes[1]) if (not saturated and unscaled_v > 0.0 and slopes) else None
    return final, acc, sm, bm, excess, saturated, next_pred


def _eval_predictor_point(exact_shape, dom: _Domain, opening_m3: float, dt_myr: float, d: float):
    s = exact_shape(d)
    a, sm, bm = s.budget_rates(dom)
    b = a - sm - bm
    t = opening_m3 + dt_myr * b
    return s, s.volume, b, s.volume - t, t


def _predictor_accepts(d: float, v: float, t: float, f: float, slope: float, d_prev: float, step_m: float, d_min: float, d_max: float, eps: float, margin_tol_m: float) -> bool:
    rel = abs(f) / max(v, t, 1.0)
    return (
        abs(d - d_prev) < step_m
        and d_min < d < d_max
        and v > 0.0
        and t > 0.0
        and rel <= eps
        and abs(f / slope) <= margin_tol_m
    )


def _bracket_pair(d_a: float, f_a: float, d_b: float, f_b: float):
    if f_a <= 0.0 < f_b and d_a < d_b:
        return d_a, d_b, f_a, f_b
    if f_b <= 0.0 < f_a and d_b < d_a:
        return d_b, d_a, f_b, f_a
    return None


def _try_predictor_corrector(
    exact_shape, dom: _Domain, opening_m3: float, dt_myr: float, step_m: float, d_min: float, d_max: float,
    eps: float, margin_tol_m: float, pred: tuple[float, float, float, float, float],
):
    """Clamped 1-to-3-build secant predictor-corrector matching Rust `try_predictor_corrector` (#1263)."""
    d_prev, v_prev, b_prev, dv_dd, db_dd = pred
    denom = dv_dd - dt_myr * db_dd
    if not (dv_dd > 0.0 and denom > 0.0 and math.isfinite(denom)):
        return "fallback", None
    delta1 = (opening_m3 + dt_myr * b_prev - v_prev) / denom
    clamped1 = (not math.isfinite(delta1)) or abs(delta1) >= step_m
    d1 = min(max(d_prev + min(max(delta1, -step_m), step_m), d_min), d_max) if math.isfinite(delta1) else min(max(d_prev, d_min), d_max)
    s1, v1, b1, f1, t1 = _eval_predictor_point(exact_shape, dom, opening_m3, dt_myr, d1)
    geom_jump = abs(v1 - (v_prev + dv_dd * (d1 - d_prev))) / max(v1, 1.0) > 0.05
    if not clamped1 and not geom_jump and _predictor_accepts(d1, v1, t1, f1, denom, d_prev, step_m, d_min, d_max, eps, margin_tol_m):
        return "accepted", (s1, (dv_dd, db_dd))
    step2 = -f1 / denom
    if not math.isfinite(step2):
        return "fallback", None
    d2 = min(max(d1 + step2, max(d_prev - step_m, d_min)), min(d_prev + step_m, d_max))
    if abs(d2 - d1) < 1.0:
        return "fallback", None
    s2, v2, b2, f2, t2 = _eval_predictor_point(exact_shape, dom, opening_m3, dt_myr, d2)
    dd12 = d2 - d1
    raw_dv, raw_db = (v2 - v1) / dd12, (b2 - b1) / dd12
    fresh = (raw_dv, raw_db) if (raw_dv > 0.0 and math.isfinite(raw_dv) and math.isfinite(raw_db)) else (dv_dd, db_dd)
    slope12 = (f2 - f1) / dd12
    eff12 = slope12 if (slope12 > 0.0 and math.isfinite(slope12)) else denom
    if _predictor_accepts(d2, v2, t2, f2, eff12, d_prev, step_m, d_min, d_max, eps, margin_tol_m):
        return "accepted", (s2, fresh)
    br12 = _bracket_pair(d1, f1, d2, f2)
    if br12 is not None:
        return "bracketed", br12
    if not (slope12 > 0.0 and math.isfinite(slope12)):
        return "fallback", None
    d3 = min(max(d2 - f2 / slope12, max(d_prev - step_m, d_min)), min(d_prev + step_m, d_max))
    if abs(d3 - d2) < 1.0 or abs(d3 - d1) < 1.0:
        return "fallback", None
    s3, v3, b3, f3, t3 = _eval_predictor_point(exact_shape, dom, opening_m3, dt_myr, d3)
    dd23 = d3 - d2
    dv23, db23 = (v3 - v2) / dd23, (b3 - b2) / dd23
    slopes23 = (dv23, db23) if (dv23 > 0.0 and math.isfinite(dv23) and math.isfinite(db23)) else fresh
    slope23 = (f3 - f2) / dd23
    eff23 = slope23 if (slope23 > 0.0 and math.isfinite(slope23)) else eff12
    if _predictor_accepts(d3, v3, t3, f3, eff23, d_prev, step_m, d_min, d_max, eps, margin_tol_m):
        return "accepted", (s3, slopes23)
    br23 = _bracket_pair(d2, f2, d3, f3)
    return ("bracketed", br23) if br23 is not None else ("fallback", None)


def _match_body_predictor(body_nodes: np.ndarray, prev_state: tuple | None):
    """Return prior predictor tuple only when body topology has >= 90% two-way overlap (#1263)."""
    if prev_state is None:
        return None
    prev_ids, prev_counts, prev_d, prev_v, prev_b, prev_dv, prev_db, prev_sat = prev_state
    pids = prev_ids[body_nodes]
    valid = pids[pids >= 0]
    if len(valid) == 0 or np.any(valid != valid[0]):
        return None
    idx = int(valid[0])
    if idx >= len(prev_counts) or prev_sat[idx]:
        return None
    matched = len(valid)
    cur_n, prev_n = len(body_nodes), int(prev_counts[idx])
    ok_cur = matched * 10 >= 9 * cur_n or cur_n - matched <= 1
    ok_prev = matched * 10 >= 9 * prev_n or prev_n - matched <= 1
    if not ok_cur or not ok_prev:
        return None
    vals = (float(prev_d[idx]), float(prev_v[idx]), float(prev_b[idx]), float(prev_dv[idx]), float(prev_db[idx]))
    return vals if (vals[3] > 0.0 and all(math.isfinite(v) for v in vals)) else None


def _walk_root_bracket(f, d0: float, f0: float, step_m: float, d_min: float, d_max: float):
    """Walk outward from `d0` one edge at a time to bracket the root nearest `d0`."""
    if f0 <= 0.0:
        lo, f_lo = d0, f0
        while True:
            hi = min(lo + step_m, d_max)
            f_hi = f(hi)
            if f_hi > 0.0:
                return False, lo, hi, f_lo, f_hi
            lo, f_lo = hi, f_hi
            if hi >= d_max:
                return True, lo, hi, f_lo, f_hi
    hi, f_hi = d0, f0
    while True:
        lo = max(hi - step_m, d_min)
        f_lo = f(lo)
        if f_lo <= 0.0:
            return False, lo, hi, f_lo, f_hi
        hi, f_hi = lo, f_lo


def _solve_plastic_body(
    dom: _Domain,
    opening_m3: float,
    dt_myr: float,
    sea_level_m: float,
    step_m: float,
    extent_hint: float | None = None,
    *,
    root_tolerance_m: float = ICE_ROOT_TOLERANCE_M,
    trial_flotation_passes: int = ICE_FLOTATION_PASSES,
    predictor_tol: float | None = None,
    monotone_flotation: bool = False,
    predictor: tuple[float, float, float, float, float] | None = None,
    return_predictor: bool = False,
):
    """Backward-Euler volume update for one body. Returns (shape, accumulation, surface melt,
    basal melt, saturation excess, saturated) with volumes in m^3, the shape already scaled to
    the closing volume."""
    cache: dict[float, _Shape] = {}

    def _pre_dropped(d: float) -> np.ndarray | None:
        if not monotone_flotation:
            return None
        best_d, best_mask = math.inf, None
        for s in cache.values():
            mask = getattr(s, "_dropped_floating", None)
            if mask is not None and s.d >= d and s.d < best_d:
                best_d, best_mask = s.d, mask
        return best_mask

    def shape(d: float) -> _Shape:
        if d not in cache:
            pd = _pre_dropped(d)
            if trial_flotation_passes == ICE_FLOTATION_PASSES and pd is None:
                cache[d] = _shape(dom, d, sea_level_m)
            else:
                cache[d] = _shape(dom, d, sea_level_m, max_flotation_passes=trial_flotation_passes, pre_dropped=pd)
        return cache[d]

    def exact_shape(d: float) -> _Shape:
        s = cache.get(d)
        if s is not None and getattr(s, "_exact_flotation", True):
            return s
        pd = _pre_dropped(d)
        cache[d] = _shape(dom, d, sea_level_m) if pd is None else _shape(dom, d, sea_level_m, pre_dropped=pd)
        return cache[d]

    def f(d: float) -> float:
        s = shape(d)
        acc, sm, bm = s.budget_rates(dom)
        return s.volume - opening_m3 - dt_myr * (acc - sm - bm)

    d_min = float(dom.phi.min()) - 1.0
    d_max = max(float(dom.phi.max()) - (0.0 if np.any(dom.nbr < 0) else 1.0), d_min)
    pre_bracket = None
    if predictor_tol is not None and predictor is not None:
        outcome, payload = _try_predictor_corrector(
            exact_shape, dom, opening_m3, dt_myr, step_m, d_min, d_max,
            predictor_tol, max(root_tolerance_m, 250.0), predictor,
        )
        if outcome == "accepted":
            res = _finalize_plastic_shape(dom, payload[0], opening_m3, dt_myr, False, payload[1])
            return res if return_predictor else res[:6]
        if outcome == "bracketed":
            pre_bracket = payload

    if pre_bracket is not None:
        saturated = False
        lo, hi, f_lo, f_hi = pre_bracket
    else:
        d0 = _volume_extent(shape, opening_m3, d_min, d_max, step_m, extent_hint)
        saturated, lo, hi, f_lo, f_hi = _walk_root_bracket(f, d0, f(d0), step_m, d_min, d_max)

    if saturated:
        final = exact_shape(d_max)
    else:
        lo, hi = _bracketed_root(f, lo, hi, f_lo, f_hi, root_tolerance_m)
        d_win = hi if shape(lo).volume <= 0.0 or abs(f(hi)) < abs(f(lo)) else lo
        final = exact_shape(d_win)
    slopes = _extract_shape_slopes(cache, dom, final.d) if predictor_tol is not None else None
    res = _finalize_plastic_shape(dom, final, opening_m3, dt_myr, saturated, slopes)
    return res if return_predictor else res[:6]


class _VolumeShortfall:
    """Is the profile at extent d short of a volume? V(d) is nondecreasing, so an extent at
    or below one known to be short is short, and one at or above one known to hold the
    volume holds it; only extents between the two build a profile. The empty extent `d_min`
    is short of any positive volume."""

    def __init__(self, shape, volume_m3: float, d_min: float):
        self._shape = shape
        self._volume_m3 = volume_m3
        self._short_up_to = d_min
        self._holds_from = np.inf

    def __call__(self, d: float) -> bool:
        if d <= self._short_up_to:
            return True
        if d >= self._holds_from:
            return False
        short = self._shape(d).volume < self._volume_m3
        if short:
            self._short_up_to = d
        else:
            self._holds_from = d
        return short


def _bisection_cell(target: float, d_min: float, d_max: float, tolerance: float) -> tuple[float, float]:
    """The final (lo, hi] of `_volume_extent`'s bisection if its answer lay at `target`:
    the same midpoints in the same arithmetic, so `hi` is a value that bisection can return."""
    lo, hi = d_min, d_max
    while hi - lo > tolerance:
        mid = 0.5 * (lo + hi)
        if mid < target:
            lo = mid
        else:
            hi = mid
    return lo, hi


def _probe_near(short: _VolumeShortfall, hint: float, d_min: float, d_max: float, tolerance: float) -> None:
    """Teach `short` where the answer is by testing the bisection's own cell around `hint`,
    then cells twice as far each time on the side the answer turns out to lie. A good hint
    costs two profiles, the cell's two ends; a bad one costs a few more and still brackets."""
    lo, hi = _bisection_cell(min(max(hint, d_min), d_max), d_min, d_max, tolerance)
    reach = max(hi - lo, tolerance)
    if short(hi):
        probe = hi
        while probe < d_max and short(probe):
            probe = _bisection_cell(min(probe + reach, d_max), d_min, d_max, tolerance)[1]
            reach *= 2.0
        return
    probe = lo
    while probe > d_min and not short(probe):
        target = probe - reach
        reach *= 2.0
        if target <= d_min:
            return
        probe = _bisection_cell(target, d_min, d_max, tolerance)[1]


def _volume_extent(
    shape, volume_m3: float, d_min: float, d_max: float, tolerance: float, hint: float | None = None
) -> float:
    """The smallest extent d whose profile holds `volume_m3` (or d_max if none does), to
    within `tolerance`.

    `hint` is where the answer is expected, the body's margin after the previous march
    substep (#147). It changes which profiles are built, not the answer: the bisection
    below runs unchanged, and the probes around the hint let most of its tests be answered
    from V's order instead of a new profile (about 2 profiles in place of 13 on a mature
    world)."""
    if volume_m3 <= 0.0:
        return d_min
    short = _VolumeShortfall(shape, volume_m3, d_min)
    if hint is not None and np.isfinite(hint):
        _probe_near(short, hint, d_min, d_max, tolerance)
    if short(d_max):
        return d_max
    lo, hi = d_min, d_max
    while hi - lo > tolerance:
        mid = 0.5 * (lo + hi)
        if short(mid):
            lo = mid
        else:
            hi = mid
    return hi


def margin_hints(n: int, bodies: list[BodyBalance]) -> np.ndarray:
    """Per node, the margin extent (`BodyBalance.margin_m`) of the plastic body that held it
    in a solve, NaN elsewhere: the next march substep's `margin_hint_m` (#147)."""
    hints = np.full(n, np.nan)
    for body in bodies:
        if len(body.domain_nodes) >= ICE_BODY_MIN_NODES:
            hints[body.nodes] = body.margin_m
    return hints


def _body_margin_hint(margin_hint_m: np.ndarray | None, body_nodes: np.ndarray) -> float | None:
    """The body's hint from its nodes' (None without one). A body made of several earlier
    ones takes their median."""
    if margin_hint_m is None:
        return None
    known = margin_hint_m[body_nodes]
    known = known[np.isfinite(known)]
    return float(np.median(known)) if len(known) else None


def _solve_uniform_body(nodes, opening_m3, area, climate: SurfaceClimate, dt_myr):
    """A body too small for a plastic profile: one thickness over all its nodes, with the
    same backward-Euler volume update. Returns (thickness, accumulation, surface melt, basal
    melt, saturation excess), volumes in m^3."""
    total_area = float(area.sum())

    def budget(h: float):
        acc, sm, bm = climate.rates(np.full(len(nodes), h))
        return dt_myr * float(_stable_dot(area, acc)), dt_myr * float(_stable_dot(area, sm)), dt_myr * float(_stable_dot(area, bm))

    def g(h: float) -> float:
        acc, sm, bm = budget(h)
        return h * total_area - opening_m3 - (acc - sm - bm)

    g0 = g(0.0)
    if g0 >= 0.0:
        acc, sm, bm = budget(0.0)
        # Everything melts: the melt is whatever existed plus what fell.
        return 0.0, acc, opening_m3 + acc, 0.0, 0.0
    h_max = hydrology.GLACIER_MAX_DEPTH_M
    if g(h_max) < 0.0:
        acc, sm, bm = budget(h_max)
        excess = opening_m3 + acc - sm - bm - h_max * total_area
        return h_max, acc, sm, bm, excess
    lo, hi = _bracketed_root(g, 0.0, h_max, g0, g(h_max), 1e-3)
    acc, sm, bm = budget(hi)
    target = opening_m3 + acc - sm - bm
    if target < 0.0:
        acc, sm, bm = budget(lo)
        target = max(opening_m3 + acc - sm - bm, 0.0)
    return target / total_area, acc, sm, bm, 0.0


def _inside_distance_local(graph: csr_matrix, positive: np.ndarray) -> np.ndarray:
    """Distance from not-S to each S node, searched on S plus its outer boundary only
    (#822). Exact: a shortest path into S can be cut at its last node outside S, which is
    a boundary node, and the cut path is no longer. Nodes outside that set get inf (the
    caller zeroes everything outside S)."""
    boundary = ~positive & (graph @ positive.astype(float) > 0.0)
    if not boundary.any():
        return np.full(graph.shape[0], np.inf)
    return dijkstra(_restrict(graph, positive | boundary), indices=np.flatnonzero(boundary), min_only=True)


def _outside_distance(eligible_graph, s_idx: np.ndarray, members: np.ndarray | None, limit_m: float | None):
    """Distance over the eligible graph from S, and each node's nearest S node. With a
    limit (#822), the search stops at `limit_m`; if that leaves any body member
    unreached or past half the limit (so the margin could want ground past the cut),
    it reruns unlimited."""
    if limit_m is not None:
        d_out, _, sources = dijkstra(
            eligible_graph, indices=s_idx, min_only=True, return_predecessors=True, limit=limit_m
        )
        reach = d_out[members] if members is not None else d_out
        if reach.size == 0 or float(np.max(reach)) <= 0.5 * limit_m:
            return d_out, sources
    d_out, _, sources = dijkstra(eligible_graph, indices=s_idx, min_only=True, return_predecessors=True)
    return d_out, sources


def _signed_distance(
    graph, eligible_graph, positive: np.ndarray, *, cost: MarchCost | None = None, members: np.ndarray | None = None,
):
    """phi = (distance to S - distance to not-S) / 2 over graph edges: negative inside the
    positive-balance set S, positive outside, zero half-way across each boundary edge. The
    outside distance runs over the eligible graph only. Also returns, per node, the S node
    nearest to it there (-1 if unreachable). `cost` selects the #822 search
    restrictions (see MarchCost); None is the full-graph search."""
    s_idx = np.flatnonzero(positive)
    limit = cost.dijkstra_limit_m if cost is not None else None
    d_out, sources = _outside_distance(eligible_graph, s_idx, members, limit)
    # Always the local search (#147): it is the full one exactly, and the full one starts
    # from every node outside S, most of the planet, on each march substep.
    d_in = np.where(positive, _inside_distance_local(graph, positive), 0.0)
    d_out = np.where(positive, 0.0, d_out)
    return 0.5 * (d_out - d_in), sources


@trace.traced("Marching glaciers", trace.HYDRO, user=True)
def step_ice(
    points: np.ndarray,
    neighbor_idx: np.ndarray,
    area_m2: np.ndarray,
    elevation: np.ndarray,
    prior_deflection_m: np.ndarray,
    sea_level_m: float,
    prev_depth: np.ndarray,
    climate: SurfaceClimate,
    mobile_cover_m: np.ndarray,
    is_ocean: np.ndarray,
    years: float,
    warn: bool = True,
    *,
    graph: csr_matrix | None = None,
    graph_step_m: float | None = None,
    margin_hint_m: np.ndarray | None = None,
    cost: MarchCost | None = None,
    rust_graph=None,
    planet_radius_m: float = PLANET_RADIUS_KM * 1000.0,
    gravity_m_s2: float = GRAVITY_M_S2,
    predictor_state: dict | None = None,
) -> tuple[np.ndarray, np.ndarray, IceStep]:
    """One glacier step over the whole node cloud. See the module docstring for the method.

    Returns (new glacier_depth, meltwater, diagnostics). glacier_depth is the mean ice depth
    over each cell, so depth * area is its volume. Meltwater -- surface and basal melt, snow
    that melts on bare ground, and overflow -- is in metres of ice over the cell, for
    hydrology's water_source; calved ice is not in it.

    Bed convention (issue #353 section 4): the thickness solve and the flotation test both
    use the unloaded bed, elevation minus last step's `ice_load_deflection_m` -- the bed
    `lithosphere.grounded_ice_load_kg_m2` loads -- and stored ice is grounded exactly when
    that function gives it a load. The mass-balance surface is the current (already
    depressed) elevation plus the ice, a one-step lag on the deflection.

    Floating glacier ice calves. D6's seasonal and perennial sea ice are derived from
    climate for display, outside the glacier solve.

    `cost` selects the march's #822 distance-search restrictions (MarchCost); None, as
    every non-march caller passes, is the full search. `graph_step_m` is the median edge
    length of a prebuilt `graph` (`median_edge_m`), which the march finds once (#147).
    `margin_hint_m` is `margin_hints` of the previous march substep's bodies: it speeds
    the search for each body's opening extent and never changes what is found (#147)."""
    if (
        _glacier_rust.RUST_AVAILABLE
        and not _shape_is_custom()
        and (
            climate.resolved_snow_contrast == climate.ice_contrast
            or _glacier_rust.has_kernel("SUPPORTS_SPLIT_ICE_CONTRAST")
        )
    ):
        if rust_graph is None:
            graph_for_rust = (
                symmetric_graph(points, neighbor_idx, planet_radius_m) if graph is None else graph
            )
            step_for_rust = median_edge_m(graph_for_rust) if graph_step_m is None else graph_step_m
            rust_graph = _glacier_rust.build_march_graph(graph_for_rust, step_for_rust)
        depth, melt_m, ice = _glacier_rust.step_ice(
            rust_graph,
            area_m2,
            elevation,
            prior_deflection_m,
            sea_level_m,
            prev_depth,
            climate,
            mobile_cover_m,
            is_ocean,
            years,
            margin_hint_m,
            None if cost is None else cost.dijkstra_limit_m,
            body_cls=BodyBalance,
            ledger_cls=IceLedger,
            frozen_cls=FrozenPrecipitation,
            ice_step_cls=IceStep,
            gravity_m_s2=gravity_m_s2,
            root_tolerance_m=None if cost is None else cost.root_tolerance_m,
            trial_flotation_passes=None if cost is None else cost.trial_flotation_passes,
            plastic_predictor_tol=None if cost is None else cost.plastic_predictor_tol,
            monotone_flotation=False if cost is None else cost.monotone_flotation,
            predictor_state=predictor_state,
        )
        if warn:
            warn_if_capped(ice.ledger)
        return depth, melt_m, ice
    n = len(points)
    area = np.asarray(area_m2, dtype=float)
    dt_myr = years / 1_000_000.0
    bed = elevation - prior_deflection_m
    opening_depth = np.clip(prev_depth, 0.0, None)
    ledger = IceLedger(opening_m3=float(_stable_dot(opening_depth, area)))
    h0 = opening_depth
    out = _Output(n)

    # A glacier may occupy ocean shallow enough for its ice to ground. Opening floating
    # ice, including any left in an older save, calves through the existing ledger (#1014).
    eligible = flotation_thickness_m(bed, sea_level_m, is_ocean) <= hydrology.GLACIER_MAX_DEPTH_M
    stray = (h0 > 0.0) & (~eligible | ~is_grounded(h0, bed, sea_level_m, is_ocean))
    out.calved[stray] = h0[stray] * area[stray]
    h0 = np.where(stray, 0.0, h0)

    bare_acc = climate.rates(np.zeros(n))[0]
    ref_acc, ref_sm, ref_bm = climate.rates(h0)
    reference_balance = ref_acc - ref_sm - ref_bm
    positive = eligible & (reference_balance > 0.0) & (~is_ocean | (h0 > 0.0))
    members = eligible & ((h0 > 0.0) | positive)

    bodies: list[BodyBalance] = []
    in_domain = np.zeros(n, dtype=bool)
    if np.any(members):
        # The march calls this thousands of times on a fixed node cloud; it passes its
        # own prebuilt graph (same function of the same inputs, so bit-identical).
        graph = (
            symmetric_graph(points, neighbor_idx, planet_radius_m) if graph is None else graph
        )
        _, comp = connected_components(_restrict(graph, members), directed=False)
        comp = np.where(members, comp, -1)
        body_ids = np.unique(comp[members])
        # A body with no positive-balance node (a dying one) shrinks toward its
        # least-negative node instead. One that is positive everywhere and borders nothing
        # else (it fills its whole patch of the graph) has no margin to measure from, so its
        # least-positive node, lowest first, stands in for one.
        seeds = positive.copy()
        touches_outside = graph @ (~positive).astype(float) > 0.0
        for b in body_ids:
            idx = np.flatnonzero(comp == b)
            if not np.any(positive[idx]):
                seeds[idx[np.argmax(reference_balance[idx])]] = True
            elif np.all(positive[idx]) and not np.any(touches_outside[idx]):
                seeds[idx[np.lexsort((bed[idx], reference_balance[idx]))[0]]] = False
        phi, sources = _signed_distance(graph, _restrict(graph, eligible), seeds, cost=cost, members=members)
        # Each eligible node belongs to the body whose positive-balance area is nearest; a
        # body's own nodes always belong to it.
        label = np.where(eligible & (sources >= 0), comp[np.clip(sources, 0, None)], -1)
        label[members] = comp[members]
        # Yield stress from last step's thermal state at the opening thickness (a one-step
        # lag: the new thickness isn't known until the profile it shapes is solved), with
        # last step's frictional heat (RFC 0015 D1, #789).
        is_warm0 = warm_based(
            h0, air_temperature_at_elevation(climate.temperature_c, 0.0, h0), climate.frictional_heat_w_m2,
        )
        c = yield_stress_pa(mobile_cover_m, is_warm0) / (RHO_ICE * gravity_m_s2)
        step_m = median_edge_m(graph) if graph_step_m is None else graph_step_m

        root_tol = ICE_ROOT_TOLERANCE_M if cost is None or cost.root_tolerance_m is None else cost.root_tolerance_m
        trial_passes = ICE_FLOTATION_PASSES if cost is None or cost.trial_flotation_passes is None else cost.trial_flotation_passes
        pred_tol = None if cost is None else cost.plastic_predictor_tol
        mono_float = False if cost is None else cost.monotone_flotation
        prev_pred_state = None if predictor_state is None else predictor_state.get("py_prev")
        next_pred_records: list[tuple] = []
        order = np.argsort(label, kind="stable")
        sorted_labels = label[order]
        starts = np.searchsorted(sorted_labels, body_ids, side="left")
        ends = np.searchsorted(sorted_labels, body_ids, side="right")
        for b, start, end in zip(body_ids, starts, ends):
            dom_nodes = order[start:end]
            trace.check_cancelled()
            body_nodes = np.flatnonzero(comp == b)
            in_domain[dom_nodes] = True
            opening = float(_stable_dot(h0[body_nodes], area[body_nodes]))
            if len(dom_nodes) < ICE_BODY_MIN_NODES:
                body = _uniform_body(out, body_nodes, opening, area, bed, climate, is_ocean, dt_myr)
                rest = np.setdiff1d(dom_nodes, body_nodes)
                ledger.snow_melted_m3 += _melt_bare_snow(out, rest[~is_ocean[rest]], bare_acc, area, dt_myr)
            else:
                dom = _build_domain(graph, dom_nodes, phi, bed, c, area, sea_level_m, is_ocean, climate)
                hint = _body_margin_hint(margin_hint_m, body_nodes)
                pred = _match_body_predictor(body_nodes, prev_pred_state) if pred_tol is not None else None
                body, next_pred = _plastic_body(
                    out, dom, body_nodes, opening, area, dt_myr, sea_level_m, step_m, ledger, hint,
                    root_tolerance_m=root_tol, trial_flotation_passes=trial_passes,
                    predictor_tol=pred_tol, monotone_flotation=mono_float, predictor=pred,
                )
                if pred_tol is not None and next_pred is not None:
                    next_pred_records.append((body_nodes, next_pred, body.saturated))
            _guard_body(out, body, bed, area, sea_level_m, is_ocean)
            bodies.append(body)
        if predictor_state is not None:
            predictor_state["py_prev"] = _pack_predictor_state(n, next_pred_records) if pred_tol is not None else None

    elif predictor_state is not None:
        predictor_state["py_prev"] = None

    # Snow on frozen ground no body claims melts in place (it can't be positive balance there,
    # or the node would be a body member).
    loose = np.flatnonzero(~in_domain & ~is_ocean)
    ledger.snow_melted_m3 += _melt_bare_snow(out, loose, bare_acc, area, dt_myr)

    for body in bodies:
        ledger.accumulation_m3 += body.accumulation_m3
        ledger.surface_melt_m3 += body.surface_melt_m3
        ledger.basal_melt_m3 += body.basal_melt_m3
        ledger.overflow_m3 += body.overflow_m3
        ledger.capped_m3 += body.capped_m3
    ledger.calved_m3 = float(out.calved.sum())
    ledger.closing_m3 = float(_stable_dot(out.depth, area))
    # Body nodes at the depth guard, whether shed there or flattened by the profile's cap.
    at_cap = (out.depth > 0.0) & (out.thickness >= hydrology.GLACIER_MAX_DEPTH_M * (1.0 - 1e-9))
    ledger.capped_nodes += int(np.count_nonzero(at_cap))
    # The march drives up to thousands of substeps per step and reports the cap once on
    # its summed ledger instead (#806 review); direct calls keep the per-call warning.
    if warn:
        warn_if_capped(ledger)

    thickness = out.thickness
    is_warm = warm_based(
        thickness, air_temperature_at_elevation(climate.temperature_c, 0.0, thickness), climate.frictional_heat_w_m2,
    )
    flux, _, sliding = _diagnose_flow(
        points, neighbor_idx, area, out.surface, out.depth, opening_depth, thickness, out.covered, climate, is_warm, years,
        graph=graph,
    )
    safe_area = np.where(area > 0.0, area, 1.0)
    ice_release_depth_m = out.ice_release_m3 / safe_area
    bare_snowmelt_depth_m = out.bare_snowmelt_m3 / safe_area
    melt_m = ice_release_depth_m + bare_snowmelt_depth_m
    frozen_precipitation = _frozen_precipitation(climate, area, years, out.retained_snow, is_ocean)
    return out.depth, melt_m, IceStep(
        thickness=thickness,
        covered=out.covered,
        warm_based=is_warm,
        balance_flux_m3_per_yr=flux,
        sliding_speed_m_per_yr=sliding,
        calved_m3=out.calved,
        ledger=ledger,
        bodies=bodies,
        frozen_precipitation=frozen_precipitation,
        ice_release_depth_m=ice_release_depth_m,
        bare_snowmelt_depth_m=bare_snowmelt_depth_m,
        surface_melt_depth_m=out.surface_melt_m3 / safe_area,
    )


def _frozen_precipitation(climate: SurfaceClimate, area, years: float, retained_snow, is_ocean) -> FrozenPrecipitation:
    """Split the step's physical frozen precipitation by the share of each cell's snow the ice
    kept (see `_Output.retained_snow`), so it follows the same fate as the scaled accumulation.
    Scalars, not per-node arrays: the account is whole-world and adds nothing else to a save.
    Frozen input is opening dry-share snow plus snowfall on bed-frozen lake area, so dry rain,
    frozen input and lake input sum to total precipitation. Without the opening partition,
    ground-phase snowfall stands in (#806 review)."""
    if climate.dry_snow_mm is not None:
        snow_mm = np.asarray(climate.dry_snow_mm, dtype=float)
    else:
        snow_mm = snow_fraction(
            np.asarray(climate.temperature_c, dtype=float),
            np.asarray(climate.seasonal_amplitude_c, dtype=float),
        ) * np.asarray(climate.precipitation_mm, dtype=float)
    if climate.bed_frozen_snow_mm is not None:
        snow_mm = snow_mm + climate.bed_frozen_snow_mm
    frozen_m3 = np.clip(snow_mm, 0.0, None) / 1000.0 * np.asarray(area, dtype=float) * years
    retained_m3 = frozen_m3 * retained_snow
    return FrozenPrecipitation(
        land_m3=float(frozen_m3[~is_ocean].sum()),
        ocean_retained_m3=float(retained_m3[is_ocean].sum()),
        retained_m3=float(retained_m3.sum()),
        bare_melted_m3=float((frozen_m3 - retained_m3)[~is_ocean].sum()),
    )


class _Output:
    """The per-node arrays `step_ice` fills body by body."""

    def __init__(self, n: int):
        self.depth = np.zeros(n)
        self.ice_release_m3 = np.zeros(n)
        self.surface_melt_m3 = np.zeros(n)
        self.bare_snowmelt_m3 = np.zeros(n)
        self.calved = np.zeros(n)
        self.thickness = np.zeros(n)
        self.covered = np.zeros(n)
        self.surface = np.full(n, np.nan)
        # Share of each cell's snowfall that joined the ice, not melted on bare ground or fallen
        # in open ocean.
        self.retained_snow = np.zeros(n)


def _uniform_body(out: _Output, nodes, opening, area, bed, climate, is_ocean, dt_myr) -> BodyBalance:
    h, acc, sm, bm, excess = _solve_uniform_body(nodes, opening, area[nodes], climate.subset(nodes), dt_myr)
    out.thickness[nodes] = h
    out.covered[nodes] = 1.0 if h > 0.0 else 0.0
    out.depth[nodes] = h
    out.retained_snow[nodes] = 1.0
    out.surface[nodes] = bed[nodes] + h if h > 0.0 else np.nan
    out.ice_release_m3[nodes] += (sm + bm) * area[nodes] / area[nodes].sum()
    out.surface_melt_m3[nodes] += sm * area[nodes] / area[nodes].sum()
    body = BodyBalance(nodes, opening, acc, sm, bm, 0.0, 0.0, 0.0, saturated=excess > 0.0, domain_nodes=nodes)
    _shed_excess(out, body, excess, nodes, bool(np.any(is_ocean[nodes])), area)
    return body


def _pack_predictor_state(n: int, records: list[tuple]) -> tuple:
    """Pack per-body predictor tuples into the compact array format shared with Rust (#1263)."""
    ids = np.full(n, -1, dtype=np.int32)
    counts = np.empty(len(records), dtype=np.int64)
    d_arr = np.empty(len(records), dtype=np.float64)
    v_arr = np.empty(len(records), dtype=np.float64)
    b_arr = np.empty(len(records), dtype=np.float64)
    dv_arr = np.empty(len(records), dtype=np.float64)
    db_arr = np.empty(len(records), dtype=np.float64)
    sat_arr = np.empty(len(records), dtype=np.bool_)
    for pid, (nodes, pred, sat) in enumerate(records):
        ids[nodes] = pid
        counts[pid] = len(nodes)
        d_arr[pid], v_arr[pid], b_arr[pid], dv_arr[pid], db_arr[pid] = pred
        sat_arr[pid] = sat
    return ids, counts, d_arr, v_arr, b_arr, dv_arr, db_arr, sat_arr


def _plastic_body(
    out: _Output, dom: _Domain, body_nodes, opening, area, dt_myr, sea_level_m, step_m, ledger, extent_hint=None,
    *,
    root_tolerance_m: float = ICE_ROOT_TOLERANCE_M,
    trial_flotation_passes: int = ICE_FLOTATION_PASSES,
    predictor_tol: float | None = None,
    monotone_flotation: bool = False,
    predictor: tuple[float, float, float, float, float] | None = None,
) -> tuple[BodyBalance, tuple[float, float, float, float, float] | None]:
    nodes = dom.nodes
    shape, acc, sm, bm, excess, saturated, next_pred = _solve_plastic_body(
        dom, opening, dt_myr, sea_level_m, step_m, extent_hint,
        root_tolerance_m=root_tolerance_m, trial_flotation_passes=trial_flotation_passes,
        predictor_tol=predictor_tol, monotone_flotation=monotone_flotation,
        predictor=predictor, return_predictor=True,
    )
    cov = np.minimum(shape.cover, 1.0)
    out.thickness[nodes] = shape.thickness
    out.covered[nodes] = cov
    out.depth[nodes] = shape.depth
    out.surface[nodes] = np.where(shape.active, dom.bed + shape.thickness, np.nan)
    _, r_sm, r_bm = shape.rates
    acc0, sm0, _ = dom.bare_rates
    feeds = (acc0 - sm0) > 0.0
    # The two melt processes have different spatial rates (#1019).
    where_surface = shape.cover * dom.area * r_sm + (1.0 - cov) * dom.area * np.where(feeds, sm0, 0.0)
    where_basal = shape.cover * dom.area * r_bm
    if where_surface.sum() > 0.0:
        surface_melt = sm * where_surface / where_surface.sum()
        out.ice_release_m3[nodes] += surface_melt
        out.surface_melt_m3[nodes] += surface_melt
    elif sm > 0.0:
        surface_melt = sm * area[body_nodes] / area[body_nodes].sum()
        out.ice_release_m3[body_nodes] += surface_melt
        out.surface_melt_m3[body_nodes] += surface_melt
    if where_basal.sum() > 0.0:
        out.ice_release_m3[nodes] += bm * where_basal / where_basal.sum()
    elif bm > 0.0:
        out.ice_release_m3[body_nodes] += bm * area[body_nodes] / area[body_nodes].sum()
    # Snow on bare ground that can't feed the body melts where it fell.
    bare_snow = (1.0 - cov) * dom.area * np.where(feeds | dom.ocean, 0.0, acc0) * dt_myr
    out.bare_snowmelt_m3[nodes] += bare_snow
    out.retained_snow[nodes] = np.where(feeds, 1.0, cov)
    ledger.snow_melted_m3 += float(bare_snow.sum())
    body = BodyBalance(body_nodes, opening, acc, sm, bm, 0.0, 0.0, 0.0, margin_m=shape.d, saturated=saturated, domain_nodes=nodes)
    frontier = shape.active & (cov < 1.0)
    margin = nodes[frontier] if np.any(frontier) else nodes[shape.active] if np.any(shape.active) else body_nodes
    marine = bool(np.any(shape.active & (dom.water_depth > 0.0))) or _touches_ocean(dom, shape.active)
    _shed_excess(out, body, excess, margin, marine, area)
    return body, next_pred


def _shed_excess(out: _Output, body: BodyBalance, excess: float, margin, marine: bool, area) -> None:
    """Volume a saturated body can't hold calves from a marine margin, or else leaves the
    margin as meltwater (as GLACIER_MAX_DEPTH_M's overflow always has)."""
    if excess <= 0.0:
        return
    share = area[margin] / area[margin].sum()
    if marine:
        out.calved[margin] += excess * share
        body.calved_m3 += excess
    else:
        out.ice_release_m3[margin] += excess * share
        body.overflow_m3 += excess


def _guard_body(out: _Output, body: BodyBalance, bed, area, sea_level_m, is_ocean) -> None:
    """Per-node guards on a solved body, booked in its own budget: ice over
    GLACIER_MAX_DEPTH_M is shed as meltwater (`capped_m3`), and any marine cell the final (scaled) ice
    no longer grounds calves -- so stored ice is grounded exactly where
    `grounded_ice_load_kg_m2` loads it. Then the closing volume."""
    nodes = body.domain_nodes
    over = np.clip(out.depth[nodes] - hydrology.GLACIER_MAX_DEPTH_M, 0.0, None)
    if np.any(over > 0.0):
        kept = out.depth[nodes] - over
        out.thickness[nodes] *= np.divide(kept, out.depth[nodes], out=np.ones_like(kept), where=out.depth[nodes] > 0.0)
        out.depth[nodes] = kept
        out.ice_release_m3[nodes] += over * area[nodes]
        body.capped_m3 += float(_stable_dot(over, area[nodes]))
    afloat = (out.depth[nodes] > 0.0) & ~is_grounded(out.depth[nodes], bed[nodes], sea_level_m, is_ocean[nodes])
    if np.any(afloat):
        idx = nodes[afloat]
        out.calved[idx] += out.depth[idx] * area[idx]
        body.calved_m3 += float(_stable_dot(out.depth[idx], area[idx]))
        out.depth[idx] = 0.0
        out.thickness[idx] = 0.0
        out.covered[idx] = 0.0
        out.surface[idx] = np.nan
    body.closing_m3 = float(_stable_dot(out.depth[nodes], area[nodes]))


def _melt_bare_snow(out: _Output, idx: np.ndarray, bare_acc: np.ndarray, area: np.ndarray, dt_myr: float) -> float:
    """Snowfall on ice-free cells `idx` over the step melts where it fell. Returns m^3."""
    water = bare_acc[idx] * area[idx] * dt_myr
    out.bare_snowmelt_m3[idx] += water
    return float(water.sum())


def _touches_ocean(dom: _Domain, active: np.ndarray) -> bool:
    """Whether any active node of the domain borders the ocean (a marine margin)."""
    for i in np.flatnonzero(active):
        if np.any(dom.nbr_ocean[dom.indptr[i] : dom.indptr[i + 1]]):
            return True
    return False


def _diagnose_flow(points, neighbor_idx, area, surface, depth, prev_depth, thickness, covered, climate, is_warm, years, *, graph=None):
    """Balance flux, depth-averaged velocity and basal sliding speed (issue #353 section 6).

    The source per node is (b - d(depth)/dt) * area in m^3/yr: what the ice gains there and
    doesn't keep. It is routed down the plastic surface; the velocity is flux over the cell
    width (sqrt(area)) and thickness. Diagnostic only: volume moves through the body solve, so
    clipping flux at zero conserves nothing and loses nothing."""
    n = len(surface)
    flux = np.zeros(n)
    velocity = np.zeros(n)
    sliding = np.zeros(n)
    is_ice = np.isfinite(surface) & (thickness > 0.0)
    if not np.any(is_ice) or years <= 0.0:
        return flux, velocity, sliding
    acc, sm, bm = climate.rates(thickness)
    balance_m_per_yr = covered * (acc - sm - bm) / 1.0e6
    source = np.where(is_ice, (balance_m_per_yr - (depth - prev_depth) / years) * area, 0.0)
    graph = symmetric_graph(points, neighbor_idx) if graph is None else graph
    ice_idx = np.flatnonzero(is_ice)
    order = ice_idx[np.argsort(-surface[ice_idx], kind="stable")]
    flux = _balance_flux(
        order.astype(np.int64), graph.indptr.astype(np.int64), graph.indices.astype(np.int64), graph.data.astype(float),
        np.where(is_ice, surface, -np.inf), is_ice, source,
    )
    width = np.sqrt(np.clip(area, 1.0, None))
    velocity = np.where(is_ice, flux / (width * np.maximum(thickness, ICE_VELOCITY_MIN_THICKNESS_M)), 0.0)
    sliding = np.where(is_ice & is_warm, ICE_SLIDING_FRACTION * velocity, 0.0)
    return flux, velocity, sliding
