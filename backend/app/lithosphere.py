"""The lithospheric column state: Airy isostasy (spec section 2), and the mass/moment-of-
inertia integrals `torque.py` needs to solve for plate motion (spec section 3.1, Eq 6).

Every surface node carries two column fields (`crustal_thickness_m`/
`mantle_lithosphere_thickness_m`, see surface_fields.py) instead of an independently-set
`elevation`. `elevation` becomes a *cache*: after any mutation to Hc/Hm,
`sync_plate_elevation` below recomputes it via `isostatic_elevation` and writes it back onto
the plate, so every module downstream (render_image.py, erosion.py, hydrology.py, stats.py,
...) keeps reading `elevation`, unaware it's derived rather than primary state.
"""

from __future__ import annotations

from typing import Protocol

import numpy as np

from .elevation_lines import (
    CRUST_TYPE_CONTINENTAL,
    CRUST_TYPE_INHERIT,
    MAX_ELEVATION_M,
    MIN_ELEVATION_M,
    PLANET_RADIUS_KM,
)


class PlateColumns(Protocol):
    """The part of `plates.Plate` the column helpers below read and write. Declared here
    rather than imported, even for type checking, so this module stays a leaf: the
    affected-test selector follows type-only imports, and `plates` sits in the large
    world/climate/hydrology import cycle (#1184)."""

    crust_type: str

    def collect(self, field_name: str) -> np.ndarray: ...

    def set_fields_on_plate(self, **fields: np.ndarray) -> None: ...


PLANET_RADIUS_M = PLANET_RADIUS_KM * 1000.0
GRAVITY_M_S2 = 9.81

# Densities, Section 2.1 -- kg/m^3.
RHO_CONTINENTAL_CRUST = 2700.0
RHO_OCEANIC_CRUST = 2900.0
RHO_LITHOSPHERE_MANTLE = 3300.0
RHO_ASTHENOSPHERE = 3250.0
RHO_WATER = 1000.0
RHO_ICE = 917.0

# Reference column thicknesses (meters) new crust is seeded with -- Section 2.2's own
# worked examples ("Hc ~= 7km" oceanic, "Hc >= 50km" orogens) anchor the oceanic/continental
# crustal values directly; Hm (not given numerically in the spec) uses typical real
# lithospheric-mantle thicknesses away from any thermal/age gradient we don't model (see
# below). ~11+40=51km total oceanic lithosphere and ~35+100=135km total continental
# lithosphere are both realistic real-Earth orders of magnitude.
REFERENCE_HC_CONTINENTAL_M = 35_000.0
REFERENCE_HM_CONTINENTAL_M = 100_000.0
# An *effective* oceanic column, not the spec's bare "~7km" basaltic crust: real abyssal-plain
# isostasy also floats on a pervasive pelagic-sediment blanket (~0.5-2km) and a
# lower-density uppermost-basalt layer that a single-density Hc term can't represent
# separately. Folding those into the crustal term (and trimming the equilibrium mantle lid
# below) lands old ocean floor near ~-5.2km and freshly-generated ocean floor near ~-4.5km,
# instead of the too-deep ~-6.3km a bare 7km/60km column gives -- a ~1km gentler
# continent/ocean contrast, still unmistakably a deep ocean against a continent.
REFERENCE_HC_OCEANIC_M = 11_000.0
# The value oceanic Hm relaxes *toward* every step (see rheology.
# relax_oceanic_mantle_lithosphere / YOUNG_RIDGE_HM_M below). Trimmed from an initial
# 60km: this is already a stand-in for real open-ended sqrt(age) thickening (see below), and
# a thinner equilibrium lid keeps mature abyssal plains from isostatically over-deepening.
REFERENCE_HM_OCEANIC_M = 40_000.0
# Freshly-formed ridge crust starts thin (both crust and underlying mantle lid) and thickens
# as it cools -- see rheology.relax_oceanic_mantle_lithosphere, which relaxes every oceanic
# node's Hm toward REFERENCE_HM_OCEANIC_M each step (no age gate; there's no seafloor-age
# field to key one off).
# This is a deliberate scope simplification: real oceanic lithosphere thickens with the
# square root of age indefinitely; here it relaxes toward one fixed reference thickness
# instead of an open-ended age-dependent curve, which is enough to give young ridge crust a
# real (thin, weak, more buoyant) column distinct from old, thick, strongly slab-pulling
# crust approaching a trench, without carrying an extra unbounded age field.
YOUNG_RIDGE_HM_M = 8_000.0

MIN_CRUSTAL_THICKNESS_M = 500.0  # never let Hc integrate through zero
MIN_MANTLE_LITHOSPHERE_THICKNESS_M = 2_000.0

# Upper bounds, mirroring the floors above -- GitHub issue #161 ("Unbounded Hc/Hm growth in
# apply_convergent_deformation"): with no ceiling, a node sitting in a long-lived convergent
# regime compounds `apply_convergent_deformation`'s multiplicative thickening exponentially
# (a 626 My / 6,265-step save measured Hc up to 413,885 m and Hm up to 1,311,592 m -- more
# than an order of magnitude past anything geologically real). Real continental crust does
# not stack indefinitely either: past ~2x its reference thickness the excess lower crust /
# mantle-lithosphere root delaminates (breaks off and sinks into the asthenosphere) rather
# than continuing to pile up -- the same real process `lithosphere_plate.
# SUTURE_ACCRETION_MAX_HC_M` already caps suture-accretion overflow against, at the identical
# 2.4x-reference ratio reused here for ordinary convergent thickening so both paths agree on
# where continental crust actually maxes out. `MAX_MANTLE_LITHOSPHERE_THICKNESS_M` uses the
# same ratio against the continental Hm reference -- real cratonic mantle-lithosphere keels
# bottom out in roughly this range (~200-250 km) before a thickened root becomes gravitationally
# unstable and delaminates.
MAX_CRUSTAL_THICKNESS_M = 2.4 * REFERENCE_HC_CONTINENTAL_M
MAX_MANTLE_LITHOSPHERE_THICKNESS_M = 2.4 * REFERENCE_HM_CONTINENTAL_M
CRUST_CAP_GRAVITY_RANGE = (0.5, 2.0)


def crust_cap_gravity_scale(gravity_m_s2: float = GRAVITY_M_S2) -> float:
    """Multiplier on the crust/mantle thickness caps: clip(g_earth / g, 0.5, 2.0)."""
    lo, hi = CRUST_CAP_GRAVITY_RANGE
    return float(min(max(GRAVITY_M_S2 / float(gravity_m_s2), lo), hi))


def max_crustal_thickness_m(gravity_m_s2: float = GRAVITY_M_S2) -> float:
    return MAX_CRUSTAL_THICKNESS_M * crust_cap_gravity_scale(gravity_m_s2)


def max_mantle_lithosphere_thickness_m(gravity_m_s2: float = GRAVITY_M_S2) -> float:
    return MAX_MANTLE_LITHOSPHERE_THICKNESS_M * crust_cap_gravity_scale(gravity_m_s2)


def max_elevation_m(gravity_m_s2: float = GRAVITY_M_S2) -> float:
    """Airy elevation ceiling implied by the scaled crust/mantle caps (at least the
    historical numeric clip, so high-gravity worlds keep the same guard)."""
    cap_hc = max_crustal_thickness_m(gravity_m_s2)
    cap_hm = max_mantle_lithosphere_thickness_m(gravity_m_s2)
    airy = float(isostatic_elevation(
        np.array([cap_hc]), np.array([cap_hm]), RHO_CONTINENTAL_CRUST,
        max_elevation_m=float("inf"),
    )[0])
    return max(MAX_ELEVATION_M, airy)


def reference_thickness(crust_type: str) -> tuple[float, float]:
    """(Hc, Hm) new crust of this type starts at."""
    if crust_type == "continental":
        return REFERENCE_HC_CONTINENTAL_M, REFERENCE_HM_CONTINENTAL_M
    return REFERENCE_HC_OCEANIC_M, YOUNG_RIDGE_HM_M


def crust_density(crust_type: str) -> float:
    return RHO_CONTINENTAL_CRUST if crust_type == "continental" else RHO_OCEANIC_CRUST


def node_crust_density(crust_type_codes: np.ndarray, plate_crust_type: str) -> np.ndarray:
    """Per-node crust density, resolving the `crust_type_code` field
    (elevation_lines.CRUST_TYPE_*) against this plate's own nominal `crust_type` -- the
    array counterpart of `crust_density` above. For a plate that has never had a magma-typing
    event (every code still CRUST_TYPE_INHERIT, the overwhelming common case) this is
    identical to `np.full(n, crust_density(plate_crust_type))`, so every existing calibrated
    isostasy/inertia number is unchanged; it only actually varies node-to-node once a rift
    (lithosphere_plate.py) or a gap-fill (gaps.py) has stamped an explicit code."""
    plate_is_continental = plate_crust_type == "continental"
    is_continental = np.where(crust_type_codes == CRUST_TYPE_INHERIT, plate_is_continental, crust_type_codes == CRUST_TYPE_CONTINENTAL)
    return np.where(is_continental, RHO_CONTINENTAL_CRUST, RHO_OCEANIC_CRUST)


#  Eq. 1/2, taken completely literally (elevation measured from the asthenosphere's own
# natural buoyancy level, zero offset), puts realistic reference columns wildly above sea
# level: Hc=35km/Hm=100km continental crust computes to +4.4km, and Hc=11km/Hm=40km oceanic
# crust to about +0.6km (above water, not deep ocean). This isn't a bug in Eq.
# 1/2 -- it's the standard, expected property of a single-column isostasy formula with no
# reference datum: real geodynamic models always calibrate elevation against a reference
# column (e.g. a mid-ocean-ridge or standard continental column), never read it off as an
# absolute value the way Eq. 1/2 alone implies. ISOSTATIC_REFERENCE_OFFSET_M is exactly that
# calibration: a single constant shift chosen so the *continental* reference column
# (REFERENCE_HC/HM_CONTINENTAL_M) lands at v1's own BASE_CONTINENTAL_M-equivalent (exactly
# 200m). The *oceanic* reference column then lands around -5.2km with the aged
# REFERENCE_HM_OCEANIC_M, and around -4.5km for freshly-generated ocean floor (still on the
# thin YOUNG_RIDGE_HM_M) -- both realistic abyssal-plain depths, giving a continent-to-ocean
# contrast of ~4.7-5.4km, the same order of magnitude as real Earth's own ~4.6km average
# continent/ocean elevation difference.
ISOSTATIC_REFERENCE_OFFSET_M = -4184.615384615388


def isostatic_elevation(
    hc_m: np.ndarray, hm_m: np.ndarray, rho_c: float | np.ndarray, surface_load_kg_m2: float | np.ndarray = 0.0,
    *, max_elevation_m: float = MAX_ELEVATION_M,
) -> np.ndarray:
    """Airy isostatic elevation/bathymetry, Eq. 1/2 plus `ISOSTATIC_REFERENCE_OFFSET_M`
    (see above). `rho_c` is normally a scalar (this plate's own crust density) since a
    plate's crust type doesn't vary node-to-node -- but it broadcasts, so a caller spanning
    several plates at once (erosion.apply_erosion) can pass a per-node density array.

    The calibration offset is folded into `shifted_bracket` *before* the water-loading
    branch, not added on afterward to each branch separately -- adding it after applying
    Eq. 2's rescaling factor to the *unshifted* bracket would evaluate the two branches to
    different values at the same shifted_bracket == 0 crossing (a real discontinuity, and
    -- since the water-loaded branch's slope is steeper -- a non-monotonic kink right at sea
    level, confirmed directly as a real bug: thicker crust reading as *lower* elevation right
    across that boundary). Folding the offset in first keeps both branches equal to zero at
    the same crossing point by construction, so the whole piecewise function is continuous
    and strictly increasing in Hc everywhere, not just within either branch alone.

    `surface_load_kg_m2` is extra mass resting on the column (an ice sheet, see
    `ice_load_deflection`). It sinks the column by load / RHO_ASTHENOSPHERE, rescaled like
    any other bracket term once the column is submerged."""
    bracket = hc_m * (1.0 - rho_c / RHO_ASTHENOSPHERE) + hm_m * (1.0 - RHO_LITHOSPHERE_MANTLE / RHO_ASTHENOSPHERE)
    bracket = bracket - surface_load_kg_m2 / RHO_ASTHENOSPHERE
    shifted_bracket = bracket + ISOSTATIC_REFERENCE_OFFSET_M
    water_loaded = shifted_bracket * (RHO_ASTHENOSPHERE / (RHO_ASTHENOSPHERE - RHO_WATER))
    z = np.where(shifted_bracket <= 0.0, water_loaded, shifted_bracket)
    return np.clip(z, MIN_ELEVATION_M, max_elevation_m)


def floating_water_depth_m(bed_elevation_m: np.ndarray, sea_level_m: float, is_ocean: np.ndarray) -> np.ndarray:
    """Depth of the water ice displaces: `sea_level - bed` where seawater connected to the ocean
    stands, 0 elsewhere (#552). A pit below sea level that no ocean reaches holds no seawater
    -- hydrology treats it as an endorheic basin -- so ice in it rests on the bed instead of
    floating. This is the one flotation depth the ice solver, its calving test and the
    lithosphere's ice load all share, so they can't disagree about which ice is grounded."""
    return np.where(is_ocean, np.clip(sea_level_m - np.asarray(bed_elevation_m, dtype=float), 0.0, None), 0.0)


def grounded_ice_load_kg_m2(
    glacier_depth_m: np.ndarray, bed_elevation_m: np.ndarray, sea_level_m: float, is_ocean: np.ndarray
) -> np.ndarray:
    """Mass per unit area an ice cover adds to its column (issue #275, phase 3). On land, or in
    a basin the ocean doesn't reach (#552), it's the whole ice column. On ocean below sea level
    the ice displaces water that was already loading the bed, so only the excess over that
    water counts, and floating ice (sea ice, an ice shelf) adds nothing. `glacier_depth_m` is
    ice thickness; `bed_elevation_m` should be the bed *without* any ice depression, so the
    result doesn't feed back on its own deflection."""
    water_depth = floating_water_depth_m(bed_elevation_m, sea_level_m, is_ocean)
    return np.clip(RHO_ICE * np.clip(glacier_depth_m, 0.0, None) - RHO_WATER * water_depth, 0.0, None)


def ice_load_deflection(
    hc_m: np.ndarray, hm_m: np.ndarray, rho_c: float | np.ndarray, load_kg_m2: np.ndarray
) -> np.ndarray:
    """The (<= 0) Airy surface deflection `load_kg_m2` of ice causes on each column: the
    loaded column's `isostatic_elevation` minus the unloaded one's. Columns with no Hc
    tracking (v1/legacy, `hc_m <= 0`) take the plain dry-land response, load / rho_a.

    Elevation carries this deflection explicitly in the persistent `ice_load_deflection_m`
    field, and erosion.apply_erosion moves elevation by only the change in it each step, so
    the surface rebounds by exactly what the ice pushed down once the ice melts. Glacial
    isostatic adjustment takes ~10 kyr, far shorter than a step, so the column is taken to
    be in equilibrium with its current load."""
    load = np.asarray(load_kg_m2, dtype=float)
    columned = isostatic_elevation(hc_m, hm_m, rho_c, load) - isostatic_elevation(hc_m, hm_m, rho_c)
    return np.where(np.asarray(hc_m) > 0.0, columned, -load / RHO_ASTHENOSPHERE)


def ice_load_pa(load_kg_m2: np.ndarray, gravity_m_s2: float = GRAVITY_M_S2) -> np.ndarray:
    """Vertical normal stress (Pa) an ice load puts on the crust beneath it."""
    return np.asarray(load_kg_m2, dtype=float) * gravity_m_s2


def crustal_thickness_for_submerged_elevation(z_m: np.ndarray, hm_m: np.ndarray, rho_c: float) -> np.ndarray:
    """Inverse of `isostatic_elevation`'s water-loaded branch: the `Hc` that, with the given
    `Hm`, floats a *submerged* column at target depth `z_m` (z_m < 0). Used only by
    generation-time bathymetry shaping (bathymetry.py) to thin drowned continental crust to a
    chosen depth while keeping `elevation` a faithful readout of the column. Not valid above
    sea level (that's the un-rescaled branch -- callers here only ever pass negative z)."""
    shifted_bracket = z_m / (RHO_ASTHENOSPHERE / (RHO_ASTHENOSPHERE - RHO_WATER))
    bracket = shifted_bracket - ISOSTATIC_REFERENCE_OFFSET_M
    hm_term = hm_m * (1.0 - RHO_LITHOSPHERE_MANTLE / RHO_ASTHENOSPHERE)
    return (bracket - hm_term) / (1.0 - rho_c / RHO_ASTHENOSPHERE)


def crustal_thickness_for_elevation(z_m: np.ndarray, hm_m: np.ndarray, rho_c: float | np.ndarray) -> np.ndarray:
    """General inverse of `isostatic_elevation`: the `Hc` that, with the given `Hm`, floats a
    column at target elevation `z_m` of either sign (unlike `crustal_thickness_for_submerged_
    elevation` above, which only covers `z_m < 0`). Branch choice mirrors `isostatic_
    elevation`'s own `shifted_bracket <= 0` split -- since both branches there map
    shifted_bracket to z_m through a positive-slope identity or rescale, sign(z_m) always
    agrees with sign(shifted_bracket), so splitting on z_m here picks the same branch.

    Used by volcanism.py (GitHub issue #173) so an eruption's target elevation bump comes
    with a matching crustal_thickness_m addition, backing it the same way every other
    elevation-changing path (deform()'s tectonic uplift, erosion.py's own Airy-corrected
    term) already derives elevation from Hc/Hm rather than granting it for free."""
    hm_term = hm_m * (1.0 - RHO_LITHOSPHERE_MANTLE / RHO_ASTHENOSPHERE)
    dry_hc = (z_m - ISOSTATIC_REFERENCE_OFFSET_M - hm_term) / (1.0 - rho_c / RHO_ASTHENOSPHERE)
    wet_hc = crustal_thickness_for_submerged_elevation(z_m, hm_m, rho_c)
    return np.where(z_m <= 0.0, wet_hc, dry_hc)


def back_elevation_gain_fields(
    elevation: np.ndarray,
    crustal_thickness_m: np.ndarray,
    mantle_lithosphere_thickness_m: np.ndarray,
    crust_type_code: np.ndarray,
    plate_crust_type: str,
    gain: np.ndarray | float,
    apply_mask: np.ndarray,
    gravity_m_s2: float = GRAVITY_M_S2,
) -> tuple[np.ndarray, np.ndarray]:
    """Where `apply_mask` is set, raise `crustal_thickness_m` by whatever a real tectonic/
    magmatic process would need to isostatically support `gain` meters of *new* elevation, and
    move `elevation` by exactly that much -- issue #173's fix (originally volcanism-only, moved
    here for other Hc-backed relief processes -- issue #189).

    Anchored to the column's own current isostatic *equilibrium* (`isostatic_elevation(hc, hm,
    rho_c)`), never to raw `elevation` directly: a node can carry elevation
    `isostatic_elevation` doesn't actually back (e.g. lithosphere_plate.deform_columns'
    transform_uplift term, kept as a bare elevation delta by design -- "local relief without
    net crustal shortening"), and solving Hc from that raw value would retroactively -- and
    hugely disproportionately -- launder that unrelated drift into real crust the moment the
    node happens to erupt or slip again. Anchoring to the column's own
    equilibrium instead means a caller only ever bills its own contribution; whatever debt/
    surplus already existed passes through untouched, riding along in the
    `elevation + isostatic_delta` sum below. Nodes with no Hc tracking
    (`crustal_thickness_m` zero) keep the bare direct-elevation response. `gain` may be
    negative (e.g. a normal fault's extensional hanging-wall throw), which thins Hc the same way
    a positive gain thickens it."""
    max_hc = max_crustal_thickness_m(gravity_m_s2)
    max_z = max_elevation_m(gravity_m_s2)
    bare_elevation = np.clip(elevation + np.where(apply_mask, gain, 0.0), MIN_ELEVATION_M, max_z)
    if not np.any(apply_mask):
        return crustal_thickness_m, bare_elevation

    has_column = crustal_thickness_m > 0.0
    backed = apply_mask & has_column
    rho_c = node_crust_density(crust_type_code, plate_crust_type)
    current_equilibrium = isostatic_elevation(
        crustal_thickness_m, mantle_lithosphere_thickness_m, rho_c, max_elevation_m=max_z,
    )
    target_hc = np.clip(
        crustal_thickness_for_elevation(current_equilibrium + gain, mantle_lithosphere_thickness_m, rho_c),
        MIN_CRUSTAL_THICKNESS_M,
        max_hc,
    )
    new_crustal_thickness = np.where(backed, target_hc, crustal_thickness_m)
    isostatic_delta = (
        isostatic_elevation(
            new_crustal_thickness, mantle_lithosphere_thickness_m, rho_c, max_elevation_m=max_z,
        ) - current_equilibrium
    )
    new_elevation = np.where(
        backed,
        np.clip(elevation + isostatic_delta, MIN_ELEVATION_M, max_z),
        bare_elevation,
    )
    return new_crustal_thickness, new_elevation


def _with_ice_deflection(
    bare_elevation: np.ndarray, deflection: np.ndarray, max_elevation_m_value: float = MAX_ELEVATION_M,
) -> tuple[np.ndarray, np.ndarray]:
    """`bare_elevation` plus the stored ice-load `deflection`, clipped to the elevation
    bounds, and the deflection that clip actually let through -- stored back so a later
    meltback rebounds by exactly what was applied (see erosion._apply_ice_load)."""
    z = np.clip(bare_elevation + deflection, MIN_ELEVATION_M, max_elevation_m_value)
    return z, z - bare_elevation


def sync_plate_elevation(plate: PlateColumns) -> None:
    """Recompute elevation from Hc/Hm through the representation-neutral surface API.
    Density is per-node (`node_crust_density`, resolving each node's own `crust_type_code`
    against this plate's nominal `crust_type`) rather than one scalar for the whole plate, so
    a rift-typed or gap-filled patch whose composition genuinely differs from its plate isn't
    isostatically floated as if it were the plate's own usual crust. Keeps each node's
    current ice-load deflection (see `ice_load_deflection`), so a resync doesn't silently
    unload the ice."""
    hc = plate.collect("crustal_thickness_m")
    hm = plate.collect("mantle_lithosphere_thickness_m")
    rho_c = node_crust_density(plate.collect("crust_type_code"), plate.crust_type)
    gravity = float(getattr(plate, "surface_gravity_m_s2", GRAVITY_M_S2))
    max_z = max_elevation_m(gravity)
    z, deflection = _with_ice_deflection(
        isostatic_elevation(hc, hm, rho_c, max_elevation_m=max_z),
        plate.collect("ice_load_deflection_m"),
        max_z,
    )
    plate.set_fields_on_plate(elevation=z, ice_load_deflection_m=deflection)


def clamp_column_caps(plate: PlateColumns) -> bool:
    """Clip every node's Hc/Hm into [MIN, MAX] and shift its elevation by the isostatic change
    the clip makes, keeping whatever erosion/texture residual it carried. Each Hc/Hm writer
    applies its own caps; this is the once-per-step backstop that makes "Hc, Hm within caps"
    (docs/plate-surface-baseline.md section 3.1) hold even when one doesn't (GitHub issue
    #256). Returns whether any node changed."""
    hc = plate.collect("crustal_thickness_m")
    hm = plate.collect("mantle_lithosphere_thickness_m")
    gravity = float(getattr(plate, "surface_gravity_m_s2", GRAVITY_M_S2))
    cap_hc = max_crustal_thickness_m(gravity)
    cap_hm = max_mantle_lithosphere_thickness_m(gravity)
    new_hc = np.clip(hc, MIN_CRUSTAL_THICKNESS_M, cap_hc)
    new_hm = np.clip(hm, MIN_MANTLE_LITHOSPHERE_THICKNESS_M, cap_hm)
    changed = (new_hc != hc) | (new_hm != hm)
    if not np.any(changed):
        return False
    rho_c = node_crust_density(plate.collect("crust_type_code")[changed], plate.crust_type)
    elevation = np.array(plate.collect("elevation"), dtype=float)
    max_z = max_elevation_m(gravity)
    shift = (
        isostatic_elevation(new_hc[changed], new_hm[changed], rho_c, max_elevation_m=max_z)
        - isostatic_elevation(hc[changed], hm[changed], rho_c, max_elevation_m=max_z)
    )
    elevation[changed] = np.clip(elevation[changed] + shift, MIN_ELEVATION_M, max_z)
    plate.set_fields_on_plate(crustal_thickness_m=new_hc, mantle_lithosphere_thickness_m=new_hm, elevation=elevation)
    return True


def node_area_m2(spacing_rad: float, planet_radius_m: float = PLANET_RADIUS_M) -> float:
    """Nominal footprint area (m^2) of one terrain node at this node spacing:
    `spacing_rad^2` steradians times R^2. A quad cell's exact area (`Plate.node_areas_m2`)
    varies around this by up to ~1.4x across a cube face; this is the per-node scale for
    thresholds and for callers with no per-node area to hand."""
    return (spacing_rad * planet_radius_m) ** 2


def moment_of_inertia_tensor(
    points_xyz: np.ndarray, hc_m: np.ndarray, hm_m: np.ndarray, rho_c: float, spacing_rad: float,
    area_m2: np.ndarray | None = None, planet_radius_m: float = PLANET_RADIUS_M,
) -> np.ndarray:
    """Eq. 6's mass moment of inertia tensor, discretized as a sum over nodes rather than a
    continuum integral: I_p = sum_i sigma_i * A_i * (R^2 * I_3x3 - x_i x_i^T), where
    `sigma_i = Hc_i*rho_c + Hm_i*rho_lith_mantle` is each node's own areal mass density
    (kg/m^2) and `A_i` its physical area (`node_area_m2`).

    The spec's Eq. 6 literally integrates a bare `rho_c(phi, theta)` over dA, which is
    dimensionally inconsistent (a volumetric density integrated over an area gives mass per
    unit length, not mass) -- the physically sensible reading, used here, is the full areal
    mass density of the moving lithospheric column (crust *and* the rigid mantle lid riding
    with it), not the crust alone.

    `area_m2`, when given, is each node's exact footprint (a quad surface's cell areas) in
    place of the nominal `node_area_m2(spacing_rad)`."""
    if len(points_xyz) == 0:
        return np.zeros((3, 3))
    sigma = hc_m * rho_c + hm_m * RHO_LITHOSPHERE_MANTLE
    mass = sigma * (node_area_m2(spacing_rad, planet_radius_m) if area_m2 is None else area_m2)
    r2 = planet_radius_m**2
    eye = np.eye(3)
    # points_xyz are unit vectors (world xyz on the unit sphere); x_i x_i^T for the *physical*
    # position (R*point) is R^2 * (point point^T), matching r2*I3x3 - R^2*(point point^T).
    outer_unit = np.einsum("ni,nj->nij", points_xyz, points_xyz)
    per_node = mass[:, None, None] * r2 * (eye[None, :, :] - outer_unit)
    return per_node.sum(axis=0)


def angular_momentum(inertia_tensor: np.ndarray, omega: np.ndarray) -> np.ndarray:
    return inertia_tensor @ omega


def omega_from_angular_momentum(inertia_tensor: np.ndarray, angular_momentum_vec: np.ndarray) -> np.ndarray:
    """Solve the inertia system for angular velocity, with a damped fallback for degenerate plates."""
    try:
        return np.linalg.solve(inertia_tensor, angular_momentum_vec)
    except np.linalg.LinAlgError:
        inertia_reg = inertia_tensor + 1e-6 * np.trace(inertia_tensor) * np.eye(3)
        return np.linalg.solve(inertia_reg, angular_momentum_vec)
