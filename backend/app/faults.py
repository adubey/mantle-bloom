"""Intraplate fault lines -- a first-class tectonic feature that is *not* a plate boundary.

Plate boundaries carry their own deformation in `quad_tectonics.deform`:
classification there is geometric (contested territory -> convergent, uncontested-but-near
-> transform, wider -> divergent). That model has no notion of a fault line sitting *inside*
a plate, away from any edge -- yet in reality faults nucleate at a wide range of distances
from plate boundaries (most within ~200 km, but stable-continental-region faults sit well
over 1000 km away -- the New Madrid seismic zone is ~1500 km from the nearest boundary),
come in sub-parallel families (Basin-and-Range horst/graben trains, en echelon step-overs),
and stay individually active for a few to a few tens of Myr before locking up and surviving
as inert scars.

This module leaves the live deform() classification in place. Each step it

1. ages every existing fault, accumulating slip on the active ones and retiring those past
   their drawn lifespan (kept forever after as an inactive scar, like `is_volcano`);
2. rolls a stress-weighted Poisson spawn per plate -- probability high in a band near the
   boundary, decaying exponentially into the interior with a small nonzero floor everywhere,
   **and lifted to `OVERLAP_STRESS_WEIGHT` wherever this plate's nodes sit on top of a
   neighbour's** (a point overlap -- a stalled collision, a plate drifting bodily over one it
   can't merge with -- is locally super-stressed crust), the regime (normal / reverse /
   strike-slip) picked from the local closing rate per Andersonian faulting theory, and with
   `SET_PROBABILITY` chance a whole sub-parallel family rather than a lone trace;
3. distributes normal-fault and strike-slip relief between local donor and recipient
   columns; reverse-fault shortening is already placed by deform() through fault_influence
   and receives no second additive uplift here. For an active strike-slip trace it also
   shears the node field's *values* across it by this step's along-strike slip
   (`_apply_plate_fault_shear`; nodes themselves stay put, see GitHub issue #125);
4. rolls each active fault's **earthquakes** for the step (`_generate_earthquakes`): a
   Poisson count from `slip_rate * dt / CHARACTERISTIC_SLIP_PER_QUAKE_M`, each a transient
   located `Earthquake` (magnitude from trace length + slip rate) appended to
   `World.earthquakes`, pruned after `EARTHQUAKE_RETAIN_MYR`. `erosion.py` reads them for a
   local seismic-erosion burst; the "Fault lines" view draws them as a fading overlay.

When `World.fault_deformation_mode` is `"fault"` or `"both"`,
`_apply_plate_fault_relief`'s rates/reach scale up (`FAULT_RELIEF_MODE_*`) and, in
`"fault"` mode, `quad_tectonics.deform` gates its own boundary thickening by
`fault_influence()` so plate-boundary transformation localises onto fault lines rather than a
smooth band at the polygon edge. `"boundary"` keeps the narrower relief scale.

Geometry is stored in the owning plate's **local frame** (`local_phi` / `local_theta`), so
a fault rides along with the crust as the plate rotates for free -- the same "attached to
the crust, not the world" property every persistent surface field already has.
`reconcile_faults` re-homes faults across merges/splits and drops those whose plate
subducted (see world.step_world).

**Fault systems** (`FaultSystem`) sit one level above the individual trace: with
`SYSTEM_SPAWN_FRACTION` of spawns, instead of a lone fault / tight set we lay a long,
gently curving *master lineament* (up to ~5500 km -- East African Rift / Anatolian /
Sunda scale) and scatter a wide sub-parallel family of strands along its belt, each strand
an ordinary `Fault` (with a widened length distribution, tail to ~1300 km) carrying the
system's `system_id`. The master trace applies no relief of its own -- it is an organising
scaffold; the strands carry the relief exactly as lone faults do.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from collections.abc import Sequence
from typing import Any, Protocol

import numpy as np

from . import _faults_rust, boundary, cratons, geometry, lithosphere, planet, terranes, trace
from .hydroclimate import mobile_cover
from .elevation_lines import (
    ELEV_CHANGE_FAULT_NORMAL,
    ELEV_CHANGE_FAULT_REVERSE,
    ELEV_CHANGE_FAULT_STRIKE_SLIP,
    ELEV_CHANGE_MIN_DELTA_M,
    PLANET_RADIUS_KM,
    effective_is_continental_from_codes,
    line_spacing_rad,
)
from .surface_fields import CRATON_UNFORMED_YEARS, SURFACE_FIELDS, RemapClass
from .plates import OVERLAP_TOLERANCE_MULT, Plate, cached_node_position_tree, collect_all_points, query_workers
from .spatial_index import SpatialIndex


class FaultsHost(Protocol):
    """Minimum host surface used by faults."""

    boundary_faults: Any
    earthquakes: Any
    elapsed_years: float
    fault_deformation_mode: str
    fault_relief_multiplier: float
    fault_systems: Any
    faults: Any
    next_earthquake_id: int
    next_fault_id: int
    next_fault_system_id: int
    node_density: float
    plates: Sequence[Any]
    seed: int
    def log_event(self, message: str) -> None: ...


# RNG stream tag, keyed alongside (world.seed, round(world.elapsed_years), plate_id) -- the
# same "deterministic per (seed, elapsed_years, plate)" convention volcanism.py uses so a
# replayed session spawns the identical faults. Arbitrary int, distinct from every other tag.
_FAULT_SEED_TAG = 7331

# --- Spawn model (see the real-world table in docs/simulation-model/plates.md) ---
# Expected new fault *systems* per Myr over the whole sphere at full boundary stress; the
# per-plate roll scales this by the plate's area fraction and its mean stress weight, so the
# realised rate is far lower (most of a plate is low-stress interior). Tunable -- raise it to
# see faults accumulate faster.
BASE_SPAWN_RATE_PER_MYR = 3.0
# Stress weight vs distance from the nearest cross-plate boundary: exp(-d / DECAY_LEN) with a
# floor, so faulting concentrates near boundaries but never drops to zero in the deep
# interior (real intraplate seismicity). This weight drives *how many* faults a plate spawns
# (its mean sets `expected` below); *where* each one seeds is the separate, much tighter
# SPAWN_PLACE_* kernel.
SPAWN_DECAY_LEN_KM = 500.0
SPAWN_INTERIOR_FLOOR = 0.03
# Seed-placement kernel -- exp(-d / PLACE_DECAY) + a small floor, same shape as the stress
# weight but far more sharply boundary-peaked, used *only* to pick which node each fault
# seeds on (not the count). A plate has vastly more interior nodes than near-boundary ones,
# so the gentle stress-weight profile above still drops the majority of seeds deep in the
# interior; real fault activity overwhelmingly hugs the plate boundary (most within ~200 km).
# The floor keeps a genuine stable-continental-interior tail (New Madrid ~1500 km out).
SPAWN_PLACE_DECAY_LEN_KM = 200.0
SPAWN_PLACE_INTERIOR_FLOOR = 0.004

# Segment length: lognormal, a few km to ~200 km. NOTE: this (and the fault-set spread
# below) is known to be far too short -- real faults run to ~1300 km and fault *systems* to
# ~5500 km. See GitHub issue #125, "Intraplate faults: follow-ups" item 1.
LENGTH_MEDIAN_KM = 45.0
LENGTH_SIGMA = 0.6
LENGTH_MIN_KM = 12.0
LENGTH_MAX_KM = 200.0
# Nodes sampled along a fault trace -- enough to render a gently curved line, capped so a
# long fault doesn't dominate the relief query.
FAULT_NODES_MIN = 4
FAULT_NODES_MAX = 14
# Along-strike curvature: a fraction of the fault length, perpendicular to strike -- gives
# strike-slip faults the restraining/releasing character their relief keys off, and keeps
# fault sets from looking like a ruled grid.
BEND_MAX_FRACTION = 0.12

# Slip rate: intraplate faults ~0.1-5 mm/yr (100-5000 m/Myr); a major boundary-adjacent
# transform up to ~35 mm/yr. Scaled between these by the seed node's stress weight.
SLIP_RATE_MIN_M_PER_MYR = 150.0
SLIP_RATE_MAX_M_PER_MYR = 30000.0
SLIP_RATE_REF_M_PER_MYR = 3000.0  # relief magnitude is normalised against this

# Active lifespan (Myr), then a permanent inactive scar. Higher-slip faults live longer.
LIFESPAN_MIN_MYR = 2.0
LIFESPAN_MAX_MYR = 25.0

# Andersonian dips.
DIP_NORMAL_DEG = 60.0
DIP_REVERSE_DEG = 30.0
DIP_STRIKE_SLIP_DEG = 90.0
# Strike-slip faults strike obliquely to the local shortening direction.
STRIKE_SLIP_OBLIQUITY_DEG = 30.0

# Fault sets -- tight sub-parallel families born of a single lone spawn. Basin-and-Range
# major normal faults sit ~15-30 km apart; en echelon step-overs ~1-5 km. (For the larger,
# spatially-extended sub-parallel family that shares one belt over 1000s of km, see fault
# systems below -- a set is the local cluster, a system is the whole zone.)
SET_PROBABILITY = 0.4
SET_MIN_MEMBERS = 2
SET_MAX_MEMBERS = 5
SET_SPACING_KM = 20.0
SET_ECHELON_STEP_KM = 3.0

# --- Fault systems: a first-class structure one level above the individual trace ---
# A real fault zone / system is many sub-parallel and en echelon strands acting together
# along one gently curving belt: the East African Rift, the Anatolian system and the
# Sunda/Sumatran system all reach ~5500 km, and individual continuous strands within them
# run to ~1300 km (San Andreas ~1200, North Anatolian ~1500, Great Sumatran ~1900). The
# lone-fault/set path above tops out near ~200 km, so systems are spawned as their own
# thing: with SYSTEM_SPAWN_FRACTION of Poisson spawns, instead of a lone trace/set we lay a
# long master lineament and scatter a wide strand family along it. Everything else about a
# strand (relief, aging, scars, reconcile) is identical to a lone fault -- a system is an
# organising scaffold, not a new relief mechanism.
SYSTEM_SPAWN_FRACTION = 0.18

# Master lineament length -- lognormal, long right tail, no hard clamp near the median.
SYSTEM_LENGTH_MEDIAN_KM = 2200.0
SYSTEM_LENGTH_SIGMA = 0.5
SYSTEM_LENGTH_MIN_KM = 600.0
SYSTEM_LENGTH_MAX_KM = 5500.0
# The belt curves: a few low-frequency lobes of lateral wander, as a fraction of length.
SYSTEM_BEND_LOBES = 2
SYSTEM_BEND_MAX_FRACTION = 0.06
SYSTEM_MASTER_NODE_KM = 70.0
SYSTEM_MASTER_NODES_MAX = 80

# Strand family: sub-parallel traces scattered along and across the belt.
SYSTEM_STRAND_SPACING_KM = 65.0  # mean along-belt gap between strand seed points
SYSTEM_BELT_HALF_WIDTH_KM = 130.0  # strands scatter this far either side of the master trace
SYSTEM_STRAND_COUNT_MIN = 5
SYSTEM_STRAND_COUNT_MAX = 16
SYSTEM_STRAND_STRIKE_JITTER_DEG = 12.0
SYSTEM_OFFREGIME_FRACTION = 0.15  # strands that buck the system's dominant regime
# Strand length -- widened vs the lone-fault LENGTH_* (median ~45, max 200): a system strand
# is a major fault in its own right.
SYSTEM_STRAND_LENGTH_MEDIAN_KM = 150.0
SYSTEM_STRAND_LENGTH_SIGMA = 0.7
SYSTEM_STRAND_LENGTH_MIN_KM = 20.0
SYSTEM_STRAND_LENGTH_MAX_KM = 1300.0
SYSTEM_STRAND_NODE_KM = 35.0
SYSTEM_STRAND_NODES_MAX = 40

# A system outlives its individual strands (2-25 Myr) by an order of magnitude -- the belt
# stays a locus of faulting long after any one strand locks up.
SYSTEM_LIFESPAN_MIN_MYR = 25.0
SYSTEM_LIFESPAN_MAX_MYR = 140.0
MAX_INACTIVE_SYSTEMS_PER_PLATE = 12

_FAULT_SYSTEM_SEED_TAG = 7332

# Relief (per Myr, at the trace, tapering linearly to zero at MAX_FAULT_REACH_KM). Kept well
# below the boundary rates in plates.py (CONVERGENT_MOUNTAIN_RATE_M_PER_MYR = 800) so this
# additive layer doesn't disturb long-run hypsometry tuning.
# 2026-09-14 (GitHub issue #146, "Mountain ranges are too thin"): raised 50 -> 90 km. Real
# orogenic belts run a few hundred km wide (Himalaya proper, Main Frontal Thrust to the
# Indus-Tsangpo suture, is ~150-350 km depending on strike segment; the Andes run
# ~200-900 km) -- a lone fault's own taper at 50 km was an order of magnitude tighter than
# that even before FAULT_RELIEF_MODE_REACH_SCALE widens it further in fault/both mode.
MAX_FAULT_REACH_KM = 90.0
REVERSE_UPLIFT_M_PER_MYR = 220.0
NORMAL_THROW_M_PER_MYR = 180.0  # hanging-wall down
NORMAL_SHOULDER_UPLIFT_M_PER_MYR = 55.0  # footwall up
STRIKE_SLIP_RIDGE_M_PER_MYR = 70.0  # small always-transpressional component
STRIKE_SLIP_BEND_M_PER_MYR = 130.0  # +restraining (uplift) / -releasing (sag), per strike_sense

# Bound total memory: a plate keeps at most this many inactive scars (oldest culled first);
# active faults are never culled.
MAX_SCARS_PER_PLATE = 40

# --- Point-overlap spawning (see _maybe_spawn_faults / World docstring) ---
# A node sitting within this many line-spacings of another plate's node is a genuine point
# overlap (two plates tiling the same patch of sphere), not a normal shared boundary -- the
# same OVERLAP_TOLERANCE_MULT the Plate Inspector / merge_split.update_overlap_tracking use.
# Such a node is treated as locally super-stressed: its spawn weight is lifted to
# OVERLAP_STRESS_WEIGHT (> 1.0, i.e. more stressed than a clean convergent edge), which both
# raises the plate's mean weight (more fault systems spawn) and pulls seeds into the overlap.
OVERLAP_STRESS_WEIGHT = 1.5

# --- Boundary faults (see generate_boundary_faults / World.boundary_faults) ---
# A plate boundary *is* a fault zone: a subduction megathrust, a mid-ocean-ridge normal-fault
# swarm + its transforms, a continental transform like the San Andreas. The intraplate
# spawner above is a slow Poisson process (~1 event/Myr planet-wide) and can never line the
# ~300,000 km of plate boundary a world carries, so boundary faults are generated
# deterministically instead: every step, walk each plate's outline, classify each stretch by
# the local closing rate, and lay a fault family tracking it. Rebuilt from scratch each step
# (they follow the moving boundary), so no ageing / lifespan / scar / reconcile.
#
# A boundary outline vertex counts as "on a shared boundary" if the nearest other-plate node
# is within this many line-spacings (a keyhole seam / hole edge sits much further out).
BOUNDARY_FAULT_NEIGHBOUR_REACH_MULT = 2.0
# Split a classified boundary run into fault traces this long (arc length); runs shorter than
# the min are skipped (too short to read as a fault family / not worth the relief query).
BOUNDARY_FAULT_SEGMENT_KM = 350.0
BOUNDARY_FAULT_MIN_SEGMENT_KM = 90.0
BOUNDARY_FAULT_NODE_KM = 45.0  # ~1 trace node per this many km of boundary
BOUNDARY_FAULT_MAX_NODES = 24
# Sub-parallel strands offset into the plate interior from the master (which rides the
# boundary itself). Total traces per segment = 1 master + this many strands.
BOUNDARY_FAULT_STRAND_COUNT = 2
BOUNDARY_FAULT_STRAND_SPACING_KM = 40.0
# Slip rate scales with |closing rate|: this is the closing rate (m/Myr) mapped to
# SLIP_RATE_REF_M_PER_MYR; faster/slower boundaries scale from there, clamped to the same
# SLIP_RATE_MIN/MAX band lone faults use.
BOUNDARY_FAULT_CLOSING_REF_M_PER_MYR = 30_000.0  # ~3 cm/yr
# Boundary faults apply their own per-regime relief at this fraction of the intraplate rate:
# the (now fault_influence-gated) deform() bands still carry the bulk of boundary uplift, so
# a full-rate fault relief layer on top double-counts it (the trap commit 9fd9287 hit at 3x
# and cut back to 1x). Tuned against the hypsometry regression -- raise for more fault-driven
# relief, lower if emax pins at MAX_ELEVATION_M.
BOUNDARY_FAULT_RELIEF_SCALE = 0.3
# Cap boundary-fault ruptures written to World.earthquakes per step (they are numerous) --
# keep the largest this many; the rest are dropped (the retained set still drives the "Fault
# lines" overlay and erosion's seismic burst).
BOUNDARY_FAULT_MAX_QUAKES_PER_STEP = 40

# --- Fault-deformation mode (World.fault_deformation_mode; see quad_tectonics.deform) ---
FAULT_DEFORMATION_MODES = ("boundary", "fault", "both")
# In "fault" mode (the default), boundary thickening in quad_tectonics.deform is multiplied
# by fault_influence(): 1.0 within FAULT_DEFORM_REACH_KM of an active fault trace, tapering to
# FAULT_DEFORM_FLOOR far from one (never 0 -- a contested zone with no fault yet still
# deforms while Piece-1 spawning fills it in). Faults spawn boundary-hugging (SPAWN_PLACE_*),
# so a converging edge collects fault families along it within a step or two: the reach and
# floor set how *segmented* the orogen reads -- ridges where the fault families are, saddles
# in the gaps -- vs. one continuous polygon-edge swell.
# 2026-09-14 (GitHub issue #146, "Mountain ranges are too thin"): reach raised 80 -> 220 km
# and floor raised 0.06 -> 0.12. The original 80 km was well under even the narrowest real
# orogen belts (Himalaya proper is ~150-350 km MFT-to-suture depending on strike segment,
# widening to ~350 km in the Pakistan syntaxis; the Andes run ~200-900 km) and, per the
# fault_deformation_mode default flipping boundary -> fault on 2026-09-03, is the most
# likely source of a "thin/needle-like" regression the issue reports: every convergent
# node beyond one fault-width of an actual trace collapsed toward FAULT_DEFORM_FLOOR, and
# faults themselves are individually short (LENGTH_MAX_KM = 200), so the belt read as
# isolated spikes rather than a continuous massif. The new values keep genuine segmentation
# (still tapers, still never fully flat) while landing the belt's width in the real-world
# range instead of an order of magnitude under it.
FAULT_DEFORM_REACH_KM = 220.0
FAULT_DEFORM_FLOOR = 0.12
# In "fault"/"both" mode faults.py's own relief layer widens (REACH_SCALE) to spread the
# now-concentrated deformation over a plausible belt width. RATE_SCALE stays at 1.0: with
# faults hugging the boundary, fault_influence() barely gates the bands right at the contact
# (a fault is nearly always within reach there), so a >1 rate here just double-counts the
# boundary thickening and drove hypsometry hot (emax pinned at MAX_ELEVATION_M). Both exactly
# 1.0 in "boundary" mode (bit-identical to a pre-field pickle stepped there).
FAULT_RELIEF_MODE_RATE_SCALE = 1.0
FAULT_RELIEF_MODE_REACH_SCALE = 1.6

# --- Earthquakes (see Earthquake / _generate_earthquakes) ---
_QUAKE_SEED_TAG = 7333
# A fault that accumulated at least this much slip this step gets one `Earthquake` record --
# the characteristic (roughly largest) rupture of that interval. Over a Myr a real active
# fault ruptures thousands of times; storing each is pointless, so one representative event
# per active fault per step is the model. Below this the fault is treated as aseismic for the
# step (a barely-creeping trace).
MIN_STEP_SLIP_FOR_QUAKE_M = 25.0
# A fault born in a point-overlap zone (a stalled collision -- a seismic hotspot) adds this to
# its characteristic magnitude.
OVERLAP_QUAKE_MW_BONUS = 0.4
# Moment magnitude from trace length and slip rate: Mw ~ base + len_coeff*log10(km) +
# slip_coeff*log10(m/Myr), clamped, plus a small per-event jitter. Eyeballed to put a
# ~200 km / 3000 m-per-Myr fault near Mw 6.5 and a ~1300 km system strand near Mw 8.
QUAKE_MW_BASE = 3.4
QUAKE_MW_LENGTH_COEFF = 1.15
QUAKE_MW_SLIP_COEFF = 0.35
QUAKE_MW_JITTER = 0.3
QUAKE_MW_MIN = 4.0
QUAKE_MW_MAX = 9.3
# At most one earthquake per step is written to the UI event console -- the step's largest,
# and only if it clears this magnitude (a genuinely major event). The console is for
# structural/topology history; routine seismicity lives on the "Fault lines" overlay.
EARTHQUAKE_LOG_MIN_MW = 7.5
# An earthquake is dropped from World.earthquakes once older than this -- bounds memory and
# matches the fading-overlay window in the "Fault lines" view.
EARTHQUAKE_RETAIN_MYR = 5.0

# --- Ice-unloading triggered earthquakes (issue #275 phase 5, see trigger_unloading_earthquakes) ---
# When an ice sheet melts, the vertical stress on the crust beneath drops by the ice's weight
# (erosion.ErosionResult.ice_load_change_pa, negative while unloading). That change resolves
# onto each fault plane as a Coulomb failure stress change
#     dCFS = d_tau - mu' * d_sigma_n        (compression positive; dCFS > 0 promotes slip)
# with the horizontal stress following the vertical one in the laterally-confined ratio
# nu / (1 - nu) (1/3 for Poisson's ratio 0.25). Unloading strongly promotes thrusts (it
# removes sigma_3), mildly promotes strike-slip faults (it unclamps them), and slightly inhibits
# normal faults (it removes sigma_1). That is the documented end-glacial pattern: the large
# postglacial faults of Fennoscandia (Parvie, ~155 km, Mw ~7.5-8) are reverse faults that
# ruptured as the ice came off, in a craton with no other active faulting (Johnston 1987;
# Wu & Hasegawa 1996; Lund 2015). So both active faults and inactive scars can be triggered.
#
# Growing ice is not modelled. On thrusts and strike-slip faults it clamps, and a few MPa of
# clamping delays an active fault's next rupture by decades to centuries, far below a step,
# while a scar has nothing to delay. On a normal fault it does promote slip (~0.09 Pa per Pa
# of load, so ~1 km of ice clears the trigger threshold below), but that is left out as a
# scope choice: this pass models the end-glacial unloading signal. Meltwater pore pressure is not modelled either: infiltration modulates
# seismicity on seasonal-to-decadal timescales and diffuses away well within a step, so at
# Myr resolution the unloading itself is the only meltwater-driven stress that persists.
COULOMB_EFFECTIVE_FRICTION = 0.4  # mu', the usual Coulomb-study value (King et al. 1994)
ICE_LOAD_HORIZONTAL_STRESS_RATIO = 1.0 / 3.0  # nu / (1 - nu), nu = 0.25
# A trace node triggers once this step's unloading raises its Coulomb stress past this:
# 0.1 MPa, the usual static-triggering threshold for crust near failure (King et al. 1994;
# Harris 1998) -- ~18 m of ice off a 30-degree thrust, ~85 m off a strike-slip fault. The
# threshold applies per step, and stress below it is not carried over: a sheet that thins over
# several steps triggers on each step whose unloading clears it, and since the slip released
# (below) is proportional to the stress change, those steps' slip adds up. A thrust under ice
# thinning by less than ~18 m per step never triggers.
UNLOADING_TRIGGER_STRESS_PA = 1.0e5
# The triggered rupture releases the added stress across the seismogenic width:
# slip = dCFS * W / G, moment M0 = G * L * W * slip, Mw = (2/3)(log10 M0 - 9.1). 5 MPa over a
# 100 km trace gives ~2.5 m of slip and Mw ~7.3.
SEISMOGENIC_WIDTH_M = 15_000.0
CRUST_SHEAR_MODULUS_PA = 3.0e10
# Most triggered ruptures kept per step, largest first (boundary faults are numerous).
UNLOADING_MAX_QUAKES_PER_STEP = 40
TRIGGER_TECTONIC = "tectonic"
TRIGGER_ICE_UNLOADING = "ice_unloading"

_KIND_NORMAL = "normal"
_KIND_REVERSE = "reverse"
_KIND_STRIKE_SLIP = "strike_slip"
_KIND_LABEL = {_KIND_NORMAL: "normal", _KIND_REVERSE: "reverse", _KIND_STRIKE_SLIP: "strike-slip"}
_KIND_REASON = {
    _KIND_NORMAL: ELEV_CHANGE_FAULT_NORMAL,
    _KIND_REVERSE: ELEV_CHANGE_FAULT_REVERSE,
    _KIND_STRIKE_SLIP: ELEV_CHANGE_FAULT_STRIKE_SLIP,
}


@dataclass
class Fault:
    """One fault trace, geometry in the owning plate's local frame (see module docstring).

    `dip_dir_local` is a plate-local unit-ish vector in the tangent plane at the fault
    midpoint pointing toward the hanging-wall / downthrown side (normal/reverse only;
    unused for strike-slip). `strike_sense` is +1 (restraining / transpressional) or -1
    (releasing / transtensional) for strike-slip; for a normal fault it flips which side
    of a set member is downthrown.
    """

    fault_id: int
    plate_id: int
    kind: str
    local_phi: np.ndarray
    local_theta: np.ndarray
    slip_rate_m_per_myr: float
    dip_deg: float
    strike_sense: int
    dip_dir_local: np.ndarray
    lifespan_myr: float
    birth_years: float
    birth_distance_from_boundary_km: float
    set_id: int | None = None
    # The fault system (see FaultSystem) this trace is a strand of, or None for a lone
    # fault / tight set. A plain-default field, so an older pickle without it reads None.
    system_id: int | None = None
    # True if the seed node lay in a point overlap with another plate (see
    # OVERLAP_STRESS_WEIGHT) -- a plain-default field an older pickle reads as False. Drives
    # a higher rupture rate in _generate_earthquakes.
    born_in_overlap: bool = False
    # True for a *boundary fault*: a trace laid along a live plate-boundary segment by
    # `generate_boundary_faults` and stored in `World.boundary_faults`, regenerated from
    # scratch every step (it tracks the moving boundary) rather than aged / retired / re-homed
    # like an intraplate fault. A plain-default field an older pickle reads as False.
    boundary: bool = False
    age_myr: float = 0.0
    cumulative_offset_m: float = 0.0
    active: bool = True
    # Refreshed at the end of update_faults every step (world-space polyline, true frame) so
    # reconcile_faults can re-home a fault even after its plate was absorbed by a merge.
    # Not authoritative geometry -- local_phi/local_theta are.
    world_polyline: np.ndarray | None = field(default=None, repr=False, compare=False)
    planet_radius_km: float = PLANET_RADIUS_KM

    def length_km(self) -> float:
        return _polyline_length_km(self.local_phi, self.local_theta, self.planet_radius_km)


@dataclass
class FaultSystem:
    """A fault zone / system: one long, gently curving master lineament plus the family of
    sub-parallel strands (`Fault`s carrying this `system_id`) scattered along its belt. The
    master trace is an organising scaffold -- it applies no relief of its own; each strand
    does, exactly as a lone fault would. Geometry is stored in the owning plate's local
    frame, same as a `Fault`, so the whole belt rides with the crust.

    A system outlives its strands: it stays `active` (a locus that keeps spawning fresh
    strands is a future refinement -- for now `active` just drives rendering and culling)
    for `lifespan_myr`, then becomes an inert scar bundle like a locked-up fault.
    """

    system_id: int
    plate_id: int
    kind: str  # the belt's dominant regime
    master_local_phi: np.ndarray
    master_local_theta: np.ndarray
    length_km: float
    birth_years: float
    lifespan_myr: float
    age_myr: float = 0.0
    active: bool = True
    world_polyline: np.ndarray | None = field(default=None, repr=False, compare=False)
    planet_radius_km: float = PLANET_RADIUS_KM

    def master_length_km(self) -> float:
        return _polyline_length_km(self.master_local_phi, self.master_local_theta, self.planet_radius_km)


@dataclass
class Earthquake:
    """One rupture on a fault this-or-a-recent step -- an active fault's own slip, or (see
    `trigger`) ice unloading, which can also rupture an inactive scar. `epicenter_world` is a fixed
    unit vector in the true (un-rotated) world frame -- an earthquake is an event at a place,
    not a persistent crustal feature, so it is never re-homed across a merge/split; it just
    ages out of `World.earthquakes` after `EARTHQUAKE_RETAIN_MYR`. `magnitude` is a moment
    magnitude (see `_earthquake_magnitude`)."""

    earthquake_id: int
    fault_id: int
    plate_id: int
    kind: str
    epicenter_world: np.ndarray
    magnitude: float
    slip_m: float
    birth_years: float
    # What set the rupture off: TRIGGER_TECTONIC (the fault's own slip, _generate_earthquakes)
    # or TRIGGER_ICE_UNLOADING (trigger_unloading_earthquakes). A plain-default field, so an
    # older pickle reads as tectonic.
    trigger: str = TRIGGER_TECTONIC


def _polyline_length_km(
    local_phi: np.ndarray, local_theta: np.ndarray, planet_radius_km: float = PLANET_RADIUS_KM,
) -> float:
    pts = geometry.local_xyz(local_phi, local_theta)
    seg = np.arccos(np.clip(np.sum(pts[:-1] * pts[1:], axis=-1), -1.0, 1.0))
    return float(np.sum(seg) * float(planet_radius_km))


def plate_by_id(world: FaultsHost) -> dict[int, Plate]:
    return {p.plate_id: p for p in world.plates}


def fault_world_points(fault: Fault, plate: Plate) -> np.ndarray:
    """The fault's trace in true world coordinates, via the owning plate's current frame."""
    return geometry.to_world(plate.frame, geometry.local_xyz(fault.local_phi, fault.local_theta))


def system_world_points(system: FaultSystem, plate: Plate) -> np.ndarray:
    """The system's master lineament in true world coordinates."""
    return geometry.to_world(plate.frame, geometry.local_xyz(system.master_local_phi, system.master_local_theta))


def _all_faults(world: FaultsHost) -> list:
    """Every fault trace the relief / earthquake / rendering / `fault_influence` path should
    see: the persistent intraplate `world.faults` plus this step's regenerated
    `world.boundary_faults` (see `generate_boundary_faults`)."""
    return world.faults + world.boundary_faults


# --------------------------------------------------------------------------- boundary faults


_BOUNDARY_REGIME_KIND = {1: _KIND_REVERSE, 2: _KIND_NORMAL, 3: _KIND_STRIKE_SLIP}
_BOUNDARY_DIP_DEG = {_KIND_REVERSE: DIP_REVERSE_DEG, _KIND_NORMAL: DIP_NORMAL_DEG, _KIND_STRIKE_SLIP: DIP_STRIKE_SLIP_DEG}


def _polyline_length_km_world(pts_xyz: np.ndarray, planet_radius_km: float = PLANET_RADIUS_KM) -> float:
    seg = np.arccos(np.clip(np.sum(pts_xyz[:-1] * pts_xyz[1:], axis=-1), -1.0, 1.0))
    return float(np.sum(seg) * float(planet_radius_km))


def _resample_polyline(pts: np.ndarray, n: int) -> np.ndarray:
    """Down-sample an ordered (m, 3) unit polyline to `n` points, evenly spaced by index."""
    if len(pts) <= n:
        return pts
    return _faults_rust.resample_boundary(pts, np.linspace(0.0, len(pts) - 1, n))


def _make_boundary_fault(
    world: FaultsHost, plate: Plate, world_pts: np.ndarray, kind: str,
    slip_rate: float, dip_deg: float, strike_sense: int, dip_dir_world: np.ndarray,
    *,
    local_phi_theta: tuple[np.ndarray, np.ndarray] | None = None,
    dip_dir_local: np.ndarray | None = None,
    radius_km: float | None = None,
) -> Fault:
    """One boundary-fault trace from an ordered world-space polyline. Geometry is stored in
    the plate's local frame (same as every other `Fault`); `lifespan_myr` is +inf and the
    trace is thrown away and rebuilt next step, so it is never aged or retired."""
    if local_phi_theta is None:
        world_norm = geometry.normalize(world_pts)
        phi, theta = geometry.xyz_to_latlon(geometry.to_local(plate.frame, world_norm))
    else:
        world_norm = world_pts
        phi, theta = local_phi_theta
    if dip_dir_local is None:
        dip_dir_local = geometry.to_local(plate.frame, geometry.normalize(dip_dir_world))
    fault = Fault(
        fault_id=world.next_fault_id,
        plate_id=plate.plate_id,
        kind=kind,
        local_phi=phi,
        local_theta=theta,
        slip_rate_m_per_myr=float(slip_rate),
        dip_deg=float(dip_deg),
        strike_sense=int(strike_sense),
        dip_dir_local=dip_dir_local,
        lifespan_myr=float("inf"),
        birth_years=world.elapsed_years,
        birth_distance_from_boundary_km=0.0,
        boundary=True,
        planet_radius_km=planet.radius_km(world) if radius_km is None else radius_km,
    )
    fault.world_polyline = world_norm
    world.next_fault_id += 1
    return fault


def _emit_boundary_fault_run(
    world: FaultsHost, plate: Plate, run_pts: np.ndarray, regime: int,
    closing_rad_per_yr: float, centroid: np.ndarray,
) -> None:
    """Lay a fault family (a master trace on the boundary + a few sub-parallel strands
    stepped into the plate interior) along one classified boundary run."""
    radius_km = planet.radius_km(world)
    run_km = _polyline_length_km_world(run_pts, radius_km)
    if run_km < BOUNDARY_FAULT_MIN_SEGMENT_KM:
        return
    kind = _BOUNDARY_REGIME_KIND[regime]
    dip_deg = _BOUNDARY_DIP_DEG[kind]
    closing_m_per_myr = abs(closing_rad_per_yr) * radius_km * 1.0e9
    frac = float(np.clip(closing_m_per_myr / BOUNDARY_FAULT_CLOSING_REF_M_PER_MYR, 0.0, 1.0))
    slip_rate = SLIP_RATE_MIN_M_PER_MYR + (SLIP_RATE_MAX_M_PER_MYR - SLIP_RATE_MIN_M_PER_MYR) * frac
    strand_off_rad = BOUNDARY_FAULT_STRAND_SPACING_KM / radius_km

    n_chunks = max(1, int(round(run_km / BOUNDARY_FAULT_SEGMENT_KM)))
    bounds = np.linspace(0, len(run_pts), n_chunks + 1).astype(int)
    for c in range(n_chunks):
        a, b = int(bounds[c]), int(bounds[c + 1])
        if b - a < 2:
            a, b = max(a - 1, 0), min(b + 1, len(run_pts))
        chunk = run_pts[a:b]
        if len(chunk) < 2:
            continue
        chunk_km = _polyline_length_km_world(chunk, radius_km)
        n_nodes = int(np.clip(round(chunk_km / BOUNDARY_FAULT_NODE_KM) + 1, FAULT_NODES_MIN, BOUNDARY_FAULT_MAX_NODES))
        master = _resample_polyline(chunk, n_nodes)
        # `inward`: unit tangent-plane vector at each node pointing toward the plate centroid
        # -- strands step off the boundary into the plate interior along it.
        inward, strands = _faults_rust.boundary_strands(master, centroid, BOUNDARY_FAULT_STRAND_COUNT, strand_off_rad)
        mid = len(master) // 2
        m_len = len(master)
        # Batch world -> local -> (phi, theta) across the master + all strands in one pass.
        stacked = np.vstack((master, *strands))
        stacked_norm = geometry.normalize(stacked)
        phi_all, theta_all = geometry.xyz_to_latlon(geometry.to_local(plate.frame, stacked_norm))
        dip_local_base = geometry.to_local(plate.frame, geometry.normalize(inward[mid]))
        world.boundary_faults.append(
            _make_boundary_fault(
                world, plate, stacked_norm[:m_len], kind, slip_rate, dip_deg, 1, inward[mid],
                local_phi_theta=(phi_all[:m_len], theta_all[:m_len]),
                dip_dir_local=dip_local_base, radius_km=radius_km,
            )
        )
        offset = m_len
        for k in range(BOUNDARY_FAULT_STRAND_COUNT):
            end = offset + len(strands[k])
            sense = 1 if k % 2 == 0 else -1
            world.boundary_faults.append(
                _make_boundary_fault(
                    world, plate, stacked_norm[offset:end], kind, slip_rate, dip_deg, sense, sense * inward[mid],
                    local_phi_theta=(phi_all[offset:end], theta_all[offset:end]),
                    dip_dir_local=dip_local_base if sense == 1 else -dip_local_base,
                    radius_km=radius_km,
                )
            )
            offset = end


def generate_boundary_faults(world: FaultsHost) -> None:
    """Rebuild `world.boundary_faults` from scratch: walk every plate's outline, classify
    each stretch by the local closing rate against the nearest other plate (convergent ->
    reverse, divergent -> normal, transform -> strike-slip), and lay a fault family along
    each run. See the BOUNDARY_FAULT_* constants and `docs/simulation-model/plates.md`."""
    world.boundary_faults = []
    if len(world.plates) < 2:
        return
    spacing_rad = line_spacing_rad(world.node_density)
    reach_rad = BOUNDARY_FAULT_NEIGHBOUR_REACH_MULT * spacing_rad
    thr = boundary.transform_rate_threshold(planet.radius_km(world))
    omega_by_id = {p.plate_id: np.asarray(p.omega, dtype=float) for p in world.plates}
    omega_owner_ids = np.array(sorted(omega_by_id), dtype=np.int64)
    omega_rows = np.stack([omega_by_id[int(owner)] for owner in omega_owner_ids])

    # One global tree over every plate's own points, built once, replaces what used to be a
    # fresh "every other plate's points" cKDTree rebuilt from scratch per plate (an
    # O(n_plates) rebuild of a near-full-world tree every step, for a per-plate point set
    # that's almost the same points each time). `closing`/`regime` below are only ever read
    # at outline points classified `near` a foreign plate (see the run-building loop further
    # down, gated on `regime[i] != 0`), so an exact "nearest *other*-plate point" is only
    # needed inside `reach_rad` -- beyond it, near is False either way and the value is never
    # read. `query_ball_point` (already this module's own idiom -- see
    # `_apply_plate_fault_relief`) gets exactly those within-radius candidates in one batched
    # call against the global tree; filtering each point's candidates to foreign-owned ones
    # and keeping the closest reproduces the old per-plate exact-nearest-neighbour result
    # bit-for-bit whenever that neighbour is within reach_rad, and near/far is identical
    # otherwise -- verified against the original implementation's output.
    all_pts_list: list[np.ndarray] = []
    all_owner_list: list[np.ndarray] = []
    for p in world.plates:
        pts = p.all_points_and_elevation()[0]
        if len(pts):
            all_pts_list.append(pts)
            all_owner_list.append(np.full(len(pts), p.plate_id))
    if not all_pts_list:
        return
    all_pts = np.concatenate(all_pts_list, axis=0)
    all_owner = np.concatenate(all_owner_list, axis=0)
    global_tree = SpatialIndex(all_pts)

    for plate in world.plates:
        outline = plate.get_bounding_polygon()
        if outline is None or len(outline) < 4:
            continue
        if not np.any(all_owner != plate.plate_id):
            continue

        m = len(outline)
        indptr, flat = global_tree.query_ball_point_csr(outline, reach_rad)

        # Far-point placeholders (self point / self plate / self omega) are never read: with
        # neighbor_points == points, boundary.closing_rate's own zero-normal guard zeroes the
        # result, and `near` (False here) gates every place regime/nn_owner would otherwise
        # matter -- see this function's own docstring note above.
        d, best = _faults_rust.foreign_nearest(all_pts, outline, all_owner, indptr, flat, plate.plate_id)
        found = best >= 0
        nn_owner = np.full(m, plate.plate_id)
        nn_pt = outline.copy()
        nn_owner[found] = all_owner[best[found]]
        nn_pt[found] = all_pts[best[found]]

        nn_omega = omega_rows[np.searchsorted(omega_owner_ids, nn_owner)]
        closing = boundary.closing_rate(outline, omega_by_id[plate.plate_id], nn_omega, nn_pt)

        regime = _faults_rust.boundary_regime(d, closing, reach_rad, thr)

        centroid = geometry.normalize(outline.mean(axis=0))

        starts, ends = _faults_rust.boundary_runs(regime, nn_owner)
        for i, end in zip(starts, ends, strict=True):
            run = outline[i:end]
            run_closing = float(np.mean(np.abs(closing[i:end])))
            _emit_boundary_fault_run(world, plate, run, int(regime[i]), run_closing, centroid)

# --------------------------------------------------------------------------- step entry point


@trace.traced("Updating faults", trace.PLATES, user=True)
def update_faults(world: FaultsHost, years: float) -> None:
    """Age / spawn / retire faults, apply their relief, and roll each active fault's
    earthquakes. Called once per step from world.step_world, inside the
    simulate_plate_movement block, right after the deform loop and before
    merge_split.apply_topology_changes."""
    years_myr = years / 1_000_000.0

    # Drop earthquakes that have aged out of the retention window (memory bound + the
    # fading-overlay window). Done first so a rupture logged this step isn't immediately
    # eligible for pruning.
    if world.earthquakes:
        cutoff = world.elapsed_years - EARTHQUAKE_RETAIN_MYR * 1_000_000.0
        world.earthquakes = [q for q in world.earthquakes if q.birth_years >= cutoff]

    for fault in world.faults:
        fault.age_myr += years_myr
        if fault.active:
            fault.cumulative_offset_m += fault.slip_rate_m_per_myr * years_myr
            if fault.age_myr >= fault.lifespan_myr:
                fault.active = False
                world.log_event(
                    f"fault #{fault.fault_id} ({_KIND_LABEL[fault.kind]}) on plate {fault.plate_id} "
                    f"locked up after {fault.age_myr:.0f} Myr"
                )

    for system in world.fault_systems:
        system.age_myr += years_myr
        if system.active and system.age_myr >= system.lifespan_myr:
            system.active = False
            world.log_event(
                f"fault system #{system.system_id} ({_KIND_LABEL[system.kind]}, ~{system.length_km:.0f} km) "
                f"on plate {system.plate_id} went inactive after {system.age_myr:.0f} Myr"
            )

    total_nodes = max(1, sum(p.node_count() for p in world.plates))
    for plate in world.plates:
        trace.check_cancelled()
        _maybe_spawn_faults(world, plate, total_nodes, years_myr)

    _cull_scars(world)
    _cull_inactive_systems(world)

    # Boundary faults: rebuilt from scratch every step against the current geometry, so this
    # comes after the intraplate spawn/cull and before the relief / earthquake passes, which
    # both walk `_all_faults(world)`.
    generate_boundary_faults(world)

    active_by_plate: dict[int, list[Fault]] = {}
    for fault in _all_faults(world):
        if fault.active:
            active_by_plate.setdefault(fault.plate_id, []).append(fault)

    for plate in world.plates:
        plate_active = active_by_plate.get(plate.plate_id)
        if not plate_active:
            continue
        cache: dict = {"active_faults": plate_active, "fresh_boundary_traces": True}
        _apply_plate_fault_shear(world, plate, years_myr, cache)
        _apply_plate_fault_relief(world, plate, years_myr, cache)

    _generate_earthquakes(world, years_myr)

    by_id = plate_by_id(world)
    for fault in world.faults:
        plate = by_id.get(fault.plate_id)
        if plate is not None:
            fault.world_polyline = fault_world_points(fault, plate)
    for system in world.fault_systems:
        plate = by_id.get(system.plate_id)
        if plate is not None:
            system.world_polyline = system_world_points(system, plate)


def reconcile_faults(world: FaultsHost) -> None:
    """After a topology change: drop faults whose plate subducted, and re-home faults whose
    trace midpoint now lies in a different surviving plate's territory (covers both a merge
    -- the absorbed plate's id vanishes -- and a split -- a new id appears near the cut).
    Recomputes local coordinates in the new plate's frame; preserves age / offset / active.
    Mirrors stranded_basins.reconcile_world_tracks. Fault systems' master lineaments are
    re-homed by the same midpoint rule."""
    if not world.faults and not world.fault_systems:
        return
    live = plate_by_id(world)
    if not live:
        world.faults = []
        world.fault_systems = []
        return
    collected = collect_all_points(world.plates)
    if collected is None:
        world.faults = []
        world.fault_systems = []
        return
    points, _, owner = collected
    tree = SpatialIndex(points)

    kept: list[Fault] = []
    for fault in world.faults:
        world_poly = fault.world_polyline
        if world_poly is None:
            plate = live.get(fault.plate_id)
            if plate is None:
                continue  # no geometry to re-home with -- drop it
            world_poly = fault_world_points(fault, plate)
        mid = world_poly[len(world_poly) // 2]
        _, idx = tree.query(mid)
        new_pid = int(owner[idx])
        if new_pid == fault.plate_id and fault.plate_id in live:
            kept.append(fault)
            continue
        new_plate = live.get(new_pid)
        if new_plate is None:
            continue
        local = geometry.to_local(new_plate.frame, world_poly)
        phi, theta = geometry.xyz_to_latlon(local)
        fault.plate_id = new_pid
        fault.local_phi = phi
        fault.local_theta = theta
        fault.dip_dir_local = _rehome_dip_dir(world_poly, new_plate)
        fault.world_polyline = fault_world_points(fault, new_plate)
        kept.append(fault)
    world.faults = kept

    # Re-home the systems' master lineaments the same way (by their midpoint). A strand and
    # its system can land on different plates after a split cuts the belt -- that's fine,
    # each carries its own plate_id; `system_id` just links them for display.
    kept_systems: list[FaultSystem] = []
    for system in world.fault_systems:
        world_poly = system.world_polyline
        if world_poly is None:
            plate = live.get(system.plate_id)
            if plate is None:
                continue
            world_poly = system_world_points(system, plate)
        mid = world_poly[len(world_poly) // 2]
        _, idx = tree.query(mid)
        new_pid = int(owner[idx])
        if new_pid != system.plate_id or system.plate_id not in live:
            new_plate = live.get(new_pid)
            if new_plate is None:
                continue
            local = geometry.to_local(new_plate.frame, world_poly)
            phi, theta = geometry.xyz_to_latlon(local)
            system.plate_id = new_pid
            system.master_local_phi = phi
            system.master_local_theta = theta
            system.world_polyline = system_world_points(system, new_plate)
        kept_systems.append(system)
    world.fault_systems = kept_systems


def _rehome_dip_dir(world_poly: np.ndarray, new_plate: Plate) -> np.ndarray:
    """Rebuild dip_dir in the new plate's local frame: take the fault's own strike from its
    (already re-homed) local polyline and a tangent-plane perpendicular at the midpoint, then
    keep whichever perpendicular sense the old world-space dip direction pointed."""
    mid = world_poly[len(world_poly) // 2]
    east, _ = geometry.local_tangent_basis(mid)
    a = world_poly[0]
    b = world_poly[-1]
    strike = b - a
    strike = strike - np.dot(strike, mid) * mid
    n = np.linalg.norm(strike)
    strike = strike / n if n > 1e-9 else east
    perp = np.cross(mid, strike)
    pn = np.linalg.norm(perp)
    perp = perp / pn if pn > 1e-9 else east
    return geometry.to_local(new_plate.frame, perp)


# --------------------------------------------------------------------------- spawning


def _plate_stress(world: FaultsHost, plate: Plate):
    """Per own-node: world position, distance (rad) to the nearest cross-plate boundary
    node, that neighbour's omega, and that neighbour's position. None if this plate has no
    neighbours or no nodes."""
    # Position only -- `all_points_and_elevation()` also gathers elevation, which nothing
    # here reads (own_points/nb_pts only ever feed the KD-tree and its query output).
    own_points = plate._get_world_points()
    n = len(own_points)
    if n == 0:
        return None
    neighbours = plate.get_neighbours(world.plates)
    if not neighbours:
        return None
    # Query each neighbour's cached node KD-tree (Plate.get_node_kdtree) using per-point
    # upper bounds tightened after each neighbour so distant points prune at the root without
    # rebuilding a fresh combined-neighbour tree per plate every step.
    nb_trees = [(nb, nb.get_node_kdtree()) for nb in neighbours]
    nb_trees = [(nb, tree) for nb, tree in nb_trees if tree is not None]
    if not nb_trees:
        return None
    nb_omegas = np.asarray([nb.omega for nb, _ in nb_trees], dtype=float)
    first_tree = nb_trees[0][1]
    best_dist, first_idx = first_tree.query(own_points, workers=query_workers(n))
    best_owner = np.zeros(n, dtype=np.int64)
    best_pts = first_tree.data[first_idx].copy()
    for owner_i, (_, tree) in enumerate(nb_trees[1:], start=1):
        bounds = np.nextafter(best_dist, np.inf)
        dist, idx = tree.query_bounded(own_points, bounds)
        improved = dist < best_dist
        if np.any(improved):
            best_dist[improved] = dist[improved]
            best_owner[improved] = owner_i
            best_pts[improved] = tree.data[idx[improved]]
    return own_points, best_dist, nb_omegas[best_owner], best_pts


def _maybe_spawn_faults(world: FaultsHost, plate: Plate, total_nodes: int, years_myr: float) -> None:
    stress = _plate_stress(world, plate)
    if stress is None:
        return
    own_points, dist, nn_omega, nn_pts = stress
    rng = np.random.default_rng((world.seed, round(world.elapsed_years), plate.plate_id, _FAULT_SEED_TAG))

    radius_km = planet.radius_km(world)
    dist_km = dist * radius_km
    weight = np.exp(-dist_km / SPAWN_DECAY_LEN_KM)
    weight = SPAWN_INTERIOR_FLOOR + (1.0 - SPAWN_INTERIOR_FLOOR) * np.clip(weight, 0.0, 1.0)

    # Point overlap -> locally super-stressed crust (see OVERLAP_STRESS_WEIGHT). A node this
    # close to a neighbour's node isn't a normal shared boundary (those sit ~1 spacing apart);
    # it's two plates tiling the same ground -- a stalled collision, a plate drifting bodily
    # over one it can't merge with. Lifting the weight here both raises the plate's mean
    # weight (`expected` below -> more fault systems) and pulls seeds into the overlap.
    overlap_tol_rad = OVERLAP_TOLERANCE_MULT * line_spacing_rad(world.node_density)
    overlap_mask = dist < overlap_tol_rad

    # Seed-placement kernel: same idea as `weight` but far more sharply boundary-peaked (see
    # SPAWN_PLACE_*). `weight` still sets the count; this decides which node each fault seeds
    # on, so faults hug the plate boundary instead of scattering through the interior the
    # gentle stress profile would allow. Overlap nodes are pulled in here too.
    place = np.exp(-dist_km / SPAWN_PLACE_DECAY_LEN_KM)
    place = SPAWN_PLACE_INTERIOR_FLOOR + (1.0 - SPAWN_PLACE_INTERIOR_FLOOR) * np.clip(place, 0.0, 1.0)
    if np.any(overlap_mask):
        weight[overlap_mask] = np.maximum(weight[overlap_mask], OVERLAP_STRESS_WEIGHT)
        place[overlap_mask] = np.maximum(place[overlap_mask], OVERLAP_STRESS_WEIGHT)

    area_frac = len(own_points) / total_nodes
    expected = BASE_SPAWN_RATE_PER_MYR * area_frac * float(np.mean(weight)) * years_myr
    n_spawn = int(rng.poisson(max(expected, 0.0)))
    if n_spawn == 0:
        return

    probs = place / place.sum()
    seeds = rng.choice(len(own_points), size=n_spawn, p=probs)
    for seed_idx in seeds:
        spawn = _spawn_fault_system if rng.random() < SYSTEM_SPAWN_FRACTION else _spawn_one_or_set
        before = len(world.faults)
        spawn(
            world, plate, rng,
            seed_world=own_points[seed_idx],
            seed_dist_rad=float(dist[seed_idx]),
            seed_weight=float(weight[seed_idx]),
            nn_omega=nn_omega[seed_idx],
            nn_point=nn_pts[seed_idx],
        )
        # Tag the traces this spawn just appended (a lone fault, a whole set, or a system's
        # strand family) so _generate_earthquakes can rupture overlap-born faults harder.
        if bool(overlap_mask[seed_idx]):
            for fault in world.faults[before:]:
                fault.born_in_overlap = True


def _regime_from_closing(closing_rate_rad_per_yr: float, planet_radius_km: float = lithosphere.PLANET_RADIUS_KM) -> str:
    thr = boundary.transform_rate_threshold(planet_radius_km)
    if closing_rate_rad_per_yr > thr:
        return _KIND_REVERSE
    if closing_rate_rad_per_yr < -thr:
        return _KIND_NORMAL
    return _KIND_STRIKE_SLIP


def _spawn_one_or_set(
    world: FaultsHost, plate: Plate, rng: np.random.Generator,
    seed_world: np.ndarray, seed_dist_rad: float, seed_weight: float,
    nn_omega: np.ndarray, nn_point: np.ndarray,
) -> None:
    seed_world, _closing, kind, t_perp, t_par = _seed_frame(plate, seed_world, nn_omega, nn_point)

    if kind == _KIND_STRIKE_SLIP:
        sign = 1.0 if rng.random() < 0.5 else -1.0
        ang = np.radians(STRIKE_SLIP_OBLIQUITY_DEG) * sign
        strike = np.cos(ang) * t_par + np.sin(ang) * t_perp
        strike = strike / max(np.linalg.norm(strike), 1e-12)
    else:
        strike = t_par

    n_members = 1
    set_id: int | None = None
    if rng.random() < SET_PROBABILITY:
        n_members = int(rng.integers(SET_MIN_MEMBERS, SET_MAX_MEMBERS + 1))
        set_id = world.next_fault_id  # the first member's id doubles as the family id

    length_km = float(np.clip(rng.lognormal(np.log(LENGTH_MEDIAN_KM), LENGTH_SIGMA), LENGTH_MIN_KM, LENGTH_MAX_KM))
    slip_rate = SLIP_RATE_MIN_M_PER_MYR + (SLIP_RATE_MAX_M_PER_MYR - SLIP_RATE_MIN_M_PER_MYR) * (seed_weight**2)
    slip_rate *= float(rng.uniform(0.6, 1.4))
    lifespan = LIFESPAN_MIN_MYR + (LIFESPAN_MAX_MYR - LIFESPAN_MIN_MYR) * (0.3 + 0.7 * seed_weight)
    lifespan *= float(rng.uniform(0.7, 1.3))
    dip_base = {_KIND_NORMAL: DIP_NORMAL_DEG, _KIND_REVERSE: DIP_REVERSE_DEG, _KIND_STRIKE_SLIP: DIP_STRIKE_SLIP_DEG}[kind]

    radius_km = planet.radius_km(world)
    spacing_rad = SET_SPACING_KM / radius_km
    echelon_rad = SET_ECHELON_STEP_KM / radius_km
    for member in range(n_members):
        centre = seed_world
        if member > 0:
            offset = (member - (n_members - 1) / 2.0) * spacing_rad
            along = (member - (n_members - 1) / 2.0) * echelon_rad
            centre = seed_world + offset * t_perp + along * strike
            centre = centre / np.linalg.norm(centre)
        member_sense = 1 if rng.random() < 0.5 else -1
        if kind == _KIND_NORMAL and n_members > 1:
            member_sense = 1 if member % 2 == 0 else -1  # alternating horst / graben polarity
        dip_dir_world = member_sense * t_perp
        fault = _build_fault(
            world, plate, rng, centre, strike, t_perp, kind,
            length_km=length_km,
            slip_rate=float(np.clip(slip_rate, SLIP_RATE_MIN_M_PER_MYR, SLIP_RATE_MAX_M_PER_MYR)),
            dip_deg=float(dip_base + rng.uniform(-5.0, 5.0)),
            strike_sense=member_sense,
            dip_dir_world=dip_dir_world,
            lifespan_myr=float(np.clip(lifespan, LIFESPAN_MIN_MYR, LIFESPAN_MAX_MYR + 15.0)),
            seed_dist_km=seed_dist_rad * radius_km,
            set_id=set_id,
        )
        world.faults.append(fault)
        world.next_fault_id += 1

    label = f"set of {n_members}" if n_members > 1 else "single"
    world.log_event(
        f"fault system born on plate {plate.plate_id} ({_KIND_LABEL[kind]}, {label}, ~{length_km:.0f} km, "
        f"{seed_dist_rad * radius_km:.0f} km from boundary)"
    )


def _seed_frame(plate: Plate, seed_world: np.ndarray, nn_omega: np.ndarray, nn_point: np.ndarray):
    """(seed_world, closing_rate, kind, t_perp, t_par) at a spawn seed. `t_perp` points
    toward the nearest boundary (local shortening/extension direction), `t_par` runs along
    it. Shared by the lone-fault and the fault-system spawn paths."""
    seed_world = seed_world / np.linalg.norm(seed_world)
    closing = float(
        boundary.closing_rate(seed_world[None], np.asarray(plate.omega, dtype=float), nn_omega[None], nn_point[None])[0]
    )
    kind = _regime_from_closing(
        closing, planet_radius_km=float(getattr(plate, "planet_radius_m", lithosphere.PLANET_RADIUS_M)) / 1000.0,
    )
    toward = nn_point - seed_world
    t_perp = toward - np.dot(toward, seed_world) * seed_world
    n = np.linalg.norm(t_perp)
    if n < 1e-9:
        east, _ = geometry.local_tangent_basis(seed_world)
        t_perp = east
    else:
        t_perp = t_perp / n
    t_par = np.cross(seed_world, t_perp)
    t_par = t_par / max(np.linalg.norm(t_par), 1e-12)
    return seed_world, closing, kind, t_perp, t_par


def _spawn_fault_system(
    world: FaultsHost, plate: Plate, rng: np.random.Generator,
    seed_world: np.ndarray, seed_dist_rad: float, seed_weight: float,
    nn_omega: np.ndarray, nn_point: np.ndarray,
) -> None:
    """A whole fault zone: one long, gently curving master lineament plus a family of
    sub-parallel strands scattered along its belt. Signature matches `_spawn_one_or_set` so
    `_maybe_spawn_faults` can pick either."""
    seed_world, _closing, kind, t_perp, t_par = _seed_frame(plate, seed_world, nn_omega, nn_point)

    if kind == _KIND_STRIKE_SLIP:
        sign = 1.0 if rng.random() < 0.5 else -1.0
        ang = np.radians(STRIKE_SLIP_OBLIQUITY_DEG) * sign
        master_strike = np.cos(ang) * t_par + np.sin(ang) * t_perp
        master_strike = master_strike / max(np.linalg.norm(master_strike), 1e-12)
    else:
        master_strike = t_par

    length_km = float(
        np.clip(
            rng.lognormal(np.log(SYSTEM_LENGTH_MEDIAN_KM), SYSTEM_LENGTH_SIGMA),
            SYSTEM_LENGTH_MIN_KM,
            SYSTEM_LENGTH_MAX_KM,
        )
    )
    radius_km = planet.radius_km(world)
    length_rad = length_km / radius_km

    # Master lineament: a great-circle arc through the seed along master_strike, warped by a
    # few low-frequency lateral lobes so the belt gently curves rather than running straight.
    n_master = int(np.clip(round(length_km / SYSTEM_MASTER_NODE_KM) + 1, 6, SYSTEM_MASTER_NODES_MAX))
    u = np.linspace(-length_rad / 2.0, length_rad / 2.0, n_master)
    s01 = (u - u[0]) / max(u[-1] - u[0], 1e-12)
    bend = np.zeros(n_master)
    for lobe in range(1, SYSTEM_BEND_LOBES + 1):
        amp = rng.uniform(-1.0, 1.0) * SYSTEM_BEND_MAX_FRACTION * length_rad / lobe
        bend += amp * np.sin(lobe * np.pi * s01 + rng.uniform(0.0, np.pi))
    master = (
        np.cos(u)[:, None] * seed_world[None, :]
        + np.sin(u)[:, None] * master_strike[None, :]
        + bend[:, None] * t_perp[None, :]
    )
    master = master / np.linalg.norm(master, axis=-1, keepdims=True)

    system_id = world.next_fault_system_id
    world.next_fault_system_id += 1
    system = FaultSystem(
        system_id=system_id,
        plate_id=plate.plate_id,
        kind=kind,
        master_local_phi=np.zeros(0),
        master_local_theta=np.zeros(0),
        length_km=length_km,
        birth_years=world.elapsed_years,
        lifespan_myr=float(rng.uniform(SYSTEM_LIFESPAN_MIN_MYR, SYSTEM_LIFESPAN_MAX_MYR)),
        planet_radius_km=radius_km,
    )
    local_master = geometry.to_local(plate.frame, master)
    system.master_local_phi, system.master_local_theta = geometry.xyz_to_latlon(local_master)
    system.world_polyline = master
    world.fault_systems.append(system)

    # Strands: seeded at points stepped along the master, offset across the belt, striking
    # along the local master tangent with a little jitter.
    n_strands = int(
        np.clip(
            round(length_km / SYSTEM_STRAND_SPACING_KM * rng.uniform(0.7, 1.3)),
            SYSTEM_STRAND_COUNT_MIN,
            SYSTEM_STRAND_COUNT_MAX,
        )
    )
    tangents = np.gradient(master, axis=0)
    tangents = tangents / np.clip(np.linalg.norm(tangents, axis=-1, keepdims=True), 1e-12, None)
    dip_base = {_KIND_NORMAL: DIP_NORMAL_DEG, _KIND_REVERSE: DIP_REVERSE_DEG, _KIND_STRIKE_SLIP: DIP_STRIKE_SLIP_DEG}
    half_width_rad = SYSTEM_BELT_HALF_WIDTH_KM / radius_km

    for i in range(n_strands):
        frac = (i + rng.uniform(-0.35, 0.35)) / max(n_strands - 1, 1)
        frac = float(np.clip(frac, 0.0, 1.0))
        m_idx = int(round(frac * (n_master - 1)))
        c0 = master[m_idx]
        tang = tangents[m_idx]
        perp = np.cross(c0, tang)
        perp = perp / max(np.linalg.norm(perp), 1e-12)
        centre = c0 + rng.uniform(-1.0, 1.0) * half_width_rad * perp
        centre = centre / np.linalg.norm(centre)

        jitter = np.radians(rng.uniform(-SYSTEM_STRAND_STRIKE_JITTER_DEG, SYSTEM_STRAND_STRIKE_JITTER_DEG))
        strike = np.cos(jitter) * tang + np.sin(jitter) * perp
        strike = strike / max(np.linalg.norm(strike), 1e-12)

        strand_kind = kind
        if rng.random() < SYSTEM_OFFREGIME_FRACTION:
            strand_kind = rng.choice([_KIND_NORMAL, _KIND_REVERSE, _KIND_STRIKE_SLIP])

        strand_len = float(
            np.clip(
                rng.lognormal(np.log(SYSTEM_STRAND_LENGTH_MEDIAN_KM), SYSTEM_STRAND_LENGTH_SIGMA),
                SYSTEM_STRAND_LENGTH_MIN_KM,
                SYSTEM_STRAND_LENGTH_MAX_KM,
            )
        )
        slip_rate = SLIP_RATE_MIN_M_PER_MYR + (SLIP_RATE_MAX_M_PER_MYR - SLIP_RATE_MIN_M_PER_MYR) * (seed_weight**2)
        slip_rate *= float(rng.uniform(0.6, 1.4))
        lifespan = LIFESPAN_MIN_MYR + (LIFESPAN_MAX_MYR - LIFESPAN_MIN_MYR) * (0.3 + 0.7 * seed_weight)
        lifespan *= float(rng.uniform(0.7, 1.3))
        member_sense = 1 if rng.random() < 0.5 else -1

        fault = _build_fault(
            world, plate, rng, centre, strike, perp, strand_kind,
            length_km=strand_len,
            slip_rate=float(np.clip(slip_rate, SLIP_RATE_MIN_M_PER_MYR, SLIP_RATE_MAX_M_PER_MYR)),
            dip_deg=float(dip_base[strand_kind] + rng.uniform(-5.0, 5.0)),
            strike_sense=member_sense,
            dip_dir_world=member_sense * perp,
            lifespan_myr=float(np.clip(lifespan, LIFESPAN_MIN_MYR, LIFESPAN_MAX_MYR + 15.0)),
            seed_dist_km=seed_dist_rad * radius_km,
            set_id=None,
            system_id=system_id,
            node_km=SYSTEM_STRAND_NODE_KM,
            max_nodes=SYSTEM_STRAND_NODES_MAX,
        )
        world.faults.append(fault)
        world.next_fault_id += 1

    world.log_event(
        f"fault system #{system_id} born on plate {plate.plate_id} ({_KIND_LABEL[kind]}, "
        f"~{length_km:.0f} km master, {n_strands} strands, "
        f"{seed_dist_rad * radius_km:.0f} km from boundary)"
    )


def _build_fault(
    world: FaultsHost, plate: Plate, rng: np.random.Generator,
    centre: np.ndarray, strike: np.ndarray, t_perp: np.ndarray, kind: str,
    length_km: float, slip_rate: float, dip_deg: float, strike_sense: int,
    dip_dir_world: np.ndarray, lifespan_myr: float, seed_dist_km: float, set_id: int | None,
    system_id: int | None = None, node_km: float = 15.0, max_nodes: int = FAULT_NODES_MAX,
) -> Fault:
    radius_km = planet.radius_km(world)
    length_rad = length_km / radius_km
    # ~1 node per `node_km` of trace, clamped -- enough to render a gently curved line and
    # give the relief query even coverage along a long strand.
    n_nodes = int(np.clip(round(length_km / node_km) + 1, FAULT_NODES_MIN, max_nodes))
    u = np.linspace(-length_rad / 2.0, length_rad / 2.0, n_nodes)
    base = np.cos(u)[:, None] * centre[None, :] + np.sin(u)[:, None] * strike[None, :]
    bend_amp = rng.uniform(-BEND_MAX_FRACTION, BEND_MAX_FRACTION) * length_rad
    bend = bend_amp * np.sin(np.pi * (u - u[0]) / max(length_rad, 1e-9))
    pts = base + bend[:, None] * t_perp[None, :]
    pts = pts / np.linalg.norm(pts, axis=-1, keepdims=True)

    local = geometry.to_local(plate.frame, pts)
    phi, theta = geometry.xyz_to_latlon(local)
    dip_dir_local = geometry.to_local(plate.frame, dip_dir_world / max(np.linalg.norm(dip_dir_world), 1e-12))

    return Fault(
        fault_id=world.next_fault_id,
        plate_id=plate.plate_id,
        kind=kind,
        local_phi=phi,
        local_theta=theta,
        slip_rate_m_per_myr=slip_rate,
        dip_deg=dip_deg,
        strike_sense=int(strike_sense),
        dip_dir_local=dip_dir_local,
        lifespan_myr=lifespan_myr,
        birth_years=world.elapsed_years,
        birth_distance_from_boundary_km=seed_dist_km,
        set_id=set_id,
        system_id=system_id,
        planet_radius_km=radius_km,
    )


def _cull_scars(world: FaultsHost) -> None:
    by_plate: dict[int, list[Fault]] = {}
    for fault in world.faults:
        if not fault.active:
            by_plate.setdefault(fault.plate_id, []).append(fault)
    drop: set[int] = set()
    for scars in by_plate.values():
        if len(scars) <= MAX_SCARS_PER_PLATE:
            continue
        scars.sort(key=lambda f: f.age_myr, reverse=True)  # oldest first
        for fault in scars[MAX_SCARS_PER_PLATE:]:
            drop.add(id(fault))
    if drop:
        world.faults = [f for f in world.faults if id(f) not in drop]


def _cull_inactive_systems(world: FaultsHost) -> None:
    """Keep at most MAX_INACTIVE_SYSTEMS_PER_PLATE inert system scars per plate (oldest
    first); active systems are never culled. A dropped system's strands are untouched --
    they age out and get culled on their own by `_cull_scars`."""
    by_plate: dict[int, list[FaultSystem]] = {}
    for system in world.fault_systems:
        if not system.active:
            by_plate.setdefault(system.plate_id, []).append(system)
    drop: set[int] = set()
    for scars in by_plate.values():
        if len(scars) <= MAX_INACTIVE_SYSTEMS_PER_PLATE:
            continue
        scars.sort(key=lambda s: s.age_myr, reverse=True)
        for system in scars[MAX_INACTIVE_SYSTEMS_PER_PLATE:]:
            drop.add(id(system))
    if drop:
        world.fault_systems = [s for s in world.fault_systems if id(s) not in drop]


# --------------------------------------------------------------------------- relief


def _relief_mode_scales(world: FaultsHost) -> tuple[float, float]:
    """(rate_scale, reach_scale) for `_apply_plate_fault_relief`, keyed off
    `world.fault_deformation_mode`. Both 1.0 in "boundary" mode -- bit-identical to a
    pre-mode pickle, and this is also why `world.fault_relief_multiplier` (the Controls
    window's fault-based-only "Fault relief strength" knob) is folded into rate_scale only in
    the fault/both branch below: in "boundary" mode the knob is a genuine no-op, matching it
    being disabled in the UI. In "fault"/"both" mode the fault-relief layer widens (see
    FAULT_RELIEF_MODE_*); the base rate stays 1.0 (before the user's multiplier) to avoid
    double-counting the boundary bands."""
    if getattr(world, "fault_deformation_mode", "fault") in ("fault", "both"):
        rate_scale = FAULT_RELIEF_MODE_RATE_SCALE * getattr(world, "fault_relief_multiplier", 1.0)
        return rate_scale, FAULT_RELIEF_MODE_REACH_SCALE
    return 1.0, 1.0


def fault_influence(
    world: FaultsHost, plate: Plate, own_points: np.ndarray,
    reach_km: float = FAULT_DEFORM_REACH_KM, floor: float = FAULT_DEFORM_FLOOR,
) -> np.ndarray:
    """Per own-node, 1.0 within `reach_km` of one of this plate's active fault traces,
    tapering linearly to `floor` beyond -- never 0, so a contested zone that has no fault yet
    still deforms while Piece-1 spawning fills it in. All-ones if the plate has no active
    fault. Used by quad_tectonics.deform in "fault" mode to localise boundary thickening
    onto fault lines (see World.fault_deformation_mode). Uses each fault's `world_polyline`
    (refreshed at the end of update_faults last step -- deform runs before update_faults, so
    "last step's faults" is the right, and only available, set)."""
    if len(own_points) == 0:
        return np.ones(0)
    traces = [
        f.world_polyline
        for f in _all_faults(world)
        if f.plate_id == plate.plate_id and f.active and f.world_polyline is not None
    ]
    if not traces:
        return np.ones(len(own_points))
    reach_rad = reach_km / planet.radius_km(world)
    trace_points = np.concatenate(traces, axis=0)
    d, _ = SpatialIndex(trace_points).query(own_points, workers=query_workers(len(own_points)))
    return _faults_rust.influence(d, reach_rad, floor)


def _own_points_and_tree(plate: Plate, cache: dict | None) -> tuple[np.ndarray, SpatialIndex | None]:
    """`plate`'s node positions plus its cached `SpatialIndex`, memoized in `cache`."""
    if cache is not None and "tree" in cache:
        return cache["own_points"], cache["tree"]
    tree = plate.get_node_kdtree()
    own_points = tree.data if tree is not None else plate.all_points_and_elevation()[0]
    if cache is not None:
        cache["own_points"], cache["tree"] = own_points, tree
    return own_points, tree


def _cached_fault_trace(fault: Fault, plate: Plate, cache: dict | None) -> np.ndarray:
    """World polyline for `fault`, reusing freshly generated boundary traces inside `update_faults`."""
    if cache is not None and cache.get("fresh_boundary_traces") and fault.boundary and fault.world_polyline is not None:
        return fault.world_polyline
    return fault_world_points(fault, plate)


def _batched_affected_nodes(
    tree: SpatialIndex, traces: list[np.ndarray], reach_rad: float
) -> tuple[np.ndarray, np.ndarray, list[tuple[int, int]]]:
    """Run one batched CSR radius query across all fault trace points on a plate."""
    spans: list[tuple[int, int]] = []
    offset = 0
    for fault_trace in traces:
        end = offset + len(fault_trace)
        spans.append((offset, end))
        offset = end
    if offset == 0:
        empty = np.zeros(0, dtype=np.int64)
        return np.zeros(1, dtype=np.int64), empty, spans
    indptr, indices = tree.query_ball_point_csr(np.vstack(traces), reach_rad)
    return indptr, indices, spans


def _iter_affected_faults(
    plate: Plate,
    tree: SpatialIndex,
    own_points: np.ndarray,
    active: list[Fault],
    reach_rad: float,
    cache: dict | None,
):
    """Yield `(fault, trace, dip_dir_world, affected_idx, affected_pts)` via one batched CSR query."""
    traces = [_cached_fault_trace(f, plate, cache) for f in active]
    dip_dirs_world = geometry.to_world(plate.frame, np.stack([f.dip_dir_local for f in active]))
    indptr, indices, spans = _batched_affected_nodes(tree, traces, reach_rad)
    for fault, fault_trace, dip_dir_world, (start, end) in zip(active, traces, dip_dirs_world, spans, strict=True):
        raw = indices[indptr[start] : indptr[end]]
        if not len(raw):
            continue
        affected = np.unique(raw)
        yield fault, fault_trace, dip_dir_world, affected, own_points[affected]


def _place_extensive_headroom(
    arr: np.ndarray,
    areas: np.ndarray,
    masks: tuple[np.ndarray, ...],
    upper: np.ndarray,
    residual: float,
) -> None:
    for mask in masks:
        if residual <= 0.0:
            break
        headroom = np.maximum(upper[mask] - arr[mask], 0.0)
        if not np.all(np.isfinite(headroom)):
            area_sum = float(np.sum(areas[mask]))
            if area_sum > 0.0:
                arr[mask] += residual / area_sum
                residual = 0.0
            continue
        cap_vol = float(np.dot(headroom, areas[mask]))
        if cap_vol > 0.0:
            take = min(residual, cap_vol)
            arr[mask] += headroom * (take / cap_vol)
            residual -= take


def _remove_extensive_excess(
    arr: np.ndarray,
    areas: np.ndarray,
    masks: tuple[np.ndarray, ...],
    lower: np.ndarray,
    excess: float,
) -> None:
    for mask in masks:
        if excess <= 0.0:
            break
        room = np.maximum(arr[mask] - lower[mask], 0.0)
        if not np.all(np.isfinite(room)):
            area_sum = float(np.sum(areas[mask]))
            if area_sum > 0.0:
                arr[mask] -= excess / area_sum
                excess = 0.0
            continue
        room_vol = float(np.dot(room, areas[mask]))
        if room_vol > 0.0:
            take = min(excess, room_vol)
            arr[mask] -= room * (take / room_vol)
            excess -= take


def _rescale_bounded_extensive(
    arr: np.ndarray,
    orig: np.ndarray,
    areas: np.ndarray,
    shifted: np.ndarray,
    lower: np.ndarray,
    upper: np.ndarray,
) -> None:
    """Rescale `arr` in place so its area-weighted volume matches `orig` while holding
    `lower <= arr <= upper`."""
    owed = float(np.dot(orig[shifted], areas[shifted]))
    arr[shifted] = np.clip(arr[shifted], lower[shifted], upper[shifted])
    placed = float(np.dot(arr[shifted], areas[shifted]))
    if placed != 0.0 and owed * placed >= 0.0:
        arr[shifted] = np.clip(arr[shifted] * (owed / placed), lower[shifted], upper[shifted])
    residual = float(np.dot(orig - arr, areas))
    if residual > 0.0:
        _place_extensive_headroom(arr, areas, (shifted & (arr > lower), shifted), upper, residual)
    elif residual < 0.0:
        _remove_extensive_excess(arr, areas, (shifted,), lower, -residual)


def _conserve_sheared_extensive_fields(
    plate: Plate,
    originals: dict[str, np.ndarray],
    overrides: dict[str, np.ndarray],
    shifted: np.ndarray,
    areas: np.ndarray,
    zones: list[np.ndarray],
    source: np.ndarray,
) -> float:
    """Rescale every `RemapClass.EXTENSIVE` field after nearest-upstream shear copy so
    area-integrated volumes are conserved and column-share invariants hold (issue #299).

    The buoyant-crust pair is restored within each of `zones` (see `_shear_zones`), with
    `source` the node each displaced node copied from. Returns the plateau volume no zone
    could hold (issue #838)."""
    n = len(areas)
    zeros = np.zeros(n, dtype=float)
    inf = np.full(n, np.inf, dtype=float)

    gravity = float(getattr(plate, "surface_gravity_m_s2", lithosphere.GRAVITY_M_S2))
    max_hc = lithosphere.max_crustal_thickness_m(gravity)
    max_hm = lithosphere.max_mantle_lithosphere_thickness_m(gravity)
    pre_scale_hc = overrides["crustal_thickness_m"][shifted].copy()
    pre_scale_hm = overrides["mantle_lithosphere_thickness_m"][shifted].copy()

    _rescale_bounded_extensive(
        overrides["crustal_thickness_m"],
        originals["crustal_thickness_m"],
        areas,
        shifted,
        np.full(n, lithosphere.MIN_CRUSTAL_THICKNESS_M),
        np.full(n, max_hc),
    )
    _rescale_bounded_extensive(
        overrides["mantle_lithosphere_thickness_m"],
        originals["mantle_lithosphere_thickness_m"],
        areas,
        shifted,
        np.full(n, lithosphere.MIN_MANTLE_LITHOSPHERE_THICKNESS_M),
        np.full(n, max_hm),
    )

    rho = lithosphere.node_crust_density(overrides["crust_type_code"][shifted], plate.crust_type)
    max_z = lithosphere.max_elevation_m(gravity)
    old_iso = lithosphere.isostatic_elevation(
        pre_scale_hc, pre_scale_hm, rho, max_elevation_m=max_z,
    )
    new_iso = lithosphere.isostatic_elevation(
        overrides["crustal_thickness_m"][shifted],
        overrides["mantle_lithosphere_thickness_m"][shifted],
        rho,
        max_elevation_m=max_z,
    )
    overrides["elevation"][shifted] += new_iso - old_iso
    hc = overrides["crustal_thickness_m"]
    is_continental = effective_is_continental_from_codes(
        overrides["crust_type_code"], plate.crust_type == "continental"
    )
    craton_upper = np.where(is_continental, hc, 0.0)
    plateau_upper = np.where(
        is_continental, 0.0, np.maximum(hc - lithosphere.REFERENCE_HC_OCEANIC_M, 0.0)
    )

    for name, upper in (
        ("continental_material_m", hc),
        ("craton_crust_m", craton_upper),
        ("mobile_cover_m", hc),
        ("restite_m", hc),
    ):
        _rescale_bounded_extensive(overrides[name], originals[name], areas, shifted, zeros, upper)

    cover_cont_upper = np.minimum(overrides["mobile_cover_m"], overrides["continental_material_m"])
    _rescale_bounded_extensive(
        overrides["mobile_cover_continental_m"],
        originals["mobile_cover_continental_m"],
        areas,
        shifted,
        zeros,
        cover_cont_upper,
    )

    handled = {
        "crustal_thickness_m",
        "mantle_lithosphere_thickness_m",
        "continental_material_m",
        "craton_crust_m",
        "mobile_cover_m",
        "mobile_cover_continental_m",
        "restite_m",
        "plateau_crust_m",
        "buoyant_crust_time_m_yr",
    }
    for name, spec in SURFACE_FIELDS.items():
        if spec.remap_class == RemapClass.EXTENSIVE and name not in handled:
            _rescale_bounded_extensive(overrides[name], originals[name], areas, shifted, zeros, inf)
    local = np.full(n, -1, dtype=np.int64)  # node -> index within its zone; zones are disjoint
    for zone in zones:
        local[zone] = np.arange(len(zone))
    clipped = sum(
        _restore_sheared_buoyant(originals, overrides, areas, zone, local, source, plateau_upper) for zone in zones
    )

    valid_formed = originals["craton_formed_years"] != CRATON_UNFORMED_YEARS
    fallback_formed = (
        float(np.min(originals["craton_formed_years"][valid_formed]))
        if np.any(valid_formed)
        else CRATON_UNFORMED_YEARS
    )
    formed = np.where(
        overrides["craton_formed_years"] != CRATON_UNFORMED_YEARS,
        overrides["craton_formed_years"],
        fallback_formed,
    )
    overrides["craton_formed_years"] = np.where(
        overrides["craton_crust_m"] > 0.0, formed, CRATON_UNFORMED_YEARS
    )
    cratons.keep_belts_off_cratons(overrides)
    return clipped


def _restore_sheared_buoyant(
    originals: dict[str, np.ndarray],
    overrides: dict[str, np.ndarray],
    areas: np.ndarray,
    zone: np.ndarray,
    local: np.ndarray,
    source: np.ndarray,
    plateau_upper: np.ndarray,
) -> float:
    """Restore one shear zone's plateau crust under its new column bounds, its emplacement
    moment following the same material (issue #838). Returns the volume that didn't fit."""
    plateau = overrides["plateau_crust_m"][zone]
    moment = overrides["buoyant_crust_time_m_yr"][zone]
    original = originals["plateau_crust_m"][zone]
    original_moment = originals["buoyant_crust_time_m_yr"][zone]
    if not (np.any(plateau) or np.any(moment) or np.any(original) or np.any(original_moment)):
        return 0.0
    area = areas[zone]
    _rescale_bounded_extensive(
        plateau, original, area, np.ones(len(zone), dtype=bool), np.zeros(len(zone)), plateau_upper[zone]
    )
    # A sampled source is in this zone (`_shear_zones` joins them) or was never displaced (-1).
    supply = original * area
    moved_moment, unplaced, _ = terranes.allocate_buoyant_moment(
        supply, original_moment * area, plateau * area, local[source[zone]]
    )
    overrides["plateau_crust_m"][zone] = plateau
    overrides["buoyant_crust_time_m_yr"][zone] = moved_moment / area
    return unplaced if unplaced > 1e-12 * float(supply.sum()) else 0.0


def _shear_zones(shifted: np.ndarray, source: np.ndarray, moves: list[np.ndarray]) -> list[np.ndarray]:
    """Local groups of displaced nodes: one fault's displaced footprint, joined to any
    other that shares a node with it or that it samples from. Buoyant crust is restored
    within a group, so it can't jump between unrelated faults (issue #838)."""
    members = np.flatnonzero(shifted)
    local = np.full(len(shifted), -1, dtype=np.int64)
    local[members] = np.arange(len(members))
    links = [np.column_stack([np.full(len(move), local[move[0]]), local[move]]) for move in moves]
    sampled = members[shifted[source[members]]]
    links.append(np.column_stack([local[sampled], local[source[sampled]]]))
    groups = terranes.group_patches(len(members), np.concatenate(links), np.ones(len(members), dtype=bool))
    return [members[group] for group in groups]


def _apply_plate_fault_shear(world: FaultsHost, plate: Plate, years_myr: float, _cache: dict | None = None) -> None:
    """Physically displace crust across an active strike-slip trace -- a river valley or
    ridge crest straddling the fault should end up offset along-strike by
    `cumulative_offset_m`, the visually recognisable thing about a real transform like the
    San Andreas (see GitHub issue #125 item 2). A node's plate-local position is fixed once
    it exists -- nodes themselves never move -- so this advects the
    *field values* instead: every node within `MAX_FAULT_REACH_KM` of an active strike-slip
    trace is overwritten with whatever this plate's own crust held one step's worth of
    along-strike slip upstream of it, nearest-neighbour sampled from this same step's
    snapshot (a semi-Lagrangian backward trace over an irregular node cloud -- the same
    technique `fluid_dynamics_healpix.semi_lagrangian_advect` uses for air temperature on
    the HEALPix grid). `taper` (1 at the trace, 0 at the reach) scales the slip distance itself, so at
    the outer edge the upstream sample point collapses back onto the node and every field
    -- every `surface_fields.SURFACE_FIELDS` field, categorical/bool
    fields included -- is an exact no-op with no type-specific blending needed.

    Side of the trace comes from the fault's own `dip_dir_local` (already computed at spawn
    for every kind, just otherwise idle for strike-slip -- see `Fault`'s docstring);
    `strike_sense` (otherwise only the restraining/releasing relief-magnitude bend) doubles
    as an arbitrary but per-fault-consistent left/right-lateral handedness, so the two sides
    of a trace always slip in opposite directions. Runs unconditionally like
    `_apply_plate_fault_relief` -- an additive layer regardless of
    `World.fault_deformation_mode`, only `reach_scale`-widened in "fault"/"both" mode.

    Sharing the field registry wholesale (rather than cherry-picking "terrain" fields) means a
    node's silt/coal/mineral deposit -- normally monotonically non-decreasing over that
    node's own history -- can drop if sheared-in crust from across the fault happened to
    carry less: correct once you read it as "this is different material now" (the
    alternative -- a hand-picked field subset -- is exactly what once silently dropped
    is_volcano/volcano_active_years_remaining)."""
    plate_active = _cache.get("active_faults") if _cache is not None else None
    if plate_active is None:
        active = [
            f for f in _all_faults(world)
            if f.plate_id == plate.plate_id and f.active and f.kind == _KIND_STRIKE_SLIP
        ]
    else:
        active = [f for f in plate_active if f.kind == _KIND_STRIKE_SLIP]
    if not active:
        return
    own_points, tree = _own_points_and_tree(plate, _cache)
    if len(own_points) == 0:
        return
    _, reach_scale = _relief_mode_scales(world)
    radius_km = planet.radius_km(world)
    reach_rad = reach_scale * MAX_FAULT_REACH_KM / radius_km

    field_names = tuple(SURFACE_FIELDS)
    originals = {name: plate.collect(name) for name in field_names}
    overrides = {name: arr.copy() for name, arr in originals.items()}
    shifted = np.zeros(len(own_points), dtype=bool)
    source = np.full(len(own_points), -1, dtype=np.int64)
    moves: list[np.ndarray] = []

    for fault, fault_trace, dip_dir_world, affected, pts in _iter_affected_faults(
        plate, tree, own_points, active, reach_rad, _cache
    ):
        slip_rad = (fault.slip_rate_m_per_myr * years_myr / 1000.0
                    / radius_km)
        moved, upstream = _faults_rust.shear_backtrace(pts, fault_trace, dip_dir_world, reach_rad, slip_rad, fault.strike_sense)
        if not len(moved):
            continue
        _, source_idx = tree.query(upstream, workers=query_workers(len(upstream)))

        idx_dest = affected[moved]
        actually_moved = source_idx != idx_dest
        if not np.any(actually_moved):
            continue
        dest_moved = idx_dest[actually_moved]
        src_moved = source_idx[actually_moved]
        for name in field_names:
            overrides[name][dest_moved] = originals[name][src_moved]
        shifted[dest_moved] = True
        source[dest_moved] = src_moved
        moves.append(dest_moved)

    if np.any(shifted):
        # A nearest-upstream copy across unequal cells conserves no extensive field on its own
        # (issue #299); rescale extensive fields over the sheared set so volumes and ledgers
        # stay closed.
        areas = plate.accounting_areas_m2(line_spacing_rad(world.node_density))
        buoyant = any(
            np.any(fields[name][shifted])
            for fields in (originals, overrides)
            for name in ("plateau_crust_m", "buoyant_crust_time_m_yr")
        )
        zones = _shear_zones(shifted, source, moves) if buoyant else []
        clipped = _conserve_sheared_extensive_fields(plate, originals, overrides, shifted, areas, zones, source)
        _book_buoyant_clip(world, "fault_shear", clipped)
        plate.set_fields_on_plate(**overrides)
        change = float(np.dot(originals["mobile_cover_m"] - overrides["mobile_cover_m"], areas))
        mobile_cover.record(world, "fault_advection_m3", change)


def _book_buoyant_clip(world: FaultsHost, phase: str, volume_m3: float) -> None:
    """Book plateau crust a fault had no column room for. The writer has to: it has already
    removed the volume, so no later audit can see it (issue #838). Only plume heads lay
    down plateau crust (see `terranes.live_volumes_m3`)."""
    if volume_m3 > 0.0:
        terranes.record_clipped_by_phase(terranes.ensure_ledger(world), "plume_head", phase, volume_m3)


@dataclass
class _BuoyantRelief:
    """A plate's buoyant-crust pair while fault relief moves its crust (issue #838).

    Plateau crust is a share of oceanic excess, so relief moves only what a donor's thinner
    column can no longer hold, into the headroom of the receivers it thickens, within the same raw
    crust-type code the solver balances. `clipped_m3` totals what had nowhere to go."""

    plateau: np.ndarray
    moment: np.ndarray
    kinds: np.ndarray
    continental: np.ndarray
    areas: np.ndarray
    clipped_m3: float = 0.0

    @classmethod
    def of(cls, plate: Plate, kinds: np.ndarray, areas: np.ndarray) -> "_BuoyantRelief | None":
        plateau = plate.collect("plateau_crust_m").copy()
        if not np.any(plateau):
            return None
        continental = effective_is_continental_from_codes(kinds, plate.crust_type == "continental")
        return cls(plateau, plate.collect("buoyant_crust_time_m_yr").copy(), kinds, continental, areas)

    def follow(self, affected: np.ndarray, hc_before: np.ndarray, hc_after: np.ndarray) -> None:
        excess = np.maximum(hc_after - lithosphere.REFERENCE_HC_OCEANIC_M, 0.0)
        capacity = np.where(self.continental[affected], 0.0, excess)
        for kind in np.unique(self.kinds[affected]):
            group = self.kinds[affected] == kind
            donor = group & (hc_after < hc_before)
            receiver = group & (hc_after > hc_before)
            self._move(affected[donor], capacity[donor], affected[receiver], capacity[receiver])

    def _move(self, donors, donor_capacity, receivers, receiver_capacity) -> None:
        over = np.maximum(self.plateau[donors] - donor_capacity, 0.0)
        lost = np.divide(over, self.plateau[donors], out=np.zeros(len(over)), where=over > 0.0)
        moved_moment = self.moment[donors] * lost
        volume = float(over @ self.areas[donors])
        if volume <= 0.0:
            return
        moment = float(moved_moment @ self.areas[donors])
        self.plateau[donors] -= over
        self.moment[donors] -= moved_moment
        room = np.maximum(receiver_capacity - self.plateau[receivers], 0.0)
        room_m3 = float(room @ self.areas[receivers])
        placed = min(volume, room_m3)
        if placed > 0.0:
            given = room * (placed / room_m3)
            self.plateau[receivers] += given
            self.moment[receivers] += given * (moment / volume)
        unplaced = volume - placed
        if unplaced > 1e-12 * volume:  # not the rounding of a transfer that fit
            self.clipped_m3 += unplaced


def _apply_plate_fault_relief(world: FaultsHost, plate: Plate, years_myr: float, _cache: dict | None = None) -> None:
    plate_active = _cache.get("active_faults") if _cache is not None else None
    if plate_active is None:
        active = [
            f for f in _all_faults(world)
            if f.plate_id == plate.plate_id and f.active and f.kind != _KIND_REVERSE
        ]
    else:
        # Reverse shortening is already placed by deform(); skip before gathering arrays or trees.
        active = [f for f in plate_active if f.kind != _KIND_REVERSE]
    if not active:
        return
    own_points, tree = _own_points_and_tree(plate, _cache)
    if len(own_points) == 0:
        return
    rate_scale, reach_scale = _relief_mode_scales(world)
    radius_km = planet.radius_km(world)
    reach_rad = reach_scale * MAX_FAULT_REACH_KM / radius_km
    gravity = float(getattr(plate, "surface_gravity_m_s2", lithosphere.GRAVITY_M_S2))
    max_hc = lithosphere.max_crustal_thickness_m(gravity)
    max_z = lithosphere.max_elevation_m(gravity)

    # Work in crustal thickness, on the fixed post-deform node layout. A fault may
    # redistribute a column, but cannot add a second shortening increment.
    hc = plate.collect("crustal_thickness_m").copy()
    hm = plate.collect("mantle_lithosphere_thickness_m")
    crust_type = plate.collect("crust_type_code")
    rho = lithosphere.node_crust_density(crust_type, plate.crust_type)
    original_hc = hc.copy()
    # The transfer is balanced in volume, not thickness, since cells' areas differ, and each
    # donor's continental material goes with the crust it gives up, as in
    # `orogeny.relax_orogens`. Leaving it behind put the donor's tracer above its Hc, which
    # erosion then clipped away unbooked (issue #276). The mobile cover stays on top.
    areas = plate.accounting_areas_m2(line_spacing_rad(world.node_density))
    material = plate.collect("continental_material_m")
    buoyant = _BuoyantRelief.of(plate, crust_type, areas)
    reason = np.zeros(len(own_points), dtype=float)

    for fault, fault_trace, dip_dir_world, affected, pts in _iter_affected_faults(
        plate, tree, own_points, active, reach_rad, _cache
    ):
        # Brute-force nearest-trace-point distance, not a cKDTree: a fault's own trace is
        # hard-capped at FAULT_NODES_MIN..FAULT_NODES_MAX (4..14) points (see _build_fault),
        # and this runs once per active fault per plate per step (100+ faults/plate is
        # ordinary) -- building a tree over a handful of points every time was pure
        # overhead, never a real algorithmic win. Identical result to
        # `cKDTree(trace).query(pts)`'s single nearest-neighbour distance.
        d, _ = _faults_rust.nearest_trace(pts, fault_trace)
        slip_norm = float(np.clip(fault.slip_rate_m_per_myr / SLIP_RATE_REF_M_PER_MYR, 0.2, 3.0))
        fault_scale = BOUNDARY_FAULT_RELIEF_SCALE if fault.boundary else 1.0
        if fault.kind == _KIND_NORMAL:
            positive, negative, bend = -NORMAL_THROW_M_PER_MYR, NORMAL_SHOULDER_UPLIFT_M_PER_MYR, 1.0
        else:
            sign = 1.0 if fault.strike_sense >= 0 else -1.0
            positive, negative, bend = sign, -sign, STRIKE_SLIP_BEND_M_PER_MYR
        contrib = _faults_rust.relief_contrib(
            pts, d, fault_trace[len(fault_trace) // 2], dip_dir_world,
            reach=reach_rad, slip_norm=slip_norm, years_myr=years_myr, rate_scale=rate_scale,
            fault_scale=fault_scale, positive=positive, negative=negative, bend=bend,
        )

        # Solve the requested isostatic thickness change, then match actual donor
        # supply and recipient headroom by crust type. Sequential updates share the
        # same arrays, so overlapping faults cannot spend a column twice.
        equilibrium = lithosphere.isostatic_elevation(
            hc[affected], hm[affected], rho[affected], max_elevation_m=max_z,
        )
        target = lithosphere.crustal_thickness_for_elevation(equilibrium + contrib, hm[affected], rho[affected])
        requested = target - hc[affected]
        before = hc[affected]
        hc[affected], material[affected] = _faults_rust.relief_transfer(
            hc[affected], material[affected], areas[affected], crust_type[affected], requested,
            lithosphere.MIN_CRUSTAL_THICKNESS_M, max_hc,
        )
        if buoyant is not None:
            buoyant.follow(affected, before, hc[affected])
        reason[affected] = _KIND_REASON[fault.kind]

    if buoyant is not None:
        _book_buoyant_clip(world, "fault_relief", buoyant.clipped_m3)
        # Before the early return: opposing faults can cancel in Hc but not in the tracers.
        plate.set_fields_on_plate(plateau_crust_m=buoyant.plateau, buoyant_crust_time_m_yr=buoyant.moment)
    if not np.any(hc != original_hc):
        return

    elevation = plate.collect("elevation")
    gravity = float(getattr(plate, "surface_gravity_m_s2", lithosphere.GRAVITY_M_S2))
    max_z = lithosphere.max_elevation_m(gravity)
    old_equilibrium = lithosphere.isostatic_elevation(original_hc, hm, rho, max_elevation_m=max_z)
    new_equilibrium = lithosphere.isostatic_elevation(hc, hm, rho, max_elevation_m=max_z)
    new_elevation = np.clip(
        elevation + new_equilibrium - old_equilibrium,
        lithosphere.MIN_ELEVATION_M,
        max_z,
    )
    moved = np.abs(new_elevation - elevation) >= ELEV_CHANGE_MIN_DELTA_M
    old_reason = plate.collect("elev_change_reason")
    new_reason = np.where(moved & (reason > 0), reason, old_reason)
    plate.set_fields_on_plate(
        elevation=new_elevation,
        crustal_thickness_m=hc,
        elev_change_reason=new_reason,
        continental_material_m=material,
        # Refractory restite stays at the base; only a column thinned below it loses some.
        restite_m=np.minimum(plate.collect("restite_m"), hc),
    )


# --------------------------------------------------------------------------- earthquakes


def _earthquake_magnitude(length_km: float, slip_rate_m_per_myr: float, born_in_overlap: bool, jitter: float) -> float:
    """Moment magnitude from trace length and slip rate (see QUAKE_MW_* constants), plus an
    overlap bonus and a per-event jitter."""
    return _faults_rust.quake_magnitude(
        length_km, slip_rate_m_per_myr, born_in_overlap, jitter,
        base=QUAKE_MW_BASE, length_coefficient=QUAKE_MW_LENGTH_COEFF,
        slip_coefficient=QUAKE_MW_SLIP_COEFF, overlap_bonus=OVERLAP_QUAKE_MW_BONUS,
        lower=QUAKE_MW_MIN, upper=QUAKE_MW_MAX,
    )


def _generate_earthquakes(world: FaultsHost, years_myr: float) -> None:
    """One characteristic `Earthquake` per active fault that accumulated at least
    `MIN_STEP_SLIP_FOR_QUAKE_M` of slip this step (a real active fault ruptures thousands of
    times per Myr -- one representative event per step is all we keep). Epicentre is a node
    drawn along the trace; magnitude from length + slip + an overlap bonus + a small jitter.
    Deterministic per `(seed, round(elapsed_years), fault_id, _QUAKE_SEED_TAG)` so a replayed
    session produces identical earthquakes."""
    by_id = plate_by_id(world)

    def build_quake(fault: Fault, rng: np.random.Generator) -> Earthquake | None:
        plate = by_id.get(fault.plate_id)
        if plate is None:
            return None
        trace = fault.world_polyline
        if trace is None or len(trace) == 0:
            trace = fault_world_points(fault, plate)
        length_km = _polyline_length_km_world(trace, fault.planet_radius_km)
        magnitude = _earthquake_magnitude(
            length_km, fault.slip_rate_m_per_myr, fault.born_in_overlap,
            float(rng.uniform(-QUAKE_MW_JITTER, QUAKE_MW_JITTER)),
        )
        epicenter = trace[int(rng.integers(len(trace)))]
        epicenter = epicenter / max(float(np.linalg.norm(epicenter)), 1e-12)
        return Earthquake(
            earthquake_id=-1,  # assigned when actually retained, below
            fault_id=fault.fault_id,
            plate_id=fault.plate_id,
            kind=fault.kind,
            epicenter_world=epicenter,
            magnitude=magnitude,
            slip_m=fault.slip_rate_m_per_myr * years_myr,
            birth_years=world.elapsed_years,
        )

    elapsed_round = round(world.elapsed_years)
    step_quakes: list[Earthquake] = []
    for fault in world.faults:
        if not fault.active or fault.slip_rate_m_per_myr * years_myr < MIN_STEP_SLIP_FOR_QUAKE_M:
            continue
        # `fault_id` is a stable monotonic counter for intraplate faults -> replay-identical.
        q = build_quake(fault, np.random.default_rng((world.seed, elapsed_round, fault.fault_id, _QUAKE_SEED_TAG)))
        if q is not None:
            step_quakes.append(q)

    # Boundary faults are regenerated (and re-id'd) every step, so key the RNG off the trace
    # midpoint's quantized position instead -- stable across a replay since generation is
    # deterministic. They are numerous, so keep only the largest per step.
    boundary_quakes: list[Earthquake] = []
    for fault in world.boundary_faults:
        if not fault.active or fault.slip_rate_m_per_myr * years_myr < MIN_STEP_SLIP_FOR_QUAKE_M:
            continue
        poly = fault.world_polyline
        if poly is None or len(poly) == 0:
            continue
        mid = poly[len(poly) // 2]
        key = (
            abs(int(round(float(mid[0]) * 1000.0)))
            + abs(int(round(float(mid[1]) * 1000.0)))
            + abs(int(round(float(mid[2]) * 1000.0)))
        )
        q = build_quake(fault, np.random.default_rng((world.seed, elapsed_round, _QUAKE_SEED_TAG, key)))
        if q is not None:
            boundary_quakes.append(q)
    boundary_quakes.sort(key=lambda q: q.magnitude, reverse=True)
    step_quakes.extend(boundary_quakes[:BOUNDARY_FAULT_MAX_QUAKES_PER_STEP])

    for quake in step_quakes:
        quake.earthquake_id = world.next_earthquake_id
        world.next_earthquake_id += 1
        world.earthquakes.append(quake)

    # One console line per step at most: the step's largest, if it's a major event.
    if step_quakes:
        biggest = max(step_quakes, key=lambda q: q.magnitude)
        if biggest.magnitude >= EARTHQUAKE_LOG_MIN_MW:
            world.log_event(
                f"M{biggest.magnitude:.1f} earthquake on fault #{biggest.fault_id} "
                f"({_KIND_LABEL[biggest.kind]}) on plate {biggest.plate_id}"
            )


# --------------------------------------------------------------------------- ice unloading


def unloading_coulomb_stress_pa(kind: str, dip_deg: float, vertical_stress_change_pa: np.ndarray) -> np.ndarray:
    """Coulomb failure stress change (Pa, > 0 promotes slip) that a change in vertical load
    resolves onto a fault of this regime and dip -- see the comment above
    COULOMB_EFFECTIVE_FRICTION.
    Compression is positive, so unloading is a negative `vertical_stress_change_pa`. The
    horizontal stress changes by ICE_LOAD_HORIZONTAL_STRESS_RATIO of the vertical one. A
    normal fault slips under sigma_v - sigma_h, a reverse fault under sigma_h - sigma_v, and a
    strike-slip fault's horizontal shear doesn't change with an isotropic horizontal stress
    change, so only its clamping does."""
    dsv = np.asarray(vertical_stress_change_pa, dtype=float)
    k = ICE_LOAD_HORIZONTAL_STRESS_RATIO
    dip = np.radians(dip_deg)
    s, c = np.sin(dip), np.cos(dip)
    sense = {_KIND_NORMAL: 1.0, _KIND_REVERSE: -1.0}.get(kind, 0.0)
    return _faults_rust.unloading_stress(dsv, sense, k, s, c, COULOMB_EFFECTIVE_FRICTION)


def _moment_magnitude(rupture_length_m: float, slip_m: float) -> float:
    """Mw from M0 = G * L * W * slip, with W the seismogenic width (or L, if shorter)."""
    return _faults_rust.moment_magnitude(
        rupture_length_m, slip_m, SEISMOGENIC_WIDTH_M, CRUST_SHEAR_MODULUS_PA,
        QUAKE_MW_MIN, QUAKE_MW_MAX,
    )


def trigger_unloading_earthquakes(
    world: FaultsHost, points: np.ndarray, ice_load_change_pa: np.ndarray | None, years: float
) -> list[Earthquake]:
    """Ruptures set off this step by ice coming off the crust (issue #275 phase 5). Every
    fault, active or an inactive scar, reads the load change at the column under each trace
    node and resolves it to a Coulomb stress change (`unloading_coulomb_stress_pa`). Trace
    nodes at or past UNLOADING_TRIGGER_STRESS_PA rupture together: the rupture length is that
    share of the trace, the slip releases their mean stress change over the seismogenic width,
    and the epicentre is the most-stressed node. The UNLOADING_MAX_QUAKES_PER_STEP largest are
    appended to `World.earthquakes` (tagged TRIGGER_ICE_UNLOADING). An intraplate fault also adds
    the slip to its `cumulative_offset_m` -- a record only, read by the API, not by relief;
    a boundary fault is rebuilt next step, so it keeps none.

    Called from world.step_world right after erosion (so only when climate is simulated), with
    that step's `ErosionResult.points` / `ice_load_change_pa`. Erosion has already run, so these
    quakes feed the *next* step's seismic-erosion burst, while `_generate_earthquakes`' quakes
    feed this step's. They're stamped with the step's start time, `years` before
    `world.elapsed_years`, the same as `_generate_earthquakes` (which runs before the clock
    advances). Deterministic: no random draws."""
    if ice_load_change_pa is None or len(points) == 0 or not np.any(ice_load_change_pa < 0.0):
        return []
    all_faults = _all_faults(world)
    if not all_faults:
        return []
    by_id = plate_by_id(world)
    tree = cached_node_position_tree(world, points)
    # A trace node reads the column it sits in; past a node spacing it's off the node cloud.
    # (The tree measures chord length on the unit sphere, equal to the angle at this scale.)
    max_reach = line_spacing_rad(world.node_density)

    fault_traces: list[tuple[Fault, np.ndarray]] = []
    trace_offsets: list[int] = [0]
    for fault in all_faults:
        plate = by_id.get(fault.plate_id)
        if plate is None:
            continue
        trace = geometry.normalize(fault_world_points(fault, plate))
        fault_traces.append((fault, trace))
        trace_offsets.append(trace_offsets[-1] + len(trace))
    if not fault_traces:
        return []
    # Batch all fault traces into one native query instead of one Python->Rust call per fault.
    all_trace_points = np.concatenate([trace for _, trace in fault_traces], axis=0)
    _, all_idx = tree.query(all_trace_points, distance_upper_bound=max_reach)

    candidates: list[tuple[Fault, Earthquake]] = []
    for (fault, trace), start, end in zip(fault_traces, trace_offsets[:-1], trace_offsets[1:]):
        # A miss past `max_reach` comes back as index len(points).
        idx = all_idx[start:end]
        near = idx < len(points)
        # Unloading only -- see the module constants' comment on why growing ice isn't modelled.
        load_change = np.zeros(len(trace))
        load_change[near] = np.minimum(ice_load_change_pa[idx[near]], 0.0)
        dcfs = unloading_coulomb_stress_pa(fault.kind, fault.dip_deg, load_change)
        hit = dcfs >= UNLOADING_TRIGGER_STRESS_PA
        if not np.any(hit):
            continue
        rupture_length_m = fault.length_km() * 1000.0 * float(np.mean(hit))
        released_pa = float(np.mean(dcfs[hit]))
        slip_m = released_pa * min(SEISMOGENIC_WIDTH_M, rupture_length_m) / CRUST_SHEAR_MODULUS_PA
        candidates.append((
            fault,
            Earthquake(
                earthquake_id=-1,  # assigned when retained, below
                fault_id=fault.fault_id,
                plate_id=fault.plate_id,
                kind=fault.kind,
                epicenter_world=trace[int(np.argmax(dcfs))],
                magnitude=_moment_magnitude(rupture_length_m, slip_m),
                slip_m=slip_m,
                birth_years=world.elapsed_years - years,
                trigger=TRIGGER_ICE_UNLOADING,
            ),
        ))

    candidates.sort(key=lambda fq: fq[1].magnitude, reverse=True)
    triggered: list[Earthquake] = []
    for fault, quake in candidates[:UNLOADING_MAX_QUAKES_PER_STEP]:
        if not fault.boundary:
            fault.cumulative_offset_m += quake.slip_m
        quake.earthquake_id = world.next_earthquake_id
        world.next_earthquake_id += 1
        world.earthquakes.append(quake)
        triggered.append(quake)

    if triggered and triggered[0].magnitude >= EARTHQUAKE_LOG_MIN_MW:
        biggest = triggered[0]
        world.log_event(
            f"M{biggest.magnitude:.1f} earthquake on fault #{biggest.fault_id} "
            f"({_KIND_LABEL[biggest.kind]}) on plate {biggest.plate_id}, triggered by ice unloading"
        )
    return triggered
