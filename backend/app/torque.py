"""Plate motion loads and resistance (spec section 3): slab-pull, ridge-push, basal drag,
and collision friction are assembled into a coupled quasi-static solve. The legacy
single-plate inertial integrator remains available for targeted mechanics tests, but normal
world stepping and generation use the coupled solver rather than fitting angular motion from
the static mantle-flow field the way `mantle.fit_euler_pole` does for v1.

Unit convention, matched to the rest of this codebase (`mantle.py`'s own docstrings/
constants): `Plate.omega` is a true angular velocity in real radians/year -- radius-
independent, the same physical quantity `geometry.rotation_matrix_from_omega(omega, years)`
consumes directly, and what `mantle.flow_at` already returns (a field of tangential
"velocity" vectors evaluated at *unit*-sphere points, which are numerically identical to an
angular velocity since v = omega x r reduces to v = omega x p_unit when r = 1). The physics
in this module (slab-pull/ridge-push/basal-drag forces, moment of inertia) is expressed in
real SI units (N, kg, m, s) since that's what the force formulas in the spec are written in
-- each drag/pull term's own `c` coefficient folds in a `PLANET_RADIUS_M / SECONDS_PER_YEAR`
factor (twice, for the affine-in-omega `(b, K)` forms) at the point it crosses between the two
unit systems.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field, replace

import numpy as np

from . import cratons, geometry, mantle, planet, plates as plate_geometry, trace
from .boundary import transform_rate_threshold
from .elevation_lines import effective_is_continental_from_codes, line_spacing_rad
from . import lithosphere, rift_strength
from .plates import query_workers
from .surface_fields import SURFACE_FIELDS

from ._native import require_rust

_rust = require_rust("boundary_nearest_lists_rs")


logger = logging.getLogger(__name__)

SECONDS_PER_YEAR = 365.25 * 86400.0

# Section 3.2's own reach constants -- slab-pull/ridge-push are boundary-line integrals, so
# only nodes within a boundary-local band contribute; basal drag is a body force and applies
# to every node regardless of proximity to a boundary.
SUBDUCTION_LSINK_M = 250_000.0  # effective down-dip sunk-slab length contributing pull today
ASTHENOSPHERE_VISCOSITY_PA_S = 5e19  # within the spec's 1e19-1e21 Pa*s range
SHEAR_ZONE_THICKNESS_M = 100_000.0  # d_s, Eq. 10
# Deep-mantle viscosity the *sunk slab* shears against as it descends (`slab_drag_torque`),
# ~20x the asthenosphere value the surface plate's own base slides over -- the mantle below
# the asthenosphere is far stiffer. The spec's Eq. 8 gives slab *pull* but no matching
# resistance, so on its own it drives every subducting oceanic plate straight past
# MAX_PLATE_RATE and `clamp_rate` then pins them all there -- the "every oceanic plate railed
# at MAX" reading the overlapAge / long-run plate-geometry investigations kept seeing. A real
# slab's descent is resisted mostly by exactly this viscous coupling to the surrounding
# mantle, not by basal drag on the trailing surface plate; adding it back lets oceanic plate
# speed self-regulate (the faster a plate converges, the harder the mantle resists its slab)
# rather than everything sitting on the clamp. Within the spec's own 1e19-1e21 Pa*s bracket.
SLAB_MANTLE_VISCOSITY_PA_S = 1e21
# Typical old-ocean-floor depth ridge relief is measured against -- the isostatic elevation
# of oceanic crust already at its own reference thickness (lithosphere.REFERENCE_HC/HM_
# OCEANIC_M), so this tracks ISOSTATIC_REFERENCE_OFFSET_M automatically rather than
# hardcoding a second, driftable copy of the same number.
ABYSSAL_PLAIN_REFERENCE_ELEVATION_M = float(
    lithosphere.isostatic_elevation(
        np.array([lithosphere.REFERENCE_HC_OCEANIC_M]), np.array([lithosphere.REFERENCE_HM_OCEANIC_M]), lithosphere.RHO_OCEANIC_CRUST
    )[0]
)

# Contact drag (RFC 0008 solution 0, #399): collision resistance as a force per unit trench
# length. Copley, Avouac & Royer (2010) balance India's motion after the collision against
# ~5e12 N/m from the thickening Himalaya-Tibet, at ~4 cm/yr of convergence. The drag is linear
# in relative velocity, converted to per-node traction by the shared front-length weight, so a
# fully braked contact (factor 1, see `contact_drag_pa_s_per_m`) at the reference rate resists
# with CONTACT_RESISTANCE_N_PER_M per represented boundary metre. It
# replaces a 5e7 reference *stress* that multiplied the velocity in m/s, as basal drag's
# mu/d_s (5e14 Pa*s/m) does: about 1e7 times too weak to slow anything. The RFC 0008 gate
# (#395) measured a median 2.5-7.8e4 N/m at jammed contacts.
CONTACT_RESISTANCE_N_PER_M = 5e12
CONTACT_RESISTANCE_REF_CM_PER_YR = 4.0

# Reference (baseline) continental column elevation -- REFERENCE_HC/HM_CONTINENTAL_M's own
# isostatic_elevation, i.e. plates.BASE_CONTINENTAL_M (200m) recomputed from first principles
# the same way ABYSSAL_PLAIN_REFERENCE_ELEVATION_M is above, rather than importing plates.py's
# own copy of the same number.
CONTINENTAL_REFERENCE_ELEVATION_M = float(
    lithosphere.isostatic_elevation(
        np.array([lithosphere.REFERENCE_HC_CONTINENTAL_M]), np.array([lithosphere.REFERENCE_HM_CONTINENTAL_M]), lithosphere.RHO_CONTINENTAL_CRUST
    )[0]
)

# GitHub issue #176: `collision_uplift_multiplier` pumps up land volume/ice-cap coverage by
# making *existing* orogens taller rather than reclaiming new land area, because nothing in the
# model resists further shortening once a belt is already very tall. Real thickened orogenic
# crust resists further shortening more than fresh crust does (already near its own strength
# limit and gravitationally spreading under its own weight -- the same physical argument
# behind Hc's own hard `lithosphere.MAX_CRUSTAL_THICKNESS_M` ceiling), and Copley's resistance
# *is* the thickened plateau's. So a node's contact drag rises with its relief, at the velocity
# level, upstream of `apply_convergent_deformation`'s thickening rate. Full resistance at
# `COLLISION_RELIEF_FRICTION_SCALE_M` of relief above `CONTINENTAL_REFERENCE_ELEVATION_M`,
# roughly the Tibetan Plateau's mean-elevation scale (isostatic_elevation at 2x reference
# Hc/Hm computes to ~4.4km, ~4.4km relief above the 200m baseline) -- well below
# `MAX_CRUSTAL_THICKNESS_M`'s hard cap (2.4x reference), so the brake bites *before* a
# collision zone reaches the ceiling.
COLLISION_RELIEF_FRICTION_SCALE_M = 4000.0
# Where craton meets craton, no weak crust is left to crumple, so convergence has to slow or go
# elsewhere (#340). Retreat never consumes craton (cratons.retreat_allowed), so a contested
# node resists as hard as a Tibet-height plateau does, in proportion to the *weaker* side's
# craton strength (cratons.strength): its own, or the craton at the neighbour's nearest node.
# Collision resistance is one force across the contact, equal and opposite on both plates
# (Copley, Avouac & Royer 2010; Warners-Ruckstuhl et al. 2013), and it is the weak side's
# deformation that sets it: India, a cratonic indenter, is resisted by Tibet's thickening and
# the strong mantle under it (Clark 2012), not by its own strength. A craton pushing into weak
# crust therefore adds nothing here; the weak side's retreat and the relief term carry that
# resistance. The brake acts only at a contact; a keel adds no basal drag here. That leaves
# out a contested effect rather than settling it: Stoddard & Abbott (1996) found tectosphere
# sped plates up in the configurations they tested, which argues against a simple basal-drag
# slowdown but doesn't show keels never slow plates.

# Buoyant columns (RFC 0008 solution 1, #400). Continental crust thicker than ~15 km makes the
# lithosphere buoyant enough to jam a subduction zone, and 30 km of it on 100 km of lithosphere
# resists subduction (Cloos 1993). A continental-coded node being forced down at a contact
# jams in proportion between the two (`jam_factor`), and the jam brakes through the contact
# drag. The thresholds come from Cloos's crust thicknesses, not his densities: with the model's
# densities the reference continental column is more buoyant than his.
JAM_MIN_CRUST_M = 15_000.0
JAM_FULL_CRUST_M = 30_000.0

# RFC 0021's force-form switches (#971), each off by default; off, a form is exactly the one
# before RFC 0021. G1 probes them one at a time and G2 calibrates the ones adopted.
RIDGE_PUSH_FORMS = ("water_load", "potential_energy")  # B.1
SLAB_DRAG_FORMS = ("isotropic", "trench_normal")  # B.2
SUBDUCTION_TESTS = ("gate", "ramp", "geometric")  # B.4: today's 1 cm/yr gate, (a) a ramp from zero, (b) geometric
_RIFT_DEFAULTS = rift_strength.RiftLineParams()

# RFC 0023 G0 (#1173): an opt-in capture of each plate's solve-time boundary inputs. `bin/debug/slab_scorer.py` sets this
# to a list; the solve then appends one record per plate from the same pre-rotation pass that builds the torques. None
# (the default) costs one `is not None` test per plate and changes nothing.
SOLVE_CAPTURE: list | None = None


@dataclass(frozen=True)
class ForceForms:
    """Which form each RFC 0021 force correction takes, read from the world by `force_forms`.

    - `ridge_push` (B.1): `water_load` is today's water-load term; `potential_energy` is the column
      potential-energy difference to the reference column (`ridge_push_potential_energy_n_per_m`).
    - `slab_drag` (B.2): `isotropic` resists all of a pulled node's motion; `trench_normal` only its
      motion toward the trench (`slab_drag_coefficient_matrix`).
    - `age_column` (B.3): slab pull and ridge push read an oceanic cell's mantle lithosphere from its
      age (`force_column_hm`), with the cooling law and values RFC 0018's ocean-floor strength uses.
    - `subduction_test` (B.4): `gate` pulls only past 1 cm/yr of closing; `ramp` scales the pull by
      `closing / gate_cm_per_yr` from zero closing; `geometric` pulls down-going crust at any contact
      that isn't diverging, the older side where ocean meets ocean (`subducting_boundary_mask`).
    - `pull_fraction` (`f_pull`): the share of the column's negative buoyancy applied as pull."""

    ridge_push: str = "water_load"
    slab_drag: str = "isotropic"
    age_column: bool = False
    subduction_test: str = "gate"
    pull_fraction: float = 1.0
    gate_cm_per_yr: float = 1.0
    ocean_cooling_m_per_sqrt_myr: float = _RIFT_DEFAULTS.ocean_cooling_m_per_sqrt_myr
    ocean_plate_thickness_m: float = _RIFT_DEFAULTS.ocean_plate_thickness_m
    elapsed_years: float = 0.0
    allow_above_one: bool = False

    def __post_init__(self) -> None:
        for name, value, allowed in (("ridge_push", self.ridge_push, RIDGE_PUSH_FORMS), ("slab_drag", self.slab_drag, SLAB_DRAG_FORMS),
                                     ("subduction_test", self.subduction_test, SUBDUCTION_TESTS)):
            if value not in allowed:
                raise ValueError(f"force form {name}={value!r}; known: {allowed}")
        if self.allow_above_one:
            if not (math.isfinite(self.pull_fraction) and self.pull_fraction >= 0.0):
                raise ValueError(f"pull_fraction must be >= 0, got {self.pull_fraction!r}")
        elif not 0.0 <= self.pull_fraction <= 1.0:
            raise ValueError(f"pull_fraction must be in [0, 1], got {self.pull_fraction!r}")
        if not self.gate_cm_per_yr > 0.0:
            raise ValueError(f"gate_cm_per_yr must be > 0, got {self.gate_cm_per_yr!r}")

    @property
    def needs_ages(self) -> bool:
        return self.age_column or self.subduction_test == "geometric"


DEFAULT_FORCE_FORMS = ForceForms()


def force_forms(world) -> ForceForms:
    """The world's RFC 0021 force forms. B.3's cooling law takes its two values from the world's rift-line
    parameters, so the column that pulls and pushes is the one that resists rifting (RFC 0021 B.3)."""
    params = rift_strength.RiftLineParams.with_overrides(world.rift_line_params) if world.age_force_column else _RIFT_DEFAULTS
    return ForceForms(
        ridge_push=world.ridge_push_form, slab_drag=world.slab_drag_form, age_column=world.age_force_column,
        subduction_test=world.subduction_test, pull_fraction=world.slab_pull_fraction, gate_cm_per_yr=world.subduction_gate_cm_per_yr,
        ocean_cooling_m_per_sqrt_myr=params.ocean_cooling_m_per_sqrt_myr, ocean_plate_thickness_m=params.ocean_plate_thickness_m,
        elapsed_years=float(world.elapsed_years),
        allow_above_one=bool(getattr(world, "slab_pull_enabled", False)),
    )


# Boundary-line integrals (slab-pull/ridge-push) share a `spacing_rad * PLANET_RADIUS_M`
# stretch among all band rows mapped to the same neighbour front node (#468).


@dataclass
class BoundaryForceInputs:
    """One plate's own near-boundary geometry, gathered once per `compute_torque` call and
    reused across the slab-pull/ridge-push/collision terms -- avoids each force needing its
    own separate neighbour/cKDTree pass."""

    own_points: np.ndarray  # (N, 3) unit vectors, this plate's own nodes
    own_hc: np.ndarray
    own_hm: np.ndarray
    own_crust_type_codes: np.ndarray  # (N,) int8, elevation_lines.CRUST_TYPE_* -- see lithosphere.node_crust_density
    dist_to_neighbor: np.ndarray  # (N,) angular distance (rad) to nearest other-plate node, +inf if none
    direction_to_neighbor: np.ndarray  # (N, 3) unit vector from own node toward that nearest neighbour point
    neighbor_is_oceanic: np.ndarray  # (N,) bool
    neighbor_omega: np.ndarray  # (N, 3) the owning neighbour plate's own omega, for relative-velocity terms
    # Which plate that nearest neighbour node belongs to, and its index in that plate's own node
    # order -- at any distance, not just within reach (a deep overlap's nearest node is still
    # its overrider's), -1 where there's no neighbour at all. The collision-polarity prepass
    # attributes evidence to the neighbour responsible (issue #318).
    neighbor_plate_id: np.ndarray | None = None  # (N,) int64
    neighbor_node_index: np.ndarray | None = None  # (N,) int64
    own_craton_m: np.ndarray | None = None  # (N,) craton_crust_m, for the keel's buoyancy (RFC 0008, #400)
    boundary_length_m: np.ndarray | None = None  # (N,) shared front-node length measure (#468)
    boundary_length_spacing_rad: float | None = None
    # RFC 0021's force forms and the per-node values they read, set by `apply_force_forms`; left at
    # their defaults, every force takes its form from before RFC 0021.
    forms: ForceForms = DEFAULT_FORCE_FORMS
    own_age_yr: np.ndarray | None = None  # (N,) node age, NaN where undated
    neighbor_age_yr: np.ndarray | None = None  # (N,) the nearest neighbour node's age, NaN where undated or none
    force_hm: np.ndarray | None = None  # (N,) the mantle lithosphere slab pull and ridge push read (B.3)
    front_id: np.ndarray | None = None  # (N,) active ContactFront id, or -1 if unfronted (#1261)
    front_normal: np.ndarray | None = None  # (N, 3) unit tangent vector along front.normal from own -> opponent
    front_length_m: np.ndarray | None = None  # (N,) front.length_m split across this front's mapped nodes
    front_neighbor_plate_id: np.ndarray | None = None  # (N,) opponent plate id from the mapped front
    planet_radius_m: float = lithosphere.PLANET_RADIUS_M
    surface_gravity_m_s2: float = lithosphere.GRAVITY_M_S2
    _front_by_id: dict | None = field(default=None, repr=False, compare=False)
    own_plate_id: int = -1
    slab_pull_enabled: bool = False
    slab_couplings_enabled: bool = False
    slab_drag_scale: float = 1.0
    slab_pull_closing_gate: str = "jam"
    slab_solve_cache: dict | None = field(default=None, repr=False, compare=False)
    _ribbon_front_ids: frozenset[int] | None = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        n = len(self.own_points)
        if self.neighbor_plate_id is None:
            self.neighbor_plate_id = np.full(n, -1, dtype=np.int64)
        if self.neighbor_node_index is None:
            self.neighbor_node_index = np.full(n, -1, dtype=np.int64)
        if self.own_craton_m is None:
            self.own_craton_m = np.zeros(n)

    @property
    def column_hm(self) -> np.ndarray:
        """Mantle lithosphere for slab pull and ridge push: B.3's age column when on, else the cell's own."""
        return self.own_hm if self.force_hm is None else self.force_hm


@dataclass(frozen=True)
class PerNodeForceField:
    """Spatial external force terms on one plate's nodes, each in N.

    These are applied loads, not the internal stress that balances them. A shell or other
    load-transfer calculation must map them to stress before a rift strength comparison.
    Keeping the components separate preserves source attribution and lets that calculation
    use the exact forcing distribution instead of reconstructing it from a plate torque.
    """

    points_xyz: np.ndarray  # (N, 3) unit vectors
    areas_m2: np.ndarray  # (N,) accounting area
    slab_pull_n: np.ndarray  # (N, 3), N
    slab_drag_n: np.ndarray  # (N, 3), N
    ridge_push_n: np.ndarray  # (N, 3), N
    basal_drag_n: np.ndarray  # (N, 3), N
    contact_drag_n: np.ndarray  # (N, 3), N
    planet_radius_m: float = lithosphere.PLANET_RADIUS_M

    @property
    def total_n(self) -> np.ndarray:
        return self.slab_pull_n + self.slab_drag_n + self.ridge_push_n + self.basal_drag_n + self.contact_drag_n

    @property
    def total_traction_pa(self) -> np.ndarray:
        """Area-average applied traction at each node; not an in-plane stress tensor."""
        return self.total_n / self.areas_m2[:, None]

    @property
    def torque_nm(self) -> np.ndarray:
        """Moment of the spatial force field about the planet center, in N·m."""
        return np.cross(self.points_xyz * self.planet_radius_m, self.total_n).sum(axis=0)


class BoundarySearchCache:
    """One step's boundary searches shared by motion, the collision-polarity prepass, and
    `deform()`'s own `boundary_context`.

    A cached result is reused only while both plates' node sets are unchanged, judged by the
    identity of their cached node k-d trees (`Plate.get_node_kdtree`), which every geometry
    change drops. A reused result is therefore exactly what a fresh search would return, and
    `deform()` behaves as it did without the cache. A neighbour that already deformed this
    step (cells peeled or grown) is searched afresh. Motion searches use the pre-rotation
    geometry; rotation invalidates its trees, so the prepass searches the post-rotation
    geometry afresh and shares those results with the deform pass. Lives on
    `World.boundary_search_cache` from motion through the end of deformation."""

    def __init__(self) -> None:
        # (own id, neighbour id) -> (own tree, neighbour tree, dist, idx): nearest neighbour
        # node of every own node.
        self._nearest: dict[tuple[int, int], tuple] = {}
        # (own id, neighbour id) -> (own tree, neighbour tree, evaluated, inside): which own
        # nodes lie inside the neighbour's territory, over the nodes asked about so far.
        self._inside: dict[tuple[int, int], tuple] = {}
        # neighbour id -> (tree, centroid, radius) of its node cloud.
        self._spheres: dict[int, tuple] = {}
        # (own id, neighbour id, threshold) -> (own tree, neighbour tree, is neighbour).
        self._within: dict[tuple[int, int, float], tuple] = {}
        self.searches = 0
        self.reused = 0
        # (searches, reused) when the prepass finished, so the deform pass's share can be told
        # apart -- see collision_polarity.finish_deform_pass.
        self.prepass_mark = (0, 0)

    def neighbours(self, plate, others: list, threshold_rad: float) -> list:
        """`plate.get_neighbours(others, threshold_rad)`, pair by pair through the cache. The
        test is per pair, so the result and its order match one call over `others`."""
        own_tree = plate.get_node_kdtree()
        others = [other for other in others if other.plate_id != plate.plate_id]
        trees = [other.get_node_kdtree() for other in others]
        keys = [(plate.plate_id, other.plate_id, float(threshold_rad)) for other in others]
        stale = [
            i
            for i, key in enumerate(keys)
            if own_tree is None
            or (entry := self._within.get(key)) is None
            or entry[0] is not own_tree
            or entry[1] is not trees[i]
        ]
        if stale:
            # One call over every pair the cache can't answer: the test is per pair, and one
            # call computes this plate's own outline sphere once rather than per pair.
            found = {other.plate_id for other in plate.get_neighbours([others[i] for i in stale], threshold_rad=threshold_rad)}
            for i in stale:
                self._within[keys[i]] = (own_tree, trees[i], others[i].plate_id in found)
        return [other for other, key in zip(others, keys) if self._within[key][2]]

    def nearest(
        self, plate, own_tree, neighbour, tree, own_points: np.ndarray, workers: int,
        distance_upper_bound: float = np.inf,
    ) -> tuple[np.ndarray, np.ndarray]:
        bound = float(distance_upper_bound)
        key = (plate.plate_id, neighbour.plate_id)
        entry = self._nearest.get(key)
        if entry is not None and entry[0] is own_tree and entry[1] is tree and own_tree is not None and entry[4] >= bound:
            self.reused += 1
            return entry[2], entry[3]
        self.searches += 1
        dist, idx = tree.query(own_points, distance_upper_bound=bound, workers=workers)
        self._nearest[key] = (own_tree, tree, dist, idx, bound)
        return dist, idx

    def sphere(self, neighbour) -> tuple[np.ndarray, float] | None:
        tree = neighbour.get_node_kdtree()
        if tree is None:
            return None
        entry = self._spheres.get(neighbour.plate_id)
        if entry is not None and entry[0] is tree:
            return entry[1], entry[2]
        centroid, radius = geometry.bounding_sphere(tree.data)
        self._spheres[neighbour.plate_id] = (tree, centroid, radius)
        return centroid, radius

    def inside(self, plate, neighbour, own_points: np.ndarray, mask: np.ndarray) -> np.ndarray:
        """`neighbour.contains_batch` over `own_points[mask]`, as a full-length mask (False off
        `mask`). Only the masked nodes not yet tested against this neighbour are tested."""
        own_tree = plate.get_node_kdtree()
        tree = neighbour.get_node_kdtree()
        key = (plate.plate_id, neighbour.plate_id)
        entry = self._inside.get(key)
        if entry is None or entry[0] is not own_tree or entry[1] is not tree or own_tree is None:
            entry = (own_tree, tree, np.zeros(len(own_points), dtype=bool), np.zeros(len(own_points), dtype=bool))
            self._inside[key] = entry
        evaluated, inside = entry[2], entry[3]
        need = mask & ~evaluated
        if np.any(need):
            inside[need] = neighbour.contains_batch(own_points[need])
            evaluated |= need
        return inside & mask


def gather_boundary_force_inputs(
    plate,
    neighbours: list,
    spacing_rad: float,
    reach_rad: float,
    cache: BoundarySearchCache | None = None,
    *,
    world=None,
    skip_solve_cache_fallback: bool = False,
) -> BoundaryForceInputs:
    own_points, _ = plate.all_points_and_elevation()
    own_hc = plate.collect("crustal_thickness_m")
    own_hm = plate.collect("mantle_lithosphere_thickness_m")
    own_crust_type_codes = plate.collect("crust_type_code")
    own_craton_m = plate.collect("craton_crust_m")
    n = len(own_points)
    if n == 0:
        empty3 = np.zeros((0, 3))
        return BoundaryForceInputs(
            empty3, np.zeros(0), np.zeros(0), np.zeros(0, dtype=np.int8), np.full(0, np.inf), empty3,
            np.zeros(0, dtype=bool), empty3,
            planet_radius_m=float(getattr(plate, "planet_radius_m", lithosphere.PLANET_RADIUS_M)),
            surface_gravity_m_s2=float(getattr(plate, "surface_gravity_m_s2", lithosphere.GRAVITY_M_S2)),
        )

    no_neighbour = BoundaryForceInputs(
        own_points, own_hc, own_hm, own_crust_type_codes, np.full(n, np.inf), np.zeros((n, 3)), np.zeros(n, dtype=bool), np.zeros((n, 3)),
        own_craton_m=own_craton_m,
        planet_radius_m=float(getattr(plate, "planet_radius_m", lithosphere.PLANET_RADIUS_M)),
        surface_gravity_m_s2=float(getattr(plate, "surface_gravity_m_s2", lithosphere.GRAVITY_M_S2)),
    )
    if not neighbours:
        return no_neighbour

    # Query each neighbour's own cached node k-d tree (Plate.get_node_kdtree, invalidated on
    # rotate / node-set change exactly like the bounding polygon) and keep the elementwise
    # nearest, rather than concatenating every neighbour's node cloud into a fresh cKDTree on
    # every call. The same plate is a neighbour of several others and is queried in both the
    # shift and deform pass, so one cached tree per plate is built once per step instead of
    # the ~24 fresh builds this used to do. The argmin over neighbours reproduces the single
    # global-nearest the combined tree returned -- `neighbours` is in the same order the old
    # concatenation used, so distance ties break identically.
    # Line 478 discards every node beyond reach_rad, so bounding the native KD-tree query lets
    # it prune interior nodes (typically ~97% of pair query points) without changing any
    # in-reach result. nextafter converts SpatialIndex's strict `<` bound to `<= reach_rad`.
    query_bound = float(np.nextafter(reach_rad, np.inf)) if np.isfinite(reach_rad) else np.inf
    workers = query_workers(n)
    own_tree = plate.get_node_kdtree() if cache is not None else None
    trees, distances, indices = [], [], []
    for neighbour in neighbours:
        tree = neighbour.get_node_kdtree()
        trees.append(tree)
        if tree is None:
            distances.append(np.full(n, np.inf))
            indices.append(np.full(n, -1, dtype=np.int64))
            continue
        if cache is None:
            dist, idx = tree.query(own_points, distance_upper_bound=query_bound, workers=workers)
        else:
            dist, idx = cache.nearest(plate, own_tree, neighbour, tree, own_points, workers, query_bound)
        if np.any(idx >= tree.n):
            idx = np.where(idx < tree.n, idx, -1)
        distances.append(dist)
        indices.append(idx)

    best_dist, best_owner, best_index = _rust.boundary_nearest_lists_rs(distances, indices)

    best_point = np.zeros((n, 3))
    for i, tree in enumerate(trees):
        owned = (best_owner == i) & (best_index >= 0)
        if tree is not None and np.any(owned):
            best_point[owned] = tree.data[best_index[owned]]

    if not np.any((best_owner >= 0) & (best_index >= 0)):
        return no_neighbour

    direction = geometry.normalize(best_point - own_points)
    neighbor_is_oceanic = np.zeros(n, dtype=bool)
    neighbor_omega = np.zeros((n, 3))
    neighbor_plate_id = np.full(n, -1, dtype=np.int64)
    for i, neighbour in enumerate(neighbours):
        owned = (best_owner == i) & (best_index >= 0)
        if not np.any(owned):
            continue
        # The nearest neighbour node's own crust, not its plate's majority type: an ocean
        # margin on a mostly continental plate is a trench to subduct under, and a continent on
        # a mostly oceanic plate is a collision (RFC 0009, #447).
        codes = neighbour.collect("crust_type_code")[best_index[owned]]
        neighbor_is_oceanic[owned] = ~effective_is_continental_from_codes(codes, neighbour.crust_type == "continental")
        neighbor_omega[owned] = neighbour.omega
        neighbor_plate_id[owned] = neighbour.plate_id
    dist = np.where(best_dist <= reach_rad, best_dist, np.inf)
    inputs = BoundaryForceInputs(
        own_points, own_hc, own_hm, own_crust_type_codes, dist, direction, neighbor_is_oceanic, neighbor_omega,
        neighbor_plate_id, best_index, own_craton_m,
        planet_radius_m=float(getattr(plate, "planet_radius_m", lithosphere.PLANET_RADIUS_M)),
        surface_gravity_m_s2=float(getattr(plate, "surface_gravity_m_s2", lithosphere.GRAVITY_M_S2)),
    )
    if world is not None:
        from . import contact_fronts

        contact_fronts.attach_fronts_to_inputs(
            world, plate, inputs, reach_rad=reach_rad, skip_solve_cache_fallback=skip_solve_cache_fallback
        )
    return inputs


def node_age_yr(world, plate) -> np.ndarray:
    """Per node of `plate`, its age in years from `node_created_years`, NaN where undated."""
    created = plate.collect("node_created_years")
    return np.where(created == SURFACE_FIELDS["node_created_years"].sentinel, np.nan, world.elapsed_years - created)


def force_column_hm(plate, inputs: BoundaryForceInputs, forms: ForceForms) -> np.ndarray:
    """B.3's force column (RFC 0021): an oceanic cell's mantle lithosphere from a cooling plate of its age less its
    crust, `max(Hm, min(h1 sqrt(age), H_max) - Hc)`, by `rift_strength.oceanic_strength_hm`'s law without its
    rift-strain thinning. The floor at the cell's own Hm keeps a young ridge at `YOUNG_RIDGE_HM_M` and leaves an
    undated cell as it is; continental cells keep their Hm. Only slab pull and ridge push read it: the plate's own
    column and its elevation don't change (that is RFC 0021's alternative D)."""
    law = replace(_RIFT_DEFAULTS, ocean_cooling_m_per_sqrt_myr=forms.ocean_cooling_m_per_sqrt_myr,
                  ocean_plate_thickness_m=forms.ocean_plate_thickness_m)
    aged = rift_strength.oceanic_strength_hm(inputs.own_hc, inputs.own_hm, inputs.own_age_yr, 0.0, law)
    return np.where(own_is_continental(plate, inputs), inputs.own_hm, aged)


def apply_force_forms(world, plate, neighbours: list, inputs: BoundaryForceInputs, forms: ForceForms) -> BoundaryForceInputs:
    """Attach the world's RFC 0021 force forms to a plate's boundary inputs, with the node ages and force column
    they read. The motion solve and the rift-line load (`rift_damage.force_inputs`) call it, so both see the same
    forces. With the default forms it changes nothing."""
    inputs.forms = forms
    if not forms.needs_ages or len(inputs.own_points) == 0:
        return inputs
    inputs.own_age_yr = node_age_yr(world, plate)
    if forms.age_column:
        inputs.force_hm = force_column_hm(plate, inputs, forms)
    if forms.subduction_test == "geometric":
        inputs.neighbor_age_yr = np.full(len(inputs.own_points), np.nan)
        for neighbour in neighbours:
            at = (inputs.neighbor_plate_id == neighbour.plate_id) & (inputs.neighbor_node_index >= 0)
            if np.any(at):
                inputs.neighbor_age_yr[at] = node_age_yr(world, neighbour)[inputs.neighbor_node_index[at]]
    return inputs


def _front_has_ribbon(inputs: BoundaryForceInputs, fid: int, front) -> bool:
    ribbon_fids = getattr(inputs, "_ribbon_front_ids", None)
    if ribbon_fids is not None:
        return fid in ribbon_fids
    cache = getattr(inputs, "slab_solve_cache", None)
    if cache is not None and fid in cache:
        return cache[fid].f_line_n_per_m > 0.0
    return front.attached_side >= 0 and front.side_c(front.attached_side) > 0.0


def _attached_front_mask(inputs: BoundaryForceInputs, match_fn) -> np.ndarray:
    n = len(inputs.own_points)
    front_id = getattr(inputs, "front_id", None)
    front_by_id = getattr(inputs, "_front_by_id", None)
    if n == 0 or front_id is None or not front_by_id:
        return np.zeros(n, dtype=bool)
    front_opp = getattr(inputs, "front_neighbor_plate_id", None)
    valid = front_id >= 0
    if front_opp is not None:
        valid &= front_opp == inputs.neighbor_plate_id
    out = np.zeros(n, dtype=bool)
    for fid in np.unique(front_id[valid]):
        fid_int = int(fid)
        front = front_by_id.get(fid_int)
        if front is None or front.attached_side < 0 or not _front_has_ribbon(inputs, fid_int, front):
            continue
        sel = valid & (front_id == fid)
        out |= match_fn(front, sel)
    return out


def attached_to_own_front_mask(plate, inputs: BoundaryForceInputs) -> np.ndarray:
    """Nodes mapped to an active `ContactFront` for their live nearest neighbour where `plate` is the
    front's `attached_side` and the front holds a non-empty ribbon."""
    pid = plate.plate_id
    return _attached_front_mask(inputs, lambda front, sel: sel if front.attached_side == pid else False)


def attached_to_neighbor_front_mask(plate, inputs: BoundaryForceInputs) -> np.ndarray:
    """Nodes mapped to an active `ContactFront` where the live nearest neighbour plate is the front's
    `attached_side` and the front holds a non-empty ribbon."""
    return _attached_front_mask(inputs, lambda front, sel: sel & (inputs.neighbor_plate_id == front.attached_side))


def _front_solve_values_per_node(
    inputs: BoundaryForceInputs, own_plate_id: int | None = None
) -> tuple[np.ndarray, np.ndarray]:
    n = len(inputs.own_points)
    f_line = np.zeros(n, dtype=float)
    l_bar = np.zeros(n, dtype=float)
    cache = getattr(inputs, "slab_solve_cache", None)
    front_id = getattr(inputs, "front_id", None)
    if not cache or front_id is None or n == 0:
        return f_line, l_bar
    pid = inputs.own_plate_id if own_plate_id is None else own_plate_id
    front_opp = getattr(inputs, "front_neighbor_plate_id", None)
    valid = front_id >= 0
    if front_opp is not None:
        valid &= front_opp == inputs.neighbor_plate_id
    front_by_id = getattr(inputs, "_front_by_id", None)
    ribbon_fids = getattr(inputs, "_ribbon_front_ids", None)
    for fid in np.unique(front_id[valid]):
        fid_int = int(fid)
        entry = cache.get(fid_int)
        if entry is None:
            continue
        if pid >= 0 and entry.attached_side != pid:
            continue
        if front_by_id is not None:
            front = front_by_id.get(fid_int)
            if front is None or front.attached_side != entry.attached_side:
                continue
        if ribbon_fids is not None and fid_int not in ribbon_fids:
            continue
        sel = valid & (front_id == fid)
        f_line[sel] = entry.f_line_n_per_m
        l_bar[sel] = entry.l_bar_m
    return f_line, l_bar


def _pull_contact(plate, inputs: BoundaryForceInputs, reach_rad: float) -> np.ndarray:
    """Per-node Stage 2a closing gate for `subducting_boundary_mask` (#1277).

    `"jam"` keeps `_jam_contact` (`closing >= -TRANSFORM_RATE_THRESHOLD`); `"threshold"`
    requires closing above `+TRANSFORM_RATE_THRESHOLD` (matching `A0`); `"positive"`
    requires positive closing (`> 0`). Kept separate from `_jam_contact` so collision
    jams (`jam_mask`) do not flicker when friction brakes a plate."""
    gate = getattr(inputs, "slab_pull_closing_gate", "jam")
    if gate == "jam":
        return _jam_contact(plate, inputs, reach_rad)
    if gate == "threshold":
        threshold = transform_rate_threshold(inputs.planet_radius_m / 1000.0)
    elif gate == "positive":
        threshold = 0.0
    else:
        raise ValueError(f"Unknown slab_pull_closing_gate: {gate!r}")
    return (inputs.dist_to_neighbor <= reach_rad) & (closing_rad_per_yr(plate, inputs) > threshold)


def subducting_boundary_mask(plate, inputs: BoundaryForceInputs, reach_rad: float) -> np.ndarray:
    """This plate's own boundary-band nodes that are genuinely subducting."""
    if getattr(inputs, "slab_pull_enabled", False):
        f_line, _ = _front_solve_values_per_node(inputs, plate.plate_id)
        return _pull_contact(plate, inputs, reach_rad) & down_going_crust(plate, inputs, reach_rad) & (f_line > 0.0)
    test = inputs.forms.subduction_test
    raw_down = _raw_down_going_crust(plate, inputs, reach_rad)
    if test == "geometric":
        contact = _raw_jam_contact(plate, inputs, reach_rad) & raw_down
        if inputs.own_age_yr is None or inputs.neighbor_age_yr is None:
            return contact
        younger = inputs.neighbor_is_oceanic & (inputs.own_age_yr < inputs.neighbor_age_yr)  # NaN compares False
        return contact & ~younger
    band = inputs.dist_to_neighbor <= reach_rad
    threshold = 0.0 if test == "ramp" else transform_rate_threshold(inputs.planet_radius_m / 1000.0)
    return band & (_raw_closing_rad_per_yr(plate, inputs) > threshold) & raw_down


def subduction_pull_weight(plate, inputs: BoundaryForceInputs, subducting_mask: np.ndarray) -> np.ndarray | None:
    """B.4a's ramp (RFC 0021): per subducting node, `clip(closing / v_gate, 0, 1)`; None under the other tests,
    which pull at full strength. The drag on the same nodes is not scaled: it already vanishes with the motion."""
    if inputs.forms.subduction_test != "ramp":
        return None
    gate_rad_per_yr = inputs.forms.gate_cm_per_yr / 100.0 / float(inputs.planet_radius_m)
    return np.clip(_raw_closing_rad_per_yr(plate, inputs)[subducting_mask] / gate_rad_per_yr, 0.0, 1.0)


def own_is_continental(plate, inputs: BoundaryForceInputs) -> np.ndarray:
    return effective_is_continental_from_codes(inputs.own_crust_type_codes, plate.crust_type == "continental")


def _raw_slab_attached_continent(plate, inputs: BoundaryForceInputs, reach_rad: float) -> np.ndarray:
    continental = own_is_continental(plate, inputs)
    return continental & _faces_slab_neighbour(inputs, ~continental & _raw_jam_contact(plate, inputs, reach_rad))


def _raw_down_going_crust(plate, inputs: BoundaryForceInputs, reach_rad: float) -> np.ndarray:
    return ~own_is_continental(plate, inputs) | _raw_slab_attached_continent(plate, inputs, reach_rad)


def down_going_crust(plate, inputs: BoundaryForceInputs, reach_rad: float) -> np.ndarray:
    """Per node, whether its crust goes down when it converges on a neighbour (RFC 0009, #447):
    every oceanic-coded node, since only oceanic lithosphere is dense enough to descend (the
    same asymmetry `deform()`'s trench-vs-uplift branch draws), and the continental nodes
    `slab_attached_continent` finds. A classification of crust, not a contact mask: it holds
    interior ocean floor too, and callers add the boundary band and closing they need
    (`subducting_boundary_mask`, `jam_mask`).

    Before #447 the plate's majority type decided for every node: all of an oceanic-majority
    plate went down, at any contact, and none of a continental-majority plate did. A
    single-type plate gives the same answer as before."""
    return ~own_is_continental(plate, inputs) | slab_attached_continent(plate, inputs, reach_rad)


def _same_front_slab_mask(inputs: BoundaryForceInputs, attached_jam: np.ndarray) -> np.ndarray:
    """Expand `attached_jam` only across nodes sharing its mapped `ContactFront`(s)."""
    front_id = getattr(inputs, "front_id", None)
    if front_id is None or not np.any(attached_jam):
        return attached_jam
    fids = np.unique(front_id[attached_jam])
    fids = fids[fids >= 0]
    if not len(fids):
        return attached_jam
    front_opp = getattr(inputs, "front_neighbor_plate_id", None)
    same_opp = True if front_opp is None else (front_opp == inputs.neighbor_plate_id)
    return attached_jam | (same_opp & np.isin(front_id, fids))


def slab_attached_continent(plate, inputs: BoundaryForceInputs, reach_rad: float) -> np.ndarray:
    """Per node, whether it is continental crust attached to its own plate's slab at its contact."""
    continental = own_is_continental(plate, inputs)
    if not getattr(inputs, "slab_couplings_enabled", False):
        return continental & _faces_slab_neighbour(inputs, ~continental & _jam_contact(plate, inputs, reach_rad))
    own_attached = attached_to_own_front_mask(plate, inputs) & _jam_contact(plate, inputs, reach_rad)
    return continental & _same_front_slab_mask(inputs, own_attached)


def _faces_slab_neighbour(inputs: BoundaryForceInputs, slab: np.ndarray) -> np.ndarray:
    """Per node, whether its nearest neighbour plate is one of those faced by a `slab` node."""
    slab_ids = np.unique(inputs.neighbor_plate_id[slab])
    return np.isin(inputs.neighbor_plate_id, slab_ids[slab_ids >= 0])


def effective_direction(inputs: BoundaryForceInputs) -> np.ndarray:
    """Tangent-projected `front_normal` where a node maps to an active `ContactFront`
    for its live nearest neighbour, falling back to `direction_to_neighbor` elsewhere (#1261)."""
    front_id = getattr(inputs, "front_id", None)
    front_normal = getattr(inputs, "front_normal", None)
    if front_id is None or front_normal is None:
        return inputs.direction_to_neighbor
    use_front = (front_id >= 0) & np.any(front_normal != 0.0, axis=1)
    front_opp = getattr(inputs, "front_neighbor_plate_id", None)
    if front_opp is not None:
        use_front &= front_opp == inputs.neighbor_plate_id
    if not np.any(use_front):
        return inputs.direction_to_neighbor
    return np.where(use_front[:, None], front_normal, inputs.direction_to_neighbor)


def _raw_closing_rad_per_yr(plate, inputs: BoundaryForceInputs) -> np.ndarray:
    v_self = np.cross(plate.omega, inputs.own_points)
    v_neighbor = np.cross(inputs.neighbor_omega, inputs.own_points)
    return np.sum((v_self - v_neighbor) * inputs.direction_to_neighbor, axis=-1)


def _raw_jam_contact(plate, inputs: BoundaryForceInputs, reach_rad: float) -> np.ndarray:
    threshold = transform_rate_threshold(inputs.planet_radius_m / 1000.0)
    return (inputs.dist_to_neighbor <= reach_rad) & (_raw_closing_rad_per_yr(plate, inputs) >= -threshold)


def closing_rad_per_yr(plate, inputs: BoundaryForceInputs) -> np.ndarray:
    """Per node, the closing rate toward the nearest neighbour in rad/yr, the unit
    `TRANSFORM_RATE_THRESHOLD` is in (positive = converging)."""
    v_self = np.cross(plate.omega, inputs.own_points)
    v_neighbor = np.cross(inputs.neighbor_omega, inputs.own_points)
    return np.sum((v_self - v_neighbor) * effective_direction(inputs), axis=-1)


def jam_factor(hc_cont: np.ndarray) -> np.ndarray:
    """j in [0, 1] per node from its continental crust (`continental_crust_m`): 0 up to
    JAM_MIN_CRUST_M, 1 from JAM_FULL_CRUST_M, linear between (RFC 0008, #400)."""
    return np.clip((np.asarray(hc_cont, dtype=float) - JAM_MIN_CRUST_M) / (JAM_FULL_CRUST_M - JAM_MIN_CRUST_M), 0.0, 1.0)


def forced_down_mask(plate, world, inputs: BoundaryForceInputs, reach_rad: float) -> np.ndarray:
    """Per node of `plate`, whether it is on the side forced down at a contact: crust that goes
    down (`down_going_crust`: an oceanic node, or a continental one behind its plate's own
    slab), and the lower-plate nodes of polarized fronts (`lower_plate_mask`). Like
    `down_going_crust`, not a contact mask: `jam_mask` adds the contact."""
    return down_going_crust(plate, inputs, reach_rad) | lower_plate_mask(plate, world, len(inputs.own_points))


def lower_plate_mask(plate, world, n: int) -> np.ndarray:
    """Per node of `plate` (`n` nodes), whether it is on the lower plate of a polarized
    continental front (`collision_polarity`).

    Plates shift before the polarity prepass freezes this step's fronts, so this reads the last
    frozen frame, the previous step's, and matches its lower-plate cells to the plate's cells
    now by cell key: cells lost since then drop out, cells gained join only at the next
    prepass. A plate the frame doesn't know (new since a split or merge, or a loaded save)
    has no lower-plate nodes until then."""
    frame = getattr(world, "collision_polarity_frame", None)
    masks = frame.masks.get(plate.plate_id) if frame is not None else None
    if masks is None or not np.any(masks.lower):
        return np.zeros(n, dtype=bool)
    return np.isin(plate.cell_keys, masks.node_keys[masks.lower])


def jam_mask(plate, inputs: BoundaryForceInputs, forced_down: np.ndarray, reach_rad: float) -> np.ndarray:
    """RFC 0008's jam mask (#400): continental-coded nodes on the side being forced down
    (`forced_down_mask`), in the boundary band, at a contact that isn't diverging (closing
    >= -TRANSFORM_RATE_THRESHOLD).

    Independent of `subducting_boundary_mask`, which needs closing above +1 cm/yr: a jam read
    from it would lose its resistance as soon as the brake slowed the contact below 1 cm/yr,
    the driving forces would speed it back up, and the contact would flicker. A band through
    zero keeps the resistance while the contact stalls; the drag vanishes with the relative
    velocity, so it can't hold together a contact that is pulling apart."""
    return own_is_continental(plate, inputs) & forced_down & _jam_contact(plate, inputs, reach_rad)


def _jam_contact(plate, inputs: BoundaryForceInputs, reach_rad: float) -> np.ndarray:
    threshold = transform_rate_threshold(inputs.planet_radius_m / 1000.0)
    return (inputs.dist_to_neighbor <= reach_rad) & (closing_rad_per_yr(plate, inputs) >= -threshold)


def continental_crust_m(plate, inputs: BoundaryForceInputs) -> np.ndarray:
    """Per node, Hc where the node is continental-coded, else 0. Oceanic crust is left out of
    a column's buoyancy: it turns to eclogite as it subducts (Cloos 1993)."""
    return np.where(own_is_continental(plate, inputs), inputs.own_hc, 0.0)


def column_buoyancy_pa(
    hc_cont: np.ndarray, hm: np.ndarray, craton_m: np.ndarray,
    gravity_m_s2: float = lithosphere.GRAVITY_M_S2,
) -> np.ndarray:
    """Net negative buoyancy per unit area of a column, in Pa (positive sinks), RFC 0008
    solution 1 (#400): `g [(rho_m - rho_a) Hm (1 - s) - (rho_a - rho_cc) Hc_cont]`.

    The mantle lithosphere's excess density pulls; continental crust (`hc_cont`, from
    `continental_crust_m`) holds the column up. A cratonic keel is chemically depleted, which
    offsets its cold, dense thermal state (Jordan 1978), so a full-strength craton's keel
    (`cratons.strength` s = 1) is neutral. For ocean floor (no continental crust, no craton)
    it is the mantle term alone, slab pull's buoyancy before this change."""
    s = cratons.strength(craton_m)
    return gravity_m_s2 * (
        (lithosphere.RHO_LITHOSPHERE_MANTLE - lithosphere.RHO_ASTHENOSPHERE) * hm * (1.0 - s)
        - (lithosphere.RHO_ASTHENOSPHERE - lithosphere.RHO_CONTINENTAL_CRUST) * hc_cont
    )


def boundary_node_length_m(inputs: BoundaryForceInputs, spacing_rad: float) -> np.ndarray:
    """Length represented by each own-side node along its nearest neighbour front.

    Several rows in a boundary band can map to the same neighbour node. They share that
    front node's one along-boundary interval, rather than each contributing a full `ds`.
    This keeps line loads invariant to band width and repeated sampling (#468). Inputs
    without a valid neighbour-node identity retain the historical one-`ds` fallback for
    standalone callers and small equation tests. The result is memoized on `inputs` for
    the requested spacing; a different spacing replaces the cached array.
    """
    if inputs.boundary_length_m is not None and inputs.boundary_length_spacing_rad == spacing_rad:
        return inputs.boundary_length_m
    n = len(inputs.own_points)
    ds = spacing_rad * inputs.planet_radius_m
    lengths = np.full(n, ds, dtype=float)
    valid = (inputs.neighbor_plate_id >= 0) & (inputs.neighbor_node_index >= 0) & np.isfinite(inputs.dist_to_neighbor)
    if np.any(valid):
        front_nodes = np.column_stack((inputs.neighbor_plate_id[valid], inputs.neighbor_node_index[valid]))
        _, inverse, counts = np.unique(front_nodes, axis=0, return_inverse=True, return_counts=True)
        lengths[valid] = ds / counts[inverse]
    inputs.boundary_length_m = lengths
    inputs.boundary_length_spacing_rad = spacing_rad
    return lengths


raw_boundary_node_length_m = boundary_node_length_m


def front_boundary_node_length_m(inputs: BoundaryForceInputs, spacing_rad: float) -> np.ndarray:
    """Front-normalized per-node length (`sum == front.length_m`) where attached to an active
    `ContactFront` for the node's live nearest neighbour, falling back to `raw_boundary_node_length_m` elsewhere (#1261)."""
    raw = raw_boundary_node_length_m(inputs, spacing_rad)
    front_id = getattr(inputs, "front_id", None)
    front_length_m = getattr(inputs, "front_length_m", None)
    if front_id is None or front_length_m is None:
        return raw
    use_front = (front_id >= 0) & np.isfinite(front_length_m)
    front_opp = getattr(inputs, "front_neighbor_plate_id", None)
    if front_opp is not None:
        use_front &= front_opp == inputs.neighbor_plate_id
    if not np.any(use_front):
        return raw
    return np.where(use_front, front_length_m, raw)


def pulling_nodes(plate, inputs: BoundaryForceInputs, mask: np.ndarray) -> np.ndarray:
    """The nodes of `mask` that actually pull: the same conditions `slab_pull_force_n` turns into a positive force."""
    pulling = np.zeros_like(mask)
    if mask.any() and inputs.forms.pull_fraction > 0.0:
        buoyancy = column_buoyancy_pa(
            continental_crust_m(plate, inputs)[mask], inputs.column_hm[mask], inputs.own_craton_m[mask],
            inputs.surface_gravity_m_s2,
        )
        if getattr(inputs, "slab_pull_enabled", False):
            f_line, _ = _front_solve_values_per_node(inputs, plate.plate_id)
            pulling[mask] = (f_line[mask] > 0.0) & (buoyancy > 0.0)
            return pulling
        weight = subduction_pull_weight(plate, inputs, mask)
        pulling[mask] = (buoyancy > 0.0) & (True if weight is None else weight > 0.0)
    return pulling


def slab_drag_nodes(plate, inputs: BoundaryForceInputs, subducting_mask: np.ndarray) -> np.ndarray:
    """The nodes sunk-slab drag acts on: today's form drags every subducting node; B.2 (`trench_normal`) drags only
    the ones that pull, as RFC 0021 specifies ("over nodes with positive pull"), since a node without a slab has
    nothing to shear against the mantle. Pass the result where the solve passes `subducting_mask` to the drag."""
    if inputs.forms.slab_drag != "trench_normal":
        return subducting_mask
    return pulling_nodes(plate, inputs, subducting_mask)


def slab_pull_force_n(plate, inputs: BoundaryForceInputs, subducting_mask: np.ndarray, spacing_rad: float) -> np.ndarray:
    """Per subducting node (`subducting_mask`), the magnitude of its slab pull in N."""
    if getattr(inputs, "slab_pull_enabled", False):
        if inputs.forms.pull_fraction <= 0.0 or not np.any(subducting_mask):
            return np.zeros(int(np.count_nonzero(subducting_mask)), dtype=float)
        ds = front_boundary_node_length_m(inputs, spacing_rad)[subducting_mask]
        f_line, _ = _front_solve_values_per_node(inputs, plate.plate_id)
        buoyancy = column_buoyancy_pa(
            continental_crust_m(plate, inputs)[subducting_mask],
            inputs.column_hm[subducting_mask],
            inputs.own_craton_m[subducting_mask],
        )
        pull = np.where(buoyancy > 0.0, f_line[subducting_mask] * ds, 0.0)
        return pull if inputs.forms.pull_fraction == 1.0 else pull * inputs.forms.pull_fraction
    ds = boundary_node_length_m(inputs, spacing_rad)[subducting_mask]
    buoyancy = column_buoyancy_pa(
        continental_crust_m(plate, inputs)[subducting_mask], inputs.column_hm[subducting_mask], inputs.own_craton_m[subducting_mask],
        inputs.surface_gravity_m_s2,
    )
    pull = np.clip(buoyancy, 0.0, None) * SUBDUCTION_LSINK_M * ds
    if inputs.forms.pull_fraction != 1.0:
        pull = pull * inputs.forms.pull_fraction
    weight = subduction_pull_weight(plate, inputs, subducting_mask)
    return pull if weight is None else pull * weight


def slab_pull_force_vectors_n(plate, inputs: BoundaryForceInputs, subducting_mask: np.ndarray, spacing_rad: float) -> np.ndarray:
    """Spatial slab-pull forces on all own nodes, in N, directed toward the neighbour (or front normal in Stage 2a)."""
    forces = np.zeros_like(inputs.own_points, dtype=float)
    if np.any(subducting_mask):
        direction = (
            effective_direction(inputs)[subducting_mask]
            if getattr(inputs, "slab_pull_enabled", False)
            else inputs.direction_to_neighbor[subducting_mask]
        )
        forces[subducting_mask] = slab_pull_force_n(plate, inputs, subducting_mask, spacing_rad)[:, None] * direction
    return forces


def slab_pull_torque(plate, inputs: BoundaryForceInputs, subducting_mask: np.ndarray, spacing_rad: float) -> np.ndarray:
    """Eq. 8, discretized as a sum over this plate's own subducting-boundary nodes
    (`subducting_mask`, from `subducting_boundary_mask` -- passed in rather than recomputed so
    it stays in lockstep with the matching `slab_drag_torque` resistance), each pulling with
    `slab_pull_force_n`."""
    force = slab_pull_force_vectors_n(plate, inputs, subducting_mask, spacing_rad)
    return np.cross(inputs.own_points * inputs.planet_radius_m, force).sum(axis=0)


def slab_drag_force_vectors_n(inputs: BoundaryForceInputs, subducting_mask: np.ndarray, spacing_rad: float, omega: np.ndarray) -> np.ndarray:
    """Spatial deep-mantle slab drag on a plate's subducting nodes, in N."""
    forces = np.zeros_like(inputs.own_points, dtype=float)
    if not np.any(subducting_mask):
        return forces
    points = inputs.own_points[subducting_mask]
    if getattr(inputs, "slab_pull_enabled", False):
        lengths = front_boundary_node_length_m(inputs, spacing_rad)[subducting_mask]
        _, l_bar = _front_solve_values_per_node(inputs)
        l_eff = float(getattr(inputs, "slab_drag_scale", 1.0)) * l_bar[subducting_mask]
        area_m2 = l_eff * lengths
    else:
        lengths = boundary_node_length_m(inputs, spacing_rad)[subducting_mask]
        area_m2 = SUBDUCTION_LSINK_M * lengths
    velocity_m_s = np.cross(np.asarray(omega, dtype=float), points) * inputs.planet_radius_m / SECONDS_PER_YEAR
    if inputs.forms.slab_drag == "trench_normal":
        normal = trench_normal(inputs, subducting_mask)
        velocity_m_s = np.sum(velocity_m_s * normal, axis=1)[:, None] * normal
    traction_pa = -(SLAB_MANTLE_VISCOSITY_PA_S / SHEAR_ZONE_THICKNESS_M) * velocity_m_s
    forces[subducting_mask] = traction_pa * area_m2[:, None]
    return forces


def trench_normal(inputs: BoundaryForceInputs, subducting_mask: np.ndarray) -> np.ndarray:
    """B.2's trench normal at each subducting node (RFC 0021), using `effective_direction` in Stage 2a."""
    points = inputs.own_points[subducting_mask]
    direction = (
        effective_direction(inputs)[subducting_mask]
        if getattr(inputs, "slab_pull_enabled", False)
        else inputs.direction_to_neighbor[subducting_mask]
    )
    tangent = direction - np.sum(direction * points, axis=1)[:, None] * points
    norm = np.linalg.norm(tangent, axis=1)
    return np.divide(tangent, norm[:, None], out=np.zeros_like(tangent), where=norm[:, None] > 0.0)


def slab_drag_coefficient_matrix(inputs: BoundaryForceInputs, subducting_mask: np.ndarray, spacing_rad: float) -> np.ndarray:
    """The `K` half of Eq. 10-style drag for the sunk slab shearing against the deep mantle."""
    pts = inputs.own_points[subducting_mask]
    if len(pts) == 0:
        return np.zeros((3, 3))
    if getattr(inputs, "slab_pull_enabled", False):
        ds = front_boundary_node_length_m(inputs, spacing_rad)[subducting_mask]
        _, l_bar = _front_solve_values_per_node(inputs)
        l_eff = float(getattr(inputs, "slab_drag_scale", 1.0)) * l_bar[subducting_mask]
        area_m2 = l_eff * ds
    else:
        ds = boundary_node_length_m(inputs, spacing_rad)[subducting_mask]
        area_m2 = SUBDUCTION_LSINK_M * ds
    c = (
        (SLAB_MANTLE_VISCOSITY_PA_S / SHEAR_ZONE_THICKNESS_M)
        * area_m2
        * inputs.planet_radius_m**2
        / SECONDS_PER_YEAR
    )
    if inputs.forms.slab_drag == "trench_normal":
        axis = np.cross(pts, trench_normal(inputs, subducting_mask))
        return np.einsum("n,ni,nj->ij", c, axis, axis)
    return c.sum() * np.eye(3) - np.einsum("n,ni,nj->ij", c, pts, pts)


def slab_drag_torque(plate, inputs: BoundaryForceInputs, subducting_mask: np.ndarray, spacing_rad: float) -> np.ndarray:
    """`slab_drag_coefficient_matrix` evaluated at the plate's current `omega` (`-K @ omega`)
    -- a standalone entry point for tests / callers that just want the resistive torque.
    The coupled solve assembles the matrix directly instead of evaluating this helper."""
    return -slab_drag_coefficient_matrix(inputs, slab_drag_nodes(plate, inputs, subducting_mask), spacing_rad) @ plate.omega


def ridge_push_force_vectors_n(plate, inputs: BoundaryForceInputs, divergent_mask: np.ndarray, spacing_rad: float) -> np.ndarray:
    """Spatial ridge-push force on all own nodes, in N, directed into the plate."""
    force = np.zeros_like(inputs.own_points, dtype=float)
    if not np.any(divergent_mask):
        return force
    if inputs.forms.ridge_push == "potential_energy":
        # B.1 (RFC 0021) compares against an oceanic reference column, so only oceanic
        # divergent nodes receive ridge push; continental edges are not mid-ocean ridges (#1502).
        divergent_mask = divergent_mask & ~own_is_continental(plate, inputs)
        if not np.any(divergent_mask):
            return force
    # A node cannot represent more ridge arc length than its own boundary interval: a long
    # ContactFront shared by a larger neighbor can otherwise assign 2-3x raw_ds to a tiny
    # plate's few mapped nodes (#1512).
    ds = np.minimum(
        front_boundary_node_length_m(inputs, spacing_rad)[divergent_mask],
        raw_boundary_node_length_m(inputs, spacing_rad)[divergent_mask],
    )
    rho_c = lithosphere.node_crust_density(inputs.own_crust_type_codes[divergent_mask], plate.crust_type)
    hc, hm = inputs.own_hc[divergent_mask], inputs.column_hm[divergent_mask]
    if inputs.forms.ridge_push == "potential_energy":
        ref_hm = ridge_push_reference_hm(plate, inputs)
        force_mag = np.clip(ridge_push_potential_energy_n_per_m(hc, hm, rho_c, ref_hm, inputs.surface_gravity_m_s2), 0.0, None) * ds
    else:
        max_z = lithosphere.max_elevation_m(float(getattr(plate, "surface_gravity_m_s2", lithosphere.GRAVITY_M_S2)))
        z = lithosphere.isostatic_elevation(hc, hm, rho_c, max_elevation_m=max_z)
        e_r = np.clip(z - ABYSSAL_PLAIN_REFERENCE_ELEVATION_M, 0.0, None)
        force_mag = 0.5 * inputs.surface_gravity_m_s2 * (lithosphere.RHO_ASTHENOSPHERE - lithosphere.RHO_WATER) * e_r**2 * ds
    direction = -effective_direction(inputs)[divergent_mask]
    # No neighbour within reach (an isolated ridge segment, direction left at zero) -- fall
    # back to the node's own outward radial tangent component is unnecessary here since
    # push-direction ambiguity without any neighbour reference just contributes no torque
    # (force magnitude still nonzero, but a zero direction vector cancels it) -- acceptable,
    # since "no neighbour nearby" also means this node isn't really acting as part of an
    # active spreading boundary the plate as a whole would feel a coherent push from.
    force[divergent_mask] = force_mag[:, None] * direction
    return force


def ridge_push_reference_hm(plate, inputs: BoundaryForceInputs) -> float:
    """B.1's reference column, the one a ridge column becomes (RFC 0021): the model's mature ocean floor,
    `REFERENCE_HM_OCEANIC_M`, or with B.3 the force column of the plate's oldest dated oceanic floor, since ridge
    push grows with the age of the floor behind the ridge (Turcotte & Schubert) and stops at the plate thickness."""
    if inputs.force_hm is None or inputs.own_age_yr is None:
        return lithosphere.REFERENCE_HM_OCEANIC_M
    oceanic = ~own_is_continental(plate, inputs) & np.isfinite(inputs.own_age_yr)
    if not np.any(oceanic):
        return lithosphere.REFERENCE_HM_OCEANIC_M
    oldest = np.argmax(np.where(oceanic, inputs.own_age_yr, -np.inf))
    law = replace(_RIFT_DEFAULTS, ocean_cooling_m_per_sqrt_myr=inputs.forms.ocean_cooling_m_per_sqrt_myr,
                  ocean_plate_thickness_m=inputs.forms.ocean_plate_thickness_m)
    hm = rift_strength.oceanic_strength_hm(np.array([lithosphere.REFERENCE_HC_OCEANIC_M]), np.array([lithosphere.YOUNG_RIDGE_HM_M]),
                                           inputs.own_age_yr[oldest:oldest + 1], 0.0, law)
    return float(hm[0])


def _column_pressure_integral(
    hc, hm, rho_c, elevation, depth_m, gravity_m_s2: float = lithosphere.GRAVITY_M_S2,
) -> np.ndarray:
    """∫₀^D p(d) dd for a column from sea level down to `depth_m` (D), in N/m: water to the column's isostatic
    elevation when it is below sea level, then crust, mantle lithosphere and asthenosphere. By parts, the integral
    is `g Σ ρ_k [(D − a_k)² − (D − b_k)²] / 2` over the layers between depths `a_k` and `b_k`; air above a column
    adds nothing, so two columns compare from any common height above both."""
    top = -np.asarray(elevation, dtype=float)  # depth of the crust's top; negative above sea level, where air adds nothing
    layers = ((np.zeros_like(top), np.clip(top, 0.0, None), lithosphere.RHO_WATER), (top, top + hc, rho_c), (top + hc, top + hc + hm, lithosphere.RHO_LITHOSPHERE_MANTLE),
              (top + hc + hm, depth_m, lithosphere.RHO_ASTHENOSPHERE))
    total = np.zeros_like(np.asarray(hc, dtype=float))
    for a, b, rho in layers:
        a, b = np.minimum(a, depth_m), np.minimum(b, depth_m)
        total = total + rho * ((depth_m - a) ** 2 - (depth_m - b) ** 2) / 2.0
    return gravity_m_s2 * total


def ridge_push_potential_energy_n_per_m(
    hc, hm, rho_c, ref_hm: float, gravity_m_s2: float = lithosphere.GRAVITY_M_S2,
) -> np.ndarray:
    """B.1 (RFC 0021): ridge push per metre of ridge, the difference in vertically integrated lithostatic pressure
    between a ridge column (`hc`, `hm`) and the oceanic reference column it becomes (`REFERENCE_HC_OCEANIC_M`,
    `ref_hm`), down to a compensation depth below both, `∫ [p_node(z) − p_ref(z)] dz`. Each column floats at its
    own isostatic elevation (`lithosphere.isostatic_elevation`), so the pressures match below both and the depth
    only has to clear them. A hand calculation from the model's constants gives 5.3×10¹¹ N/m for an 8 km ridge
    against the 40 km reference, 94 times today's water-load term; Copley et al. (2010) give about 2.5×10¹²."""
    hc, hm = np.asarray(hc, dtype=float), np.asarray(hm, dtype=float)
    ref_hc = np.full_like(hc, lithosphere.REFERENCE_HC_OCEANIC_M)
    ref_hm_arr = np.full_like(hc, ref_hm)
    max_z = lithosphere.max_elevation_m(gravity_m_s2)
    z_node = lithosphere.isostatic_elevation(hc, hm, rho_c, max_elevation_m=max_z)
    z_ref = lithosphere.isostatic_elevation(
        ref_hc, ref_hm_arr, lithosphere.RHO_OCEANIC_CRUST, max_elevation_m=max_z,
    )
    depth = np.maximum(np.clip(-z_node, 0.0, None) + hc + hm, np.clip(-z_ref, 0.0, None) + ref_hc + ref_hm_arr) + 1_000.0
    return (
        _column_pressure_integral(hc, hm, rho_c, z_node, depth, gravity_m_s2)
        - _column_pressure_integral(ref_hc, ref_hm_arr, lithosphere.RHO_OCEANIC_CRUST, z_ref, depth, gravity_m_s2)
    )


def ridge_push_torque(plate, inputs: BoundaryForceInputs, divergent_mask: np.ndarray, spacing_rad: float) -> np.ndarray:
    """Eq. 9; sum the moments of the spatial ridge-push force vectors."""
    force = ridge_push_force_vectors_n(plate, inputs, divergent_mask, spacing_rad)
    r = inputs.own_points * inputs.planet_radius_m
    return np.cross(r, force).sum(axis=0)


def basal_drag_force_vectors_n(plate, world, spacing_rad: float) -> np.ndarray:
    """Spatial basal-drag force on each owned node, in N, before plate aggregation."""
    own_points, _ = plate.all_points_and_elevation()
    if len(own_points) == 0:
        return np.zeros((0, 3))
    radius_m = float(getattr(plate, "planet_radius_m", lithosphere.PLANET_RADIUS_M))
    own_velocity_m_s = np.cross(plate.omega, own_points) * radius_m / SECONDS_PER_YEAR
    mantle_velocity_m_s = mantle.world_flow_at(world, own_points) * radius_m / SECONDS_PER_YEAR
    basal_coefficient_pa_s_per_m = ASTHENOSPHERE_VISCOSITY_PA_S / SHEAR_ZONE_THICKNESS_M
    return (
        basal_coefficient_pa_s_per_m
        * (mantle_velocity_m_s - own_velocity_m_s)
        * plate.accounting_areas_m2(spacing_rad)[:, None]
    )


def basal_drag_coefficients(plate, world, spacing_rad: float) -> tuple[np.ndarray, np.ndarray]:
    """Eq. 10's basal drag written as its exact affine-in-`omega` form, `tau(omega) = b - K @ omega`,
    over *every* node this plate owns (a body force, not a boundary integral).

    Each node's drag force is `F_i = (mu / d_s) * (v_mantle_i - v_plate_i) * A_i` with
    `v_plate_i = (omega x p_i) * R / SECONDS_PER_YEAR` (the real m/s velocity at the planet's
    actual radius `R`), so the whole-plate drag torque `sum_i (R p_i) x F_i` is affine in
    `omega`:

        K = sum_i c_i (I3 - p_i p_i^T)      -- symmetric, positive-semidefinite
        b = sum_i c_i p_i x flow_i          -- `flow_i` = mantle.flow_at, this codebase's rad/yr units
        c_i = (mu / d_s) * A_i * R^2 / SECONDS_PER_YEAR

    (`c`'s `R^2 / SECONDS_PER_YEAR` folds in the two rad/yr-to-m/s conversions (`v_mantle_i` and
    `v_plate_i` each contribute one power of `R / SECONDS_PER_YEAR`) plus the `R` lever arm;
    `sum_i p_i x (omega x p_i) == (sum_i I3 - p_i p_i^T) @ omega`.)

    Split out from the plain torque so `integrate_omega` can treat this term *implicitly*: it
    is by far the stiffest in the balance -- the asthenosphere coupling relaxes a plate toward
    the local mantle-flow rate in a small fraction of one tectonic step, so an explicit Euler
    step on it overshoots by ~19 orders of magnitude and `clamp_rate` then pins every plate at
    `MAX_PLATE_RATE` on step one, forever (the historical "every plate railed at MAX" bug)."""
    own_points, _ = plate.all_points_and_elevation()
    if len(own_points) == 0:
        return np.zeros(3), np.zeros((3, 3))
    # (N,) -- `c` above per node, each with its own area `A_i` (`plate.accounting_areas_m2`).
    c = (
        (ASTHENOSPHERE_VISCOSITY_PA_S / SHEAR_ZONE_THICKNESS_M)
        * plate.accounting_areas_m2(spacing_rad)
        * float(getattr(plate, "planet_radius_m", lithosphere.PLANET_RADIUS_M))**2
        / SECONDS_PER_YEAR
    )
    flow = mantle.world_flow_at(world, own_points)
    b = np.einsum("n,ni->i", c, np.cross(own_points, flow))
    k = c.sum() * np.eye(3) - np.einsum("n,ni,nj->ij", c, own_points, own_points)
    return b, k


def basal_drag_torque(plate, world, spacing_rad: float) -> np.ndarray:
    """Eq. 10's basal drag evaluated at the plate's current `omega` -- `b - K @ omega` from
    `basal_drag_coefficients`. A standalone entry point for tests / callers that just want the
    torque; `shift_plate` itself uses the split `(b, K)` form for implicit integration."""
    b, k = basal_drag_coefficients(plate, world, spacing_rad)
    return b - k @ plate.omega


def contact_drag_pa_s_per_m(
    plate,
    inputs: BoundaryForceInputs,
    collision_mask: np.ndarray,
    spacing_rad: float,
    craton_m: np.ndarray | None = None,
    jam: np.ndarray | None = None,
    *,
    contact_gain: float = 1.0,
    craton_gain: float = 1.0,
) -> np.ndarray:
    """Per node, the contact drag coefficient in Pa*s/m: traction per unit relative velocity.

    `eta_i = CONTACT_RESISTANCE_N_PER_M * dL_i / (A_i * v_ref)`, where `dL_i` is this row's
    shared front-node length and `A_i` its accounting area. Integrating `eta_i * A_i * v_ref`
    returns the stated force per represented boundary metre (RFC 0008, #468). g is the largest of the
    contact's jam factor (`jam`, from `contact_jam_factor`, #400) and, at contested nodes
    (`collision_mask`), the node's relief factor (COLLISION_RELIEF_FRICTION_SCALE_M) and the
    contact's craton strength (`craton_m`, per node the weaker side's `craton_crust_m`), so it
    stays in [0, 1]: one bounded factor in place of the multiplicative overlap, relief and
    craton gains tuned against the old inert coefficient. A contact with no buoyant crust
    forced down, no relief and no craton resists with nothing until relief builds, as
    Copley's resistance comes from mountain building. `contact_gain` scales the whole
    brake and `craton_gain` only its craton component (the live tuners are the world's
    `contact_drag_multiplier`/`craton_drag_multiplier`, #760); both are 1.0-exact no-ops."""
    n = len(inputs.own_points)
    factor = np.zeros(n) if jam is None else np.asarray(jam, dtype=float).copy()
    if np.any(collision_mask):
        rho_c = lithosphere.node_crust_density(inputs.own_crust_type_codes[collision_mask], plate.crust_type)
        max_z = lithosphere.max_elevation_m(float(getattr(plate, "surface_gravity_m_s2", lithosphere.GRAVITY_M_S2)))
        elevation = lithosphere.isostatic_elevation(
            inputs.own_hc[collision_mask], inputs.own_hm[collision_mask], rho_c, max_elevation_m=max_z,
        )
        relief = np.clip(elevation - CONTINENTAL_REFERENCE_ELEVATION_M, 0.0, None)
        relief_factor = np.clip(relief / COLLISION_RELIEF_FRICTION_SCALE_M, 0.0, 1.0)
        craton_factor = cratons.strength(craton_m[collision_mask]) if craton_m is not None else 0.0
        factor[collision_mask] = np.maximum(factor[collision_mask], np.maximum(relief_factor, craton_gain * craton_factor))
    factor = np.clip(factor, 0.0, 1.0)
    v_ref_m_per_s = CONTACT_RESISTANCE_REF_CM_PER_YR * 0.01 / SECONDS_PER_YEAR
    node_area_m2 = plate.accounting_areas_m2(spacing_rad)
    boundary_length_m = front_boundary_node_length_m(inputs, spacing_rad)
    return contact_gain * CONTACT_RESISTANCE_N_PER_M * boundary_length_m / (node_area_m2 * v_ref_m_per_s) * factor


def collision_drag_coefficients(
    plate,
    inputs: BoundaryForceInputs,
    collision_mask: np.ndarray,
    spacing_rad: float,
    craton_m: np.ndarray | None = None,
    jam: np.ndarray | None = None,
    *,
    contact_gain: float = 1.0,
    craton_gain: float = 1.0,
) -> tuple[np.ndarray, np.ndarray]:
    """Resistive drag at continent-continent contested nodes (`collision_mask`) and jammed
    contacts (`jam`), in `basal_drag_coefficients`' own affine `tau(omega) = b - K @ omega`
    form, with each node's coefficient from `contact_drag_pa_s_per_m`.

    GitHub issue #176: this used to be a standalone torque handed to `integrate_omega` as an
    explicit forcing term, though it was already affine in omega (`relative = v_self -
    v_neighbor`, linear in `plate.omega`). The implicit basal-drag term is stiff enough to swamp
    *any* purely explicit torque, so raising its gains barely moved a #176 sweep. In the same
    `(b, K)` form `basal_drag_coefficients`/`slab_drag_coefficient_matrix` use, `shift_plate`
    folds it into `drag_k`, where it competes with basal drag on equal footing. Being implicit
    and linear in the relative velocity, it slows a driven plate toward the speed where driving
    and resistance balance but never reverses it in one step."""
    if len(inputs.own_points) == 0:
        return np.zeros(3), np.zeros((3, 3))
    coefficient = contact_drag_pa_s_per_m(
        plate, inputs, collision_mask, spacing_rad, craton_m, jam, contact_gain=contact_gain, craton_gain=craton_gain
    )
    drag = coefficient > 0.0
    if not np.any(drag):
        return np.zeros(3), np.zeros((3, 3))
    own_points = inputs.own_points[drag]
    neighbor_omega = inputs.neighbor_omega[drag]
    area_m2 = plate.accounting_areas_m2(spacing_rad)[drag]
    c = coefficient[drag] * area_m2 * float(getattr(plate, "planet_radius_m", lithosphere.PLANET_RADIUS_M))**2 / SECONDS_PER_YEAR
    raw_neighbor = np.cross(neighbor_omega, own_points)  # rad/yr-equivalent, not yet real m/s -- see basal_drag_coefficients
    b = np.einsum("n,ni->i", c, np.cross(own_points, raw_neighbor))
    k = np.einsum("n,nij->ij", c, np.eye(3)[None, :, :] - np.einsum("ni,nj->nij", own_points, own_points))
    return b, k


def contact_drag_force_vectors_n(
    plate,
    inputs: BoundaryForceInputs,
    collision_mask: np.ndarray,
    spacing_rad: float,
    craton_m: np.ndarray | None = None,
    jam: np.ndarray | None = None,
    *,
    contact_gain: float = 1.0,
    craton_gain: float = 1.0,
) -> np.ndarray:
    """Spatial contact/jam drag forces on all own nodes, in N."""
    force = np.zeros_like(inputs.own_points, dtype=float)
    coefficient = contact_drag_pa_s_per_m(
        plate, inputs, collision_mask, spacing_rad, craton_m, jam, contact_gain=contact_gain, craton_gain=craton_gain
    )
    active = coefficient > 0.0
    if np.any(active):
        relative_velocity_m_s = (
            np.cross(inputs.neighbor_omega[active] - plate.omega, inputs.own_points[active])
            * float(getattr(plate, "planet_radius_m", lithosphere.PLANET_RADIUS_M))
            / SECONDS_PER_YEAR
        )
        force[active] = (
            coefficient[active, None]
            * plate.accounting_areas_m2(spacing_rad)[active, None]
            * relative_velocity_m_s
        )
    return force


def gather_per_node_force_field(
    plate,
    world,
    inputs: BoundaryForceInputs,
    spacing_rad: float,
    subducting_mask: np.ndarray,
    divergent_mask: np.ndarray,
    collision_mask: np.ndarray,
    craton_m: np.ndarray | None = None,
    jam: np.ndarray | None = None,
) -> PerNodeForceField:
    """Return the existing torque engine's force terms before spatial aggregation.

    The resulting node vectors preserve each source's existing units and formulation. They
    are inputs to a later internal-load calculation, not a local stress estimate themselves.
    """
    areas_m2 = np.asarray(plate.accounting_areas_m2(spacing_rad), dtype=float)
    return PerNodeForceField(
        points_xyz=np.asarray(inputs.own_points, dtype=float),
        areas_m2=areas_m2,
        slab_pull_n=slab_pull_force_vectors_n(plate, inputs, subducting_mask, spacing_rad),
        slab_drag_n=slab_drag_force_vectors_n(inputs, slab_drag_nodes(plate, inputs, subducting_mask), spacing_rad, plate.omega),
        ridge_push_n=ridge_push_force_vectors_n(plate, inputs, divergent_mask, spacing_rad),
        basal_drag_n=basal_drag_force_vectors_n(plate, world, spacing_rad),
        contact_drag_n=contact_drag_force_vectors_n(
            plate, inputs, collision_mask, spacing_rad, craton_m, jam,
            contact_gain=world.contact_drag_multiplier, craton_gain=world.craton_drag_multiplier,
        ),
        planet_radius_m=float(getattr(plate, "planet_radius_m", lithosphere.PLANET_RADIUS_M)),
    )


def collision_friction_torque(
    plate,
    inputs: BoundaryForceInputs,
    collision_mask: np.ndarray,
    spacing_rad: float,
    craton_m: np.ndarray | None = None,
    jam: np.ndarray | None = None,
    *,
    contact_gain: float = 1.0,
    craton_gain: float = 1.0,
) -> np.ndarray:
    """`collision_drag_coefficients` evaluated at the plate's current `omega` (`b - K @ omega`)
    -- a standalone entry point for tests / callers that just want the resistive torque, same
    role `slab_drag_torque`/`basal_drag_torque` play for their own `(b, K)` splits; `shift_plate`
    itself uses the split form for implicit integration."""
    b, k = collision_drag_coefficients(
        plate, inputs, collision_mask, spacing_rad, craton_m, jam, contact_gain=contact_gain, craton_gain=craton_gain
    )
    return b - k @ plate.omega


def integrate_omega(
    plate,
    explicit_torque: np.ndarray,
    drag_b: np.ndarray,
    drag_k: np.ndarray,
    inertia_tensor: np.ndarray,
    years: float,
) -> np.ndarray:
    """One angular-velocity step, implicit in the stiff basal-drag term and explicit in the
    rest:

        (I + g K) omega_new = I omega_old + g (tau_explicit + b)        g = years * SECONDS_PER_YEAR**2

    `(drag_b, drag_k)` is `basal_drag_coefficients`' own affine split of Eq. 10's drag (plus
    `slab_drag_coefficient_matrix`/`collision_drag_coefficients`, folded into the same `drag_k`/
    `drag_b` by `shift_plate` for the same reason -- see `collision_drag_coefficients`' own
    docstring for why an explicit torque structurally can't compete with this implicit term),
    `tau(omega) = b - K @ omega`; `explicit_torque` is every other (bounded, geometry-driven)
    torque. Backward Euler on the drag term is unconditionally stable for any `years` -- an
    explicit step on it does not converge at any step size this simulation uses (see
    `basal_drag_coefficients`). Reduces to the old explicit `omega_old + g I^-1 tau` when
    `K = 0, b = 0`. The final `mantle.clamp_rate` (same physical speed bounds v1 enforced) is
    unchanged."""
    g = years * SECONDS_PER_YEAR**2
    lhs = inertia_tensor + g * drag_k
    rhs = inertia_tensor @ plate.omega + g * (explicit_torque + drag_b)
    try:
        new_omega = np.linalg.solve(lhs, rhs)
    except np.linalg.LinAlgError:
        # Near-empty / degenerate-footprint plate -> singular system; damp the diagonal rather
        # than crash the whole step.
        lhs_reg = lhs + 1e-6 * np.trace(lhs) * np.eye(3)
        new_omega = np.linalg.solve(lhs_reg, rhs)
    return mantle.clamp_rate(
        new_omega, planet_radius_km=float(getattr(plate, "planet_radius_m", lithosphere.PLANET_RADIUS_M)) / 1000.0,
    )


BOUNDARY_FORCE_REACH_MULTIPLIER = 3.0  # multiples of spacing_rad -- how boundary-local slab-pull/ridge-push/collision are


def boundary_force_reach_rad(spacing_rad: float) -> float:
    """Configured width of the boundary-local force integration band."""
    return BOUNDARY_FORCE_REACH_MULTIPLIER * spacing_rad

# Motion-based boundary classification (see classify_boundary_nodes). A near-boundary node
# whose closing rate is within +-this of zero is a transform (strike-slip) contact; faster
# than this and converging -> convergent, faster and opening -> divergent. 1 cm/yr in real
# m/s -- the same physical threshold `boundary.TRANSFORM_RATE_THRESHOLD` (1 cm/yr in rad/yr)
# expresses for merge_split's own closing-rate test, restated in the m/s units
# `rheology.normal_closing_rate_m_per_s` returns.
BOUNDARY_TRANSFORM_RATE_M_PER_S = 0.01 / SECONDS_PER_YEAR


def boundary_closing_rate_m_per_s(plate, inputs: BoundaryForceInputs) -> np.ndarray:
    """Per own-node relative closing rate against the nearest neighbour plate, in real m/s
    (positive = converging). Thin wrapper over `rheology.normal_closing_rate_m_per_s` so
    `classify_boundary_nodes` here and `quad_tectonics.deform` share one call/convention."""
    from . import rheology

    n = len(inputs.own_points)
    if n == 0:
        return np.zeros(0)
    return rheology.normal_closing_rate_m_per_s(
        np.asarray(plate.omega, dtype=float), inputs.neighbor_omega, inputs.own_points, effective_direction(inputs),
        inputs.planet_radius_m,
    )


def closing_rate_under(omegas: dict[int, np.ndarray], plate, neighbours: list, inputs: BoundaryForceInputs) -> np.ndarray:
    """`boundary_closing_rate_m_per_s` under trial angular velocities instead of the plates'
    own: the read-only reads of a motion solve, or of a save, at generation or after it."""
    from . import rheology

    neighbour_omega = np.zeros_like(inputs.neighbor_omega)
    for neighbour in neighbours:
        mask = inputs.neighbor_plate_id == neighbour.plate_id
        if np.any(mask):
            neighbour_omega[mask] = omegas[neighbour.plate_id]
    return rheology.normal_closing_rate_m_per_s(
        omegas[plate.plate_id], neighbour_omega, inputs.own_points, effective_direction(inputs), inputs.planet_radius_m,
    )


def contested_boundary_mask(
    plate, neighbours: list, inputs: BoundaryForceInputs, reach_rad: float, cache: BoundarySearchCache | None = None
) -> np.ndarray:
    """Geometric overlap test: nodes falling inside some neighbour's polygon."""
    n = len(inputs.own_points)
    if n == 0 or not neighbours:
        return np.zeros(n, dtype=bool)
    own_points = inputs.own_points

    consider = inputs.dist_to_neighbor <= reach_rad
    for neighbour in neighbours:
        if cache is None:
            npts, _ = neighbour.all_points_and_elevation()
            if len(npts) == 0:
                continue
            centroid, radius = geometry.bounding_sphere(npts)
        else:
            sphere = cache.sphere(neighbour)
            if sphere is None:
                continue
            centroid, radius = sphere
        consider |= geometry.angular_distance(own_points, centroid) <= radius

    contested = np.zeros(n, dtype=bool)
    if np.any(consider):
        if cache is None:
            consider_points = own_points[consider]
            consider_contested = np.zeros(len(consider_points), dtype=bool)
            for neighbour in neighbours:
                consider_contested |= neighbour.contains_batch(consider_points)
                if np.all(consider_contested):
                    break
            contested[consider] = consider_contested
        else:
            for neighbour in neighbours:
                contested |= cache.inside(plate, neighbour, own_points, consider)
                if np.all(contested[consider]):
                    break
    return contested


def classify_boundary_nodes(
    plate,
    neighbours: list,
    inputs: BoundaryForceInputs,
    reach_rad: float,
    cache: BoundarySearchCache | None = None,
    *,
    contested: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """(convergent, divergent, transform, contested) for this plate's own nodes.

    `contested` is the geometric test (a node currently falls inside some neighbour's
    polygon) -- still the trigger for node deletion / continental retreat, and still widened
    by the bounding-sphere prefilter so a plate that has slid *deep* over a neighbour is
    caught (see below). The other three partition this plate's near-boundary band
    (`dist_to_neighbor <= reach_rad`) by the *sign and size* of the relative closing rate
    (`boundary_closing_rate_m_per_s`), not by geometry: a boundary that is genuinely
    converging builds an orogen before any polygon overlap accumulates, and a transform
    contact is finally its own class rather than being lumped in with divergence. `contested`
    is folded into `convergent` so a deep overrun still thickens / subducts.

    Computed independently of `deform()` since `shift()` runs *before* `deform()` each step
    and needs its own read of the *pre-rotation* configuration to size this step's forces.

    When `inputs.front_id` is populated and `contested` contains unfronted nodes, this updates
    `inputs.front_id`, `inputs.front_normal`, `inputs.front_length_m`, and
    `inputs.front_neighbor_plate_id` in place before computing closing rates."""
    n = len(inputs.own_points)
    if n == 0 or not neighbours:
        z = np.zeros(n, dtype=bool)
        return z, z.copy(), z.copy(), z.copy()
    if contested is None:
        contested = contested_boundary_mask(plate, neighbours, inputs, reach_rad, cache)
    if inputs.front_id is not None and np.any(contested):
        from . import contact_fronts

        contact_fronts.assign_contested_to_inputs(plate, inputs, contested, reach_rad=reach_rad)

    # Motion partition of the near-boundary band (not the deep-overlap extension above -- an
    # uncontested deep-interior node is just interior, not an active boundary).
    band = inputs.dist_to_neighbor <= reach_rad
    closing = boundary_closing_rate_m_per_s(plate, inputs)
    thr = BOUNDARY_TRANSFORM_RATE_M_PER_S
    convergent = (band & (closing > thr)) | contested
    divergent = band & ~convergent & (closing < -thr)
    transform = band & ~convergent & ~divergent
    return convergent, divergent, transform, contested


def apply_omega_and_rotate(plate, old_points: np.ndarray, omega: np.ndarray, years: float) -> float:
    """Set a solved or prescribed rate, rotate a plate, and report its max node displacement.

    `old_points` is the plate's pre-rotation node cloud, already captured by the batch caller.
    """
    plate.set_omega(omega)
    increment = geometry.rotation_matrix_from_omega(plate.omega, years)
    plate.rotate(increment)
    new_points, _ = plate.all_points_and_elevation()
    return float(geometry.angular_distance(old_points, new_points).max())


def continental_contact_mask(plate, inputs: BoundaryForceInputs, contested: np.ndarray) -> np.ndarray:
    """The contested nodes that are a continent-continent contact, the ones contact drag brakes:
    the node's own crust and its nearest neighbour node's are both continental. Node by node,
    not by either plate's majority type (RFC 0009, #447)."""
    return contested & own_is_continental(plate, inputs) & ~inputs.neighbor_is_oceanic


def contact_craton_m(plate, neighbours: list, inputs: BoundaryForceInputs) -> np.ndarray:
    """Per node of `plate`, the craton of the weaker side of its contact: the lesser of its own
    `craton_crust_m` and that at its nearest neighbour node (`inputs.neighbor_node_index`),
    so both plates at one contact are braked alike (`contact_drag_pa_s_per_m`). Zero
    where there is no neighbour."""
    own = plate.collect("craton_crust_m")
    other = np.zeros(len(own))
    for neighbour in neighbours:
        mine = inputs.neighbor_plate_id == neighbour.plate_id
        if np.any(mine):
            other[mine] = neighbour.collect("craton_crust_m")[inputs.neighbor_node_index[mine]]
    return np.minimum(own, other)


def contact_jam_factor(plate, world, neighbours: list, inputs: BoundaryForceInputs, reach_rad: float) -> np.ndarray:
    """Per node of `plate`, the jam factor j of its contact (RFC 0008, #400): its own where it
    is in the jam mask (`jam_mask`), or that of the neighbour's nearest node
    (`inputs.neighbor_node_index`, as `contact_craton_m` reads) where that node is
    continental-coded and forced down, whichever is larger. Both plates at a jammed contact so
    feel one resistance, equal and opposite: the upper plate is never in the jam mask itself,
    but reads the lower plate's j across the contact.

    The neighbour's node is forced down where it is a lower-plate cell, or where the neighbour
    has a slab under this plate: an oceanic-coded nearest node of it at a contact with this
    plate that isn't diverging, the mirror of `slab_attached_continent` read from this side (#447)."""
    n = len(inputs.own_points)
    own = np.where(jam_mask(plate, inputs, forced_down_mask(plate, world, inputs, reach_rad), reach_rad), jam_factor(continental_crust_m(plate, inputs)), 0.0)
    other = np.zeros(n)
    jam_contact = _jam_contact(plate, inputs, reach_rad)
    if getattr(inputs, "slab_couplings_enabled", False):
        nbr_attached = attached_to_neighbor_front_mask(plate, inputs)
        behind_slab = _same_front_slab_mask(inputs, nbr_attached & jam_contact)
    else:
        behind_slab = _faces_slab_neighbour(inputs, inputs.neighbor_is_oceanic & jam_contact)
    for neighbour in neighbours:
        mine = inputs.neighbor_plate_id == neighbour.plate_id
        if not np.any(mine):
            continue
        idx = inputs.neighbor_node_index[mine]
        continental = ~inputs.neighbor_is_oceanic[mine]
        down = lower_plate_mask(neighbour, world, len(neighbour.cell_keys))[idx] | behind_slab[mine]
        hc = neighbour.collect("crustal_thickness_m")[idx]
        other[mine] = np.where(continental & down, jam_factor(hc), 0.0)
    return np.maximum(own, np.where(jam_contact, other, 0.0))


def add_contact_drag_side(
    pair_side_k: dict[tuple[int, int], dict[int, np.ndarray]],
    plate, world, neighbours: list, inputs: BoundaryForceInputs,
    collision_mask: np.ndarray, spacing_rad: float, reach_rad: float,
) -> None:
    """Collect this plate's resistance matrix for each pair before averaging the two sides."""
    jam = contact_jam_factor(plate, world, neighbours, inputs, reach_rad)
    craton_m = contact_craton_m(plate, neighbours, inputs)
    for neighbour in neighbours:
        pair = (min(plate.plate_id, neighbour.plate_id), max(plate.plate_id, neighbour.plate_id))
        # Jam acts even outside the contested mask. Restrict it independently or every
        # neighbour in the search cache inherits the same jammed edge (#1457).
        facing = inputs.neighbor_plate_id == neighbour.plate_id
        _, k_side = collision_drag_coefficients(
            plate, inputs, collision_mask & facing, spacing_rad, craton_m, np.where(facing, jam, 0.0),
            contact_gain=world.contact_drag_multiplier, craton_gain=world.craton_drag_multiplier,
        )
        pair_side_k.setdefault(pair, {})[plate.plate_id] = k_side


def capture_solve_inputs(plate, inputs: BoundaryForceInputs, subducting: np.ndarray, spacing_rad: float, reach_rad: float) -> dict:
    """One plate's boundary band as the solve sees it (RFC 0023 G0): per band node its position, neighbour, line weight
    (`boundary_node_length_m`), applied pull in N (zero off the subducting mask), the pull it would have at full
    `SUBDUCTION_LSINK_M` and no ramp if it is a down-going oceanic node (`ref_pull_n`), and the direction to the neighbour."""
    band = (inputs.dist_to_neighbor <= reach_rad) & (inputs.neighbor_plate_id >= 0)
    length = boundary_node_length_m(inputs, spacing_rad)
    pull = np.zeros(len(band))
    pull[subducting] = slab_pull_force_n(plate, inputs, subducting, spacing_rad)
    down = band & ~own_is_continental(plate, inputs)
    ref = np.zeros(len(band))
    if down.any():
        buoyancy = column_buoyancy_pa(
            continental_crust_m(plate, inputs)[down], inputs.column_hm[down], inputs.own_craton_m[down],
            inputs.surface_gravity_m_s2,
        )
        ref[down] = np.clip(buoyancy, 0.0, None) * SUBDUCTION_LSINK_M * length[down] * inputs.forms.pull_fraction
    return {
        "plate_id": plate.plate_id, "area_m2": float(plate.node_areas_m2().sum()), "node": np.flatnonzero(band),
        "points": inputs.own_points[band].copy(), "neighbour": inputs.neighbor_plate_id[band].copy(),
        "length_m": length[band].copy(), "pull_n": pull[band], "ref_pull_n": ref[band],
        "direction": inputs.direction_to_neighbor[band].copy(), "subducting": subducting[band].copy(),
    }


def _basal_dissipation_stats(plate, world, omega: np.ndarray, area: np.ndarray) -> dict[str, float]:
    """Instantaneous basal viscous dissipation (W and W/m^2) for one plate using the
    exact same mantle snapshot and drag coefficient as `basal_drag_coefficients` (#1515)."""
    own_points, _ = plate.all_points_and_elevation()
    total_area = float(area.sum())
    if len(own_points) == 0 or total_area <= 0.0:
        return {"basal_dissipation_w": 0.0, "mean_basal_flux_w_m2": 0.0, "peak_basal_flux_w_m2": 0.0}
    radius_m = float(getattr(plate, "planet_radius_m", lithosphere.PLANET_RADIUS_M))
    plate_v = np.cross(omega, own_points) * (radius_m / SECONDS_PER_YEAR)
    mantle_v = mantle.world_flow_at(world, own_points) * (radius_m / SECONDS_PER_YEAR)
    slip_sq = np.sum((plate_v - mantle_v) ** 2, axis=1)
    flux_w_m2 = (ASTHENOSPHERE_VISCOSITY_PA_S / SHEAR_ZONE_THICKNESS_M) * slip_sq
    total_w = float(flux_w_m2 @ area)
    return {
        "basal_dissipation_w": total_w,
        "mean_basal_flux_w_m2": total_w / total_area,
        "peak_basal_flux_w_m2": float(flux_w_m2.max()),
    }


def _solve_power_audit(
    plates: list,
    omega_flat: np.ndarray,
    driving: np.ndarray,
    driving_terms_by_id: dict[int, dict[str, np.ndarray]],
    drag: np.ndarray,
    contact_torque: np.ndarray,
    contact_force: np.ndarray,
    residual: np.ndarray,
) -> dict[str, float]:
    """Global mechanical work/power balance in W (`tau · omega / s`) for the solve (#1515)."""
    omega_s = omega_flat / SECONDS_PER_YEAR
    omegas = omega_s.reshape(len(plates), 3)
    slab_w = 0.0
    ridge_w = 0.0
    basal_flow_w = 0.0
    for plate, w_vec in zip(plates, omegas, strict=True):
        terms = driving_terms_by_id[plate.plate_id]
        slab_w += float(terms["slab_pull_nm"] @ w_vec)
        ridge_w += float(terms["ridge_push_nm"] @ w_vec)
        basal_flow_w += float(terms["basal_flow_nm"] @ w_vec)
    driving_w = float(driving @ omega_s)
    resistance_w = float((drag @ omega_flat) @ omega_s)
    blocked_contact_w = float((contact_torque @ contact_force) @ omega_s)
    residual_w = float(residual @ omega_s)
    return {
        "driving_power_w": driving_w,
        "slab_pull_power_w": slab_w,
        "ridge_push_power_w": ridge_w,
        "basal_flow_power_w": basal_flow_w,
        "resistance_power_w": resistance_w,
        "blocked_contact_power_w": blocked_contact_w,
        "residual_power_w": residual_w,
        "power_balance_residual_w": resistance_w - driving_w - blocked_contact_w - residual_w,
    }


def _ensure_temporary_flow_snapshot(world) -> bool:
    """Cache `slab_flow_snapshot` for an un-stepped solve so multi-plate solves build the kernel once."""
    if not getattr(world, "slab_flow_enabled", False) or getattr(world, "slab_flow_snapshot", None) is not None:
        return False
    from . import mantle

    world.slab_flow_snapshot = mantle.build_slab_flow_snapshot(world, count_step=False)
    return True


def solve_plates_quasistatic(
    world, *, dt_yr: float = 0.0, diagnostics: dict | None = None
) -> dict[int, np.ndarray]:
    """Assemble and solve one coupled motion system without changing plate geometry.

    Basal and slab drag remain plate-local. Contact drag is assembled once per plate pair
    from the mean of both sides' discretized resistance matrices, treating a missing side as
    zero, then enters as the
    symmetric block ``[[K, -K], [-K, K]]``. Frozen blocked edges also supply one shared
    normal force each, bounded by the weaker side's lithospheric strength. The solve is
    quasi-static: inertia and the per-plate rate clamp do not create motion or hide a
    force-balance residual.
    """
    from . import contact_fronts, slabs
    from .quasistatic import contact_force_at_capacity, solve_quasistatic_contacts

    contact_fronts.ensure_fronts(world)
    created_flow_snapshot = _ensure_temporary_flow_snapshot(world)
    try:
        return _solve_plates_quasistatic_impl(
            world, dt_yr=dt_yr, diagnostics=diagnostics,
            contact_force_at_capacity=contact_force_at_capacity,
            solve_quasistatic_contacts=solve_quasistatic_contacts,
            slabs=slabs,
        )
    finally:
        if created_flow_snapshot:
            world.slab_flow_snapshot = None


def _solve_plates_quasistatic_impl(
    world, *, dt_yr: float, diagnostics: dict | None,
    contact_force_at_capacity, solve_quasistatic_contacts, slabs,
) -> dict[int, np.ndarray]:
    spacing_rad = line_spacing_rad(world.node_density)
    reach_rad = boundary_force_reach_rad(spacing_rad)
    plates = sorted((p for p in world.plates if p.node_count() > 0), key=lambda p: p.plate_id)
    count = len(plates)
    if not count:
        return {plate.plate_id: np.asarray(plate.omega, dtype=float).copy() for plate in world.plates}
    index_by_id = {p.plate_id: i for i, p in enumerate(plates)}
    cache = world.boundary_search_cache
    if cache is None:
        cache = BoundarySearchCache()
        world.boundary_search_cache = cache

    dimension = 3 * count
    drag = np.zeros((dimension, dimension), dtype=float)
    driving = np.zeros(dimension, dtype=float)
    inputs_by_id: dict[int, BoundaryForceInputs] = {}
    neighbours_by_id: dict[int, list] = {}
    classified_by_id: dict[int, tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = {}
    pair_side_k: dict[tuple[int, int], dict[int, np.ndarray]] = {}
    boundary_inputs_by_id: dict[int, dict] = {}
    driving_terms_by_id: dict[int, dict[str, np.ndarray]] = {}
    forms = force_forms(world)

    for plate in plates:
        neighbours = cache.neighbours(plate, plates, reach_rad)
        inputs = gather_boundary_force_inputs(
            plate, neighbours, spacing_rad, reach_rad, cache, world=world, skip_solve_cache_fallback=True
        )
        apply_force_forms(world, plate, neighbours, inputs, forms)
        neighbours_by_id[plate.plate_id] = neighbours
        inputs_by_id[plate.plate_id] = inputs
        classified_by_id[plate.plate_id] = classify_boundary_nodes(plate, neighbours, inputs, reach_rad, cache)

    if getattr(world, "slab_pull_enabled", False):
        slabs.prepare_solve_ribbon_cache(world, inputs_by_id, dt_yr, reach_rad=reach_rad)

    for i, plate in enumerate(plates):
        start = 3 * i
        neighbours = neighbours_by_id[plate.plate_id]
        inputs = inputs_by_id[plate.plate_id]
        convergent, divergent, transform, contested = classified_by_id[plate.plate_id]
        collision_mask = continental_contact_mask(plate, inputs, contested)
        subducting = subducting_boundary_mask(plate, inputs, reach_rad)
        basal_b, local_drag = basal_drag_coefficients(plate, world, spacing_rad)
        local_drag += slab_drag_coefficient_matrix(inputs, slab_drag_nodes(plate, inputs, subducting), spacing_rad)
        drag[start : start + 3, start : start + 3] = local_drag
        if SOLVE_CAPTURE is not None:
            SOLVE_CAPTURE.append(capture_solve_inputs(plate, inputs, subducting, spacing_rad, reach_rad))
        slab_pull = slab_pull_torque(plate, inputs, subducting, spacing_rad)
        ridge_push = ridge_push_torque(plate, inputs, divergent, spacing_rad)
        driving_terms_by_id[plate.plate_id] = {
            "slab_pull_nm": slab_pull,
            "ridge_push_nm": ridge_push,
            "basal_flow_nm": basal_b,
        }
        driving[start : start + 3] = slab_pull + ridge_push + basal_b
        boundary_inputs_by_id[plate.plate_id] = {
            "neighbor_plate_ids": sorted(neighbor.plate_id for neighbor in neighbours),
            "nearest_boundary_node_counts": {
                str(neighbor.plate_id): int(
                    np.count_nonzero(
                        (inputs.neighbor_plate_id == neighbor.plate_id)
                        & np.isfinite(inputs.dist_to_neighbor)
                    )
                )
                for neighbor in neighbours
            },
            "in_reach_nodes": int(np.count_nonzero(np.isfinite(inputs.dist_to_neighbor))),
            "convergent_nodes": int(np.count_nonzero(convergent)),
            "divergent_nodes": int(np.count_nonzero(divergent)),
            "transform_nodes": int(np.count_nonzero(transform)),
            "contested_nodes": int(np.count_nonzero(contested)),
            "continental_collision_nodes": int(np.count_nonzero(collision_mask)),
            "subducting_nodes": int(np.count_nonzero(subducting)),
        }

        add_contact_drag_side(pair_side_k, plate, world, neighbours, inputs, collision_mask, spacing_rad, reach_rad)

    for (plate_a, plate_b), side_matrices in pair_side_k.items():
        if plate_a not in index_by_id or plate_b not in index_by_id:
            continue
        zero = np.zeros((3, 3), dtype=float)
        pair_drag = 0.5 * (side_matrices.get(plate_a, zero) + side_matrices.get(plate_b, zero))
        a = slice(3 * index_by_id[plate_a], 3 * index_by_id[plate_a] + 3)
        b = slice(3 * index_by_id[plate_b], 3 * index_by_id[plate_b] + 3)
        drag[a, a] += pair_drag
        drag[b, b] += pair_drag
        drag[a, b] -= pair_drag
        drag[b, a] -= pair_drag

    contact_torque, contact_closing, contact_capacity, contact_pairs = _all_contact_responses(
        world, plates, inputs_by_id, index_by_id, spacing_rad
    )

    # Debug worlds can prescribe selected plate rates. Eliminate those degrees of freedom
    # before solving so their neighbours feel the same fixed motion from this snapshot. Do
    # this by partitioning the system: setting unit diagonal rows would be ill-conditioned
    # beside physical drag entries many orders larger than one.
    fixed_values: dict[int, float] = {}
    for i, plate in enumerate(plates):
        pinned = world.pinned_omegas.get(plate.plate_id)
        if pinned is not None:
            for axis, value in enumerate(np.asarray(pinned, dtype=float)):
                fixed_values[3 * i + axis] = float(value)
    fixed_indices = np.fromiter(fixed_values, dtype=int, count=len(fixed_values))
    free_mask = np.ones(dimension, dtype=bool)
    free_mask[fixed_indices] = False
    free_indices = np.flatnonzero(free_mask)
    omega_flat = np.zeros(dimension, dtype=float)
    contact_force = np.zeros(len(contact_capacity), dtype=float)
    solver_converged = True
    solver_sweeps = 0
    if fixed_values:
        omega_flat[fixed_indices] = [fixed_values[int(i)] for i in fixed_indices]
    if len(free_indices):
        rhs = driving[free_indices].copy()
        contact_map_free = contact_torque[free_indices]
        closure_map_free = contact_closing[:, free_indices]
        closing_offset = np.zeros(len(contact_capacity), dtype=float)
        if len(fixed_indices):
            rhs -= drag[np.ix_(free_indices, fixed_indices)] @ omega_flat[fixed_indices]
            closing_offset = contact_closing[:, fixed_indices] @ omega_flat[fixed_indices]
        result = solve_quasistatic_contacts(
            drag[np.ix_(free_indices, free_indices)],
            rhs,
            contact_map_free,
            closure_map_free,
            contact_capacity,
            closing_rate_offset=closing_offset,
        )
        omega_flat[free_indices] = result.omega
        solver_converged = result.converged
        solver_sweeps = result.sweeps
        contact_force = result.contact_force_n_per_m
    if not solver_converged:
        logger.warning(
            "Quasi-static plate solve did not converge after %d sweeps (plates=%d, contacts=%d)",
            solver_sweeps,
            count,
            len(contact_capacity),
        )
    if diagnostics is not None:
        overlap_by_plate = plate_geometry.compute_node_overlap(plates)
        contact_rate = contact_closing @ omega_flat
        residual = drag @ omega_flat - driving - contact_torque @ contact_force
        speeds_cm_per_yr = np.linalg.norm(omega_flat.reshape(count, 3), axis=1) * (planet.radius_km(world) * 1000.0) * 100.0
        yielded = contact_force_at_capacity(contact_force, contact_capacity) & (contact_rate > 1e-12)
        plate_rates = []
        total_basal_dissipation_w = 0.0
        peak_basal_flux_w_m2 = 0.0
        for plate, speed in zip(plates, speeds_cm_per_yr, strict=True):
            area = plate.accounting_areas_m2(spacing_rad)
            hc = plate.collect("crustal_thickness_m")
            hm = plate.collect("mantle_lithosphere_thickness_m")
            total_area = float(area.sum())
            plate_idx = index_by_id[plate.plate_id]
            basal_stats = _basal_dissipation_stats(
                plate, world, omega_flat[3 * plate_idx : 3 * plate_idx + 3], area
            )
            total_basal_dissipation_w += basal_stats["basal_dissipation_w"]
            peak_basal_flux_w_m2 = max(peak_basal_flux_w_m2, basal_stats["peak_basal_flux_w_m2"])
            plate_rates.append(
                {
                    "plate_id": plate.plate_id,
                    "rate_cm_per_yr": float(speed),
                    "node_count": plate.node_count(),
                    "accounted_area_km2": total_area / 1_000_000.0,
                    "fraction_planet_area": total_area / planet.sphere_area_m2(world),
                    "overlap_nodes": int(np.count_nonzero(overlap_by_plate[plate.plate_id]["overlap_mask"])),
                    "overlap_partners": {
                        str(partner): count
                        for partner, count in overlap_by_plate[plate.plate_id]["by_partner"].items()
                    },
                    "mean_hc_km": float(np.sum(hc * area) / total_area / 1_000.0),
                    "max_hc_km": float(hc.max(initial=0.0) / 1_000.0),
                    "fraction_hc_at_cap": float(
                        area[hc >= lithosphere.max_crustal_thickness_m(
                            float(getattr(plate, "surface_gravity_m_s2", lithosphere.GRAVITY_M_S2))
                        ) - 1.0].sum() / total_area
                    ),
                    "mean_hm_km": float(np.sum(hm * area) / total_area / 1_000.0),
                    "max_hm_km": float(hm.max(initial=0.0) / 1_000.0),
                    **boundary_inputs_by_id[plate.plate_id],
                    **basal_stats,
                    "driving_torque_components_nm": {
                        name: float(np.linalg.norm(value))
                        for name, value in driving_terms_by_id[plate.plate_id].items()
                    },
                    "resistance_torque_nm": float(
                        np.linalg.norm((drag @ omega_flat)[3 * plate_idx : 3 * plate_idx + 3])
                    ),
                }
            )
        contact_rows = [
            {
                "lower_plate_id": pair[0],
                "upper_plate_id": pair[1],
                "force_n_per_m": float(force),
                "capacity_n_per_m": float(capacity),
                "closing_rate_m_per_s": float(rate),
                "yielded": bool(is_yielded),
            }
            for pair, force, capacity, rate, is_yielded in zip(
                contact_pairs, contact_force, contact_capacity, contact_rate, yielded, strict=True
            )
        ]
        power_audit = _solve_power_audit(
            plates,
            omega_flat,
            driving,
            driving_terms_by_id,
            drag,
            contact_torque,
            contact_force,
            residual,
        )
        diagnostics.update(
            {
                "plates": count,
                "blocked_contacts": len(contact_capacity),
                "yielded_contacts": int(np.count_nonzero(yielded)),
                "solver_converged": solver_converged,
                "solver_sweeps": solver_sweeps,
                "contact_force_max_n_per_m": float(contact_force.max()) if len(contact_force) else 0.0,
                "contact_closing_max_m_per_s": float(contact_rate.max()) if len(contact_rate) else 0.0,
                "driving_torque_norm_nm": float(np.linalg.norm(driving)),
                "residual_torque_norm_nm": float(np.linalg.norm(residual)),
                "max_plate_rate_cm_per_yr": float(speeds_cm_per_yr.max()) if len(speeds_cm_per_yr) else 0.0,
                "median_plate_rate_cm_per_yr": float(np.median(speeds_cm_per_yr)) if len(speeds_cm_per_yr) else 0.0,
                "basal_dissipation_w": total_basal_dissipation_w,
                "peak_basal_flux_w_m2": peak_basal_flux_w_m2,
                **power_audit,
                "plate_rates_cm_per_yr": plate_rates,
                "blocked_contact_responses": contact_rows,
            }
        )
    omegas = omega_flat.reshape(count, 3)
    omega_by_id = {plate.plate_id: omegas[i].copy() for i, plate in enumerate(plates)}
    for plate in world.plates:
        omega_by_id.setdefault(plate.plate_id, np.asarray(plate.omega, dtype=float).copy())
    return omega_by_id


@trace.traced("Solving mantle flow and plate motion", trace.PLATES, user=True)
def shift_plates_quasistatic(world, years: float, *, diagnostics: dict | None = None) -> dict[int, float]:
    """Solve all live plates from one frozen snapshot, then rotate the batch together.

    The returned displacement for every plate is the greatest angular distance its nodes
    moved; empty plates receive zero so the deformation pass can safely visit all plates.
    """
    old_points_by_id = {
        plate.plate_id: plate.all_points_and_elevation()[0]
        for plate in world.plates
        if plate.node_count() > 0
    }
    omega_by_id = solve_plates_quasistatic(world, dt_yr=years, diagnostics=diagnostics)
    distances = {plate.plate_id: 0.0 for plate in world.plates}
    for plate in world.plates:
        if plate.node_count() == 0:
            plate.set_omega(omega_by_id[plate.plate_id])
            continue
        distances[plate.plate_id] = apply_omega_and_rotate(
            plate, old_points_by_id[plate.plate_id], omega_by_id[plate.plate_id], years
        )
    return distances


def _map_frame_masks(current_keys: np.ndarray, masks) -> tuple[np.ndarray, np.ndarray]:
    """Remap frozen polarity-frame per-node masks onto `current_keys` by stable cell key."""
    prev_keys = np.asarray(masks.node_keys)
    current_keys = np.asarray(current_keys)
    if len(current_keys) == 0 or len(prev_keys) == 0:
        return np.full(len(current_keys), -1, dtype=np.int64), np.zeros(len(current_keys), dtype=bool)
    if np.array_equal(prev_keys, current_keys):
        return masks.front_id, masks.retreat_eligible
    # Stable sort + right-side searchsorted matches the old dict comprehension's last-index-wins
    # semantics while avoiding millions of Python dict lookups per step.
    order = np.argsort(prev_keys, kind="stable")
    sorted_prev = prev_keys[order]
    pos = np.searchsorted(sorted_prev, current_keys, side="right") - 1
    mapped = (pos >= 0) & (sorted_prev[np.clip(pos, 0, len(sorted_prev) - 1)] == current_keys)
    frame_index = order[pos[mapped]]
    mapped_front = np.full(len(current_keys), -1, dtype=np.int64)
    mapped_retreat = np.zeros(len(current_keys), dtype=bool)
    mapped_front[mapped] = masks.front_id[frame_index]
    mapped_retreat[mapped] = masks.retreat_eligible[frame_index]
    return mapped_front, mapped_retreat


def _blocked_contact_response(world, plates, inputs_by_id, index_by_id, spacing_rad):
    """Return torque, closing-rate and capacity maps for frozen blocked collision edges."""
    from . import collision_polarity

    frame = world.collision_polarity_frame
    dimension = 3 * len(plates)
    if frame is None or not frame.polarity:
        return np.zeros((dimension, 0)), np.zeros((0, dimension)), np.zeros(0), []

    by_id = {plate.plate_id: plate for plate in plates}
    edge_reach = collision_polarity.CONTACT_EDGE_SPACINGS * spacing_rad
    contact_columns = []
    closing_rows = []
    capacities = []
    contact_pairs = []
    mapped_masks_cache: dict[int, tuple[np.ndarray, np.ndarray]] = {}
    # RFC 0011's G-R candidate values, exercised as hypotheses in G2 (#476).
    resistance_unblocked_n_per_m = 5e12
    resistance_full_craton_n_per_m = 1.5e13
    radius = planet.radius_m(world)

    for front_id, (lower_id, upper_id) in sorted(frame.polarity.items()):
        if lower_id not in by_id or upper_id not in by_id:
            continue
        pair = (lower_id, upper_id)
        side_geometry = {}
        strengths = []
        for plate_id, neighbour_id in (pair, pair[::-1]):
            plate = by_id[plate_id]
            inputs = inputs_by_id[plate_id]
            masks = frame.masks.get(plate_id)
            if masks is None:
                continue
            # The polarity frame is frozen before the previous deform pass. Remap its
            # per-node decisions by stable cell key once per plate; cells created since
            # then have no inherited blocked-front classification in this pilot.
            cached_masks = mapped_masks_cache.get(plate_id)
            if cached_masks is None:
                cached_masks = _map_frame_masks(plate.cell_keys, masks)
                mapped_masks_cache[plate_id] = cached_masks
            mapped_front, mapped_retreat = cached_masks
            neighbour = by_id[neighbour_id]
            own_hc = inputs.own_hc
            neighbour_idx = np.clip(inputs.neighbor_node_index, 0, max(0, neighbour.node_count() - 1))
            other_hc = neighbour.collect("crustal_thickness_m")[neighbour_idx]
            other_craton = neighbour.collect("craton_crust_m")[neighbour_idx]
            own_craton = inputs.own_craton_m
            cap_own = lithosphere.max_crustal_thickness_m(
                float(getattr(plate, "surface_gravity_m_s2", lithosphere.GRAVITY_M_S2))
            )
            cap_other = lithosphere.max_crustal_thickness_m(
                float(getattr(neighbour, "surface_gravity_m_s2", lithosphere.GRAVITY_M_S2))
            )
            blocked = (
                (own_craton > 0.0) & (mapped_retreat | (other_craton > 0.0))
            ) | (own_hc >= cap_own - 1.0) | (other_hc >= cap_other - 1.0)
            use = (
                (mapped_front == front_id)
                & (inputs.neighbor_plate_id == neighbour_id)
                & (inputs.dist_to_neighbor <= edge_reach)
                & blocked
            )
            if not np.any(use):
                continue
            lengths = front_boundary_node_length_m(inputs, spacing_rad)[use]
            total_length = float(lengths.sum())
            if total_length <= 0.0:
                continue
            geometry = np.einsum(
                "n,ni->i",
                lengths,
                np.cross(inputs.own_points[use], effective_direction(inputs)[use]),
            ) / total_length
            side_geometry[plate_id] = (geometry, total_length)
            side_strength = np.minimum(cratons.strength(own_craton[use]), cratons.strength(other_craton[use]))
            strengths.append(float(np.average(side_strength, weights=lengths)))

        if not side_geometry:
            continue
        geometry_candidates = []
        length_candidates = []
        if lower_id in side_geometry:
            geometry_candidates.append(side_geometry[lower_id][0])
            length_candidates.append(side_geometry[lower_id][1])
        if upper_id in side_geometry:
            geometry_candidates.append(-side_geometry[upper_id][0])
            length_candidates.append(side_geometry[upper_id][1])
        shared_geometry = np.mean(geometry_candidates, axis=0)
        blocked_length = float(np.mean(length_candidates))
        if blocked_length <= 0.0 or not strengths:
            continue
        strength = min(strengths)
        capacity = resistance_unblocked_n_per_m + strength * (
            resistance_full_craton_n_per_m - resistance_unblocked_n_per_m
        )

        torque_column = np.zeros(dimension, dtype=float)
        closing_row = np.zeros(dimension, dtype=float)
        lower_start = 3 * index_by_id[lower_id]
        upper_start = 3 * index_by_id[upper_id]
        # Positive q pushes the lower side away from the upper side. The pair receives the
        # same force with opposite sign; the geometry is integrated over blocked edge length.
        torque_column[lower_start : lower_start + 3] = -radius * blocked_length * shared_geometry
        torque_column[upper_start : upper_start + 3] = radius * blocked_length * shared_geometry
        closing_row[lower_start : lower_start + 3] = (
            radius / SECONDS_PER_YEAR
        ) * shared_geometry
        closing_row[upper_start : upper_start + 3] = -(
            radius / SECONDS_PER_YEAR
        ) * shared_geometry
        contact_columns.append(torque_column)
        closing_rows.append(closing_row)
        capacities.append(capacity)
        contact_pairs.append(pair)

    if not capacities:
        return np.zeros((dimension, 0)), np.zeros((0, dimension)), np.zeros(0), []
    return np.column_stack(contact_columns), np.vstack(closing_rows), np.asarray(capacities), contact_pairs


def _all_contact_responses(world, plates, inputs_by_id, index_by_id, spacing_rad):
    contact_torque, contact_closing, contact_capacity, contact_pairs = _blocked_contact_response(
        world, plates, inputs_by_id, index_by_id, spacing_rad
    )
    init_resp = _initiation_resistance_response(world, plates, inputs_by_id, index_by_id, spacing_rad)
    if init_resp is not None:
        it, ic, icap, ipairs = init_resp
        if len(icap):
            contact_torque = np.hstack((contact_torque, it)) if contact_torque.shape[1] else it
            contact_closing = np.vstack((contact_closing, ic)) if contact_closing.shape[0] else ic
            contact_capacity = np.concatenate((contact_capacity, icap)) if len(contact_capacity) else icap
            contact_pairs = [*contact_pairs, *ipairs]
    return contact_torque, contact_closing, contact_capacity, contact_pairs


def _front_side_initiation_geometry(plate, inputs: BoundaryForceInputs, front_id: int, neighbour_id: int, edge_reach: float, spacing_rad: float):
    front_ids = getattr(inputs, "front_id", None)
    if front_ids is None:
        return None
    use = (front_ids == front_id) & (inputs.neighbor_plate_id == neighbour_id) & (inputs.dist_to_neighbor <= edge_reach)
    opp_ids = getattr(inputs, "front_neighbor_plate_id", None)
    if opp_ids is not None:
        use &= opp_ids == neighbour_id
    if not np.any(use):
        return None
    lengths = front_boundary_node_length_m(inputs, spacing_rad)[use]
    total_length = float(lengths.sum())
    if total_length <= 0.0:
        return None
    geom = np.einsum("n,ni->i", lengths, np.cross(inputs.own_points[use], effective_direction(inputs)[use])) / total_length
    has_oceanic = bool(np.any(~own_is_continental(plate, inputs)[use]))
    return geom, total_length, has_oceanic


def _initiation_resistance_response(world, plates, inputs_by_id, index_by_id, spacing_rad):
    """RFC 0023 Pull-onset Rung 2 initiation resistance (`C_X < L_init`): bounded contact capacity
    `R_peak * (1 - C_X / L_init)` on non-divergent oceanic fronts, excluded from `rift_damage`."""
    l_init = float(getattr(world, "slab_init_l_m", 0.0))
    r_peak = float(getattr(world, "slab_init_r_peak_n_per_m", 0.0))
    if not getattr(world, "slab_pull_enabled", False) or l_init <= 0.0 or r_peak <= 0.0:
        return None
    fronts = getattr(world, "contact_fronts", ())
    if not fronts:
        return None
    from . import collision_polarity

    by_id = {plate.plate_id: plate for plate in plates}
    edge_reach = collision_polarity.CONTACT_EDGE_SPACINGS * spacing_rad
    dimension = 3 * len(plates)
    radius = lithosphere.PLANET_RADIUS_M
    cols, rows, caps, pairs = [], [], [], []
    for front in sorted(fronts, key=lambda f: f.front_id):
        if not np.isnan(front.inactive_since_years) or front.boundary_class == "divergent":
            continue
        a_id, b_id = front.plate_ids
        if a_id not in index_by_id or b_id not in index_by_id:
            continue
        c_x = max(0.0, float(front.side_c(front.attached_side))) if front.attached_side >= 0 else 0.0
        if c_x >= l_init:
            continue
        ga = _front_side_initiation_geometry(by_id[a_id], inputs_by_id[a_id], front.front_id, b_id, edge_reach, spacing_rad)
        gb = _front_side_initiation_geometry(by_id[b_id], inputs_by_id[b_id], front.front_id, a_id, edge_reach, spacing_rad)
        if ga is None and gb is None:
            continue
        if not ((ga is not None and ga[2]) or (gb is not None and gb[2])):
            continue
        geom = np.mean([x for x in (ga[0] if ga else None, -gb[0] if gb else None) if x is not None], axis=0)
        length = float(np.mean([x for x in (ga[1] if ga else None, gb[1] if gb else None) if x is not None]))
        if length <= 0.0:
            continue
        col = np.zeros(dimension, dtype=float)
        row = np.zeros(dimension, dtype=float)
        a_sl = slice(3 * index_by_id[a_id], 3 * index_by_id[a_id] + 3)
        b_sl = slice(3 * index_by_id[b_id], 3 * index_by_id[b_id] + 3)
        col[a_sl] = -radius * length * geom
        col[b_sl] = radius * length * geom
        row[a_sl] = (radius / SECONDS_PER_YEAR) * geom
        row[b_sl] = -(radius / SECONDS_PER_YEAR) * geom
        cols.append(col)
        rows.append(row)
        caps.append(r_peak * (1.0 - c_x / l_init))
        pairs.append((a_id, b_id))
    if not caps:
        return None
    return np.column_stack(cols), np.vstack(rows), np.asarray(caps, dtype=float), pairs


def merge_omega(plate_a, inertia_a: np.ndarray, plate_b, inertia_b: np.ndarray) -> np.ndarray:
    """Angular-momentum-conserving blend for a plate merge (quad_merge.py), rather than a
    naive `(omega_a + omega_b) / 2`: L = I @ omega is additive
    across a fusion, so the combined plate's omega is `(I_a + I_b)^-1 @ (L_a + L_b)`, not a
    plain average of two possibly very differently-massed plates' rates."""
    l_total = lithosphere.angular_momentum(inertia_a, plate_a.omega) + lithosphere.angular_momentum(inertia_b, plate_b.omega)
    combined_omega = lithosphere.omega_from_angular_momentum(inertia_a + inertia_b, l_total)
    return mantle.clamp_rate(
        combined_omega,
        planet_radius_km=float(getattr(plate_a, "planet_radius_m", lithosphere.PLANET_RADIUS_M)) / 1000.0,
    )
