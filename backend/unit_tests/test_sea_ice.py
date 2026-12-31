from types import SimpleNamespace

import numpy as np
import pytest

from app.hydroclimate import biomes, climate, sea_ice


def test_annual_sea_ice_balance_and_half_year_threshold():
    freeze = sea_ice.SEAWATER_FREEZING_C
    temperature = np.array([freeze, freeze + 2.5, freeze, freeze - 0.1, -25, -25])
    amplitude = np.array([0, 12, 12, 12, 12, 12])
    ocean = np.array([True, True, True, True, True, False])

    ice = sea_ice.annual_balance(temperature, amplitude, ocean)

    assert ice.seasonal.tolist() == [False, True, True, True, False, False]
    assert ice.perennial.tolist() == [False, False, False, False, True, False]
    assert ice.fraction[[0, 2, 4, 5]].tolist() == pytest.approx([0.0, 0.5619587378, 1.0, 0.0])
    assert (ice.fraction >= sea_ice.POLAR_SEA_ICE_FRACTION).tolist() == [False, False, True, True, True, False]


@pytest.mark.parametrize(
    ("tilt", "perennial_edge", "freezing_edge"),
    [(15.0, 70.625, 66.375), (23.5, 75.375, 64.625), (35.0, None, 62.125)],
)
def test_zonal_edges_with_equilibrium_water(tilt, perennial_edge, freezing_edge):
    # Re-evaluate G5 with a separate mixed layer (#1485).
    latitude = np.arange(0.125, 90.0, 0.25)
    heating = climate.compute_heating_index(latitude, tilt, 1.0)
    sst = climate.compute_ocean_temperature_baseline(heating, len(latitude), 1)[:, 0]
    world = SimpleNamespace(axial_tilt_deg=tilt, solar_multiplier=1.)
    ice = sea_ice.balance_at(world, latitude, sst, np.ones_like(latitude, bool))
    if perennial_edge is None:
        assert not ice.perennial.any()
    else:
        assert latitude[ice.perennial].min() == perennial_edge
    assert latitude[ice.seasonal].min() == freezing_edge


@pytest.mark.parametrize("cooling", [False, True])
def test_current_anomaly_shifts_the_perennial_edge(cooling):
    world = SimpleNamespace(
        axial_tilt_deg=23.5, solar_multiplier=1.0,
        ice_age_period_years=1e6 if cooling else 0.0, elapsed_years=0.5e6,
    )
    latitude = np.array([63.375 if cooling else 75.125])
    heating = climate.compute_heating_index(latitude, world.axial_tilt_deg, world.solar_multiplier)
    baseline = climate.compute_ocean_temperature_baseline(heating, 1, 2) - climate.ice_age_cooling_c(world)
    fields = SimpleNamespace(
        lat_deg=latitude,
        ocean_temperature_c=baseline + np.array([[2.7, -2.7]]),
        is_ocean=np.ones((1, 2), dtype=bool),
    )
    ice = sea_ice.sample(world, fields, np.array([0, 0]), np.array([0, 1]), fields.is_ocean[0])

    assert ice.temperature_c[0] - ice.temperature_c[1] == pytest.approx(5.4)
    assert ice.perennial.tolist() == [False, True]


def test_sample_smooth_interpolates_between_coarse_climate_cells():
    world = SimpleNamespace(
        axial_tilt_deg=23.5, solar_multiplier=1.0,
        ice_age_period_years=0.0, elapsed_years=0.0,
    )
    # 6-row equirectangular grid has cell centers at +75, +45, +15, -15, -45, -75 deg.
    lat_deg = np.array([75.0, 45.0, 15.0, -15.0, -45.0, -75.0])
    sst_rows = np.array([-1.5, 10.5, 25.0, 25.0, 10.5, -1.5])
    fields = SimpleNamespace(
        lat_deg=lat_deg,
        ocean_temperature_c=np.repeat(sst_rows[:, None], 2, axis=1),
        is_ocean=np.ones((6, 2), dtype=bool),
    )
    sample_lats = np.array([85.0, 60.0, 45.0])
    sample_lons = np.array([0.0, 0.0, 0.0])
    smooth = sea_ice.sample_smooth(world, fields, sample_lats, sample_lons, np.ones(3, dtype=bool))

    # Intermediate latitude gets an interpolated temperature rather than snapping to either coarse row.
    assert smooth.temperature_c[0] < smooth.temperature_c[1] < smooth.temperature_c[2]
    assert smooth.perennial_cover[0] == pytest.approx(1.0)
    assert smooth.perennial_cover[2] == pytest.approx(0.0)


def test_perennial_cover_ramps_smoothly_across_perennial_edge():
    lat = np.array([67.5, 68.5, 69.5])
    heating = climate.compute_heating_index(lat, 23.5, 1.0)
    temperature = climate.compute_land_temperature(heating, np.zeros((len(lat), 1)))[:, 0]
    amplitude = biomes.seasonal_temp_amplitude(lat, np.zeros_like(lat), 23.5)
    ice = sea_ice.annual_balance(temperature, amplitude, np.ones_like(lat, dtype=bool))

    assert ice.perennial_cover[0] == 0.0
    assert 0.0 < ice.perennial_cover[1] < 1.0
    assert ice.perennial_cover[2] == 1.0


def test_ice_contrast_increases_melt_and_reduces_ice():
    temperature = np.array([-6.0, -7.0, -8.0])
    amplitude = np.array([10.0, 10.0, 10.0])
    ocean = np.ones(3, dtype=bool)
    normal = sea_ice.annual_balance(temperature, amplitude, ocean)
    high = sea_ice.annual_balance(temperature, amplitude, ocean, ice_contrast=1.25)
    low = sea_ice.annual_balance(temperature, amplitude, ocean, ice_contrast=0.75)
    assert np.all(high.perennial_cover <= normal.perennial_cover)
    assert np.all(normal.perennial_cover <= low.perennial_cover)
    assert np.any(high.perennial_cover < low.perennial_cover)


def test_balance_at_uses_resolved_ocean_radiative_factor():
    from app.world import World

    lat = np.array([75.0])
    sst = np.array([8.5])
    ocean = np.array([True])
    f_legacy = climate.ClimateForcing(
        effective_axial_tilt_deg=23.5,
        pressure_factor=1.0,
        year_factor_land=1.0,
        year_factor_ocean=1.0,
        radiative_factor=1.05,
        spectral_gain=1.0,
        ice_contrast=1.0,
        forcing_convention=2,
        ocean_radiative_factor=0.85,
        year_length_earth_years=1.0,
    )
    f_only_global = climate.ClimateForcing(
        effective_axial_tilt_deg=23.5,
        pressure_factor=1.0,
        year_factor_land=1.0,
        year_factor_ocean=1.0,
        radiative_factor=1.05,
        spectral_gain=1.0,
        ice_contrast=1.0,
        forcing_convention=2,
        ocean_radiative_factor=None,
        year_length_earth_years=1.0,
    )
    w = World(seed=1)
    with_ocean = sea_ice.balance_at(w, lat, sst, ocean, forcing=f_legacy)
    with_global = sea_ice.balance_at(w, lat, sst, ocean, forcing=f_only_global)
    assert with_ocean.temperature_c[0] != pytest.approx(with_global.temperature_c[0])
    assert with_ocean.temperature_c[0] > with_global.temperature_c[0]
    # Grid balance must match point balance at the same latitude and SST under unequal ocean/global factors.
    grid_ocean = sea_ice.climate_grid_balance(w, lat, sst[:, None], ocean[:, None], forcing=f_legacy)
    grid_global = sea_ice.climate_grid_balance(w, lat, sst[:, None], ocean[:, None], forcing=f_only_global)
    assert grid_ocean.temperature_c[0, 0] == pytest.approx(with_ocean.temperature_c[0])
    assert grid_ocean.temperature_c[0, 0] != pytest.approx(grid_global.temperature_c[0, 0])


def test_sea_ice_uses_resolved_ice_melt_gain_over_snow_and_legacy():
    from app.world import World

    lat = np.array([75.0])
    sst = np.array([8.5])
    ocean = np.array([True])
    f_high_ice = climate.ClimateForcing(
        effective_axial_tilt_deg=23.5, pressure_factor=1.0,
        year_factor_land=1.0, year_factor_ocean=1.0,
        radiative_factor=1.0, spectral_gain=1.0, ice_contrast=1.0,
        forcing_convention=3, snow_melt_gain=0.5, ice_melt_gain=1.4,
        year_length_earth_years=1.0,
    )
    f_low_ice = climate.ClimateForcing(
        effective_axial_tilt_deg=23.5, pressure_factor=1.0,
        year_factor_land=1.0, year_factor_ocean=1.0,
        radiative_factor=1.0, spectral_gain=1.0, ice_contrast=1.0,
        forcing_convention=3, snow_melt_gain=1.4, ice_melt_gain=0.5,
        year_length_earth_years=1.0,
    )
    w = World(seed=1)
    hi = sea_ice.balance_at(w, lat, sst, ocean, forcing=f_high_ice)
    lo = sea_ice.balance_at(w, lat, sst, ocean, forcing=f_low_ice)
    g_hi = sea_ice.climate_grid_balance(w, lat, sst[:, None], ocean[:, None], forcing=f_high_ice)
    g_lo = sea_ice.climate_grid_balance(w, lat, sst[:, None], ocean[:, None], forcing=f_low_ice)
    assert hi.perennial_cover[0] < lo.perennial_cover[0]
    assert g_hi.perennial_cover[0, 0] == pytest.approx(hi.perennial_cover[0])
    assert g_lo.perennial_cover[0, 0] == pytest.approx(lo.perennial_cover[0])


def test_annual_balance_p1_parity_and_invalid_year_length():
    from app.hydroclimate import hydrology, ice_sheet
    from app.lithosphere import RHO_ICE, RHO_WATER

    temperature = np.array([-1.5, -5.0, -15.0, 2.0])
    amplitude = np.array([2.0, 8.0, 12.0, 5.0])
    ocean = np.ones(4, dtype=bool)
    default = sea_ice.annual_balance(temperature, amplitude, ocean)
    explicit = sea_ice.annual_balance(temperature, amplitude, ocean, year_length_earth_years=1.0)
    # At freezing SST, growth and loss retain pre-#1290 arithmetic. Seasonal ice persists into thaw.
    ref_freezing = 365.25 * hydrology.seasonal_freezing_degrees(temperature, amplitude, sea_ice.SEAWATER_FREEZING_C)
    ref_thawing = 365.25 * hydrology.seasonal_positive_degrees(temperature, amplitude, 0.0)
    ref_growth = np.sqrt(
        2.0 * ice_sheet.ICE_THERMAL_CONDUCTIVITY_W_M_K * ref_freezing * 86_400.0
        / (RHO_ICE * ice_sheet.ICE_LATENT_HEAT_J_KG)
    )
    ref_surface = ice_sheet.DDF_ICE_MM_WATER_PER_DAY_K * 1e-3 * ref_thawing * RHO_WATER / RHO_ICE * 1.0
    ref_bottom = sea_ice.OCEAN_HEAT_FLUX_W_M2 * ice_sheet.W_M2_TO_M_ICE_PER_YR
    ref_total = ref_surface + ref_bottom
    ref_freezes = ocean & (ref_freezing > 0.0)
    ref_perennial = ref_freezes & (ref_growth > ref_total)
    ref_seasonal = ref_freezes & ~ref_perennial
    ref_winter = hydrology.seasonal_fraction_above(-temperature, amplitude, -sea_ice.SEAWATER_FREEZING_C)
    ref_ratio = ref_growth / ref_total
    warm = 1 - ref_winter
    after_winter = np.maximum(0., ref_growth - ref_bottom * ref_winter)
    share = np.divide(after_winter, ref_surface + ref_bottom * warm, out=np.zeros_like(warm), where=warm > 0)
    duration = np.minimum(ref_winter, ref_growth / ref_bottom) + warm * np.minimum(share, 1.)
    ref_fraction = np.where(ref_perennial, 1.0, np.where(ref_seasonal, duration, 0.0))
    ref_ramp = np.clip((ref_ratio - sea_ice.PERENNIAL_COVER_LOW) / (sea_ice.PERENNIAL_COVER_HIGH - sea_ice.PERENNIAL_COVER_LOW), 0.0, 1.0)
    ref_cover = np.where(ref_freezes, ref_ramp * ref_ramp * (3.0 - 2.0 * ref_ramp), 0.0)
    # Non-vacuity guard: second cell has an interior perennial_cover value.
    assert 0.0 < ref_cover[1] < 1.0
    for got in (default, explicit):
        assert np.array_equal(got.perennial, ref_perennial)
        assert np.array_equal(got.seasonal, ref_seasonal)
        assert np.array_equal(got.fraction, ref_fraction)
        assert np.array_equal(got.perennial_cover, ref_cover)
    for bad in (0.0, -1.0, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="year_length_earth_years"):
            sea_ice.annual_balance(temperature, amplitude, ocean, year_length_earth_years=bad)


def test_annual_balance_threshold_fixture_p1_vs_p4():
    # Codex #1290 review fixture: T = -1.5 C, A = 2 C, contrast = 1.
    # Growth/loss is 0.462/0.448 m at P=1 (perennial) vs 0.925/1.793 m at P=4 (seasonal).
    from app.hydroclimate import hydrology, ice_sheet
    from app.lithosphere import RHO_ICE, RHO_WATER

    temperature = np.array([-1.5])
    amplitude = np.array([2.0])
    ocean = np.array([True])
    p1 = sea_ice.annual_balance(temperature, amplitude, ocean, year_length_earth_years=1.0)
    p4 = sea_ice.annual_balance(temperature, amplitude, ocean, year_length_earth_years=4.0)
    assert p1.perennial.tolist() == [True]
    assert p4.perennial.tolist() == [False]
    assert p4.seasonal.tolist() == [True]

    # Pin the independent physical growth/loss values at P=1 and P=4 (sqrt(P) vs P scaling).
    fdd_yr = 365.25 * hydrology.seasonal_freezing_degrees(temperature, amplitude, sea_ice.SEAWATER_FREEZING_C)
    pdd_yr = 365.25 * hydrology.seasonal_positive_degrees(temperature, amplitude, 0.0)
    g1 = np.sqrt(2.0 * ice_sheet.ICE_THERMAL_CONDUCTIVITY_W_M_K * fdd_yr * 86_400.0 / (RHO_ICE * ice_sheet.ICE_LATENT_HEAT_J_KG))[0]
    s1 = (ice_sheet.DDF_ICE_MM_WATER_PER_DAY_K * 1e-3 * pdd_yr * RHO_WATER / RHO_ICE)[0]
    b1 = sea_ice.OCEAN_HEAT_FLUX_W_M2 * ice_sheet.W_M2_TO_M_ICE_PER_YR
    l1 = s1 + b1
    assert g1 == pytest.approx(0.4623, abs=5e-4)
    assert l1 == pytest.approx(0.4483, abs=5e-4)

    def _ramp(ratio: float) -> float:
        r = np.clip((ratio - sea_ice.PERENNIAL_COVER_LOW) / (sea_ice.PERENNIAL_COVER_HIGH - sea_ice.PERENNIAL_COVER_LOW), 0.0, 1.0)
        return float(r * r * (3.0 - 2.0 * r))

    assert p1.perennial_cover[0] == pytest.approx(_ramp(g1 / l1), abs=1e-12)
    assert p4.perennial_cover[0] == pytest.approx(_ramp((2.0 * g1) / (4.0 * l1)), abs=1e-12)
    # Unclipped interior point of the ramp (P=1.5): catches capping freezing degree-days at P=1.
    p15 = sea_ice.annual_balance(temperature, amplitude, ocean, year_length_earth_years=1.5)
    assert 0.0 < p15.perennial_cover[0] < 1.0
    assert p15.perennial_cover[0] == pytest.approx(_ramp(g1 / (np.sqrt(1.5) * l1)), abs=1e-12)


def test_annual_balance_basal_loss_scales_with_period():
    # Codex #1290 review regression: at T = -2 C, A = 2 C, surface melt is zero, so only
    # basal heat loss competes with Stefan growth. Without scaling bottom_loss_m by P,
    # P = 20 wrongly stays perennial instead of melting out as seasonal ice.
    ice_p1 = sea_ice.annual_balance(np.array([-2.0]), np.array([2.0]), np.array([True]), year_length_earth_years=1.0)
    ice_p20 = sea_ice.annual_balance(np.array([-2.0]), np.array([2.0]), np.array([True]), year_length_earth_years=20.0)
    assert ice_p1.perennial.tolist() == [True]
    assert ice_p20.perennial.tolist() == [False]
    assert ice_p20.seasonal.tolist() == [True]


def test_annual_balance_fixed_swing_scaling_and_monotonicity():
    temperature = np.array([-1.5, -3.0, -6.0, -12.0])
    amplitude = np.full_like(temperature, 6.0)
    ocean = np.ones_like(temperature, dtype=bool)
    periods = [0.1, 0.25, 0.5, 1.0, 2.0, 4.0, 10.0, 20.0]
    first_perennial = None
    prev_perennial = None
    for p in periods:
        ice = sea_ice.annual_balance(temperature, amplitude, ocean, year_length_earth_years=p)
        if first_perennial is None:
            first_perennial = ice.perennial
        if prev_perennial is not None:
            # At fixed seasonal swing, growth ~ sqrt(P) and loss ~ P so perennial ice never grows.
            assert np.all(ice.perennial <= prev_perennial)
        prev_perennial = ice.perennial
    assert not np.array_equal(first_perennial, prev_perennial)


def test_short_year_limit_with_year_factor_ocean():
    from app import planet

    world = SimpleNamespace(
        axial_tilt_deg=23.5, solar_multiplier=1.0,
        year_length_earth_years=0.1, ice_age_period_years=0.0, elapsed_years=0.0,
    )
    amp = float(biomes.seasonal_temp_amplitude(
        np.array([70.0]), np.array([0.0]), 23.5,
        year_factor=planet.year_factor_ocean(world),
    )[0])
    # Away from the -1.8 C seawater freezing threshold: -0.5 C stays ice-free, -4 C is perennial.
    ice = sea_ice.annual_balance(
        np.array([-0.5, -4.0]), np.array([amp, amp]), np.array([True, True]),
        year_length_earth_years=0.1,
    )
    assert ice.perennial.tolist() == [False, True]


def test_perihelion_in_northern_summer_shrinks_northern_perennial_ice():
    from app import planet

    # At 76 N, e = 0.1, SST = +9 C: varpi = 90 deg gives seasonal ice while 270 deg stays perennial.
    lat = np.array([76.])
    sst = np.array([9.0])
    w90 = SimpleNamespace(
        axial_tilt_deg=23.5, solar_multiplier=1.0, eccentricity=0.1,
        perihelion_longitude_deg=90.0, ice_age_period_years=0.0, elapsed_years=0.0,
    )
    w270 = SimpleNamespace(
        axial_tilt_deg=23.5, solar_multiplier=1.0, eccentricity=0.1,
        perihelion_longitude_deg=270.0, ice_age_period_years=0.0, elapsed_years=0.0,
    )
    f90 = climate.ClimateForcing.from_world(w90)
    f270 = climate.ClimateForcing.from_world(w270)
    ice90 = sea_ice.balance_at(w90, lat, sst, np.array([True]), forcing=f90)
    ice270 = sea_ice.balance_at(w270, lat, sst, np.array([True]), forcing=f270)
    assert planet.orbit_season(w90) is not None
    assert ice90.perennial.tolist() == [False]
    assert ice90.seasonal.tolist() == [True]
    assert ice270.perennial.tolist() == [True]


def test_open_water_cools_once_per_orbit_before_stefan_growth():
    from app.hydroclimate import ice_sheet
    from app.lithosphere import RHO_ICE

    sst = sea_ice.SEAWATER_FREEZING_C + np.arange(3.)
    days = sea_ice.growth_degree_days(240., sst)
    np.testing.assert_allclose(days, [240., 120., 0.])
    growth = np.sqrt(2 * ice_sheet.ICE_THERMAL_CONDUCTIVITY_W_M_K * days[1] * 86400 /
                     (RHO_ICE * ice_sheet.ICE_LATENT_HEAT_J_KG))
    assert growth == pytest.approx(.377, abs=.001)
    assert sea_ice.OCEAN_HEAT_FLUX_W_M2 * ice_sheet.W_M2_TO_M_ICE_PER_YR == pytest.approx(.206, abs=.001)
    assert ice_sheet.DDF_ICE_MM_WATER_PER_DAY_K * 30 / RHO_ICE == pytest.approx(.262, abs=.001)
    air = np.full(3, sea_ice.SEAWATER_FREEZING_C - 240 / 365.25)
    wet = np.ones(3, bool)
    short = sea_ice.annual_balance(air, np.zeros(3), wet, sst_c=sst, year_length_earth_years=.75)
    long = sea_ice.annual_balance(air, np.zeros(3), wet, sst_c=sst, year_length_earth_years=1.5)
    assert short.perennial.tolist() == [True, True, True]
    assert long.perennial.tolist() == [True, True, True]


def test_warm_mean_can_freeze_and_extra_ocean_heat_never_extends_the_season():
    sst = np.linspace(-2., 20., 101)
    wet = np.ones_like(sst, bool)
    warm = sea_ice.annual_balance(np.ones_like(sst), np.full_like(sst, 12.), wet, sst_c=sst)
    assert warm.seasonal[0] and warm.fraction[-1] == 0
    assert np.all(np.diff(warm.fraction) <= 0)
    w = SimpleNamespace(axial_tilt_deg=23.5, solar_multiplier=1.)
    grid = sea_ice.climate_grid_balance(w, np.arange(50., 90.), np.tile(sst, (40, 1)), np.tile(wet, (40, 1)))
    for value in (grid.fraction, grid.perennial_cover, grid.perennial.astype(int)):
        assert np.all(np.diff(value, axis=1) <= 0)
        assert np.any(np.diff(value, axis=1) < 0)


def test_air_depression_is_frozen_with_the_climate():
    world = SimpleNamespace(axial_tilt_deg=23.5, solar_multiplier=1., ice_age_period_years=100., elapsed_years=50.)
    forcing = climate.ClimateForcing.from_world(world)
    world.elapsed_years = 0.
    lat = np.arange(45., 90.)
    args = world, lat, np.full_like(lat, 7.), np.ones_like(lat, bool)
    cold = sea_ice.balance_at(*args, forcing=forcing)
    warm = sea_ice.balance_at(*args)
    assert cold.perennial.sum() > warm.perennial.sum()


def test_summer_moderation_exposes_ice_to_thaw_without_changing_freeze_up():
    lat = np.array([72.])
    heating = climate.compute_heating_index(lat, 23.5, 1.)
    air = climate.compute_land_temperature(heating, np.zeros((1, 1)))[:, 0]
    water = climate.compute_ocean_temperature_baseline(heating, 1, 1)[:, 0]
    amp = biomes.seasonal_temp_amplitude(lat, np.zeros_like(lat), 23.5)
    wet = np.ones(1, bool)
    cold_only = sea_ice.annual_balance(air, amp, wet, sst_c=water)
    world = SimpleNamespace(axial_tilt_deg=23.5, solar_multiplier=1.)
    moderated = sea_ice.balance_at(world, lat, water, wet)
    assert cold_only.perennial[0] and moderated.seasonal[0]
    assert sea_ice.summer_offset(0., 10., 1.) == 0
    assert 0 < sea_ice.summer_offset(amp, 10., .1) < sea_ice.summer_offset(amp, 10., 1.)
    assert sea_ice.summer_offset(1., 100., 1.) == .5


def test_native_balance_fixture_with_four_kelvin_depression():
    world = SimpleNamespace(axial_tilt_deg=23.5, solar_multiplier=1., ice_age_period_years=100., elapsed_years=25.)
    lat = np.array([58., 64., 66., 68., 70.])
    ice = sea_ice.balance_at(world, lat, np.full_like(lat, 8.), np.ones_like(lat, bool))
    np.testing.assert_allclose(ice.fraction, [0., .3875922544417839, .5243116346405629, .681978794636468, 1.])
    np.testing.assert_allclose(ice.perennial_cover, [0., 0., 0., .0163998947617093, 1.])


def test_moderated_thaw_reserves_part_of_the_year_even_in_an_all_cold_air_cycle():
    from dataclasses import replace

    world = SimpleNamespace(axial_tilt_deg=23.5, solar_multiplier=1.)
    forcing = replace(climate.ClimateForcing.from_world(world), ice_melt_gain=1.4)
    state = sea_ice.balance_at(world, np.array([76.]), np.array([-1.8]), np.array([True]), forcing=forcing)
    assert state.seasonal[0] and 0 < state.fraction[0] < 1


def test_basal_loss_continuously_limits_almost_year_round_freezing():
    state = sea_ice.annual_balance(np.array([-1.820001, -1.819999]), np.full(2, .02), np.ones(2, bool))
    assert state.seasonal.all()
    np.testing.assert_allclose(state.fraction, .45147, atol=5e-5)


@pytest.mark.parametrize("period", [.1, .25])
def test_short_year_never_recharges_heat_in_a_permanently_cold_sea(period):
    w = SimpleNamespace(axial_tilt_deg=23.5, solar_multiplier=1., year_length_earth_years=period)
    lat = np.array([80.])
    heating = climate.compute_heating_index(lat, 23.5)
    sst = climate.compute_ocean_temperature_baseline(heating, 1, 1)[:, 0]
    assert sst[0] > 4.
    assert sea_ice.balance_at(w, lat, sst, np.ones(1, bool)).perennial[0]
    assert sea_ice.growth_degree_days(240., .2, 30.) == pytest.approx(180.)


def test_delayed_freeze_with_no_surface_thaw_pays_exactly_the_basal_loss():
    world = SimpleNamespace(axial_tilt_deg=2., solar_multiplier=1., year_length_earth_years=10.)
    lat = np.array([64.25])
    sst = climate.compute_ocean_temperature_baseline(climate.compute_heating_index(lat, 2.), 1, 1)[:, 0]
    state = sea_ice.balance_at(world, lat, sst, np.ones(1, bool))
    # Growth 1.06754 m, 2.06072 m basal loss per orbit, summer stays below zero.
    assert state.fraction[0] == pytest.approx(.51804, abs=5e-6)
    assert state.seasonal[0] and state.fraction[0] >= sea_ice.POLAR_SEA_ICE_FRACTION
