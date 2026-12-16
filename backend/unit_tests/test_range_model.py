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
