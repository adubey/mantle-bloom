import numpy as np
import pytest

from app import range_model as m

pytestmark = pytest.mark.skipif(not m.available(), reason="needs the Rust extension")


def _kernel(z, precip=1.0, snow=0.0, melt=0.0, dx=1000.0, dt=1000.0):
    ny, nx = z.shape
    fields = [np.full(z.size, float(v)) for v in (precip, snow, melt)]
    z_out, q, ice, lake, flow, exported, _ = m._rust.range_surface_step_rs(
        z.ravel(), nx, *fields, np.ones(z.size), 1.0, 0.0, dx, dt)
    return [a.reshape(ny, nx) for a in (z_out, q, ice, lake, flow)] + [exported]


def _valley():
    """A V-shaped valley falling southward."""
    y, x = np.mgrid[0:30, 0:21]
    return 500.0 + 20.0 * y + 100.0 * np.abs(x - 10)


def test_discharge_grows_downstream_and_water_leaves_the_map():
    _, q, ice, _, flow, _ = _kernel(_valley())

    assert np.all(np.diff(q[2:25, 10]) < 0)  # row 0 is the downstream end
    assert flow[0, 10] == 8  # an edge cell drains off the map
    assert not ice.any()


def test_snow_that_cannot_melt_flows_as_a_glacier():
    z = _valley()

    z_out, q, ice, _, _, _ = _kernel(z, snow=1.0, melt=0.0)

    assert ice[10, 10] > 20
    assert q.max() == 0
    assert z_out[10, 10] < z[10, 10]


def test_a_closed_basin_holds_a_lake_that_traps_sediment():
    z = _valley()
    z[12:15, 9:12] -= 300.0

    z_out, _, _, lake, _, _ = _kernel(z, dt=20_000.0)

    assert lake[13, 10] > 100
    assert z_out[13, 10] > z[13, 10]


def test_rivers_cut_down_and_export_rock():
    z = _valley()

    z_out, *_, exported = _kernel(z, dt=20_000.0)

    assert z_out[15, 10] < z[15, 10]
    assert exported > 0


def test_range_rises_and_stays_finite():
    model = m.MountainRange(n=100, seed=3)
    start = model.z.max()

    for _ in range(10):
        model.step(50_000.0)

    assert np.isfinite(model.z).all()
    assert model.z.max() > start + 500
    assert model.years == 500_000.0
    assert model.stats()["shortening_km"] == pytest.approx(10.0)


def test_grid_must_nest_in_the_coarse_grid():
    with pytest.raises(ValueError):
        m.MountainRange(n=251)


def test_a_long_flat_drains_without_becoming_a_lake():
    z = np.full((3, 2600), 1000.0)
    z[1] = 0.0  # a level channel open at both ends, longer than 1 m of routing tilt

    _, _, _, lake, _, _ = _kernel(z)

    assert not lake.any()


def test_rock_volume_is_accounted_for_over_whole_steps():
    model = m.MountainRange(n=100, seed=2)
    start = model.z.sum() * model.dx**2

    for _ in range(5):
        model.step(50_000.0)

    change = model.z.sum() * model.dx**2 - start
    named = model.rock_added_m3 - model.sediment_out_m3 - model.edge_out_m3 - model.flexure_m3
    assert change == pytest.approx(named, abs=1e-6 * model.rock_added_m3)


def test_brushed_rock_is_a_named_sink_in_the_volume_ledger():
    model = m.MountainRange(n=100, seed=2)
    start = model.z.sum() * model.dx**2
    model.step(50_000.0)
    before_dab = model.z.sum() * model.dx**2

    removed = model.lower_terrain(500.0, 500.0, 30.0, 100.0)
    assert removed > 0
    assert model.z.sum() * model.dx**2 == pytest.approx(before_dab - removed, rel=1e-9)
    assert model.stats()["edited_km3"] == pytest.approx(removed / 1e9)

    model.step(50_000.0)
    change = model.z.sum() * model.dx**2 - start
    named = (model.rock_added_m3 - model.sediment_out_m3 - model.edge_out_m3
             - model.flexure_m3 - model.edited_m3)
    assert change == pytest.approx(named, abs=1e-6 * model.rock_added_m3)


def test_raise_and_blend_brushes_close_volume_ledger():
    model = m.MountainRange(n=100, seed=2)
    # Create a clear step inside the brush circle so blend raises low and flattens high.
    model.z[45:55, 45:50] = 300.0
    model.z[45:55, 50:55] = 900.0
    start = model.z.sum() * model.dx**2
    model.edited_m3 = 0.0

    low_before = float(model.z[50, 48])
    high_before = float(model.z[50, 52])
    model.blend_terrain(505.0, 505.0, 100.0, 150.0)
    assert model.z[50, 48] > low_before
    assert model.z[50, 52] < high_before
    assert model.z[50, 48] <= model.z[50, 52]  # never overshoots past the mean

    added = model.raise_terrain(505.0, 505.0, 60.0, 120.0)
    assert added > 0
    assert np.all(model.z[[0, -1]] == m.BASE_ELEVATION_M)

    change = model.z.sum() * model.dx**2 - start
    assert change == pytest.approx(-model.edited_m3, rel=1e-9)


def test_npz_round_trip_preserves_collision_fields():
    model = m.MountainRange(n=100, seed=4, controls=m.RangeControls(convergence_mm_per_yr=35.0, latitude_deg=41.0))
    model.set_suture(200.0, 300.0, 800.0, 700.0)
    model.step(20_000.0)

    restored = m.load_range_npz(model.to_npz_bytes())
    assert restored.controls == model.controls
    np.testing.assert_array_equal(restored.collision.suture_y, model.collision.suture_y)
    np.testing.assert_array_equal(restored.collision.strength, model.collision.strength)
    np.testing.assert_array_equal(restored.collision.front_wiggle, model.collision.front_wiggle)
    np.testing.assert_array_equal(restored.collision.thrusts, model.collision.thrusts)


def test_north_and_south_edges_stay_at_base_level():
    model = m.MountainRange(n=100)

    for _ in range(3):
        model.step(50_000.0)

    assert np.all(model.z[[0, -1]] == m.BASE_ELEVATION_M)


def test_one_long_step_stays_close_to_several_short_ones():
    long, short = m.MountainRange(n=100), m.MountainRange(n=100)

    for _ in range(4):
        long.step(50_000.0)
    for _ in range(20):
        short.step(10_000.0)

    assert long.z.mean() == pytest.approx(short.z.mean(), rel=0.03)
    assert long.z.max() == pytest.approx(short.z.max(), rel=0.08)


def _long_valley(dx, snow_above_m):
    """The same 40 km x 20 km valley at spacing `dx`: snow above a height, melt below it."""
    y, x = np.meshgrid(np.arange(dx / 2, 40_000, dx), np.arange(dx / 2, 20_000, dx), indexing="ij")
    z = 500.0 + 0.06 * y + 0.2 * np.abs(x - 10_000)
    high = (z > snow_above_m).astype(float)
    ny, nx = z.shape
    out = m._rust.range_surface_step_rs(
        z.ravel(), nx, np.ones(z.size), high.ravel(), (2.0 * (1 - high)).ravel(), np.ones(z.size),
        1.0, 0.0, dx, 100.0)
    return out[1].reshape(ny, nx), out[2].reshape(ny, nx), out[4].reshape(ny, nx)


@pytest.mark.parametrize("dx", [1000.0, 500.0])
def test_all_rain_leaves_the_map_at_any_spacing(dx):
    discharge, _, flow = _long_valley(dx, snow_above_m=1e9)

    # 1 m a year over 800 km^2, in m^3/s.
    assert discharge[flow == 8].sum() == pytest.approx(800e6 / 3.156e7, rel=1e-4)


def test_glacier_reaches_agree_between_grid_spacings():
    snouts = []
    for dx in (1000.0, 500.0):
        _, ice, _ = _long_valley(dx, snow_above_m=1800.0)
        snouts.append(np.nonzero((ice > 5).any(axis=1))[0].min() * dx)

    assert abs(snouts[0] - snouts[1]) <= 3000.0


def test_range_exposes_snow_melt_and_snowline():
    from app import range_climate as rc

    model = m.MountainRange(n=100, seed=3)
    snow, melt = model.snow_and_melt()
    ela = model.snowline_m()

    assert snow.shape == (100, 100)
    assert melt.shape == (100, 100)
    assert ela.shape == (100, 100)
    assert np.all(np.isfinite(ela))

    precip = m._upsample(model.precip, model.n).astype(np.float64)
    snow_at_ela, melt_at_ela = rc.snow_and_melt(
        ela, precip, model.controls.latitude_deg, model.controls.temperature_offset_c,
    )
    np.testing.assert_allclose(snow_at_ela, melt_at_ela, atol=2e-3)


def test_water_year_closes_budget_at_ice_free_interior_outlets():
    model = m.MountainRange(n=100, seed=3)
    for _ in range(5):
        model.step(20_000.0)

    for rain_rate in (0.5, 1.0, 2.0):
        wy = model.water_year(rain_rate)
        imb = wy.imbalance()
        interior = np.zeros_like(wy.flow_dir, dtype=bool)
        interior[1:-1, 1:-1] = True
        eligible = interior & (wy.flow_dir < 8) & (wy.discharge > 10.0) & (wy.ice == 0.0)
        assert eligible.any()
        assert imb[eligible].max() <= 1e-6


def test_water_year_imbalance_catches_sub_threshold_ice_flux():
    # A 3x3 grid with 2 km cells, high center, 1 m/yr precip, 0.25 m/yr snow, no melt.
    # Unmelted snow leaving center is 1,000,000 m^3/yr (< MIN_ICE_FLUX = 2e6), so thickness is 0.
    z = np.full((3, 3), 100.0)
    z[1, 1] = 200.0
    dx = 2000.0
    precip = np.full(z.size, 1.0)
    snow = np.full(z.size, 0.25)
    melt = np.zeros(z.size)
    _, q, ice, lake, flow, _, _ = m._rust.range_surface_step_rs(
        z.ravel(), 3, precip, snow, melt, np.ones(z.size), m.RUNOFF_COEFFICIENT, 0.0, dx, 0.0, 9.81,
    )
    wy = m.WaterYear(
        rain=(precip - snow).reshape(3, 3),
        snow=snow.reshape(3, 3),
        discharge=q.reshape(3, 3),
        ice=ice.reshape(3, 3),
        lake=lake.reshape(3, 3),
        flow_dir=flow.reshape(3, 3),
        dx=dx,
    )
    assert wy.ice[1, 1] == 0.0
    assert wy.imbalance()[1, 1] == pytest.approx(0.25, abs=1e-6)


def test_water_year_recomputes_fresh_climate_for_current_terrain():
    from app import range_climate as rc

    model = m.MountainRange(n=100, seed=3)
    model.step(20_000.0)
    # Perturb terrain after the step without calling step() again so cached precip is stale.
    model.z[40:60, 40:60] += 1500.0
    cached = m._upsample(model.precip, model.n).astype(np.float64)

    wy = model.water_year(1.5)
    fresh_coarse = rc.precipitation(
        m._block_mean(model.z, model.coarse_n),
        m.SIZE_M / model.coarse_n,
        model.controls.wind_from_deg,
        1.5,
    )
    fresh = m._upsample(fresh_coarse, model.n).astype(np.float64)
    np.testing.assert_allclose(wy.rain + wy.snow, fresh, rtol=1e-6, atol=1e-6)
    assert not np.allclose(wy.rain + wy.snow, cached)


def test_water_year_is_read_only():
    model = m.MountainRange(n=100, seed=3)
    model.step(20_000.0)
    z0, p0, c0 = model.z.copy(), model.precip.copy(), model.controls
    q0, ice0, lake0, d0 = model.discharge.copy(), model.ice.copy(), model.lake.copy(), model.flow_dir.copy()
    ledgers0 = (model.rock_added_m3, model.sediment_out_m3, model.edge_out_m3, model.flexure_m3, model.edited_m3)

    _ = model.water_year(2.0)

    np.testing.assert_array_equal(model.z, z0)
    np.testing.assert_array_equal(model.precip, p0)
    assert model.controls == c0
    np.testing.assert_array_equal(model.discharge, q0)
    np.testing.assert_array_equal(model.ice, ice0)
    np.testing.assert_array_equal(model.lake, lake0)
    np.testing.assert_array_equal(model.flow_dir, d0)
    assert (model.rock_added_m3, model.sediment_out_m3, model.edge_out_m3, model.flexure_m3, model.edited_m3) == ledgers0


def test_water_year_routing_and_lakes_unchanged_across_rainfall():
    model = m.MountainRange(n=100, seed=3)
    for _ in range(5):
        model.step(20_000.0)

    base = model.water_year(1.0)
    double = model.water_year(2.0)
    np.testing.assert_array_equal(base.flow_dir, double.flow_dir)
    np.testing.assert_array_equal(base.lake, double.lake)
