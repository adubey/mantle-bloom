"""Production HEALPix seasonal moisture, surface sources and interface transfers (#1111)."""

from dataclasses import fields, replace

import numpy as np
import pytest

from app import planet
from app.hydroclimate import climate_moisture, lfpm
from app.hydroclimate.climate_moisture import (
    AIR_DENSITY_KG_M3,
    DEFAULT_MOISTURE_PARAMS,
    DEFAULT_MOISTURE_LAYERS,
    MoistureSurface,
    SINGLE_LAYER_MOISTURE,
    _project_column_winds,
    _vertical_exchange_rates,
    build_moisture_geometry,
    compute_seasonal_moisture,
)
from app.hydroclimate.climate_wind import SeasonalWindSnapshot, build_wind_geometry
from app.hydroclimate.lfpm_remap import parent_transfer_residual, prolong
from app.hydroclimate.lfpm_transport import outward


@pytest.fixture
def forcing():
    geometry = build_wind_geometry(4, (12, 24), broad_nside=2)
    x, y, z = geometry.grid.world_xyz.T
    ocean = x < 0.0
    surface = MoistureSurface(
        1000 * x, ocean, 24 - 15 * z**2 + 2 * y, 15 - 40 * z**2,
        np.full_like(x, 0.1), np.where(ocean, 0, 0.2),
    )
    winds = tuple(
        SeasonalWindSnapshot(dec, -5 * x, 4 * z, 2 + y, 0.0)
        for dec in (-0.4, 0.4)
    )
    return winds, geometry, surface


def test_moisture_params_match_constrained_earth_calibration():
    expected = {
        "beta0": 3.5,
        "beta_min": 0.35,
        "h0_m": 23822.1,
        "c_adv": 0.8,
        "d_bg": 6679581.0,
        "ld_m": 5109.1,
        "gamma_conv": 2.4565,
        "gamma_sst": 1.9642,
        "ce": 0.00017605,
        "hmix_m": 4059.9,
        "tau_c_s": 649.5,
        "tau_f_s": 885.8,
        "wind_speed_multiplier": 2.4,
    }
    assert {field.name: getattr(DEFAULT_MOISTURE_PARAMS, field.name) for field in fields(
        DEFAULT_MOISTURE_PARAMS
    )} == expected


def test_wind_speed_multiplier_matches_scaled_input_winds(forcing):
    winds, geometry, surface = forcing
    scale = DEFAULT_MOISTURE_PARAMS.wind_speed_multiplier
    scaled_winds = tuple(
        replace(snapshot, u=snapshot.u * scale, v=snapshot.v * scale, u_eff=snapshot.u_eff * scale)
        for snapshot in winds
    )
    production = compute_seasonal_moisture(winds, geometry, surface)
    scaled_input = compute_seasonal_moisture(
        scaled_winds, geometry, surface,
        params=replace(DEFAULT_MOISTURE_PARAMS, wind_speed_multiplier=1.0),
    )
    np.testing.assert_array_equal(production.precipitation_mm, scaled_input.precipitation_mm)


def test_two_seasons_close_water_ledger_and_remap(forcing):
    winds, geometry, surface = forcing
    result = compute_seasonal_moisture(winds, geometry, surface)
    assert result.precipitation_mm.shape == geometry.target_shape
    assert result.interface_residual < 1e-12
    assert result.max_parent_transfer_residual == 0.0
    assert np.all(result.precipitation_mm >= 0)
    assert result.precipitation_mm.max() > 0
    for solution in result.seasons:
        expected_tier = (
            "S3" if solution.relaxation_sweeps else "S1"
        )
        assert solution.solver_tier == expected_tier
        assert solution.closure_iterations > 0
        assert solution.seed_failures == 0
        assert not solution.strict_retry
        water = solution.water
        assert water.relative_ledger_residual < 1e-12
        assert np.all(water.vapor_kg_m2 >= 0)
        assert np.all(water.cloud_kg_m2 >= 0)
        assert solution.layer_states is not None
        for vapor, cloud in solution.layer_states:
            assert np.all(vapor >= 0)
            assert np.all(cloud >= 0)
            assert np.all(cloud / DEFAULT_MOISTURE_PARAMS.tau_f_s >= 0)
        frozen_land = (~surface.is_ocean) & (surface.land_temperature_c < -4)
        assert frozen_land.any()
        assert np.all(water.evaporation_kg_m2_s[frozen_land] == 0.0)
        np.testing.assert_allclose(
            water.effective_precipitation_kg_m2_s,
            (1 - surface.recycling) * water.precipitation_kg_m2_s,
        )
        np.testing.assert_allclose(
            water.vapor_kg_m2, sum(layer[0] for layer in solution.layer_states), rtol=1e-14,
        )
        np.testing.assert_allclose(
            water.cloud_kg_m2, sum(layer[1] for layer in solution.layer_states), rtol=1e-14,
        )
    assert not np.allclose(result.seasons[0].water.cloud_kg_m2, result.seasons[1].water.cloud_kg_m2)
    np.testing.assert_allclose(result.fine_rain_kg_m2_s, np.mean(
        [season.water.effective_precipitation_kg_m2_s for season in result.seasons], axis=0,
    ))
    remap = build_moisture_geometry(geometry.wind_nside, geometry.target_shape)
    np.testing.assert_allclose(
        remap.target_area_fractions @ result.precipitation_mm.ravel(),
        result.fine_rain_kg_m2_s.mean() * (365.25 * 86400), rtol=1e-12,
    )


def test_single_layer_comparison_path_remains_conservative(forcing):
    winds, geometry, surface = forcing
    result = compute_seasonal_moisture(*forcing, layers=SINGLE_LAYER_MOISTURE)
    assert result.precipitation_mm.shape == geometry.target_shape
    assert result.interface_residual < 1e-12
    assert len(result.seasons) == len(winds)
    for solution in result.seasons:
        assert solution.water.relative_ledger_residual < 1e-12
        assert solution.water.vapor_kg_m2.shape == surface.is_ocean.shape


def test_column_wind_projection_and_interlayer_transfer_are_conservative(forcing):
    _winds, wind_geometry, _surface = forcing
    geometry = build_moisture_geometry(wind_geometry.wind_nside, wind_geometry.target_shape)
    n = geometry.coarse.npix
    u = -5 * geometry.coarse.world_xyz[:, 0]
    v = 4 * geometry.coarse.world_xyz[:, 2]
    lower_mass = DEFAULT_MOISTURE_LAYERS.lower_air_mass_fraction * AIR_DENSITY_KG_M3 * DEFAULT_MOISTURE_PARAMS.hmix_m
    upper_mass = (1 - DEFAULT_MOISTURE_LAYERS.lower_air_mass_fraction) * AIR_DENSITY_KG_M3 * DEFAULT_MOISTURE_PARAMS.hmix_m
    lower_rates = geometry.transport.rates(
        u * DEFAULT_MOISTURE_LAYERS.lower_wind_scale,
        v * DEFAULT_MOISTURE_LAYERS.lower_wind_scale, np.full(n, 100_000.0),
    )
    upper_rates = geometry.transport.rates(
        u * DEFAULT_MOISTURE_LAYERS.upper_wind_scale,
        v * DEFAULT_MOISTURE_LAYERS.upper_wind_scale, np.full(n, 100_000.0),
    )
    lower_rates, upper_rates, upward = _project_column_winds(
        lower_rates, upper_rates, geometry, lower_mass, upper_mass,
    )
    faces = geometry.transport.adv_indices
    lower_flux = lower_mass * (lower_rates[faces, 0] - lower_rates[faces, 1])
    upper_flux = upper_mass * (upper_rates[faces, 0] - upper_rates[faces, 1])
    column_residual = outward(n, geometry.transport.pairs[faces], lower_flux + upper_flux)
    column_scale = max(float(np.max(np.abs(outward(
        n, geometry.transport.pairs[faces], lower_flux,
    )))), 1e-30)
    assert np.max(np.abs(column_residual)) / column_scale < 1e-8
    np.testing.assert_allclose(
        outward(n, geometry.transport.pairs[faces], lower_flux), -upward, atol=1e-12,
    )

    vertical = _vertical_exchange_rates(
        upward, lower_mass, upper_mass, DEFAULT_MOISTURE_LAYERS.shallow_mixing_time_s,
    )
    assert np.all(vertical >= 0)
    np.testing.assert_allclose(vertical[:, 2], np.maximum(upward, 0.0) / lower_mass)
    np.testing.assert_allclose(vertical[:, 3], np.maximum(-upward, 0.0) / upper_mass)
    low_water = np.linspace(0.0, 3.0, n)
    high_water = np.linspace(3.0, 0.0, n)
    flux_low_to_high = vertical[:, 0] * low_water
    flux_high_to_low = vertical[:, 1] * high_water
    lower_tendency = flux_high_to_low - flux_low_to_high
    upper_tendency = flux_low_to_high - flux_high_to_low
    np.testing.assert_allclose(lower_tendency + upper_tendency, 0.0, atol=1e-14)


def test_all_dry_zero_tilt_has_zero_rain(forcing):
    winds, geometry, surface = forcing
    dry_surface = replace(surface, is_ocean=np.zeros_like(surface.is_ocean),
                          land_water_fraction=np.zeros_like(surface.land_water_fraction))
    result = compute_seasonal_moisture((replace(winds[0], declination_rad=0.0),), geometry, dry_surface)
    assert len(result.seasons) == 1
    assert result.interface_residual == 0.0
    np.testing.assert_array_equal(result.precipitation_mm, 0.0)


@pytest.mark.parametrize(("parent_nside", "child_count"), [(64, 4), (32, 16)])
def test_inverse_beta_prolongation_conserves_each_parent(parent_nside, child_count):
    parent_count = 12 * parent_nside**2
    rain = np.linspace(0.0, 3e-4, parent_count)
    beta = np.tile(np.arange(1.0, child_count + 1.0), parent_count)
    fine = prolong(rain, beta)
    child_nside = parent_nside * int(np.sqrt(child_count))
    assert fine.size == 12 * child_nside**2
    children = fine.reshape(parent_count, child_count)
    assert np.all(np.diff(children[1:], axis=1) < 0.0)
    np.testing.assert_array_equal(children[0], 0.0)
    np.testing.assert_allclose(children.mean(axis=1), rain, rtol=1e-15, atol=0.0)
    assert parent_transfer_residual(rain, fine) < 1e-15


def test_high_resolution_wind_uses_conservative_nside_32_moisture_parents():
    # The target grid must resolve the fine wind pixels for the overlap sampler.
    geometry = build_moisture_geometry(128, (128, 256))
    assert geometry.fine.nside == 128
    assert geometry.coarse.nside == 32
    fine = np.arange(geometry.fine.npix, dtype=float)
    restricted = geometry.restrict(fine)
    np.testing.assert_allclose(restricted, fine.reshape(geometry.coarse.npix, 16).mean(axis=1))


# --- Issue #1287: the moisture column follows the world's atmosphere ---


def test_earth_atmosphere_leaves_the_moisture_solve_bit_identical(forcing):
    winds, geometry, surface = forcing
    earth = planet.hydrostatic_atmosphere(1.01325, 9.81)
    np.testing.assert_array_equal(
        compute_seasonal_moisture(winds, geometry, surface, atmosphere=earth).precipitation_mm,
        compute_seasonal_moisture(winds, geometry, surface).precipitation_mm,
    )


@pytest.mark.parametrize("layers", [DEFAULT_MOISTURE_LAYERS, SINGLE_LAYER_MOISTURE])
@pytest.mark.parametrize("pressure_bar, gravity", [(0.05, 9.81), (10.0, 1.962), (2.0, 29.43)])
def test_off_earth_moisture_solve_closes_its_ledger(forcing, pressure_bar, gravity, layers):
    winds, geometry, surface = forcing
    atmosphere = planet.hydrostatic_atmosphere(pressure_bar, gravity)
    result = compute_seasonal_moisture(winds, geometry, surface, atmosphere=atmosphere, layers=layers)
    assert result.interface_residual < 1e-12
    for solution in result.seasons:
        assert solution.water.relative_ledger_residual < 1e-8
        assert np.all(solution.water.vapor_kg_m2 >= 0) and np.all(solution.water.cloud_kg_m2 >= 0)
        assert np.all(solution.water.evaporation_kg_m2_s >= 0)


def test_off_earth_forcing_uses_the_atmosphere_column_and_density(forcing, monkeypatch):
    winds, geometry, surface = forcing
    atmosphere = planet.hydrostatic_atmosphere(1.01325, 1.962)
    calls = []

    def capture(_n, _pairs, _rates, _beta, _tau_c, _tau_f, fields, cloud_saturation, _closure, **_kwargs):
        calls.append((fields, cloud_saturation))
        raise StopIteration

    monkeypatch.setattr(climate_moisture, "_solve_humidity_closure", capture)
    for chosen in (None, atmosphere):
        with pytest.raises(StopIteration):
            compute_seasonal_moisture(
                winds[:1], geometry, surface, atmosphere=chosen, layers=SINGLE_LAYER_MOISTURE,
            )
    (earth, _), (light, light_cloud) = calls
    hmix = DEFAULT_MOISTURE_PARAMS.hmix_m
    ratio = atmosphere.density_kg_m3 * hmix / atmosphere.active_mass_kg_m2(hmix)
    np.testing.assert_allclose(light["evap_rate_s"], earth["evap_rate_s"] * ratio, rtol=1e-12)
    np.testing.assert_allclose(
        light["saturation_kg_m2"] / earth["saturation_kg_m2"],
        atmosphere.active_mass_kg_m2(hmix) / (1.2 * hmix), rtol=1e-12,
    )
    assert np.all(light_cloud > 0)


@pytest.mark.parametrize("layers", [DEFAULT_MOISTURE_LAYERS, SINGLE_LAYER_MOISTURE])
@pytest.mark.parametrize("pressure_bar", [0.05, 1.01325])
def test_frozen_world_keeps_cloud_saturation_positive(forcing, pressure_bar, layers):
    winds, geometry, surface = forcing
    frozen = replace(surface, sst_c=np.full_like(surface.sst_c, -250.0),
                     land_temperature_c=np.full_like(surface.land_temperature_c, -250.0))
    result = compute_seasonal_moisture(
        winds, geometry, frozen, layers=layers,
        atmosphere=planet.hydrostatic_atmosphere(pressure_bar, 9.81),
    )
    np.testing.assert_allclose(result.precipitation_mm, 0.0, atol=1e-9)


def test_cloud_floor_leaves_positive_earth_columns_unchanged():
    column = np.array([0.0, 1e-30, 12.0])
    np.testing.assert_array_equal(
        climate_moisture._positive_cloud_saturation(column, None), [1e-12, 1e-30, 12.0],
    )


def test_columns_colder_than_absolute_zero_are_dry_rather_than_invalid():
    temps = np.array([-400.0, -276.0, -200.5, 15.0])
    column = climate_moisture._column_saturation(temps, 4059.9, None)
    np.testing.assert_array_equal(column[:3], 0.0)
    assert column[3] == lfpm.saturation_column(15.0, 4059.9)
    for broken in (np.nan, np.inf, -np.inf):
        with pytest.raises(ValueError, match="temp_c"):
            climate_moisture._column_saturation(np.array([broken]), 4059.9, None)
    # Off Earth the column must fit under the Earth scale height (#1287).
    planet.hydrostatic_atmosphere(2.0, 9.81).active_mass_kg_m2(climate_moisture.DEFAULT_MOISTURE_PARAMS.hmix_m)


def test_layered_source_splits_by_air_mass_and_feeds_only_the_lower_layer(forcing, monkeypatch):
    winds, geometry, surface = forcing
    atmosphere = planet.hydrostatic_atmosphere(1.01325, 1.962)
    calls = []

    def capture(_n, _pairs, _rates, _beta, _tau_c, _tau_f, fields, cloud_saturation, _closure, **_kwargs):
        calls.append((fields, cloud_saturation))
        raise StopIteration

    monkeypatch.setattr(climate_moisture, "_solve_humidity_closure", capture)
    for layers in (SINGLE_LAYER_MOISTURE, DEFAULT_MOISTURE_LAYERS):
        with pytest.raises(StopIteration):
            compute_seasonal_moisture(
                winds[:1], geometry, surface, atmosphere=atmosphere, layers=layers,
            )
    (single, single_cloud), (layered, layered_cloud) = calls
    n = len(single["evap_rate_s"])
    lower = DEFAULT_MOISTURE_LAYERS.lower_air_mass_fraction
    np.testing.assert_allclose(layered["evap_rate_s"][:n], single["evap_rate_s"] / lower, rtol=1e-12)
    np.testing.assert_array_equal(layered["evap_rate_s"][n:], 0.0)
    for part, total in ((layered["saturation_kg_m2"], single["saturation_kg_m2"]),
                        (layered_cloud, single_cloud)):
        np.testing.assert_allclose(part[:n], total * lower, rtol=1e-12)
        np.testing.assert_allclose(part[n:], total * (1 - lower), rtol=1e-12)


def test_uniform_air_mass_scaling_cancels_from_the_layer_transport(forcing):
    _winds, wind_geometry, _surface = forcing
    geometry = build_moisture_geometry(wind_geometry.wind_nside, wind_geometry.target_shape)
    n = geometry.coarse.npix
    u = -5 * geometry.coarse.world_xyz[:, 0]
    v = 4 * geometry.coarse.world_xyz[:, 2]
    rates = [geometry.transport.rates(u * s, v * s, np.full(n, 100_000.0)) for s in (0.5, 1.5)]
    results = []
    for scale in (1.0, 7.0):
        masses = 2000.0 * scale, 2800.0 * scale
        # The projection writes into the rates it is given.
        low, high, upward = _project_column_winds(*(r.copy() for r in rates), geometry, *masses)
        results.append((low, high, _vertical_exchange_rates(upward, *masses, 1e5)))
    for base, scaled in zip(*results, strict=True):
        np.testing.assert_allclose(scaled, base, rtol=1e-7, atol=1e-15)


def test_evaporation_rate_does_not_change_with_pressure_at_fixed_gravity(forcing, monkeypatch):
    # Density and column mass both follow pressure, so CE rho U / M cancels (#1287).
    winds, geometry, surface = forcing
    rates = []

    def capture(_n, _pairs, _rates, _beta, _tau_c, _tau_f, fields, _cloud, _closure, **_kwargs):
        rates.append(fields["evap_rate_s"])
        raise StopIteration

    monkeypatch.setattr(climate_moisture, "_solve_humidity_closure", capture)
    for pressure_bar in (1.01325, 0.05, 10.0):
        with pytest.raises(StopIteration):
            compute_seasonal_moisture(
                winds[:1], geometry, surface, layers=SINGLE_LAYER_MOISTURE,
                atmosphere=planet.hydrostatic_atmosphere(pressure_bar, 9.81),
            )
    assert np.any(rates[0] > 0)
    for other in rates[1:]:
        np.testing.assert_allclose(other, rates[0], rtol=1e-12)


def test_native_column_wind_projection_only_corrects_advective_faces():
    # Removing the mean flux leaves opposite flows on the first edge and
    # only diffusion on the second. The third edge carries diffusion alone.
    pairs = np.array([[0, 1], [1, 2], [0, 2]], dtype=np.int64)
    low = np.array([[2., 1.], [5., 4.], [3., 3.]])
    high = np.array([[6., 3.], [7., 6.], [2., 2.]])
    upward = climate_moisture._rust.project_column_winds_rs(
        3, pairs, np.array([0, 1], dtype=np.int64), low, high, 1., 1.,
    )
    np.testing.assert_allclose(low, [[1., 2.], [4., 4.], [3., 3.]])
    np.testing.assert_allclose(high, [[4., 3.], [6., 6.], [2., 2.]])
    np.testing.assert_allclose(upward, [1., -1., 0.], atol=1e-14)


@pytest.mark.parametrize("indices", [[0, 0], [-1], [3]])
def test_native_column_wind_rejects_bad_face_indices_without_changing_rates(indices):
    pairs = np.array([[0, 1], [1, 2], [0, 2]], dtype=np.int64)
    low, high = np.ones((3, 2)), np.full((3, 2), 2.)
    with pytest.raises(ValueError, match="face index"):
        climate_moisture._rust.project_column_winds_rs(
            3, pairs, np.array(indices, dtype=np.int64), low, high, 1., 1.,
        )
    np.testing.assert_array_equal(low, 1.)
    np.testing.assert_array_equal(high, 2.)


def test_one_thread_runs_both_seasons_inline_in_order(forcing, monkeypatch):
    monkeypatch.setattr(climate_moisture.compute_threads, "SEASON_WORKERS", 2)
    parallel = compute_seasonal_moisture(*forcing)
    monkeypatch.setattr(climate_moisture.compute_threads, "SEASON_WORKERS", 1)
    monkeypatch.setattr(climate_moisture, "ThreadPoolExecutor", lambda **kwargs: pytest.fail("unexpected pool"))
    serial = compute_seasonal_moisture(*forcing)
    np.testing.assert_array_equal(serial.precipitation_mm, parallel.precipitation_mm)
    for a, b in zip(serial.seasons, parallel.seasons, strict=True):
        np.testing.assert_array_equal(a.water.vapor_kg_m2, b.water.vapor_kg_m2)


def test_smoothed_divergence_preserves_constant_and_reduces_polar_seam_noise():
    """Two-pass neighbour smoothing reduces raw flux divergence seam jumps (#1097)."""
    geom = climate_moisture.build_moisture_geometry(32, (90, 180))
    coarse = geom.coarse
    nbrs = coarse.neighbours

    # Constant field stays exact.
    const = np.full(coarse.npix, 1.5e-6)
    smoothed = climate_moisture._smooth_divergence(const, nbrs)
    np.testing.assert_allclose(smoothed, const, rtol=0.0, atol=1e-18)

    # Synthetic face-boundary step is attenuated by the production helper.
    face = np.arange(coarse.npix) // (coarse.nside ** 2)
    raw = np.where(face == 0, 1.0e-6, 0.0)
    s = climate_moisture._smooth_divergence(raw, nbrs)
    src = np.repeat(np.arange(coarse.npix), nbrs.shape[1])
    dst = nbrs.ravel()
    ok = (dst >= 0) & (dst > src)
    a, b = src[ok], dst[ok]
    cross = face[a] != face[b]
    assert np.abs(s[a] - s[b])[cross].max() < 0.6 * np.abs(raw[a] - raw[b])[cross].max()


def test_area_remap_matches_python_reference_and_caches_across_radii():
    """Rust area_remap_rs matches the equal-area COO reference and caches by angular grid (#1546)."""
    from scipy.sparse import coo_matrix
    from app import healpix_grid
    from app.hydroclimate import lfpm_remap

    hp = healpix_grid.build(8, planet_radius_m=6371000.0)
    hp_big = healpix_grid.build(8, planet_radius_m=9000000.0)
    shape = (36, 72)
    samples = 8

    rows, cols = shape
    sine_edges = np.sin(np.linspace(np.pi / 2, -np.pi / 2, rows + 1))
    delta = sine_edges[:-1] - sine_edges[1:]
    ref_frac = np.repeat(delta / (2 * cols), cols)
    offsets = (np.arange(samples) + 0.5) / samples
    lon_sub = -np.pi + (np.arange(cols)[:, None] + offsets) * (2 * np.pi / cols)
    lat_sub = np.arcsin(sine_edges[:-1, None] - delta[:, None] * offsets)
    lat = np.broadcast_to(lat_sub[:, None, :, None], (rows, cols, samples, samples))
    lon = np.broadcast_to(lon_sub[None, :, None, :], lat.shape)
    src = hp.ang2pix(lon.ravel(), lat.ravel())
    weights = np.repeat(delta / (2 * cols * samples**2), cols * samples**2)
    ref_mat = coo_matrix(
        (weights, (np.repeat(np.arange(rows * cols), samples**2), src)),
        shape=(rows * cols, hp.npix),
    ).tocsr()
    shares = np.asarray(ref_mat.sum(axis=0)).ravel()
    ref_mat.data /= shares[ref_mat.indices] * hp.npix

    lfpm_remap._area_remap_cached.cache_clear()
    mat, frac = lfpm_remap.area_remap(hp, shape, samples=samples)
    mat_big, frac_big = lfpm_remap.area_remap(hp_big, shape, samples=samples)

    assert mat is mat_big
    assert frac is frac_big
    assert mat.has_sorted_indices
    assert mat.nnz == ref_mat.nnz
    assert abs(mat - ref_mat).max() < 1e-16
    np.testing.assert_allclose(frac, ref_frac, rtol=0.0, atol=1e-16)
    np.testing.assert_allclose(np.asarray(mat.sum(axis=0)).ravel(), 1.0 / hp.npix, rtol=1e-14)
    assert not mat.data.flags.writeable
    assert not frac.flags.writeable

    with pytest.raises(ValueError, match="Increase overlap sampling"):
        lfpm_remap.area_remap(hp, (2, 4), samples=1)


def test_build_moisture_geometry_normalizes_cache_keys():
    """Default, positional, and keyword radius calls share one cache entry (#1546)."""
    build_moisture_geometry.cache_clear()
    g_default = build_moisture_geometry(4, (12, 24))
    g_pos = build_moisture_geometry(4, (12, 24), 6371000.0)
    g_kw = build_moisture_geometry(4, (12, 24), planet_radius_m=6371000.0)
    assert g_default is g_pos is g_kw
    info = build_moisture_geometry.cache_info()
    assert info.misses == 1
    assert info.hits == 2
