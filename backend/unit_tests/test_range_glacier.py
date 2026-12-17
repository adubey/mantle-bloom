import numpy as np
import pytest

from app import range_glacier as g
from app import range_model as m


def _synthetic_flowline(
    n: int = 80,
    dx_m: float = 1000.0,
    precip_m_per_yr: float = 1.0,
    latitude_deg: float = 32.0,
    temperature_offset_c: float = 0.0,
) -> g.GlacierFlowline:
    x = np.arange(n, dtype=np.float64)
    bed_m = 3600.0 - 45.0 * x
    width_m = np.full(n, 1000.0)
    precip = np.full(n, precip_m_per_yr)
    return g.GlacierFlowline(
        bed_m=bed_m,
        width_m=width_m,
        precip_m_per_yr=precip,
        dx_m=dx_m,
        latitude_deg=latitude_deg,
        temperature_offset_c=temperature_offset_c,
    )


def _total_volume(glacier: g.FlowlineGlacier) -> float:
    f = glacier.flowline
    return float((f.width_m * glacier.ice_m * f.dx_m).sum())


def test_flowline_conserves_ice_volume_across_advance_and_retreat():
    glacier = g.FlowlineGlacier(_synthetic_flowline())
    start_vol = _total_volume(glacier)

    glacier.step(200.0)
    glacier.step(200.0, temperature_offset_c=3.0)

    change = _total_volume(glacier) - start_vol
    budget = glacier.snow_added_m3 - glacier.melted_m3 - glacier.ice_out_m3
    assert change == pytest.approx(budget, rel=1e-9, abs=1e-6)


@pytest.mark.skipif(not m.available(), reason="needs the Rust extension")
def test_2d_crop_conserves_volume_and_responds_with_lag():
    ny, nx = 16, 16
    dx = 2000.0
    y, x = np.mgrid[0:ny, 0:nx]
    bed = 3200.0 - 150.0 * y - 40.0 * np.abs(x - 8)
    precip = np.full((ny, nx), 1.5)

    crop = g.GlacierCrop2D(bed_m=bed, precip_m_per_yr=precip, dx_m=dx, latitude_deg=48.0)
    start_vol = float(crop.ice_m.sum()) * dx**2
    crop.step(400.0)
    assert crop.ice_area_km2() > 0.0

    crop.step(25.0, temperature_offset_c=+3.0)
    vol_25 = float(crop.ice_m.sum()) * dx**2
    crop.step(150.0)
    vol_175 = float(crop.ice_m.sum()) * dx**2

    assert vol_175 < vol_25
    change = vol_175 - start_vol
    budget = crop.snow_added_m3 - crop.melted_m3 - crop.edge_out_m3
    assert change == pytest.approx(budget, rel=1e-9, abs=1e-4)


@pytest.mark.skipif(not m.available(), reason="needs the Rust extension")
def test_2d_thin_donor_next_to_thick_ice_conserves_volume():
    ny, nx = 8, 8
    dx = 1000.0
    bed = np.tile(np.linspace(3000.0, 2000.0, nx), (ny, 1))
    ice = np.zeros((ny, nx))
    ice[3, 3] = 0.01
    ice[3, 4] = 400.0
    crop = g.GlacierCrop2D(
        bed_m=bed, precip_m_per_yr=np.zeros((ny, nx)), dx_m=dx, latitude_deg=48.0, ice_m=ice,
    )
    start_vol = float(crop.ice_m.sum()) * dx**2
    crop.step(5.0)
    change = float(crop.ice_m.sum()) * dx**2 - start_vol
    budget = crop.snow_added_m3 - crop.melted_m3 - crop.edge_out_m3
    assert change == pytest.approx(budget, rel=1e-9, abs=1e-4)


@pytest.mark.skipif(not m.available(), reason="needs the Rust extension")
def test_2d_and_1d_solvers_agree_on_a_uniform_slope():
    ny, nx = 5, 20
    dx = 1000.0
    bed_1d = 3200.0 - 80.0 * np.arange(nx)
    precip_1d = np.full(nx, 1.2)

    g1 = g.FlowlineGlacier(
        g.GlacierFlowline(
            bed_m=bed_1d, width_m=np.full(nx, dx), precip_m_per_yr=precip_1d,
            dx_m=dx, latitude_deg=48.0, temperature_offset_c=0.0,
        ),
    )
    g2 = g.GlacierCrop2D(
        bed_m=np.tile(bed_1d, (ny, 1)),
        precip_m_per_yr=np.tile(precip_1d, (ny, 1)),
        dx_m=dx,
        latitude_deg=48.0,
        temperature_offset_c=0.0,
    )

    g1.step(200.0)
    g2.step(200.0)

    # Interior row has zero y-flux, so it matches the 1D flowline solver.
    np.testing.assert_allclose(g2.ice_m[ny // 2], g1.ice_m, rtol=5e-3, atol=1e-3)


def test_cooling_grows_glacier_and_warming_shrinks_it():
    cool = g.FlowlineGlacier(_synthetic_flowline(temperature_offset_c=-2.0))
    cool.step(300.0)

    warm = g.FlowlineGlacier(_synthetic_flowline(temperature_offset_c=+2.0))
    warm.step(300.0)

    assert cool.glacier_length_km() > warm.glacier_length_km()
    assert cool.terminus_index() is not None
    assert warm.terminus_index() is not None
    assert cool.terminus_index() > warm.terminus_index()


def test_terminus_lags_step_warming_while_snowline_shifts_immediately():
    glacier = g.FlowlineGlacier(_synthetic_flowline(temperature_offset_c=0.0))
    glacier.step(1000.0)
    initial_ela = float(glacier.snowline_m().mean())
    initial_vol = _total_volume(glacier)
    initial_len = glacier.glacier_length_km()

    # Step warming by +3 C: snowline rises immediately, but the glacier retreats gradually
    # across multiple 25-year steps rather than jumping to equilibrium on step 1.
    glacier.step(25.0, temperature_offset_c=+3.0)
    ela_after_25 = float(glacier.snowline_m().mean())
    vol_after_25 = _total_volume(glacier)

    glacier.step(25.0)
    ela_after_50 = float(glacier.snowline_m().mean())
    vol_after_50 = _total_volume(glacier)

    glacier.step(350.0)
    vol_after_400 = _total_volume(glacier)
    len_after_400 = glacier.glacier_length_km()

    assert ela_after_25 > initial_ela + 300.0
    assert ela_after_50 == pytest.approx(ela_after_25)
    assert initial_vol > vol_after_25 > vol_after_50 > vol_after_400
    assert len_after_400 < initial_len


@pytest.mark.skipif(not m.available(), reason="needs the Rust extension")
def test_trace_flowline_from_range_extracts_downhill_valley():
    model = m.MountainRange(n=100, seed=22)
    for _ in range(5):
        model.step(20_000.0)

    flowline = g.trace_flowline_from_range(model)
    assert flowline.bed_m.size >= 5
    assert flowline.bed_m[0] > flowline.bed_m[-1]

    glacier = g.FlowlineGlacier(flowline)
    glacier.step(50.0)
    assert np.all(np.isfinite(glacier.ice_m))


def test_thin_donor_next_to_thick_ice_conserves_volume():
    flowline = _synthetic_flowline(n=10, dx_m=1000.0, precip_m_per_yr=0.0)
    ice_init = np.zeros(10)
    ice_init[2] = 0.01  # thin donor
    ice_init[3] = 400.0  # thick neighbour
    glacier = g.FlowlineGlacier(flowline, ice_m=ice_init)
    start_vol = _total_volume(glacier)

    glacier.step(5.0)

    change = _total_volume(glacier) - start_vol
    budget = glacier.snow_added_m3 - glacier.melted_m3 - glacier.ice_out_m3
    assert change == pytest.approx(budget, rel=1e-9, abs=1e-6)
