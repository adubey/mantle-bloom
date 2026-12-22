from types import SimpleNamespace

import numpy as np
import pytest

from app import boundary, mantle


def test_cube_to_sphere_is_unit_length():
    rng = np.random.default_rng(0)
    for _ in range(50):
        face = ["+x", "-x", "+y", "-y", "+z", "-z"][rng.integers(0, 6)]
        u, v = rng.uniform(-1, 1, size=2)
        p = mantle.cube_to_sphere(face, u, v)
        assert np.isclose(np.linalg.norm(p), 1.0)


def test_cube_to_sphere_face_centers_are_axis_aligned():
    assert np.allclose(mantle.cube_to_sphere("+x", 0, 0), [1, 0, 0])
    assert np.allclose(mantle.cube_to_sphere("-z", 0, 0), [0, 0, -1])


def test_fit_euler_pole_recovers_known_omega_exactly():
    rng = np.random.default_rng(1)
    true_omega = np.array([0.1, -0.05, 0.2])
    points = rng.normal(size=(30, 3))
    points /= np.linalg.norm(points, axis=-1, keepdims=True)
    velocities = np.cross(true_omega, points)

    fitted = mantle.fit_euler_pole(points, velocities)
    assert np.allclose(fitted, true_omega, atol=1e-9)


def test_fit_euler_pole_is_robust_to_noise():
    rng = np.random.default_rng(2)
    true_omega = np.array([0.0, 0.0, 0.3])
    points = rng.normal(size=(200, 3))
    points /= np.linalg.norm(points, axis=-1, keepdims=True)
    velocities = np.cross(true_omega, points) + rng.normal(scale=1e-4, size=(200, 3))

    fitted = mantle.fit_euler_pole(points, velocities)
    assert np.allclose(fitted, true_omega, atol=1e-2)


def test_flow_at_is_tangential():
    rng = np.random.default_rng(3)
    centers = mantle.generate_convection_centers(rng, n_centers=6)
    points = rng.normal(size=(40, 3))
    points /= np.linalg.norm(points, axis=-1, keepdims=True)

    v = mantle.flow_at(points, centers)
    radial_component = np.sum(v * points, axis=-1)
    assert np.allclose(radial_component, 0.0, atol=1e-9)


def test_flow_at_center_itself_is_zero():
    center = mantle.ConvectionCenter(position=np.array([0.0, 0.0, 1.0]), strength=1.0, falloff=1.0)
    v = mantle.flow_at(np.array([[0.0, 0.0, 1.0]]), [center])
    assert np.allclose(v, 0.0)


def test_clamp_rate_leaves_zero_vector_unchanged():
    assert np.allclose(mantle.clamp_rate(np.zeros(3)), 0.0)


def test_clamp_rate_bounds_magnitude():
    below_min = np.array([1e-3 * mantle.MIN_PLATE_RATE, 0, 0])
    clamped = mantle.clamp_rate(below_min)
    assert np.isclose(np.linalg.norm(clamped), mantle.MIN_PLATE_RATE)

    huge = np.array([1.0, 0, 0])
    clamped = mantle.clamp_rate(huge)
    assert np.isclose(np.linalg.norm(clamped), mantle.MAX_PLATE_RATE)


def test_rate_constants_scale_with_planet_radius():
    assert mantle.rate_for_radius(mantle.MAX_PLATE_RATE, mantle.PLANET_RADIUS_KM) == mantle.MAX_PLATE_RATE
    radius_km = 2.0 * mantle.PLANET_RADIUS_KM
    omega = np.array([0.0, 0.0, 2.0 * mantle.rate_for_radius(mantle.MAX_PLATE_RATE, radius_km)])
    clamped = mantle.clamp_rate(omega, planet_radius_km=radius_km)
    assert mantle.rad_per_yr_to_cm_per_yr(float(np.linalg.norm(clamped)), radius_km) == pytest.approx(15.0)
    small_radius_km = 0.5 * mantle.PLANET_RADIUS_KM
    below = np.array([1e-3 * mantle.rate_for_radius(mantle.MIN_PLATE_RATE, small_radius_km), 0.0, 0.0])
    clamped_small = mantle.clamp_rate(below, planet_radius_km=small_radius_km)
    assert mantle.rad_per_yr_to_cm_per_yr(float(np.linalg.norm(clamped_small)), small_radius_km) == pytest.approx(0.5)
    assert boundary.transform_rate_threshold(radius_km) == pytest.approx(0.5 * boundary.TRANSFORM_RATE_THRESHOLD)


def _random_unit_points(seed: int, n: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    points = rng.normal(size=(n, 3))
    return points / np.linalg.norm(points, axis=-1, keepdims=True)


def test_build_warmup_centres_offsets_into_upper_plate_and_scales_strength():
    assert mantle.build_warmup_centres(np.empty((0, 3)), np.empty((0, 3)), np.empty(0)) == []

    # Include a small radial component on `upper_normals` to verify projection onto the
    # tangent plane at each midpoint before stepping `WARMUP_OFFSET_M` along the great circle.
    midpoints = np.array([[1.0, 0.0, 0.0], [0.0, 0.0, 1.0]])
    upper_normals = np.array([[0.2, 1.0, 0.0], [0.0, -1.0, 0.1]])
    lengths_m = np.array([mantle.WARMUP_REF_LENGTH_M, 2.0 * mantle.WARMUP_REF_LENGTH_M])

    centres = mantle.build_warmup_centres(midpoints, upper_normals, lengths_m, k_warm=1.5)
    assert len(centres) == 2

    expected_directions = [np.array([0.0, 1.0, 0.0]), np.array([0.0, -1.0, 0.0])]
    for idx, (centre, midpoint, direction) in enumerate(zip(centres, midpoints, expected_directions)):
        assert np.isclose(np.linalg.norm(centre.position), 1.0)
        arc_m = float(np.arccos(np.clip(np.dot(midpoint, centre.position), -1.0, 1.0))) * mantle.PLANET_RADIUS_M
        assert np.isclose(arc_m, mantle.WARMUP_OFFSET_M, rtol=0.0, atol=1e-6)
        assert float(np.dot(centre.position, direction)) > 0.0
        assert centre.falloff == mantle.WARMUP_FALLOFF_RAD
        expected_strength = -1.5 * mantle.MANTLE_FLOW_REFERENCE_RATE * (idx + 1.0)
        assert np.isclose(centre.strength, expected_strength, rtol=0.0, atol=1e-18)

        # Downwelling centre pulls the trench midpoint toward the overriding plate.
        v_mid = mantle.flow_at(midpoint[None, :], [centre])[0]
        assert np.isclose(float(np.dot(v_mid, midpoint)), 0.0, atol=1e-15)
        assert float(np.dot(v_mid, direction)) > 0.0


def test_warmup_weight_matches_closed_form_integral_and_instantaneous_limit():
    tau = mantle.WARMUP_TAU_YEARS
    assert mantle.warmup_weight(0.0, 0.0, tau) == 1.0
    assert mantle.warmup_weight(0.0, None, tau) == 1.0
    assert np.isclose(mantle.warmup_weight(100e6, 0.0, tau), np.exp(-2.0), rtol=0.0, atol=1e-15)
    assert np.isclose(mantle.warmup_weight(25e6, -1.0, tau), np.exp(-0.5), rtol=0.0, atol=1e-15)

    t0, dt = 15e6, 2e6
    expected = (tau / dt) * (np.exp(-t0 / tau) - np.exp(-(t0 + dt) / tau))
    assert np.isclose(mantle.warmup_weight(t0, dt, tau), expected, rtol=1e-13, atol=1e-14)

    # Tiny positive `dt` converges cleanly to the instantaneous weight without cancellation loss.
    inst = np.exp(-t0 / tau)
    assert np.isclose(mantle.warmup_weight(t0, 1e-4, tau), inst, rtol=0.0, atol=1e-11)

    with pytest.raises(ValueError):
        mantle.warmup_weight(0.0, 1e6, 0.0)


def test_warmup_flow_at_clips_magnitude_preserving_direction_and_scales_cap_with_k_warm():
    # Five overlapping downwelling centres along the equator create points well above 5 cm/yr
    # near the cluster and points well below 5 cm/yr farther away.
    lons = np.linspace(-0.08, 0.08, 5)
    midpoints = np.column_stack([np.cos(lons), np.sin(lons), np.zeros_like(lons)])
    normals = np.tile([0.0, 0.0, 1.0], (5, 1))
    lengths = np.full(5, 1.6 * mantle.WARMUP_REF_LENGTH_M)

    points = _random_unit_points(seed=11, n=120)
    near_cluster = np.array(
        [
            [1.0, 0.0, 0.0],
            [np.cos(0.03), np.sin(0.03), 0.02],
            [np.cos(-0.04), np.sin(-0.04), -0.01],
        ]
    )
    near_cluster /= np.linalg.norm(near_cluster, axis=-1, keepdims=True)
    sample = np.vstack([near_cluster, points])

    for k_warm in (0.5, 1.0, 2.0):
        centres = mantle.build_warmup_centres(midpoints, normals, lengths, k_warm=k_warm)
        raw = mantle.flow_at(sample, centres)
        raw_speed = np.linalg.norm(raw, axis=-1)
        cap = k_warm * mantle.WARMUP_CLIP_SPEED
        assert np.any(raw_speed > 2.0 * cap)
        assert np.any((raw_speed > 0.0) & (raw_speed < 0.5 * cap))

        weight = 0.65
        evaluated = mantle.warmup_flow_at(sample, centres, weight=weight, k_warm=k_warm)
        eval_speed = np.linalg.norm(evaluated, axis=-1)

        # Tangentiality and exact vector direction are preserved everywhere.
        assert np.allclose(np.sum(evaluated * sample, axis=-1), 0.0, atol=1e-18)
        over = raw_speed > cap
        under = ~over
        assert np.allclose(eval_speed[over], weight * cap, rtol=0.0, atol=1e-18)
        assert np.allclose(evaluated[under], weight * raw[under], rtol=0.0, atol=1e-18)

        cos_dir = np.sum(evaluated[over] * raw[over], axis=-1) / (eval_speed[over] * raw_speed[over])
        assert np.allclose(cos_dir, 1.0, rtol=0.0, atol=1e-14)


def test_warmup_impulse_is_step_partition_invariant_with_overlapping_clip_binding_centres():
    lons = np.linspace(-0.06, 0.06, 4)
    midpoints = np.column_stack([np.cos(lons), np.sin(lons), np.zeros_like(lons)])
    normals = np.tile([0.0, 0.0, 1.0], (4, 1))
    lengths = np.full(4, 1.5 * mantle.WARMUP_REF_LENGTH_M)
    centres = mantle.build_warmup_centres(midpoints, normals, lengths)

    # Half near-field points where the 5 cm/yr cap binds hard, half far-field unclipped points.
    rng = np.random.default_rng(17)
    near = np.array([[1.0, 0.0, 0.0]]) + 0.08 * rng.normal(size=(25, 3))
    near /= np.linalg.norm(near, axis=-1, keepdims=True)
    far = _random_unit_points(seed=18, n=25)
    points = np.vstack([near, far])

    raw_speed = np.linalg.norm(mantle.flow_at(points, centres), axis=-1)
    assert np.sum(raw_speed > mantle.WARMUP_CLIP_SPEED) >= 20
    assert np.sum(raw_speed < mantle.WARMUP_CLIP_SPEED) >= 15

    static_centres = mantle.generate_convection_centers(np.random.default_rng(19), n_centers=6)

    def accumulated_warmup_impulse(t_start: float, dts: list[float]) -> np.ndarray:
        t = t_start
        impulse = np.zeros_like(points)
        for dt in dts:
            world = SimpleNamespace(
                mantle_centers=static_centres,
                mantle_flow_multiplier=4.0,
                slab_memory=True,
                warmup_centres=centres,
                elapsed_years=t,
                warmup_step_weight=mantle.warmup_weight(t, dt),
            )
            static_flow = mantle.flow_at(points, static_centres) * 4.0
            warmup_only = mantle.world_flow_at(world, points) - static_flow
            impulse = impulse + warmup_only * dt
            t += dt
        return impulse

    # Direct `warmup_flow_at` impulse (no static-field addition/subtraction rounding) is exact to machine precision.
    def direct_warmup_impulse(t_start: float, dts: list[float]) -> np.ndarray:
        t = t_start
        impulse = np.zeros_like(points)
        for dt in dts:
            impulse = impulse + mantle.warmup_flow_at(points, centres, weight=mantle.warmup_weight(t, dt)) * dt
            t += dt
        return impulse

    assert np.allclose(direct_warmup_impulse(0.0, [1e6] * 5), direct_warmup_impulse(0.0, [5e6]), rtol=1e-14, atol=1e-20)

    # Through `world_flow_at` (subtracting the x4 static field, peak impulse ~4e-2 rad):
    # five 1 Myr steps vs one 5 Myr step from t = 0.
    imp_five_1myr = accumulated_warmup_impulse(0.0, [1e6] * 5)
    imp_one_5myr = accumulated_warmup_impulse(0.0, [5e6])
    assert np.allclose(imp_five_1myr, imp_one_5myr, rtol=1e-12, atol=1e-15)

    # Unequal steps vs twenty-five 2 Myr steps vs one 50 Myr step across [10 Myr, 60 Myr].
    unequal_dts = [0.25e6, 0.75e6, 2.0e6, 0.4e6, 1.6e6, 5.0e6, 15.0e6, 25.0e6]
    assert np.isclose(sum(unequal_dts), 50e6)
    imp_unequal = accumulated_warmup_impulse(10e6, unequal_dts)
    imp_2myr = accumulated_warmup_impulse(10e6, [2e6] * 25)
    imp_50myr = accumulated_warmup_impulse(10e6, [50e6])
    assert np.allclose(imp_unequal, imp_50myr, rtol=1e-12, atol=1e-15)
    assert np.allclose(imp_2myr, imp_50myr, rtol=1e-12, atol=1e-15)


def test_world_flow_at_slab_memory_false_is_bit_identical_noop():
    rng = np.random.default_rng(23)
    static_centres = mantle.generate_convection_centers(rng, n_centers=8)
    warmup_centres = mantle.build_warmup_centres(
        np.array([[1.0, 0.0, 0.0]]),
        np.array([[0.0, 1.0, 0.0]]),
        np.array([mantle.WARMUP_REF_LENGTH_M]),
    )
    points = _random_unit_points(seed=24, n=60)

    for mult in (1.0, 4.0):
        expected = mantle.flow_at(points, static_centres) * mult
        world_flag_off = SimpleNamespace(
            mantle_centers=static_centres,
            mantle_flow_multiplier=mult,
            slab_memory=False,
            warmup_centres=warmup_centres,
            warmup_step_weight=0.9,
            elapsed_years=0.0,
        )
        assert np.array_equal(mantle.world_flow_at(world_flag_off, points), expected)

        # Legacy save stub lacking `slab_memory` and `warmup_centres` attributes altogether.
        legacy_world = SimpleNamespace(mantle_centers=static_centres, mantle_flow_multiplier=mult)
        assert np.array_equal(mantle.world_flow_at(legacy_world, points), expected)

        # Premade / painted world with `slab_memory=True` but empty `warmup_centres`.
        unseeded_warmup_world = SimpleNamespace(
            mantle_centers=static_centres,
            mantle_flow_multiplier=mult,
            slab_memory=True,
            warmup_centres=[],
            elapsed_years=0.0,
        )
        assert np.array_equal(mantle.world_flow_at(unseeded_warmup_world, points), expected)


def test_world_flow_at_mantle_flow_multiplier_does_not_amplify_warmup():
    rng = np.random.default_rng(29)
    static_centres = mantle.generate_convection_centers(rng, n_centers=6)
    warmup_centres = mantle.build_warmup_centres(
        np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]]),
        np.array([[0.0, 0.0, 1.0], [0.0, 0.0, 1.0]]),
        np.array([mantle.WARMUP_REF_LENGTH_M, 1.4 * mantle.WARMUP_REF_LENGTH_M]),
    )
    points = _random_unit_points(seed=31, n=80)
    static_unit = mantle.flow_at(points, static_centres)
    expected_warmup = mantle.warmup_flow_at(
        points,
        warmup_centres,
        weight=mantle.warmup_weight(10e6, 2e6),
    )

    world_x1 = SimpleNamespace(
        mantle_centers=static_centres,
        mantle_flow_multiplier=1.0,
        slab_memory=True,
        warmup_centres=warmup_centres,
        elapsed_years=10e6,
        warmup_step_weight=mantle.warmup_weight(10e6, 2e6),
    )
    world_x4 = SimpleNamespace(
        mantle_centers=static_centres,
        mantle_flow_multiplier=4.0,
        slab_memory=True,
        warmup_centres=warmup_centres,
        elapsed_years=10e6,
        warmup_step_weight=mantle.warmup_weight(10e6, 2e6),
    )

    warmup_from_x1 = mantle.world_flow_at(world_x1, points) - static_unit
    warmup_from_x4 = mantle.world_flow_at(world_x4, points) - 4.0 * static_unit
    assert np.allclose(warmup_from_x1, expected_warmup, rtol=0.0, atol=1e-18)
    assert np.allclose(warmup_from_x4, expected_warmup, rtol=0.0, atol=1e-18)

    # With no static centres at all, `mantle_flow_multiplier = 4.0` still caps warm-up at <= 5 cm/yr.
    warmup_only_x4 = SimpleNamespace(
        mantle_centers=[],
        mantle_flow_multiplier=4.0,
        slab_memory=True,
        warmup_centres=warmup_centres,
        elapsed_years=0.0,
    )
    speeds = np.linalg.norm(mantle.world_flow_at(warmup_only_x4, points), axis=-1)
    assert np.all(speeds <= mantle.WARMUP_CLIP_SPEED + 1e-18)


def test_world_flow_at_uses_instantaneous_weight_outside_step_and_step_weight_inside():
    warmup_centres = mantle.build_warmup_centres(
        np.array([[1.0, 0.0, 0.0]]),
        np.array([[0.0, 1.0, 0.0]]),
        np.array([mantle.WARMUP_REF_LENGTH_M]),
    )
    points = _random_unit_points(seed=37, n=30)
    t0, dt = 25e6, 10e6
    inst_weight = mantle.warmup_weight(t0, 0.0)
    mean_weight = mantle.warmup_weight(t0, dt)
    assert not np.isclose(inst_weight, mean_weight)

    expected_inst = mantle.warmup_flow_at(points, warmup_centres, weight=inst_weight)
    expected_mean = mantle.warmup_flow_at(points, warmup_centres, weight=mean_weight)

    # Outside a step (`elapsed_years`, no step weight stored): instantaneous weight.
    world = SimpleNamespace(
        mantle_centers=[],
        mantle_flow_multiplier=1.0,
        slab_memory=True,
        warmup_centres=warmup_centres,
        elapsed_years=t0,
        slab_step=None,
    )
    assert np.allclose(mantle.world_flow_at(world, points), expected_inst, rtol=0.0, atol=1e-18)

    # Stub world providing `age_years` instead of `elapsed_years` also resolves instantaneous weight.
    age_stub = SimpleNamespace(
        mantle_centers=[],
        slab_memory=True,
        warmup_centres=warmup_centres,
        age_years=t0,
    )
    assert np.allclose(mantle.world_flow_at(age_stub, points), expected_inst, rtol=0.0, atol=1e-18)

    # Inside a step via `slab_step.warmup_weight`, `world.warmup_step_weight`, or keyword args.
    world.slab_step = SimpleNamespace(warmup_weight=mean_weight)
    assert np.allclose(mantle.world_flow_at(world, points), expected_mean, rtol=0.0, atol=1e-18)
    world.slab_step = None
    assert np.allclose(mantle.world_flow_at(world, points), expected_inst, rtol=0.0, atol=1e-18)

    world.warmup_step_weight = mean_weight
    assert np.allclose(mantle.world_flow_at(world, points), expected_mean, rtol=0.0, atol=1e-18)
    world.warmup_step_weight = None
    assert np.allclose(mantle.world_flow_at(world, points, dt_yr=dt), expected_mean, rtol=0.0, atol=1e-18)
    assert np.allclose(
        mantle.world_flow_at(world, points, warmup_step_weight=mean_weight),
        expected_mean,
        rtol=0.0,
        atol=1e-18,
    )


def test_stage2b_slab_flow_kernel_matches_flow_at_and_converges_over_sources():
    rng = np.random.default_rng(77)
    pos = rng.normal(size=(12, 3))
    pos /= np.linalg.norm(pos, axis=1, keepdims=True)
    depths = rng.uniform(100_000.0, 2_400_000.0, size=12)
    loads = rng.uniform(1e19, 5e19, size=12)
    k_suc = 1.2e-28
    z_att = 1_000_000.0
    f0 = 0.4
    pts = _random_unit_points(seed=78, n=50)

    v_gemm = mantle.evaluate_slab_sources_at(pts, pos, depths, loads, k_suction=k_suc, z_att_m=z_att, f0_rad=f0, chunk_size=4)
    centres = []
    for p, z, w in zip(pos, depths, loads):
        fz = f0 + 0.8 * (z / mantle.SLAB_FLOW_Z_CMB_M)
        strength = -k_suc * w * float(np.exp(-z / z_att)) * ((f0 / fz) ** 2)
        centres.append(mantle.ConvectionCenter(position=p, strength=strength, falloff=fz))
    v_ref = mantle.flow_at(pts, centres)
    np.testing.assert_allclose(v_gemm, v_ref, rtol=1e-13, atol=1e-22)

    # Single detached source at +X creates convergent surface flow toward +X.
    src_pos = np.array([[1.0, 0.0, 0.0]])
    ring = np.array([[np.cos(0.2), np.sin(0.2), 0.0], [np.cos(0.2), -np.sin(0.2), 0.0]])
    v_ring = mantle.evaluate_slab_sources_at(
        ring, src_pos, np.array([700_000.0]), np.array([5e19]), k_suction=k_suc,
    )
    assert v_ring[0, 1] < 0.0 and v_ring[1, 1] > 0.0 and v_ring[0, 0] > 0.0


def test_stage2b_coalescing_invariance_rms_cap_and_snapshot_lifecycle():
    from app import persistence, slabs
    from app.world import generate_world, step_world

    assert mantle.K_SUCTION_REF > 0.0
    # 1. Coalescing invariance: binning parcels inside (nside=16, 25 km depth bin) changes surface flow <= 5% RMS.
    rng = np.random.default_rng(123)
    inv = slabs.SlabInventory()
    base_dir = np.array([1.0, 0.0, 0.0])
    for i in range(25):
        jitter = base_dir + rng.normal(scale=0.005, size=3)
        jitter /= np.linalg.norm(jitter)
        inv = slabs.inventory_add(
            inv, jitter, 1e15, 2e19, 40e6, 0.0, slabs.ORIGIN_DETACHED, 1, depth_m=700_000.0 + i * 500.0,
        )
    coal = slabs.coalesce_inventory(inv)
    assert len(coal) < len(inv)
    pts = _random_unit_points(seed=124, n=200)
    v_raw = mantle.evaluate_slab_sources_at(pts, inv.position, inv.depth_m, inv.load_n, k_suction=mantle.K_SUCTION_REF)
    v_coal = mantle.evaluate_slab_sources_at(pts, coal.position, coal.depth_m, coal.load_n, k_suction=mantle.K_SUCTION_REF)
    rms_raw = float(np.sqrt(np.mean(np.sum(v_raw ** 2, axis=1))))
    rms_diff = float(np.sqrt(np.mean(np.sum((v_raw - v_coal) ** 2, axis=1))))
    assert rms_diff <= 0.05 * rms_raw

    # 2. Slab-only RMS cap scales slab vector field to <= SLAB_FLOW_RMS_CAP_RAD_YR while keeping background exempt.
    w = generate_world(
        seed=42, num_plates=4, node_density=0.5, climate_density=0.5, fluid_density=0.5,
        slab_memory=True, slab_flow_enabled=True, slab_f_seed=0.2, k_suction_scale=100.0,
    )
    w.simulate_climate_biomes = False
    snap = mantle.build_slab_flow_snapshot(w, count_step=True)
    snap_rms = float(np.sqrt(np.mean(np.sum(snap ** 2, axis=1))))
    assert snap_rms == pytest.approx(mantle.SLAB_FLOW_RMS_CAP_RAD_YR, rel=1e-12)
    assert w.slab_flow_total_steps == 1 and w.slab_flow_saturated_steps == 1

    # 3. Out-of-step world_flow_at ignores stale snapshots (reads committed slabs directly when snapshot is None).
    w_out = generate_world(
        seed=42, num_plates=4, node_density=0.5, climate_density=0.5, fluid_density=0.5,
        slab_memory=True, slab_flow_enabled=True, slab_f_seed=0.2,
        world_knobs={"mantle_flow_multiplier": 0.0},
    )
    w_out.simulate_climate_biomes = False
    assert w_out.slab_flow_snapshot is None
    v0 = mantle.world_flow_at(w_out, pts)
    w_out.slab_inventory = slabs.inventory_add(
        w_out.slab_inventory, np.array([0.0, 1.0, 0.0]), 5e15, 5e20, 50e6, 0.0, slabs.ORIGIN_DETACHED, -1, depth_m=700_000.0,
    )
    v1 = mantle.world_flow_at(w_out, pts)
    assert not np.allclose(v0, v1)

    # 4. Mid-run save/reload bit-identity across Stage 2b step.
    step_world(w_out, 1_000_000.0)
    assert w_out.slab_flow_snapshot is None
    w_reload = persistence.load_world_bytes(persistence.save_world_bytes(w_out))
    assert w_reload.slab_flow_snapshot is None
    step_world(w_out, 1_000_000.0)
    step_world(w_reload, 1_000_000.0)
    for p_orig, p_rel in zip(w_out.plates, w_reload.plates):
        np.testing.assert_array_equal(p_orig.frame, p_rel.frame)
        np.testing.assert_array_equal(p_orig.omega, p_rel.omega)
    np.testing.assert_array_equal(w_out.slab_ribbons.load_n, w_reload.slab_ribbons.load_n)
    np.testing.assert_array_equal(w_out.slab_inventory.depth_m, w_reload.slab_inventory.depth_m)

    # 5. Zero-force startup guard rejects f_seed=0 + mantle_flow_multiplier=0 + warmup_k=0 unless allow_null_control=True.
    with pytest.raises(ValueError, match="zero driving force"):
        generate_world(
            seed=42, num_plates=4, node_density=0.5, climate_density=0.5, fluid_density=0.5,
            slab_memory=True, slab_flow_enabled=True, slab_f_seed=0.0,
            world_knobs={"mantle_flow_multiplier": 0.0},
        )
    w_null = generate_world(
        seed=42, num_plates=4, node_density=0.5, climate_density=0.5, fluid_density=0.5,
        slab_memory=True, slab_flow_enabled=True, slab_f_seed=0.0, slab_flow_allow_null_control=True,
        world_knobs={"mantle_flow_multiplier": 0.0},
    )
    w_null.simulate_climate_biomes = False
    w_null.slab_flow_allow_null_control = False
    steps_before = w_null.steps_taken
    with pytest.raises(ValueError, match="zero driving force"):
        step_world(w_null, 1_000_000.0)
    assert w_null.steps_taken == steps_before
