"""Glacier ice: volume conserved per ice body, shaped by a plastic ice-sheet approximation
(issue #353). The native solver lives in `backend/rust/src/ice_step.rs` and `plastic.rs`.

Explicit shallow-ice flow is far too stiff for 100 kyr-Myr steps, so ice does not *flow* here
in the time-stepping sense. Each step instead:

1. **Groups ice into bodies**: connected components, over the symmetrised hydrology graph, of
   eligible nodes that hold ice or have positive surface balance at the reference surface
   (bed + last step's ice). Connected-ocean nodes deeper than the shelf grounding cap
   (`GLACIER_MAX_GROUNDING_WATER_DEPTH_M = 500 m` in `backend/rust/src/climate.rs`, measured
   from sea level to unloaded bed) are ineligible and calve any opening ice (#1451).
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

import logging
from collections import deque
from dataclasses import dataclass, field

import numpy as np
from scipy.sparse import coo_matrix, csr_matrix

from .. import geometry, trace
from ..elevation_lines import PLANET_RADIUS_KM
from ..lithosphere import GRAVITY_M_S2, RHO_ICE, RHO_WATER, floating_water_depth_m
from . import _glacier_rust, hydrology
from .climate import air_temperature_at_elevation

_logger = logging.getLogger(__name__)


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
       It leaves the current adaptive interval unchanged. `cap_fill` and the
       `cap-hold`/`cap-endpoint` names remain for configuration compatibility.
       The user's stop mode and glacier_max_substeps separately control holds.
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

    Two extra settle tests run beside D2's pair test. They report equilibrium and
    guide substep adaptation. Resolve and Max can hold only when the bed cut permits
    it or the user cap is reached, and held losses can balance accumulation (#852).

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

_FLOTATION_RATIO = RHO_WATER / RHO_ICE

# End-of-step march log (RFC 0015, #789): one entry per marched step, with substeps,
# marched/held years, whether an equilibrium diagnostic fired, the volume path, and any
# tipping-point growth. `settled` records a diagnostic. Read `held_years` for actual holds.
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
        pdd = hydrology.degree_days_per_earth_year(
            hydrology.seasonal_positive_degrees(surface_c, self.seasonal_amplitude_c, 0.0)
        )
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


def median_edge_m(graph: csr_matrix) -> float:
    """The graph's typical edge length in metres: the step the margin root find resolves to."""
    return float(np.median(graph.data)) if graph.nnz else 1.0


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


def margin_hints(n: int, bodies: list[BodyBalance]) -> np.ndarray:
    """Per node, the margin extent (`BodyBalance.margin_m`) of the plastic body that held it
    in a solve, NaN elsewhere: the next march substep's `margin_hint_m` (#147)."""
    hints = np.full(n, np.nan)
    for body in bodies:
        if len(body.domain_nodes) >= ICE_BODY_MIN_NODES:
            hints[body.nodes] = body.margin_m
    return hints


# Same connected-water eligibility as rust/src/climate.rs (#1451).
MAX_GROUNDING_WATER_DEPTH_M = 500.0


def imported_profile(area, bed, level, depth, ocean):
    """Route an explicit inventory at t=0 without redistributing it (#1485)."""
    valid = is_grounded(depth, bed, level, ocean) & (~ocean | (level - bed <= MAX_GROUNDING_WATER_DEPTH_M))
    held = np.where(valid, depth, 0.)
    calved = area * (depth - held)
    closing = np.minimum(held, hydrology.GLACIER_MAX_DEPTH_M)
    excess = held - closing
    ledger = IceLedger(opening_m3=float(area @ depth), closing_m3=float(area @ closing),
                       calved_m3=float(calved.sum()), capped_m3=float(area @ excess),
                       capped_nodes=int(np.count_nonzero(excess)))
    zero = np.zeros_like(closing)
    ice = IceStep(
        thickness=closing.copy(), covered=(closing > 0).astype(float), warm_based=np.zeros_like(valid),
        balance_flux_m3_per_yr=zero.copy(), sliding_speed_m_per_yr=zero.copy(), calved_m3=calved,
        ledger=ledger, frozen_precipitation=FrozenPrecipitation(0., 0., 0., 0.),
        ice_release_depth_m=excess.copy(), surface_melt_depth_m=zero.copy(), bare_snowmelt_depth_m=zero,
    )
    return closing, excess, ice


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
    preserve_inventory: bool = False,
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

    Floating glacier ice and opening ice on connected-ocean nodes deeper than 500 m (relative
    to sea level and unloaded bed) calve (#1451). This solver eligibility cap is distinct from
    physical grounding (`is_grounded` / `lithosphere.grounded_ice_load_kg_m2`), which still
    reports positive load for any legacy abyssal ice column that outweighs displaced water
    until its next accountable solve. D6's seasonal and perennial sea ice are derived from
    climate for display, outside the glacier solve.

    `cost` selects the march's #822 distance-search restrictions (MarchCost); None, as
    every non-march caller passes, is the full search. `graph_step_m` is the median edge
    length of a prebuilt `graph` (`median_edge_m`), which the march finds once (#147).
    `margin_hint_m` is `margin_hints` of the previous march substep's bodies: it speeds
    the search for each body's opening extent and never changes what is found (#147)."""
    if preserve_inventory:
        if years != 0:
            raise ValueError("Only the opening inventory can skip plastic redistribution")
        return imported_profile(area_m2, elevation - prior_deflection_m, sea_level_m, prev_depth, is_ocean)
    if rust_graph is None:
        if graph is None and graph_step_m is None:
            rust_graph = _glacier_rust.build_march_graph_from_points(
                np.asarray(points), np.asarray(neighbor_idx), planet_radius_m,
            )
        else:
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
