import copy

import numpy as np
import pytest
from app import faults, geometry, lithosphere, persistence, terranes
from app.elevation_lines import (
    CRUST_TYPE_CONTINENTAL,
    CRUST_TYPE_OCEANIC,
    ELEV_CHANGE_FAULT_NORMAL,
    ELEV_CHANGE_FAULT_REVERSE,
    ELEV_CHANGE_FAULT_STRIKE_SLIP,
    PLANET_RADIUS_KM,
)
from app.faults import (
    Fault,
    FaultSystem,
    _KIND_NORMAL,
    _KIND_REVERSE,
    _KIND_STRIKE_SLIP,
    _cull_inactive_systems,
    _cull_scars,
    _regime_from_closing,
    reconcile_faults,
    update_faults,
)
from app.world import World, generate_world, step_world

from .quad_fixtures import quad_plate

# A high BASE_SPAWN_RATE keeps the step-count (and so the runtime) of the integration tests
# low while still exercising spawn/age/retire/reconcile -- the default rate is tuned for
# plausibility over a long run, not for a 15-step test.
pytestmark = pytest.mark.usefixtures("_fast_faults")


@pytest.fixture
def _fast_faults(monkeypatch):
    monkeypatch.setattr(faults, "BASE_SPAWN_RATE_PER_MYR", 40.0)
    monkeypatch.setattr(faults, "LIFESPAN_MIN_MYR", 2.0)
    monkeypatch.setattr(faults, "LIFESPAN_MAX_MYR", 6.0)
    # Systems too: spawn them often, and let them retire inside a ~15-step test.
    monkeypatch.setattr(faults, "SYSTEM_SPAWN_FRACTION", 0.5)
    monkeypatch.setattr(faults, "SYSTEM_LIFESPAN_MIN_MYR", 4.0)
    monkeypatch.setattr(faults, "SYSTEM_LIFESPAN_MAX_MYR", 10.0)


# Coarse climate/fluid/plate grids: these tests assert fault bookkeeping, not climate or wind
# fidelity, and each generate+step cost dominated the unit suite (#826).
_COARSE = dict(node_density=0.5, climate_density=0.5, fluid_density=0.5)


def _run(seed: int, *, plates: int = 8, steps: int = 15, dt: float = 1_000_000) -> World:
    world = generate_world(seed=seed, num_plates=plates, **_COARSE)
    for _ in range(steps):
        step_world(world, dt)
    return world


@pytest.fixture(scope="module")
def _seed7_checkpoints():
    return {}


@pytest.fixture
def _seed7(_fast_faults, _seed7_checkpoints):
    # Build lazily under _fast_faults, even when step 10 is requested first (#1339).
    # Only tests without additional simulation patches can share this trajectory.
    def world_at(steps):
        assert steps in (8, 10)
        assert faults.BASE_SPAWN_RATE_PER_MYR == 40.0
        if 8 not in _seed7_checkpoints:
            _seed7_checkpoints[8] = _run(seed=7, steps=8)
        if steps == 10 and 10 not in _seed7_checkpoints:
            world = copy.deepcopy(_seed7_checkpoints[8])
            for _ in range(2):
                step_world(world, 1_000_000)
            _seed7_checkpoints[10] = world
        return copy.deepcopy(_seed7_checkpoints[steps])

    return world_at


def _fault(**kw) -> Fault:
    """A minimal Fault for the pure-helper tests -- geometry is a short arc near (1, 0, 0) in
    the identity frame; only the fields a given test reads need to be meaningful."""
    n = kw.pop("n_nodes", 5)
    ang = np.linspace(-0.02, 0.02, n)
    phi = kw.pop("local_phi", ang)
    theta = kw.pop("local_theta", np.zeros(n))
    defaults = dict(
        fault_id=0,
        plate_id=0,
        kind=_KIND_REVERSE,
        local_phi=phi,
        local_theta=theta,
        slip_rate_m_per_myr=3000.0,
        dip_deg=30.0,
        strike_sense=1,
        dip_dir_local=np.array([0.0, 1.0, 0.0]),
        lifespan_myr=10.0,
        birth_years=0.0,
        birth_distance_from_boundary_km=100.0,
    )
    defaults.update(kw)
    return Fault(**defaults)


# --------------------------------------------------------------------------- pure helpers


def test_regime_from_closing_follows_andersonian_sign():
    from app import boundary

    thr = boundary.TRANSFORM_RATE_THRESHOLD
    assert _regime_from_closing(2.0 * thr) == _KIND_REVERSE  # shortening -> thrust
    assert _regime_from_closing(-2.0 * thr) == _KIND_NORMAL  # extension -> normal
    assert _regime_from_closing(0.0) == _KIND_STRIKE_SLIP  # neither -> wrench


def test_length_km_is_the_summed_great_circle_arc():
    n = 6
    f = _fault(local_phi=np.zeros(n), local_theta=np.linspace(0.0, 0.1, n))
    assert f.length_km() == pytest.approx(0.1 * faults.PLANET_RADIUS_KM, rel=1e-6)


def test_cull_scars_caps_inactive_scars_per_plate_keeping_the_youngest():
    world = World(seed=0, plates=[])
    n = faults.MAX_SCARS_PER_PLATE + 5
    for i in range(n):
        world.faults.append(_fault(fault_id=i, active=False, age_myr=float(i)))  # older = higher age
    world.faults.append(_fault(fault_id=999, active=True, age_myr=500.0))

    _cull_scars(world)

    kept = world.faults
    assert sum(not f.active for f in kept) == faults.MAX_SCARS_PER_PLATE
    assert any(f.fault_id == 999 for f in kept)  # active never culled
    assert min(f.age_myr for f in kept if not f.active) == 5.0  # the 5 oldest scars dropped


def test_cull_scars_is_per_plate_not_global():
    world = World(seed=0, plates=[])
    for pid in (0, 1):
        for i in range(faults.MAX_SCARS_PER_PLATE - 1):
            world.faults.append(_fault(fault_id=pid * 1000 + i, plate_id=pid, active=False, age_myr=float(i)))
    _cull_scars(world)
    assert len(world.faults) == 2 * (faults.MAX_SCARS_PER_PLATE - 1)  # neither plate over the cap


def test_update_faults_noop_for_empty_world():
    world = World(seed=0, plates=[])
    assert update_faults(world, years=1_000_000) is None
    assert world.faults == []


# --------------------------------------------------------------------------- spawn / age / retire


def test_faults_accumulate_with_a_mix_of_regimes_and_lock_up_as_scars():
    world = _run(seed=3, steps=10)

    assert len(world.faults) > 5
    kinds = {f.kind for f in world.faults}
    assert kinds <= {_KIND_NORMAL, _KIND_REVERSE, _KIND_STRIKE_SLIP}
    assert len(kinds) >= 2

    matured = [f for f in world.faults if f.age_myr > 0.0]
    assert matured and all(f.cumulative_offset_m > 0.0 for f in matured if f.active)
    assert any(not f.active for f in world.faults)  # some have locked up
    for f in world.faults:
        if not f.active:
            assert f.age_myr >= f.lifespan_myr  # only retires past its drawn lifespan

    messages = " ".join(m for _, m in world.events)
    assert "locked up" in messages


def test_spawning_is_deterministic_per_seed():
    key = lambda w: sorted(
        (f.fault_id, f.kind, round(f.cumulative_offset_m, 3), round(f.age_myr, 6)) for f in w.faults
    )
    # Three runs, not four, and 3 steps: same seed twice must match, a different seed must not.
    first = key(_run(seed=11, steps=3))
    assert first == key(_run(seed=11, steps=3))
    assert first != key(_run(seed=12, steps=3))


class _StubPlate:
    """Just enough of a plate for _maybe_spawn_faults' spawn path (identity frame)."""

    def __init__(self):
        self.plate_id = 0
        self.frame = np.eye(3)
        self.omega = np.array([0.0, 0.0, 1e-8])

    def node_count(self):
        return 400


def test_point_overlap_nodes_spawn_extra_faults_flagged_born_in_overlap(monkeypatch):
    world = World(seed=1, plates=[])
    plate = _StubPlate()
    # 400 own nodes on a small patch; the first 120 sit *on top of* a neighbour (dist ~ 0),
    # the rest are a normal ~1.5-spacing boundary gap away.
    ang = np.linspace(-0.05, 0.05, 400)
    own = np.stack([np.cos(ang), np.sin(ang), np.zeros_like(ang)], axis=1)
    dist = np.full(400, 0.02)
    dist[:120] = 1e-4  # overlap
    nn_omega = np.tile(np.array([0.0, 1e-7, 0.0]), (400, 1))
    nn_pts = own + np.array([0.0, 0.0, 1e-3])
    monkeypatch.setattr(faults, "_plate_stress", lambda w, p: (own, dist, nn_omega, nn_pts))

    def spawn_counts():
        world.faults = []
        world.next_fault_id = 0
        world.next_fault_system_id = 0
        faults._maybe_spawn_faults(world, plate, total_nodes=400, years_myr=2.0)
        return world.faults

    spawned = spawn_counts()
    assert spawned, "the overlap band should push mean weight high enough to spawn"
    assert any(f.born_in_overlap for f in spawned)
    overlap_born = [f for f in spawned if f.born_in_overlap]
    # An overlap-born seed sits in the first 120 nodes -> near theta ~ 0 (the patch centre).
    assert overlap_born


# --------------------------------------------------------------------------- relief


def test_fault_relief_stamps_a_fault_reason_code_on_nearby_crust(_seed7):
    world = _seed7(10)
    assert any(f.active for f in world.faults)

    fault_reasons = {ELEV_CHANGE_FAULT_NORMAL, ELEV_CHANGE_FAULT_REVERSE, ELEV_CHANGE_FAULT_STRIKE_SLIP}
    stamped: set[int] = set()
    for plate in world.plates:
        stamped |= set(np.unique(plate.collect("elev_change_reason")).astype(int))
    assert stamped & fault_reasons


def test_reverse_fault_has_no_second_uplift_and_normal_fault_balances_relief():
    # Drive one plate's crust past a single hand-placed fault of each kind, isolated
    # from the spawn model.
    world = generate_world(seed=2, num_plates=6, **_COARSE)
    step_world(world, 1_000_000)
    world.boundary_faults = []  # isolate the hand-placed fault from the step's boundary mesh
    plate = max(world.plates, key=lambda p: p.node_count())

    def relief_delta(kind: str) -> np.ndarray:
        pts = plate.all_points_and_elevation()[0]
        mid = np.asarray(pts[len(pts) // 2])
        local_mid = mid @ plate.frame  # to_local for an orthonormal frame
        phi0 = float(np.arcsin(np.clip(local_mid[2], -1, 1)))
        theta0 = float(np.arctan2(local_mid[1], local_mid[0]))
        span = np.linspace(-0.03, 0.03, 6)
        f = _fault(
            kind=kind,
            local_phi=np.full(6, phi0),
            local_theta=theta0 + span,
            dip_dir_local=np.array([np.cos(phi0 + 0.5), 0.0, np.sin(phi0 + 0.5)]),
            slip_rate_m_per_myr=faults.SLIP_RATE_REF_M_PER_MYR,
            lifespan_myr=1e9,
            plate_id=plate.plate_id,
        )
        world.faults = [f]
        before = plate.collect("elevation").copy()
        faults._apply_plate_fault_relief(world, plate, years_myr=1.0)
        after = plate.collect("elevation")
        return after - before

    rev = relief_delta(_KIND_REVERSE)
    assert np.allclose(rev, 0.0)  # no second uplift after deform's shortening

    nrm = relief_delta(_KIND_NORMAL)
    assert np.min(nrm) < 0.0 and np.max(nrm) > 0.0  # graben down, footwall shoulder up


def test_fault_relief_backs_elevation_change_with_crustal_thickness():
    # Permanent relief is backed by Hc, with equal local donor debit and recipient
    # credit. Reverse shortening was already placed by deform().
    world = generate_world(seed=2, num_plates=6, **_COARSE)
    step_world(world, 1_000_000)
    world.boundary_faults = []  # isolate the hand-placed fault from the step's boundary mesh
    plate = max(world.plates, key=lambda p: p.node_count())

    def relief_deltas(kind: str, repeats: int = 1) -> tuple[np.ndarray, np.ndarray]:
        pts = plate.all_points_and_elevation()[0]
        mid = np.asarray(pts[len(pts) // 2])
        local_mid = mid @ plate.frame
        phi0 = float(np.arcsin(np.clip(local_mid[2], -1, 1)))
        theta0 = float(np.arctan2(local_mid[1], local_mid[0]))
        span = np.linspace(-0.03, 0.03, 6)
        f = _fault(
            kind=kind,
            local_phi=np.full(6, phi0),
            local_theta=theta0 + span,
            dip_dir_local=np.array([np.cos(phi0 + 0.5), 0.0, np.sin(phi0 + 0.5)]),
            slip_rate_m_per_myr=faults.SLIP_RATE_REF_M_PER_MYR,
            lifespan_myr=1e9,
            plate_id=plate.plate_id,
        )
        world.faults = [f] * repeats
        hc_before = plate.collect("crustal_thickness_m").copy()
        elev_before = plate.collect("elevation").copy()
        faults._apply_plate_fault_relief(world, plate, years_myr=1.0)
        hc_after = plate.collect("crustal_thickness_m")
        elev_after = plate.collect("elevation")
        return hc_after - hc_before, elev_after - elev_before

    hc_delta, elev_delta = relief_deltas(_KIND_REVERSE)
    assert np.allclose(hc_delta, 0.0)
    assert np.allclose(elev_delta, 0.0)

    # Cells differ in area, so the transfer balances volume (thickness x area), not thickness.
    areas = plate.node_areas_m2()
    hc_delta, elev_delta = relief_deltas(_KIND_NORMAL)
    dropped = elev_delta < -1e-9
    assert np.any(dropped)
    assert np.all(hc_delta[dropped] < 0.0)  # extensional throw thins Hc
    assert abs(hc_delta @ areas) < 1e-6 * (np.abs(hc_delta) @ areas)
    hc_delta, elev_delta = relief_deltas(_KIND_STRIKE_SLIP)
    assert abs(hc_delta @ areas) < 1e-6 * (np.abs(hc_delta) @ areas)
    assert np.any(elev_delta > 0.0) and np.any(elev_delta < 0.0)
    hc_delta, _ = relief_deltas(_KIND_NORMAL, repeats=4)
    assert abs(hc_delta @ areas) < 1e-6 * (np.abs(hc_delta) @ areas)
    assert np.all(plate.collect("crustal_thickness_m") <= lithosphere.MAX_CRUSTAL_THICKNESS_M + 1e-6)
    world.fault_relief_multiplier = 0.0
    hc_delta, elev_delta = relief_deltas(_KIND_NORMAL)
    assert np.allclose(hc_delta, 0.0)
    assert np.allclose(elev_delta, 0.0)


@pytest.mark.parametrize("kind", [_KIND_NORMAL, _KIND_STRIKE_SLIP])
def test_fault_relief_conserves_volume_and_carries_material_on_unequal_quad_cells(kind):
    # Issue #276: the transfer balances volume on cells of unequal area, and a donor's
    # continental material leaves with its crust, so no tracer is left above Hc for erosion
    # to clip away unbooked.
    # Keep this transfer invariant independent of the production cratons-first layout (#1135).
    world = generate_world(seed=2, num_plates=6, cratons_first=False, **_COARSE)
    step_world(world, 1_000_000)
    world.boundary_faults = []
    plate = max((p for p in world.plates if p.crust_type == "continental"), key=lambda p: p.node_count())
    areas = plate.node_areas_m2()
    assert np.ptp(areas) > 0.0
    material = plate.collect("continental_material_m")
    centre = plate.all_points_and_elevation()[0][int(np.argmax(material))]
    local = centre @ plate.frame
    phi0 = float(np.arcsin(np.clip(local[2], -1, 1)))
    theta0 = float(np.arctan2(local[1], local[0]))
    world.faults = [
        _fault(
            kind=kind,
            local_phi=np.full(6, phi0),
            local_theta=theta0 + np.linspace(-0.03, 0.03, 6),
            dip_dir_local=np.array([np.cos(phi0 + 0.5), 0.0, np.sin(phi0 + 0.5)]),
            slip_rate_m_per_myr=faults.SLIP_RATE_REF_M_PER_MYR,
            lifespan_myr=1e9,
            plate_id=plate.plate_id,
        )
    ]
    hc_before = plate.collect("crustal_thickness_m")

    faults._apply_plate_fault_relief(world, plate, years_myr=1.0)

    hc_after = plate.collect("crustal_thickness_m")
    material_after = plate.collect("continental_material_m")
    assert np.any(hc_after < hc_before - 1.0)
    assert float((hc_after - hc_before) @ areas) == pytest.approx(0.0, abs=1e-9 * float(hc_before @ areas))
    assert float(material_after @ areas) == pytest.approx(float(material @ areas), rel=1e-12)
    assert np.all(material_after <= hc_after + 1e-6)
    gained = hc_after > hc_before + 1.0
    assert np.any(material_after[gained] > material[gained])


def test_strike_slip_fault_shears_the_field_along_strike_without_crossing_the_trace():
    # A distinctive "marker" value planted on one side of an active strike-slip trace should
    # move away from its original node and reappear one row over on the *same* side after a
    # step's worth of slip -- the node field itself never crosses the trace (see GitHub issue
    # #125 item 2). A small hand-built regular plate (rather than a real generated one, whose
    # ~125 km node spacing rarely puts a second node within reach of a short hand-placed
    # trace) gives predictable node positions to assert against: five rows 0.01 rad apart, of
    # 101 cells 0.001 rad apart -- fine enough that the marker column below (picked as a
    # *fraction* of MAX_FAULT_REACH_KM, not a hardcoded distance -- see that comment) lands
    # close to its intended offset regardless of how that reach constant gets retuned. On
    # cube face 0 a column of cells shares one plate-local longitude, so columns line up
    # across rows.
    n = int(round((np.pi / 2) / 0.001))
    rows, columns = np.arange(-20, 21, 10), np.arange(-50, 51)
    rng = np.random.default_rng(0)
    plate = quad_plate(
        0, "continental", columns=columns, rows=rows, n=n,
        elevation=rng.uniform(100.0, 200.0, size=len(rows) * len(columns)),
    )
    own_points = plate.all_points_and_elevation()[0]
    thetas = geometry.xyz_to_latlon(own_points[: len(columns)])[1]

    # Marker sits 55% of the way out to MAX_FAULT_REACH_KM (reach_scale == 1.0 in "boundary"
    # mode) -- the taper this gives, combined with this fault's SLIP_RATE_MAX_M_PER_MYR over
    # 10 Myr, lands the along-strike shift just inside one phi-row's spacing (0.01 rad) below,
    # which is what makes the "one row over" assertions below hold. Expressed as a fraction of
    # the reach constant (not a hardcoded km distance) so this keeps working if that constant
    # is retuned -- verified to hold for taper in ~(0.32, 0.53), i.e. this fraction anywhere in
    # ~(0.47, 0.68).
    marker_theta = -0.55 * faults.MAX_FAULT_REACH_KM / PLANET_RADIUS_KM
    marker_col = int(np.argmin(np.abs(thetas - marker_theta)))
    marker_idx = 2 * len(thetas) + marker_col  # row phi=0.0
    neighbour_idx = 0 * len(thetas) + marker_col  # row phi=-0.02, same theta column
    opposite_idx = 2 * len(thetas) + int(np.argmin(np.abs(thetas - (-marker_theta))))  # other side of the trace

    # Trace runs along phi at theta=0, so its along-strike tangent points toward +/-phi.
    trace_theta = 0.0
    tiny = 1e-5
    base = geometry.local_xyz(np.array([0.0]), np.array([trace_theta]))[0]
    shifted = geometry.local_xyz(np.array([0.0]), np.array([trace_theta + tiny]))[0]
    dip_dir_local = geometry.normalize(shifted - base)  # points toward +theta

    f = _fault(
        kind=_KIND_STRIKE_SLIP,
        local_phi=np.linspace(-0.03, 0.03, 7),
        local_theta=np.full(7, trace_theta),
        dip_dir_local=dip_dir_local,
        strike_sense=1,
        slip_rate_m_per_myr=faults.SLIP_RATE_MAX_M_PER_MYR,
        lifespan_myr=1e9,
        plate_id=0,
    )
    world = World(seed=0, plates=[])
    world.fault_deformation_mode = "boundary"  # reach_scale == 1.0, simplest to reason about
    world.faults = [f]

    trace = faults.fault_world_points(f, plate)
    mid = trace[len(trace) // 2]
    dip_dir_world = geometry.to_world(plate.frame, f.dip_dir_local)
    side = np.sign((own_points - mid) @ dip_dir_world)
    assert side[marker_idx] == side[neighbour_idx] != side[opposite_idx]

    elevation = plate.collect("elevation").copy()
    marker_value = 123456.0
    elevation[marker_idx] = marker_value
    marker = elevation == marker_value
    plate.set_fields_on_plate(elevation=elevation, volcano_marker=marker, volcano_sources=marker.astype(np.uint8))

    faults._apply_plate_fault_shear(world, plate, years_myr=10.0)
    np.testing.assert_array_equal(plate.collect("volcano_sources"), plate.collect("volcano_marker"))
    assert plate.collect("volcano_sources")[neighbour_idx] == 1

    new_elevation = plate.collect("elevation")
    assert new_elevation[marker_idx] != marker_value  # overwritten by whatever was upstream
    assert new_elevation[neighbour_idx] == marker_value  # slipped one row over, same side
    assert new_elevation[opposite_idx] != marker_value  # never jumped across the trace


def test_strike_slip_fault_shear_conserves_extensive_fields_and_closes_ledgers():
    from app import continental_ledger, cratons
    from app.hydroclimate import mobile_cover
    from app.surface_fields import CRATON_UNFORMED_YEARS

    n = int(round((np.pi / 2) / 0.001))
    rows, columns = np.arange(-20, 21, 10), np.arange(-50, 51)
    count = len(rows) * len(columns)
    rng = np.random.default_rng(7)
    hc = rng.uniform(32_000.0, 48_000.0, size=count)
    hm = rng.uniform(90_000.0, 130_000.0, size=count)
    material = rng.uniform(18_000.0, 30_000.0, size=count)
    craton = rng.uniform(0.0, 15_000.0, size=count)
    cover = rng.uniform(10.0, 80.0, size=count)
    plate = quad_plate(
        0,
        "continental",
        columns=columns,
        rows=rows,
        n=n,
        crustal_thickness_m=hc,
        mantle_lithosphere_thickness_m=hm,
        continental_material_m=material,
        craton_crust_m=craton,
        craton_formed_years=np.where(craton > 0.0, -2.5e9, CRATON_UNFORMED_YEARS),
        mobile_cover_m=cover,
        mobile_cover_continental_m=0.5 * cover,
        soil_depth=rng.uniform(0.5, 3.0, size=count),
        lake_depth=rng.uniform(0.0, 20.0, size=count),
    )
    lithosphere.sync_plate_elevation(plate)

    tiny = 1e-5
    base = geometry.local_xyz(np.array([0.0]), np.array([0.0]))[0]
    shifted = geometry.local_xyz(np.array([0.0]), np.array([tiny]))[0]
    dip_dir_local = geometry.normalize(shifted - base)
    f = _fault(
        kind=_KIND_STRIKE_SLIP,
        local_phi=np.linspace(-0.03, 0.03, 7),
        local_theta=np.zeros(7),
        dip_dir_local=dip_dir_local,
        strike_sense=1,
        slip_rate_m_per_myr=faults.SLIP_RATE_MAX_M_PER_MYR,
        lifespan_myr=1e9,
        plate_id=0,
    )
    world = World(seed=0, plates=[plate])
    world.fault_deformation_mode = "boundary"
    world.faults = [f]
    continental_ledger.ensure_initialized(world)
    cratons.ensure_initialized(world)
    mobile_cover.ensure_ledger(world)

    areas = plate.node_areas_m2()
    tracked = (
        "crustal_thickness_m",
        "mantle_lithosphere_thickness_m",
        "continental_material_m",
        "craton_crust_m",
        "mobile_cover_m",
        "mobile_cover_continental_m",
        "soil_depth",
        "lake_depth",
    )
    volumes_before = {name: float(plate.collect(name) @ areas) for name in tracked}

    faults._apply_plate_fault_shear(world, plate, years_myr=10.0)

    continental_ledger.assert_closed(world)
    assert cratons.balance_error_m3(world) == pytest.approx(0.0, abs=1e-9 * volumes_before["craton_crust_m"])
    assert mobile_cover.balance_error_m3(world) == pytest.approx(0.0, abs=1e-9 * volumes_before["mobile_cover_m"])
    for name, before_m3 in volumes_before.items():
        after_m3 = float(plate.collect(name) @ areas)
        assert after_m3 == pytest.approx(before_m3, rel=1e-12), f"{name} volume drifted"


def test_strike_slip_shear_does_not_mutate_untouched_interior_nodes():
    """Recommendation 1: _rescale_bounded_extensive must not mutate nodes outside shifted
    (no action-at-a-distance via all_nodes)."""
    n = 10
    areas = np.ones(n)
    orig = np.array([10.0] * n)
    arr = np.array([10.0] * n)
    shifted = np.zeros(n, dtype=bool)
    shifted[:2] = True  # only first 2 nodes are shifted

    # Headroom on shifted is strictly 0.0 (upper == arr on shifted)
    arr[:2] = 0.0
    upper = np.array([0.0, 0.0] + [20.0] * 8)
    lower = np.zeros(n)

    # Calling _rescale_bounded_extensive with all_nodes present leaks residual into nodes 2..9
    faults._rescale_bounded_extensive(arr, orig, areas, shifted, lower, upper)

    # Nodes outside shifted (2..9) must NOT be mutated!
    assert np.all(arr[2:] == 10.0), f"Nodes outside shifted were mutated: {arr[2:]}"


def test_strike_slip_shear_adjusts_elevation_for_rescaled_crust_and_mantle():
    """Recommendation 2: When Hc and Hm are rescaled to conserve volume, elevation on the
    sheared nodes must be adjusted by the corresponding isostatic difference."""
    n = int(round((np.pi / 2) / 0.001))
    rows, columns = np.arange(-20, 21, 10), np.arange(-50, 51)
    count = len(rows) * len(columns)
    rng = np.random.default_rng(123)
    hc = rng.uniform(30_000.0, 45_000.0, size=count)
    hm = rng.uniform(90_000.0, 120_000.0, size=count)
    plate = quad_plate(
        0,
        "continental",
        columns=columns,
        rows=rows,
        n=n,
        crustal_thickness_m=hc,
        mantle_lithosphere_thickness_m=hm,
    )
    lithosphere.sync_plate_elevation(plate)

    tiny = 1e-5
    base = geometry.local_xyz(np.array([0.0]), np.array([0.0]))[0]
    shifted = geometry.local_xyz(np.array([0.0]), np.array([tiny]))[0]
    dip_dir_local = geometry.normalize(shifted - base)
    f = _fault(
        kind=_KIND_STRIKE_SLIP,
        local_phi=np.linspace(-0.03, 0.03, 7),
        local_theta=np.zeros(7),
        dip_dir_local=dip_dir_local,
        strike_sense=1,
        slip_rate_m_per_myr=faults.SLIP_RATE_MAX_M_PER_MYR,
        lifespan_myr=1e9,
        plate_id=0,
    )
    world = World(seed=0, plates=[plate])
    world.fault_deformation_mode = "boundary"
    world.faults = [f]
    elev_before = plate.collect("elevation").copy()

    # Pre-calculate what the nearest-neighbor copied (unscaled) hc, hm, and elevation would be
    own_points, tree = faults._own_points_and_tree(plate, {})
    trace = faults.fault_world_points(f, plate)
    reach_rad = faults.MAX_FAULT_REACH_KM / faults.PLANET_RADIUS_KM
    neighbours = tree.query_ball_point(trace, reach_rad)
    affected = np.array(sorted({i for sub in neighbours for i in sub}))
    pts = own_points[affected]
    dists = np.linalg.norm(pts[:, None, :] - trace[None, :, :], axis=-1)
    nearest = np.argmin(dists, axis=1)
    taper = np.clip(1.0 - dists[np.arange(len(pts)), nearest] / reach_rad, 0.0, 1.0)
    lo = np.clip(nearest - 1, 0, len(trace) - 1)
    hi = np.clip(nearest + 1, 0, len(trace) - 1)
    tangent = trace[hi] - trace[lo]
    tangent = tangent - np.sum(tangent * pts, axis=-1, keepdims=True) * pts
    tangent = tangent / np.linalg.norm(tangent, axis=-1, keepdims=True)
    dip_dir_world = geometry.to_world(plate.frame, f.dip_dir_local)
    side_sign = np.sign((pts - trace[len(trace) // 2]) @ dip_dir_world)
    side_sign[side_sign == 0.0] = 1.0
    shift_rad = taper * side_sign * (f.slip_rate_m_per_myr * 10.0 / 1000.0 / faults.PLANET_RADIUS_KM)
    upstream = geometry.normalize(pts - shift_rad[:, None] * tangent)
    _, source_idx = tree.query(upstream)
    actually_moved = source_idx != affected

    faults._apply_plate_fault_shear(world, plate, years_myr=10.0)

    # For nodes whose Hc or Hm changed during extensive rescaling, elevation must include the isostatic adjustment
    target_nodes = affected[actually_moved]
    new_hc = plate.collect("crustal_thickness_m")[target_nodes]
    new_hm = plate.collect("mantle_lithosphere_thickness_m")[target_nodes]
    unscaled_hc = hc[source_idx[actually_moved]]
    unscaled_hm = hm[source_idx[actually_moved]]
    unscaled_elev = elev_before[source_idx[actually_moved]]
    rho = lithosphere.node_crust_density(plate.collect("crust_type_code")[target_nodes], plate.crust_type)

    isostatic_delta = lithosphere.isostatic_elevation(new_hc, new_hm, rho) - lithosphere.isostatic_elevation(unscaled_hc, unscaled_hm, rho)
    rescaled_nodes = np.abs(isostatic_delta) > 1e-3
    assert np.any(rescaled_nodes), "rescaling should move columns"
    expected_elevation = unscaled_elev[rescaled_nodes] + isostatic_delta[rescaled_nodes]
    actual_elevation = plate.collect("elevation")[target_nodes[rescaled_nodes]]
    assert np.allclose(actual_elevation, expected_elevation, atol=1e-3)


def test_strike_slip_shear_does_not_rescale_zero_displacement_nodes():
    """Recommendation 3: Nodes in the outer reach where displacement is less than node
    spacing (source_idx == idx_dest) must not be rescaled by owed / placed."""
    n = int(round((np.pi / 2) / 0.001))
    rows, columns = np.arange(-20, 21, 10), np.arange(-50, 51)
    count = len(rows) * len(columns)
    rng = np.random.default_rng(99)
    hc = rng.uniform(30_000.0, 45_000.0, size=count)
    plate = quad_plate(0, "continental", columns=columns, rows=rows, n=n, crustal_thickness_m=hc)

    tiny = 1e-5
    base = geometry.local_xyz(np.array([0.0]), np.array([0.0]))[0]
    shifted = geometry.local_xyz(np.array([0.0]), np.array([tiny]))[0]
    dip_dir_local = geometry.normalize(shifted - base)
    f = _fault(
        kind=_KIND_STRIKE_SLIP,
        local_phi=np.linspace(-0.03, 0.03, 7),
        local_theta=np.zeros(7),
        dip_dir_local=dip_dir_local,
        strike_sense=1,
        slip_rate_m_per_myr=faults.SLIP_RATE_MAX_M_PER_MYR,
        lifespan_myr=1e9,
        plate_id=0,
    )
    world = World(seed=0, plates=[plate])
    world.fault_deformation_mode = "boundary"
    world.faults = [f]

    own_points, tree = faults._own_points_and_tree(plate, {})
    trace = faults.fault_world_points(f, plate)
    reach_rad = faults.MAX_FAULT_REACH_KM / faults.PLANET_RADIUS_KM
    neighbours = tree.query_ball_point(trace, reach_rad)
    affected = np.array(sorted({i for sub in neighbours for i in sub}))
    pts = own_points[affected]
    dists = np.linalg.norm(pts[:, None, :] - trace[None, :, :], axis=-1)
    nearest = np.argmin(dists, axis=1)
    taper = np.clip(1.0 - dists[np.arange(len(pts)), nearest] / reach_rad, 0.0, 1.0)
    lo = np.clip(nearest - 1, 0, len(trace) - 1)
    hi = np.clip(nearest + 1, 0, len(trace) - 1)
    tangent = trace[hi] - trace[lo]
    tangent = tangent - np.sum(tangent * pts, axis=-1, keepdims=True) * pts
    tangent = tangent / np.linalg.norm(tangent, axis=-1, keepdims=True)
    dip_dir_world = geometry.to_world(plate.frame, f.dip_dir_local)
    side_sign = np.sign((pts - trace[len(trace) // 2]) @ dip_dir_world)
    side_sign[side_sign == 0.0] = 1.0
    shift_rad = taper * side_sign * (f.slip_rate_m_per_myr * 10.0 / 1000.0 / faults.PLANET_RADIUS_KM)
    upstream = geometry.normalize(pts - shift_rad[:, None] * tangent)
    _, source_idx = tree.query(upstream)

    # Nodes that are in affected (within reach) with shift_rad > 0, but source_idx == affected
    fringe = (source_idx == affected) & (np.abs(shift_rad) > 1e-12)
    fringe_nodes = affected[fringe]
    assert len(fringe_nodes) > 0, "should have nodes in the fringe where displacement didn't cross a cell"
    hc_before = hc[fringe_nodes].copy()

    faults._apply_plate_fault_shear(world, plate, years_myr=10.0)

    # These nodes did not displace; their extensive fields must remain strictly unchanged
    assert np.array_equal(plate.collect("crustal_thickness_m")[fringe_nodes], hc_before)




# ------------------------------------------------------------ fault-localised deformation mode


def test_fault_influence_tapers_from_one_to_floor_and_is_all_ones_without_faults():
    world = World(seed=0, plates=[])
    plate = _StubPlate()
    # Nodes marching away from x=(1,0,0) along +y.
    ang = np.linspace(0.0, 0.4, 60)
    own = np.stack([np.cos(ang), np.sin(ang), np.zeros_like(ang)], axis=1)

    assert np.all(faults.fault_influence(world, plate, own) == 1.0)  # no active faults -> no-op

    f = _fault(plate_id=0)
    f.world_polyline = np.array([[1.0, 0.0, 0.0], [1.0, 0.002, 0.0]])
    world.faults = [f]
    infl = faults.fault_influence(world, plate, own)
    assert infl[0] == pytest.approx(1.0, abs=1e-6)  # right on the trace
    assert infl[-1] == pytest.approx(faults.FAULT_DEFORM_FLOOR)  # far away -> floor, never 0
    assert np.all(np.diff(infl) <= 1e-9)  # monotonically decreasing with distance


def test_fault_mode_is_the_default_and_differs_from_boundary_mode():
    a = generate_world(seed=4, num_plates=6, **_COARSE)
    assert a.fault_deformation_mode == "fault"
    # One generation, two arms: the mode is a post-generation flag, so a deepcopy of the
    # same opening state is the identical comparison for half the generation cost.
    b = copy.deepcopy(a)
    b.fault_deformation_mode = "boundary"

    def elev(w):
        return np.concatenate([p.collect("elevation") for p in w.plates])

    # First step: same node count (topology hasn't diverged yet), fault-localised gating of
    # the boundary thickening already perturbs the field.
    step_world(a, 1_000_000)
    step_world(b, 1_000_000)
    ea, eb = elev(a), elev(b)
    assert ea.shape == eb.shape
    assert not np.array_equal(ea, eb)

    # Over more steps the perturbation compounds (and can even flip a merge/split), so compare
    # a shape-agnostic summary rather than the raw arrays.
    for _ in range(3):
        step_world(a, 1_000_000)
        step_world(b, 1_000_000)
    # A coarse whole-world summary, not the only evidence of a behavioural difference: the
    # per-node arrays already diverge from step 1, asserted above.
    assert abs(float(elev(a).mean()) - float(elev(b).mean())) > 0.02


def test_boundary_mode_deform_is_deterministic():
    a = generate_world(seed=4, num_plates=6, **_COARSE)
    a.fault_deformation_mode = "boundary"
    b = generate_world(seed=4, num_plates=6, **_COARSE)
    b.fault_deformation_mode = "boundary"
    for _ in range(3):
        step_world(a, 1_000_000)
        step_world(b, 1_000_000)
    ea = np.concatenate([p.collect("elevation") for p in a.plates])
    eb = np.concatenate([p.collect("elevation") for p in b.plates])
    assert np.array_equal(ea, eb)


def test_fault_mode_still_steps_cleanly_and_localises_relief():
    world = generate_world(seed=4, num_plates=6, **_COARSE)
    world.fault_deformation_mode = "fault"
    for _ in range(6):
        step_world(world, 1_000_000)
    assert world.plates  # didn't blow up
    assert any(f.active for f in world.faults)


def test_faults_spawn_boundary_hugging():
    """Most fault activity sits within a few hundred km of a plate boundary -- the
    SPAWN_PLACE_* kernel (not the broader stress weight) drives seed placement."""
    world = _run(seed=4, steps=12)
    assert len(world.faults) > 10
    dist = np.array([f.birth_distance_from_boundary_km for f in world.faults])
    assert np.median(dist) < 400.0  # boundary-hugging, not scattered through the interior
    assert np.any(dist > 500.0)  # but a genuine stable-interior tail survives


# --------------------------------------------------------------------------- boundary faults


def test_boundary_faults_line_the_plate_boundaries():
    """generate_boundary_faults lays a fault family along essentially every plate boundary --
    the whole point of the feature (the Poisson intraplate spawner can't)."""
    world = generate_world(seed=4, num_plates=6, **_COARSE)
    step_world(world, 1_000_000)
    bf = world.boundary_faults
    assert len(bf) > 50
    assert all(f.boundary for f in bf)
    assert all(np.isinf(f.lifespan_myr) for f in bf)  # never aged / retired

    # Every plate with a neighbour carries boundary faults, and the summed trace length is a
    # large multiple of a single traverse of the boundary (master + strands, both flanks).
    from scipy.spatial import cKDTree

    outline = np.concatenate([p.get_bounding_polygon() for p in world.plates], axis=0)
    traces = np.concatenate([f.world_polyline for f in bf], axis=0)
    d, _ = cKDTree(traces).query(outline)
    within_100km = float(np.mean(d * 6371.0 < 100.0))
    assert within_100km > 0.75  # most of the boundary is close to a boundary-fault trace


def test_boundary_faults_are_regenerated_not_accumulated():
    """They track the moving boundary, so each step throws the previous set away -- the count
    stays bounded rather than growing without limit."""
    world = generate_world(seed=7, num_plates=6, **_COARSE)
    counts = []
    for _ in range(6):
        step_world(world, 1_000_000)
        counts.append(len(world.boundary_faults))
    assert min(counts) > 20
    assert max(counts) < 4 * (sum(counts) / len(counts))  # no monotonic blow-up


def test_boundary_fault_regime_matches_the_boundary_motion():
    """A converging stretch gets reverse faults, a diverging stretch normal faults."""
    world = generate_world(seed=4, num_plates=6, **_COARSE)
    for _ in range(3):
        step_world(world, 1_000_000)
    kinds = {f.kind for f in world.boundary_faults}
    # A 6-plate world in its first few Myr always has both a converging and a diverging edge.
    assert _KIND_REVERSE in kinds and _KIND_NORMAL in kinds


def test_boundary_faults_survive_a_save_load_roundtrip(tmp_path):
    world = generate_world(seed=4, num_plates=6, **_COARSE)
    step_world(world, 1_000_000)
    save = tmp_path / "w.mbworld"
    save.write_bytes(persistence.save_world_bytes(world))
    loaded = persistence.load_world_bytes(save.read_bytes())
    assert len(loaded.boundary_faults) == len(world.boundary_faults)
    step_world(loaded, 1_000_000)  # and still steps


# --------------------------------------------------------------------------- topology reconciliation


def test_reconcile_faults_drops_faults_whose_plate_is_gone():
    world = generate_world(seed=4, num_plates=6, **_COARSE)
    step_world(world, 1_000_000)
    ghost = _fault(fault_id=42, plate_id=99_999)  # a plate id that does not exist
    ghost.world_polyline = None
    world.faults = [ghost]
    reconcile_faults(world)
    assert world.faults == []


def test_reconcile_faults_rehomes_a_fault_onto_the_plate_now_under_its_trace():
    world = generate_world(seed=4, num_plates=6, **_COARSE)
    step_world(world, 1_000_000)
    donor = max(world.plates, key=lambda p: p.node_count())
    other = min((p for p in world.plates if p.plate_id != donor.plate_id), key=lambda p: p.node_count())

    other_pts = other.all_points_and_elevation()[0]
    trace_world = np.asarray(other_pts[: min(6, len(other_pts))], dtype=float)
    trace_world = trace_world / np.linalg.norm(trace_world, axis=-1, keepdims=True)
    local = trace_world @ donor.frame
    phi = np.arcsin(np.clip(local[:, 2], -1, 1))
    theta = np.arctan2(local[:, 1], local[:, 0])
    f = _fault(fault_id=7, plate_id=donor.plate_id, local_phi=phi, local_theta=theta)
    f.world_polyline = trace_world
    world.faults = [f]

    reconcile_faults(world)

    assert len(world.faults) == 1
    assert world.faults[0].plate_id == other.plate_id  # re-homed
    assert world.faults[0].age_myr == f.age_myr  # history preserved


def test_faults_never_dangle_on_a_vanished_plate_over_a_run():
    world = _run(seed=9, steps=10)
    live = {p.plate_id for p in world.plates}
    assert all(f.plate_id in live for f in world.faults)


# --------------------------------------------------------------------------- fault systems


def test_fault_systems_spawn_with_long_master_traces_and_strand_families():
    world = _run(seed=3, steps=12)
    assert world.fault_systems, "expected some fault systems"

    # Master lineaments are an order of magnitude longer than a lone fault's ~200 km cap.
    assert max(s.master_length_km() for s in world.fault_systems) > 600.0
    for s in world.fault_systems:
        assert s.kind in {_KIND_NORMAL, _KIND_REVERSE, _KIND_STRIKE_SLIP}
        assert len(s.master_local_phi) >= 6

    # Strands carry a valid system_id, and can run past the lone-fault LENGTH_MAX_KM (200)
    # -- the widened distribution.
    live_system_ids = {s.system_id for s in world.fault_systems}
    strand_system_ids = {f.system_id for f in world.faults if f.system_id is not None}
    assert strand_system_ids
    assert strand_system_ids & live_system_ids  # strands point at systems that still exist
    assert max(f.length_km() for f in world.faults if f.system_id is not None) > faults.LENGTH_MAX_KM

    # Lone faults (no system) still obey the original tight length cap -- modulo the
    # sine-shaped BEND_MAX_FRACTION wander applied on top of the nominal length, which at max
    # length + max bend fraction adds ~6.9 km of real arc length (measured directly from
    # _build_fault's own geometry); the nominal `length_km` fed into that construction is
    # still hard-clipped to LENGTH_MAX_KM.
    lone = [f.length_km() for f in world.faults if f.system_id is None]
    if lone:
        assert max(lone) <= faults.LENGTH_MAX_KM + 8.0


def test_fault_systems_age_and_go_inactive():
    world = _run(seed=8, steps=15)
    assert any(not s.active for s in world.fault_systems), "some systems should have timed out"
    for s in world.fault_systems:
        if not s.active:
            assert s.age_myr >= s.lifespan_myr
    assert "fault system" in " ".join(m for _, m in world.events)


def test_cull_inactive_systems_caps_scars_per_plate_keeping_youngest():
    world = World(seed=0, plates=[])
    n = faults.MAX_INACTIVE_SYSTEMS_PER_PLATE + 4
    for i in range(n):
        world.fault_systems.append(
            FaultSystem(
                system_id=i, plate_id=0, kind=_KIND_REVERSE,
                master_local_phi=np.zeros(3), master_local_theta=np.zeros(3),
                length_km=2000.0, birth_years=0.0, lifespan_myr=1.0,
                age_myr=float(i), active=False,
            )
        )
    world.fault_systems.append(
        FaultSystem(
            system_id=999, plate_id=0, kind=_KIND_REVERSE,
            master_local_phi=np.zeros(3), master_local_theta=np.zeros(3),
            length_km=2000.0, birth_years=0.0, lifespan_myr=1.0, age_myr=500.0, active=True,
        )
    )
    _cull_inactive_systems(world)
    assert sum(not s.active for s in world.fault_systems) == faults.MAX_INACTIVE_SYSTEMS_PER_PLATE
    assert any(s.system_id == 999 for s in world.fault_systems)


def test_fault_systems_round_trip_through_a_save(tmp_path, _seed7):
    world = _seed7(10)
    assert world.fault_systems
    save = tmp_path / "sys7.mbworld"
    save.write_bytes(persistence.save_world_bytes(world))
    loaded = persistence.load_world_bytes(save.read_bytes())
    assert len(loaded.fault_systems) == len(world.fault_systems)
    assert loaded.next_fault_system_id == world.next_fault_system_id
    step_world(loaded, 1_000_000)  # keeps stepping cleanly


def test_old_save_without_fault_systems_field_still_loads(tmp_path):
    world = generate_world(seed=7, num_plates=6, **_COARSE)
    del world.fault_systems
    save = tmp_path / "old_sys.mbworld"
    save.write_bytes(persistence.save_world_bytes(world))
    loaded = persistence.load_world_bytes(save.read_bytes())
    assert loaded.fault_systems == []


# --------------------------------------------------------------------------- persistence


def test_old_save_without_faults_field_still_loads(tmp_path):
    world = generate_world(seed=7, num_plates=6, **_COARSE)
    del world.faults  # simulate a pickle written before the field existed
    save = tmp_path / "old.mbworld"
    save.write_bytes(persistence.save_world_bytes(world))
    loaded = persistence.load_world_bytes(save.read_bytes())
    assert loaded.faults == []


def test_faults_round_trip_through_a_save(tmp_path, _seed7):
    world = _seed7(8)
    assert world.faults
    save = tmp_path / "seed7.mbworld"
    save.write_bytes(persistence.save_world_bytes(world))
    loaded = persistence.load_world_bytes(save.read_bytes())
    assert len(loaded.faults) == len(world.faults)
    assert loaded.next_fault_id == world.next_fault_id
    step_world(loaded, 1_000_000)
    assert len({f.fault_id for f in loaded.faults}) == len(loaded.faults)  # no id collisions


def test_old_save_without_earthquakes_field_still_loads(tmp_path):
    world = generate_world(seed=7, num_plates=6, **_COARSE)
    del world.earthquakes  # simulate a pickle written before the field existed
    save = tmp_path / "old_quakes.mbworld"
    save.write_bytes(persistence.save_world_bytes(world))
    loaded = persistence.load_world_bytes(save.read_bytes())
    assert loaded.earthquakes == []


def test_earthquakes_round_trip_and_next_id_preserved(tmp_path, _seed7):
    world = _seed7(8)
    assert world.earthquakes, "fast faults slip fast enough to rupture"
    assert all(faults.QUAKE_MW_MIN <= q.magnitude <= faults.QUAKE_MW_MAX for q in world.earthquakes)
    save = tmp_path / "quakes7.mbworld"
    save.write_bytes(persistence.save_world_bytes(world))
    loaded = persistence.load_world_bytes(save.read_bytes())
    assert len(loaded.earthquakes) == len(world.earthquakes)
    assert loaded.next_earthquake_id == world.next_earthquake_id
    step_world(loaded, 1_000_000)


# --------------------------------------------------------------------------- earthquakes


def test_earthquakes_prune_past_the_retention_window(monkeypatch):
    monkeypatch.setattr(faults, "EARTHQUAKE_RETAIN_MYR", 3.0)
    world = _run(seed=5, steps=12, dt=1_000_000)
    # The prune keys off elapsed_years as of the *start* of a step, so a surviving quake can
    # be up to one step older than the raw window.
    for q in world.earthquakes:
        assert (world.elapsed_years - q.birth_years) <= 3.0 * 1_000_000.0 + 1_000_000.0 + 1.0
    assert world.earthquakes, "12 fast-fault steps should leave some un-pruned quakes"


def test_generate_earthquakes_one_per_active_fast_fault():
    world = World(seed=0, plates=[type("Pl", (), {"plate_id": 0, "frame": np.eye(3)})()])
    world.elapsed_years = 5_000_000
    fast = _fault(fault_id=1, slip_rate_m_per_myr=8000.0)
    fast.world_polyline = np.array([[1.0, 0.0, 0.0], [1.0, 0.001, 0.0]])
    slow = _fault(fault_id=2, slip_rate_m_per_myr=1.0)  # < MIN_STEP_SLIP_FOR_QUAKE_M / dt
    slow.world_polyline = np.array([[0.0, 1.0, 0.0], [0.0, 1.0, 0.001]])
    world.faults = [fast, slow]
    faults._generate_earthquakes(world, years_myr=1.0)
    assert [q.fault_id for q in world.earthquakes] == [1]  # only the fast fault ruptured


# --------------------------------------------------------------------------- ice unloading


def test_unloading_coulomb_stress_promotes_thrusts_most_and_inhibits_normal_faults():
    unload = np.array([-1.0e6])
    reverse = faults.unloading_coulomb_stress_pa(_KIND_REVERSE, 30.0, unload)[0]
    strike = faults.unloading_coulomb_stress_pa(_KIND_STRIKE_SLIP, 90.0, unload)[0]
    normal = faults.unloading_coulomb_stress_pa(_KIND_NORMAL, 60.0, unload)[0]
    assert reverse > strike > 0.0 > normal
    # Hand-resolved with mu' = 0.4 and a horizontal response of 1/3 of the vertical.
    s, c, k, mu = 0.5, np.sqrt(3.0) / 2.0, 1.0 / 3.0, 0.4
    assert np.isclose(reverse, 1.0e6 * ((1 - k) * s * c + mu * (c * c + k * s * s)))
    assert np.isclose(strike, 1.0e6 * mu * k)
    # Linear in the load change, so growing ice reverses every sign.
    assert np.isclose(faults.unloading_coulomb_stress_pa(_KIND_REVERSE, 30.0, -unload)[0], -reverse)


def _unloading_world(fault: Fault, load_change_pa: np.ndarray | float):
    """A bare World holding `fault` on an identity-frame plate, with a node under every trace
    node carrying `load_change_pa` (Pa, negative = unloading)."""
    world = World(seed=0, plates=[type("Pl", (), {"plate_id": 0, "frame": np.eye(3)})()])
    world.elapsed_years = 7_000_000
    world.faults = [fault]
    points = geometry.normalize(faults.fault_world_points(fault, world.plates[0]))
    return world, points, np.broadcast_to(np.asarray(load_change_pa, dtype=float), (len(points),)).copy()


def test_unloading_triggers_a_tagged_rupture_on_an_inactive_scar():
    scar = _fault(fault_id=4, kind=_KIND_REVERSE, dip_deg=30.0, active=False, n_nodes=5)
    load = np.array([0.0, -1.0e6, -3.0e6, -1.0e6, 0.0])  # unloading under the middle three nodes
    world, points, load = _unloading_world(scar, load)
    offset_before = scar.cumulative_offset_m

    quakes = faults.trigger_unloading_earthquakes(world, points, load, 1_000_000)

    assert len(quakes) == 1 and world.earthquakes == quakes
    q = quakes[0]
    assert q.trigger == faults.TRIGGER_ICE_UNLOADING and q.fault_id == 4 and q.kind == _KIND_REVERSE
    assert np.allclose(q.epicenter_world, points[2])  # the most-unloaded trace node
    dcfs = faults.unloading_coulomb_stress_pa(_KIND_REVERSE, 30.0, load)
    rupture_m = scar.length_km() * 1000.0 * 3 / 5
    expected_slip = np.mean(dcfs[1:4]) * min(faults.SEISMOGENIC_WIDTH_M, rupture_m) / faults.CRUST_SHEAR_MODULUS_PA
    assert np.isclose(q.slip_m, expected_slip)
    assert np.isclose(scar.cumulative_offset_m - offset_before, expected_slip)
    assert faults.QUAKE_MW_MIN <= q.magnitude <= faults.QUAKE_MW_MAX
    # Stamped with the step's start, like _generate_earthquakes (it runs before the clock advances).
    assert q.birth_years == world.elapsed_years - 1_000_000
    assert q.earthquake_id == 0 and world.next_earthquake_id == 1


def test_boundary_fault_unloading_rupture_keeps_no_offset():
    # A boundary fault is rebuilt next step, so its offset would be thrown away anyway.
    fault = _fault(boundary=True)
    world, points, load = _unloading_world(fault, -2.0e6)
    assert len(faults.trigger_unloading_earthquakes(world, points, load, 1_000_000)) == 1
    assert fault.cumulative_offset_m == 0.0


def test_bigger_unloading_triggers_a_bigger_rupture():
    mags = []
    for unload in (-0.5e6, -5.0e6):
        world, points, load = _unloading_world(_fault(n_nodes=8, local_phi=np.linspace(-0.4, 0.4, 8)), unload)
        mags.append(faults.trigger_unloading_earthquakes(world, points, load, 1_000_000)[0].magnitude)
    assert mags[1] > mags[0]


def test_growing_ice_and_small_unloading_trigger_nothing():
    for kind, dip in ((_KIND_REVERSE, 30.0), (_KIND_NORMAL, 60.0), (_KIND_STRIKE_SLIP, 90.0)):
        world, points, load = _unloading_world(_fault(kind=kind, dip_deg=dip), +5.0e6)  # ice growing
        assert faults.trigger_unloading_earthquakes(world, points, load, 1_000_000) == []
    # Unloading normal faults is stabilising.
    world, points, load = _unloading_world(_fault(kind=_KIND_NORMAL, dip_deg=60.0), -5.0e6)
    assert faults.trigger_unloading_earthquakes(world, points, load, 1_000_000) == []
    # Just under the threshold on a thrust.
    per_pa = faults.unloading_coulomb_stress_pa(_KIND_REVERSE, 30.0, np.array([-1.0]))[0]
    world, points, load = _unloading_world(_fault(), -0.99 * faults.UNLOADING_TRIGGER_STRESS_PA / per_pa)
    assert faults.trigger_unloading_earthquakes(world, points, load, 1_000_000) == []
    assert world.earthquakes == []


def test_unloading_far_from_the_trace_triggers_nothing():
    world, points, load = _unloading_world(_fault(), -5.0e6)
    far = geometry.normalize(points * np.array([-1.0, 1.0, 1.0]))  # the antipodal side
    assert faults.trigger_unloading_earthquakes(world, far, load, 1_000_000) == []


def test_unloading_quakes_capped_per_step_largest_first(monkeypatch):
    monkeypatch.setattr(faults, "UNLOADING_MAX_QUAKES_PER_STEP", 2)
    lengths = (0.01, 0.1, 0.03)
    fs = [_fault(fault_id=i, local_phi=np.linspace(-h, h, 5)) for i, h in enumerate(lengths)]
    world, _, _ = _unloading_world(fs[0], 0.0)
    world.faults = fs
    points = np.concatenate([geometry.normalize(faults.fault_world_points(f, world.plates[0])) for f in fs])
    quakes = faults.trigger_unloading_earthquakes(world, points, np.full(len(points), -2.0e6), 1_000_000)
    assert [q.fault_id for q in quakes] == [1, 2]  # the two longest traces, biggest first


def test_old_earthquake_without_trigger_reads_as_tectonic():
    q = faults.Earthquake(0, 0, 0, _KIND_REVERSE, np.array([1.0, 0.0, 0.0]), 6.0, 10.0, 0.0)
    del q.__dict__["trigger"]  # as unpickled from a save written before the field existed
    assert q.trigger == faults.TRIGGER_TECTONIC


@pytest.mark.usefixtures("climate_on")
def test_step_world_hands_this_steps_unloading_to_the_faults(monkeypatch):
    calls = []
    monkeypatch.setattr(faults, "trigger_unloading_earthquakes", lambda w, points, change, years: calls.append((points, change, years)) or [])
    world = generate_world(seed=3, num_plates=6, **_COARSE)
    step_world(world, 1_000_000)
    assert len(calls) == 1
    points, change, years = calls[0]
    assert points is world.erosion_cache.points and change is world.erosion_cache.ice_load_change_pa
    assert years == 1_000_000


def _two_cell_shear(hc_m, plateau_m, areas, emplaced_years=50e6):
    """Swap two oceanic columns, as a nearest-upstream shear copy would, then run the
    extensive-field restoration over them (issue #838)."""
    from app.surface_fields import SURFACE_FIELDS

    plate = quad_plate(
        0, "oceanic", columns=range(2), crustal_thickness_m=np.asarray(hc_m, dtype=float),
        plateau_crust_m=np.asarray(plateau_m, dtype=float),
        buoyant_crust_time_m_yr=np.asarray(plateau_m, dtype=float) * emplaced_years,
    )
    originals = {name: plate.collect(name) for name in SURFACE_FIELDS}
    overrides = {name: values[::-1].copy() for name, values in originals.items()}
    areas = np.asarray(areas, dtype=float)
    clipped = faults._conserve_sheared_extensive_fields(
        plate, originals, overrides, np.ones(2, dtype=bool), areas, [np.arange(2)], np.array([1, 0])
    )
    lost = float((originals["plateau_crust_m"] - overrides["plateau_crust_m"]) @ areas)
    assert clipped == pytest.approx(lost, abs=1e-9 * (1.0 + float(originals["plateau_crust_m"] @ areas)))
    return originals, overrides


@pytest.mark.parametrize("hc_m", [(17_000.0, 17_000.0), (30_000.0, 15_000.0)])
def test_shear_keeps_plateau_volume_when_the_zone_has_capacity(hc_m):
    areas = np.array([1.0, 2.0])
    originals, overrides = _two_cell_shear(hc_m, (3_000.0, 0.0), areas)

    assert overrides["plateau_crust_m"] @ areas == pytest.approx(originals["plateau_crust_m"] @ areas, rel=1e-12)
    excess = np.maximum(overrides["crustal_thickness_m"] - lithosphere.REFERENCE_HC_OCEANIC_M, 0.0)
    assert np.all(overrides["plateau_crust_m"] <= excess + 1e-6)


def test_phase_audit_cannot_see_a_loss_shear_already_took():
    """Shear bounds the plateau itself, so the later audit finds nothing to book: the loss
    has to be booked by the writer (issue #838)."""
    areas = np.array([1.0, 2.0])
    originals, overrides = _two_cell_shear((17_000.0, 8_000.0), (6_000.0, 0.0), areas)
    plateau = overrides["plateau_crust_m"]
    # By hand: Hc scales by 33/42 to (44/7, 187/14) km, leaving 33/14 km of excess on a
    # cell of area 2, so 33/7 of the 6 km of plateau survives.
    np.testing.assert_allclose(overrides["crustal_thickness_m"], [44_000.0 / 7.0, 187_000.0 / 14.0])
    assert originals["plateau_crust_m"] @ areas == pytest.approx(6_000.0)
    assert plateau @ areas == pytest.approx(33_000.0 / 7.0, rel=1e-12)

    ledger = terranes.new_ledger()
    booked = terranes.apply_phase_audit(
        plateau.copy(), np.zeros(2), overrides["buoyant_crust_time_m_yr"].copy(),
        overrides["crustal_thickness_m"], areas, np.zeros(2, dtype=bool), ledger, "plume_head", "fault_shear",
    )
    assert booked == 0.0


def test_shear_keeps_the_surviving_plateaus_date():
    """The moment goes with whatever plateau is clipped, so what survives keeps its
    emplacement time (issue #838)."""
    areas = np.array([1.0, 2.0])
    originals, overrides = _two_cell_shear((17_000.0, 8_000.0), (6_000.0, 0.0), areas, emplaced_years=100e6)
    plateau, moment = overrides["plateau_crust_m"], overrides["buoyant_crust_time_m_yr"]

    assert plateau @ areas == pytest.approx(33_000.0 * 2.0 / 14.0, rel=1e-12)  # all the capacity left
    np.testing.assert_allclose(moment[plateau > 0.0] / plateau[plateau > 0.0], 100e6, rtol=1e-12)
    assert np.all(moment[plateau == 0.0] == 0.0)


def test_shear_zones_join_only_faults_that_share_or_sample_nodes():
    shifted = np.zeros(8, dtype=bool)
    shifted[[0, 1, 3, 4, 6, 7]] = True
    source = np.full(8, -1)
    source[[0, 1, 3, 4, 6, 7]] = [1, 2, 4, 5, 3, 2]  # 6 samples 3; 2 and 5 are unmoved
    zones = faults._shear_zones(shifted, source, [np.array([0, 1]), np.array([3, 4]), np.array([6, 7])])

    assert [zone.tolist() for zone in zones] == [[0, 1], [3, 4, 6, 7]]


def _relief_follow(hc_before, hc_after, plateau, kinds=(0, 0), crust_type="oceanic", moment_years=50e6):
    plate = quad_plate(
        0, crust_type, columns=range(len(plateau)), crustal_thickness_m=np.asarray(hc_before, dtype=float),
        plateau_crust_m=np.asarray(plateau, dtype=float),
        buoyant_crust_time_m_yr=np.asarray(plateau, dtype=float) * moment_years,
    )
    areas = np.ones(len(plateau))
    state = faults._BuoyantRelief.of(plate, np.asarray(kinds, dtype=np.int8), areas)
    state.follow(np.arange(len(plateau)), np.asarray(hc_before, dtype=float), np.asarray(hc_after, dtype=float))
    return state


def test_relief_moves_only_the_plateau_a_thinned_column_cannot_hold():
    """A saturated 17/6 km pair loses 1 km of Hc on one side: 1 km of plateau crosses to the
    other and nothing is clipped, where a whole-column share would have left 0.65 km over."""
    state = _relief_follow((17_000.0, 17_000.0), (16_000.0, 18_000.0), (6_000.0, 6_000.0))

    np.testing.assert_allclose(state.plateau, [5_000.0, 7_000.0])
    np.testing.assert_allclose(state.moment / state.plateau, 50e6)
    assert state.clipped_m3 == 0.0


def test_relief_clips_only_what_the_receivers_cannot_take():
    state = _relief_follow((17_000.0, 9_000.0), (14_000.0, 12_000.0), (6_000.0, 0.0))

    np.testing.assert_allclose(state.plateau, [3_000.0, 1_000.0])
    np.testing.assert_allclose(state.moment, state.plateau * 50e6)
    assert state.clipped_m3 == pytest.approx(2_000.0)


def test_relief_does_not_move_plateau_between_raw_crust_codes():
    state = _relief_follow(
        (17_000.0, 17_000.0), (16_000.0, 18_000.0), (6_000.0, 6_000.0), kinds=(0, CRUST_TYPE_OCEANIC)
    )

    np.testing.assert_allclose(state.plateau, [5_000.0, 6_000.0])
    assert state.clipped_m3 == pytest.approx(1_000.0)


@pytest.mark.parametrize(
    ("hc_m", "plateau_m"),
    [
        ((12_000.0, 8_000.0), (1_000.0, 0.0)),  # both restored columns end below 11 km
        ((11_000.0, 11_000.0), (0.0, 0.0)),  # at the reference, with nothing to carry
    ],
)
def test_shear_clips_everything_or_nothing_below_the_oceanic_reference(hc_m, plateau_m):
    _, overrides = _two_cell_shear(hc_m, plateau_m, (1.0, 2.0))

    assert np.all(overrides["plateau_crust_m"] == 0.0)
    assert np.all(overrides["buoyant_crust_time_m_yr"] == 0.0)


_SHEAR_COLUMNS = np.arange(-50, 51)
_SHEAR_ROWS = np.arange(-20, 21, 10)


def _plateau_world(thetas, codes=None, background_hc_m=None):
    """Strike-slip faults along phi at each of `thetas`, over an oceanic plate with a single
    100 Myr plateau patch straddling theta = -0.03. Returns (plate, before, areas)."""
    count = len(_SHEAR_ROWS) * len(_SHEAR_COLUMNS)
    theta = np.tile(_SHEAR_COLUMNS * 0.001, len(_SHEAR_ROWS))
    phi = np.repeat(_SHEAR_ROWS * 0.001, len(_SHEAR_COLUMNS))
    plateau = np.where((np.abs(theta + 0.03) < 0.008) & (np.abs(phi) < 0.005), 6_000.0, 0.0)
    if codes is not None:
        plateau[codes(theta) == CRUST_TYPE_CONTINENTAL] = 0.0  # a valid column to start with
    plate = quad_plate(
        0, "oceanic", columns=_SHEAR_COLUMNS, rows=_SHEAR_ROWS, n=int(round((np.pi / 2) / 0.001)),
        crustal_thickness_m=(
            np.random.default_rng(5).uniform(20_000.0, 30_000.0, size=count)
            if background_hc_m is None
            else np.where(plateau > 0.0, 17_000.0, background_hc_m)  # only the patch has room
        ),
        plateau_crust_m=plateau, buoyant_crust_time_m_yr=plateau * 100e6,
    )
    if codes is not None:
        plate.set_fields_on_plate(crust_type_code=codes(theta).astype(plate.collect("crust_type_code").dtype))
    world = World(seed=0, plates=[plate])
    world.fault_deformation_mode = "boundary"
    faults_list = []
    for fault_id, centre in enumerate(thetas):
        base = geometry.local_xyz(np.array([0.0]), np.array([centre]))[0]
        east = geometry.local_xyz(np.array([0.0]), np.array([centre + 1e-5]))[0]
        faults_list.append(_fault(
            fault_id=fault_id, kind=_KIND_STRIKE_SLIP, local_phi=np.linspace(-0.03, 0.03, 7),
            local_theta=np.full(7, centre), dip_dir_local=geometry.normalize(east - base),
            slip_rate_m_per_myr=faults.SLIP_RATE_MAX_M_PER_MYR, lifespan_myr=1e9, plate_id=0,
        ))
    world.faults = faults_list
    return world, plate


def _plateau_shear(thetas, years_myr=10.0, codes=None, background_hc_m=None, worlds=None):
    """`_plateau_world` after one shear. Returns (plate, plateau before, areas)."""
    world, plate = _plateau_world(thetas, codes, background_hc_m)
    before = plate.collect("plateau_crust_m").copy()
    terranes.record(world.buoyant_crust_ledger, "plume_head", "emplaced_m3", float(before @ plate.node_areas_m2()))
    faults._apply_plate_fault_shear(world, plate, years_myr=years_myr)
    accounts = world.buoyant_crust_ledger["plume_head"]
    live = float(plate.collect("plateau_crust_m") @ plate.node_areas_m2())
    residual = terranes.balance_residual(world.buoyant_crust_ledger, {"plume_head": live})["plume_head"]
    assert abs(residual) <= 1e-9 * accounts["emplaced_m3"]
    assert accounts["clipped_m3"] == pytest.approx(sum(accounts[terranes.CLIPPED_BY_PHASE].values()))
    if worlds is not None:
        worlds.append(world)
    return plate, before, plate.node_areas_m2()


def _assert_single_date(plate):
    plateau, moment = plate.collect("plateau_crust_m"), plate.collect("buoyant_crust_time_m_yr")
    np.testing.assert_allclose(moment, plateau * 100e6, rtol=1e-9)


def test_shear_moves_plateau_only_once_slip_reaches_another_node():
    still, before, _ = _plateau_shear([-0.03], years_myr=0.001)
    assert np.array_equal(still.collect("plateau_crust_m"), before)

    moved, before, areas = _plateau_shear([-0.03])
    assert not np.array_equal(moved.collect("plateau_crust_m"), before)
    assert moved.collect("plateau_crust_m") @ areas == pytest.approx(before @ areas, rel=1e-9)
    _assert_single_date(moved)


@pytest.mark.parametrize("thetas", [[-0.03, -0.025], [-0.03, 0.03]], ids=["overlapping", "disconnected"])
def test_shear_keeps_plateau_within_its_own_fault_zone(thetas):
    plate, before, areas = _plateau_shear(thetas)
    after = plate.collect("plateau_crust_m")
    east = np.tile(_SHEAR_COLUMNS, len(_SHEAR_ROWS)) > 0

    assert after @ areas == pytest.approx(before @ areas, rel=1e-9)
    assert np.all(after[east] == 0.0)  # nothing crossed to the far fault
    _assert_single_date(plate)


def test_shear_moves_plateau_off_continental_hosts_within_its_zone():
    codes = lambda theta: np.where(theta < -0.03, CRUST_TYPE_CONTINENTAL, CRUST_TYPE_OCEANIC)
    plate, before, areas = _plateau_shear([-0.03], codes=codes)
    after = plate.collect("plateau_crust_m")

    assert np.all(after[plate.collect("crust_type_code") == CRUST_TYPE_CONTINENTAL] == 0.0)
    assert after @ areas == pytest.approx(before @ areas, rel=1e-9)  # the zone had room
    _assert_single_date(plate)


@pytest.mark.parametrize(("receiver_hc_m", "clips"), [(20_000.0, False), (8_000.0, True)])
def test_fault_relief_books_only_the_plateau_it_could_not_place(receiver_hc_m, clips):
    """A normal fault thins its +theta side into its -theta shoulder. A shoulder below the
    11 km reference gains Hc without gaining room for plateau."""
    columns, rows = np.arange(-20, 21), np.arange(-20, 21, 5)
    hc = np.where(np.tile(columns, len(rows)) > 0, 20_000.0, receiver_hc_m)
    plate = quad_plate(
        0, "oceanic", columns=columns, rows=rows, n=int(round((np.pi / 2) / 0.002)),
        crustal_thickness_m=hc,
        plateau_crust_m=np.maximum(hc - lithosphere.REFERENCE_HC_OCEANIC_M, 0.0),  # saturated
    )
    world = World(seed=0, plates=[plate])
    world.fault_deformation_mode = "boundary"
    world.faults = [_fault(
        kind=_KIND_NORMAL, local_phi=np.linspace(-0.03, 0.03, 7), local_theta=np.zeros(7),
        dip_dir_local=np.array([0.0, 1.0, 0.0]), lifespan_myr=1e9,
    )]
    areas = plate.node_areas_m2()
    before = float(plate.collect("plateau_crust_m") @ areas)
    hc_before = plate.collect("crustal_thickness_m").copy()
    terranes.record(world.buoyant_crust_ledger, "plume_head", "emplaced_m3", before)

    faults._apply_plate_fault_relief(world, plate, years_myr=1.0)

    assert not np.array_equal(plate.collect("crustal_thickness_m"), hc_before)
    accounts = world.buoyant_crust_ledger["plume_head"]
    live = float(plate.collect("plateau_crust_m") @ areas)
    assert abs(before - live - accounts["clipped_m3"]) <= 1e-9 * before
    assert accounts[terranes.CLIPPED_BY_PHASE].get("fault_relief", 0.0) == accounts["clipped_m3"]
    assert (accounts["clipped_m3"] > 0.0) is clips
    assert terranes.audit_world(world, "fault_relief") == pytest.approx(0.0, abs=1e-9 * before)


def test_shear_takes_the_sampled_donor_first_and_pools_the_rest():
    """Node 0 samples node 1, and node 1 samples node 2 outside the sheared set, which
    supplies nothing and is not debited (issue #838)."""
    from app.surface_fields import SURFACE_FIELDS

    plate = quad_plate(
        0, "oceanic", columns=range(3), crustal_thickness_m=np.full(3, 30_000.0),
        plateau_crust_m=np.array([3_000.0, 4_000.0, 6_000.0]),
        buoyant_crust_time_m_yr=np.array([3_000.0 * 20e6, 4_000.0 * 100e6, 6_000.0 * 50e6]),
    )
    originals = {name: plate.collect(name) for name in SURFACE_FIELDS}
    source = np.array([1, 2, -1])
    overrides = {name: values.copy() for name, values in originals.items()}
    for values, original in zip(overrides.values(), originals.values()):
        values[:2] = original[source[:2]]
    shifted = np.array([True, True, False])

    clipped = faults._conserve_sheared_extensive_fields(
        plate, originals, overrides, shifted, np.ones(3), [np.arange(2)], source
    )

    plateau, moment = overrides["plateau_crust_m"], overrides["buoyant_crust_time_m_yr"]
    assert clipped == 0.0
    np.testing.assert_allclose(plateau, [2_800.0, 4_200.0, 6_000.0])
    # Node 0 gets node 1's material; node 1 gets 3 km at 20 Myr plus 1.2 km at 100 Myr.
    np.testing.assert_allclose(moment / plateau, [100e6, 180.0 / 4.2 * 1e6, 50e6])


def test_opposing_relief_leaves_hc_alone_but_still_mixes_the_dates(monkeypatch):
    """1 km goes from the first column to the second and back: Hc and plateau end where they
    started, so the tracers must be written before the no-change return (issue #838)."""
    plate = quad_plate(
        0, "oceanic", columns=range(2), n=int(round((np.pi / 2) / 0.002)), crustal_thickness_m=17_000.0,
        plateau_crust_m=6_000.0, buoyant_crust_time_m_yr=np.array([0.0, 6_000.0 * 100e6]),
    )
    centre = geometry.xyz_to_latlon(plate.all_points_and_elevation()[0])
    world = World(seed=0, plates=[plate])
    fault = _fault(
        kind=_KIND_NORMAL, local_phi=np.full(5, centre[0][0]), local_theta=np.linspace(-0.01, 0.01, 5) + centre[1][0],
        dip_dir_local=np.array([0.0, 0.0, 1.0]), lifespan_myr=1e9,
    )
    world.faults = [fault, fault]
    deltas = [np.array([-1_000.0, 1_000.0]), np.array([1_000.0, -1_000.0])]
    monkeypatch.setattr(
        faults._faults_rust, "relief_transfer",
        lambda hc, material, areas, kinds, requested, lo, hi: (hc + deltas.pop(0), material),
    )

    faults._apply_plate_fault_relief(world, plate, years_myr=1.0)

    assert not deltas
    np.testing.assert_allclose(plate.collect("crustal_thickness_m"), 17_000.0)
    # Loose: the two cells' areas differ by about 1e-6, so equal thicknesses are not equal volumes.
    np.testing.assert_allclose(plate.collect("plateau_crust_m"), 6_000.0, rtol=1e-6)
    dates = plate.collect("buoyant_crust_time_m_yr") / plate.collect("plateau_crust_m")
    np.testing.assert_allclose(dates, [100e6 / 7.0, 600e6 / 7.0], rtol=1e-5)
    volume = float(plate.collect("plateau_crust_m") @ plate.node_areas_m2())
    assert world.buoyant_crust_ledger["plume_head"]["clipped_m3"] <= 1e-6 * volume


@pytest.mark.parametrize("background_hc_m", [8_000.0, 2_000.0])
def test_shear_books_what_its_zone_cannot_hold_once(background_hc_m):
    """A thin floor around a saturated patch: shear spreads the thickness, so the zone can't
    hold all the plateau. The loss is booked by the writer and by nothing after it."""
    worlds: list = []
    plate, before, areas = _plateau_shear([-0.03], background_hc_m=background_hc_m, worlds=worlds)
    lost = float((before - plate.collect("plateau_crust_m")) @ areas)

    assert lost > 1e-3 * float(before @ areas)
    by_phase = worlds[0].buoyant_crust_ledger["plume_head"][terranes.CLIPPED_BY_PHASE]
    assert by_phase == {"fault_shear": pytest.approx(lost, rel=1e-9)}
    assert terranes.audit_world(worlds[0], "fault_relief") == pytest.approx(0.0, abs=1e-9 * lost)
    _assert_single_date(plate)


def test_shear_and_relief_book_each_loss_once_through_update_faults():
    world, plate = _plateau_world([-0.03], background_hc_m=8_000.0)
    world.faults.append(_fault(
        fault_id=1, kind=_KIND_NORMAL, local_phi=np.linspace(-0.03, 0.03, 7), local_theta=np.full(7, -0.03),
        dip_dir_local=np.array([0.0, 1.0, 0.0]), lifespan_myr=1e9, plate_id=0,
    ))
    areas = plate.node_areas_m2()
    emplaced = float(plate.collect("plateau_crust_m") @ areas)
    terranes.record(world.buoyant_crust_ledger, "plume_head", "emplaced_m3", emplaced)

    update_faults(world, 10_000_000.0)

    accounts = world.buoyant_crust_ledger["plume_head"]
    live = float(plate.collect("plateau_crust_m") @ areas)
    by_phase = accounts[terranes.CLIPPED_BY_PHASE]
    assert set(by_phase) == {"fault_shear", "fault_relief"}
    assert min(by_phase.values()) > 1e-6 * emplaced
    assert abs(emplaced - live - accounts["clipped_m3"]) <= 1e-9 * emplaced
    untouched = set(terranes.BALANCE_ACCOUNTS) - {"emplaced_m3", "clipped_m3"}
    assert all(accounts[name] == 0.0 for name in untouched)
    booked = accounts["clipped_m3"]
    for phase in ("fault_relief", "eroded", "capped"):
        terranes.audit_world(world, phase)
    assert accounts["clipped_m3"] == pytest.approx(booked, rel=1e-12)


def test_overlapping_shear_faults_keep_the_last_actual_copy(monkeypatch):
    """The second fault overwrites node 0's donor and self-samples node 1, which must keep
    the first fault's copy (issue #838). Dates tell the three donors apart."""
    plate = quad_plate(
        0, "oceanic", columns=range(3), n=int(round((np.pi / 2) / 0.002)), crustal_thickness_m=30_000.0,
        plateau_crust_m=4_000.0, buoyant_crust_time_m_yr=4_000.0 * np.array([10e6, 50e6, 90e6]),
    )
    points = plate.all_points_and_elevation()[0]
    lat, lon = geometry.xyz_to_latlon(points)
    world = World(seed=0, plates=[plate])
    world.fault_deformation_mode = "boundary"
    fault = _fault(
        kind=_KIND_STRIKE_SLIP, local_phi=np.full(5, lat[1]), local_theta=np.linspace(-0.01, 0.01, 5) + lon[1],
        dip_dir_local=np.array([0.0, 0.0, 1.0]), lifespan_myr=1e9, plate_id=0,
    )
    world.faults = [fault, fault]
    copies = [([0, 1, 2], [1, 2, 0]), ([0, 1], [2, 1])]  # (destination, source) per fault

    def backtrace(*_args):
        moved, source = copies.pop(0)
        return np.array(moved), points[source]

    monkeypatch.setattr(faults._faults_rust, "shear_backtrace", backtrace)

    faults._apply_plate_fault_shear(world, plate, years_myr=1.0)

    assert not copies
    dates = plate.collect("buoyant_crust_time_m_yr") / plate.collect("plateau_crust_m")
    # Nodes 0 and 1 both end on node 2 and share it, topped up with unsampled node 1 at 50.
    np.testing.assert_allclose(dates, [70e6, 70e6, 10e6], rtol=1e-4)


def test_plate_stress_matches_combined_neighbour_tree_and_reuses_plate_trees():
    p0 = quad_plate(0, "continental", rows=range(3), columns=range(3), n=12)
    p1 = quad_plate(1, "oceanic", rows=range(3), columns=range(3, 6), n=12)
    p2 = quad_plate(2, "oceanic", rows=range(3, 6), columns=range(3), n=12)
    p0.set_omega(np.array([0.0, 0.0, 1e-8]))
    p1.set_omega(np.array([1e-8, 0.0, 0.0]))
    p2.set_omega(np.array([0.0, 1e-8, 0.0]))
    world = World(seed=0, plates=[p0, p1, p2])

    # Pre-populate each plate's cached tree; _own_points_and_tree should reuse it directly.
    cached_p0 = p0.get_node_kdtree()
    _, got_tree = faults._own_points_and_tree(p0, {})
    assert got_tree is cached_p0

    stress = faults._plate_stress(world, p0)
    assert stress is not None
    own_pts, dist, nn_omega, nn_pts = stress

    # Compare against a single combined-neighbour SpatialIndex reference.
    neighbours = p0.get_neighbours(world.plates)
    nb_pts = np.concatenate([p._get_world_points() for p in neighbours], axis=0)
    ref_tree = faults.SpatialIndex(nb_pts)
    ref_dist, ref_idx = ref_tree.query(own_pts)
    nb_offsets = np.cumsum([p.node_count() for p in neighbours])
    ref_owner = np.searchsorted(nb_offsets, ref_idx, side="right")
    ref_omegas = np.asarray([p.omega for p in neighbours], dtype=float)[ref_owner]

    np.testing.assert_array_equal(dist, ref_dist)
    np.testing.assert_array_equal(nn_omega, ref_omegas)
    np.testing.assert_array_equal(nn_pts, nb_pts[ref_idx])
