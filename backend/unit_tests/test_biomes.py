import numpy as np
import pytest

from app.hydroclimate import biomes

_UPLAND_ELEVATION = np.array([1000.0])
_UPLAND_SLOPE = np.array([0.01])


def _koppen(t, p, lat=0.0, cont=0.0, tilt=biomes.DEFAULT_AXIAL_TILT_DEG):
    arr = lambda v: np.array([float(v)])
    i = int(biomes.classify_koppen(arr(t), arr(p), arr(lat), arr(cont), tilt)[0])
    return biomes.KOPPEN_CODES[i]


def _classify(temp, precip, is_ocean, lat=0.0, elevation=1000.0, slope=0.01, **kw):
    shape = np.shape(temp)
    return biomes.classify_biomes(
        np.asarray(temp, dtype=float),
        np.asarray(precip, dtype=float),
        np.full(shape, float(elevation)) if np.ndim(elevation) == 0 else np.asarray(elevation, dtype=float),
        np.full(shape, float(slope)) if np.ndim(slope) == 0 else np.asarray(slope, dtype=float),
        np.asarray(is_ocean),
        lat_deg=np.full(shape, float(lat)) if np.ndim(lat) == 0 else np.asarray(lat, dtype=float),
        **kw,
    )


# --- Köppen land classification --------------------------------------------------------


def test_classify_koppen_main_classes_reachable():
    # One representative (temperature, precipitation, latitude, continentality) per Köppen
    # main class -- confirms A/B/C/D/E are all reachable.
    assert _koppen(26, 2200, lat=-3, cont=0.3)[0] == "A"
    assert _koppen(25, 20, lat=22, cont=0.6)[0] == "B"
    assert _koppen(11, 900, lat=48, cont=0.1)[0] == "C"
    assert _koppen(-4, 400, lat=60, cont=0.9)[0] == "D"
    assert _koppen(-25, 180, lat=75, cont=0.6)[0] == "E"


def test_classify_koppen_desert_vs_steppe_and_hot_vs_cold():
    assert _koppen(25, 20, lat=22, cont=0.6) == "BWh"
    assert _koppen(25, 320, lat=18, cont=0.4) in ("BSh", "BWh")
    assert _koppen(7, 90, lat=44, cont=1.0) == "BWk"


def test_classify_koppen_tropical_rainforest_needs_no_dry_month():
    assert _koppen(26, 2400, lat=-2, cont=0.2) == "Af"
    # Same warmth, far less rain, strong dry season -> savanna, not rainforest.
    assert _koppen(27, 900, lat=14, cont=0.3) == "Aw"


def test_classify_koppen_ice_cap_uses_the_glacier_threshold_region():
    # A cell whose warmest month stays below freezing is an ice cap.
    assert _koppen(-30, 150, lat=80, cont=0.5) == "EF"
    # Warmest month above 0 but below 10 -> tundra.
    assert _koppen(-8, 250, lat=72, cont=0.3) == "ET"


def test_classify_koppen_tilt_zero_world_has_no_seasonal_subtypes():
    # With no axial tilt there is no seasonal temperature swing, so `s` (dry-summer) and `w`
    # (dry-winter) subtypes and the `d` extreme-winter third letter can never occur.
    rng = np.random.default_rng(0)
    lat = rng.uniform(-85, 85, 4000)
    t = 28 - 0.55 * np.abs(lat) + rng.normal(0, 4, lat.shape)
    p = rng.uniform(20, 3000, lat.shape)
    cont = rng.uniform(0, 1, lat.shape)
    ids = biomes.classify_koppen(t, p, lat, cont, axial_tilt_deg=0.0)
    codes = {biomes.KOPPEN_CODES[i] for i in np.unique(ids)}
    # No temperate/continental dry-summer or dry-winter subtypes, and no `d` (extreme cold
    # winter) third letter -- all of those need a seasonal temperature cycle.
    assert not any(c[0] in ("C", "D") and c[1] in ("s", "w") for c in codes)
    assert not any(c[0] in ("C", "D") and c.endswith("d") for c in codes)


def test_classify_koppen_mediterranean_appears_for_a_maritime_subtropical_world():
    # Warm dry-summer subtropical, near a coast (low continentality), modest precipitation.
    assert _koppen(16, 500, lat=38, cont=0.15) in ("Csa", "Csb")


# --- Pelagic ocean classification -----------------------------------------------------


def test_classify_pelagic_realm_from_sst():
    lat = np.array([15.0, 40.0, 55.0, 75.0])
    sst = np.array([27.0, 15.0, 6.0, -1.5])
    dist = np.full(4, 1.0)  # far from land
    ids = biomes.classify_pelagic(sst, lat, dist)
    names = [biomes.BIOME_NAMES[i] for i in ids]
    assert names == [
        "Tropical Open Ocean",
        "Temperate Open Ocean",
        "Cold-Temperate Open Ocean",
        "Polar Ocean",
    ]


def test_pelagic_sea_ice_uses_the_same_flag_in_hard_and_soft_classifiers():
    sst = np.array([5.0, -5.0])
    latitude = np.array([70.0, 70.0])
    covered = np.array([True, False])
    hard = biomes.classify_pelagic(sst, latitude, has_sea_ice=covered)
    soft = biomes.classify_pelagic_soft(sst, latitude, has_sea_ice=covered)
    assert hard.tolist() == [biomes.POLAR_SEA_ICE, biomes.pelagic_index("Polar Ocean")]
    assert soft[biomes.POLAR_SEA_ICE].tolist() == [1.0, 0.0]


def test_classify_pelagic_shelf_vs_open_ocean():
    sst = np.array([26.0, 26.0])
    lat = np.array([20.0, 20.0])
    dist = np.array([biomes.SHELF_RANGE_RAD * 0.5, biomes.SHELF_RANGE_RAD * 3.0])
    ids = biomes.classify_pelagic(sst, lat, dist)
    assert biomes.BIOME_NAMES[ids[0]] == "Tropical Coastal Waters"
    assert biomes.BIOME_NAMES[ids[1]] in ("Tropical Open Ocean", "Subtropical Gyre", "Equatorial Divergence")


def test_classify_pelagic_equatorial_divergence_band():
    ids = biomes.classify_pelagic(np.array([27.0]), np.array([2.0]), np.array([1.0]))
    assert biomes.BIOME_NAMES[int(ids[0])] == "Equatorial Divergence"


def test_pelagic_shelf_keeps_fixed_physical_width_across_planet_radii():
    from app import planet

    radii = (
        0.5 * planet.EARTH_RADIUS_KM,
        planet.EARTH_RADIUS_KM,
        2.0 * planet.EARTH_RADIUS_KM,
    )
    for radius_km in radii:
        sst = np.array([26.0, 26.0])
        lat = np.array([20.0, 20.0])
        # 150 km and 300 km from the coast, expressed as angular distance at this radius.
        dist = np.array([150.0 / radius_km, 300.0 / radius_km])
        ids = biomes.classify_pelagic(sst, lat, dist, planet_radius_km=radius_km)
        assert biomes.BIOME_NAMES[int(ids[0])] == "Tropical Coastal Waters"
        assert biomes.BIOME_NAMES[int(ids[1])] != "Tropical Coastal Waters"
        soft = biomes.classify_pelagic_soft(sst, lat, dist, planet_radius_km=radius_km)
        coastal = biomes.pelagic_index("Tropical Coastal Waters")
        assert soft[coastal, 0] > 0.5 > soft[coastal, 1]


# --- classify_biomes: land/ocean split ----------------------------------------------


def test_classify_biomes_ocean_wins_regardless_of_temperature_and_precipitation():
    result = _classify([30.0], [3000.0], [True], lat=0.0, elevation=-5000.0)
    assert int(result[0]) in biomes.OCEAN_IDS


def test_classify_biomes_land_cell_is_a_koppen_class():
    result = _classify([10.0], [800.0], [False], lat=48.0)
    assert int(result[0]) not in biomes.OCEAN_IDS
    assert 0 <= int(result[0]) < len(biomes.KOPPEN_CODES)


def test_classify_biomes_matches_shape_of_inputs():
    temp = np.zeros((5, 7))
    precip = np.full((5, 7), 800.0)
    is_ocean = np.zeros((5, 7), dtype=bool)
    result = _classify(temp, precip, is_ocean, lat=np.full((5, 7), 40.0))
    assert result.shape == (5, 7)


def test_classify_biomes_covers_a_broad_climate_sweep():
    temps = np.linspace(-35.0, 35.0, 50)
    precips = np.linspace(0.0, 4000.0, 50)
    lats = np.linspace(-80.0, 80.0, 50)
    t, p = np.meshgrid(temps, precips)
    lat = np.repeat(lats[:, None], 50, axis=1)
    result = biomes.classify_koppen(t, p, lat, np.full_like(t, 0.5))
    # At least half of all 31 Köppen classes should show up in a sweep this wide.
    assert len(np.unique(result)) >= len(biomes.KOPPEN_CODES) // 2


def test_biome_colors_index_aligned_with_biome_names():
    assert len(biomes.BIOME_COLORS) == len(biomes.BIOME_NAMES)
    assert biomes.BIOME_COLORS.shape == (len(biomes.BIOME_NAMES), 3)
    assert biomes.BIOME_COLORS.dtype == np.uint8


def test_ocean_ids_are_exactly_the_pelagic_classes():
    assert biomes.OCEAN_IDS == frozenset(range(len(biomes.KOPPEN_CODES), len(biomes.BIOME_NAMES)))
    assert len(biomes.OCEAN_IDS) == len(biomes.PELAGIC_NAMES)


# --- classify_wetland (unchanged -- still used by geology.py) ------------------------


def test_classify_wetland_requires_flat_low_land():
    temp = np.array([25.0])
    precip = np.array([2500.0])
    is_ocean = np.array([False])
    is_wetland, is_carboniferous = biomes.classify_wetland(temp, precip, np.array([10.0]), np.array([0.05]), is_ocean)
    assert not is_wetland[0] and not is_carboniferous[0]

    is_wetland, is_carboniferous = biomes.classify_wetland(temp, precip, np.array([10.0]), np.array([0.0001]), is_ocean)
    assert is_carboniferous[0] and not is_wetland[0]


def test_classify_wetland_cooler_flat_low_land_is_plain_wetland_not_carboniferous():
    is_wetland, is_carboniferous = biomes.classify_wetland(
        np.array([10.0]), np.array([1500.0]), np.array([5.0]), np.array([0.0001]), np.array([False])
    )
    assert is_wetland[0] and not is_carboniferous[0]


def test_classify_wetland_excludes_ocean():
    is_wetland, is_carboniferous = biomes.classify_wetland(
        np.array([25.0]), np.array([2500.0]), np.array([-5.0]), np.array([0.0001]), np.array([True])
    )
    assert not is_wetland[0] and not is_carboniferous[0]


# --- biome_relative_shade_factor ---------------------------------------------------


def test_biome_relative_shade_factor_matches_shape_of_biome_ids():
    biome_ids = np.array([biomes.TUNDRA, biomes.TUNDRA, biomes.POLAR_SEA_ICE])
    elevation = np.array([100.0, 2000.0, -500.0])
    assert biomes.biome_relative_shade_factor(biome_ids, elevation).shape == (3,)


def test_biome_relative_shade_factor_stays_within_the_amplitude_bounds():
    biome_ids = np.full(4, biomes.TUNDRA)
    elevation = np.array([100.0, 2000.0, 900.0, 50.0])
    result = biomes.biome_relative_shade_factor(biome_ids, elevation)
    assert np.all(result >= biomes.BIOME_SHADE_MIN - 1e-9)
    assert np.all(result <= biomes.BIOME_SHADE_MAX + 1e-9)


def test_biome_relative_shade_factor_spans_the_full_range_and_is_continuous():
    n = 300
    biome_ids = np.full(n, biomes.koppen_index("BSk"))
    elevation = np.linspace(0.0, 1000.0, n)
    result = biomes.biome_relative_shade_factor(biome_ids, elevation)
    assert result.min() == pytest.approx(biomes.BIOME_SHADE_MIN)
    assert result.max() == pytest.approx(biomes.BIOME_SHADE_MAX)
    assert len(np.unique(result)) == n
    assert np.all(np.diff(result) > 0)


def test_biome_relative_shade_factor_gives_equal_elevation_equal_shade():
    # Two big flat plateaus (many exactly-equal values) plus one peak. Cells that share an
    # elevation must share a shade -- no tie-break by array position (the horizontal-banding bug).
    biome_ids = np.full(201, biomes.koppen_index("BWh"))
    elevation = np.concatenate([np.full(100, 200.0), np.full(100, 201.0), [9000.0]])
    result = biomes.biome_relative_shade_factor(biome_ids, elevation)
    assert len(np.unique(result[:100])) == 1
    assert len(np.unique(result[100:200])) == 1
    assert result[0] < result[100] < result[200]


def test_biome_relative_shade_factor_ranks_are_relative_to_each_class_separately():
    n = 60
    biome_ids = np.concatenate([np.full(n, biomes.koppen_index("Af")), np.full(n, biomes.TUNDRA)])
    elevation = np.concatenate([np.linspace(0.0, 10.0, n), np.linspace(0.0, 3000.0, n)])
    result = biomes.biome_relative_shade_factor(biome_ids, elevation)
    for segment in (result[:n], result[n:]):
        assert segment.min() == pytest.approx(biomes.BIOME_SHADE_MIN)
        assert segment.max() == pytest.approx(biomes.BIOME_SHADE_MAX)


# --- grid_slope (unchanged) --------------------------------------------------------


def test_grid_slope_is_zero_on_a_flat_grid():
    lat_deg = np.array([30.0, 0.0, -30.0])
    assert np.all(biomes.grid_slope(np.full((3, 4), 500.0), lat_deg) == 0.0)


def test_grid_slope_matches_a_known_north_south_step():
    lat_deg = np.array([30.0, 0.0, -30.0])
    elevation_m = np.zeros((3, 4))
    elevation_m[1, :] = 1000.0
    slope = biomes.grid_slope(elevation_m, lat_deg)
    dlat_km = (np.pi / 3) * biomes.PLANET_RADIUS_KM
    assert np.allclose(slope[1, :], 1000.0 / (dlat_km * 1000.0))


# --- smooth_biome_field -----------------------------------------------------------


def _uniform_grid(shape, temp, precip, elevation=1000.0, slope=0.01, is_ocean=False):
    return dict(
        temperature_c=np.full(shape, float(temp)),
        precipitation_mm=np.full(shape, float(precip)),
        elevation_m=np.full(shape, float(elevation)),
        slope=np.full(shape, float(slope)),
        is_ocean=np.full(shape, bool(is_ocean)),
    )


_SMOOTH_LAT = 9.0  # tropical, so precipitation contrast alone drives distinct classes (Af/Aw/BS)


def _smooth(d, lat=_SMOOTH_LAT):
    shape = d["temperature_c"].shape
    return biomes.smooth_biome_field(
        d["temperature_c"], d["precipitation_mm"], d["elevation_m"], d["slope"], d["is_ocean"],
        lat_deg=np.full(shape, float(lat)),
    )


def _raw(d, lat=_SMOOTH_LAT):
    # Mirror smooth_biome_field's own continentality/coast-distance derivation so a noop
    # comparison isolates the vote pass, not the geometry inputs.
    shape = d["temperature_c"].shape
    return biomes.classify_biomes(
        d["temperature_c"], d["precipitation_mm"], d["elevation_m"], d["slope"], d["is_ocean"],
        lat_deg=np.full(shape, float(lat)),
        continentality=biomes.grid_continentality(d["is_ocean"]),
        dist_to_land_rad=biomes.grid_dist_to_land_rad(d["is_ocean"]),
    )


def test_smooth_biome_field_rejects_a_flat_array():
    with pytest.raises(ValueError):
        biomes.smooth_biome_field(
            np.zeros(16), np.full(16, 750.0), np.full(16, 1000.0), np.zeros(16), np.zeros(16, dtype=bool),
            lat_deg=np.zeros(16),
        )


def test_smooth_biome_field_preserves_shape():
    d = _uniform_grid((5, 8), 25.0, 1500.0)
    assert _smooth(d).shape == (5, 8)


def test_smooth_biome_field_is_a_noop_on_a_spatially_uniform_climate():
    d = _uniform_grid((6, 9), 25.0, 1500.0)
    assert np.array_equal(_smooth(d), _raw(d))


def test_smooth_biome_field_outvotes_a_lone_speckle():
    d = _uniform_grid((7, 7), 25.0, 1800.0)
    d["precipitation_mm"][3, 3] = 200.0  # one cell shoved into a much drier class
    raw = _raw(d)
    assert raw[3, 3] != raw[0, 0]
    smoothed = _smooth(d)
    assert smoothed[3, 3] == smoothed[0, 0]


def test_smooth_biome_field_leaves_a_clean_two_class_interface_in_place():
    d = _uniform_grid((8, 8), 25.0, 2400.0)
    d["precipitation_mm"][:, 4:] = 500.0
    raw = _raw(d)
    assert np.array_equal(_smooth(d), raw)


def test_smooth_biome_field_keeps_a_small_solid_region():
    d = _uniform_grid((7, 7), 25.0, 2400.0)
    d["precipitation_mm"][2:5, 2:5] = 400.0
    smoothed = _smooth(d)
    assert len(np.unique(smoothed[2:5, 2:5])) == 1
    assert smoothed[2, 2] != smoothed[0, 0]


def test_seasonal_temp_amplitude_relief_boost():
    lat = np.array([10.0, 45.0, 45.0, 45.0, 45.0])
    cont = np.array([0.0, 0.5, 0.5, 0.5, 0.5])
    base = biomes.seasonal_temp_amplitude(lat, cont, 23.5)
    relief = np.array([3000.0, -500.0, 0.0, 2000.0, 20_000.0])
    boosted = biomes.seasonal_temp_amplitude(lat, cont, 23.5, relief_m=relief)
    assert boosted[1] == base[1] and boosted[2] == base[2]  # at/below sea level: no boost
    assert boosted[3] > base[3] and boosted[0] > base[0]
    assert boosted[4] - base[4] == pytest.approx(biomes._SEASON_RELIEF_MAX_C)  # saturates
    # No tilt, no seasons -- relief included.
    assert np.all(biomes.seasonal_temp_amplitude(lat, cont, 0.0, relief_m=relief) == 0.0)


def test_seasonal_temp_amplitude_scales_with_pressure_and_year_factors():
    lat = np.array([0.0, 30.0, 60.0])
    cont = np.array([0.0, 0.5, 1.0])
    base = biomes.seasonal_temp_amplitude(lat, cont, 23.5)
    pressure = biomes.seasonal_temp_amplitude(lat, cont, 23.5, pressure_factor=2.0)
    year = biomes.seasonal_temp_amplitude(lat, cont, 23.5, year_factor=0.5)
    both = biomes.seasonal_temp_amplitude(lat, cont, 23.5, pressure_factor=2.0, year_factor=0.5)
    np.testing.assert_allclose(pressure, 2.0 * base)
    np.testing.assert_allclose(year, 0.5 * base)
    np.testing.assert_allclose(both, base)


def test_orbital_seasonal_amplitude_parity_symmetry_and_equator():
    from app import planet

    lats = np.array([-60.0, -30.0, -0.5, 0.0, 0.5, 30.0, 60.0])
    cont = np.array([0.0, 0.5, 1.0, 1.0, 1.0, 0.5, 0.0])
    base = biomes.seasonal_temp_amplitude(lats, cont, 23.5)
    zero_e = biomes.seasonal_temp_amplitude(
        lats, cont, 23.5, orbit=planet.OrbitSeason(eccentricity=0.0, perihelion_sin_mean=1.0)
    )
    assert np.array_equal(base, zero_e)

    from types import SimpleNamespace

    # Exact circular non-Earth operation order (Codex #1290 regression: -89.5, tilt=15, P=2 bar).
    pf_2bar = float(planet.pressure_factor(SimpleNamespace(atmosphere_pressure_bar=2.0)))
    got_non_earth = float(biomes.seasonal_temp_amplitude(
        np.array([-89.5]), np.array([0.0]), 15.0, pressure_factor=pf_2bar, year_factor=1.0,
    )[0])
    tf_15 = float(np.clip(15.0 / 23.5, 0.0, 1.7))
    ref_non_earth = tf_15 * float(np.minimum(
        biomes._SEASON_LAT_AMPLITUDE_C * (89.5 / 90.0) ** biomes._SEASON_LAT_EXPONENT,
        biomes._SEASON_MAX_AMPLITUDE_C,
    )) * (pf_2bar * 1.0)
    assert got_non_earth == ref_non_earth

    # 0-D scalar latitude support (circular and eccentric) + scalar lat with vector cont.
    s_circ = biomes.seasonal_temp_amplitude(np.array(45.0), np.array(0.0), 23.5)
    s_ecc = biomes.seasonal_temp_amplitude(
        np.array(45.0), np.array(0.0), 23.5, orbit=planet.OrbitSeason(eccentricity=0.1, perihelion_sin_mean=1.0),
    )
    assert float(s_circ) == pytest.approx(6.294956071760825, rel=1e-12)
    assert float(s_ecc) > float(s_circ)
    sv = biomes.seasonal_temp_amplitude(
        np.array(45.0), np.array([0.0, 1.0]), 23.5,
        orbit=planet.OrbitSeason(eccentricity=0.1, perihelion_sin_mean=1.0),
    )
    assert sv.shape == (2,)
    assert sv[1] > sv[0]

    # 0-D relief and expanding relief broadcast cleanly on circular and eccentric orbits.
    r0_circ = biomes.seasonal_temp_amplitude(np.array([23.0, 45.0]), np.array([0.0, 1.0]), 23.5, relief_m=np.array(500.0))
    r0_ecc = biomes.seasonal_temp_amplitude(
        np.array([23.0, 45.0]), np.array([0.0, 1.0]), 23.5, relief_m=np.array(500.0),
        orbit=planet.OrbitSeason(eccentricity=0.1, perihelion_sin_mean=1.0),
    )
    assert r0_circ.shape == (2,) and r0_ecc.shape == (2,)
    rexp_circ = biomes.seasonal_temp_amplitude(np.array([[23.0], [45.0]]), 0.5, 23.5, relief_m=np.array([0.0, 1000.0]))
    rexp_ecc = biomes.seasonal_temp_amplitude(
        np.array([[23.0], [45.0]]), 0.5, 23.5, relief_m=np.array([0.0, 1000.0]),
        orbit=planet.OrbitSeason(eccentricity=0.1, perihelion_sin_mean=1.0),
    )
    assert rexp_circ.shape == (2, 2) and rexp_ecc.shape == (2, 2)

    # Array-valued max_amplitude_c broadcasts cleanly.
    cap_bc = planet.compose_orbital_amplitude(
        np.array([1.0]), np.array([1.0]), np.array([0.5]), 1.0, np.array([1.0, 2.0]),
    )
    np.testing.assert_allclose(cap_bc, [1.0, np.sqrt(3.0)], rtol=1e-12)

    # Symmetry at perihelion longitude 0 and 180 (sin == 0).
    sym = biomes.seasonal_temp_amplitude(
        np.array([-45.0, 45.0]), np.array([0.5, 0.5]), 23.5,
        orbit=planet.OrbitSeason(eccentricity=0.1, perihelion_sin_mean=0.0),
    )
    np.testing.assert_allclose(sym[0], sym[1], rtol=1e-12)

    # Continuity across the equator (including inland 8 C offset).
    eps = 1e-4
    orb = planet.OrbitSeason(eccentricity=0.1, perihelion_sin_mean=1.0)
    eq_pair = biomes.seasonal_temp_amplitude(np.array([-eps, eps]), np.array([1.0, 1.0]), 23.5, orbit=orb)
    assert abs(eq_pair[1] - eq_pair[0]) < 1e-3

    # e -> 0 approaches tilt-only baseline continuously at equator.
    tiny = biomes.seasonal_temp_amplitude(
        np.array([0.0]), np.array([1.0]), 23.5,
        orbit=planet.OrbitSeason(eccentricity=1e-8, perihelion_sin_mean=1.0),
    )
    assert tiny[0] == pytest.approx(biomes.seasonal_temp_amplitude(np.array([0.0]), np.array([1.0]), 23.5)[0], abs=1e-6)


def test_orbital_seasonal_amplitude_ns_asymmetry_crossover_and_tilt0():
    from app import planet

    # At varpi = 90 deg, N grows and S shrinks until cancellation, then grows again.
    lat = np.array([-30.0, 30.0])
    a0 = biomes.seasonal_temp_amplitude(lat, np.zeros(2), 5.0)
    a_small = biomes.seasonal_temp_amplitude(
        lat, np.zeros(2), 5.0, orbit=planet.OrbitSeason(eccentricity=0.05, perihelion_sin_mean=1.0)
    )
    assert a_small[1] > a0[1]
    assert a_small[0] < a0[0]

    # Crossover check at low tilt: minimum equals sqrt(1 - corr^2) * A_obl, phase flips 270 -> 90.
    from app.hydroclimate import insolation

    lat_s = np.array([-45.0])
    qbar_s, corr_s = insolation.orbital_amplitude_inputs(lat_s, 1.0)
    a_obl_s = float(biomes.seasonal_temp_amplitude(lat_s, np.zeros(1), 1.0)[0])
    a_ecc_per_e = float(biomes._SEASON_ECCENTRIC_KAPPA_C_PER_W_M2 * 2.0 * qbar_s[0])
    e_cross = (-float(corr_s[0]) * a_obl_s) / a_ecc_per_e
    a_cross = float(biomes.seasonal_temp_amplitude(
        lat_s, np.zeros(1), 1.0, orbit=planet.OrbitSeason(eccentricity=e_cross, perihelion_sin_mean=1.0)
    )[0])
    expected_min = float(np.sqrt(1.0 - corr_s[0] ** 2) * a_obl_s)
    # Near exact cancellation of a_obl^2 - (corr*a_obl)^2 ~ 1e-15, compare with absolute tol.
    assert a_cross == pytest.approx(expected_min, abs=1e-9)
    phase_before = float(planet.seasonal_warm_phase_deg(corr_s[0], a_obl_s, a_ecc_per_e * (0.5 * e_cross), 90.0))
    phase_after = float(planet.seasonal_warm_phase_deg(corr_s[0], a_obl_s, a_ecc_per_e * (1.5 * e_cross), 90.0))
    assert phase_before == pytest.approx(270.0, abs=1e-6)
    assert phase_after == pytest.approx(90.0, abs=1e-6)

    # Tilt 0: A == A_ecc in both hemispheres.
    tilt0_lats = np.array([-45.0, 45.0])
    qbar_0, _corr_0 = insolation.orbital_amplitude_inputs(tilt0_lats, 0.0)
    expected_ecc_0 = biomes._SEASON_ECCENTRIC_KAPPA_C_PER_W_M2 * 2.0 * 0.1 * qbar_0
    tilt0 = biomes.seasonal_temp_amplitude(
        tilt0_lats, np.zeros(2), 0.0,
        orbit=planet.OrbitSeason(eccentricity=0.1, perihelion_sin_mean=1.0),
    )
    np.testing.assert_allclose(tilt0, expected_ecc_0, rtol=1e-12)

    # Broadcasting: (2, 1) latitudes with (1, 3) continentality works at e > 0.
    b_amp = biomes.seasonal_temp_amplitude(
        np.array([[-30.0], [30.0]]), np.array([[0.0, 0.5, 1.0]]), 23.5,
        orbit=planet.OrbitSeason(eccentricity=0.1, perihelion_sin_mean=1.0),
    )
    assert b_amp.shape == (2, 3)


def test_orbital_season_cap_and_forwarding():
    from app import planet

    orb = planet.OrbitSeason(eccentricity=0.2, perihelion_sin_mean=1.0)
    lats = np.array([-89.5, -45.0, 0.0, 45.0, 89.5])
    cont = np.ones_like(lats)
    pf, yf = 1.571, 1.001
    amp = biomes.seasonal_temp_amplitude(lats, cont, 40.0, pressure_factor=pf, year_factor=yf, orbit=orb)
    tf = np.clip(40.0 / 23.5, 0.0, 1.7)
    cap = max(float(tf), 1.0) * 33.0 * pf * yf
    assert np.all(np.isfinite(amp))
    assert np.all(amp >= 0.0)
    assert np.all(amp <= cap + 1e-12)

    # Forwarding smoke test: pick a warm-threshold tilt=0 cell where e=0.2 changes Köppen output.
    h, w = 8, 12
    temp = np.full((h, w), 8.0)
    precip = np.full((h, w), 600.0)
    elev = np.zeros((h, w))
    slope = np.zeros((h, w))
    is_ocean = np.zeros((h, w), dtype=bool)
    lat_1d = np.linspace(30.0, -30.0, h)
    lat_2d = np.broadcast_to(lat_1d[:, None], (h, w))
    k_base = biomes.classify_koppen(temp, precip, lat_2d, axial_tilt_deg=0.0)
    k_ids = biomes.classify_koppen(temp, precip, lat_2d, axial_tilt_deg=0.0, orbit=orb)
    k_soft_base = biomes.classify_koppen_soft(temp, precip, lat_2d, axial_tilt_deg=0.0)
    k_soft = biomes.classify_koppen_soft(temp, precip, lat_2d, axial_tilt_deg=0.0, orbit=orb)
    b_ids = biomes.classify_biomes(temp, precip, elev, slope, is_ocean, lat_deg=lat_2d, axial_tilt_deg=0.0, orbit=orb)
    b_soft = biomes.classify_biomes_soft(temp, precip, is_ocean, lat_deg=lat_2d, axial_tilt_deg=0.0, orbit=orb)
    s_priv = biomes._smooth_biome_classify(temp, precip, elev, slope, is_ocean, 0.0, lat_1d, 0.0, None, orbit=orb)
    s_base = biomes.smooth_biome_field(temp, precip, elev, slope, is_ocean, lat_deg=lat_1d, axial_tilt_deg=0.0)
    s_ids = biomes.smooth_biome_field(temp, precip, elev, slope, is_ocean, lat_deg=lat_1d, axial_tilt_deg=0.0, orbit=orb)
    s_blend_base = biomes.smooth_biome_field_blend(temp, precip, elev, slope, is_ocean, lat_deg=lat_1d, axial_tilt_deg=0.0)
    s_blend = biomes.smooth_biome_field_blend(temp, precip, elev, slope, is_ocean, lat_deg=lat_1d, axial_tilt_deg=0.0, orbit=orb)
    assert not np.array_equal(k_ids, k_base)
    assert not np.allclose(k_soft, k_soft_base)
    assert not np.array_equal(s_ids, s_base)
    assert not np.allclose(s_blend[1], s_blend_base[1])
    # Verify smooth_biome_field_blend's winner share comes from orbit-aware soft weights.
    blend_soft = biomes.classify_biomes_soft(
        temp, precip, is_ocean, lat_deg=lat_2d, axial_tilt_deg=0.0,
        continentality=biomes.grid_continentality(is_ocean),
        dist_to_land_rad=biomes.grid_dist_to_land_rad(is_ocean),
        orbit=orb,
    )
    win_w = np.take_along_axis(blend_soft, s_ids[None, ...], axis=0)[0]
    ru_w = np.take_along_axis(blend_soft, s_blend[2][None, ...], axis=0)[0]
    expected_share = np.clip(win_w / np.maximum(win_w + ru_w, 1e-9), biomes.MIN_DOMINANT_SHARE, 1.0)
    np.testing.assert_allclose(s_blend[1], expected_share, rtol=1e-12)
    np.testing.assert_array_equal(b_ids, k_ids)
    np.testing.assert_allclose(b_soft, k_soft)
    np.testing.assert_array_equal(s_ids, s_priv[0])
    np.testing.assert_array_equal(s_blend[0], s_priv[0])


def test_orbital_amplitude_memory_stays_bounded():
    import tracemalloc
    from app import planet

    h, w = 1024, 2048
    lats = np.broadcast_to(np.linspace(-89.5, 89.5, h)[:, None], (h, w))
    cont = np.zeros((h, w), dtype=float)
    orb = planet.OrbitSeason(eccentricity=0.1, perihelion_sin_mean=1.0)
    tracemalloc.start()
    amp = biomes.seasonal_temp_amplitude(lats, cont, 23.5, orbit=orb)
    _cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    one_array = h * w * 8
    assert amp.shape == (h, w)
    assert peak < 6 * one_array

    # Non-zonal float64 and float32 grids also stay strictly below 6 full arrays via chunking.
    for dtype in (np.float64, np.float32):
        nz_lats = np.linspace(-89.5, 89.5, h * w, dtype=dtype).reshape(h, w)
        tracemalloc.start()
        nz_amp = biomes.seasonal_temp_amplitude(nz_lats, cont, 23.5, orbit=orb)
        _cur, nz_peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        assert nz_amp.shape == (h, w)
        assert nz_peak < 6 * one_array

    # Numerical check of chunk boundaries (127, 128, last row) with varying continentality.
    nz_lats = np.linspace(-89.5, 89.5, h * w).reshape(h, w)
    nz_cont = np.linspace(0.0, 1.0, h)[:, None] * np.linspace(0.5, 1.0, w)[None, :]
    chunked = biomes.seasonal_temp_amplitude(nz_lats, nz_cont, 23.5, orbit=orb)
    for row_idx in (0, 127, 128, h - 1):
        ref = biomes.seasonal_temp_amplitude(nz_lats[row_idx], nz_cont[row_idx], 23.5, orbit=orb)
        np.testing.assert_allclose(chunked[row_idx], ref, rtol=1e-12, atol=1e-12)
