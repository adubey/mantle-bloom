"""Resource deposits (coal, oil & gas, mineral-rich ore) and soil formation -- all persistent
per-node surface fields (see surface_fields.py) that accumulate over sustained geologic conditions,
the same "rides along for free with plate rotation" pattern channel_depth/silt_depth/
glacier_depth already use.

**Coal** forms from peat accumulating in waterlogged, low-relief wetland/swamp terrain (see
biomes.classify_wetland) -- warm tropical swamp forest (Carboniferous Forest) accumulates peat
fastest, real Carboniferous/Permian coal being predominantly of exactly that tropical
lowland-swamp origin, but any sufficiently flat, low, wet land accumulates some (a cooler bog
or marsh, plain "Wetland"). Once formed, coal_deposit_m never decreases -- buried peat isn't
un-buried by a later climate shift, the same self-reinforcing, monotonic convention
silt_depth/channel_depth already establish.

**Oil and gas** form the same way, in shallow marine shelf water instead of on land --
organic-rich (mostly planktonic) sediment settling in a quiet, sunlit, nutrient-fed shelf sea,
real petroleum source rocks. Nutrient input is boosted near a river mouth using physical
discharge recorded at the ocean target node -- an ocean node a river empties into already tells
this module "land-derived nutrient runoff reaches the sea here," no separate river-mouth search
needed. Also monotonic, gated to shelf water via the same shelf-distance concept
bathymetry.py already established (`bathymetry.SHELF_RANGE_KM` converted to an angle at the
world's own radius, so the physical shelf stays 200 km wide on any planet).

**Minerals** come from volcanism -- grown directly inside volcanism.apply_volcanic_activity's
own eruption roll (see that module), not here. This module only *reads* mineral_deposit_m back,
for the soil mineral-content term below; it never writes it.

**Soil** forms from weathered rock (a fraction of erosion.py's own weathering term, already
computed this step, becomes fresh regolith in place) plus organic matter contributed by
"pioneering species and plant roots" (approximated as a warmth/moisture-driven productivity
term, since this codebase has no explicit vegetation field), is stripped by fast erosion
(rain/river erosion carries topsoil away), and gets an extra deposit wherever a slow, big river
drops its sediment load (erosion.py's own floodplain deposition term, reused directly rather
than re-derived -- soil "carried down river ... and deposited in flood plains" is literally the
same mechanism). That same slow-river/floodplain signal (erosion.py's own `is_river_depositing`)
also boosts `productivity` itself directly, at each depositing node and its immediate land
neighbors -- a riverbank's real vegetation grows denser than the surrounding
temperature/precipitation alone would produce, on the fertile silt periodic flooding leaves
behind (see RIPARIAN_* below). Mineral content relaxes toward a target driven by the node's own accumulated
mineral_deposit_m (weathered/hydrothermal rock feeding the soil above it) plus a small baseline
from ordinary rock weathering; organic content relaxes toward the same productivity term soil
depth's own organic contribution uses. Both land-only, [0, 1]-clamped, and -- unlike
coal/oil-gas/minerals -- can fall as well as rise (real soil erodes away, unlike buried ore).
The richest soil needs *both* high mineral and high organic content at once: the Soil Quality
map view (render_image.py) scores fertility as `sqrt(mineral * organic)`, which rewards having
both far more than either alone.

The step driver pairs erosion with its routing before volcanism and passes those
inputs here afterwards. Resource formation writes to the same plates in routing
order, using the current distance to land for the shelf boundary.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol


class GeologyHost(Protocol):
    """Minimum host surface needed for resource formation."""

    def distance_from_land_approx(self, points: np.ndarray) -> np.ndarray: ...

import numpy as np

from .. import planet, trace
from . import biomes
from .hydrology_routing import flow_accum_mm_yr_to_discharge_m3_s
from .bathymetry import SHELF_RANGE_KM
from ..noise import SphereNoise
from ..plates import (
    Plate,
    collect_all_coal_deposit,
    collect_all_mineral_deposit,
    collect_all_oil_gas_deposit,
    collect_all_soil_depth,
    collect_all_soil_mineral_content,
    collect_all_soil_organic_content,
)

if TYPE_CHECKING:
    from .erosion import ErosionResult
    from .hydrology import HydrologyFields

# Coal: Carboniferous Forest (warm tropical swamp) accumulates several times faster than plain
# Wetland (a cooler bog/marsh) -- real Carboniferous/Permian coal is predominantly of that
# tropical-swamp origin. Starting points, not derived from any dataset -- same "rough
# order-of-magnitude reasoning" spirit as this codebase's other from-scratch rates (e.g.
# erosion.py's own RAIN_EROSION_COEFFICIENT), tuned so a sustained multi-hundred-Myr wetland
# produces a visually meaningful deposit without saturating within a handful of steps.
COAL_BASE_RATE_M_PER_MYR = 0.05
COAL_CARBONIFEROUS_RATE_M_PER_MYR = 0.4
MAX_COAL_DEPOSIT_M = 50.0

# Oil & gas: a baseline shelf-sea productivity rate, boosted near a river mouth (real deltas --
# the Gulf of Mexico, Niger Delta -- are major petroleum provinces for exactly this reason).
# Preserve the previous saturation point (5 stacked mm/yr-equivalent units at default node
# density) as a physical discharge threshold for the river-mouth boost.
OIL_GAS_BASE_RATE_M_PER_MYR = 0.02
OIL_GAS_RIVER_BOOST_RATE_M_PER_MYR = 0.3
OIL_GAS_RIVER_REFERENCE_M3_S = float(flow_accum_mm_yr_to_discharge_m3_s(5.0))
MAX_OIL_GAS_DEPOSIT_M = 30.0

# Soil formation/loss. WEATHERING_TO_REGOLITH is the fraction of this step's weathering erosion
# (erosion.py's own term) that becomes fresh soil in place rather than bare-rock loss/dust;
# ORGANIC_RATE is organic matter's own peak contribution to soil depth, scaled by `productivity`
# below; STRIP_FRACTION is the fraction of rain+river erosion that also carries away existing
# topsoil (a real, distinct effect from weathering forming new soil); DEPOSITION_FRACTION reuses
# erosion.py's own floodplain-deposit amount directly, at its own (smaller) share, since not all
# deposited sediment is soil-grade.
SOIL_WEATHERING_TO_REGOLITH = 0.4
SOIL_ORGANIC_RATE_M_PER_MYR = 0.15
SOIL_STRIP_FRACTION = 0.5
SOIL_DEPOSITION_FRACTION = 0.3
MAX_SOIL_DEPTH_M = 15.0

# Riparian vegetation: a real floodplain is enriched by more than just the silt it settles at
# the exact channel node above -- a slow, big river spills over its banks (this codebase has
# no per-step stochastic weather to model a literal seasonal flood event, so this is instead
# the long-run *average* of that: real floodplains flood often enough that the enrichment
# reads as a steady, ongoing boost, the same "continuous rate standing in for an occasional
# real event" treatment DEPOSITION_FRACTION above already gives ordinary floodplain silting)
# and the fertile silt supports denser bank-side vegetation than the region's plain
# temperature/precipitation would otherwise produce. This codebase has no explicit vegetation
# field (see this module's own docstring), so the boost is expressed the same way every other
# "how green is this land" question already is here -- directly on `productivity`, which
# drives both soil_organic_content's own relaxation target and soil_gain's organic
# contribution below. Gated on `erosion_result.is_river_depositing` -- reusing erosion.py's
# own already-tuned "big enough + slow enough" floodplain-deposit test (DEPOSITION_
# SPEED_THRESHOLD/DEPOSITION_MIN_FLOW_M) rather than inventing a second definition of "a slow
# river" -- and spread to each depositing node's immediate land neighbors at
# RIPARIAN_NEIGHBOR_FRACTION strength, not just the exact channel node itself: a real flood
# spreads water, and the nutrients it carries, out across the whole bank.
RIPARIAN_PRODUCTIVITY_BOOST = 0.35
RIPARIAN_NEIGHBOR_FRACTION = 0.5

# Organic/mineral content relax toward a target (same exponential-toward-target style
# bathymetry.py's own shelf relaxation already uses) rather than integrate directly -- a
# saturating [0, 1] fraction, not an unbounded accumulating depth.
SOIL_ORGANIC_RELAX_RATE_PER_MYR = 0.3
SOIL_MINERAL_RELAX_RATE_PER_MYR = 0.2
# Ordinary rock weathering alone still releases some minerals even with no nearby volcanism;
# MINERAL_CONTENT_REFERENCE_M is the mineral_deposit_m scale (volcanism.py's own units) at
# which the volcanic-enrichment boost on top of that baseline saturates.
MINERAL_CONTENT_BASELINE = 0.2
MINERAL_CONTENT_REFERENCE_M = 5.0

# Generation-time "initial soil maturity" slider (see world.generate_world) -- a mature
# (maturity=1.0) world's average starting soil depth, and how much per-node noise texture (see
# SphereNoise) varies it, the same "texture, not a flat value" treatment plates.py's own initial
# elevation noise already uses.
INITIAL_SOIL_MAX_DEPTH_M = 8.0
INITIAL_SOIL_NOISE_AMPLITUDE = 0.3


@dataclass(frozen=True)
class ResourceFormationInputs:
    """Borrow one step's aligned arrays read-only until resource write-back (#1371).
    The plates themselves stay live. Each (N,) field and each row of neighbor_idx
    follows their concatenated node order.
    """

    erosion: ErosionResult
    plates_in_order: list[Plate]
    is_ocean: np.ndarray
    neighbor_idx: np.ndarray
    discharge_m3_s: np.ndarray

    @classmethod
    def from_step(
        cls, erosion: ErosionResult | None, hydro: HydrologyFields | None,
    ) -> ResourceFormationInputs | None:
        if erosion is None or hydro is None or not len(erosion.points):
            return None
        discharge = hydro.discharge_m3_s
        if discharge is None or len(discharge) != len(hydro.is_ocean):
            # Older routing records only have deposited water at the river mouth.
            discharge = flow_accum_mm_yr_to_discharge_m3_s(hydro.water_deposited)
        return cls(erosion, hydro.plates_in_order, hydro.is_ocean, hydro.neighbor_idx, discharge)


@trace.traced("Forming natural resources", trace.SURFACE, user=True)
def apply_resource_formation(world: GeologyHost, years: float, inputs: ResourceFormationInputs | None) -> None:
    """Update soil, coal and oil/gas on the supplied plates. Skip steps without routing."""
    if inputs is None:
        return
    erosion_result = inputs.erosion
    plates_in_order = inputs.plates_in_order
    n = len(erosion_result.points)

    prior_soil_depth = collect_all_soil_depth(plates_in_order)
    prior_soil_mineral_content = collect_all_soil_mineral_content(plates_in_order)
    prior_soil_organic_content = collect_all_soil_organic_content(plates_in_order)
    prior_coal_deposit_m = collect_all_coal_deposit(plates_in_order)
    prior_oil_gas_deposit_m = collect_all_oil_gas_deposit(plates_in_order)
    prior_mineral_deposit_m = collect_all_mineral_deposit(plates_in_order)

    is_ocean = inputs.is_ocean
    is_land = ~is_ocean
    dt_myr = years / 1_000_000.0

    is_wetland, is_carboniferous = biomes.classify_wetland(
        erosion_result.temperature_c, erosion_result.precipitation_mm, erosion_result.elevation, erosion_result.slope, is_ocean
    )

    # --- Coal (land, monotonic) ---
    coal_rate = np.where(is_carboniferous, COAL_CARBONIFEROUS_RATE_M_PER_MYR, np.where(is_wetland, COAL_BASE_RATE_M_PER_MYR, 0.0))
    new_coal_deposit_m = np.clip(prior_coal_deposit_m + coal_rate * dt_myr, 0.0, MAX_COAL_DEPOSIT_M)

    # --- Oil & gas (ocean, monotonic), gated to shelf water and boosted near a river mouth ---
    dist_to_land = world.distance_from_land_approx(erosion_result.points)
    shelf_range_rad = SHELF_RANGE_KM / planet.radius_km(world)
    is_shelf = is_ocean & (dist_to_land <= shelf_range_rad)
    river_boost = np.clip(inputs.discharge_m3_s / OIL_GAS_RIVER_REFERENCE_M3_S, 0.0, 1.0)
    oil_gas_rate = np.where(is_shelf, OIL_GAS_BASE_RATE_M_PER_MYR + OIL_GAS_RIVER_BOOST_RATE_M_PER_MYR * river_boost, 0.0)
    new_oil_gas_deposit_m = np.clip(prior_oil_gas_deposit_m + oil_gas_rate * dt_myr, 0.0, MAX_OIL_GAS_DEPOSIT_M)

    # --- Soil ---
    # Warmer + wetter land supports more biomass -- 0 at/below freezing or bone dry, saturating
    # at HUMID_MM precipitation and TROPICAL_TEMP_C warmth. Also drives organic_content's own
    # relaxation target below, so the two stay consistent with each other.
    productivity = np.clip(erosion_result.precipitation_mm / biomes.HUMID_MM, 0.0, 1.0) * np.clip(
        erosion_result.temperature_c / biomes.TROPICAL_TEMP_C, 0.0, 1.0
    )
    # --- Riparian vegetation boost (see RIPARIAN_* above) ---
    is_depositing = erosion_result.is_river_depositing
    neighbor_idx = inputs.neighbor_idx
    on_bank = np.any(is_depositing[neighbor_idx], axis=1) if neighbor_idx.shape[1] > 0 else np.zeros(n, dtype=bool)
    riparian_strength = np.where(is_depositing, 1.0, np.where(on_bank, RIPARIAN_NEIGHBOR_FRACTION, 0.0))
    productivity = np.clip(productivity + RIPARIAN_PRODUCTIVITY_BOOST * np.where(is_land, riparian_strength, 0.0), 0.0, 1.0)
    # Apply the annual-mean PAR × CO2 productivity modifier strictly AFTER the existing clip
    # so unsaturated and saturated nodes both respond (#1286 plan v2 §2.4).
    prod_mod = planet.vegetation_productivity_factor(world).multiplier
    if prod_mod != 1.0:
        productivity = np.clip(productivity * prod_mod, 0.0, 1.0)
    soil_gain = SOIL_WEATHERING_TO_REGOLITH * erosion_result.weathering + SOIL_ORGANIC_RATE_M_PER_MYR * productivity * dt_myr
    deposition_gain = SOIL_DEPOSITION_FRACTION * erosion_result.sediment_deposited
    soil_loss = SOIL_STRIP_FRACTION * (erosion_result.rain + erosion_result.river)
    new_soil_depth = np.clip(prior_soil_depth + soil_gain + deposition_gain - soil_loss, 0.0, MAX_SOIL_DEPTH_M)
    new_soil_depth = np.where(is_ocean, 0.0, new_soil_depth)

    organic_relax = 1.0 - np.exp(-SOIL_ORGANIC_RELAX_RATE_PER_MYR * dt_myr)
    new_soil_organic_content = prior_soil_organic_content + (productivity - prior_soil_organic_content) * organic_relax

    mineral_target = np.clip(MINERAL_CONTENT_BASELINE + (1.0 - MINERAL_CONTENT_BASELINE) * (prior_mineral_deposit_m / MINERAL_CONTENT_REFERENCE_M), 0.0, 1.0)
    mineral_relax = 1.0 - np.exp(-SOIL_MINERAL_RELAX_RATE_PER_MYR * dt_myr)
    new_soil_mineral_content = prior_soil_mineral_content + (mineral_target - prior_soil_mineral_content) * mineral_relax

    has_soil = new_soil_depth > 0.0
    new_soil_organic_content = np.clip(np.where(is_land & has_soil, new_soil_organic_content, 0.0), 0.0, 1.0)
    new_soil_mineral_content = np.clip(np.where(is_land & has_soil, new_soil_mineral_content, 0.0), 0.0, 1.0)

    offset = 0
    for plate in plates_in_order:
        n = plate.node_count()
        plate.set_fields_on_plate(
            soil_depth=new_soil_depth[offset : offset + n],
            soil_mineral_content=new_soil_mineral_content[offset : offset + n],
            soil_organic_content=new_soil_organic_content[offset : offset + n],
            coal_deposit_m=new_coal_deposit_m[offset : offset + n],
            oil_gas_deposit_m=new_oil_gas_deposit_m[offset : offset + n],
        )
        offset += n


def seed_initial_soil(plate_list: list[Plate], seed: int, initial_soil_maturity: float) -> None:
    """Seeds soil_depth/soil_organic_content/soil_mineral_content on every land node (elevation
    > 0), scaled by `initial_soil_maturity` (the UI's "initial soil maturity" slider, 0 to 1) --
    called once from world.generate_world, right after plates.generate_plates. At 0 (the
    default), every land node starts at exactly zero soil -- the fields' own zero defaults
    already give this, so this function is a no-op rather than special-casing it. Deliberately
    *not* climate-informed at seed time (no biome differentiation yet at generation, unlike the
    organic-content relaxation apply_resource_formation drives every step thereafter) -- just a
    uniform-ish starting maturity with a noise texture for visual variation, the same role
    plates.py's own initial elevation noise plays. Uses a fresh RNG stream (`seed + 2`) so it
    doesn't disturb plates.generate_plates' own stream or world.py's `seed + 1` mantle-center
    stream."""
    if initial_soil_maturity <= 0.0:
        return
    maturity = min(initial_soil_maturity, 1.0)
    rng = np.random.default_rng(seed + 2)
    noise = SphereNoise(rng, octaves=3, base_freq=3.0)
    for plate in plate_list:
        for point, world_xyz in plate.map_world_points():
            if point.get_elevation() <= 0.0:
                continue
            texture = float(np.clip(1.0 + INITIAL_SOIL_NOISE_AMPLITUDE * noise.sample(world_xyz), 0.0, None))
            fraction = float(np.clip(maturity * texture, 0.0, 1.0))
            point.set_soil_depth(maturity * INITIAL_SOIL_MAX_DEPTH_M * texture)
            point.set_soil_organic_content(fraction)
            point.set_soil_mineral_content(fraction)
