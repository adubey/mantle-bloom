import numpy as np
import pytest

from app import range_model as m

pytestmark = pytest.mark.skipif(not m.available(), reason="needs the Rust extension")


def _kernel(z, precip=1.0, snow=0.0, melt=0.0, dx=1000.0, dt=1000.0):
    ny, nx = z.shape
    fields = [np.full(z.size, float(v)) for v in (precip, snow, melt)]
    z_out, q, ice, lake, flow, exported = m._rust.range_surface_step_rs(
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
