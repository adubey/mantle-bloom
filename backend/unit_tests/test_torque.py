import copy
import functools
from types import SimpleNamespace

import numpy as np
import pytest

from app import geometry
from app import cratons, lithosphere, mantle, torque
from app.elevation_lines import CRUST_TYPE_CONTINENTAL, CRUST_TYPE_OCEANIC, line_spacing_rad


class _OceanicPlate:
    """Only slab pull's crust-code resolution reads the plate: inherited codes are oceanic."""

    crust_type = "oceanic"


def test_basal_drag_vanishes_when_plate_matches_mantle_flow():
    """Eq. 10: F = (mu/ds)(v_mantle - v_plate) -- zero relative velocity means zero drag
    force everywhere, hence zero net torque, regardless of how fast the plate itself is
    spinning in absolute terms."""

    class FakePlate:
        crust_type = "continental"

        def __init__(self, omega, points):
            self.omega = omega
            self._points = points

        def all_points_and_elevation(self):
            return self._points, np.zeros(len(self._points))

        def accounting_areas_m2(self, spacing_rad):
            return np.full(len(self._points), lithosphere.node_area_m2(spacing_rad))

    class FakeWorld:
        def __init__(self, omega, points):
            self.mantle_centers = []  # flow_at with no centers returns zero field
            self.omega = omega

    rng = np.random.default_rng(0)
    points = rng.normal(size=(50, 3))
    points /= np.linalg.norm(points, axis=-1, keepdims=True)
    zero_omega = np.zeros(3)
    plate = FakePlate(zero_omega, points)
    world = FakeWorld(zero_omega, points)

    tau = torque.basal_drag_torque(plate, world, spacing_rad=0.02)
    assert np.allclose(tau, 0.0, atol=1e-6)


def test_subducting_mask_only_flags_a_converging_oceanic_boundary():
    """`subducting_boundary_mask` gates slab pull: a continental plate never subducts, and
    even an oceanic plate only feels pull where it is actually converging on its neighbour
    (a ridge or transform stretch, however close, does not pull a slab down -- the bug that
    railed every oceanic plate at MAX_PLATE_RATE)."""

    class FakePlate:
        def __init__(self, crust_type, omega):
            self.crust_type = crust_type
            self.omega = omega

    n = 10
    points = np.tile(np.array([1.0, 0.0, 0.0]), (n, 1))
    direction = np.tile(np.array([0.0, 1.0, 0.0]), (n, 1))  # neighbour is toward +y
    # A plate spinning about +z carries +x-material toward +y -- i.e. toward the neighbour.
    converging_omega = np.array([0.0, 0.0, 2.0 * mantle.MAX_PLATE_RATE])
    inputs = torque.BoundaryForceInputs(
        own_points=points,
        own_hc=np.full(n, 7000.0),
        own_hm=np.full(n, 60_000.0),
        own_crust_type_codes=np.zeros(n, dtype=np.int8),
        dist_to_neighbor=np.full(n, 0.001),
        direction_to_neighbor=direction,
        neighbor_is_oceanic=np.zeros(n, dtype=bool),
        neighbor_omega=np.zeros((n, 3)),
    )
    reach = 0.01

    assert not torque.subducting_boundary_mask(FakePlate("continental", converging_omega), inputs, reach).any()
    assert torque.subducting_boundary_mask(FakePlate("oceanic", converging_omega), inputs, reach).all()
    # Same geometry, spinning the other way -> the boundary is diverging, no slab pull.
    assert not torque.subducting_boundary_mask(FakePlate("oceanic", -converging_omega), inputs, reach).any()


@pytest.mark.parametrize("density", [1.0, 4.0])
@pytest.mark.parametrize("band_rows", [1, 4])
def test_boundary_load_equations_integrate_once_per_front_node(density, band_rows):
    """RFC 0012 #468: line loads are invariant to density and the number of rows sampling
    each front node. This checks the physical force per boundary metre for all four terms."""
    spacing = line_spacing_rad(density)
    ds = spacing * lithosphere.PLANET_RADIUS_M
    front_count = 8
    n = front_count * band_rows
    points = np.tile(np.array([[1.0, 0.0, 0.0]]), (n, 1))
    hm = 20_000.0
    inputs = torque.BoundaryForceInputs(
        own_points=points,
        own_hc=np.full(n, lithosphere.REFERENCE_HC_OCEANIC_M),
        own_hm=np.full(n, hm),
        own_crust_type_codes=np.full(n, CRUST_TYPE_OCEANIC, dtype=np.int8),
        dist_to_neighbor=np.full(n, spacing),
        direction_to_neighbor=np.tile(np.array([[0.0, 1.0, 0.0]]), (n, 1)),
        neighbor_is_oceanic=np.ones(n, dtype=bool),
        neighbor_omega=np.zeros((n, 3)),
        neighbor_plate_id=np.full(n, 2, dtype=np.int64),
        neighbor_node_index=np.repeat(np.arange(front_count, dtype=np.int64), band_rows),
        own_craton_m=np.zeros(n),
    )

    class FakePlate:
        crust_type = "oceanic"
        omega = np.zeros(3)

        def accounting_areas_m2(self, spacing_rad):
            return np.full(n, lithosphere.node_area_m2(spacing_rad))

    plate = FakePlate()
    full_band = np.ones(n, dtype=bool)
    boundary_length = front_count * ds
    column_buoyancy = torque.column_buoyancy_pa(np.zeros(n), inputs.own_hm, inputs.own_craton_m)[0]
    pull_per_m = torque.slab_pull_force_n(plate, inputs, full_band, spacing).sum() / boundary_length
    assert pull_per_m == pytest.approx(max(0.0, column_buoyancy) * torque.SUBDUCTION_LSINK_M)

    drag_k = torque.slab_drag_coefficient_matrix(inputs, full_band, spacing)
    slab_eta = torque.SLAB_MANTLE_VISCOSITY_PA_S / torque.SHEAR_ZONE_THICKNESS_M
    expected_drag_k_per_m = slab_eta * torque.SUBDUCTION_LSINK_M * lithosphere.PLANET_RADIUS_M**2 / torque.SECONDS_PER_YEAR
    assert drag_k[1, 1] / boundary_length == pytest.approx(expected_drag_k_per_m)

    z = lithosphere.isostatic_elevation(inputs.own_hc[:1], inputs.own_hm[:1], lithosphere.RHO_OCEANIC_CRUST)[0]
    relief = max(0.0, z - torque.ABYSSAL_PLAIN_REFERENCE_ELEVATION_M)
    ridge_push_per_m = -torque.ridge_push_torque(plate, inputs, full_band, spacing)[2] / lithosphere.PLANET_RADIUS_M / boundary_length
    expected_push = 0.5 * lithosphere.GRAVITY_M_S2 * (lithosphere.RHO_ASTHENOSPHERE - lithosphere.RHO_WATER) * relief**2
    assert ridge_push_per_m == pytest.approx(expected_push)

    v_ref = torque.CONTACT_RESISTANCE_REF_CM_PER_YR * 0.01 / torque.SECONDS_PER_YEAR
    contact_coeff = torque.contact_drag_pa_s_per_m(plate, inputs, full_band, spacing, jam=full_band)
    contact_per_m = (contact_coeff * plate.accounting_areas_m2(spacing) * v_ref).sum() / boundary_length
    assert contact_per_m == pytest.approx(torque.CONTACT_RESISTANCE_N_PER_M)


def test_spatial_force_field_preserves_each_existing_torque_term():
    """The spatial load interface must reproduce the same plate torque as the legacy terms."""
    spacing = line_spacing_rad(1.0)
    points = np.array([[1.0, 0.0, 0.0], [0.99, 0.1, 0.0], [0.99, 0.0, 0.1]], dtype=float)
    points /= np.linalg.norm(points, axis=1, keepdims=True)
    n = len(points)
    tangents = np.cross(np.tile(np.array([[0.0, 0.0, 1.0]]), (n, 1)), points)
    tangents /= np.linalg.norm(tangents, axis=1, keepdims=True)
    inputs = torque.BoundaryForceInputs(
        own_points=points,
        own_hc=np.full(n, lithosphere.REFERENCE_HC_OCEANIC_M),
        own_hm=np.full(n, 60_000.0),
        own_crust_type_codes=np.full(n, CRUST_TYPE_OCEANIC, dtype=np.int8),
        dist_to_neighbor=np.full(n, spacing),
        direction_to_neighbor=tangents,
        neighbor_is_oceanic=np.ones(n, dtype=bool),
        neighbor_omega=np.tile(np.array([[0.0, 0.0, 1e-9]]), (n, 1)),
        neighbor_plate_id=np.full(n, 2, dtype=np.int64),
        neighbor_node_index=np.arange(n, dtype=np.int64),
    )

    class FakePlate:
        crust_type = "oceanic"

        def __init__(self):
            self.omega = np.array([0.0, 0.0, -1e-9])

        def all_points_and_elevation(self):
            return points, np.zeros(n)

        def accounting_areas_m2(self, spacing_rad):
            return np.full(n, lithosphere.node_area_m2(spacing_rad))

    class FakeWorld:
        mantle_centers = []
        # Mirrors World's untuned defaults (#760): this fake stands in for a
        # world whose tuners were never touched.
        contact_drag_multiplier = 1.0
        craton_drag_multiplier = 1.0

    plate = FakePlate()
    subducting = np.ones(n, dtype=bool)
    divergent = np.ones(n, dtype=bool)
    collision = np.ones(n, dtype=bool)
    jam = np.ones(n, dtype=bool)
    field = torque.gather_per_node_force_field(
        plate, FakeWorld(), inputs, spacing, subducting, divergent, collision, jam=jam
    )

    expected_torque = (
        torque.slab_pull_torque(plate, inputs, subducting, spacing)
        + torque.slab_drag_torque(plate, inputs, subducting, spacing)
        + torque.ridge_push_torque(plate, inputs, divergent, spacing)
        + torque.basal_drag_torque(plate, FakeWorld(), spacing)
        + torque.collision_friction_torque(plate, inputs, collision, spacing, jam=jam)
    )
    np.testing.assert_allclose(field.torque_nm, expected_torque, rtol=1e-12, atol=1e-6)
    assert field.total_n.shape == (n, 3)
    assert field.total_traction_pa.shape == (n, 3)
    for contribution in (field.slab_pull_n, field.slab_drag_n, field.ridge_push_n, field.basal_drag_n, field.contact_drag_n):
        assert contribution.shape == (n, 3)
        assert np.all(np.isfinite(contribution))


def test_slab_pull_is_zero_without_a_subducting_node():
    n = 10
    inputs = torque.BoundaryForceInputs(
        own_points=np.tile(np.array([1.0, 0.0, 0.0]), (n, 1)),
        own_hc=np.full(n, 7000.0),
        own_hm=np.full(n, 60_000.0),
        own_crust_type_codes=np.zeros(n, dtype=np.int8),
        dist_to_neighbor=np.full(n, 0.001),
        direction_to_neighbor=np.tile(np.array([0.0, 1.0, 0.0]), (n, 1)),
        neighbor_is_oceanic=np.zeros(n, dtype=bool),
        neighbor_omega=np.zeros((n, 3)),
    )
    assert np.allclose(torque.slab_pull_torque(_OceanicPlate(), inputs, np.zeros(n, dtype=bool), spacing_rad=0.02), 0.0)
    assert not np.allclose(torque.slab_pull_torque(_OceanicPlate(), inputs, np.ones(n, dtype=bool), spacing_rad=0.02), 0.0)


def test_slab_pull_points_toward_subduction_direction():
    """A single subducting node at the pole (0,0,1), pulled toward +x, should produce a
    torque with the sign consistent with r x F for that geometry -- a real, checkable
    direction, not just "nonzero"."""

    class FakePlate:
        crust_type = "oceanic"

    point = np.array([[0.0, 0.0, 1.0]])
    direction = np.array([[1.0, 0.0, 0.0]])
    inputs = torque.BoundaryForceInputs(
        own_points=point,
        own_hc=np.array([7000.0]),
        own_hm=np.array([60_000.0]),
        own_crust_type_codes=np.zeros(1, dtype=np.int8),
        dist_to_neighbor=np.array([0.001]),
        direction_to_neighbor=direction,
        neighbor_is_oceanic=np.array([False]),
        neighbor_omega=np.zeros((1, 3)),
    )
    tau = torque.slab_pull_torque(FakePlate(), inputs, np.array([True]), spacing_rad=0.02)
    r = point[0] * lithosphere.PLANET_RADIUS_M
    force_direction = direction[0]
    expected_direction = geometry.normalize(np.cross(r, force_direction)[None, :])[0]
    assert np.dot(geometry.normalize(tau[None, :])[0], expected_direction) > 0.99


def test_classify_boundary_nodes_flags_deep_interior_overlap():
    """A node far (> reach_rad) from any neighbour node but geometrically *inside* a
    neighbour's territory -- a plate that has slid deep over another -- must still classify
    `contested`, so rheology thickens/subducts it instead of leaving the overlap frozen.
    Before the bounding-sphere widening, only the reach_rad-local band was ever polygon-
    tested."""
    center = geometry.normalize(np.array([1.0, 0.0, 0.0]))
    east, north = geometry.local_tangent_basis(center)
    # Neighbour node cloud: a ring ~0.3 rad around `center` (centroid ~= center, radius ~0.3).
    ang = np.linspace(0, 2 * np.pi, 24, endpoint=False)
    ring = geometry.normalize(
        np.cos(0.3) * center + np.sin(0.3) * (np.cos(ang)[:, None] * east + np.sin(ang)[:, None] * north)
    )

    class FakeNeighbour:
        crust_type = "continental"
        plate_id = 99

        def all_points_and_elevation(self):
            return ring, np.zeros(len(ring))

        def contains_batch(self, pts):
            return geometry.angular_distance(np.asarray(pts), center) < 0.15

    # Self plate: one node right at `center` (deep inside the ring, ~0.3 rad from any ring
    # node -> not "near"), one node out at the antipode (neither near nor inside).
    own = np.array([center, [-1.0, 0.0, 0.0]])
    reach_rad = 0.06
    inputs = torque.BoundaryForceInputs(
        own_points=own,
        own_hc=np.full(2, 35_000.0),
        own_hm=np.full(2, 100_000.0),
        own_crust_type_codes=np.zeros(2, dtype=np.int8),
        dist_to_neighbor=np.array([np.inf, np.inf]),
        direction_to_neighbor=np.tile(np.array([0.0, 1.0, 0.0]), (2, 1)),
        neighbor_is_oceanic=np.zeros(2, dtype=bool),
        neighbor_omega=np.zeros((2, 3)),
    )

    class SelfPlate:
        crust_type = "continental"
        omega = np.zeros(3)

    convergent, divergent, transform, contested = torque.classify_boundary_nodes(
        SelfPlate(), [FakeNeighbour()], inputs, reach_rad
    )
    assert bool(contested[0]) and not bool(contested[1])
    assert bool(convergent[0])  # a deep-interior overlap folds into convergent (thickens / subducts)
    assert not divergent.any()  # ... and is never divergent
    assert not transform.any()  # ... nor transform -- it is outside the near-boundary band entirely


def test_classify_boundary_nodes_is_motion_based_not_geometric():
    """A node in the near-boundary band that is not overlapping any polygon is classified by
    the *sign* of its closing rate: converging -> convergent (builds an orogen before any
    overlap accumulates), opening -> divergent, near-zero -> transform."""
    # Two nodes on the equator, a neighbour node just east of each (within reach_rad).
    own = geometry.normalize(np.array([[1.0, 0.0, 0.0], [1.0, 0.0, 0.0]]))
    reach_rad = 0.06
    nb = geometry.normalize(np.array([[np.cos(0.03), np.sin(0.03), 0.0]] * 2))
    direction = geometry.normalize(nb - own)
    inputs = torque.BoundaryForceInputs(
        own_points=own,
        own_hc=np.full(2, 35_000.0),
        own_hm=np.full(2, 100_000.0),
        own_crust_type_codes=np.zeros(2, dtype=np.int8),
        dist_to_neighbor=np.array([0.03, 0.03]),
        direction_to_neighbor=direction,
        neighbor_is_oceanic=np.zeros(2, dtype=bool),
        neighbor_omega=np.zeros((2, 3)),
    )

    class Neighbour:
        crust_type = "continental"
        plate_id = 1

        def all_points_and_elevation(self):
            return nb, np.zeros(2)

        def contains_batch(self, pts):
            return np.zeros(len(pts), dtype=bool)  # never overlapping

    # Self spinning about +z so its equatorial material moves +y, toward the neighbour -> both
    # nodes converge.
    fast = 5.0 * torque.BOUNDARY_TRANSFORM_RATE_M_PER_S * torque.SECONDS_PER_YEAR / lithosphere.PLANET_RADIUS_M

    class SelfPlate:
        crust_type = "continental"
        omega = np.array([0.0, 0.0, fast])

    convergent, divergent, transform, contested = torque.classify_boundary_nodes(
        SelfPlate(), [Neighbour()], inputs, reach_rad
    )
    assert convergent.all() and not contested.any()  # converging, though nothing overlaps
    assert not divergent.any() and not transform.any()

    class SelfPlateOpening(SelfPlate):
        omega = np.array([0.0, 0.0, -fast])  # equatorial material moves -y, away

    convergent, divergent, transform, _ = torque.classify_boundary_nodes(
        SelfPlateOpening(), [Neighbour()], inputs, reach_rad
    )
    assert divergent.all() and not convergent.any() and not transform.any()

    class SelfPlateStill(SelfPlate):
        omega = np.zeros(3)  # no relative motion -> transform

    convergent, divergent, transform, _ = torque.classify_boundary_nodes(
        SelfPlateStill(), [Neighbour()], inputs, reach_rad
    )
    assert transform.all() and not convergent.any() and not divergent.any()


def test_basal_drag_coefficients_reproduce_the_plain_torque():
    """`basal_drag_torque(omega) == b - K @ omega` exactly, for arbitrary omega -- the affine
    split `integrate_omega` integrates implicitly must be the same physics as the direct
    evaluation, not an approximation."""

    class FakePlate:
        crust_type = "oceanic"

        def __init__(self, omega, points):
            self.omega = omega
            self._points = points

        def all_points_and_elevation(self):
            return self._points, np.zeros(len(self._points))

        def accounting_areas_m2(self, spacing_rad):
            return np.full(len(self._points), lithosphere.node_area_m2(spacing_rad))

    class FakeWorld:
        mantle_centers = mantle.generate_convection_centers(np.random.default_rng(1), n_centers=8)

    rng = np.random.default_rng(0)
    points = geometry.normalize(rng.normal(size=(200, 3)))
    world = FakeWorld()
    b, k = torque.basal_drag_coefficients(FakePlate(np.zeros(3), points), world, spacing_rad=0.02)

    for omega in [np.zeros(3), np.array([2e-8, -1e-8, 3e-9]), rng.normal(size=3) * 1e-8]:
        direct = torque.basal_drag_torque(FakePlate(omega, points), world, spacing_rad=0.02)
        assert np.allclose(direct, b - k @ omega, rtol=1e-9, atol=1e-6 * np.linalg.norm(b))


def test_integrate_omega_relaxes_to_the_mantle_rate_instead_of_railing():
    """The historical bug: an explicit Euler step on the (very stiff) basal-drag term
    overshoots by many orders of magnitude, so `clamp_rate` pins every plate at
    `MAX_PLATE_RATE` on the first step and forever after. With drag integrated implicitly a
    drag-only plate settles at its local mantle-flow rate -- well below the clamp -- and
    stays put across many steps regardless of step size."""

    class FakePlate:
        crust_type = "oceanic"

        def __init__(self, omega, points):
            self.omega = omega
            self._points = points

        def all_points_and_elevation(self):
            return self._points, np.zeros(len(self._points))

        def accounting_areas_m2(self, spacing_rad):
            return np.full(len(self._points), lithosphere.node_area_m2(spacing_rad))

    class FakeWorld:
        mantle_centers = mantle.generate_convection_centers(np.random.default_rng(936513024), n_centers=8)

    rng = np.random.default_rng(0)
    # A compact cap, not a whole-sphere scatter, so the mantle flow across it is coherent
    # and the fitted rate is a meaningful single number.
    center = geometry.normalize(np.array([1.0, 0.3, 0.2]))
    tangent = geometry.normalize(np.cross(center, np.array([0.0, 0.0, 1.0])))
    bitangent = np.cross(center, tangent)
    ang = rng.uniform(0.0, 0.5, size=400) ** 0.5 * 0.5
    azi = rng.uniform(0.0, 2 * np.pi, size=400)
    points = geometry.normalize(
        np.cos(ang)[:, None] * center
        + (np.sin(ang) * np.cos(azi))[:, None] * tangent
        + (np.sin(ang) * np.sin(azi))[:, None] * bitangent
    )
    world = FakeWorld()

    hc = np.full(len(points), lithosphere.REFERENCE_HC_OCEANIC_M)
    hm = np.full(len(points), lithosphere.REFERENCE_HM_OCEANIC_M)
    inertia = lithosphere.moment_of_inertia_tensor(points, hc, hm, lithosphere.RHO_OCEANIC_CRUST, 0.02)

    fitted_rate = np.linalg.norm(mantle.fit_euler_pole(points, mantle.flow_at(points, world.mantle_centers)))
    assert fitted_rate < mantle.MAX_PLATE_RATE  # the field itself does not demand a railed plate

    plate = FakePlate(np.zeros(3), points)
    for years in (10_000.0, 100_000.0, 3_000_000.0):
        for _ in range(50):
            b, k = torque.basal_drag_coefficients(plate, world, spacing_rad=0.02)
            plate.omega = torque.integrate_omega(plate, np.zeros(3), b, k, inertia, years)
        assert np.linalg.norm(plate.omega) == pytest.approx(fitted_rate, rel=1e-3)
        assert np.linalg.norm(plate.omega) < 0.5 * mantle.MAX_PLATE_RATE


def test_slab_drag_keeps_a_subducting_plate_off_the_clamp():
    """Slab pull with no resistance drives a subducting oceanic plate straight past
    `MAX_PLATE_RATE`, so `integrate_omega`'s `clamp_rate` pins it exactly at the clamp (the
    'every oceanic plate railed at MAX' reading). Folding `slab_drag_coefficient_matrix` into
    the implicit `K` -- the sunk slab's viscous coupling to the deep mantle -- lets the speed
    self-regulate below the clamp instead, and the drag is unconditionally stable at any step
    size the way basal drag is."""
    rng = np.random.default_rng(495717634)
    center = geometry.normalize(np.array([1.0, 0.2, -0.3]))
    tangent = geometry.normalize(np.cross(center, np.array([0.0, 0.0, 1.0])))
    bitangent = np.cross(center, tangent)
    ang = rng.uniform(0.0, 1.0, size=300) ** 0.5 * 0.4
    azi = rng.uniform(0.0, 2 * np.pi, size=300)
    points = geometry.normalize(
        np.cos(ang)[:, None] * center
        + (np.sin(ang) * np.cos(azi))[:, None] * tangent
        + (np.sin(ang) * np.sin(azi))[:, None] * bitangent
    )
    n = len(points)
    # Every node subducts toward +tangent -- a whole-perimeter trench, the worst case.
    inputs = torque.BoundaryForceInputs(
        own_points=points,
        own_hc=np.full(n, lithosphere.REFERENCE_HC_OCEANIC_M),
        own_hm=np.full(n, lithosphere.REFERENCE_HM_OCEANIC_M),
        own_crust_type_codes=np.zeros(n, dtype=np.int8),
        dist_to_neighbor=np.full(n, 0.001),
        direction_to_neighbor=np.tile(tangent, (n, 1)),
        neighbor_is_oceanic=np.ones(n, dtype=bool),
        neighbor_omega=np.zeros((n, 3)),
    )
    subducting = np.ones(n, dtype=bool)
    inertia = lithosphere.moment_of_inertia_tensor(
        points, inputs.own_hc, inputs.own_hm, lithosphere.RHO_OCEANIC_CRUST, 0.02
    )
    pull = torque.slab_pull_torque(_OceanicPlate(), inputs, subducting, spacing_rad=0.02)

    class FakePlate:
        omega = np.zeros(3)

    without_drag = torque.integrate_omega(FakePlate(), pull, np.zeros(3), np.zeros((3, 3)), inertia, years=100_000.0)
    assert np.linalg.norm(without_drag) == pytest.approx(mantle.MAX_PLATE_RATE, rel=1e-9)

    drag_k = torque.slab_drag_coefficient_matrix(inputs, subducting, spacing_rad=0.02)
    plate = FakePlate()
    for years in (10_000.0, 100_000.0, 5_000_000.0):
        settled = plate.omega
        for _ in range(60):
            settled = torque.integrate_omega(plate, pull, np.zeros(3), drag_k, inertia, years)
            plate = type("P", (), {"omega": settled})()
        assert np.linalg.norm(settled) < mantle.MAX_PLATE_RATE


def test_merge_omega_conserves_angular_momentum():
    rng = np.random.default_rng(3)
    points_a = rng.normal(size=(80, 3))
    points_a /= np.linalg.norm(points_a, axis=-1, keepdims=True)
    points_b = rng.normal(size=(60, 3))
    points_b /= np.linalg.norm(points_b, axis=-1, keepdims=True)

    class FakePlate:
        def __init__(self, omega):
            self.omega = omega

    hc, hm = np.full(80, 35_000.0), np.full(80, 100_000.0)
    inertia_a = lithosphere.moment_of_inertia_tensor(points_a, hc, hm, lithosphere.RHO_CONTINENTAL_CRUST, 0.02)
    hc_b, hm_b = np.full(60, 7000.0), np.full(60, 60_000.0)
    inertia_b = lithosphere.moment_of_inertia_tensor(points_b, hc_b, hm_b, lithosphere.RHO_OCEANIC_CRUST, 0.02)

    omega_a = np.array([1e-9, 0.0, 0.0])
    omega_b = np.array([0.0, 1e-9, 0.0])
    plate_a, plate_b = FakePlate(omega_a), FakePlate(omega_b)

    combined_omega = torque.merge_omega(plate_a, inertia_a, plate_b, inertia_b)

    l_before = lithosphere.angular_momentum(inertia_a, omega_a) + lithosphere.angular_momentum(inertia_b, omega_b)
    l_after = lithosphere.angular_momentum(inertia_a + inertia_b, combined_omega)
    # merge_omega clamps the resulting rate (mantle.clamp_rate), so speed can change --
    # what must be conserved is *direction*, the part clamping doesn't touch.
    assert np.dot(geometry.normalize(l_before[None, :])[0], geometry.normalize(l_after[None, :])[0]) > 0.999


def _contact_band(spacing_rad: float, rows: int, hc: float = 70_000.0, hm: float = 200_000.0, omega=(0.0, 0.0, 0.0)):
    """A straight north-south contact on the equator: `rows` nodes along it, one per spacing,
    and BOUNDARY_FORCE_REACH_MULTIPLIER nodes across the band. The neighbour is still, so the
    plate's omega about z is the relative motion, normal to the contact. Hc/Hm default to 2x
    reference, past COLLISION_RELIEF_FRICTION_SCALE_M of relief, so g = 1."""
    across = int(torque.BOUNDARY_FORCE_REACH_MULTIPLIER)
    lat = (np.arange(rows) - (rows - 1) / 2) * spacing_rad
    lon = np.arange(across) * spacing_rad
    lat_grid, lon_grid = (g.ravel() for g in np.meshgrid(lat, lon, indexing="ij"))
    points = np.column_stack([np.cos(lat_grid) * np.cos(lon_grid), np.cos(lat_grid) * np.sin(lon_grid), np.sin(lat_grid)])
    n = len(points)
    inputs = torque.BoundaryForceInputs(
        own_points=points,
        own_hc=np.full(n, hc),
        own_hm=np.full(n, hm),
        own_crust_type_codes=np.zeros(n, dtype=np.int8),
        dist_to_neighbor=np.full(n, 0.001),
        direction_to_neighbor=np.tile(np.array([0.0, 1.0, 0.0]), (n, 1)),
        neighbor_is_oceanic=np.zeros(n, dtype=bool),
        neighbor_omega=np.zeros((n, 3)),
        neighbor_plate_id=np.full(n, 2, dtype=np.int64),
        neighbor_node_index=np.repeat(np.arange(rows, dtype=np.int64), across),
    )

    class FakePlate:
        crust_type = "continental"

        def __init__(self):
            self.omega = np.array(omega, dtype=float)

        def all_points_and_elevation(self):
            return points, np.zeros(n)

        def accounting_areas_m2(self, spacing):
            return np.full(n, lithosphere.node_area_m2(spacing))

    return FakePlate(), inputs, np.ones(n, dtype=bool)


@pytest.mark.parametrize("density", [1.0, 4.0])
def test_fully_braked_contact_resists_with_the_himalaya_tibet_force_per_trench_length(density):
    """RFC 0008 (#399): a fully braked contact at the reference 4 cm/yr resists with
    CONTACT_RESISTANCE_N_PER_M per metre of trench (Copley et al. 2010), whatever the node
    density, because each front node's length is shared by the rows mapped to it."""
    spacing = line_spacing_rad(density)
    rows = 5
    rate = mantle.cm_per_yr_to_rad_per_yr(torque.CONTACT_RESISTANCE_REF_CM_PER_YR)
    plate, inputs, mask = _contact_band(spacing, rows, omega=(0.0, 0.0, rate))

    tau = torque.collision_friction_torque(plate, inputs, mask, spacing)

    trench_m = rows * spacing * lithosphere.PLANET_RADIUS_M
    # Torque about z over the lever arm R: the summed resisting force, opposing the motion.
    force_per_m = -tau[2] / lithosphere.PLANET_RADIUS_M / trench_m
    assert force_per_m == pytest.approx(torque.CONTACT_RESISTANCE_N_PER_M, rel=0.01)


def test_contact_drag_factor_is_the_larger_of_relief_and_craton_and_stays_bounded():
    """One bounded factor g = max(relief, craton strength) in [0, 1] replaces the multiplicative
    gains (RFC 0008, #399): flat crust without craton doesn't brake, and no combination of relief
    and craton brakes harder than a full Tibet-height or cratonic contact."""
    spacing = line_spacing_rad(1.0)
    reference_plate, reference_inputs, _ = _contact_band(spacing, 2)
    full = torque.contact_drag_pa_s_per_m(
        reference_plate, reference_inputs, np.ones(len(reference_inputs.own_points), dtype=bool), spacing
    )[0]
    for hc, hm in ((35_000.0, 100_000.0), (50_000.0, 140_000.0), (70_000.0, 200_000.0), (84_000.0, 240_000.0)):
        for craton in (0.0, 10_000.0, 35_000.0, 80_000.0):
            plate, inputs, mask = _contact_band(spacing, 2, hc=hc, hm=hm)
            craton_m = np.full(len(mask), craton)
            g = torque.contact_drag_pa_s_per_m(plate, inputs, mask, spacing, craton_m) / full
            relief_only = torque.contact_drag_pa_s_per_m(plate, inputs, mask, spacing) / full
            assert np.all((g >= 0.0) & (g <= 1.0 + 1e-12))
            np.testing.assert_allclose(g, np.maximum(relief_only, cratons.strength(craton_m)))

    flat, inputs, mask = _contact_band(spacing, 2, hc=35_000.0, hm=100_000.0)
    assert np.all(torque.contact_drag_pa_s_per_m(flat, inputs, mask, spacing, np.zeros(len(mask))) == 0.0)
    assert np.all(torque.contact_drag_pa_s_per_m(flat, inputs, mask, spacing, np.full(len(mask), 80_000.0)) == pytest.approx(full))


def test_contact_drag_tuners_scale_the_whole_brake_and_the_craton_part():
    # #760: both knobs are 1.0-exact no-ops. The whole-brake tuner scales the
    # full per-node coefficient; the craton-only tuner scales just the craton
    # factor against the relief term.
    spacing = line_spacing_rad(1.0)
    plate, inputs, mask = _contact_band(spacing, 2, hc=50_000.0, hm=140_000.0)
    craton_m = np.full(len(mask), 80_000.0)
    base = torque.contact_drag_pa_s_per_m(plate, inputs, mask, spacing, craton_m)
    # 1.0 on either knob reproduces the untuned coefficient exactly.
    np.testing.assert_allclose(
        torque.contact_drag_pa_s_per_m(plate, inputs, mask, spacing, craton_m, contact_gain=1.0, craton_gain=1.0),
        base,
    )
    # The whole-brake knob: 0 removes the drag, 2.0 doubles it.
    assert np.all(torque.contact_drag_pa_s_per_m(plate, inputs, mask, spacing, craton_m, contact_gain=0.0) == 0.0)
    np.testing.assert_allclose(
        torque.contact_drag_pa_s_per_m(plate, inputs, mask, spacing, craton_m, contact_gain=2.0), 2.0 * base
    )
    # The craton-only knob: 0 drops the result to the relief term alone, and
    # it never rescales the relief term itself.
    no_craton = torque.contact_drag_pa_s_per_m(plate, inputs, mask, spacing, craton_m, craton_gain=0.0)
    relief_only = torque.contact_drag_pa_s_per_m(plate, inputs, mask, spacing)
    np.testing.assert_allclose(no_craton, relief_only)
    assert np.all(no_craton < base)
    # Above 1 the craton term saturates: the factor is maxed against relief and
    # clipped to [0, 1], so a bigger craton knob never brakes past the factor-1
    # coefficient (the jam=1 ceiling here).
    ceiling = torque.contact_drag_pa_s_per_m(plate, inputs, mask, spacing, craton_m, jam=np.ones(len(mask)))
    tuned3 = torque.contact_drag_pa_s_per_m(plate, inputs, mask, spacing, craton_m, craton_gain=3.0)
    assert np.all(tuned3 <= ceiling)


def test_world_brake_tuners_reach_the_assembled_contact_forces():
    # #760 review: the multipliers live on the world, and
    # gather_per_node_force_field is where the solver's inputs are assembled --
    # the per-node contact forces must scale with the world's own values.
    spacing = line_spacing_rad(1.0)
    rate = mantle.cm_per_yr_to_rad_per_yr(4.0)
    plate, inputs, mask = _contact_band(spacing, 2, hc=50_000.0, hm=140_000.0, omega=(0.0, 0.0, rate))
    n = len(inputs.own_points)
    craton_m = np.full(n, 80_000.0)
    empty = np.zeros(n, dtype=bool)

    def contact_forces(world, craton):
        field = torque.gather_per_node_force_field(plate, world, inputs, spacing, empty, empty, mask, craton)
        return field.contact_drag_n

    def tuned(contact, craton_gain):
        return SimpleNamespace(mantle_centers=[], contact_drag_multiplier=contact, craton_drag_multiplier=craton_gain)

    base = contact_forces(tuned(1.0, 1.0), craton_m)
    assert np.any(base != 0.0)
    np.testing.assert_allclose(contact_forces(tuned(2.0, 1.0), craton_m), 2.0 * base)
    assert np.all(contact_forces(tuned(0.0, 1.0), craton_m) == 0.0)
    # Craton off == the same field gathered with no craton at the contact.
    np.testing.assert_allclose(contact_forces(tuned(1.0, 0.0), craton_m), contact_forces(tuned(1.0, 1.0), None))


def test_contact_drag_slows_but_never_reverses_a_plate_in_one_step():
    """The drag is implicit and linear in the relative velocity, so even a long step against a
    fully braked contact leaves the plate moving the same way, only slower (RFC 0008, #399)."""
    spacing = line_spacing_rad(1.0)
    rate = mantle.cm_per_yr_to_rad_per_yr(4.0)
    plate, inputs, mask = _contact_band(spacing, 5, omega=(0.0, 0.0, rate))
    # A tiny plate (the band alone), so the contact drag dominates its inertia.
    rho = np.full(len(mask), lithosphere.RHO_CONTINENTAL_CRUST)
    inertia = lithosphere.moment_of_inertia_tensor(inputs.own_points, inputs.own_hc, inputs.own_hm, rho, spacing)
    b, k = torque.collision_drag_coefficients(plate, inputs, mask, spacing)
    for years in (1e3, 1e6, 5e6, 1e8):
        new_omega = torque.integrate_omega(plate, np.zeros(3), b, k, inertia, years)
        assert 0.0 <= new_omega[2] < rate
        assert np.dot(new_omega, plate.omega) >= 0.0


def test_contact_craton_is_the_weaker_side_so_both_plates_brake_alike():
    # #340: collision resistance is one force across a contact, set by the weaker side.
    class FakePlate:
        def __init__(self, plate_id, craton):
            self.plate_id, self.craton = plate_id, np.asarray(craton, dtype=float)

        def collect(self, name):
            assert name == "craton_crust_m"
            return self.craton

    a = FakePlate(1, [30_000.0, 30_000.0, 0.0, 30_000.0])
    b = FakePlate(2, [20_000.0, 0.0])
    c = FakePlate(3, [5_000.0])
    inputs = torque.BoundaryForceInputs(
        own_points=np.zeros((4, 3)), own_hc=np.zeros(4), own_hm=np.zeros(4), own_crust_type_codes=np.zeros(4, dtype=np.int8),
        dist_to_neighbor=np.zeros(4), direction_to_neighbor=np.zeros((4, 3)), neighbor_is_oceanic=np.zeros(4, dtype=bool),
        neighbor_omega=np.zeros((4, 3)), neighbor_plate_id=np.array([2, 2, 3, -1]), neighbor_node_index=np.array([0, 1, 0, -1]),
    )

    np.testing.assert_array_equal(torque.contact_craton_m(a, [b, c], inputs), [20_000.0, 0.0, 0.0, 0.0])


def _jam_band(spacing_rad: float, rows: int, hc: float, hm: float = 100_000.0, rate_cm_per_yr: float = 0.0, craton: float = 0.0):
    """`_contact_band`, but on an oceanic plate whose middle `rows` rows are a continental-coded
    terrane (RFC 0008, #400), with a row of its ocean floor at each end of the same contact: the
    slab that drags the terrane down (#447). The terrane is so forced down, and in the jam mask
    while the contact isn't diverging. Returns the terrane mask."""
    rate = mantle.cm_per_yr_to_rad_per_yr(rate_cm_per_yr)
    plate, inputs, _ = _contact_band(spacing_rad, rows + 2, hc=hc, hm=hm, omega=(0.0, 0.0, rate))
    n = len(inputs.own_points)
    row = np.arange(n) // int(torque.BOUNDARY_FORCE_REACH_MULTIPLIER)
    terrane = (row >= 1) & (row <= rows)
    plate.crust_type = "oceanic"
    inputs.own_crust_type_codes = np.where(terrane, CRUST_TYPE_CONTINENTAL, CRUST_TYPE_OCEANIC).astype(np.int8)
    inputs.own_craton_m = np.where(terrane, craton, 0.0)
    inputs.neighbor_plate_id = np.full(n, 2)
    return plate, inputs, terrane


def _pull_per_node(plate, inputs, spacing):
    return torque.slab_pull_force_n(plate, inputs, np.ones(len(inputs.own_points), dtype=bool), spacing)


def test_ocean_floor_pulls_exactly_as_before_buoyancy():
    # RFC 0008 (#400): with no continental crust and no craton, B is the mantle term alone.
    spacing = line_spacing_rad(1.0)
    plate, inputs, _ = _contact_band(spacing, 2, hc=lithosphere.REFERENCE_HC_OCEANIC_M, hm=lithosphere.REFERENCE_HM_OCEANIC_M)
    plate.crust_type = "oceanic"
    expected = (
        (lithosphere.RHO_LITHOSPHERE_MANTLE - lithosphere.RHO_ASTHENOSPHERE)
        * lithosphere.GRAVITY_M_S2
        * lithosphere.REFERENCE_HM_OCEANIC_M
        * torque.SUBDUCTION_LSINK_M
        * spacing
        * lithosphere.PLANET_RADIUS_M
        / int(torque.BOUNDARY_FORCE_REACH_MULTIPLIER)
    )
    np.testing.assert_allclose(_pull_per_node(plate, inputs, spacing), expected, rtol=1e-12)


def test_thick_continental_crust_pulls_nothing_and_brakes_while_thin_crust_pulls_without_braking():
    """Cloos (1993): continental crust past ~15 km makes the column buoyant enough to jam the
    trench. A 35 km terrane on 100 km of mantle lithosphere pulls nothing and jams fully; a 10 km
    one on a thick 150 km root still sinks, more weakly than bare ocean floor, and doesn't jam."""
    spacing = line_spacing_rad(1.0)
    reach = torque.BOUNDARY_FORCE_REACH_MULTIPLIER * spacing
    thick, inputs, terrane = _jam_band(spacing, 2, hc=35_000.0, rate_cm_per_yr=3.0)
    assert np.all(_pull_per_node(thick, inputs, spacing)[terrane] == 0.0)
    np.testing.assert_allclose(torque.contact_jam_factor(thick, None, [], inputs, reach)[terrane], 1.0)

    thin, inputs, _ = _jam_band(spacing, 2, hc=10_000.0, hm=150_000.0, rate_cm_per_yr=3.0)
    bare, bare_inputs, _ = _jam_band(spacing, 2, hc=0.0, hm=150_000.0, rate_cm_per_yr=3.0)
    pull = _pull_per_node(thin, inputs, spacing)[terrane]
    assert np.all((pull > 0.0) & (pull < _pull_per_node(bare, bare_inputs, spacing)[terrane]))
    assert np.all(torque.contact_jam_factor(thin, None, [], inputs, reach) == 0.0)


def test_full_strength_cratonic_keel_adds_no_pull():
    # Jordan (1978): a depleted keel is neutrally buoyant, so a thicker one doesn't pull harder.
    hm = np.array([100_000.0, 250_000.0])
    full = np.full(2, cratons.CRATON_FULL_STRENGTH_HC_M)
    keel = torque.column_buoyancy_pa(np.zeros(2), hm, full)
    np.testing.assert_allclose(keel, 0.0)
    half = torque.column_buoyancy_pa(np.zeros(2), hm, full / 2)
    plain = torque.column_buoyancy_pa(np.zeros(2), hm, np.zeros(2))
    np.testing.assert_allclose(half, plain / 2)


def test_jam_and_contact_drag_factors_stay_bounded():
    spacing = line_spacing_rad(1.0)
    hc = np.linspace(-5_000.0, 90_000.0, 200)
    j = torque.jam_factor(hc)
    assert np.all((j >= 0.0) & (j <= 1.0))
    assert np.all(j[hc <= torque.JAM_MIN_CRUST_M] == 0.0) and np.all(j[hc >= torque.JAM_FULL_CRUST_M] == 1.0)
    full = torque.contact_drag_pa_s_per_m(*_contact_band(spacing, 1)[:3], spacing)[0]
    rng = np.random.default_rng(400)
    for hc_band, hm_band in ((35_000.0, 100_000.0), (70_000.0, 200_000.0)):
        plate, inputs, mask = _contact_band(spacing, 4, hc=hc_band, hm=hm_band)
        mask = rng.random(len(mask)) < 0.5
        g = torque.contact_drag_pa_s_per_m(plate, inputs, mask, spacing, rng.uniform(0, 80_000.0, len(mask)), rng.uniform(0, 1, len(mask))) / full
        assert np.all((g >= 0.0) & (g <= 1.0 + 1e-12))


@pytest.mark.parametrize("density", [1.0, 4.0])
def test_fully_jammed_contact_resists_with_the_himalaya_tibet_force_per_trench_length(density):
    # RFC 0008 (#400): j = 1 brakes as hard as solution 0's full brake, with no relief or craton.
    spacing = line_spacing_rad(density)
    rows = 5
    plate, inputs, _ = _jam_band(spacing, rows, hc=35_000.0, rate_cm_per_yr=torque.CONTACT_RESISTANCE_REF_CM_PER_YR)
    reach = torque.BOUNDARY_FORCE_REACH_MULTIPLIER * spacing
    jam = torque.contact_jam_factor(plate, None, [], inputs, reach)
    tau = torque.collision_friction_torque(plate, inputs, np.zeros(len(jam), dtype=bool), spacing, jam=jam)
    force_per_m = -tau[2] / lithosphere.PLANET_RADIUS_M / (rows * spacing * lithosphere.PLANET_RADIUS_M)
    assert force_per_m == pytest.approx(torque.CONTACT_RESISTANCE_N_PER_M, rel=0.01)


def test_jam_brake_slows_but_never_reverses_a_plate_in_one_step():
    spacing = line_spacing_rad(1.0)
    plate, inputs, _ = _jam_band(spacing, 5, hc=35_000.0, rate_cm_per_yr=4.0)
    jam = torque.contact_jam_factor(plate, None, [], inputs, torque.BOUNDARY_FORCE_REACH_MULTIPLIER * spacing)
    rho = np.full(len(jam), lithosphere.RHO_CONTINENTAL_CRUST)
    inertia = lithosphere.moment_of_inertia_tensor(inputs.own_points, inputs.own_hc, inputs.own_hm, rho, spacing)
    b, k = torque.collision_drag_coefficients(plate, inputs, np.zeros(len(jam), dtype=bool), spacing, jam=jam)
    for years in (1e3, 1e6, 5e6, 1e8):
        new_omega = torque.integrate_omega(plate, np.zeros(3), b, k, inertia, years)
        assert 0.0 <= new_omega[2] < plate.omega[2]


def test_jam_holds_through_a_stalled_contact_and_releases_only_when_it_diverges():
    """The jam mask runs through zero closing (#400): slab pull's 1 cm/yr activation threshold
    would drop the brake as soon as it slowed the contact, and the contact would speed back up.
    Across that threshold the jam stays on and the resisting torque is continuous."""
    spacing = line_spacing_rad(1.0)
    reach = torque.BOUNDARY_FORCE_REACH_MULTIPLIER * spacing
    for rate, jammed in ((3.0, True), (1.01, True), (0.99, True), (0.0, True), (-0.99, True), (-1.01, False), (-3.0, False)):
        plate, inputs, terrane = _jam_band(spacing, 2, hc=35_000.0, rate_cm_per_yr=rate)
        assert np.all(torque.contact_jam_factor(plate, None, [], inputs, reach) == np.where(terrane & jammed, 1.0, 0.0))
    no_collision = np.zeros(len(inputs.own_points), dtype=bool)

    def resisting(rate):
        plate, inputs, _ = _jam_band(spacing, 2, hc=35_000.0, rate_cm_per_yr=rate)
        jam = torque.contact_jam_factor(plate, None, [], inputs, reach)
        return -torque.collision_friction_torque(plate, inputs, no_collision, spacing, jam=jam)[2], torque.subducting_boundary_mask(plate, inputs, reach)

    (above, subducting_above), (below, subducting_below) = resisting(1.01), resisting(0.99)
    assert subducting_above.all() and not subducting_below.any()
    assert below == pytest.approx(above * 0.99 / 1.01, rel=1e-9)

    # A plate driven past 1 cm/yr settles on the speed where driving and the jam balance,
    # below the threshold, and stays there rather than speeding back up.
    plate, inputs, _ = _jam_band(spacing, 5, hc=35_000.0, rate_cm_per_yr=3.0)
    rho = np.full(len(inputs.own_points), lithosphere.RHO_CONTINENTAL_CRUST)
    inertia = lithosphere.moment_of_inertia_tensor(inputs.own_points, inputs.own_hc, inputs.own_hm, rho, spacing)
    jam = torque.contact_jam_factor(plate, None, [], inputs, reach)
    _, k = torque.collision_drag_coefficients(plate, inputs, no_collision, spacing, jam=jam)
    target = mantle.cm_per_yr_to_rad_per_yr(0.5)
    driving = np.array([0.0, 0.0, k[2, 2] * target])
    rates = []
    for _ in range(20):
        jam = torque.contact_jam_factor(plate, None, [], inputs, reach)
        b, k = torque.collision_drag_coefficients(plate, inputs, no_collision, spacing, jam=jam)
        plate.omega = torque.integrate_omega(plate, driving, b, k, inertia, 1e6)
        rates.append(plate.omega[2])
    assert all(later <= earlier + 1e-30 for earlier, later in zip(rates, rates[1:]))
    assert rates[-1] == pytest.approx(target, rel=1e-6)


class _JamPlate:
    def __init__(self, plate_id, crust_type, hc, codes, cell_keys=None):
        self.plate_id, self.crust_type = plate_id, crust_type
        self.fields = {"crustal_thickness_m": np.asarray(hc, dtype=float), "crust_type_code": np.asarray(codes, dtype=np.int8)}
        self.cell_keys = np.asarray(cell_keys if cell_keys is not None else np.arange(len(hc)), dtype=np.int64)

    def collect(self, name):
        return self.fields[name]


def _frame(**lower_keys):
    """A polarity frame whose plate `p<id>` has lower-plate cells `lower_keys["p<id>"]`."""
    masks = {}
    for name, keys in lower_keys.items():
        keys = np.asarray(keys, dtype=np.int64)
        masks[int(name[1:])] = SimpleNamespace(node_keys=np.concatenate([keys, keys + 1000]), lower=np.arange(2 * len(keys)) < len(keys))
    return SimpleNamespace(collision_polarity_frame=SimpleNamespace(masks=masks))


def test_lower_plate_side_is_the_last_frozen_lower_plate_cell():
    # Plates shift before the prepass, so a plate's lower side is the last frame's, matched by
    # cell key: a lost cell drops out, a new one isn't lower until the next prepass.
    land = _JamPlate(2, "continental", [35_000.0] * 4, [0] * 4, cell_keys=[11, 12, 1010, 10])
    np.testing.assert_array_equal(torque.lower_plate_mask(land, _frame(p2=[10, 11, 99]), 4), [True, False, False, True])
    np.testing.assert_array_equal(torque.lower_plate_mask(land, None, 4), [False] * 4)
    np.testing.assert_array_equal(torque.lower_plate_mask(land, _frame(p3=[10]), 4), [False] * 4)


def _mixed_contact(plate_type: str, codes, neighbour_ids, rate_cm_per_yr: float = 2.0):
    """One node per entry on a still neighbour's contact, closing at `rate_cm_per_yr`: a plate
    of nominal `plate_type` whose nodes carry `codes`, each facing plate `neighbour_ids[i]`."""
    n = len(codes)
    plate, inputs, _ = _contact_band(line_spacing_rad(1.0), n, omega=(0.0, 0.0, mantle.cm_per_yr_to_rad_per_yr(rate_cm_per_yr)))
    keep = np.arange(n) * int(torque.BOUNDARY_FORCE_REACH_MULTIPLIER)  # the node on the contact, per row
    for name in ("own_points", "own_hc", "own_hm", "dist_to_neighbor", "direction_to_neighbor", "neighbor_is_oceanic", "neighbor_omega"):
        setattr(inputs, name, getattr(inputs, name)[keep])
    inputs.own_crust_type_codes = np.asarray(codes, dtype=np.int8)
    inputs.own_craton_m = np.zeros(n)
    inputs.neighbor_plate_id = np.asarray(neighbour_ids, dtype=np.int64)
    inputs.neighbor_node_index = np.zeros(n, dtype=np.int64)
    plate.crust_type = plate_type
    return plate, inputs


def test_down_going_crust_follows_each_nodes_crust_and_its_plates_slab_not_the_majority_type():
    """#447: oceanic nodes go down on any plate; a continental node goes down only behind its
    own plate's slab at that contact (an oceanic node facing the same neighbour). Before, an
    oceanic-majority plate went down everywhere and a continental-majority one nowhere."""
    reach = torque.BOUNDARY_FORCE_REACH_MULTIPLIER * line_spacing_rad(1.0)
    c, o, inherit = CRUST_TYPE_CONTINENTAL, CRUST_TYPE_OCEANIC, 0
    # A continent with its own ocean floor facing plate 2 and a stretch of plain margin facing
    # plate 3: the ocean floor and the continent behind it at plate 2 go down, not the margin.
    plate, inputs = _mixed_contact("continental", [o, inherit, inherit], [2, 2, 3])
    np.testing.assert_array_equal(torque.down_going_crust(plate, inputs, reach), [True, True, False])
    np.testing.assert_array_equal(torque.slab_attached_continent(plate, inputs, reach), [False, True, False])
    np.testing.assert_array_equal(torque.subducting_boundary_mask(plate, inputs, reach), [True, True, False])
    # A terrane on ocean floor goes down where the plate subducts under that neighbour, not
    # where the terrane alone faces it.
    plate, inputs = _mixed_contact("oceanic", [inherit, c, c], [2, 2, 3])
    np.testing.assert_array_equal(torque.down_going_crust(plate, inputs, reach), [True, True, False])
    # Single-type plates: as before, all or nothing.
    plate, inputs = _mixed_contact("oceanic", [inherit] * 3, [2, 2, 3])
    assert torque.down_going_crust(plate, inputs, reach).all()
    plate, inputs = _mixed_contact("continental", [inherit] * 3, [2, 2, 3])
    assert not torque.down_going_crust(plate, inputs, reach).any()
    assert not torque.subducting_boundary_mask(plate, inputs, reach).any()
    # A diverging contact holds no slab, so the continent behind it isn't dragged down.
    plate, inputs = _mixed_contact("continental", [o, inherit, inherit], [2, 2, 3], rate_cm_per_yr=-3.0)
    np.testing.assert_array_equal(torque.down_going_crust(plate, inputs, reach), [True, False, False])


def test_a_continent_behind_its_own_subducting_ocean_floor_jams_without_a_polarized_front():
    # India (#447): before, only a polarized front could put a continental-majority plate's
    # continent on the down side, so it didn't jam until the prepass had seen the front.
    reach = torque.BOUNDARY_FORCE_REACH_MULTIPLIER * line_spacing_rad(1.0)
    plate, inputs = _mixed_contact("continental", [CRUST_TYPE_OCEANIC, 0, 0], [2, 2, 3])
    inputs.own_hc = np.full(3, 35_000.0)
    plate.plate_id, plate.cell_keys = 1, np.arange(3)
    np.testing.assert_array_equal(torque.contact_jam_factor(plate, None, [], inputs, reach), [0.0, 1.0, 0.0])


def test_contact_drag_acts_on_continent_continent_nodes_whatever_either_plates_majority_type():
    plate, inputs = _mixed_contact("oceanic", [0, CRUST_TYPE_CONTINENTAL, CRUST_TYPE_CONTINENTAL], [2, 2, 2])
    inputs.neighbor_is_oceanic = np.array([False, False, True])
    contested = np.ones(3, dtype=bool)
    np.testing.assert_array_equal(torque.continental_contact_mask(plate, inputs, contested), [False, True, False])
    plate.crust_type = "continental"
    inputs.own_crust_type_codes = np.zeros(3, dtype=np.int8)
    np.testing.assert_array_equal(torque.continental_contact_mask(plate, inputs, contested), [True, True, False])


def test_the_neighbour_side_of_a_contact_is_its_nearest_nodes_own_crust(monkeypatch):
    """#447: an ocean margin on a continental-majority neighbour reads as oceanic, and a
    continent on an oceanic-majority neighbour as continental."""
    from scipy.spatial import cKDTree

    class Neighbour:
        def __init__(self, plate_id, crust_type, points, codes):
            self.plate_id, self.crust_type, self.omega = plate_id, crust_type, np.zeros(3)
            self._tree, self._codes = cKDTree(points), np.asarray(codes, dtype=np.int8)

        def get_node_kdtree(self):
            return self._tree

        def collect(self, name):
            assert name == "crust_type_code"
            return self._codes

    class Own:
        crust_type, omega = "continental", np.zeros(3)

        def __init__(self, points):
            self._points = points

        def all_points_and_elevation(self):
            return self._points, np.zeros(len(self._points))

        def collect(self, name):
            return np.zeros(len(self._points), dtype=np.int8 if name == "crust_type_code" else float)

    spacing = line_spacing_rad(1.0)
    lat = np.array([0.0, 10.0, 20.0, 30.0]) * spacing
    own = np.column_stack([np.cos(lat), np.zeros(4), np.sin(lat)])
    across = np.column_stack([np.cos(lat) * np.cos(spacing), np.cos(lat) * np.sin(spacing), np.sin(lat)])
    land = Neighbour(2, "continental", across[:2], [CRUST_TYPE_OCEANIC, 0])
    sea = Neighbour(3, "oceanic", across[2:], [CRUST_TYPE_CONTINENTAL, 0])
    inputs = torque.gather_boundary_force_inputs(Own(own), [land, sea], spacing, 3 * spacing)
    np.testing.assert_array_equal(inputs.neighbor_plate_id, [2, 2, 3, 3])
    np.testing.assert_array_equal(inputs.neighbor_is_oceanic, [True, False, False, True])
    from types import SimpleNamespace

    # A stale draft extension has the old matrix signature, so it must not be called.
    def old_kernel(*args):
        raise AssertionError("stale boundary kernel should not be used")

    monkeypatch.setattr(torque, "_rust", SimpleNamespace(boundary_nearest_rs=old_kernel))
    fallback = torque.gather_boundary_force_inputs(Own(own), [land, sea], spacing, 3 * spacing)
    for name in ("dist_to_neighbor", "direction_to_neighbor", "neighbor_is_oceanic", "neighbor_omega", "neighbor_plate_id", "neighbor_node_index"):
        np.testing.assert_array_equal(getattr(inputs, name), getattr(fallback, name))


def test_both_sides_of_a_jammed_contact_feel_the_lower_sides_jam():
    """One resistance across the contact, equal and opposite (#400): the upper plate is never in
    the jam mask, but reads j at the lower plate's nearest node; the lower plate reads its own."""
    spacing = line_spacing_rad(1.0)
    reach = torque.BOUNDARY_FORCE_REACH_MULTIPLIER * spacing
    # Upper: a still continental plate at the contact, its nodes facing a continental front.
    upper, inputs, _ = _contact_band(spacing, 1)
    upper.plate_id = 1
    n = len(inputs.own_points)
    inputs.neighbor_plate_id = np.full(n, 2)
    inputs.neighbor_node_index = np.arange(n)
    inputs.neighbor_omega = np.tile([0.0, 0.0, -mantle.cm_per_yr_to_rad_per_yr(2.0)], (n, 1))  # neighbour closing on it
    lower = _JamPlate(2, "continental", [35_000.0, 22_500.0, 35_000.0], [CRUST_TYPE_CONTINENTAL] * 3)
    inputs.neighbor_is_oceanic = np.zeros(n, dtype=bool)

    np.testing.assert_allclose(torque.contact_jam_factor(upper, _frame(p2=[0, 1, 2]), [lower], inputs, reach), [1.0, 0.5, 1.0])
    # No polarized front and no slab of the neighbour's at the contact, so nothing is forced
    # down: a plain continental contact doesn't jam.
    assert np.all(torque.contact_jam_factor(upper, None, [lower], inputs, reach) == 0.0)
    # The neighbour's ocean floor reaching the contact is a slab: its continent behind it is
    # forced down and jams, front or not (#447); the ocean floor itself doesn't.
    lower.fields["crust_type_code"][2] = CRUST_TYPE_OCEANIC
    inputs.neighbor_is_oceanic[2] = True
    np.testing.assert_allclose(torque.contact_jam_factor(upper, None, [lower], inputs, reach), [1.0, 0.5, 0.0])


# --- RFC 0021's force-form switches (#971) ---------------------------------------------------------


def _forms(**kwargs) -> torque.ForceForms:
    return torque.ForceForms(**kwargs)


def _one_node(direction=(0.0, 1.0, 0.0), hm: float = 60_000.0) -> torque.BoundaryForceInputs:
    """One oceanic node at (1, 0, 0) on the equator, its neighbour toward `direction`."""
    return torque.BoundaryForceInputs(
        own_points=np.array([[1.0, 0.0, 0.0]]), own_hc=np.array([7000.0]), own_hm=np.array([hm]),
        own_crust_type_codes=np.zeros(1, dtype=np.int8), dist_to_neighbor=np.array([0.001]),
        direction_to_neighbor=np.array([direction], dtype=float), neighbor_is_oceanic=np.ones(1, dtype=bool),
        neighbor_omega=np.zeros((1, 3)),
    )


def _column_integral_by_quadrature(hc, hm, rho_c, elevation, depth, n=20_000):
    """∫ p dz for one column, stepped down through its layers, the reference B.1's closed form is checked against.
    Layer boundaries are grid points, so density is constant on each interval and the trapezoid rule is exact."""
    top = -elevation
    z = np.unique(np.concatenate([np.linspace(min(0.0, top), depth, n), [0.0, top, top + hc, top + hc + hm]]))
    z = z[z <= depth]
    mid = 0.5 * (z[1:] + z[:-1])
    rho = np.select([mid < 0.0, mid < top, mid < top + hc, mid < top + hc + hm],
                    [0.0, lithosphere.RHO_WATER, rho_c, lithosphere.RHO_LITHOSPHERE_MANTLE], lithosphere.RHO_ASTHENOSPHERE)
    dz = np.diff(z)
    pressure = np.concatenate([[0.0], np.cumsum(rho * dz)]) * lithosphere.GRAVITY_M_S2
    return float(np.sum(0.5 * (pressure[1:] + pressure[:-1]) * dz))


def test_default_force_forms_are_todays_and_reject_unknown_forms():
    world = SimpleNamespace(ridge_push_form="water_load", slab_drag_form="isotropic", age_force_column=False, subduction_test="gate",
                            slab_pull_fraction=1.0, subduction_gate_cm_per_yr=1.0, rift_line_params={}, elapsed_years=5e6)
    assert torque.force_forms(world) == torque.ForceForms(elapsed_years=5e6)
    assert not torque.DEFAULT_FORCE_FORMS.needs_ages
    for bad in ({"ridge_push": "gpe"}, {"slab_drag": "normal"}, {"subduction_test": "any"}, {"pull_fraction": 1.5}, {"gate_cm_per_yr": 0.0}):
        with pytest.raises(ValueError):
            _forms(**bad)


def test_potential_energy_ridge_push_is_the_column_pressure_difference():
    # B.1 (RFC 0021): the closed form against quadrature of the same two columns, and the RFC's hand calculation:
    # an 8 km ridge against the 40 km reference gives 5.3e11 N/m, 94 times today's water-load term.
    rho = lithosphere.RHO_OCEANIC_CRUST
    ridge = torque.ridge_push_potential_energy_n_per_m(np.array([11_000.0]), np.array([8_000.0]), rho, 40_000.0)[0]
    z_ridge, z_ref = (float(lithosphere.isostatic_elevation(np.array([11_000.0]), np.array([h]), rho)[0]) for h in (8_000.0, 40_000.0))
    depth = 80_000.0
    expected = (_column_integral_by_quadrature(11_000.0, 8_000.0, rho, z_ridge, depth)
                - _column_integral_by_quadrature(11_000.0, 40_000.0, rho, z_ref, depth))
    np.testing.assert_allclose(ridge, expected, rtol=1e-9)
    np.testing.assert_allclose(ridge, 5.3e11, rtol=0.01)
    assert torque.ridge_push_potential_energy_n_per_m(np.array([11_000.0]), np.array([40_000.0]), rho, 40_000.0)[0] == pytest.approx(0.0, abs=1e3)


def test_potential_energy_ridge_push_does_not_depend_on_the_compensation_depth():
    # Isostatic columns weigh the same below both, so integrating deeper adds nothing.
    rho = lithosphere.RHO_OCEANIC_CRUST
    hc, hm = np.array([11_000.0]), np.array([8_000.0])
    z = lithosphere.isostatic_elevation(hc, hm, rho)
    ref = lithosphere.isostatic_elevation(hc, np.array([40_000.0]), rho)
    shallow, deep = (torque._column_pressure_integral(hc, hm, rho, z, d) - torque._column_pressure_integral(hc, np.array([40_000.0]), rho, ref, d)
                     for d in (60_000.0, 300_000.0))
    np.testing.assert_allclose(shallow, deep, rtol=1e-9)


def test_trench_normal_slab_drag_resists_only_motion_toward_the_trench():
    # B.2 (RFC 0021): zero torque for trench-parallel motion, the isotropic torque for trench-normal motion, and the
    # same with a neighbour direction that isn't tangent to the sphere.
    spacing = line_spacing_rad(1.0)
    mask = np.ones(1, dtype=bool)
    for direction in ((0.0, 1.0, 0.0), (0.3, 1.0, 0.0)):
        inputs = _one_node(direction)
        inputs.forms = _forms(slab_drag="trench_normal")
        k = torque.slab_drag_coefficient_matrix(inputs, mask, spacing)
        np.testing.assert_allclose(k, k.T)
        assert np.linalg.eigvalsh(k).min() >= -1e-9 * np.abs(k).max()
        parallel = np.array([0.0, -1.0, 0.0])  # moves (1, 0, 0) north, along the trench
        normal = np.array([0.0, 0.0, 1.0])  # moves (1, 0, 0) toward +y, the trench
        np.testing.assert_allclose(k @ parallel, 0.0, atol=1e-12 * np.abs(k).max())
        isotropic = torque.slab_drag_coefficient_matrix(_one_node(direction), mask, spacing)
        np.testing.assert_allclose(k @ normal, isotropic @ normal, rtol=1e-12)


def test_trench_normal_slab_drag_forces_add_up_to_its_matrix():
    spacing = line_spacing_rad(1.0)
    plate, inputs, mask = _contact_band(spacing, 4)
    inputs.forms = _forms(slab_drag="trench_normal")
    omega = np.array([1e-9, -2e-9, 3e-9])
    forces = torque.slab_drag_force_vectors_n(inputs, mask, spacing, omega)
    torque_nm = np.cross(inputs.own_points * lithosphere.PLANET_RADIUS_M, forces).sum(axis=0)
    expected = -torque.slab_drag_coefficient_matrix(inputs, mask, spacing) @ omega
    np.testing.assert_allclose(torque_nm, expected, rtol=0.0, atol=1e-10 * np.linalg.norm(expected))


def test_trench_normal_slab_drag_acts_only_on_nodes_that_pull():
    # #979 review: RFC 0021's K_slab sums "over nodes with positive pull". A buoyant continental node behind the slab
    # has no sunk slab to shear, so under B.2 it gets no drag, and today's isotropic form is left as it was.
    spacing = line_spacing_rad(1.0)
    plate, inputs, mask = _contact_band(spacing, 4, hc=0.0, hm=40_000.0)
    half = len(mask) // 2
    inputs.own_hc[half:] = 35_000.0  # the second half of the band is a continental terrane: buoyant
    inputs.own_hm[half:] = 10_000.0
    force = torque.slab_pull_force_n(plate, inputs, mask, spacing)
    pulls = force > 0.0
    assert pulls[:half].all() and not pulls[half:].any()
    np.testing.assert_array_equal(torque.pulling_nodes(plate, inputs, mask), pulls)
    omega = np.array([1e-9, -2e-9, 3e-9])
    inputs.forms = _forms(slab_drag="trench_normal")
    drag_nodes = torque.slab_drag_nodes(plate, inputs, mask)
    np.testing.assert_array_equal(drag_nodes, pulls)
    only_pulled = torque.slab_drag_coefficient_matrix(inputs, pulls, spacing)
    np.testing.assert_allclose(torque.slab_drag_torque(plate, inputs, mask, spacing), -only_pulled @ plate.omega)
    forces = torque.slab_drag_force_vectors_n(inputs, drag_nodes, spacing, omega)
    assert not np.any(forces[~pulls])
    inputs.forms = _forms()
    np.testing.assert_array_equal(torque.slab_drag_nodes(plate, inputs, mask), mask)
    # Drag follows the actual pull: with no pull fraction nothing pulls, so nothing is dragged (G2 searches f_pull).
    inputs.forms = _forms(slab_drag="trench_normal", pull_fraction=0.0)
    assert not torque.slab_drag_nodes(plate, inputs, mask).any()


def test_age_force_column_follows_the_cooling_law_and_never_drops_below_the_cells_hm():
    # B.3 (RFC 0021): 54, 81 and 84 km at 25, 50 and 100 Myr with 11 km of crust; the cell's own Hm near the ridge
    # and where undated; a continental cell keeps its Hm.
    n = 5
    inputs = torque.BoundaryForceInputs(
        own_points=np.tile([1.0, 0.0, 0.0], (n, 1)), own_hc=np.full(n, 11_000.0), own_hm=np.full(n, 8_000.0),
        own_crust_type_codes=np.zeros(n, dtype=np.int8), dist_to_neighbor=np.full(n, np.inf), direction_to_neighbor=np.zeros((n, 3)),
        neighbor_is_oceanic=np.zeros(n, dtype=bool), neighbor_omega=np.zeros((n, 3)),
    )
    inputs.own_age_yr = np.array([25e6, 50e6, 100e6, 0.1e6, np.nan])
    hm = torque.force_column_hm(_OceanicPlate(), inputs, _forms(age_column=True))
    np.testing.assert_allclose(hm[:3], [54_000.0, 13_000.0 * np.sqrt(50.0) - 11_000.0, 84_000.0])
    np.testing.assert_array_equal(hm[3:], 8_000.0)

    class Continental:
        crust_type = "continental"

    np.testing.assert_array_equal(torque.force_column_hm(Continental(), inputs, _forms(age_column=True)), 8_000.0)


def test_age_force_column_makes_old_floor_pull_harder():
    spacing = line_spacing_rad(1.0)
    plate, inputs, mask = _contact_band(spacing, 2, hc=11_000.0, hm=40_000.0)
    plate.crust_type = "oceanic"
    before = torque.slab_pull_force_n(plate, inputs, mask, spacing)
    inputs.own_age_yr = np.full(len(mask), 100e6)
    inputs.forms = _forms(age_column=True)
    inputs.force_hm = torque.force_column_hm(plate, inputs, inputs.forms)
    np.testing.assert_allclose(torque.slab_pull_force_n(plate, inputs, mask, spacing), before * 84.0 / 40.0, rtol=1e-12)


def test_pull_fraction_scales_the_pull():
    spacing = line_spacing_rad(1.0)
    plate, inputs, mask = _contact_band(spacing, 2, hc=11_000.0, hm=40_000.0)
    plate.crust_type = "oceanic"
    full = torque.slab_pull_force_n(plate, inputs, mask, spacing)
    inputs.forms = _forms(pull_fraction=0.25)
    np.testing.assert_allclose(torque.slab_pull_force_n(plate, inputs, mask, spacing), 0.25 * full, rtol=1e-12)


def test_ramp_subduction_pulls_slow_closing_in_proportion_where_the_gate_pulled_nothing():
    # B.4a (RFC 0021): at 0.5 cm/yr the 1 cm/yr gate drops the node; the ramp keeps it at half pull.
    plate = SimpleNamespace(crust_type="oceanic", omega=np.array([0.0, 0.0, mantle.cm_per_yr_to_rad_per_yr(0.5)]))
    inputs, reach, spacing = _one_node(hm=40_000.0), 0.01, line_spacing_rad(1.0)
    assert not torque.subducting_boundary_mask(plate, inputs, reach).any()
    inputs.forms = _forms(subduction_test="ramp")
    mask = torque.subducting_boundary_mask(plate, inputs, reach)
    assert mask.all()
    full = torque.slab_pull_force_n(plate, _one_node(hm=40_000.0), mask, spacing)
    np.testing.assert_allclose(torque.slab_pull_force_n(plate, inputs, mask, spacing), 0.5 * full, rtol=1e-9)


def test_geometric_subduction_pulls_a_stalled_contact_but_not_a_diverging_one_or_the_younger_ocean():
    # B.4b (RFC 0021): down-going crust at any contact that isn't diverging; where ocean meets ocean, the older side.
    reach = 0.01
    stalled = SimpleNamespace(crust_type="oceanic", omega=np.zeros(3))
    opening = SimpleNamespace(crust_type="oceanic", omega=np.array([0.0, 0.0, -mantle.cm_per_yr_to_rad_per_yr(3.0)]))
    inputs = _one_node()
    inputs.forms = _forms(subduction_test="geometric")
    assert torque.subducting_boundary_mask(stalled, inputs, reach).all()
    assert not torque.subducting_boundary_mask(opening, inputs, reach).any()
    inputs.own_age_yr, inputs.neighbor_age_yr = np.array([20e6]), np.array([60e6])
    assert not torque.subducting_boundary_mask(stalled, inputs, reach).any()
    inputs.own_age_yr = np.array([90e6])
    assert torque.subducting_boundary_mask(stalled, inputs, reach).all()


@functools.cache
def _small_world():
    from app.world import generate_world

    return generate_world(seed=744, num_plates=6, node_density=0.5, cratons_first=False)


def test_default_forms_leave_the_motion_solve_bit_identical(monkeypatch):
    # With every switch off, attaching the forms changes nothing the solve reads.
    world = copy.deepcopy(_small_world())
    with_forms = torque.solve_plates_quasistatic(world)
    monkeypatch.setattr(torque, "apply_force_forms", lambda world, plate, neighbours, inputs, forms: inputs)
    without = torque.solve_plates_quasistatic(world)
    for plate_id, omega in without.items():
        np.testing.assert_array_equal(with_forms[plate_id], omega)


@pytest.mark.parametrize("knobs", [
    {"ridge_push_form": "potential_energy"}, {"slab_drag_form": "trench_normal"}, {"age_force_column": True},
    {"subduction_test": "ramp"}, {"subduction_test": "geometric"},
    {"ridge_push_form": "potential_energy", "slab_drag_form": "trench_normal", "age_force_column": True, "subduction_test": "geometric",
     "slab_pull_fraction": 0.5},
])
def test_each_force_form_keeps_the_solve_converged_and_closed(knobs):
    world = copy.deepcopy(_small_world())
    for name, value in knobs.items():
        setattr(world, name, value)
    diagnostics: dict = {}
    torque.solve_plates_quasistatic(world, diagnostics=diagnostics)
    assert diagnostics["solver_converged"]
    assert diagnostics["residual_torque_norm_nm"] <= 1e-9 * diagnostics["driving_torque_norm_nm"]


def test_world_without_the_force_form_fields_loads_with_todays_forms():
    from app import persistence

    world = copy.deepcopy(_small_world())
    world.ridge_push_form = "potential_energy"
    assert persistence.load_world_bytes(persistence.save_world_bytes(world)).ridge_push_form == "potential_energy"
    for name in ("ridge_push_form", "slab_drag_form", "age_force_column", "subduction_test", "slab_pull_fraction", "subduction_gate_cm_per_yr"):
        world.__dict__.pop(name, None)
    loaded = persistence.load_world_bytes(persistence.save_world_bytes(world))
    assert torque.force_forms(loaded) == torque.ForceForms(elapsed_years=loaded.elapsed_years)


def test_rust_boundary_nearest_preserves_ties_and_missing_neighbours():
    if torque._rust is None or not hasattr(torque._rust, "boundary_nearest_lists_rs"):
        import pytest
        pytest.skip("Rust boundary kernel unavailable")
    distances = np.array([[1.0, np.inf, 2.0, np.inf], [1.0, 3.0, 1.0, np.inf]])
    indices = np.array([[4, -1, 5, -1], [8, 9, 10, -1]], dtype=np.int64)
    d, owner, index = torque._rust.boundary_nearest_lists_rs(list(distances), list(indices))
    np.testing.assert_array_equal(d, [1.0, 3.0, 1.0, np.inf])
    np.testing.assert_array_equal(owner, [0, 1, 1, -1])
    np.testing.assert_array_equal(index, [4, 9, 10, -1])


def _make_front_world(attached_side: int = 0, c_a_m: float = 250_000.0, rate_a: float = 0.0, arm: str = "A2"):
    from app import contact_fronts, slabs

    world = copy.deepcopy(_small_world())
    world.slab_memory = True
    world.slab_arm = arm
    world.slab_ribbons = slabs.SlabRibbon()
    world.slab_inventory = slabs.SlabInventory()
    world.slab_ledger = slabs.SlabLedger()
    spacing = line_spacing_rad(world.node_density)
    reach = torque.boundary_force_reach_rad(spacing)
    p0, p1 = sorted((p for p in world.plates if p.node_count() > 0), key=lambda p: p.plate_id)[:2]
    in0 = torque.gather_boundary_force_inputs(p0, [p1], spacing, reach)
    in1 = torque.gather_boundary_force_inputs(p1, [p0], spacing, reach)
    band0 = (in0.dist_to_neighbor <= reach) & (in0.neighbor_plate_id == p1.plate_id)
    band1 = (in1.dist_to_neighbor <= reach) & (in1.neighbor_plate_id == p0.plate_id)
    front = contact_fronts.ContactFront(
        front_id=0,
        plate_ids=(p0.plate_id, p1.plate_id),
        side_a_points=geometry.to_local(p0.frame, in0.own_points[band0]),
        side_b_points=geometry.to_local(p1.frame, in1.own_points[band1]),
        normal=np.array([1.0, 0.0, 0.0]),
        length_m=1_000_000.0,
        attached_side=attached_side,
        c_a_m=c_a_m,
        consumption_rate_a_m_per_yr=rate_a,
        onset_a_years=0.0 if attached_side == p0.plate_id else float("nan"),
        last_consumption_a_years=0.0 if attached_side == p0.plate_id else float("nan"),
    )
    world.contact_fronts = [front]
    world.next_contact_front_id = 1
    return world, p0, p1, spacing, reach


def test_phase1b_closing_without_consumption_never_pulls():
    world, p0, p1, spacing, reach = _make_front_world(attached_side=-1, c_a_m=0.0)
    # Force strong positive closing between p0 and p1
    p0.set_omega(np.array([0.0, 0.0, 1e-7]))
    p1.set_omega(np.array([0.0, 0.0, -1e-7]))
    inputs = torque.gather_boundary_force_inputs(p0, [p1], spacing, reach)
    torque.apply_slab_memory(world, p0, inputs, reach, dt_years=1_000_000.0)
    mask = torque.subducting_boundary_mask(p0, inputs, reach, world=world)
    assert not np.any(mask)


def test_phase1b_seeded_slab_pulls_at_zero_closing():
    world, p0, p1, spacing, reach = _make_front_world(attached_side=0, c_a_m=250_000.0)
    p0.set_omega(np.zeros(3))
    p1.set_omega(np.zeros(3))
    inputs = torque.gather_boundary_force_inputs(p0, [p1], spacing, reach)
    torque.apply_slab_memory(world, p0, inputs, reach, dt_years=1_000_000.0)
    mask = torque.subducting_boundary_mask(p0, inputs, reach, world=world)
    assert np.any(mask)
    pull = torque.slab_pull_force_n(p0, inputs, mask, spacing)
    assert float(pull.sum()) > 0.0
    # Other side never pulls on the same front
    in1 = torque.gather_boundary_force_inputs(p1, [p0], spacing, reach)
    torque.apply_slab_memory(world, p1, in1, reach, dt_years=1_000_000.0)
    assert not np.any(torque.subducting_boundary_mask(p1, in1, reach, world=world))


def test_phase1b_ramp_pull_drag_and_step_partition_impulse():
    from app import contact_fronts

    # 1 Myr vs 2 Myr accumulated pull impulse from C=0, r=0 at onset over 20 Myr (<= 10%), and across cap (<= 5%).
    l_sink = 250_000.0
    r = 0.03  # 30 km / Myr
    def impulse(dt_myr: float, c0: float, r0: float, total_myr: float) -> float:
        c, rate, tot = c0, r0, 0.0
        dt = dt_myr * 1e6
        for _ in range(int(round(total_myr / dt_myr))):
            lb = contact_fronts.step_mean_l_bar(c, rate, dt, l_sink, extrapolate=True)
            tot += lb * dt
            c += r * dt
            rate = r
        return tot

    imp1 = impulse(1.0, 0.0, 0.0, 20.0)
    imp2 = impulse(2.0, 0.0, 0.0, 20.0)
    assert abs(imp1 - imp2) / imp1 <= 0.10

    cap1 = impulse(1.0, 150_000.0, r, 10.0)
    cap2 = impulse(2.0, 150_000.0, r, 10.0)
    assert abs(cap1 - cap2) / cap1 <= 0.05

    # dt > 2 Myr disables extrapolation
    assert contact_fronts.step_mean_l_bar(100_000.0, 0.05, 5_000_000.0, l_sink, extrapolate=True) == 100_000.0

    # Pull and drag scale together with L_bar
    world, p0, p1, spacing, reach = _make_front_world(attached_side=0, c_a_m=125_000.0)
    in_half = torque.gather_boundary_force_inputs(p0, [p1], spacing, reach)
    torque.apply_slab_memory(world, p0, in_half, reach, dt_years=0.0)
    mask = torque.subducting_boundary_mask(p0, in_half, reach, world=world)
    pull_half = torque.slab_pull_force_n(p0, in_half, mask, spacing)
    drag_half = torque.slab_drag_coefficient_matrix(in_half, mask, spacing)

    world.contact_fronts[0].c_a_m = 250_000.0
    in_full = torque.gather_boundary_force_inputs(p0, [p1], spacing, reach)
    torque.apply_slab_memory(world, p0, in_full, reach, dt_years=0.0)
    pull_full = torque.slab_pull_force_n(p0, in_full, mask, spacing)
    drag_full = torque.slab_drag_coefficient_matrix(in_full, mask, spacing)
    np.testing.assert_allclose(pull_half, 0.5 * pull_full)
    np.testing.assert_allclose(drag_half, 0.5 * drag_full)


def test_phase1b_jam_stops_extrapolation_and_mirrors_after_last_ocean_consumed():
    world, p0, p1, spacing, reach = _make_front_world(attached_side=0, c_a_m=100_000.0, rate_a=0.05)
    # Turn ALL nodes of both p0 and p1 into continental crust with thick continental crust (no ocean cells left!)
    for p in (p0, p1):
        n = p.node_count()
        p.set_fields_on_plate(
            crust_type_code=np.full(n, CRUST_TYPE_CONTINENTAL, dtype=np.int8),
            crustal_thickness_m=np.full(n, 35_000.0),
        )
    p0.set_omega(np.zeros(3))
    p1.set_omega(np.zeros(3))
    in0 = torque.gather_boundary_force_inputs(p0, [p1], spacing, reach)
    torque.apply_slab_memory(world, p0, in0, reach, dt_years=1_000_000.0)
    # Jammed contact disables extrapolation: L_bar == min(C, L_sink) == 100_000.0 (not 125_000.0)
    assert world.contact_fronts[0].l_bar_solve_a_m == 100_000.0

    # Both plates see the exact same jam at the front even with zero ocean cells left
    jam0 = torque.contact_jam_factor(p0, world, [p1], in0, reach)
    in1 = torque.gather_boundary_force_inputs(p1, [p0], spacing, reach)
    torque.apply_slab_memory(world, p1, in1, reach, dt_years=1_000_000.0)
    jam1 = torque.contact_jam_factor(p1, world, [p0], in1, reach)
    assert float(jam0.max()) > 0.0
    assert np.isclose(float(jam0.max()), float(jam1.max()))
    assert np.any(torque.slab_attached_continent(p0, in0, reach, world=world))
    assert not np.any(torque.slab_attached_continent(p1, in1, reach, world=world))


def test_phase1b_attribution_arms_and_rift_damage_l_bar():
    from app import rift_damage

    # A1 gives full L_sink for C > 0; A2 gives C < L_sink
    w1, p0, p1, spacing, reach = _make_front_world(attached_side=0, c_a_m=100_000.0, arm="A1")
    in1 = torque.gather_boundary_force_inputs(p0, [p1], spacing, reach)
    torque.apply_slab_memory(w1, p0, in1, reach, dt_years=1_000_000.0)
    assert w1.contact_fronts[0].l_bar_solve_a_m == 250_000.0
    assert w1.warmup_falloff_rad == 0.25

    w2, p0b, _, _, _ = _make_front_world(attached_side=0, c_a_m=100_000.0, arm="A2")
    w2.contact_fronts[0].l_bar_solve_a_m = 100_000.0
    f_a2, _ = rift_damage.force_inputs(w2, p0b)
    w2.contact_fronts[0].l_bar_solve_a_m = 200_000.0
    f_a2_double, _ = rift_damage.force_inputs(w2, p0b)
    assert np.linalg.norm(f_a2_double.slab_pull_n) > np.linalg.norm(f_a2.slab_pull_n)
    np.testing.assert_allclose(f_a2_double.slab_pull_n, 2.0 * f_a2.slab_pull_n)

    # A1m respects closing speed gate + C > 0; A1p ignores contact_fronts and keeps 1 side by age
    w1m, p0m, p1m, _, _ = _make_front_world(attached_side=-1, c_a_m=0.0, arm="A1m")
    inm = torque.gather_boundary_force_inputs(p0m, [p1m], spacing, reach)
    torque.apply_slab_memory(w1m, p0m, inm, reach, dt_years=1_000_000.0)
    assert not np.any(torque.subducting_boundary_mask(p0m, inm, reach, world=w1m))
    w1m.slab_arm = "A1p"
    w1m.elapsed_years = 20_000_000.0
    p0m.set_fields_on_plate(node_created_years=np.zeros(p0m.node_count()))
    p1m.set_fields_on_plate(node_created_years=np.full(p1m.node_count(), 10_000_000.0))
    p0m.set_omega(np.array([0.0, 0.0, 1e-7]))
    p1m.set_omega(np.array([0.0, 0.0, -1e-7]))
    in_p0 = torque.gather_boundary_force_inputs(p0m, [p1m], spacing, reach)
    in_p1 = torque.gather_boundary_force_inputs(p1m, [p0m], spacing, reach)
    torque.apply_force_forms(w1m, p0m, [p1m], in_p0, torque.force_forms(w1m))
    torque.apply_force_forms(w1m, p1m, [p0m], in_p1, torque.force_forms(w1m))
    m0 = torque.subducting_boundary_mask(p0m, in_p0, reach, world=w1m)
    m1 = torque.subducting_boundary_mask(p1m, in_p1, reach, world=w1m)
    # Exactly one side pulls on equal-age contact (lower plate id wins)
    assert np.any(m0) and not np.any(m1)


def test_phase1b_mixed_band_25pct_jam_stops_extrapolation_and_b4_ramp_bypassed():
    # Unjammed ocean band extrapolates C + r * t -> l_bar_solve_a_m = 125_000.0.
    w_free, p0_f, p1_f, spacing, reach = _make_front_world(attached_side=0, c_a_m=100_000.0, rate_a=0.05)
    p0_f.set_omega(np.zeros(3))
    p1_f.set_omega(np.zeros(3))
    in_free = torque.gather_boundary_force_inputs(p0_f, [p1_f], spacing, reach)
    torque.apply_slab_memory(w_free, p0_f, in_free, reach, dt_years=1_000_000.0)
    assert w_free.contact_fronts[0].l_bar_solve_a_m == 125_000.0

    # Mixed band (~25% continental jammed nodes, <50%): stops extrapolation so l_bar_solve_a_m == 100_000.0.
    w_mix, p0, p1, spacing, reach = _make_front_world(attached_side=0, c_a_m=100_000.0, rate_a=0.05)
    p0.set_omega(np.zeros(3))
    p1.set_omega(np.zeros(3))
    in_pre = torque.gather_boundary_force_inputs(p0, [p1], spacing, reach)
    band_idx = np.flatnonzero((in_pre.dist_to_neighbor <= reach) & (in_pre.neighbor_plate_id == p1.plate_id))
    assert len(band_idx) >= 4
    n_jam = max(1, len(band_idx) // 4)
    codes = p0.collect("crust_type_code").copy()
    hc = p0.collect("crustal_thickness_m").copy()
    codes[band_idx[:n_jam]] = CRUST_TYPE_CONTINENTAL
    hc[band_idx[:n_jam]] = 35_000.0
    p0.set_fields_on_plate(crust_type_code=codes, crustal_thickness_m=hc)
    in_mix = torque.gather_boundary_force_inputs(p0, [p1], spacing, reach)
    torque.apply_slab_memory(w_mix, p0, in_mix, reach, dt_years=1_000_000.0)
    assert w_mix.contact_fronts[0].l_bar_solve_a_m == 100_000.0

    # Under A4, B.4 ramp (`subduction_test="ramp"`) is bypassed so stationary seeded slabs pull at full strength.
    w4, p0_4, p1_4, spacing4, reach4 = _make_front_world(attached_side=0, c_a_m=250_000.0, arm="A4")
    p0_4.set_omega(np.zeros(3))
    p1_4.set_omega(np.zeros(3))
    in_gate = torque.gather_boundary_force_inputs(p0_4, [p1_4], spacing4, reach4)
    torque.apply_slab_memory(w4, p0_4, in_gate, reach4, dt_years=1_000_000.0)
    mask4 = torque.subducting_boundary_mask(p0_4, in_gate, reach4, world=w4)
    pull_gate = torque.slab_pull_force_n(p0_4, in_gate, mask4, spacing4)

    w4.subduction_test = "ramp"
    in_ramp = torque.gather_boundary_force_inputs(p0_4, [p1_4], spacing4, reach4)
    torque.apply_force_forms(w4, p0_4, [p1_4], in_ramp, torque.force_forms(w4))
    torque.apply_slab_memory(w4, p0_4, in_ramp, reach4, dt_years=1_000_000.0)
    assert torque.subduction_pull_weight(p0_4, in_ramp, mask4) is None
    pull_ramp = torque.slab_pull_force_n(p0_4, in_ramp, mask4, spacing4)
    np.testing.assert_allclose(pull_ramp, pull_gate)



def test_initiation_capacity_ramps_to_zero_at_l_init():
    # RFC 0023 pull-memory rung 2 (#1180): capacity is a force, linear in remaining initiation length.
    cap = torque.initiation_capacity_n_per_m
    assert cap(0.0, 150_000.0, 2.5e12) == pytest.approx(2.5e12)
    assert cap(75_000.0, 150_000.0, 2.5e12) == pytest.approx(1.25e12)
    assert cap(150_000.0, 150_000.0, 2.5e12) == 0.0
    assert cap(300_000.0, 150_000.0, 2.5e12) == 0.0


def _initiation_fake_world():
    from scipy.spatial import cKDTree

    from app import contact_fronts

    def plate(pid, lat):
        pts = geometry.latlon_to_xyz(np.radians(np.full(4, lat)), np.radians(np.linspace(-2.0, 2.0, 4)))
        p = SimpleNamespace(plate_id=pid, frame=np.eye(3), _pts=pts, _created=np.full(4, -80e6))
        p.get_node_kdtree = lambda: cKDTree(p._pts)
        p.collect = lambda name: p._created
        return p

    pa, pb = plate(0, 0.0), plate(1, 0.5)
    front = contact_fronts.ContactFront(
        front_id=0, plate_ids=(0, 1),
        side_a_points=pa._pts.copy(), side_b_points=pb._pts.copy(),
        normal=np.array([0.0, 0.0, 1.0]), length_m=1_000_000.0,
        boundary_class="convergent", attached_side=0, c_a_m=0.0,
    )
    world = SimpleNamespace(
        elapsed_years=0.0, contact_fronts=[front],
        slab_l_init_m=150_000.0, slab_r_peak_n_per_m=2.5e12,
    )
    return world, [pa, pb], front


def test_initiation_contact_holds_below_capacity_and_yields_above_at_any_step():
    # Virgin contact (C=0 on the older/attached side): below capacity the bounded
    # contact holds closing at zero; above capacity it yields and closes. The
    # capacity is a force, so the same loads give the same result at 1 or 2 Myr steps.
    from app.quasistatic import solve_quasistatic_contacts

    world, plates, _front = _initiation_fake_world()
    index = {0: 0, 1: 1}
    b_map, a_map, capacity, pairs = torque._initiation_resistance_response(world, plates, index)
    assert pairs == [(0, 1)]
    assert capacity == pytest.approx([2.5e12])

    drag = np.eye(6) * 1e30
    for _dt_myr in (1.0, 2.0):  # step length never enters the force capacity
        # Drive plate A along the contact's own closing direction.
        omega_free = np.zeros(6)
        omega_free[:3] = a_map[0, :3] / np.linalg.norm(a_map[0, :3]) * 1e-11
        assert a_map[0] @ omega_free > 0.0
        driving = drag @ omega_free
        held = solve_quasistatic_contacts(drag, driving, b_map, a_map, capacity)
        assert abs(held.closing_rate[0]) < 1e-12
        # Load far beyond capacity: contact yields at capacity and closing resumes.
        driving_big = drag @ (omega_free * 1e10)
        yielded = solve_quasistatic_contacts(drag, driving_big, b_map, a_map, capacity)
        assert yielded.contact_force_n_per_m[0] == pytest.approx(capacity[0], rel=1e-6)
        assert yielded.closing_rate[0] > 0.0
