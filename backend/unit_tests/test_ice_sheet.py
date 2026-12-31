import numpy as np
import pytest
from scipy.sparse import csr_matrix
from scipy.spatial import cKDTree

from app import lithosphere
from app.elevation_lines import PLANET_RADIUS_KM
from app.hydroclimate import climate as climate_mod, hydrology, ice_sheet

_R_M = PLANET_RADIUS_KM * 1000.0


def _lattice(spacing_km, half_km, kind="square"):
    """A flat patch of nodes near (lat 0, lon 0): positions, (x, y) in metres, cell area."""
    m = int(half_km / spacing_km) + 2
    g = np.arange(-m, m + 1, dtype=float)
    x, y = (a.ravel() for a in np.meshgrid(g, g))
    cell = spacing_km**2
    if kind == "hex":
        x = x + 0.5 * (y % 2)
        y = y * np.sqrt(3.0) / 2.0
        cell *= np.sqrt(3.0) / 2.0
    x, y = x * spacing_km * 1e3, y * spacing_km * 1e3
    points = np.stack([np.ones_like(x), x / _R_M, y / _R_M], axis=1)
    points /= np.linalg.norm(points, axis=1)[:, None]
    return points, x, y, cell * 1e6


def _neighbors(points):
    return cKDTree(points).query(points, hydrology.FLOW_NEIGHBOR_COUNT + 1)[1][:, 1:]


def _cold(n, precipitation=500.0, temperature=-30.0, amplitude=0.0):
    return ice_sheet.SurfaceClimate(
        np.broadcast_to(np.asarray(precipitation, dtype=float), (n,)).copy(),
        np.broadcast_to(np.asarray(temperature, dtype=float), (n,)).copy(),
        np.broadcast_to(np.asarray(amplitude, dtype=float), (n,)).copy(),
        np.broadcast_to(np.asarray(temperature, dtype=float), (n,)) < hydrology.FREEZE_POINT_C,
    )


@pytest.mark.parametrize("preset", ["approx-root-loose", "approx-pred", "approx-pred-tight", "approx-pred-v2"])
def test_approximate_march_closes_the_ledger_on_each_substep(preset):
    # A drift in one predictor handoff can cancel out in the full-step budget (#1263).
    points, x, y, cell = _lattice(140.0, 900.0, "hex")
    neighbors = _neighbors(points)
    n = len(points)
    radius = np.hypot(x, y)
    bed = np.where(radius < 420e3, 900.0, -350.0)
    depth = np.where(radius < 260e3, 750.0, 0.0)
    temp = np.where(radius < 500e3, -15.0, 5.0)
    climate = _cold(n, precipitation=550.0, temperature=temp, amplitude=10.0)
    cost = ice_sheet.march_cost(preset)
    hints = None
    predictor = {}
    for _ in range(3):
        depth, _, ice = ice_sheet.step_ice(
            points, neighbors, np.full(n, cell), bed, np.zeros(n), 0.0, depth, climate,
            np.full(n, 15.0), bed < -200.0, 500.0, margin_hint_m=hints, cost=cost,
            predictor_state=predictor,
        )
        hints = ice_sheet.margin_hints(n, ice.bodies)
        assert abs(ice.ledger.residual_m3) <= 1e-11 * max(ice.ledger.closing_m3, 1.0)


def _continent(spacing_km=125.0, land_radius_km=900.0, half_km=1300.0, ocean_floor=-3000.0):
    points, x, y, cell = _lattice(spacing_km, half_km)
    r = np.hypot(x, y)
    elevation = np.where(r <= land_radius_km * 1e3, 500.0, ocean_floor)
    return points, r, elevation, np.full(len(points), cell)


def _step(points, area, elevation, depth, climate, years, sea_level=0.0, is_ocean=None):
    n = len(points)
    if is_ocean is None:
        is_ocean = elevation <= sea_level
    return ice_sheet.step_ice(
        points, _neighbors(points), area, elevation, np.zeros(n), sea_level, depth, climate, np.zeros(n), is_ocean,
        years,
    )


def test_bare_snow_on_ocean_inside_glacier_domain_is_not_booked():
    points, r, elevation, area = _continent(ocean_floor=-10.0)
    ocean = elevation <= 0.0
    climate = _cold(len(points), temperature=np.where(r < 400e3, -20.0, 2.0), amplitude=10.0)
    _, _, ice = _step(points, area, elevation, np.zeros(len(points)), climate, 1000.0, is_ocean=ocean)
    assert np.any(ocean[ice.bodies[0].domain_nodes])
    assert np.any(climate.rates(np.zeros(len(points)))[0][ocean] > 0.0)
    assert np.all(ice.bare_snowmelt_depth_m[ocean] == 0.0)
    assert np.dot(ice.bare_snowmelt_depth_m, area) == pytest.approx(ice.ledger.snow_melted_m3)


def _graded_climate(r, precipitation=300.0, inner_km=500.0):
    """Cold inside `inner_km`, warming outward past freezing, with a 10 C seasonal swing."""
    temperature = -25.0 + 30.0 * np.clip(r / (inner_km * 1e3), 0.0, 2.0) - 15.0
    return _cold(len(r), precipitation, temperature, 10.0)


def test_volume_contract_closes_per_body_and_across_the_world():
    points, r, elevation, area = _continent()
    climate = _graded_climate(r)
    depth = np.zeros(len(points))
    for _ in range(3):
        opening = float(np.dot(depth, area))
        depth, melt, ice = _step(points, area, elevation, depth, climate, 1e6)
        ledger = ice.ledger
        scale = max(ledger.accumulation_m3, ledger.closing_m3, 1.0)
        assert ledger.opening_m3 == pytest.approx(opening)
        assert abs(ledger.residual_m3) < 1e-9 * scale
        assert ledger.closing_m3 == pytest.approx(float(np.dot(depth, area)))
        for body in ice.bodies:
            assert abs(body.residual_m3) < 1e-9 * max(body.accumulation_m3, body.closing_m3, 1.0)
        # Ice is never created: closing <= opening + accumulation.
        assert ledger.closing_m3 <= ledger.opening_m3 + ledger.accumulation_m3 + 1e-9 * scale
        # Every booked sink reaches the water or the ocean: melt (with snow on bare ground) as
        # meltwater at its node, calving unrouted.
        assert float(np.dot(melt, area)) == pytest.approx(ledger.meltwater_m3, rel=1e-9, abs=1.0)
        bare_snowmelt = ice.bare_snowmelt_depth_m
        assert np.all((bare_snowmelt >= 0.0) & (bare_snowmelt <= melt))
        assert np.dot(bare_snowmelt, area) == pytest.approx(ledger.snow_melted_m3)
        ice_release = ice.ice_release_depth_m
        # Rust keeps each source in its own array; their sum can differ by a few ulps
        # from the combined accumulation while preserving the D8 source budget (#1019).
        np.testing.assert_allclose(melt, ice_release + bare_snowmelt, rtol=2e-15, atol=1e-12)
        assert np.dot(ice_release, area) == pytest.approx(ledger.meltwater_m3 - ledger.snow_melted_m3)
        assert np.dot(ice.surface_melt_depth_m, area) == pytest.approx(ledger.surface_melt_m3)
        assert np.all(ice.surface_melt_depth_m <= ice_release)
        assert float(ice.calved_m3.sum()) == pytest.approx(ledger.calved_m3)
    assert ledger.closing_m3 > 0.0


def _steady_state(points, area, elevation, climate, years=1e6, start=None, steps=4):
    """Settle the ice toward its balance. Physical rates (RFC 0015 D1, #789) respond in kyr,
    so Myr steps reach the steady sheet; the old 1e10 yr steps predate physical units."""
    depth = np.zeros(len(points)) if start is None else start
    for _ in range(steps):
        depth, _, ice = _step(points, area, elevation, depth, climate, years)
    return depth, ice


def test_more_snowfall_on_the_same_positive_balance_area_builds_a_bigger_sheet():
    # Snow-covered and melt-free inside 500 km, strong summer melt outside it: the positive-
    # balance area is the same disc whatever the snowfall. Twice the snow must still give a
    # larger sheet that reaches further out (accumulation magnitude, not just its sign).
    # Physical ice (RFC 0015 D1, #789) responds in kyr and pins at its margin within a few
    # of them, so the magnitude is read on one short step from bare ground, in the explicit
    # regime where the new volume is the opening balance times the step.
    points, r, elevation, area = _continent(land_radius_km=1100.0, half_km=1500.0)
    inside = r <= 500e3
    temperature = np.where(inside, -40.0, 8.0)

    def run(precipitation):
        climate = ice_sheet.SurfaceClimate(np.full(len(r), precipitation), temperature, np.full(len(r), 5.0), inside)
        depth, _, ice = _step(points, area, elevation, np.zeros(len(r)), climate, 500.0)
        return float(np.dot(depth, area)), np.count_nonzero(depth >= hydrology.GLACIER_VISIBLE_DEPTH_M), ice

    v1, n1, ice1 = run(300.0)
    v2, n2, ice2 = run(600.0)
    assert not any(b.saturated for b in ice1.bodies + ice2.bodies)
    assert v2 == pytest.approx(2.0 * v1, rel=0.02)
    assert n2 > n1


def test_backward_euler_converges_to_zero_balance_for_long_steps_and_to_explicit_for_short_ones():
    points, r, elevation, area = _continent(land_radius_km=1100.0, half_km=1500.0)
    climate = _graded_climate(r, inner_km=600.0)
    depth, ice = _steady_state(points, area, elevation, climate, years=1e6, steps=3)
    ledger = ice.ledger
    # dt * B = closing - opening, so with dt = 10 Gyr the balance is ~zero next to snowfall.
    assert not any(b.saturated for b in ice.bodies)
    assert abs(ledger.accumulation_m3 - ledger.surface_melt_m3 - ledger.basal_melt_m3) < 0.01 * ledger.accumulation_m3

    # Short steps from a growing sheet follow the explicit balance at the current extent:
    # one 200 yr step moves the opening balance (accumulation minus melt at the opening ice)
    # times the step. Physical ice (RFC 0015 D1, #789) responds in kyr, so Myr steps no
    # longer read as explicit.
    growing, _, _ = _step(points, area, elevation, np.zeros(len(points)), climate, 2e3)
    acc, sm, bm = climate.rates(growing)
    explicit_m3_per_yr = float(np.dot(acc - sm - bm, area)) / 1e6
    new, _, _ = _step(points, area, elevation, growing, climate, 200.0)
    rate_m3_per_yr = (float(np.dot(new, area)) - float(np.dot(growing, area))) / 200.0
    assert rate_m3_per_yr == pytest.approx(explicit_m3_per_yr, rel=0.05)


def test_height_mass_balance_feedback_gives_two_stable_sheets():
    # A high plateau whose bare surface melts more than it gets snow (a 1 C summer above
    # freezing), but whose surface under ~1 km of ice is cold enough to keep all its snow.
    # Bare, it stays bare; covered, it keeps a sheet (Weertman 1961).
    points, r, elevation, area = _continent(land_radius_km=1000.0, half_km=1400.0)
    elevation = np.where(elevation > 0.0, 2000.0, elevation)
    n = len(points)
    climate = ice_sheet.SurfaceClimate(np.full(n, 1000.0), np.full(n, -2.0), np.full(n, 8.0), np.ones(n, dtype=bool))
    bare, _ = _steady_state(points, area, elevation, climate, years=2e5, steps=3)
    assert bare.max() == 0.0
    start = np.where(elevation > 0.0, 1500.0, 0.0)
    covered, ice = _steady_state(points, area, elevation, climate, years=2e5, start=start, steps=3)
    assert float(np.dot(covered, area)) > 0.2 * float(np.dot(start, area))

    # Under fixed climate the chosen root moves continuously from the previous extent: a
    # short step barely moves the margin.
    margin = ice.bodies[0].margin_m
    _, _, ice = _step(points, area, elevation, covered, climate, 1e5)
    assert abs(ice.bodies[0].margin_m - margin) < 125e3


def test_grounded_ice_matches_the_ice_load_classification_and_flows_below_sea_level():
    # Land with a 150 m deep shelf around it: thick ice pushes its grounding line onto the shelf.
    points, r, elevation, area = _continent(land_radius_km=500.0)
    elevation = np.where((elevation < 0.0) & (r < 800e3), -150.0, elevation)
    start = np.where(r < 500e3, 2500.0, 0.0)
    # Physical ice (RFC 0015 D1, #789) advances the grounding line in kyr; a Myr step would
    # pile the interior past the depth guard and flatten the surface the test reads.
    depth, _, ice = _step(points, area, elevation, start, _cold(len(points)), 2e3)
    loaded = lithosphere.grounded_ice_load_kg_m2(depth, elevation, 0.0, elevation <= 0.0) > 0.0
    assert np.array_equal(depth > 0.0, loaded)
    shelf = (elevation < 0.0) & (depth > 0.0)
    assert np.any(shelf)
    neighbors = _neighbors(points)
    surface = elevation + depth
    assert np.all(np.max(np.abs(surface[neighbors[shelf]] - surface[shelf][:, None]), axis=1) > 0.0)
    assert np.any(ice.balance_flux_m3_per_yr[shelf] > 0.0)


def test_a_saturated_marine_body_calves_rather_than_melting():
    # An island in ocean too deep to ground on, too small to hold its ice: the excess calves at
    # its marine margin and is never meltwater.
    points, r, elevation, area = _continent(land_radius_km=200.0, half_km=600.0, ocean_floor=-5000.0)
    start = np.where(r <= 200e3, 4000.0, 0.0)
    depth, melt, ice = _step(points, area, elevation, start, _cold(len(points)), 1e6)
    assert ice.ledger.calved_m3 > 0.0
    assert ice.ledger.overflow_m3 == 0.0
    ledger = ice.ledger
    assert float(np.dot(melt, area)) == pytest.approx(ledger.meltwater_m3)
    # #355 step 5: the hydrology handoff is a yearly liquid-water rate. Calving leaves
    # directly for the ocean, even when it occurs in the same step as melt.
    routed_melt_m3 = hydrology.meltwater_m3_per_yr(melt, area, 1e6).sum() * 1e6
    assert routed_melt_m3 == pytest.approx(ledger.meltwater_m3 * lithosphere.RHO_ICE / lithosphere.RHO_WATER)
    assert routed_melt_m3 < ledger.meltwater_m3 + ledger.calved_m3
    assert ice.bodies[0].saturated


def test_snow_in_an_enclosed_pit_below_sea_level_stays_as_ice():
    # #552: a pit below sea level that no seawater reaches is dry land to the ice. Thin ice
    # in it used to count as afloat and calve to an ocean it never crossed the land to reach.
    # It stays, as grounded ice, and the ledger closes without calving.
    points, r, elevation, area = _continent(land_radius_km=900.0)
    pit = r < 250e3
    elevation = np.where(pit, -60.0, elevation)
    is_ocean = (elevation <= 0.0) & ~pit
    # Physical snowfall (RFC 0015 D1, #789) buries this fixture in ~4 km over 10 kyr,
    # past any holdable extent; 1 kyr keeps the pit ice thin, which is all the
    # enclosed-grounds-and-stays mechanism needs.
    depth, _, ice = _step(points, area, elevation, np.zeros(len(points)), _cold(len(points)), 1e3, is_ocean=is_ocean)
    ledger = ice.ledger
    assert ledger.calved_m3 == 0.0
    assert float(np.dot(depth[pit], area[pit])) > 0.0
    assert ledger.closing_m3 == pytest.approx(ledger.accumulation_m3 - ledger.meltwater_m3)
    assert ledger.residual_m3 == pytest.approx(0.0, abs=1e-6 * ledger.accumulation_m3)


def test_a_body_beside_an_enclosed_deep_basin_spreads_over_it_instead_of_calving():
    # #552: the island of the marine case above, but its surrounding 5 km deep water is an
    # enclosed basin the ocean doesn't reach. The ice grounds on that floor and spreads over
    # it rather than saturating and calving, and the ledger closes.
    points, r, elevation, area = _continent(land_radius_km=200.0, half_km=600.0, ocean_floor=-5000.0)
    # Physical ice (RFC 0015 D1, #789): 4000 m plus 1 Myr of snowfall saturates any
    # holdable extent; 500 m over 1 kyr keeps the same spread-over-the-enclosed-
    # basin mechanism within bounds.
    start = np.where(r <= 200e3, 500.0, 0.0)
    depth, _, ice = _step(points, area, elevation, start, _cold(len(points)), 1e3, is_ocean=np.zeros(len(points), dtype=bool))
    ledger = ice.ledger
    assert ledger.calved_m3 == 0.0
    assert not ice.bodies[0].saturated
    assert np.count_nonzero(depth[r > 200e3]) > 0
    assert ledger.residual_m3 == pytest.approx(0.0, abs=1e-6 * ledger.opening_m3)


def test_only_connected_ocean_water_floats_ice():
    bed = np.array([-100.0, -100.0, 100.0])
    ocean = np.array([True, False, False])
    thin = np.array([20.0, 20.0, 20.0])
    assert list(ice_sheet.is_grounded(thin, bed, 0.0, ocean)) == [False, True, True]
    assert list(ice_sheet.flotation_thickness_m(bed, 0.0, ocean) > 0.0) == [True, False, False]
    # lithosphere loads exactly what is_grounded keeps
    assert list(lithosphere.grounded_ice_load_kg_m2(thin, bed, 0.0, ocean) > 0.0) == [False, True, True]


def test_bed_thaws_under_thick_ice_and_yield_stress_softens_only_on_thawed_sediment():
    assert not ice_sheet.warm_based(np.array([600.0]), np.array([-20.0]))[0]
    assert ice_sheet.warm_based(np.array([800.0]), np.array([-20.0]))[0]
    assert ice_sheet.warm_based(np.array([1.0]), np.array([0.5]))[0]
    tau = ice_sheet.yield_stress_pa(np.array([0.0, 50.0, 50.0]), np.array([True, False, True]))
    assert tau[0] == tau[1] == ice_sheet.ICE_YIELD_STRESS_HARD_PA
    assert tau[2] == ice_sheet.ICE_YIELD_STRESS_SOFT_PA


def test_seasonal_melt_switches_on_around_the_freezing_threshold():
    # Bare-ice melt (RFC 0015 D1, #789): with no snow on the ground, degree-days above 0 C
    # ablate bare ice wherever the lapsed surface thaws. Read at 1 km of ice so the surface
    # sits one lapse rate below the given annual mean.
    lapse = climate_mod.LAPSE_RATE_C_PER_KM

    def surface_melt(temperature, amplitude):
        n = len(temperature)
        clim = ice_sheet.SurfaceClimate(
            np.zeros(n), np.asarray(temperature, float), np.asarray(amplitude, float), np.ones(n, bool)
        )
        return clim.rates(np.full(n, 1000.0))[1]

    # With no swing, surface melt switches on exactly at a 0C surface mean.
    no_swing = surface_melt([lapse - 0.1, lapse, lapse + 0.1], [0.0, 0.0, 0.0])
    assert no_swing[0] == 0.0 and no_swing[1] == 0.0 and no_swing[2] > 0.0
    # A valley whose annual mean is below freezing but whose summer peaks above it melts; the
    # same mean with a swing too small to reach 0C doesn't.
    melt = surface_melt([1.5, 1.5, -8.5], [15.0, 4.0, 10.0])
    assert melt[0] > 0.0 and melt[1] == 0.0 and melt[2] == 0.0
    assert np.all(np.diff(surface_melt(np.full(4, -1.5), [10.0, 15.0, 20.0, 25.0])) > 0.0)
    # A thicker sheet's surface is colder (lapse rate), so it melts less. Snow on the
    # ground supplies this one: bare ice with no snow has nothing to melt.
    clim = ice_sheet.SurfaceClimate(np.full(2, 1000.0), np.full(2, -3.0), np.full(2, 10.0), np.ones(2, bool))
    melt = clim.rates(np.array([0.0, 1500.0]))[1]
    assert melt[1] < melt[0]


def test_seasonal_melt_prevents_permanent_ice_from_annual_mean_alone():
    # Snowy ground at a -8C annual mean: with a strong seasonal swing the summer melt outpaces
    # the snow and no ice survives; with no swing the same ground builds a glacier.
    points, r, elevation, area = _continent(land_radius_km=500.0, half_km=700.0)

    def run(amplitude):
        climate = _cold(len(points), 500.0, -8.0, amplitude)
        depth = np.zeros(len(points))
        for _ in range(5):
            depth, _, _ = _step(points, area, elevation, depth, climate, 1e6)
        return float(np.dot(depth, area))

    assert run(15.0) == 0.0
    assert run(0.0) > 0.0


def test_cold_deep_ocean_calves_legacy_floating_ice_and_accumulates_no_cap():
    points, _, elevation, area = _continent(land_radius_km=300.0, half_km=600.0, ocean_floor=-6000.0)
    ocean = elevation < 0.0
    opening = np.where(ocean, 20.0, 0.0)
    depth, _, ice = _step(points, area, elevation, opening, _cold(len(points), 100.0), 1e3)

    assert np.all(depth[ocean] == 0.0)
    assert ice.ledger.calved_m3 == pytest.approx(float(np.dot(opening, area)))
    assert ice.frozen_precipitation.ocean_retained_m3 == 0.0
    assert abs(ice.ledger.residual_m3) < 1e-9 * ice.ledger.closing_m3


def _ice_ledger(opening=0.0, surface=0.0, basal=0.0, calved=0.0, overflow=0.0, capped=0.0):
    return ice_sheet.IceLedger(
        opening_m3=opening, surface_melt_m3=surface, basal_melt_m3=basal, calved_m3=calved,
        overflow_m3=overflow, capped_m3=capped,
    )


def _retained_only(volume):
    return ice_sheet.FrozenPrecipitation(volume, 0.0, volume, 0.0)


def test_glacier_water_account_accumulates_without_any_ice_loss():
    step = ice_sheet.update_glacier_water_account(100.0, _ice_ledger(opening=5.0), _retained_only(40.0))
    assert step.closing_m3 == 140.0
    assert step.release_m3 == 0.0
    assert not step.initialized_from_ice


def test_glacier_water_account_releases_the_fraction_of_opening_ice_lost_by_destination():
    # A quarter of the opening ice goes, so a quarter of the balance does, split by what took it.
    ledger = _ice_ledger(opening=8.0, surface=0.5, basal=0.5, calved=0.5, overflow=0.25, capped=0.25)
    step = ice_sheet.update_glacier_water_account(100.0, ledger, _retained_only(20.0))
    assert step.release_m3 == pytest.approx(30.0)
    assert step.melt_release_m3 == pytest.approx(15.0)
    assert step.calving_release_m3 == pytest.approx(7.5)
    assert step.overflow_release_m3 == pytest.approx(3.75)
    assert step.guard_release_m3 == pytest.approx(3.75)
    assert step.closing_m3 == pytest.approx(90.0)
    assert abs(step.residual_m3) <= 1e-12 * step.opening_m3


def test_glacier_water_account_calving_alone_leaves_no_meltwater():
    step = ice_sheet.update_glacier_water_account(100.0, _ice_ledger(opening=4.0, calved=1.0), _retained_only(0.0))
    assert step.calving_release_m3 == pytest.approx(25.0)
    assert step.melt_release_m3 == 0.0


def test_glacier_water_account_caps_release_when_losses_exceed_the_opening_ice():
    step = ice_sheet.update_glacier_water_account(100.0, _ice_ledger(opening=1.0, surface=3.0), _retained_only(20.0))
    assert step.release_m3 == pytest.approx(120.0)
    assert step.closing_m3 == pytest.approx(0.0, abs=1e-9)


def test_glacier_water_account_releases_nothing_without_opening_ice():
    # New ice that melts in its first step has no opening fraction to follow (RFC 0016).
    step = ice_sheet.update_glacier_water_account(0.0, _ice_ledger(surface=2.0), _retained_only(20.0))
    assert step.release_m3 == 0.0
    assert step.closing_m3 == 20.0


def test_glacier_water_account_opens_a_save_from_its_opening_ice_by_mass():
    # Physical opening ice converts to water by mass (RFC 0015 D1, #789): opening at
    # WATER_TO_ICE would book ~50,000x too much water (#806 review).
    step = ice_sheet.update_glacier_water_account(None, _ice_ledger(opening=2.0), _retained_only(0.0))
    assert step.initialized_from_ice
    assert step.opening_m3 == pytest.approx(2.0 * lithosphere.RHO_ICE / lithosphere.RHO_WATER)


def test_steady_ice_returns_retained_snow_at_the_opening_conversion():
    # Physical loss balancing physical accumulation holds the account level: the ice and
    # water budgets differ by exactly the by-mass conversion the opening balance uses.
    water = 3.0e6
    ice = water * lithosphere.RHO_WATER / lithosphere.RHO_ICE
    balance = 1.0e9
    ledger = _ice_ledger(opening=balance * lithosphere.RHO_WATER / lithosphere.RHO_ICE, surface=ice)
    step = ice_sheet.update_glacier_water_account(balance, ledger, _retained_only(water))
    assert step.closing_m3 == pytest.approx(balance, rel=1e-3)


def test_frozen_precipitation_follows_the_partition_snow_shares():
    # The account books exactly the partition's dry-share snow, so rain plus frozen land
    # sums to the dry precipitation -- not the binary freeze mask, which double-counts on
    # seasonal cells and misses most snow near freezing (#806 review).
    points, r, elevation, area = _continent()
    n = len(points)
    cold = r < 500_000.0
    snow = np.where(cold, 500.0, 250.0)
    climate = ice_sheet.SurfaceClimate(
        np.full(n, 500.0), np.where(cold, -30.0, -2.0), np.where(cold, 0.0, 15.0), np.ones(n, dtype=bool),
        None, snow,
    )
    years = 100_000.0
    *_, ice = _step(points, area, elevation, np.zeros(n), climate, years)
    frozen = ice.frozen_precipitation
    land = elevation > 0.0
    assert frozen.land_m3 == pytest.approx(float(np.dot(snow * land, area)) / 1000.0 * years)
    assert frozen.retained_m3 > 0.0
    assert frozen.bare_melted_m3 > 0.0
    assert frozen.land_m3 + frozen.ocean_retained_m3 == pytest.approx(frozen.retained_m3 + frozen.bare_melted_m3)


def test_frozen_precipitation_falls_back_to_the_seasonal_share():
    # Direct fixtures predate the partition shares: frozen falls back to the ground-phase
    # seasonal share instead of the binary mask.
    points, r, elevation, area = _continent()
    n = len(points)
    temperature = np.where(r < 500_000.0, -30.0, -2.0)
    amplitude = np.where(r < 500_000.0, 0.0, 15.0)
    climate = ice_sheet.SurfaceClimate(
        np.full(n, 500.0), temperature, amplitude, np.ones(n, dtype=bool),
    )
    years = 100_000.0
    *_, ice = _step(points, area, elevation, np.zeros(n), climate, years)
    frozen = ice.frozen_precipitation
    land = elevation > 0.0
    expected = ice_sheet.snow_fraction(temperature, amplitude) * 500.0
    assert frozen.land_m3 == pytest.approx(float(np.dot(expected * land, area)) / 1000.0 * years)


def _assert_retained_snow_is_the_scaled_accumulation(ice):
    # Everywhere frozen, the physical water the ice keeps and its accumulation are the same
    # snow, by mass (RFC 0015 D1, #789): ice volume times RHO_ICE / RHO_WATER is water.
    assert ice.ledger.accumulation_m3 > 0.0
    assert ice.frozen_precipitation.retained_m3 == pytest.approx(
        ice.ledger.accumulation_m3 * lithosphere.RHO_ICE / lithosphere.RHO_WATER
    )


def test_plastic_body_keeps_snow_on_the_bare_ground_that_feeds_it():
    points, r, elevation, area = _continent()
    n = len(points)
    # Bare margin cells are cold enough to feed the body without being covered by it. The
    # step stays short (physical ice fills its whole domain within 2 kyr, leaving no bare
    # feeders, #789).
    climate = _cold(n, 500.0)
    _, _, ice = _step(points, area, elevation, np.zeros(n), climate, 500.0)
    assert ice.bodies and np.any((ice.covered < 1.0) & (elevation > 0.0))
    _assert_retained_snow_is_the_scaled_accumulation(ice)


def test_uniform_body_keeps_its_snow_and_the_ocean_around_it_keeps_nothing():
    # An island too small for a plastic profile, in water too deep for ice to ground.
    points, r, elevation, area = _continent(land_radius_km=70.0, half_km=600.0, ocean_floor=-6000.0)
    n = len(points)
    assert 0 < np.count_nonzero(elevation > 0.0) < ice_sheet.ICE_BODY_MIN_NODES
    _, _, ice = _step(points, area, elevation, np.zeros(n), _cold(n, 500.0), 100_000.0)
    _assert_retained_snow_is_the_scaled_accumulation(ice)
    assert ice.frozen_precipitation.ocean_retained_m3 == 0.0


def _still(n, precipitation=0.0, temperature=-30.0, amplitude=0.0, frictional=0.0):
    return ice_sheet.SurfaceClimate(
        np.full(n, precipitation), np.full(n, temperature), np.full(n, amplitude),
        np.full(n, temperature < 0.0), np.full(n, frictional),
    )


def test_d1_units_table_rows():
    # RFC 0015 D1's units table (#789), row by row. The DDF values and rain-snow
    # threshold are G2's (#782): DDF_snow 4, DDF_ice 8 mm water/day/K, T_rs 1.0 C.
    to_ice = lithosphere.RHO_WATER / lithosphere.RHO_ICE
    # Precipitation to ice by mass: 1000 mm/yr of water is 1000/917 m/yr of ice.
    acc, _, _ = _still(3, precipitation=1000.0).rates(np.zeros(3))
    assert acc == pytest.approx(np.full(3, 1000.0 * 1e-3 * to_ice * 1e6))
    # Surface melt ablates degree-days at DDF_ice 8.
    lapse = climate_mod.LAPSE_RATE_C_PER_KM
    surface_c = 10.0 - lapse
    _, melt, _ = _still(3, temperature=10.0).rates(np.full(3, 1000.0))
    assert melt == pytest.approx(np.full(3, 8e-3 * (surface_c * 365.25) * to_ice * 1e6))
    # Degree-day melt spends the year's snow first: at a lapsed surface of -0.5 C with a
    # 1 C swing every drop is snow (the seasonal share clips: (1 - -0.5) / 1 > 1), and
    # bare ice only sees the degree-days left after the snow melts.
    snow_climate = ice_sheet.SurfaceClimate(
        np.full(2, 100.0), np.full(2, lapse - 0.5), np.ones(2), np.zeros(2, dtype=bool)
    )
    _, melt, _ = snow_climate.rates(np.full(2, 1000.0))
    snow_we = 100.0 * 1e-3
    pdd = 365.25 * hydrology.seasonal_positive_degrees(np.array([-0.5]), np.array([1.0]), 0.0)[0]
    expected = (snow_we + 8e-3 * (pdd - snow_we / 4e-3)) * to_ice * 1e6
    assert expected > snow_we * to_ice * 1e6  # the bare ice really melts too
    assert melt == pytest.approx(np.full(2, expected))
    # Heat flux to basal melt: Y / (rho_i L_f) m/yr per W/m^2.
    w_per_m_yr = ice_sheet.SECONDS_PER_YEAR / (lithosphere.RHO_ICE * ice_sheet.ICE_LATENT_HEAT_J_KG)
    assert ice_sheet.W_M2_TO_M_ICE_PER_YR == pytest.approx(w_per_m_yr)
    # Frictional heat from Pa times m/yr: 100 kPa sliding at 10 m/yr.
    assert ice_sheet.frictional_heat_w_m2(np.array([100_000.0]), np.array([10.0])) == pytest.approx(
        100_000.0 * 10.0 / ice_sheet.SECONDS_PER_YEAR
    )


def test_d1_snow_fraction_bounds_continuity_and_still_air_fallback():
    # The snow share is a share: within [0, 1]; all snow where even the summer stays
    # below the threshold, all rain where even the winter stays above it.
    cold = ice_sheet.snow_fraction(np.full(4, -30.0), np.array([0.0, 5.0, 15.0, 29.0]))
    assert np.all(cold == 1.0)
    warm = ice_sheet.snow_fraction(np.full(4, 30.0), np.array([0.0, 5.0, 15.0, 28.0]))
    assert np.all(warm == 0.0)
    # Continuous in temperature: no jumps on a fine grid, including across the seasonal
    # formula's clip edges and the still-air ramp.
    grid = np.linspace(-30.0, 30.0, 1201)
    for amplitude in (0.0, 1e-4, 5.0, 15.0):
        share = ice_sheet.snow_fraction(grid, np.full_like(grid, amplitude))
        assert np.all((share >= 0.0) & (share <= 1.0))
        # The seasonal formula has a vertical tangent at its clip edges, so a fine grid
        # still steps ~0.05 there; a true jump would step ~1.
        assert np.max(np.abs(np.diff(share))) < 0.1
    # A 0.01 C amplitude would switch over 0.02 C unclamped -- a near-step the fine grid
    # would cross in one ~1.0 jump. The amplitude clamps to half the ramp width, so the
    # switch spans the full ramp degree (#806 review): still steeper at the clip-edge
    # tangents (~0.14) than the wide-amplitude case, but continuous.
    clamped = ice_sheet.snow_fraction(grid, np.full_like(grid, 0.01))
    assert np.max(np.abs(np.diff(clamped))) < 0.2
    tiny = ice_sheet.snow_fraction(np.array([0.5, 1.0, 1.5]), np.full(3, 0.01))
    assert tiny == pytest.approx([1.0, 0.5, 0.0])
    # Where the seasonal amplitude vanishes the sinusoid has no year to spread over, so
    # the share falls back to the continuous ramp around the threshold.
    ramp = np.clip(0.5 + (ice_sheet.RAIN_SNOW_THRESHOLD_C - grid) / ice_sheet.ICE_SNOW_RAMP_C, 0.0, 1.0)
    assert ice_sheet.snow_fraction(grid, np.full_like(grid, 1e-9)) == pytest.approx(ramp)
    assert ice_sheet.snow_fraction(grid, np.zeros_like(grid)) == pytest.approx(ramp)


def test_trial_surface_repartitions_dry_precipitation_but_keeps_bed_frozen_snow():
    climate = ice_sheet.SurfaceClimate(
        precipitation_mm=np.array([800.0]),
        temperature_c=np.array([6.0]),
        seasonal_amplitude_c=np.array([10.0]),
        is_frozen=np.array([True]),
        dry_snow_mm=np.array([800.0 / 3.0]),
    )
    without_lake_snow = climate.rates(np.array([5000.0]))[0][0]
    assert without_lake_snow > climate.rates(np.array([0.0]))[0][0]

    climate.bed_frozen_snow_mm = np.array([200.0])
    climate = climate.subset(np.array([0]))
    to_snow_mm = ice_sheet.RHO_ICE / ice_sheet.RHO_WATER / 1000.0

    bare_snow_mm = climate.rates(np.array([0.0]))[0][0] * to_snow_mm
    thick_snow_mm = climate.rates(np.array([5000.0]))[0][0] * to_snow_mm

    assert bare_snow_mm == pytest.approx(200.0 + 800.0 / 3.0)
    assert thick_snow_mm == pytest.approx(1000.0)


def test_d1_basal_melt_continuous_at_the_thaw_boundary_and_bounded_as_h_to_zero():
    # At a fixed cold surface the bed thaws past a threshold thickness: conducted heat
    # G = k (-p H - T_s) / H solves to H* = -k T_s / (G + k p). The melt is zero exactly
    # there and small just past it (RFC 0015 D1, #789).
    surface = -20.0
    k = ice_sheet.ICE_THERMAL_CONDUCTIVITY_W_M_K
    p = ice_sheet.ICE_PRESSURE_MELT_C_PER_M
    g = ice_sheet.ICE_GEOTHERMAL_FLUX_W_M2
    h_star = -k * surface / (g + k * p)
    heats = ice_sheet.basal_heat_w_m2(np.array([h_star - 1.0, h_star + 1.0]), np.full(2, surface), 0.0)
    assert heats[0] < 0.0 < heats[1]
    melts = ice_sheet.W_M2_TO_M_ICE_PER_YR * np.clip(heats, 0.0, None) * 1e6
    assert melts[0] == 0.0
    deep = ice_sheet.W_M2_TO_M_ICE_PER_YR * (g - k * (-p * 5000.0 - surface) / 5000.0) * 1e6
    assert 0.0 < melts[1] < 0.05 * deep
    # No ice is no melt, and a vanishing sheet under a warm surface stays bounded: the
    # conducted term clips at zero instead of blowing up as 1/H (RFC 0015 D1, #789).
    assert ice_sheet.basal_heat_w_m2(np.array([0.0]), np.array([5.0]), 0.0)[0] < 0.0
    thin = ice_sheet.W_M2_TO_M_ICE_PER_YR * ice_sheet.basal_heat_w_m2(
        np.array([1e-6]), np.array([5.0]), 0.0
    )[0] * 1e6
    assert 0.0 < thin < 1e5


def test_d1_frictional_melt_reads_last_step_heat_inside_the_root():
    # A bed frozen under geothermal heat alone thaws with last step's frictional heat:
    # at 500 m under -20 C conduction (0.082 W/m^2) beats geothermal (0.06), and 100 kPa
    # sliding at 25 m/yr adds 0.079. The trial-thickness melt inside rates() then rises
    # with diminishing steps (RFC 0015 D1, #789).
    surface, thick = -20.0, 500.0
    cold = _still(1, frictional=0.0)
    _, _, still_basal = cold.rates(np.array([thick]))
    assert still_basal[0] == 0.0
    sliding = ice_sheet.frictional_heat_w_m2(
        ice_sheet.yield_stress_pa(np.array([0.0]), np.array([True])), np.array([25.0])
    )
    assert sliding[0] > 0.0
    warm = _still(1, temperature=surface, frictional=sliding[0])
    _, _, basal = warm.rates(np.array([thick]))
    assert basal[0] > 0.0
    assert not ice_sheet.warm_based(np.array([thick]), np.array([surface]))[0]
    assert bool(ice_sheet.warm_based(np.array([thick]), np.array([surface]), sliding)[0])
    # Thicker ice conducts less, so basal melt rises toward its geothermal-plus-friction
    # ceiling with diminishing steps (the conducted term decays as 1/H).
    near = np.array([thick, thick + 50.0, thick + 100.0])
    melts = warm.rates(near)[2]
    assert np.all(np.diff(melts) >= 0.0)
    assert melts[1] - melts[0] >= melts[2] - melts[1] - 1e-9


def test_march_cost_default_is_the_approx_pred_tight_march():
    # #1263 (follow-up to PR #1319): the production default enables the exact-flotation
    # 3-point secant predictor and monotone flotation inheritance on top of trend-1k.
    # Both "trend-1k" (#842) and fixed-250 yr "d2" (bare MarchCost()) stay selectable.
    assert ice_sheet.MARCH_COST is ice_sheet.march_cost("approx-pred-tight")
    assert ice_sheet.MARCH_COST.trend and ice_sheet.MARCH_COST.trend_max_substep_years == 1_000.0
    # #1100: the default march bounds its distance search at 2,000 km.
    assert ice_sheet.MARCH_COST.dijkstra_limit_m == 2_000_000.0
    assert ice_sheet.MARCH_COST.plastic_predictor_tol == 5.0e-4
    assert ice_sheet.MARCH_COST.monotone_flotation is True
    assert ice_sheet.MARCH_COST.root_tolerance_m is None
    assert ice_sheet.MARCH_COST.trial_flotation_passes is None
    trend_1k = ice_sheet.march_cost("trend-1k")
    assert trend_1k.plastic_predictor_tol is None and not trend_1k.monotone_flotation
    d2 = ice_sheet.MarchCost()
    assert ice_sheet.march_cost("d2") == d2
    assert d2.max_substeps is None and not d2.adaptive
    assert d2.sea_level_skip_m == 0.0 and not d2.local_dijkstra and d2.dijkstra_limit_m is None
    with pytest.raises(KeyError, match="cap-hold"):
        ice_sheet.march_cost("no-such-preset")
    with pytest.raises(ValueError):
        ice_sheet.MarchCost(cap_fill="extrapolate")
    with pytest.raises(ValueError):
        ice_sheet.MarchCost(max_substeps=1)
    with pytest.raises(ValueError):
        ice_sheet.MarchCost(root_tolerance_m=0.0)
    with pytest.raises(ValueError):
        ice_sheet.MarchCost(trial_flotation_passes=-1)
    with pytest.raises(ValueError):
        ice_sheet.MarchCost(plastic_predictor_tol=0.0)
    with pytest.raises(ValueError):
        ice_sheet.MarchCost(bed_budget_max_cut_m=-1.0)


def test_margin_hints_leave_a_marched_ice_step_bit_identical():
    # #147: stepping a growing dome with the previous step's margins as hints gives the
    # same ice as stepping it without.
    points, x, y, cell = _lattice(125.0, 1500.0, "hex")
    n = len(points)
    neighbors = _neighbors(points)
    area = np.full(n, cell)
    r = np.hypot(x, y)
    climate = _cold(n, precipitation=400.0, temperature=np.where(r < 500e3, -25.0, 8.0), amplitude=10.0)
    no = np.zeros(n, dtype=bool)

    def march(hinted):
        depth, bodies, history = np.zeros(n), None, []
        for _ in range(6):
            hints = ice_sheet.margin_hints(n, bodies) if hinted and bodies is not None else None
            depth, melt, ice = ice_sheet.step_ice(
                points, neighbors, area, np.zeros(n), np.zeros(n), -1e4, depth, climate, np.zeros(n), no, 2_000.0,
                margin_hint_m=hints,
            )
            bodies = ice.bodies
            history.append((depth, melt, ice.thickness, [b.margin_m for b in bodies]))
        return history

    plain = march(False)
    hinted = march(True)
    assert plain[-1][0].max() > 100.0
    for (d0, m0, t0, g0), (d1, m1, t1, g1) in zip(plain, hinted):
        np.testing.assert_array_equal(d1, d0)
        np.testing.assert_array_equal(m1, m0)
        np.testing.assert_array_equal(t1, t0)
        assert g1 == g0


def test_surface_climate_ice_contrast_scales_surface_melt():
    normal = ice_sheet.SurfaceClimate(np.array([1000.0]), np.array([2.0]), np.array([5.0]), np.ones(1, dtype=bool))
    high = ice_sheet.SurfaceClimate(
        np.array([1000.0]), np.array([2.0]), np.array([5.0]), np.ones(1, dtype=bool), ice_contrast=1.25,
    )
    thickness = np.array([100.0])
    acc_normal, sm_normal, _ = normal.rates(thickness)
    acc_high, sm_high, _ = high.rates(thickness)
    np.testing.assert_allclose(acc_high, acc_normal)
    assert sm_high[0] >= sm_normal[0]
    assert sm_high[0] > 0.0


def test_surface_climate_ice_contrast_zero_is_finite_and_zero_melt():
    climate = ice_sheet.SurfaceClimate(
        np.array([1000.0]), np.array([2.0]), np.array([5.0]), np.ones(1, dtype=bool), ice_contrast=0.0,
    )
    _acc, surface_melt, _basal = climate.rates(np.array([100.0]))
    assert np.all(np.isfinite(surface_melt))
    assert surface_melt[0] == 0.0


def test_surface_climate_split_snow_and_ice_gains_and_zero_snow_shield():
    base = ice_sheet.SurfaceClimate(
        np.array([1000.0]), np.array([2.0]), np.array([5.0]), np.ones(1, dtype=bool),
        ice_contrast=1.19, snow_contrast=0.81,
    )
    swapped = ice_sheet.SurfaceClimate(
        np.array([1000.0]), np.array([2.0]), np.array([5.0]), np.ones(1, dtype=bool),
        ice_contrast=0.81, snow_contrast=1.19,
    )
    assert base.subset(np.array([0])).snow_contrast == 0.81
    _, sm_base, _ = base.rates(np.array([100.0]))
    _, sm_swapped, _ = swapped.rates(np.array([100.0]))
    assert sm_base[0] != pytest.approx(sm_swapped[0])

    # Zero snow gain: with snow present, unmelted snow shields ice from ablation (surface melt == 0).
    shielded = ice_sheet.SurfaceClimate(
        np.array([1000.0]), np.array([2.0]), np.array([5.0]), np.ones(1, dtype=bool),
        ice_contrast=1.19, snow_contrast=0.0,
    )
    acc_s, sm_s, _ = shielded.rates(np.array([100.0]))
    assert acc_s[0] > 0.0
    assert sm_s[0] == 0.0

    # Zero snow gain with zero snow: degree-days are exposed to ice normally (surface melt > 0).
    bare_ice = ice_sheet.SurfaceClimate(
        np.array([0.0]), np.array([2.0]), np.array([5.0]), np.ones(1, dtype=bool),
        ice_contrast=1.19, snow_contrast=0.0,
    )
    acc_b, sm_b, _ = bare_ice.rates(np.array([100.0]))
    assert acc_b[0] == 0.0
    assert sm_b[0] > 0.0


def _island_graph(n_land: int, ocean_depth_m: float = -4000.0, edge_m: float = 100_000.0):
    """Build a small symmetric graph with `n_land` land nodes surrounded by deep ocean."""
    n = n_land + 2
    rows, cols = [], []
    for u in range(n_land):
        for v in range(n):
            if u != v:
                rows.append(u)
                cols.append(v)
                rows.append(v)
                cols.append(u)
    pairs = sorted(set(zip(rows, cols)))
    r_idx = [p[0] for p in pairs]
    c_idx = [p[1] for p in pairs]
    graph = csr_matrix((np.full(len(pairs), edge_m), (r_idx, c_idx)), shape=(n, n))
    pts = np.eye(3)[np.arange(n) % 3]
    nb = np.zeros((n, 3), dtype=int)
    area = np.full(n, 1.0e10)
    is_ocean = np.arange(n) >= n_land
    elevation = np.where(is_ocean, ocean_depth_m, 100.0)
    return pts, nb, area, elevation, is_ocean, graph, edge_m


def _expected_coastal_half_edge_depth_m(
    member_bed: float,
    nbr_bed: float,
    edge_m: float,
    sea_level_m: float = 0.0,
    yield_stress_pa: float = ice_sheet.ICE_YIELD_STRESS_HARD_PA,
    gravity_m_s2: float = 9.81,
    shelf_cap_m: float = 500.0,
) -> float:
    raw_b_m = 0.5 * (member_bed + nbr_bed)
    b_m = max(raw_b_m, sea_level_m - shelf_cap_m) if sea_level_m - nbr_bed > shelf_cap_m else raw_b_m
    h_m = (lithosphere.RHO_WATER / lithosphere.RHO_ICE) * max(sea_level_m - b_m, 0.0)
    s_up = b_m + h_m
    c_i = yield_stress_pa / (lithosphere.RHO_ICE * gravity_m_s2)
    x = max(2.0 * s_up - member_bed - b_m, 0.0)
    s = 0.5 * ((member_bed + b_m) + np.sqrt(x * x + 8.0 * c_i * (0.5 * edge_m)))
    return float(np.clip(max(s, member_bed) - member_bed, 0.0, hydrology.GLACIER_MAX_DEPTH_M))


def test_shallow_shelf_hosts_grounded_marine_ice():
    points, r, elevation, area = _continent(land_radius_km=400.0, half_km=900.0, ocean_floor=-150.0)
    n = len(points)
    shelf = elevation < 0.0
    depth, _, ice = _step(points, area, elevation, np.zeros(n), _cold(n, 500.0), 5000.0)
    assert np.any(depth[shelf] > 0.0)
    grounded = ice_sheet.is_grounded(depth, elevation, 0.0, shelf)
    assert np.any(grounded & shelf)
    assert np.isclose(ice.ledger.residual_m3, 0.0, atol=max(1.0, 1e-10 * ice.ledger.closing_m3))


@pytest.mark.parametrize("water_depth_m,should_keep", [(500.0, True), (500.01, False)])
def test_grounding_water_depth_threshold_is_inclusive_at_500m(water_depth_m, should_keep):
    # Single connected-ocean node with opening ice well above flotation (grounded physically).
    n = 4
    rows = [0, 1, 1, 2, 2, 3, 3, 0]
    cols = [1, 0, 2, 1, 3, 2, 0, 3]
    graph = csr_matrix((np.full(len(rows), 100_000.0), (rows, cols)), shape=(n, n))
    pts = np.eye(3)[np.arange(n) % 3]
    nb = np.zeros((n, 3), dtype=int)
    area = np.full(n, 1.0e10)
    is_ocean = np.array([True, False, False, False])
    elevation = np.array([-water_depth_m, 200.0, 200.0, 200.0])
    opening_h = 1000.0
    prev_depth = np.array([opening_h, 0.0, 0.0, 0.0])
    assert ice_sheet.is_grounded(prev_depth, elevation, 0.0, is_ocean)[0]

    depth, _, ice = ice_sheet.step_ice(
        pts, nb, area, elevation, np.zeros(n), 0.0, prev_depth, _still(n, precipitation=0.0, temperature=-30.0),
        np.zeros(n), is_ocean, 250.0, graph=graph, graph_step_m=100_000.0,
    )
    # Keep the importer and marine exposure cutoff in step with Rust (#1485).
    assert ice_sheet.MAX_GROUNDING_WATER_DEPTH_M == 500.
    assert (water_depth_m <= ice_sheet.MAX_GROUNDING_WATER_DEPTH_M) == should_keep
    if should_keep:
        assert depth[0] > 0.0
        assert ice.calved_m3[0] == 0.0
    else:
        assert depth[0] == 0.0
        assert ice.thickness[0] == 0.0
        assert ice.covered[0] == 0.0
        assert ice.calved_m3[0] == pytest.approx(opening_h * area[0], rel=1e-12)


def test_abyssal_ocean_blocks_advance_and_calves_legacy_grounded_ice():
    points, r, elevation, area = _continent(land_radius_km=350.0, half_km=900.0, ocean_floor=-4000.0)
    n = len(points)
    ocean = elevation < 0.0
    # 1) Advance barrier: cold land cannot march grounded ice onto 4 km abyssal ocean.
    prev = np.where(r < 250e3, 2000.0, 0.0)
    depth, _, ice = _step(points, area, elevation, prev, _cold(n, 500.0), 2000.0)
    assert np.all(depth[ocean] == 0.0)
    assert np.all(ice.covered[ocean] == 0.0)

    # 2) Legacy grounded abyssal ice (4500 m on 4000 m ocean -> physically grounded!) calves cleanly.
    legacy = np.where(ocean, 4500.0, 0.0)
    assert np.all(ice_sheet.is_grounded(legacy, elevation, 0.0, ocean)[ocean])
    depth2, _, ice2 = _step(points, area, elevation, legacy, _still(n, precipitation=0.0, temperature=-30.0), 250.0)
    assert np.all(depth2[ocean] == 0.0)
    assert np.all(ice2.thickness[ocean] == 0.0)
    assert np.all(ice2.covered[ocean] == 0.0)
    expected_calved = float(np.dot(legacy[ocean], area[ocean]))
    assert ice2.calved_m3[ocean].sum() == pytest.approx(expected_calved, rel=1e-12)
    assert ice2.ledger.calved_m3 == pytest.approx(expected_calved, rel=1e-12)
    assert ice2.ledger.capped_m3 == 0.0
    assert ice2.ledger.overflow_m3 == 0.0


def test_grounding_eligibility_uses_unloaded_bed_and_translates_with_sea_level():
    n = 4
    rows = [0, 1, 1, 2, 2, 3, 3, 0]
    cols = [1, 0, 2, 1, 3, 2, 0, 3]
    graph = csr_matrix((np.full(len(rows), 100_000.0), (rows, cols)), shape=(n, n))
    pts = np.eye(3)[np.arange(n) % 3]
    nb = np.zeros((n, 3), dtype=int)
    area = np.full(n, 1.0e10)
    is_ocean = np.array([True, False, False, False])
    prev_depth = np.array([1000.0, 0.0, 0.0, 0.0])

    # Loaded elevation is -400 m, prior deflection is +200 m -> unloaded bed = -600 m (ineligible).
    d_inelig, _, ice_inelig = ice_sheet.step_ice(
        pts, nb, area, np.array([-400.0, 200.0, 200.0, 200.0]), np.array([200.0, 0.0, 0.0, 0.0]),
        0.0, prev_depth, _still(n, precipitation=0.0, temperature=-30.0), np.zeros(n), is_ocean, 250.0,
        graph=graph, graph_step_m=100_000.0,
    )
    assert d_inelig[0] == 0.0
    assert ice_inelig.calved_m3[0] == pytest.approx(1000.0 * area[0], rel=1e-12)

    # Translate bed and sea level together by -300 m: water depth stays 500 m (eligible).
    d_shift, _, ice_shift = ice_sheet.step_ice(
        pts, nb, area, np.array([-800.0, -100.0, -100.0, -100.0]), np.zeros(n),
        -300.0, prev_depth, _still(n, precipitation=0.0, temperature=-30.0), np.zeros(n), is_ocean, 250.0,
        graph=graph, graph_step_m=100_000.0,
    )
    assert d_shift[0] > 0.0
    assert ice_shift.calved_m3[0] == 0.0


@pytest.mark.parametrize("n_land", [1, 2, 3])
def test_coastal_island_uniform_body_is_bounded_and_calves(n_land):
    pts, nb, area, elevation, is_ocean, graph, edge_m = _island_graph(n_land, ocean_depth_m=-4000.0, edge_m=100_000.0)
    n = len(pts)
    limit_m = _expected_coastal_half_edge_depth_m(100.0, -4000.0, edge_m)
    assert 500.0 < limit_m < 1000.0

    depth = np.zeros(n)
    climate = _cold(n, 500.0)
    total_calved = 0.0
    total_overflow = 0.0
    total_capped = 0.0
    for _ in range(80):  # 80 * 250 yr = 20 kyr
        depth, _, ice = ice_sheet.step_ice(
            pts, nb, area, elevation, np.zeros(n), 0.0, depth, climate, np.zeros(n), is_ocean, 250.0,
            graph=graph, graph_step_m=edge_m,
        )
        assert np.all(depth[is_ocean] == 0.0)
        assert np.all(depth[~is_ocean] <= limit_m + 1e-6)
        assert np.all(ice.thickness[~is_ocean] < hydrology.GLACIER_MAX_DEPTH_M * (1.0 - 1e-9))
        assert ice.frozen_precipitation.ocean_retained_m3 == 0.0
        assert abs(ice.ledger.residual_m3) <= max(1.0, 1e-10 * (ice.ledger.opening_m3 + ice.ledger.accumulation_m3))
        total_calved += ice.ledger.calved_m3
        total_overflow += ice.ledger.overflow_m3
        total_capped += ice.ledger.capped_m3

    assert np.all(depth[~is_ocean] > 0.0)
    assert total_calved > 0.0
    assert total_overflow == 0.0
    assert total_capped == 0.0


def test_saturated_shelfless_coast_calves_without_overflow():
    points, r, elevation, area = _continent(land_radius_km=350.0, half_km=900.0, ocean_floor=-4000.0)
    n = len(points)
    ocean = elevation < 0.0
    land = ~ocean
    neighbors = _neighbors(points)
    shore = land & np.any(ocean[neighbors], axis=1)
    assert np.any(shore)
    depth = np.zeros(n)
    climate = _cold(n, 500.0)
    total_calved = 0.0
    total_overflow = 0.0
    for _ in range(40):
        depth, _, ice = _step(points, area, elevation, depth, climate, 250.0)
        assert np.all(depth[ocean] == 0.0)
        total_calved += ice.ledger.calved_m3
        total_overflow += ice.ledger.overflow_m3
    assert total_calved > 0.0
    assert total_overflow == 0.0
    assert any(b.saturated for b in ice.bodies)
    # With `deep_ocean_wall_d_max`, shore cells reach the half-edge wall limit (t = 0.5)
    # and stay fully covered with positive grounded depth below the 5000 m cap.
    assert np.all(ice.covered[shore] == 1.0)
    assert np.all(depth[shore] > 0.0)
    assert np.all(ice.thickness[land] < hydrology.GLACIER_MAX_DEPTH_M * (1.0 - 1e-9))


def test_warm_over_limit_coastal_island_respects_bound_and_conserves_melt():
    pts, nb, area, elevation, is_ocean, graph, edge_m = _island_graph(1, ocean_depth_m=-4000.0, edge_m=100_000.0)
    n = len(pts)
    opening_h = 1000.0
    limit_m = _expected_coastal_half_edge_depth_m(100.0, -4000.0, edge_m)
    assert opening_h > limit_m
    prev_depth = np.zeros(n)
    prev_depth[0] = opening_h
    climate = ice_sheet.SurfaceClimate(np.zeros(n), np.full(n, 10.0), np.zeros(n), np.zeros(n, dtype=bool))
    depth, melt, ice = ice_sheet.step_ice(
        pts, nb, area, elevation, np.zeros(n), 0.0, prev_depth, climate, np.zeros(n), is_ocean, 250.0,
        graph=graph, graph_step_m=edge_m,
    )
    assert depth[0] == 0.0
    assert depth[0] <= limit_m
    assert ice.ledger.surface_melt_m3 + ice.ledger.basal_melt_m3 == pytest.approx(opening_h * area[0], rel=1e-12)
    assert ice.ledger.calved_m3 == 0.0
    assert ice.ledger.overflow_m3 == 0.0
    assert abs(ice.ledger.residual_m3) <= max(1.0, 1e-10 * ice.ledger.opening_m3)
    assert melt[0] == pytest.approx(opening_h, rel=1e-12)


def test_inland_uniform_body_keeps_5000m_cap_and_overflows_to_meltwater():
    # Single all-land node with no ocean neighbors: must stay terrestrial (5000 m cap, overflow_m3).
    n = 1
    graph = csr_matrix((n, n), dtype=float)
    pts = np.array([[1.0, 0.0, 0.0]])
    nb = np.zeros((n, 3), dtype=int)
    area = np.array([1.0e10])
    elevation = np.array([200.0])
    is_ocean = np.array([False])
    prev_depth = np.array([4950.0])
    climate = _cold(n, 500.0)
    depth, _, ice = ice_sheet.step_ice(
        pts, nb, area, elevation, np.zeros(n), 0.0, prev_depth, climate, np.zeros(n), is_ocean, 250.0,
        graph=graph, graph_step_m=100_000.0,
    )
    assert depth[0] == pytest.approx(hydrology.GLACIER_MAX_DEPTH_M, rel=1e-12)
    assert ice.ledger.overflow_m3 > 0.0
    assert ice.ledger.calved_m3 == 0.0
    assert abs(ice.ledger.residual_m3) <= max(1.0, 1e-10 * (ice.ledger.opening_m3 + ice.ledger.accumulation_m3))


def test_unsaturated_inland_uniform_body_has_zero_excess():
    n = 1
    graph = csr_matrix((n, n), dtype=float)
    pts = np.array([[1.0, 0.0, 0.0]])
    nb = np.zeros((n, 3), dtype=int)
    area = np.array([1.2e10])
    elevation = np.array([200.0])
    is_ocean = np.array([False])
    climate = _still(n, precipitation=300.0, temperature=-30.0, amplitude=0.0)
    depth, _, ice = ice_sheet.step_ice(
        pts, nb, area, elevation, np.zeros(n), 0.0, np.zeros(n), climate, np.zeros(n), is_ocean, 250.0,
        graph=graph, graph_step_m=100_000.0,
    )
    assert 0.0 < depth[0] < hydrology.GLACIER_MAX_DEPTH_M
    assert not ice.bodies[0].saturated
    assert ice.ledger.overflow_m3 == 0.0
    assert ice.ledger.calved_m3 == 0.0


@pytest.mark.parametrize("prior_balance", [None, 2.48e9])
def test_update_glacier_water_account_handles_legacy_deep_ocean_calving(prior_balance):
    points, r, elevation, area = _continent(land_radius_km=350.0, half_km=900.0, ocean_floor=-4000.0)
    n = len(points)
    ocean = elevation < 0.0
    legacy = np.where(ocean, 4500.0, 0.0)
    _, _, ice = _step(points, area, elevation, legacy, _still(n, precipitation=0.0, temperature=-30.0), 250.0)
    assert ice.ledger.calved_m3 == pytest.approx(float(np.dot(legacy[ocean], area[ocean])), rel=1e-12)

    gw_ledger = ice_sheet.update_glacier_water_account(
        prior_balance, ice.ledger, ice.frozen_precipitation,
    )
    closing_balance = gw_ledger.closing_m3
    assert np.isfinite(closing_balance) and closing_balance >= 0.0
    assert abs(gw_ledger.residual_m3) <= max(1.0, 1e-10 * (gw_ledger.opening_m3 + gw_ledger.calving_release_m3))
    assert gw_ledger.calving_release_m3 > 0.0
    if prior_balance is None:
        assert closing_balance == pytest.approx(0.0, abs=1.0)
        assert gw_ledger.calving_release_m3 == pytest.approx(
            ice.ledger.opening_m3 * (lithosphere.RHO_ICE / lithosphere.RHO_WATER), rel=1e-10,
        )
    else:
        assert gw_ledger.opening_m3 == pytest.approx(prior_balance, rel=1e-12)
        assert closing_balance == pytest.approx(0.0, abs=1.0)


def test_imported_inventory_respects_grounding_and_does_not_redistribute_at_zero_time():
    depth = np.array([50., 900., 800., 100., 0., 5200.])
    areas = np.arange(1., 7.)
    bed = np.array([-100., -501., -500., -700., 3000., 50.])
    ocean = np.array([True, True, True, False, False, False])
    closing, melt, ice = ice_sheet.imported_profile(areas, bed, 0., depth, ocean)
    np.testing.assert_array_equal(closing, [0., 0., 800., 100., 0., 5000.])
    np.testing.assert_array_equal(ice.covered, closing > 0.)
    assert ice.ledger.calved_m3 == 1850.
    assert areas @ melt == ice.ledger.capped_m3 == 1200.
    assert ice.ledger.residual_m3 == 0.


def test_cold_winter_lowland_snow_can_melt_entirely_or_persist():
    # Same annual mean and rainfall. Longer positive-degree exposure
    # consumes even the snow that accumulated in winter (#1485).
    forcing = _cold(2, precipitation=500., temperature=-4., amplitude=[14., 3.])
    acc, melt, basal = forcing.rates(np.zeros(2))
    assert acc[0] > 0 and melt[0] == acc[0]
    assert acc[1] > melt[1] + basal[1]


def test_uncovered_cold_shelf_cannot_feed_a_neighbouring_sheet():
    points, _, bed, area = _continent(ocean_floor=-250.)
    ocean = bed < 0
    forcing = _cold(len(points), temperature=-30., precipitation=500.)
    _, _, ice = _step(points, area, bed, np.zeros_like(bed), forcing, 100.)
    assert np.any(ocean[ice.bodies[0].domain_nodes])
    assert np.any(ice.covered[ocean] < 1.)
    # At constant cold every snowflake sticks on ice and on bare land.
    # The uncovered ocean share cannot add its snowfall to a glacier.
    retained = 50. * area[ocean] @ ice.covered[ocean]
    assert ice.frozen_precipitation.ocean_retained_m3 == pytest.approx(retained)
    assert ice.ledger.accumulation_m3 * .917 == pytest.approx(50. * area[~ocean].sum() + retained)
