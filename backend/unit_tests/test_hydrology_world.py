"""Hydrology on a World: compute_hydrology over hand-built and generated worlds, and stepped
worlds. The array-level contracts are in test_hydrology.py (#1184)."""

from types import SimpleNamespace

import numpy as np
import pytest
from app import geometry, lithosphere, trace
from app.elevation_lines import line_spacing_rad
from app.hydroclimate import glacier_erosion, breaching, climate, eustasy, hydrology, ice_sheet, lakes
from app.plates import collect_all_accounting_areas_m2
from app.world import World, generate_world, step_world

from .quad_fixtures import quad_plate


def _row(count: int) -> np.ndarray:
    """Column offsets for a row of `count` cells centred on the face."""
    return np.arange(count) - count // 2


def _flow_line_plate(plate_id, theta, elevation):
    """A continental row of cells, one per entry of `theta` (only its length matters)."""
    return quad_plate(plate_id, "continental", columns=_row(len(theta)), elevation=np.asarray(elevation, dtype=float))


def _flow_line_plate_with_lake(plate_id, theta, elevation, lake_depth, glacier_depth=None):
    kw = {}
    if glacier_depth is not None:
        kw["glacier_depth"] = np.asarray(glacier_depth, dtype=float)
    return quad_plate(
        plate_id, "continental", columns=_row(len(theta)), elevation=np.asarray(elevation, dtype=float),
        lake_depth=np.asarray(lake_depth, dtype=float), **kw,
    )


def test_hydrology_forcing_binds_the_same_node_order_without_an_erosion_step(monkeypatch):
    # Deliberately different order and scale for each field, including the air reference height.
    forcing = hydrology.HydrologyForcing(
        precipitation_mm=np.array([900., 120., 540.]),
        temperature_c=np.array([9., -2., 12.]),
        air_temperature_c=np.array([9., -2., 7.]),
        ocean_temperature_c=np.array([4., 14., 12.]),
        air_temperature_elevation_m=np.array([380., 1300., 0.]),
        seasonal_amplitude_c=np.array([6., 22., 3.]),
        glacier_temperature_c=np.array([-2., 5., -10.]),
    )
    world = World(seed=0, plates=[])
    cloud = (np.eye(3), [])
    result = object()

    def capture(w, rain, bed, years, *, node_cloud, seasonal_amplitude_at_nodes, air_temperature_at_nodes,
                ocean_temperature_at_nodes, air_temperature_elevation_at_nodes, glacier_temperature_at_nodes):
        assert w is world and node_cloud is cloud and years == 750
        assert rain is forcing.precipitation_mm and bed is forcing.temperature_c
        assert seasonal_amplitude_at_nodes is forcing.seasonal_amplitude_c
        assert air_temperature_at_nodes is forcing.air_temperature_c
        assert ocean_temperature_at_nodes is forcing.ocean_temperature_c
        assert air_temperature_elevation_at_nodes is forcing.air_temperature_elevation_m
        assert glacier_temperature_at_nodes is forcing.glacier_temperature_c
        return result

    monkeypatch.setattr(hydrology, "compute_hydrology", capture)
    assert hydrology.solve_with_forcing(world, forcing, 750, cloud) is result


def test_compute_hydrology_exposes_wet_precipitation_once_in_external_supply():
    theta = 0.05 * np.arange(40)
    elevation = np.full(40, 300.0)
    elevation[0:15] = -100.0
    elevation[28:31] = -60.0
    prev_lake_depth = np.zeros(40)
    prev_lake_depth[28:31] = 35.0
    world = World(seed=0, plates=[_flow_line_plate_with_lake(0, theta, elevation, prev_lake_depth)])
    precipitation = np.full(40, 800.0)
    fields = hydrology.compute_hydrology(world, precipitation, np.full(40, 15.0), years=100_000)

    wet_fraction = hydrology._lagged_lake_wet_fraction(prev_lake_depth, fields.hypsometry)
    wet_fraction[fields.is_ocean] = 0.0
    areas = fields.hypsometry.area_m2
    expected_direct_rain = float((precipitation / 1000.0 * areas * wet_fraction).sum())
    assert fields.lake_external_wet_precip_m3_per_yr.sum() == pytest.approx(expected_direct_rain)
    assert fields.lake_external_supply_m3_per_yr == pytest.approx(
        fields.lake_external_wet_precip_m3_per_yr
        + fields.lake_external_dry_runoff_m3_per_yr
        + fields.lake_external_meltwater_m3_per_yr
    )


def test_rain_on_ice_bypasses_land_evapotranspiration(monkeypatch):
    theta = 0.002 * np.arange(12)
    elevation = 500.0 - 60.0 * np.arange(12)
    plate = _flow_line_plate(0, theta, elevation)
    glacier = np.zeros(12)
    glacier[0] = 20.0
    plate.set_fields_on_plate(glacier_depth=glacier)
    world = World(seed=0, plates=[plate])
    captured = {}
    original = hydrology._route_external_water_sources

    def capture(elevation, ocean, targets, dry_runoff, wet_precip, meltwater, dry_loss, transit_loss):
        captured["dry_runoff"] = dry_runoff.copy()
        captured["meltwater"] = meltwater.copy()
        return original(elevation, ocean, targets, dry_runoff, wet_precip, meltwater, dry_loss, transit_loss)

    monkeypatch.setattr(hydrology, "_route_external_water_sources", capture)
    fields = hydrology.compute_hydrology(world, np.full(12, 800.0), np.full(12, 15.0), years=0.0)

    area = fields.hypsometry.area_m2[0]
    assert captured["meltwater"].sum() == pytest.approx(0.8 * area)
    assert captured["meltwater"][0] == 0.0
    assert captured["dry_runoff"][0] == 0.0
    assert captured["dry_runoff"][1] < 0.8 * fields.hypsometry.area_m2[1]


@pytest.mark.usefixtures("substep_lakes")
def test_compute_hydrology_passes_capped_substeps_to_lake_solve(monkeypatch):
    # #875 production wiring: with the knob on, compute_hydrology must hand the
    # lake solver lake_substeps(years), not the old single slice.
    seen = {"solves": 0, "forests": 0}
    forest = lakes._lakes_rust.LakeForest

    def native_forest(*args, **kwargs):
        seen["forests"] += 1
        return forest(*args, **kwargs)

    original = lakes.solve_lakes_prognostic

    def spy(*args, **kwargs):
        seen["solves"] += 1
        seen["substeps"] = kwargs.get("substeps", 1)
        return original(*args, **kwargs)

    monkeypatch.setattr(lakes, "solve_lakes_prognostic", spy)
    monkeypatch.setattr(lakes._lakes_rust, "LakeForest", native_forest)
    theta = 0.05 * np.arange(40)
    elevation = np.full(40, 300.0)
    elevation[0:15] = -100.0
    elevation[28:31] = -60.0
    prev_lake_depth = np.zeros(40)
    prev_lake_depth[28:31] = 35.0
    world = World(seed=0, plates=[_flow_line_plate_with_lake(0, theta, elevation, prev_lake_depth)])
    hydrology.compute_hydrology(world, np.full(40, 800.0), np.full(40, 15.0), years=100_000)
    # A dtype change upstream must not silently move production off Rust (#1474).
    assert seen["forests"] == seen["solves"] > 0
    assert seen["substeps"] == hydrology.lake_substeps(100_000.0) == 100


@pytest.mark.usefixtures("march_glaciers")
def test_lake_takes_full_wet_share_including_snow():
    # The lake's direct supply is its FULL wet share -- rain plus snow -- exactly, not a
    # re-weighted slice of dry rain (#806 review). Wet snow enters the whole lake column
    # once, then frozen-season snow may be retained in the capped lake-ice reservoir.
    theta = 0.05 * np.arange(40)
    elevation = np.full(40, 300.0)
    elevation[0:15] = -100.0
    elevation[28:31] = -60.0
    prev_lake_depth = np.zeros(40)
    prev_lake_depth[28:31] = 35.0
    world = World(seed=0, plates=[_flow_line_plate_with_lake(0, theta, elevation, prev_lake_depth)])
    precipitation = np.full(40, 800.0)
    years = 100_000.0
    fields = hydrology.compute_hydrology(
        world, precipitation, np.full(40, -3.0), years=years,
        seasonal_amplitude_at_nodes=np.full(40, 10.0),
    )
    wet_fraction = hydrology._lagged_lake_wet_fraction(prev_lake_depth, fields.hypsometry)
    wet_fraction[fields.is_ocean] = 0.0
    areas = fields.hypsometry.area_m2
    snow = ice_sheet.snow_fraction(np.full(40, -3.0), np.full(40, 10.0))
    assert float(snow.sum()) > 0.0  # the fixture must actually have snow to split
    expected_direct = float((precipitation / 1000.0 * areas * wet_fraction).sum())
    assert expected_direct > 0.0
    assert fields.lake_external_wet_precip_m3_per_yr.sum() == pytest.approx(expected_direct)
    # The lake's frozen share joins its cap once; it must not be booked again as glacier
    # snowmelt. Retained cap snow is bounded by the wet frozen-precipitation input.
    wet_snow_water_m3 = float((snow * precipitation / 1000.0 * areas * wet_fraction).sum()) * years
    assert 0.0 <= fields.lake_water_ledger.cap_snowfall_m3 <= wet_snow_water_m3


def test_seasonal_lake_inputs_leave_dry_land_budyko_pet_unchanged():
    # At 25 C every drop is rain at any seasonal swing (RFC 0015 D1's snow share is 0), so
    # the amplitude must not move dry-land runoff: Budyko PET reads the annual mean.
    theta = 0.05 * np.arange(40)
    elevation = np.linspace(100.0, -100.0, 40)
    world = World(seed=0, plates=[_flow_line_plate(0, theta, elevation)])
    precipitation = np.full(40, 800.0)
    temperature = np.full(40, 25.0)

    steady = hydrology.compute_hydrology(
        world, precipitation, temperature, years=100_000, seasonal_amplitude_at_nodes=np.zeros(40)
    )
    seasonal = hydrology.compute_hydrology(
        world, precipitation, temperature, years=100_000, seasonal_amplitude_at_nodes=np.full(40, 20.0)
    )

    assert seasonal.lake_external_dry_runoff_m3_per_yr == pytest.approx(
        steady.lake_external_dry_runoff_m3_per_yr
    )


def _enclosed_ocean_basin_world(lake_depth_m: float, lake_ice_m: float):
    """The 40-node interior-pit row below, with its 3-node basin (28-30) at -3,000 m holding
    `lake_depth_m` of water under `lake_ice_m` of ice."""
    elevation = np.full(40, 300.0)
    elevation[0:15] = -4_000.0
    elevation[28:31] = -3_000.0
    depth = np.zeros(40)
    depth[28:31] = lake_depth_m
    ice = np.zeros(40)
    ice[28:31] = lake_ice_m
    plate = quad_plate(0, "continental", columns=_row(40), elevation=elevation, lake_depth=depth, lake_ice_m=ice)
    return World(seed=0, plates=[plate]), plate


def test_reclassified_basin_hands_its_lake_water_to_the_ocean_and_closes_the_ledgers(monkeypatch):
    # #758: the moment an enclosed basin becomes ocean, the lake water and lake ice it holds
    # leave the lake reservoirs for the ocean, booked in the lake and land ledgers, and
    # eustasy fills it to sea level from the conserved total budget. The 3-node basin is about
    # 51,000 km^2, so the thresholds are scaled to this fixture once it has stepped as a lake.
    world, plate = _enclosed_ocean_basin_world(lake_depth_m=1_000.0, lake_ice_m=1.5)
    areas = _node_areas(world)
    basin = slice(28, 31)
    # 5 C keeps some lake ice through the step; colder, sublimation in the solve strips it.
    precipitation, temperature, years = np.full(40, 800.0), np.full(40, 5.0), 10_000.0

    def step():
        fields = hydrology.compute_hydrology(world, precipitation, temperature, years=years)
        world.hydrology_cache = fields
        plate.set_fields_on_plate(
            lake_depth=fields.lake_depth, lake_ice_m=fields.lake_ice_m, river_water_m=fields.river_water_m
        )
        return fields

    as_lake = step()
    assert not as_lake.is_ocean[basin].any()
    eustasy.initialize_water_budget(world)
    total_m3 = world.ocean_water_volume_m3
    liquid_m3 = float(np.dot(areas[basin], as_lake.lake_depth[basin]))
    ice_m3 = float(np.dot(areas[basin], as_lake.lake_ice_m[basin]))
    assert liquid_m3 > 0.0 and ice_m3 > 0.0

    monkeypatch.setattr(hydrology, "ENCLOSED_OCEAN_MIN_AREA_KM2", 40_000.0)
    monkeypatch.setattr(hydrology, "ENCLOSED_OCEAN_KEEP_AREA_KM2", 20_000.0)
    fields = step()

    assert fields.is_ocean[basin].all()
    assert not fields.lake_depth[basin].any() and not fields.lake_ice_m[basin].any()
    lake, land = fields.lake_water_ledger, fields.land_water_ledger
    assert lake.melting_m3 >= ice_m3 * (1 - 1e-12)
    assert lake.overflow_out_m3 >= (liquid_m3 + ice_m3) * (1 - 1e-12)
    assert abs(lake.residual_m3) <= 1e-9 * liquid_m3
    assert abs(land.residual_m3) <= 1e-9 * liquid_m3

    # Eustasy: the basin's water is no longer trapped, the ocean fills it to sea level, and
    # the total surface-water budget is unchanged.
    eustasy.update_sea_level(world)
    assert world.ocean_water_volume_m3 == total_m3
    ocean_m3 = eustasy.water_volume_for_sea_level(world, world.sea_level_m)
    solve_tolerance_m3 = eustasy._SOLVE_TOLERANCE_M * float(areas.mean())
    assert ocean_m3 + eustasy.trapped_water_volume_m3(world) == pytest.approx(total_m3, abs=solve_tolerance_m3)
    assert eustasy._ocean_connected_mask(world, plate.collect("elevation"), world.sea_level_m)[basin].all()

    # On the next step it stays ocean, and the ledgers still close.
    again = step()
    assert again.is_ocean[basin].all()
    assert abs(again.lake_water_ledger.residual_m3) <= 1e-9 * liquid_m3
    assert abs(again.land_water_ledger.residual_m3) <= 1e-9 * liquid_m3


def test_reclassified_basin_uses_ocean_mask_on_the_next_climate_step(monkeypatch):
    # Climate runs before hydrology, so the next step picks up the new basin mask (#758).
    from app.hydroclimate import climate

    world, plate = _enclosed_ocean_basin_world(lake_depth_m=1_000.0, lake_ice_m=1.5)
    basin = slice(28, 31)
    precipitation, temperature, years = np.full(40, 800.0), np.full(40, 5.0), 10_000.0

    def step():
        fields = hydrology.compute_hydrology(world, precipitation, temperature, years=years)
        world.hydrology_cache = fields
        plate.set_fields_on_plate(
            lake_depth=fields.lake_depth, lake_ice_m=fields.lake_ice_m, river_water_m=fields.river_water_m
        )
        return fields

    def basin_cells(fields):
        cells = climate.compute_climate(world)
        points = fields.points[basin]
        lat = np.degrees(np.arcsin(points[:, 2] / np.linalg.norm(points, axis=1)))
        lon = np.degrees(np.arctan2(points[:, 1], points[:, 0]))
        rows = np.argmin(np.abs(cells.lat_deg[:, None] - lat[None, :]), axis=0)
        cols = np.argmin(np.abs(cells.lon_deg[:, None] - lon[None, :]), axis=0)
        return cells, rows, cols

    as_lake = step()
    cells, rows, cols = basin_cells(as_lake)
    assert not cells.is_ocean[rows, cols].any()
    assert not np.hypot(cells.current_u[rows, cols], cells.current_v[rows, cols]).any()

    monkeypatch.setattr(hydrology, "ENCLOSED_OCEAN_MIN_AREA_KM2", 40_000.0)
    monkeypatch.setattr(hydrology, "ENCLOSED_OCEAN_KEEP_AREA_KM2", 20_000.0)
    as_ocean = step()
    assert as_ocean.is_ocean[basin].all()
    cells, rows, cols = basin_cells(as_ocean)
    assert cells.is_ocean[rows, cols].all()
    # The isolated basin has no wet-wet faces for the ocean solver to move water
    # across; it is still classified and solved as ocean, with finite zero flow.
    assert np.all(np.isfinite(cells.current_u[rows, cols]))
    assert np.all(np.isfinite(cells.current_v[rows, cols]))
    assert np.hypot(cells.current_u[~cells.is_ocean], cells.current_v[~cells.is_ocean]).max() == 0.0


def test_compute_hydrology_treats_an_interior_pit_as_an_endorheic_basin_that_silts_in():
    d = 0.05
    theta = d * np.arange(40)
    elevation = np.full(40, 300.0)
    elevation[0:15] = -100.0
    elevation[28:31] = -60.0
    plate = _flow_line_plate(0, theta, elevation)
    world = World(seed=0, plates=[plate])

    fields = hydrology.compute_hydrology(world, np.full(40, 800.0), np.full(40, 15.0), years=1_000_000)

    assert fields.is_ocean[0:15].all()
    assert not fields.is_ocean[28:31].any()  # classified land, not a vanishing ocean sink
    # Rain routed into the closed pit pools there and drops sediment onto the wet floor.
    assert fields.lake_depth[28:31].max() > 0.0
    assert fields.silt_deposited[28:31].max() > 0.0


def test_compute_hydrology_breaches_a_shallow_pit_instead_of_ponding_it(monkeypatch):
    # A 20 m deep pit on a 100 m plateau, in a wet climate (2,000 mm/yr at 10 C), so its
    # runoff outpaces a rim-level lake's evaporation. One 100 kyr step carves 30 m of ordinary
    # rock, so with breaching on the rim is notched and the pit drains. With it off, rain
    # ponds there.
    d = 0.05
    theta = d * np.arange(40)
    elevation = np.full(40, 100.0)
    elevation[0:15] = -100.0
    elevation[28:31] = 80.0

    def run(precipitation=2000.0, temperature=10.0, lake_depth=None):
        plate = (
            _flow_line_plate(0, theta, elevation)
            if lake_depth is None
            else _flow_line_plate_with_lake(0, theta, elevation, lake_depth)
        )
        world = World(seed=0, plates=[plate])
        return hydrology.compute_hydrology(world, np.full(40, precipitation), np.full(40, temperature), years=100_000)

    monkeypatch.setattr(hydrology, "BREACH_DEPRESSIONS_ENABLED", False)
    closed = run()
    assert closed.lake_depth[28:31].max() > 0.0
    assert closed.breach_notch_m.shape == (0,)

    monkeypatch.setattr(hydrology, "BREACH_DEPRESSIONS_ENABLED", True)
    breached = run()
    # The notch is cut to the pit's floor and leads lower, so even the low ground inside the
    # pit's cells drains through it (lakes.Lake.drains_at_floor).
    assert breached.lake_depth[28:31].max() == 0.0
    # Closed, the same water keeps rising toward the 100 m rim on the next step, once the
    # pit's cells have merged into one lake.
    monkeypatch.setattr(hydrology, "BREACH_DEPRESSIONS_ENABLED", False)
    closed_again = run(lake_depth=closed.lake_depth)
    assert closed_again.lake_depth[28:31].min() > 10.0
    monkeypatch.setattr(hydrology, "BREACH_DEPRESSIONS_ENABLED", True)
    assert breached.breach_notch_m.max() == pytest.approx(20.0)
    assert np.all(breached.filled_elevation[28:31] <= 80.0)

    # The same pit in a semi-arid climate (800 mm/yr at 15 C) would level off below its rim,
    # so it stays a closed endorheic basin.
    arid = run(precipitation=800.0, temperature=15.0)
    assert arid.lake_depth[28:31].max() > 0.0
    assert not arid.breach_notch_m.any()


def _plateau_pit_run(precipitation_mm: float, temperature_c: float, years: float = 0.0, **kw):
    """The 20 m pit on a 100 m plateau above, by default in a zero-duration pass like
    generation's river bootstrap (#218), with `kw` passed on to compute_hydrology."""
    theta = 0.05 * np.arange(40)
    elevation = np.full(40, 100.0)
    elevation[0:15] = -100.0
    elevation[28:31] = 80.0
    world = World(seed=0, plates=[_flow_line_plate(0, theta, elevation)])
    return hydrology.compute_hydrology(world, np.full(40, precipitation_mm), np.full(40, temperature_c), years=years, **kw)


def _reaches_ocean(fields, node: int) -> bool:
    for _ in range(len(fields.flow_target)):
        if fields.is_ocean[node]:
            return True
        if fields.flow_target[node] < 0:
            return False
        node = int(fields.flow_target[node])
    return False


def test_compute_hydrology_history_years_gives_a_zero_duration_pass_a_breach_budget(monkeypatch):
    # With no time to carve, the wet pit ends its river; `history_years` gives the breach
    # budget a span of its own.
    monkeypatch.setattr(hydrology, "BREACH_DEPRESSIONS_ENABLED", True)
    instant = _plateau_pit_run(2000.0, 10.0)
    assert not instant.breach_notch_m.any()
    assert not _reaches_ocean(instant, 29)

    history = _plateau_pit_run(2000.0, 10.0, history_years=100_000)
    assert history.breach_notch_m.max() == pytest.approx(20.0)
    assert history.lake_depth[28:31].max() == 0.0
    assert _reaches_ocean(history, 29)


def test_compute_hydrology_history_years_does_not_advance_lake_storage(monkeypatch):
    # D1b integrates lake storage over `years`; `history_years` supplies a carving history only.
    monkeypatch.setattr(hydrology, "BREACH_DEPRESSIONS_ENABLED", False)
    instant = _plateau_pit_run(2000.0, 10.0)
    assert not _reaches_ocean(instant, 29)

    history = _plateau_pit_run(2000.0, 10.0, history_years=100_000)
    assert not _reaches_ocean(history, 29)
    assert not history.lake_depth.any()
    assert history.discharge_m3_s[29] == 0.0


@pytest.mark.usefixtures("march_glaciers")
def test_compute_hydrology_history_years_leaves_ice_on_the_zero_length_step(monkeypatch):
    # Cold and snowy: snow makes ice over the step's own `years` only, so a
    # zero-duration pass grows none, whatever span basins get to fill.
    monkeypatch.setattr(hydrology, "BREACH_DEPRESSIONS_ENABLED", True)
    instant = _plateau_pit_run(1000.0, -10.0)
    history = _plateau_pit_run(1000.0, -10.0, history_years=1_000_000)
    np.testing.assert_array_equal(history.glacier_depth, instant.glacier_depth)
    assert not history.glacier_depth.any()
    # Over a real step the same climate does grow ice, so the check above has teeth.
    stepped = _plateau_pit_run(1000.0, -10.0, years=100_000)
    assert stepped.glacier_depth.any()


def test_compute_hydrology_populates_is_sea_once_a_basin_stays_flooded():
    # Same interior-pit fixture as the test above. is_sea is derived from *last* step's own
    # flooded extent (lakes._classify_tier), so it can't promote on the very first pass -- but
    # this tiny synthetic world's implied node_area_km2 (whole-sphere area / 40 nodes) is
    # enormous, so a single wet node held over from a prior step already clears
    # SEA_MIN_FLOODED_AREA_KM2 on the next one.
    d = 0.05
    theta = d * np.arange(40)
    elevation = np.full(40, 300.0)
    elevation[0:15] = -100.0
    elevation[28:31] = -60.0
    plate = _flow_line_plate(0, theta, elevation)
    world = World(seed=0, plates=[plate])

    first = hydrology.compute_hydrology(world, np.full(40, 800.0), np.full(40, 15.0), years=1_000_000)
    assert first.lake_depth[28:31].max() > 0.0
    assert first.is_sea.shape == first.lake_depth.shape
    assert not first.is_sea.any()  # nothing was wet *last* step yet -- can't have promoted

    second_plate = _flow_line_plate_with_lake(0, theta, elevation, first.lake_depth)
    second_world = World(seed=0, plates=[second_plate])
    second = hydrology.compute_hydrology(second_world, np.full(40, 800.0), np.full(40, 15.0), years=1_000_000)
    assert second.lake_depth[28:31].max() > 0.0
    assert second.is_sea[28:31].any()
    assert not second.is_sea[0:15].any()  # ocean itself is never "sea tier" -- is_sea is lake-only


def test_compute_hydrology_end_to_end_on_a_small_synthetic_world():
    # 12 points along a monotonically descending line, the last three underwater --
    # exercises the whole pipeline (basin-spill, flow direction, accumulation, river
    # classification) on a real (if small) node cloud built the same way as the rest of the
    # test suite's synthetic-plate fixtures.
    d = 0.002
    theta = d * np.arange(12)
    elevation = 500.0 - 60.0 * np.arange(12)  # last three points go underwater
    plate = _flow_line_plate(0, theta, elevation)
    world = World(seed=0, plates=[plate])

    precipitation_at_nodes = np.full(12, 800.0)
    temperature_at_nodes = np.full(12, 15.0)  # well above freezing -- no glaciation involved
    fields = hydrology.compute_hydrology(world, precipitation_at_nodes, temperature_at_nodes, years=1)

    assert len(fields.points) == 12
    assert fields.is_ocean.tolist() == [False] * 9 + [True] * 3
    # Every land node should have a full path to the ocean on this simple monotonic line.
    assert np.all(np.isfinite(fields.filled_elevation[~fields.is_ocean]))
    # flow_accum should be non-decreasing heading downhill along this single chain (each
    # node picks up whatever accumulated above it, net of nothing lost here).
    land_accum = fields.flow_accum[~fields.is_ocean]
    assert np.all(np.diff(land_accum) >= -1e-6)


def test_compute_hydrology_spilling_lake_erodes_its_outlet_from_its_own_surface_area():
    # A 22-node line: an upland ramp (0-9) feeding a sink (10) sitting behind a barrier
    # (11-13, peaking at 300) that descends to the ocean (19-21). filled_elevation[10] works
    # out to 200 (the true minimal-bottleneck crossing, confirmed directly against this exact
    # layout) -- lake_depth[10]=160 puts the sink's water surface at 50+160=210, over that
    # cap, so it's actively spilling this step.
    d = 0.002
    theta = d * np.arange(22)
    elevation = np.array(
        [500.0, 480.0, 460.0, 440.0, 420.0, 400.0, 380.0, 360.0, 340.0, 320.0]
        + [50.0]
        + [250.0, 300.0, 260.0, 200.0, 150.0, 100.0, 50.0, 20.0]
        + [-10.0, -50.0, -100.0]
    )
    lake_depth = np.zeros(22)
    lake_depth[10] = 160.0

    plate = _flow_line_plate_with_lake(0, theta, elevation, lake_depth)
    world = World(seed=0, plates=[plate])

    precipitation_at_nodes = np.full(22, 10.0)  # small -- the breach term should dominate
    temperature_at_nodes = np.full(22, 15.0)
    fields = hydrology.compute_hydrology(world, precipitation_at_nodes, temperature_at_nodes, years=1)

    # A single-node lake (only node 10 is above LAKE_MIN_VISIBLE_DEPTH_M), so the breach term
    # there is exactly one component-size's worth of LAKE_BREACH_EROSION_COEFFICIENT --
    # dwarfing the handful of small precip contributions reaching the same node.
    assert fields.flow_accum[10] >= hydrology.LAKE_BREACH_EROSION_COEFFICIENT
    assert fields.flow_accum[10] < hydrology.LAKE_BREACH_EROSION_COEFFICIENT * 1.1


def test_compute_hydrology_spilling_lake_also_erodes_its_own_rim_when_that_is_the_higher_side():
    # The multi-node counterpart to the test above: a two-node basin (floor 10, shore/rim 11)
    # behind a barrier, engineered so the basin's *own* rim member (11, elevation 210) is the
    # higher side of the governing boundary edge -- higher than the far side outside the lake
    # (15, elevation 200) that `max_depth` would otherwise appear to come from (confirmed
    # directly: `lakes.build_lake_hierarchy` on this exact layout gives max_depth=210 via
    # outlet_node_idx=11, not 200 via outlet_target_idx=15). The one-year fixture starts with
    # enough stored water to export surplus through this rim and exercise both erosion sites.
    d = 0.002
    elevation = np.array(
        [500.0, 480.0, 460.0, 440.0, 420.0, 400.0, 380.0, 360.0, 340.0, 320.0]
        + [50.0, 210.0]
        + [250.0, 300.0, 260.0, 200.0, 150.0, 100.0, 50.0, 20.0]
        + [-10.0, -50.0, -100.0, -150.0, -200.0, -250.0, -300.0]
    )
    n = len(elevation)
    theta = d * np.arange(n)
    lake_depth = np.zeros(n)
    lake_depth[10] = 300.0
    plate = _flow_line_plate_with_lake(0, theta, elevation, lake_depth)
    world = World(seed=0, plates=[plate])

    precipitation_at_nodes = np.full(n, 10.0)  # small -- the breach term should dominate
    temperature_at_nodes = np.full(n, 15.0)
    fields = hydrology.compute_hydrology(world, precipitation_at_nodes, temperature_at_nodes, years=1)

    # Both nodes of the two-node basin (floor 10 and partly flooded rim member 11) exceed
    # LAKE_MIN_VISIBLE_DEPTH_M after the prognostic solve, so both sides of the bottleneck
    # carry two nodes' worth of LAKE_BREACH_EROSION_COEFFICIENT (#506).
    assert fields.flow_accum[11] >= 2.0 * hydrology.LAKE_BREACH_EROSION_COEFFICIENT
    assert fields.flow_accum[11] < 2.1 * hydrology.LAKE_BREACH_EROSION_COEFFICIENT
    assert fields.flow_accum[15] >= 2.0 * hydrology.LAKE_BREACH_EROSION_COEFFICIENT
    lake = fields.lake_forest[0]
    assert fields.should_spill[lake.sink_node_idx]
    assert lake.is_spilling
    assert fields.flow_target[lake.sink_node_idx] == lake.outlet_target_idx
    assert fields.discharge_m3_s[lake.outlet_target_idx] > 0.0


def test_breach_surge_drives_flow_accum_but_never_physical_discharge(monkeypatch):
    # The single-node spilling lake above. Its surge rides the legacy flow_accum (erosion's
    # input) but is kept out of discharge_m3_s (issue #355): turning the surge off leaves the
    # discharge exactly unchanged.
    elevation = np.array(
        [500.0, 480.0, 460.0, 440.0, 420.0, 400.0, 380.0, 360.0, 340.0, 320.0]
        + [50.0]
        + [250.0, 300.0, 260.0, 200.0, 150.0, 100.0, 50.0, 20.0]
        + [-10.0, -50.0, -100.0]
    )
    n = len(elevation)
    lake_depth = np.zeros(n)
    lake_depth[10] = 160.0

    def run():
        world = World(seed=0, plates=[_flow_line_plate_with_lake(0, 0.002 * np.arange(n), elevation, lake_depth)])
        return hydrology.compute_hydrology(world, np.full(n, 10.0), np.full(n, 15.0), years=1)

    surged = run()
    assert surged.breach_surge[10] == pytest.approx(hydrology.LAKE_BREACH_EROSION_COEFFICIENT)
    monkeypatch.setattr(hydrology, "LAKE_BREACH_EROSION_COEFFICIENT", 0.0)
    calm = run()
    assert np.all(calm.breach_surge == 0.0)
    assert surged.flow_accum[10] > calm.flow_accum[10] + 0.9 * surged.breach_surge[10]
    assert np.array_equal(surged.discharge_m3_s, calm.discharge_m3_s)
    # External supply now enters storage; only surplus leaves at the hierarchy outlet (#588).
    assert surged.discharge_m3_s[10] == 0.0
    assert surged.lake_water_ledger.residual_m3 == pytest.approx(0.0, abs=1.0e6)


def test_breach_surge_never_sizes_lake_silt(monkeypatch):
    # A spilling lake (sink 10, behind the 11-13 barrier) whose overflow runs into a pit (16)
    # before the ocean. The surge settles in the pit's legacy water_deposited, but silt is
    # sized from the physical inflow (issue #363), so turning the surge off leaves every
    # lake's silt unchanged. Breaching is off so the pit holds water instead of draining.
    elevation = np.array(
        [500.0, 480.0, 460.0, 440.0, 420.0, 400.0, 380.0, 360.0, 340.0, 320.0]
        + [50.0]
        + [250.0, 300.0, 260.0, 200.0, 150.0]
        + [40.0]
        + [120.0, 130.0, 140.0, 130.0, 60.0, 20.0]
        + [-10.0, -50.0, -100.0]
    )
    n = len(elevation)
    lake_depth = np.zeros(n)
    lake_depth[10] = 160.0
    lake_depth[16] = 5.0
    monkeypatch.setattr(hydrology, "BREACH_DEPRESSIONS_ENABLED", False)

    def run():
        world = World(seed=0, plates=[_flow_line_plate_with_lake(0, 0.002 * np.arange(n), elevation, lake_depth)])
        return hydrology.compute_hydrology(world, np.full(n, 2000.0), np.full(n, 5.0), years=1)

    surged = run()
    assert surged.breach_surge[10] > 0.0
    monkeypatch.setattr(hydrology, "LAKE_BREACH_EROSION_COEFFICIENT", 0.0)
    calm = run()
    assert surged.water_deposited[16] > calm.water_deposited[16]  # the surge reached the pit
    assert surged.silt_deposited[16] > 0.0 and surged.silt_deposited[10] > 0.0
    assert np.array_equal(surged.silt_deposited, calm.silt_deposited)


def test_a_lake_sink_stores_external_supply_instead_of_passing_full_inflow():
    # The single-node lake above. External sources reach its storage, while only overflow leaves
    # the lake and enters downstream discharge (issue #588).
    elevation = np.array(
        [500.0, 480.0, 460.0, 440.0, 420.0, 400.0, 380.0, 360.0, 340.0, 320.0]
        + [50.0]
        + [250.0, 300.0, 260.0, 200.0, 150.0, 100.0, 50.0, 20.0]
        + [-10.0, -50.0, -100.0]
    )
    n = len(elevation)
    lake_depth = np.zeros(n)
    lake_depth[10] = 160.0
    world = World(seed=0, plates=[_flow_line_plate_with_lake(0, 0.002 * np.arange(n), elevation, lake_depth)])
    fields = hydrology.compute_hydrology(world, np.full(n, 10.0), np.full(n, 15.0), years=1)

    assert fields.breach_surge[10] > 0.0
    inflow_m3_s = float(fields.discharge_m3_s[fields.flow_target == 10].sum())
    assert inflow_m3_s > 0.0
    # The sink's external supply is now balanced into storage, evaporation and overflow;
    # discharge at the lake itself contains no full-inflow pass-on (#588).
    assert fields.discharge_m3_s[10] == 0.0
    assert fields.lake_water_ledger.residual_m3 == pytest.approx(0.0, abs=1.0e6)


def test_rivers_flow_on_through_a_cold_band_to_the_sea():
    # Warm uplands drain through a band below 0 C on the annual mean to the sea. The band's
    # nodes used to be dead ends where the water froze at WATER_TO_ICE, 1/50,000 of its
    # volume, so nearly all of it was deleted (#355, #519). Now it flows on and reaches the
    # ocean less only the transit loss (RFC 0014 D2(b), #539).
    theta = 0.002 * np.arange(12)
    elevation = 500.0 - 60.0 * np.arange(12)
    temperature = np.where(np.arange(12) < 6, 15.0, -10.0)
    world = World(seed=0, plates=[_flow_line_plate(0, theta, elevation)])
    fields = hydrology.compute_hydrology(world, np.full(12, 800.0), temperature, years=100_000)
    cold_land = (temperature < 0.0) & ~fields.is_ocean
    assert np.all(fields.flow_target[cold_land] >= 0)
    upland_m3_s = float(fields.discharge_m3_s[5])
    keep = np.prod(1.0 - hydrology.river_transit_loss_fraction(temperature[cold_land], np.zeros(int(cold_land.sum()), dtype=bool)))
    assert upland_m3_s > 0.0
    assert float(fields.discharge_m3_s[fields.is_ocean].sum()) >= upland_m3_s * keep * (1.0 - 1e-9)


@pytest.mark.usefixtures("march_glaciers")
def test_discharge_carries_the_ice_ledgers_meltwater_exactly_once_at_any_step_length():
    # An all-land chain under 200 m of melting ice, draining to its lowest node. The discharge
    # arriving at that sink is the ledger's meltwater (surface and basal melt, overflow, capped ice, bare-ground snow; not
    # calving) spread over the step, in m^3/s (issue #355).
    theta = 0.002 * np.arange(12)
    elevation = 900.0 - 60.0 * np.arange(12)
    for years in (100_000, 1_000_000):
        world = World(seed=0, plates=[_flow_line_plate_with_lake(0, theta, elevation, np.zeros(12), glacier_depth=np.full(12, 200.0))])
        fields = hydrology.compute_hydrology(
            world, np.full(12, 100.0), np.full(12, -6.0), years=years, seasonal_amplitude_at_nodes=np.full(12, 18.0)
        )
        ledger = fields.ice.ledger
        sink = fields.flow_target == -1
        assert not np.any(fields.is_ocean) and np.count_nonzero(sink) == 1
        assert ledger.surface_melt_m3 > 0.0 and ledger.basal_melt_m3 > 0.0
        assert fields.lake_external_meltwater_m3_per_yr.sum() > 0.0
        assert np.all(fields.discharge_m3_s >= 0.0)
        # Physical fluxes are ~70x the old model-unit ones, so the lake's absolute
        # residual scales with its throughput (RFC 0015 D1, #789).
        supply_m3 = (
            ledger.meltwater_m3 * lithosphere.RHO_ICE / lithosphere.RHO_WATER
            + fields.lake_external_dry_runoff_m3_per_yr.sum() * years
        )
        assert fields.lake_water_ledger.residual_m3 == pytest.approx(0.0, abs=1e-9 * supply_m3)
        # A reach starts at `Q tau`, so what the river held back of this melt is matched by
        # what its inventory released (#725). The match is to a part per million: the march
        # (RFC 0015 D2, #789) sums hundreds of substep ledgers, and the initial-vs-final
        # reach inventory differs by the transit transient, so single-solve 1e-9 no longer
        # holds.
        # The glacier source also carries rain on the opening ice cover (#1019).
        opening_temperature = ice_sheet.air_temperature_at_elevation(
            np.full(12, -6.0), 0.0, np.full(12, 200.0),
        )
        rain_fraction = 1.0 - ice_sheet.snow_fraction(opening_temperature, np.full(12, 18.0))
        rain_on_ice = float(np.dot(0.1 * rain_fraction, _node_areas(world)))
        glacier_budget = fields.glacier_meltwater_ledger
        snow_budget = fields.bare_snowmelt_ledger
        assert glacier_budget.input_m3 == pytest.approx(
            (ledger.meltwater_m3 - ledger.snow_melted_m3) * lithosphere.RHO_ICE / lithosphere.RHO_WATER
            + rain_on_ice * years,
        )
        assert snow_budget.input_m3 == pytest.approx(
            ledger.snow_melted_m3 * lithosphere.RHO_ICE / lithosphere.RHO_WATER,
        )
        for budget in (glacier_budget, snow_budget):
            assert abs(budget.residual_m3) <= 1e-12 * max(budget.input_m3, 1.0)
        assert (
            fields.lake_external_meltwater_m3_per_yr.sum()
            + fields.lake_external_dry_runoff_m3_per_yr.sum()
            + fields.lake_external_river_storage_m3_per_yr.sum()
        ) == pytest.approx(
            ledger.meltwater_m3 * lithosphere.RHO_ICE / lithosphere.RHO_WATER / years + rain_on_ice, rel=1e-6
        )
        assert fields.lake_external_wet_precip_m3_per_yr.sum() == 0.0
        assert fields.lake_external_dry_runoff_m3_per_yr.sum() == pytest.approx(
            ledger.snow_melted_m3 * lithosphere.RHO_ICE / lithosphere.RHO_WATER / years, rel=1e-6,
        )
        land = fields.land_water_ledger
        assert land.rain_m3 == pytest.approx(rain_on_ice * years)
        assert abs(land.residual_m3) <= 1e-9 * (land.rain_m3 + land.meltwater_m3)


def test_discharge_from_fixed_rainfall_does_not_depend_on_step_length():
    # A warm, ice-free chain to the sea: runoff and the transit loss are both per-year rates,
    # so the same rainfall gives the same discharge at a 100 kyr and a 1 Myr step (issue #355).
    # The legacy flow_accum still loses more water to evaporation on the longer step.
    theta = 0.002 * np.arange(12)
    elevation = 500.0 - 60.0 * np.arange(12)

    def run(years):
        world = World(seed=0, plates=[_flow_line_plate(0, theta, elevation)])
        return hydrology.compute_hydrology(world, np.full(12, 800.0), np.full(12, 20.0), years=years)

    short, long = run(100_000), run(1_000_000)
    land = ~short.is_ocean
    assert np.max(short.discharge_m3_s[land]) > 0.0
    # Rivers hold days of a 100 kyr interval, so only their tiny transient differs (#725).
    assert long.discharge_m3_s == pytest.approx(short.discharge_m3_s, rel=1e-7)
    assert np.max(long.flow_accum[land]) < np.max(short.flow_accum[land])


def _node_areas(world):
    return collect_all_accounting_areas_m2(world.plates, line_spacing_rad(world.node_density))


@pytest.mark.usefixtures("march_glaciers")
def test_compute_hydrology_threads_seasonal_amplitude_into_glacier_melt():
    d = 0.002
    theta = d * np.arange(12)
    elevation = 500.0 - 60.0 * np.arange(12)
    glacier = np.full(12, 200.0)
    precipitation = np.full(12, 1.0)
    temperature = np.full(12, -6.0)

    def run(amplitude):
        world = World(seed=0, plates=[_flow_line_plate_with_lake(0, theta, elevation, np.zeros(12), glacier_depth=glacier)])
        amp = None if amplitude is None else np.full(12, amplitude)
        fields = hydrology.compute_hydrology(world, precipitation, temperature, years=1_000_000, seasonal_amplitude_at_nodes=amp)
        return fields.glacier_depth, fields.ice.ledger

    no_swing, still = run(None)
    assert np.array_equal(no_swing, run(0.0)[0])
    # No degree-days at a -6 C mean with no swing: only the depression feedback's fringe
    # melt, far below a percent of accumulation (RFC 0015 D1-D2, #789).
    assert still.surface_melt_m3 < 0.01 * still.accumulation_m3
    # A -6C mean with an 18C swing has summers well above freezing: the ice melts.
    _, melting = run(18.0)
    assert melting.surface_melt_m3 > 0.0
    assert melting.closing_m3 < still.closing_m3


@pytest.mark.parametrize("cold", [slice(28, 31), slice(33, 34)], ids=["cold-pit", "one-cold-member"])
def test_compute_hydrology_keeps_a_lake_where_its_water_is_cold(cold, monkeypatch):
    # A closed 360 m pit (nodes 28-30) on a 300 m plateau, fed by warm rain on the plateau.
    # Liquid water isn't frozen by the annual mean (RFC 0014 D2(b), #539): water reaching a pit
    # below 0 C pools as a lake there, and a lake with one cold member in its catchment keeps
    # its balance. Both used to dry: the pit's water froze into the ice at WATER_TO_ICE, and
    # `lakes._resolve` dried a whole lake when any member was frozen, so the water its inflow
    # brought was booked nowhere (#519).
    theta = 0.05 * np.arange(40)
    elevation = np.full(40, 300.0)
    elevation[0:15] = -100.0
    elevation[28:31] = -60.0
    temperature = np.full(40, 15.0)
    temperature[cold] = -10.0
    world = World(seed=0, plates=[_flow_line_plate(0, theta, elevation)])

    # Isolate D2(b): D2(c) surface losses can exhaust an unsupplied reservoir over a million years.
    monkeypatch.setattr(hydrology, "LAKE_ICE_SUBLIMATION_M_PER_YR", 0.0)
    fields = hydrology.compute_hydrology(world, np.full(40, 800.0), temperature, years=1_000_000)
    assert not fields.is_ocean[28:31].any()
    assert fields.lake_depth[28:31].max() > 0.0
    lake, land, ice = fields.lake_water_ledger, fields.land_water_ledger, fields.ice.ledger
    assert fields.lake_external_dry_runoff_m3_per_yr[28:31].sum() > 0.0
    assert lake.dry_runoff_m3 > 0.0
    assert lake.glacier_transfer_m3 == 0.0
    assert ice.closing_m3 <= ice.opening_m3 + ice.accumulation_m3
    assert abs(lake.residual_m3) <= 1e-9 * lake.external_supply_m3
    assert abs(land.residual_m3) <= 1e-9 * (land.rain_m3 + land.meltwater_m3)


def test_compute_hydrology_sublimates_covered_lake_ice_and_closes_its_ledger(monkeypatch):
    theta = 0.05 * np.arange(40)
    elevation = np.full(40, 300.0)
    elevation[0:15] = -100.0
    elevation[28:31] = -60.0
    temperature = np.full(40, 15.0)
    temperature[28:31] = -10.0
    precipitation = np.full(40, 100.0)
    world = World(seed=0, plates=[_flow_line_plate(0, theta, elevation)])
    years = 1_000.0
    monkeypatch.setattr(hydrology, "LAKE_ICE_SUBLIMATION_M_PER_YR", 1e-4)

    with_sublimation = hydrology.compute_hydrology(
        world, precipitation, temperature, years=years, seasonal_amplitude_at_nodes=np.zeros(40)
    )
    monkeypatch.setattr(hydrology, "LAKE_ICE_SUBLIMATION_M_PER_YR", 0.0)
    without_sublimation = hydrology.compute_hydrology(
        world, precipitation, temperature, years=years, seasonal_amplitude_at_nodes=np.zeros(40)
    )

    assert with_sublimation.lake_depth[28:31].max() > 0.0
    assert np.any(with_sublimation.lake_ice_m[28:31] > 0.0)
    world.hydrology_cache = with_sublimation
    visible_cap = hydrology.sample_perennial_lake_ice(world, with_sublimation.points)
    np.testing.assert_array_equal(visible_cap, with_sublimation.lake_ice_m > 0.0)
    assert with_sublimation.lake_water_ledger.sublimation_m3 > 0.0
    assert without_sublimation.lake_water_ledger.sublimation_m3 == 0.0
    assert abs(with_sublimation.lake_water_ledger.residual_m3) <= 1e-9 * (
        with_sublimation.lake_water_ledger.external_supply_m3
    )


def _cold_pit(prior_ice_m=0.0):
    # A one-cell closed pit (node 29, 360 m deep) in a cold, dry band on a 300 m plateau. Warm
    # rain beyond the band runs off into it. With no seasonal swing its water is ice-covered all
    # year, so it loses water only by sublimation.
    elevation = np.full(40, 300.0)
    elevation[0:15] = -100.0
    elevation[29] = -60.0
    temperature = np.full(40, 15.0)
    temperature[22:37] = -3.0
    precipitation = np.where(temperature < 0.0, 0.0, 800.0)
    lake_ice = np.zeros(40)
    lake_ice[29] = prior_ice_m
    plate = quad_plate(0, "continental", columns=_row(40), elevation=elevation, lake_ice_m=lake_ice)
    return World(seed=0, plates=[plate]), plate, precipitation, temperature


def _step_cold_pit(world, plate, precipitation, temperature, years, amplitude_c=0.0):
    fields = hydrology.compute_hydrology(
        world, precipitation, temperature, years=years, seasonal_amplitude_at_nodes=np.full(40, amplitude_c)
    )
    plate.set_fields_on_plate(
        lake_depth=fields.lake_depth, lake_ice_m=fields.lake_ice_m,
        glacier_depth=fields.glacier_depth, river_water_m=fields.river_water_m,
    )
    return fields


@pytest.mark.usefixtures("march_glaciers")
def test_marched_hydrology_routes_warm_rain_into_a_cold_lake(monkeypatch):
    world, _, precipitation, temperature = _cold_pit()
    monkeypatch.setattr(hydrology, "LAKE_ICE_SUBLIMATION_M_PER_YR", 0.0)

    fields = hydrology.compute_hydrology(world, precipitation, temperature, years=250)

    assert fields.lake_depth[29] > 0.0
    assert fields.lake_external_dry_runoff_m3_per_yr[29] > 0.0
    assert fields.lake_water_ledger.dry_runoff_m3 > 0.0
    assert fields.lake_water_ledger.glacier_transfer_m3 == 0.0
    assert fields.ice.ledger.closing_m3 == 0.0
    assert abs(fields.lake_water_ledger.residual_m3) <= 1e-9 * fields.hypsometry.area_m2[29]
    assert abs(fields.land_water_ledger.residual_m3) <= 1e-9 * (
        fields.land_water_ledger.rain_m3 + fields.land_water_ledger.meltwater_m3
    )


@pytest.mark.usefixtures("march_glaciers")
@pytest.mark.parametrize("case", ["advancing", "capped", "frozen-to-bed", "warm-cap"])
def test_lake_cap_hands_off_by_mass_only_when_glacier_can_own_it(case, monkeypatch):
    world, plate, precipitation, temperature = _cold_pit(prior_ice_m=1.0)
    precipitation[:] = 0.0
    temperature[:] = -3.0 if case == "frozen-to-bed" else 10.0
    advance_depth = {"advancing": 20.0, "capped": hydrology.GLACIER_MAX_DEPTH_M}.get(case, 0.0)
    depth = np.zeros(40)
    if advance_depth > 0.0:
        depth[29] = 4.0
    plate.set_fields_on_plate(lake_depth=depth)
    original_march = hydrology._march_glacier

    def advance_over_lake(*args, **kwargs):
        closing, melt, step = original_march(*args, **kwargs)
        if advance_depth > 0.0:
            closing[29] = step.thickness[29] = advance_depth
            step.covered[29] = 1.0
            growth = advance_depth * _node_areas(world)[29]
            step.ledger.accumulation_m3 += growth
            step.ledger.closing_m3 += growth
        return closing, melt, step

    monkeypatch.setattr(hydrology, "_march_glacier", advance_over_lake)
    fields = hydrology.compute_hydrology(world, precipitation, temperature, years=250)
    area = _node_areas(world)[29]
    transfer = 0.0 if case == "warm-cap" else area
    ice_ledger = fields.ice.ledger
    lake_ledger = fields.lake_water_ledger
    assert lake_ledger.glacier_transfer_m3 == pytest.approx(transfer)
    assert fields.land_water_ledger.lake_to_glacier_m3 == pytest.approx(transfer)
    assert fields.glacier_water_ledger.lake_cap_transfer_m3 == pytest.approx(transfer)
    assert ice_ledger.lake_cap_transfer_m3 * ice_sheet.RHO_ICE / ice_sheet.RHO_WATER == pytest.approx(transfer)
    if transfer > 0.0:
        assert fields.lake_ice_m[29] == 0.0
    uncapped_depth = advance_depth + transfer / area / hydrology.LAKE_ICE_DENSITY_RATIO
    expected_depth = min(uncapped_depth, hydrology.GLACIER_MAX_DEPTH_M)
    assert fields.glacier_depth[29] == pytest.approx(expected_depth)
    assert fields.ice.ice_release_depth_m[29] == pytest.approx(uncapped_depth - expected_depth)
    assert fields.ice.bare_snowmelt_depth_m[29] == pytest.approx(0.0)
    for ledger in (lake_ledger, ice_ledger, fields.land_water_ledger, fields.glacier_water_ledger):
        assert abs(ledger.residual_m3) <= 1e-9 * area


@pytest.mark.usefixtures("march_glaciers")
@pytest.mark.parametrize(("precipitation_mm", "transfers"), [(650.0, False), (1000.0, True)])
def test_bed_frozen_cap_handoff_uses_the_march_snow_input(precipitation_mm, transfers, monkeypatch):
    world, _, precipitation, temperature = _cold_pit(prior_ice_m=1.0)
    precipitation[:] = 0.0
    precipitation[29] = precipitation_mm
    temperature[:] = 0.0
    wet_fraction = np.zeros(40)
    wet_fraction[29] = 1.0
    monkeypatch.setattr(hydrology, "_lagged_lake_wet_fraction", lambda *_: wet_fraction)
    _hold_lake_surface_at_air_temperature(monkeypatch)

    fields = hydrology.compute_hydrology(world, precipitation, temperature, 1.0, seasonal_amplitude_at_nodes=np.ones(40))

    area = fields.hypsometry.area_m2[29]
    half_precipitation_m3 = 0.5 * precipitation_mm / 1000.0 * area
    lake, glacier = fields.lake_water_ledger, fields.glacier_water_ledger
    assert lake.glacier_transfer_m3 == pytest.approx(area if transfers else 0.0)
    assert lake.wet_precip_m3 == pytest.approx(half_precipitation_m3)
    assert glacier.external_input_m3 == pytest.approx(half_precipitation_m3)
    assert abs(hydrology.full_land_water_residual_m3(fields.land_water_ledger, glacier)) <= 1e-9 * area


@pytest.mark.usefixtures("march_glaciers")
def test_partly_wet_cell_partitions_snow_between_lake_and_glacier(monkeypatch):
    world, plate, precipitation, temperature = _cold_pit()
    precipitation[:] = 0.0
    precipitation[29] = 5.0
    opening_lake = np.zeros(40)
    opening_lake[29] = 4.0
    plate.set_fields_on_plate(lake_depth=opening_lake)
    _hold_lake_surface_at_air_temperature(monkeypatch)
    monkeypatch.setattr(hydrology, "LAKE_ICE_SUBLIMATION_M_PER_YR", 0.0)
    fields = hydrology.compute_hydrology(world, precipitation, temperature, years=1.0)
    wet = hydrology._lagged_lake_wet_fraction(opening_lake, fields.hypsometry)[29]
    assert 0.0 < wet < 1.0
    snow_m3 = precipitation[29] / 1000.0 * fields.hypsometry.area_m2[29]
    lake, glacier = fields.lake_water_ledger, fields.glacier_water_ledger
    assert lake.wet_precip_m3 == pytest.approx(snow_m3 * wet)
    assert 0.0 <= lake.cap_snowfall_m3 <= lake.wet_precip_m3
    assert glacier.external_input_m3 == pytest.approx(snow_m3 * (1.0 - wet))
    assert abs(lake.residual_m3) <= 1e-8 * snow_m3
    assert abs(hydrology.full_land_water_residual_m3(fields.land_water_ledger, glacier)) <= 1e-8 * snow_m3


def test_wet_snow_cannot_make_a_cap_without_any_frozen_surface_time(monkeypatch):
    world, plate, precipitation, temperature = _cold_pit()
    precipitation[:] = 0.0
    precipitation[29] = 800.0
    temperature[:] = 0.25
    opening_lake = np.zeros(40)
    opening_lake[29] = 4.0
    plate.set_fields_on_plate(lake_depth=opening_lake)
    _hold_lake_surface_at_air_temperature(monkeypatch)
    monkeypatch.setattr(hydrology, "LAKE_ICE_SUBLIMATION_M_PER_YR", 0.0)

    fields = _step_cold_pit(world, plate, precipitation, temperature, 1.0)

    assert fields.lake_water_ledger.cap_snowfall_m3 == 0.0
    assert fields.lake_ice_m[29] == 0.0


@pytest.mark.parametrize("closing_geometry", [False, True], ids=["one-step-lag", "same-step-spill"])
def test_advancing_glacier_displaces_lake_water_by_mass(closing_geometry, monkeypatch):
    world, plate, precipitation, temperature = _cold_pit()
    precipitation[:] = 0.0
    temperature[:] = 0.0
    _hold_lake_surface_at_air_temperature(monkeypatch)
    monkeypatch.setattr(hydrology, "LAKE_ICE_SUBLIMATION_M_PER_YR", 0.0)
    monkeypatch.setattr(hydrology, "LAKES_USE_CLOSING_GLACIER_ICE", closing_geometry)
    opening_lake = np.zeros(40)
    opening_lake[29] = 4.0
    plate.set_fields_on_plate(lake_depth=opening_lake)
    original_march = hydrology._march_glacier

    def advance_over_pit(*args, **kwargs):
        closing, melt, step = original_march(*args, **kwargs)
        added_depth = 500.0 - closing[29]
        closing[29] = step.thickness[29] = 500.0
        step.covered[29] = 1.0
        growth = added_depth * _node_areas(world)[29]
        step.ledger.accumulation_m3 += growth
        step.ledger.closing_m3 += growth
        return closing, melt, step

    monkeypatch.setattr(hydrology, "_march_glacier", advance_over_pit)
    first = _step_cold_pit(world, plate, precipitation, temperature, 250)
    assert first.glacier_depth[29] == 500.0
    assert first.lake_ice_m[29] == 0.0

    if closing_geometry:
        displaced = first
        expected_depth = opening_lake[29]
    else:
        assert first.lake_depth[29] > 0.0
        displaced = _step_cold_pit(world, plate, precipitation, temperature, 250)
        expected_depth = first.lake_depth[29]
    assert displaced.hypsometry.glacier_mask[29]
    assert displaced.hypsometry.elevation[29] == pytest.approx(first.elevation[29] + 500.0)
    assert displaced.flow_target[29] >= 0
    assert displaced.lake_depth[29] == 0.0
    assert displaced.lake_ice_m[29] == 0.0
    exported = displaced.lake_water_ledger.overflow_out_m3
    assert exported == pytest.approx(expected_depth * displaced.hypsometry.area_m2[29])
    assert abs(displaced.land_water_ledger.residual_m3) <= 1e-9 * exported
    assert abs(displaced.lake_water_ledger.residual_m3) <= 1e-9 * exported


def _hold_lake_surface_at_air_temperature(monkeypatch):
    """Take lake water temperature from the air at the bed, as #754's level-lag knockout did,
    so last step's water level can't change this step's climate."""
    monkeypatch.setattr(
        hydrology, "_lake_water_surface_temperature_c",
        lambda air_c, ocean_c, is_ocean, *_: np.where(is_ocean, ocean_c, air_c),
    )


def test_lake_ice_sublimation_grows_with_step_length_at_its_closed_form_rate(monkeypatch):
    # Sublimation used to be charged after the lake solve, through an integral that saturated,
    # so a cold lake lost about 42 m whatever the step length (#754). It's now a loss in the
    # solve's implicit balance: the rate times the solved wet area times the step. From one
    # settled state, the lake loses 1,000 times as much in 1 Myr as in 1 kyr (#757).
    _hold_lake_surface_at_air_temperature(monkeypatch)
    world, plate, precipitation, temperature = _cold_pit()
    for _ in range(3):
        _step_cold_pit(world, plate, precipitation, temperature, 100_000.0)
    settled = {
        name: plate.collect(name).copy()
        for name in ("lake_depth", "lake_ice_m", "glacier_depth", "river_water_m")
    }
    sublimated_m3 = {}
    for years in (1_000.0, 100_000.0, 1_000_000.0):
        plate.set_fields_on_plate(**settled)
        fields = _step_cold_pit(world, plate, precipitation, temperature, years)
        column = fields.lake_depth + fields.lake_ice_m
        assert np.flatnonzero(column > 0.0).tolist() == [29]
        level = fields.hypsometry.level_from_depth(column[[29]], np.array([29]))[0]
        wet_area_m2 = fields.hypsometry.wet_area(level, np.array([29]))
        ledger = fields.lake_water_ledger
        assert ledger.sublimation_m3 == pytest.approx(
            hydrology.LAKE_ICE_SUBLIMATION_M_PER_YR * wet_area_m2 * years, rel=1e-9
        )
        assert ledger.evaporation_m3 == 0.0  # no open-water season
        assert abs(ledger.residual_m3) <= 1e-9 * ledger.external_supply_m3
        sublimated_m3[years] = ledger.sublimation_m3
    assert sublimated_m3[100_000.0] / sublimated_m3[1_000.0] == pytest.approx(100.0, rel=1e-6)
    assert sublimated_m3[1_000_000.0] / sublimated_m3[1_000.0] == pytest.approx(1_000.0, rel=1e-6)


def test_rain_on_a_thawing_lake_cap_reaches_the_same_lake_as_rain_on_liquid():
    # Last step's lake is its liquid and ice together, since floating ice displaces its own
    # mass of water. Every lagged reader (wet area for rain, water-surface temperature, spill
    # routing, river reaches) must see that column, as the solve does, or rain on a lake frozen
    # to its bed is routed as dry-land runoff (#757 review).
    def step(lake_depth, lake_ice):
        elevation = np.full(40, 300.0)
        elevation[0:15] = -100.0
        elevation[29] = 100.0
        temperature = np.full(40, 15.0)
        temperature[22:37] = 2.0
        depth, ice = np.zeros(40), np.zeros(40)
        depth[29], ice[29] = lake_depth, lake_ice
        plate = quad_plate(
            0, "continental", columns=_row(40), elevation=elevation, lake_depth=depth, lake_ice_m=ice
        )
        return hydrology.compute_hydrology(
            World(seed=0, plates=[plate]), np.full(40, 800.0), temperature, years=100_000.0,
            seasonal_amplitude_at_nodes=np.zeros(40),
        )

    liquid, frozen = step(1.0, 0.0), step(0.0, 1.0)
    assert frozen.lake_external_wet_precip_m3_per_yr[29] > 0.0
    for name in ("lake_external_wet_precip_m3_per_yr", "lake_external_supply_m3_per_yr", "lake_depth", "lake_ice_m"):
        np.testing.assert_allclose(getattr(frozen, name), getattr(liquid, name), rtol=1e-12, atol=1e-12)
    assert frozen.lake_water_ledger.sublimation_m3 == pytest.approx(liquid.lake_water_ledger.sublimation_m3, rel=1e-12)


@pytest.mark.parametrize("lagged_surface", [False, True], ids=["fixed-surface", "lagged-surface"])
def test_cold_closed_lake_reaches_one_level_whatever_its_prior_ice(lagged_surface, monkeypatch):
    # With sublimation charged after the solve, this pit filled to its rim and was stripped
    # whenever its stored ice sat on equilibrium, so at fixed climate it went from full to
    # empty every step (#754). In the solve, sublimation balances supply at one level, and the
    # ice layer is a split of that column, so prior ice changes neither (#757). The lagged run
    # adds a seasonal swing, so the ice-free share, and with it evaporation against
    # sublimation, follows the water-surface temperature that last step's level sets.
    amplitude_c = 6.0 if lagged_surface else 0.0
    if not lagged_surface:
        _hold_lake_surface_at_air_temperature(monkeypatch)
    runs = []
    for prior_ice_m in (0.0, hydrology.LAKE_ICE_MAX_THICKNESS_M * hydrology.LAKE_ICE_DENSITY_RATIO):
        world, plate, precipitation, temperature = _cold_pit(prior_ice_m)
        runs.append([
            _step_cold_pit(world, plate, precipitation, temperature, 100_000.0, amplitude_c) for _ in range(6)
        ])
    for steps in runs:
        column = np.array([fields.lake_depth[29] + fields.lake_ice_m[29] for fields in steps])
        assert column.min() > 0.0  # never stripped
        # The implicit solve approaches its level from one side, so it never swings back.
        changes = np.diff(column)
        significant = np.abs(changes) > 1e-12 * column[-1]
        assert np.all(np.sign(changes[significant]) == np.sign(changes[0]))
        # Each step closes most of the remaining gap, with or without the lagged feedback.
        later = np.abs(changes[1:])[significant[1:]]
        assert np.all(later[1:] <= 0.1 * later[:-1])
        assert abs(changes[-1]) <= 1e-9 * column[-1]
        assert abs(steps[-1].lake_depth[29] - steps[-2].lake_depth[29]) <= 1e-9 * column[-1]
        final = steps[-1].lake_water_ledger
        assert final.overflow_out_m3 == 0.0
        assert final.evaporation_m3 + final.sublimation_m3 == pytest.approx(final.external_supply_m3, rel=1e-6)
        assert final.sublimation_m3 > 0.0
        assert (final.evaporation_m3 > 0.0) == lagged_surface  # only the swing opens an ice-free season
        for fields in steps:
            ledger, land = fields.lake_water_ledger, fields.land_water_ledger
            assert abs(ledger.residual_m3) <= 1e-9 * ledger.external_supply_m3
            assert abs(land.residual_m3) <= 1e-9 * (land.rain_m3 + land.meltwater_m3)
    # With the lag, the first step's surface temperature reads the opening column, prior ice
    # included, so that step's level differs by a few percent; one step later it doesn't.
    first, rel = (1, 1e-2)
    for no_ice, full_ice in zip(runs[0][first:], runs[1][first:]):
        for name in ("lake_depth", "lake_ice_m"):
            assert getattr(full_ice, name)[29] == pytest.approx(getattr(no_ice, name)[29], rel=rel)
    for name in ("lake_depth", "lake_ice_m"):
        assert getattr(runs[1][-1], name)[29] == pytest.approx(getattr(runs[0][-1], name)[29], rel=1e-9)


@pytest.mark.parametrize(
    "cold", [slice(28, 31), slice(33, 34), slice(20, 34)], ids=["cold-pit", "one-cold-member", "cold-band"]
)
def test_compute_hydrology_delivers_every_drop_of_liquid_water_past_cold_nodes(cold, monkeypatch):
    # The closed pit of the test above, with evaporation off and every warm node at 0 C, so no
    # water is lost from lakes or in transit (river_transit_loss_fraction is 0 at or below
    # 0 C). The pit fills to its rim in the first step; from then on every m^3 of liquid
    # runoff and meltwater must reach the ocean, wherever the cold nodes are (RFC 0014 D2(b),
    # #539). On main the frozen nodes deleted 58% (cold pit), 4% (one cold member) and 53%
    # (cold band) of it.
    monkeypatch.setattr(breaching, "open_water_evaporation_mm", lambda t: np.zeros_like(np.asarray(t, dtype=float)))
    monkeypatch.setattr(hydrology, "LAKE_ICE_SUBLIMATION_M_PER_YR", 0.0)
    theta = 0.05 * np.arange(40)
    elevation = np.full(40, 300.0)
    elevation[0:15] = -100.0
    elevation[28:31] = -60.0
    temperature = np.zeros(40)
    # Below freezing on the annual mean (the D2(b) point) but mild enough with the 10 C
    # swing that its snow melts in the step: at -10 C physical ice (RFC 0015 D1, #789)
    # would sheet over in kyr and eat this bathtub sea, which is G4's problem, not this
    # test's.
    temperature[cold] = -2.0
    precipitation = np.full(40, 800.0)
    # A 10 C seasonal swing so the 0 C plateau gets rain as well as snow (RFC 0015 D1,
    # #789): at no swing a 0 C mean sits below the 1 C rain-snow threshold and nothing
    # is liquid.
    amplitude = np.full(40, 10.0)
    plate = _flow_line_plate(0, theta, elevation)
    world = World(seed=0, plates=[plate])
    years = 10_000.0

    for _ in range(2):
        opening_column = plate.collect("lake_depth") + plate.collect("lake_ice_m")
        fields = hydrology.compute_hydrology(
            world, precipitation, temperature, years=years, seasonal_amplitude_at_nodes=amplitude
        )
        plate.set_fields_on_plate(
            lake_depth=fields.lake_depth, lake_ice_m=fields.lake_ice_m,
            glacier_depth=fields.glacier_depth, river_water_m=fields.river_water_m,
        )
    assert fields.lake_depth[28:31].min() > 0.0  # the pit holds a lake
    # With the march off, dry-land rain and the full wet precipitation supply the water.
    wet = hydrology._lagged_lake_wet_fraction(opening_column, fields.hypsometry)
    dry_rain = (1.0 - ice_sheet.snow_fraction(temperature, amplitude)) * precipitation
    source_mm = np.where(fields.is_ocean, 0.0, wet * precipitation + (1.0 - wet) * dry_rain)
    source_m3 = float(np.dot(source_mm / 1000.0, fields.hypsometry.area_m2))
    assert fields.land_water_ledger.rain_m3 == pytest.approx(source_m3 * years)
    ocean_m3 = float(fields.discharge_m3_s[fields.is_ocean].sum()) * hydrology.SECONDS_PER_YEAR
    ledger = fields.lake_water_ledger
    river = fields.river_water_ledger
    # Physical ice (RFC 0015 D1, #789) stores kyr of snowfall within a step, so the glacier's
    # own storage change -- grown ice plus calved export, in water -- belongs in the balance;
    # under model units it was small enough to leave out.
    ice = fields.ice.ledger
    ice_storage_m3_per_year = (
        (ice.closing_m3 - ice.opening_m3 + ice.calved_m3)
        * lithosphere.RHO_ICE / lithosphere.RHO_WATER / years
    )
    stored_or_lost_m3_per_year = (
        ledger.storage_change_m3 + ledger.ice_storage_change_m3 + ledger.evaporation_m3
        + ledger.sublimation_m3 + river.final_storage_m3 - river.initial_storage_m3
    ) / years + ice_storage_m3_per_year
    assert ocean_m3 == pytest.approx(source_m3 - stored_or_lost_m3_per_year, rel=1e-9)
    assert abs(ledger.residual_m3) <= 1e-9 * ledger.external_supply_m3


@pytest.mark.usefixtures("march_glaciers")
def test_compute_hydrology_banks_a_cold_chains_snow_as_ice():
    # Same 12-node monotonic-descent chain as the end-to-end test, just below freezing (-3C)
    # with no seasonal swing: every drop falls as snow and none melts, so no liquid water
    # reaches the ocean and the snow stays on the ground as ice (issue #353: gathered into its
    # ice body).
    d = 0.002
    theta = d * np.arange(12)
    elevation = 500.0 - 60.0 * np.arange(12)
    plate = _flow_line_plate(0, theta, elevation)
    world = World(seed=0, plates=[plate])

    fields = hydrology.compute_hydrology(world, np.full(12, 800.0), np.full(12, -3.0), years=1_000_000)
    ledger = fields.ice.ledger
    # Only a trace of the ice's own meltwater moves; no rain does.
    ocean_m3 = float(fields.discharge_m3_s[fields.is_ocean].sum()) * hydrology.SECONDS_PER_YEAR * 1_000_000
    assert ocean_m3 <= ledger.meltwater_m3 * (1.0 + 1e-9)
    assert ledger.accumulation_m3 > 0.0
    assert float(np.dot(fields.glacier_depth, _node_areas(world))) == pytest.approx(ledger.closing_m3)


@pytest.mark.usefixtures("march_glaciers")
def test_compute_hydrology_snows_on_an_ice_cap_above_freezing_but_lets_its_water_drain():
    # Same 12-node descending chain as the cold-chain test, at a sampled temperature of
    # +2C -- above freezing. A bare chain routes rain to the sea. An otherwise-identical chain
    # that already carries a real ice cap (200 m of glacier) still takes its precipitation as
    # snow, but liquid water on it isn't frozen in place: it drains downhill. Freezing it there let a river rebuild a warm ice plug every step (#503).
    d = 0.002
    theta = d * np.arange(12)
    elevation = 500.0 - 60.0 * np.arange(12)  # last two nodes are below sea level -> ocean
    warm = np.full(12, 2.0)
    precip = np.full(12, 800.0)

    bare = _flow_line_plate(0, theta, elevation)
    bare_fields = hydrology.compute_hydrology(World(seed=0, plates=[bare]), precip, warm, years=1_000_000)
    bare_land = ~bare_fields.is_ocean
    assert np.any(bare_fields.flow_target[bare_land] >= 0)  # control: warm -> rivers route downhill
    assert bare_fields.water_deposited[bare_fields.is_ocean].sum() > 0.0  # control: rain reaches the sea

    iced = _flow_line_plate_with_lake(0, theta, elevation, np.zeros(12), glacier_depth=np.full(12, 200.0))
    iced_fields = hydrology.compute_hydrology(World(seed=0, plates=[iced]), precip, warm, years=1_000_000)
    iced_land = ~iced_fields.is_ocean
    assert np.all(iced_fields.flow_target[iced_land] >= 0)  # water on the warm cap drains downhill
    assert iced_fields.ice.ledger.accumulation_m3 > 0.0  # the precipitation still lands as snow


def test_group_rivers_on_a_real_monotonic_chain_is_one_unbranched_network():
    # Reuses the same 12-node monotonic-descent fixture as the compute_hydrology end-to-end
    # test above -- a single chain has no confluence, so grouping it should yield exactly one
    # network with zero tributaries, mouthing into the ocean.
    d = 0.002
    theta = d * np.arange(12)
    elevation = 500.0 - 60.0 * np.arange(12)
    plate = _flow_line_plate(0, theta, elevation)
    world = World(seed=0, plates=[plate])

    fields = hydrology.compute_hydrology(world, np.full(12, 800.0), np.full(12, 15.0), years=1_000_000)
    rivers = hydrology.group_rivers(fields)

    assert len(rivers) == 1
    assert rivers[0].num_tributaries == 0
    assert rivers[0].mouth_type == "ocean"
    assert fields.is_ocean[fields.flow_target[rivers[0].mouth_idx]]


def _grid_xyz(height, width):
    lat_deg = 90.0 - (np.arange(height) + 0.5) * (180.0 / height)
    lon_deg = -180.0 + (np.arange(width) + 0.5) * (360.0 / width)
    lat_grid = np.repeat(lat_deg[:, None], width, axis=1)
    lon_grid = np.repeat(lon_deg[None, :], height, axis=0)
    return geometry.latlon_to_xyz(np.radians(lat_grid), np.radians(lon_grid))


def test_sample_is_ocean_and_is_sea_healpix_mode_agree_closely_with_kdtree():
    world = generate_world(30, num_plates=8)
    # A short step: the assertions only need a populated hydrology cache and compare the
    # two modes against the same world, so a full 1 Myr march (thousands of substeps)
    # buys nothing (#806: this test alone cost ~20 min).
    step_world(world, 10_000)  # populates world.hydrology_cache
    world_xyz = _grid_xyz(31, 61)
    fallback = np.zeros((31, 61), dtype=bool)

    world.node_cloud_resample_mode = "kdtree"
    ocean_kd = hydrology.sample_is_ocean(world, world_xyz, fallback)
    sea_kd = hydrology.sample_is_sea(world, world_xyz, fallback)

    world.node_cloud_resample_mode = "healpix"
    ocean_hp = hydrology.sample_is_ocean(world, world_xyz, fallback)
    sea_hp = hydrology.sample_is_sea(world, world_xyz, fallback)

    assert (ocean_kd == ocean_hp).mean() > 0.95
    assert (sea_kd == sea_hp).mean() > 0.95


def test_nearest_hydro_node_idx_cache_does_not_cross_contaminate_between_modes():
    """The single-entry snapshot query cache must key on `resample_mode` too --
    otherwise a "kdtree" call followed immediately by a "healpix" call against the identical
    `(hydro, query_xyz)` would incorrectly serve the first mode's stale result."""
    world = generate_world(31, num_plates=8)
    # A short step: only a populated cache is needed, not a marched world (#806).
    step_world(world, 10_000)
    hydro = world.hydrology_cache
    world_xyz = _grid_xyz(21, 41)

    idx_kd = hydrology._nearest_hydro_node_idx(hydro, world_xyz, "kdtree")
    hydrology._nearest_hydro_node_idx(hydro, world_xyz, "healpix")  # overwrites the single-entry cache
    idx_kd_again = hydrology._nearest_hydro_node_idx(hydro, world_xyz, "kdtree")

    assert np.array_equal(idx_kd, idx_kd_again)  # re-fetching "kdtree" wasn't clobbered by the "healpix" call
    tree = hydrology._ocean_node_tree(hydro)
    _, expected_kd = tree.query(world_xyz.reshape(-1, 3), workers=1)
    assert np.array_equal(idx_kd, expected_kd)


def test_sample_is_ocean_fallback_before_first_hydrology_pass_is_mode_independent():
    world = generate_world(32, num_plates=8, cratons_first=False)  # no step_world -- no hydrology_cache yet
    world_xyz = _grid_xyz(11, 21)
    fallback = np.zeros((11, 21), dtype=bool)
    fallback[0, 0] = True

    for mode in ("kdtree", "healpix"):
        world.node_cloud_resample_mode = mode
        result = hydrology.sample_is_ocean(world, world_xyz, fallback)
        assert np.array_equal(result, fallback)


@pytest.mark.usefixtures("march_glaciers")
def test_ice_ledger_closes_across_steps_and_meltwater_never_refreezes_as_river_ice():
    # Cold, snowy uplands above a band whose summers melt snow. That meltwater used to settle on
    # the band and refreeze as river ice, added after the solve; now it flows on as water (RFC
    # 0014 D2(b), #539), and each step's closing ice is the next step's opening.
    d = 0.002
    theta = d * np.arange(12)
    elevation = 500.0 - 60.0 * np.arange(12)
    plate = _flow_line_plate(0, theta, elevation)
    world = World(seed=0, plates=[plate])
    precipitation = np.full(12, 1.0)
    temperature = np.where(np.arange(12) < 4, -20.0, -3.0)
    amplitude = np.where(np.arange(12) < 4, 0.0, 10.0)
    areas = _node_areas(world)
    ledgers = []
    for _ in range(2):
        fields = hydrology.compute_hydrology(world, precipitation, temperature, years=1_000_000, seasonal_amplitude_at_nodes=amplitude)
        ledgers.append(fields.ice.ledger)
        assert float(np.dot(fields.glacier_depth, areas)) == pytest.approx(fields.ice.ledger.closing_m3)
        plate.set_fields_on_plate(glacier_depth=fields.glacier_depth)
    first, second = ledgers
    assert first.meltwater_m3 > 0.0
    assert second.opening_m3 == pytest.approx(first.closing_m3)


def test_a_lake_under_ice_on_warm_ground_stays_water():
    # Issue #353: only cold ground (annual mean below freezing) freezes a lake. A lake beside or
    # under ice on warm ground is refilled by runoff in real units every step; freezing it into
    # the ice 1:1 fed the conserved ice volume far faster than snowfall.
    d = 0.002
    theta = d * np.arange(16)
    elevation = np.array([500, 450, 400, 350, 300, 250, 200, 50, 300, 250, 200, 150, 100, 50, 10, -50], dtype=float)
    lake_depth = np.zeros(16)
    lake_depth[7] = 30.0
    world = World(seed=0, plates=[_flow_line_plate_with_lake(0, theta, elevation, lake_depth, glacier_depth=np.full(16, 200.0))])
    fields = hydrology.compute_hydrology(world, np.full(16, 500.0), np.full(16, 2.0), years=1_000_000)
    ledger = fields.ice.ledger
    assert ledger.lake_cap_transfer_m3 == 0.0
    assert ledger.closing_m3 <= ledger.opening_m3 + ledger.accumulation_m3  # the lake didn't become ice


def _river_world():
    theta = np.arange(40) * 0.01
    elevation = np.concatenate([np.linspace(1500.0, 100.0, 30), np.full(10, -500.0)])
    plate = _flow_line_plate(1, theta, elevation)
    return World(plates=[plate], seed=0, sea_level_m=0.0)


def test_hydrology_persists_river_water_and_closes_the_rain_only_land_ledger():
    world = _river_world()
    fields = hydrology.compute_hydrology(world, np.full(40, 800.0), np.full(40, 15.0), years=100_000)
    assert fields.river_water_m.sum() > 0.0
    world.plates[0].set_fields_on_plate(river_water_m=fields.river_water_m)
    again = hydrology.compute_hydrology(world, np.full(40, 800.0), np.full(40, 15.0), years=100_000)
    ledger = again.land_water_ledger
    assert ledger.rain_m3 > 0.0
    assert abs(ledger.residual_m3) <= 1e-9 * ledger.rain_m3
    # Steady forcing leaves the inventory where it was.
    assert again.river_water_m.sum() == pytest.approx(fields.river_water_m.sum(), rel=1e-7)
    assert abs(again.river_water_ledger.residual_m3) <= 1e-9 * ledger.rain_m3
    assert again.river_water_ledger.max_reach_residual_m3 <= 1e-6 * again.river_water_m.max() * 1e12


def _glacier_ledger_run(precipitation, temperature, amplitude, steps=3, glacier_depth=None, *, sea_level_m=0.0):
    theta = 0.002 * np.arange(12)
    elevation = 500.0 - 60.0 * np.arange(12)
    plate = _flow_line_plate(0, theta, elevation)
    if glacier_depth is not None:
        plate.set_fields_on_plate(glacier_depth=glacier_depth)
    world = World(seed=0, plates=[plate], sea_level_m=sea_level_m)
    runs = []
    for _ in range(steps):
        fields = hydrology.compute_hydrology(
            world, precipitation, temperature, years=100_000, seasonal_amplitude_at_nodes=amplitude
        )
        plate.set_fields_on_plate(glacier_depth=fields.glacier_depth, river_water_m=fields.river_water_m)
        world.glacier_water_account_m3 = fields.glacier_water_ledger.closing_m3
        runs.append(fields)
    return world, runs


@pytest.mark.usefixtures("march_glaciers")
def test_glacier_account_chains_steps_and_closes_the_full_precipitation_ledger():
    temperature = np.where(np.arange(12) < 4, -20.0, -3.0)
    amplitude = np.where(np.arange(12) < 4, 0.0, 10.0)
    precipitation = np.full(12, 1.0)
    world, runs = _glacier_ledger_run(precipitation, temperature, amplitude)
    assert runs[0].glacier_water_ledger.initialized_from_ice
    assert not runs[1].glacier_water_ledger.initialized_from_ice
    assert runs[1].glacier_water_ledger.opening_m3 == runs[0].glacier_water_ledger.closing_m3
    areas = _node_areas(world)
    opening = np.zeros(12)
    for fields in runs:
        land, glacier = fields.land_water_ledger, fields.glacier_water_ledger
        external = land.rain_m3 + glacier.external_input_m3 + land.meltwater_m3
        assert abs(glacier.residual_m3) <= 1e-12 * max(glacier.closing_m3, external)
        frozen = glacier.frozen
        assert glacier.external_input_m3 == pytest.approx(frozen.retained_m3 + frozen.bare_melted_m3, rel=1e-12)
        # The frozen terms cancel by construction: this ledger names them, it doesn't test them.
        assert hydrology.full_land_water_residual_m3(land, glacier) == pytest.approx(land.residual_m3, abs=1e-9 * external)
        # D1's partition reaches the ledgers (RFC 0015 D1, #789): this chain has no pits so
        # no lake holds water and the wet share is 0 throughout.
        assert fields.lake_depth.max() == 0.0
        cover = (np.clip(opening, 0.0, None) >= hydrology.GLACIER_VISIBLE_DEPTH_M).astype(float)
        snow_ground = ice_sheet.snow_fraction(temperature, amplitude)
        snow_ice = ice_sheet.snow_fraction(
            temperature - climate.LAPSE_RATE_C_PER_KM * np.clip(opening, 0.0, None) / 1000.0, amplitude
        )
        parts = hydrology.glacier_rain_partition_mm(
            precipitation, np.zeros(12), cover, snow_ground, snow_ice
        )
        _, _, ice_rain, _, bare_rain = (np.asarray(p, dtype=float) for p in parts)
        land_mask = ~fields.is_ocean
        # The land ledger's rain is exactly the rain shares over land.
        assert land.rain_m3 == pytest.approx(
            float(np.dot((ice_rain + bare_rain)[land_mask] / 1000.0, areas[land_mask])) * 100_000
        )
        # Every land snowflake is kept as ice or melts in the step (land never vanishes);
        # ocean snow can additionally feed the ice, and ocean bare snow outside any domain
        # is the pre-existing gap, so the kept-plus-melted snow sits between the land snow
        # and the all-node snow, in water.
        snow_water = (fields.ice.ledger.accumulation_m3 + fields.ice.ledger.snow_melted_m3) * (
            lithosphere.RHO_ICE / lithosphere.RHO_WATER
        )
        snow_land = float(np.dot(((precipitation - (ice_rain + bare_rain)) * land_mask) / 1000.0, areas)) * 100_000
        # The snow share is at most the whole precipitation (f_snow <= 1 everywhere), so the
        # kept-plus-melted snow is bounded above by all of P, in water. The cover only grows
        # past the opening one here, so the opening land snow bounds it below.
        snow_all = float(np.dot(precipitation / 1000.0, areas)) * 100_000
        assert snow_water >= snow_land * (1.0 - 1e-9)
        assert snow_water <= snow_all * (1.0 + 1e-9)
        opening = fields.glacier_depth


@pytest.mark.usefixtures("march_glaciers")
def test_all_land_rain_and_snow_are_accounted_for_by_mass():
    # Keep the ocean boundary and precipitation phase fixed while glacier thickness changes.
    # Even at the 5 km depth guard, lapse cooling leaves the warm region above freezing.
    cold = np.arange(12) < 4
    precipitation = np.full(12, 1.0)
    temperature = np.where(cold, -40.0, 50.0)
    world, (fields,) = _glacier_ledger_run(precipitation, temperature, np.zeros(12), steps=1, sea_level_m=-1000.0)

    assert not fields.is_ocean.any()
    inputs_m3 = precipitation * _node_areas(world) / 1000.0 * 100_000
    land, glacier, ice = fields.land_water_ledger, fields.glacier_water_ledger, fields.ice.ledger
    snow_m3 = inputs_m3[cold].sum()
    assert land.rain_m3 == pytest.approx(inputs_m3[~cold].sum(), rel=1e-12)
    assert glacier.frozen.land_m3 == pytest.approx(snow_m3, rel=1e-12)
    assert (ice.accumulation_m3 + ice.snow_melted_m3) * ice_sheet.RHO_ICE / ice_sheet.RHO_WATER == pytest.approx(
        snow_m3, rel=1e-9,
    )
    assert abs(hydrology.full_land_water_residual_m3(land, glacier)) <= 1e-9 * inputs_m3.sum()


@pytest.mark.usefixtures("march_glaciers")
def test_thick_warm_ice_reports_routed_surface_melt():
    world = _flow_line_march_world()
    world.sea_level_m = -1000.0
    world.plates[0].set_fields_on_plate(glacier_depth=np.where(np.arange(12) < 4, 3000.0, 0.0))
    fields = hydrology.compute_hydrology(
        world, np.zeros(12), np.full(12, -10.0), years=250.0,
        seasonal_amplitude_at_nodes=np.full(12, 40.0),
    )
    ice = fields.ice
    _, levels = hydrology._glacier_water_targets(
        fields.elevation, ice.thickness, fields.glacier_depth, ice.warm_based,
        fields.neighbor_idx, fields.flow_target,
    )
    selected = (
        (fields.glacier_depth >= hydrology.GLACIER_VISIBLE_DEPTH_M)
        & ice.warm_based & (ice.thickness > 1000.0) & np.isfinite(levels)
    )
    expected = float(np.dot(ice.surface_melt_depth_m[selected], _node_areas(world)[selected]))
    expected *= ice_sheet.RHO_ICE / ice_sheet.RHO_WATER
    assert expected > 0.0
    assert fields.warm_thick_surface_melt_m3 == pytest.approx(expected)


@pytest.mark.usefixtures("march_glaciers")
def test_grounded_marine_glacier_melt_is_accounted_for():
    world, (fields,) = _glacier_ledger_run(
        np.zeros(12), np.full(12, 8.0), np.full(12, 15.0), steps=1,
        glacier_depth=np.full(12, 500.0),
    )
    areas = _node_areas(world)
    marine = fields.is_ocean
    marine_release = np.dot(fields.ice.ice_release_depth_m[marine], areas[marine])
    assert np.any(marine)
    assert marine_release > 0.0
    glacier = fields.glacier_meltwater_ledger
    land = fields.land_water_ledger
    expected = fields.ice.ledger.meltwater_m3 * ice_sheet.RHO_ICE / ice_sheet.RHO_WATER
    assert glacier.input_m3 == pytest.approx(expected)
    assert glacier.ocean_export_m3 > 0.0
    ocean_discharge_m3 = fields.discharge_m3_s[marine].sum() * hydrology.SECONDS_PER_YEAR * 100_000.0
    assert ocean_discharge_m3 == pytest.approx(land.ocean_export_m3)
    assert abs(glacier.residual_m3) <= 1e-12 * glacier.input_m3
    assert abs(land.residual_m3) <= 1e-9 * (land.rain_m3 + land.meltwater_m3)


@pytest.mark.usefixtures("march_glaciers")
def test_glacier_source_ledger_covers_loss_before_the_river_handoff(monkeypatch):
    monkeypatch.setattr(
        hydrology, "_route_glacier_water_to_margin", lambda source, *args: np.zeros_like(source),
    )
    _, (fields,) = _glacier_ledger_run(
        np.zeros(12), np.full(12, 8.0), np.full(12, 15.0), steps=1,
        glacier_depth=np.full(12, 500.0),
    )

    ledger = fields.glacier_meltwater_ledger
    assert ledger.input_m3 > 0.0
    assert ledger.residual_m3 == pytest.approx(ledger.input_m3)


@pytest.mark.usefixtures("march_glaciers")
def test_melting_ice_releases_its_account_outward_and_leaves_control_ice_to_the_solve():
    temperature = np.full(12, 8.0)
    amplitude = np.full(12, 15.0)
    _, runs = _glacier_ledger_run(np.full(12, 800.0), temperature, amplitude, steps=1, glacier_depth=np.full(12, 40.0))
    glacier, land = runs[0].glacier_water_ledger, runs[0].land_water_ledger
    ice = runs[0].ice.ledger
    assert glacier.melt_release_m3 > 0.0
    assert glacier.closing_m3 < glacier.opening_m3
    loss = (ice.surface_melt_m3 + ice.basal_melt_m3 + ice.overflow_m3 + ice.capped_m3 + ice.calved_m3) / ice.opening_m3
    assert glacier.release_m3 == pytest.approx(min(loss, 1.0) * (glacier.opening_m3 + glacier.frozen.retained_m3))
    assert abs(hydrology.full_land_water_residual_m3(land, glacier)) <= 1e-9 * (
        land.rain_m3 + land.meltwater_m3 + glacier.external_input_m3 + glacier.outward_m3
    )


@pytest.mark.usefixtures("march_glaciers")
def test_bare_ground_snow_melts_within_the_step_and_never_enters_the_account():
    # Frozen mask, summers warm enough to clear it: the snow passes straight through.
    world, runs = _glacier_ledger_run(np.full(12, 800.0), np.full(12, -1.0), np.full(12, 15.0), steps=1)
    glacier = runs[0].glacier_water_ledger
    assert glacier.frozen.land_m3 > 0.0
    assert glacier.frozen.bare_melted_m3 == pytest.approx(glacier.frozen.land_m3)
    assert glacier.closing_m3 == 0.0
    assert world.glacier_water_account_m3 == 0.0


@pytest.mark.usefixtures("climate_on")
def test_each_world_step_commits_the_glacier_account_for_the_next():
    world = generate_world(seed=42, num_plates=2, node_density=0.25, climate_density=0.25, fluid_density=0.25)
    assert world.glacier_water_account_m3 is None
    step_world(world, 100_000)
    first = world.hydrology_cache.glacier_water_ledger
    assert first.initialized_from_ice
    assert world.glacier_water_account_m3 == first.closing_m3
    assert type(world.glacier_water_account_m3) is float
    step_world(world, 100_000)
    assert not world.hydrology_cache.glacier_water_ledger.initialized_from_ice
    assert world.hydrology_cache.glacier_water_ledger.opening_m3 == first.closing_m3


def test_ice_free_world_has_an_empty_glacier_account():
    _, runs = _glacier_ledger_run(np.full(12, 800.0), np.full(12, 15.0), np.zeros(12), steps=2)
    glacier = runs[-1].glacier_water_ledger
    assert glacier.opening_m3 == glacier.closing_m3 == glacier.outward_m3 == glacier.external_input_m3 == 0.0


def test_zero_length_hydrology_leaves_the_glacier_account_unopened():
    world = _river_world()
    assert hydrology.compute_hydrology(world, np.full(40, 800.0), np.full(40, 15.0), years=0.0).glacier_water_ledger is None
    assert world.glacier_water_account_m3 is None


def test_glacier_account_stays_out_of_trapped_water():
    world = _river_world()
    before = eustasy.trapped_water_volume_m3(world)
    world.glacier_water_account_m3 = 1.0e20
    assert eustasy.trapped_water_volume_m3(world) == before


def test_save_without_river_state_starts_from_its_saved_routed_flow():
    # RFC 0016: a checkpoint's initial inventory is its saved `Q tau`, with no reach eligible
    # unless it stores water, and it is recorded as initial state rather than input.
    world = _river_world()
    fields = hydrology.compute_hydrology(world, np.full(40, 800.0), np.full(40, 15.0), years=100_000)
    no_cache = fields.river_water_ledger.initial_storage_m3
    fields.discharge_m3_s = fields.discharge_m3_s * 8.0
    world.hydrology_cache = fields
    resumed = hydrology.compute_hydrology(world, np.full(40, 800.0), np.full(40, 15.0), years=100_000)
    assert resumed.river_water_ledger.initial_storage_m3 > 3.0 * no_cache
    assert resumed.river_water_ledger.input_m3 == pytest.approx(fields.river_water_ledger.input_m3)
    assert abs(resumed.land_water_ledger.residual_m3) <= 1e-9 * resumed.land_water_ledger.rain_m3


def test_lake_outlet_river_holds_exported_overflow_as_inventory():
    # Reach `Q` below a lake is mostly overflow. Its water is river inventory too, and the
    # overflow pass books it, with the lake ledger's export as its input (#725).
    theta = 0.002 * np.arange(12)
    elevation = np.array([900.0, 800, 500, 450, 500, 400, 300, 200, 100, -100, -200, -300])
    depth = np.zeros(12)
    depth[3] = 60.0
    world = World(seed=0, plates=[_flow_line_plate_with_lake(0, theta, elevation, depth)])
    fields = hydrology.compute_hydrology(world, np.full(12, 900.0), np.full(12, 12.0), years=100_000)
    ledger = fields.river_water_ledger
    assert ledger.lake_overflow_m3 > 0.0
    assert ledger.lake_overflow_m3 == pytest.approx(fields.lake_water_ledger.overflow_out_m3, rel=1e-9)
    assert abs(fields.land_water_ledger.residual_m3) <= 1e-9 * fields.land_water_ledger.rain_m3
    assert fields.land_water_ledger.stranded_overflow_m3 == 0.0
    assert fields.river_water_m[5:9].min() > 0.0


def test_zero_length_hydrology_reports_steady_discharge_and_leaves_river_state():
    world = _river_world()
    stepped = hydrology.compute_hydrology(world, np.full(40, 800.0), np.full(40, 15.0), years=100_000)
    bootstrap = hydrology.compute_hydrology(world, np.full(40, 800.0), np.full(40, 15.0), years=0.0)
    assert np.all(bootstrap.river_water_m == 0.0)
    assert bootstrap.land_water_ledger is None
    assert bootstrap.discharge_m3_s == pytest.approx(stepped.discharge_m3_s, rel=1e-6)


def test_saved_hydrology_cache_drops_per_reach_readouts_but_keeps_river_state():
    world = _river_world()
    fields = hydrology.compute_hydrology(world, np.full(40, 800.0), np.full(40, 15.0), years=100_000)
    assert fields.river_water_outflow_m3 is not None
    state = fields.__getstate__()
    assert "river_water_outflow_m3" not in state
    assert "river_water_m" in state


def test_river_water_adds_to_trapped_surface_water():
    world = _river_world()
    before = eustasy.trapped_water_volume_m3(world)
    plate = world.plates[0]
    plate.set_fields_on_plate(river_water_m=np.full(40, 0.01))
    areas = collect_all_accounting_areas_m2(world.plates, line_spacing_rad(world.node_density))
    assert eustasy.trapped_water_volume_m3(world) - before == pytest.approx(0.01 * areas.sum(), rel=1e-12)


def test_missing_owned_lake_supply_stays_in_land_residual(monkeypatch):
    from dataclasses import replace

    original_solve = lakes.solve_lakes_prognostic

    def drop_supply(forest, elevation, previous, years, climate, hypsometry, **kwargs):
        # Simulate a solver regression: owned supply never enters a lake reservoir.
        climate = replace(climate, inflow_m3_per_yr=np.zeros_like(elevation),
                          external_supply_m3_per_yr=np.zeros_like(elevation))
        return original_solve(forest, elevation, previous, years, climate, hypsometry, **kwargs)

    elevation = np.concatenate([np.linspace(900., 100., 15), np.linspace(100., 900., 15),
                                np.linspace(900., -300., 10)])
    world = World(seed=0, plates=[_flow_line_plate(0, np.arange(40), elevation)])
    monkeypatch.setattr(hydrology, "BREACH_DEPRESSIONS_ENABLED", False)
    rain = np.full(40, 900.)
    temperature = np.full(40, 12.)
    control = hydrology.compute_hydrology(world, rain, temperature, years=100_000)
    monkeypatch.setattr(lakes, "solve_lakes_prognostic", drop_supply)
    broken = hydrology.compute_hydrology(world, rain, temperature, years=100_000)
    assert control.lake_water_ledger.external_supply_m3 > 0
    assert broken.land_water_ledger.land_sink_settlement_m3 == control.land_water_ledger.land_sink_settlement_m3
    assert broken.land_water_ledger.residual_m3 == pytest.approx(
        control.land_water_ledger.residual_m3 + control.lake_water_ledger.external_supply_m3, rel=1e-8
    )


@pytest.mark.usefixtures("march_glaciers")
def test_d3_march_continues_after_the_ice_sheet_melts_away():
    # D3 continues the full time integration after the ice sheet melts away; there is
    # no held remainder whose transient losses could overdraw the opening ice (#806).
    ice_sheet.MARCH_LOG.clear()
    theta = 0.002 * np.arange(12)
    elevation = 500.0 - 30.0 * np.arange(12)
    world = World(seed=0, plates=[_flow_line_plate_with_lake(
        0, theta, elevation, np.zeros(12), glacier_depth=np.full(12, 5.0),
    )])
    world.glacier_stop_mode = "exhaust"  # D3 behaviour under test, not the default
    fields = hydrology.compute_hydrology(world, np.full(12, 500.0), np.full(12, 20.0), years=250_000)
    ledger = fields.ice.ledger
    available = ledger.opening_m3 + ledger.accumulation_m3
    assert available > 0.0
    assert ledger.closing_m3 >= 0.0
    assert ledger.closing_m3 < 0.01 * ledger.opening_m3
    assert abs(ledger.residual_m3) <= 0.01 * available
    entry = ice_sheet.MARCH_LOG[-1]
    assert entry["settled"] is True
    assert entry["marched_years"] == pytest.approx(250_000.0)
    assert entry["held_years"] == 0.0


@pytest.mark.usefixtures("march_glaciers")
def test_d2_march_fast_path_on_an_ice_free_world():
    # With no ice and no snowfall the march takes the fast path -- one endpoint solve
    # over the whole step instead of settling a few substeps in and holding the rest
    # (review of #806: same answer, what main ran). The ledger still closes exactly
    # (RFC 0015 D2, #789).
    ice_sheet.MARCH_LOG.clear()
    theta = 0.05 * np.arange(40)
    elevation = np.linspace(100.0, -100.0, 40)
    world = World(seed=0, plates=[_flow_line_plate(0, theta, elevation)])
    fields = hydrology.compute_hydrology(world, np.full(40, 800.0), np.full(40, 25.0), years=100_000)
    entry = ice_sheet.MARCH_LOG[-1]
    assert entry["substeps"] == 0
    assert entry["settled"] is True
    assert entry["marched_years"] == pytest.approx(100_000.0)
    assert entry["held_years"] == 0.0
    assert entry["tipping_growth"] is None
    assert len(entry["volume_path_km3"]) > 0
    assert fields.ice.ledger.opening_m3 == 0.0
    assert fields.ice.ledger.closing_m3 == 0.0
    assert fields.ice.ledger.residual_m3 == 0.0
    assert np.all(fields.glacier_depth == 0.0)


@pytest.mark.usefixtures("march_glaciers")
def test_d2_march_ledger_closes_on_growing_ice():
    # The march's summed substep ledgers close against the closing ice to 0.1% of the
    # step's accumulation, and every step logs its substeps, held years, settlement and
    # volume path (RFC 0015 D2, #789).
    ice_sheet.MARCH_LOG.clear()
    theta = 0.002 * np.arange(12)
    elevation = 500.0 - 60.0 * np.arange(12)
    world = World(seed=0, plates=[_flow_line_plate(0, theta, elevation)])
    fields = hydrology.compute_hydrology(world, np.full(12, 800.0), np.full(12, -3.0), years=100_000)
    ledger = fields.ice.ledger
    assert ledger.accumulation_m3 > 0.0
    assert abs(ledger.residual_m3) <= 1e-3 * ledger.accumulation_m3
    entry = ice_sheet.MARCH_LOG[-1]
    assert entry["substeps"] >= 1
    assert entry["marched_years"] + entry["held_years"] == pytest.approx(100_000.0)
    assert len(entry["volume_path_km3"]) > 0
    assert "tipping_growth" in entry
    areas = _node_areas(world)
    assert float(np.dot(fields.glacier_depth, areas)) == pytest.approx(ledger.closing_m3)
    assert ledger.snow_melted_m3 > 0.0
    assert np.dot(fields.ice.bare_snowmelt_depth_m, areas) == pytest.approx(ledger.snow_melted_m3)
    assert np.dot(fields.ice.ice_release_depth_m, areas) == pytest.approx(ledger.meltwater_m3 - ledger.snow_melted_m3)


def _flow_line_march_world():
    theta = 0.002 * np.arange(12)
    elevation = 500.0 - 60.0 * np.arange(12)
    return World(seed=0, plates=[_flow_line_plate(0, theta, elevation)])


@pytest.mark.usefixtures("march_glaciers")
def test_march_carries_state_across_three_substeps():
    # Review of #806: the bounded march integration case -- exactly three 250 yr
    # substeps (750 yr). Each substep opens with the previous one's closing ice, and
    # the summed ledger and meltwater stay consistent. Full-length marches belong in
    # stress_tests; this is the unit gate's march coverage.
    ice_sheet.MARCH_LOG.clear()
    world = _flow_line_march_world()
    fields = hydrology.compute_hydrology(world, np.full(12, 800.0), np.full(12, -3.0), years=750)
    entry = ice_sheet.MARCH_LOG[-1]
    assert entry["substeps"] == 3
    assert entry["marched_years"] == pytest.approx(750.0)
    assert entry["held_years"] == 0.0
    assert entry["settled"] is False
    assert len(entry["volume_path_km3"]) == 4
    volumes = entry["volume_path_km3"]
    assert volumes[0] == 0.0
    assert volumes[-1] > 0.0
    # #842: the largest one-substep volume move; from zero opening ice it's the first one.
    assert entry["worst_substep_move"] > 0.0
    ledger = fields.ice.ledger
    assert ledger.accumulation_m3 > 0.0
    assert abs(ledger.residual_m3) <= 1e-3 * ledger.accumulation_m3
    assert float(np.dot(fields.glacier_depth, _node_areas(world))) == pytest.approx(ledger.closing_m3)


@pytest.mark.usefixtures("march_glaciers")
def test_march_integrates_abrasion_and_feeds_the_changed_bed_to_the_next_interval(monkeypatch):
    from app.hydroclimate import glacier_erosion
    from app import cratons, lithosphere

    world = _flow_line_march_world()
    world.simulate_glacier_march = True
    world.glacier_erosion_multiplier = 10_000.0
    target = 0
    plate = world.plates[0]
    hc = plate.collect("crustal_thickness_m")
    cover = plate.collect("mobile_cover_m")
    craton = plate.collect("craton_crust_m")
    hc[target] = 1000.0
    cover[target] = 400.0
    craton[target] = cratons.CRATON_FULL_STRENGTH_HC_M
    plate.set_fields_on_plate(
        crustal_thickness_m=hc, mobile_cover_m=cover, craton_crust_m=craton,
    )
    original_step_ice = ice_sheet.step_ice
    beds = []
    interval_sliding = []
    interval_ocean = []

    def observe_step_ice(*args, **kwargs):
        beds.append(np.asarray(args[3]).copy())
        interval_ocean.append(np.asarray(args[9]).copy())
        result = original_step_ice(*args, **kwargs)
        # The flow-line's natural bed is frozen. Set a controlled physical sliding field
        # so this test exercises interval integration and bed feedback directly.
        result[2].sliding_speed_m_per_yr[:] = 0.0
        result[2].sliding_speed_m_per_yr[target] = 10.0
        interval_sliding.append(result[2].sliding_speed_m_per_yr.copy())
        return result

    monkeypatch.setattr(ice_sheet, "step_ice", observe_step_ice)
    fields = hydrology.compute_hydrology(
        world, np.full(12, 800.0), np.full(12, -3.0), years=750,
    )

    assert len(beds) == 3
    cover_remaining = np.zeros(len(hc))
    cover_remaining[target] = 400.0
    substrate_headroom = np.zeros(len(hc))
    substrate_headroom[target] = 1000.0 - lithosphere.MIN_CRUSTAL_THICKNESS_M - 400.0
    craton_keep = np.ones(len(hc))
    craton_keep[target] = 1.0 - cratons.CRATON_EROSION_RESISTANCE
    expected_intervals = []
    for speed, ocean in zip(interval_sliding, interval_ocean, strict=True):
        raw = np.where(ocean, 0.0, glacier_erosion.abrasion_depth_m(
            speed, 250.0, world.glacier_erosion_multiplier,
        ))
        cover_cut = np.minimum(raw, cover_remaining)
        substrate_take = np.minimum(np.clip(raw - cover_cut, 0.0, None), substrate_headroom)
        substrate_cut = substrate_take * craton_keep
        expected_intervals.append(cover_cut + substrate_cut)
        cover_remaining -= cover_cut
        substrate_headroom -= substrate_cut
    expected_total = np.sum(expected_intervals, axis=0)
    np.testing.assert_allclose(fields.ice.abrasion_depth_m, expected_total)
    np.testing.assert_allclose(beds[1], beds[0] - expected_intervals[0])
    np.testing.assert_allclose(beds[2], beds[1] - expected_intervals[1])
    assert np.any(fields.ice.abrasion_depth_m > 0.0)
    assert 400.0 < fields.ice.abrasion_depth_m[target] <= 500.0


@pytest.mark.usefixtures("march_glaciers")
def test_world_flag_off_takes_the_same_path_as_the_test_knob_off(monkeypatch):
    # World.simulate_glacier_march=False gates the same zero-length path as the
    # MARCH_GLACIERS test knob off (#806): one opening-state solve, ice frozen.
    precip, temp, years = np.full(12, 800.0), np.full(12, -3.0), 10_000
    ice_sheet.MARCH_LOG.clear()
    hydrology.compute_hydrology(_flow_line_march_world(), precip, temp, years=years)
    # Positive control: the default world really marches, so the equality below
    # proves the flag gates the path rather than both arms being dead code.
    assert ice_sheet.MARCH_LOG[-1]["substeps"] >= 1
    flagged = _flow_line_march_world()
    flagged.simulate_glacier_march = False
    off_by_flag = hydrology.compute_hydrology(flagged, precip, temp, years=years)
    assert ice_sheet.MARCH_LOG[-1]["substeps"] == 0
    knobbed = _flow_line_march_world()
    monkeypatch.setattr(hydrology, "MARCH_GLACIERS", False)
    off_by_knob = hydrology.compute_hydrology(knobbed, precip, temp, years=years)
    assert ice_sheet.MARCH_LOG[-1]["substeps"] == 0
    np.testing.assert_array_equal(off_by_flag.glacier_depth, off_by_knob.glacier_depth)


@pytest.mark.usefixtures("march_glaciers")
@pytest.mark.parametrize("limit", [1, 3, 9, None])
def test_march_zero_loss_growth_cannot_hold(monkeypatch, limit):
    # A cold sheet has no loss to rescale. Force the pair test to fire so the test
    # reaches optional settlement, then (for limit=9) the user limit too (#852).
    w = _flow_line_march_world()
    w.glacier_stop_mode = "resolve" if limit is None else "max"
    w.glacier_max_substeps = limit or 40
    w.glacier_erosion_multiplier = 0.
    monkeypatch.setattr(ice_sheet, "MARCH_SETTLE_TOLERANCE", 100.)
    trials = []
    real = ice_sheet.step_ice

    def observe(*args, **kwargs):
        result = real(*args, **kwargs)
        trials.append(result[2].ledger)
        return result

    monkeypatch.setattr(ice_sheet, "step_ice", observe)
    fields = hydrology.compute_hydrology(w, np.full(12, 10.), np.full(12, -60.), years=2750.)
    entry = ice_sheet.MARCH_LOG[-1]
    ledger = fields.ice.ledger
    for sub in trials:
        assert sub.accumulation_m3 > 0
        assert sub.meltwater_m3 == sub.snow_melted_m3
        assert sub.calved_m3 == 0
    assert entry["held_years"] == 0
    assert entry["marched_years"] == 2750.
    assert entry["substeps"] == len(trials) == 11
    assert entry["max_substep_years"] == 250.
    assert entry["capped_by"] is None
    assert entry["settled"] and entry["refused_holds"] > 0
    areas = _node_areas(w)
    assert ledger.closing_m3 == pytest.approx(fields.glacier_depth @ areas)
    assert ledger.accumulation_m3 == pytest.approx(ledger.closing_m3)
    assert abs(ledger.residual_m3) < 1e-10 * ledger.closing_m3
    retained = fields.ice.frozen_precipitation.retained_m3
    assert retained == pytest.approx(ledger.accumulation_m3 * lithosphere.RHO_ICE / lithosphere.RHO_WATER, rel=1e-10)
    assert abs(fields.land_water_ledger.residual_m3) < 1e-10 * retained
    assert abs(fields.glacier_meltwater_ledger.residual_m3) < 1e-10 * retained


@pytest.mark.usefixtures("march_glaciers")
def test_zero_loss_cap_matches_exhaust_over_100_kyr():
    def run(mode, limit):
        w = _flow_line_march_world()
        w.glacier_stop_mode = mode
        w.glacier_max_substeps = limit
        h = hydrology.compute_hydrology(w, np.full(12, 0.1), np.full(12, -60.), years=100_000.)
        return h, ice_sheet.MARCH_LOG[-1]

    control, baseline = run("exhaust", 40)
    assert control.ice.ledger.accumulation_m3 > 0.
    for limit in (1, 40):
        fields, entry = run("max", limit)
        assert entry["refused_holds"] > 0
        assert entry["substeps"] == baseline["substeps"]
        assert entry["held_years"] == 0.
        np.testing.assert_array_equal(fields.glacier_depth, control.glacier_depth)
        assert fields.ice.ledger == control.ice.ledger
        assert fields.ice.frozen_precipitation == control.ice.frozen_precipitation


@pytest.mark.usefixtures("march_glaciers")
def test_zero_loss_declines_watch_and_bed_budget_jump(monkeypatch):
    cost = ice_sheet.MarchCost(trend=True, trend_window=2, trend_tol=10., trend_grow=False,
                               bed_budget_max_cut_m=5.)
    monkeypatch.setattr(ice_sheet, "MARCH_COST", cost)
    w = _flow_line_march_world()
    h = hydrology.compute_hydrology(w, np.full(12, 10.), np.full(12, -60.), years=2750.)
    entry = ice_sheet.MARCH_LOG[-1]
    assert entry["settle_test"] == "trend"
    assert entry["refused_holds"] > 0
    assert entry["bed_budget_jumps"] == 0 and entry["held_years"] == 0.
    assert h.ice.ledger.accumulation_m3 == pytest.approx(h.ice.ledger.closing_m3)


@pytest.mark.usefixtures("march_glaciers")
def test_refused_bed_jump_counts_even_when_bed_cut_prevents_an_ordinary_hold(monkeypatch):
    monkeypatch.setattr(ice_sheet, "MARCH_COST", ice_sheet.MarchCost(bed_budget_max_cut_m=5.))
    monkeypatch.setattr(ice_sheet, "MARCH_SETTLE_TOLERANCE", 100.)
    monkeypatch.setattr(hydrology, "_apply_march_abrasion", lambda *args: 0.025)
    w = _flow_line_march_world()
    hydrology.compute_hydrology(w, np.full(12, 10.), np.full(12, -60.), years=2750.)
    entry = ice_sheet.MARCH_LOG[-1]
    assert entry["settle_test"] == "pair"
    # Pairs settle at interval 8. Only intervals 8, 9 and 10 have time left to jump.
    assert entry["refused_holds"] == 3
    assert entry["bed_budget_jumps"] == 0 and entry["held_years"] == 0.


@pytest.mark.usefixtures("march_glaciers")
@pytest.mark.parametrize("jump_budget", [0., 5.])
def test_refused_max_waits_for_next_solve_when_trend_widens_window(monkeypatch, jump_budget):
    # At 90, the last six intervals have no loss. The trend watch then widens
    # to 30 and sees the older loss. Neither Max nor a jump may skip solve 91.
    cost = ice_sheet.MarchCost(trend=True, trend_window=30, trend_tol=100., trend_grow=False,
                               bed_budget_max_cut_m=jump_budget)
    monkeypatch.setattr(ice_sheet, "MARCH_COST", cost)
    monkeypatch.setattr(hydrology, "_apply_march_abrasion", lambda *args: 0.025)
    w = _flow_line_march_world()
    w.glacier_stop_mode = "max"
    w.glacier_max_substeps = 90
    solve = ice_sheet.step_ice
    calls = 0

    def with_early_loss(*args, **kwargs):
        nonlocal calls
        calls += 1
        depth, melt, ice = solve(*args, **kwargs)
        if calls == 80:
            # Inject matched snow and calving without changing the closing depth.
            extra = ice.ledger.accumulation_m3
            ice.ledger.accumulation_m3 += extra
            ice.ledger.calved_m3 += extra
            ice.calved_m3[0] += extra
        return depth, melt, ice

    monkeypatch.setattr(ice_sheet, "step_ice", with_early_loss)
    hydrology.compute_hydrology(w, np.full(12, 0.1), np.full(12, -60.), years=100_000.)
    entry = ice_sheet.MARCH_LOG[-1]
    assert entry["settle_test"] == "trend"
    assert entry["substeps"] == calls == 91
    assert entry["refused_holds"] == 1 and entry["bed_budget_jumps"] == 0
    assert entry["held_years"] == 100_000. - 91 * 250.


@pytest.mark.usefixtures("march_glaciers")
def test_glacier_step_years_and_stop_mode_resolve_vs_exhaust():
    # #999: glacier_step_years sets the march substep length, and glacier_stop_mode="resolve"
    # stops early once settled and holds the remainder with a closed ice ledger, whereas
    # "exhaust" marches through the full tectonic step.
    precip, years = np.full(12, 800.0), 10_000.0
    temp_cold = np.full(12, -3.0)

    exhaust_world = _flow_line_march_world()
    exhaust_world.glacier_step_years = 500.0
    exhaust_world.glacier_stop_mode = "exhaust"
    ice_sheet.MARCH_LOG.clear()
    exhaust_fields = hydrology.compute_hydrology(exhaust_world, precip, temp_cold, years=years)
    exhaust_log = ice_sheet.MARCH_LOG[-1]
    assert exhaust_log["substeps"] == 20
    assert exhaust_log["held_years"] == pytest.approx(0.0)
    assert exhaust_fields.ice.ledger.residual_m3 == pytest.approx(0.0, abs=1.0e6)

    # Start with thin ice under a warm climate so it melts and settles well before 10 kyr.
    temp_warm = np.full(12, 10.0)
    resolve_world = _flow_line_march_world()
    resolve_world.glacier_step_years = 500.0
    resolve_world.glacier_stop_mode = "resolve"
    resolve_world.plates[0].set_fields_on_plate(glacier_depth=np.full(12, 50.0))
    ice_sheet.MARCH_LOG.clear()
    resolve_fields = hydrology.compute_hydrology(resolve_world, precip, temp_warm, years=years)
    resolve_log = ice_sheet.MARCH_LOG[-1]
    assert resolve_log["settled"] is True
    assert resolve_log["substeps"] < 20
    assert resolve_log["held_years"] > 0.0
    assert resolve_log["marched_years"] + resolve_log["held_years"] == pytest.approx(years)
    assert resolve_fields.ice.ledger.residual_m3 == pytest.approx(0.0, abs=1.0e6)

    # "max" stops after N normal substeps and holds & scales flows for the remainder,
    # while still stopping early if it settles before N.
    max_world = _flow_line_march_world()
    max_world.glacier_step_years = 500.0
    max_world.glacier_stop_mode = "max"
    max_world.glacier_max_substeps = 3
    ice_sheet.MARCH_LOG.clear()
    max_fields = hydrology.compute_hydrology(max_world, precip, temp_cold, years=years)
    max_log = ice_sheet.MARCH_LOG[-1]
    assert max_log["substeps"] == 3
    assert max_log["capped_by"] == "max"
    assert max_log["marched_years"] == pytest.approx(1500.0)
    assert max_log["held_years"] == pytest.approx(8500.0)
    assert max_fields.ice.ledger.residual_m3 == pytest.approx(0.0, abs=1.0e6)

    early_world = _flow_line_march_world()
    early_world.glacier_step_years = 500.0
    early_world.glacier_stop_mode = "max"
    early_world.glacier_max_substeps = 18
    early_world.plates[0].set_fields_on_plate(glacier_depth=np.full(12, 50.0))
    ice_sheet.MARCH_LOG.clear()
    early_fields = hydrology.compute_hydrology(early_world, precip, temp_warm, years=years)
    early_log = ice_sheet.MARCH_LOG[-1]
    assert early_log["settled"] is True
    assert early_log["substeps"] == resolve_log["substeps"]
    assert early_fields.ice.ledger.residual_m3 == pytest.approx(0.0, abs=1.0e6)


@pytest.mark.usefixtures("march_glaciers")
def test_march_takes_the_fast_path_with_no_ice_and_no_snow():
    # Review of #806: with no ice and nothing that could start any, the march would run
    # its minimum 8 substeps to settle on an unchanged volume; one endpoint solve is
    # the same answer. Both a dry world and warm rain (far above freezing, so no
    # snowfall whatever the seasonal amplitude) must take it.
    for precip, temp in ((np.zeros(12), 15.0), (np.full(12, 800.0), 50.0)):
        ice_sheet.MARCH_LOG.clear()
        fields = hydrology.compute_hydrology(
            _flow_line_march_world(), precip, np.full(12, temp), years=10_000
        )
        entry = ice_sheet.MARCH_LOG[-1]
        assert entry["substeps"] == 0
        assert entry["marched_years"] == pytest.approx(10_000.0)
        assert entry["settled"] is True
        assert np.all(fields.glacier_depth == 0.0)
        assert fields.ice.ledger.accumulation_m3 == 0.0
        assert fields.ice.ice_release_depth_m is not None
        assert fields.ice.bare_snowmelt_depth_m is not None
        assert fields.ice.surface_melt_depth_m is not None


@pytest.mark.parametrize(("seed", "expected_level"), [(0, -80.), (2, -30.)])
def test_march_sea_level_resolve_uses_the_seeded_mask(seed, expected_level):
    # A ridge separates two basins. The same water budget must raise only the
    # seeded basin by 20 m, even when the other basin is deeper (#806).
    bed = np.array([-100., 100., -50.])
    areas = np.ones(3)
    neighbors = np.array([[1, 1], [0, 2], [1, 1]])
    level, _ = hydrology._march_sea_level(
        World(seed=0, plates=[]), bed, areas, total_water=20., lakes_trapped=0.,
        to_water=1., areas=areas, depth=np.zeros(3), sea_level=bed[seed],
        ocean_mask=np.arange(3) == seed, neighbor_idx=neighbors, points=np.eye(3),
        elevation=bed, warm_half_width_m=50.,
    )
    assert level == pytest.approx(expected_level, abs=eustasy._SOLVE_TOLERANCE_M)


@pytest.mark.usefixtures("march_glaciers")
def test_march_skips_the_final_sea_level_resolve(monkeypatch):
    # Review of #806: the last substep's re-solve feeds no further solve (each solve
    # reads the previous level) and nothing downstream reads the march's own level,
    # so a two-substep march re-solves exactly once.
    calls = []
    real = eustasy._solve_sea_level_connected

    def spy(world, elevations, areas, budget, **kwargs):
        if kwargs.get("seed_is_ocean") is not None:
            calls.append(kwargs.get("seed_adjacency") or kwargs.get("rust_graph"))
        return real(world, elevations, areas, budget, **kwargs)

    monkeypatch.setattr(eustasy, "_solve_sea_level_connected", spy)
    world = _flow_line_march_world()
    # Give the synthetic world a liquid budget large enough that its seeded ice does not
    # trigger the RFC 0025 dry-ocean early return before the march's sea-level re-solve.
    world.ocean_water_volume_m3 = 1.0e15
    hydrology.compute_hydrology(world, np.full(12, 800.0), np.full(12, -3.0), years=500)
    assert len(calls) == 1
    # #147: the re-solve floods over the prebuilt adjacency the march built once (now on `rust_graph`).
    assert calls[0] is not None


@pytest.mark.usefixtures("march_glaciers")
@pytest.mark.usefixtures("climate_on")
def test_step_world_honors_the_march_flag():
    # The flag reaches the march through a real step, not just compute_hydrology.
    kw = dict(seed=42, num_plates=2, node_density=0.25, climate_density=0.25, fluid_density=0.25)
    ice_sheet.MARCH_LOG.clear()
    step_world(generate_world(**kw), 10_000)
    assert ice_sheet.MARCH_LOG[-1]["substeps"] >= 1
    ice_sheet.MARCH_LOG.clear()
    world = generate_world(**kw)
    world.simulate_glacier_march = False
    step_world(world, 10_000)
    assert ice_sheet.MARCH_LOG[-1]["substeps"] == 0


@pytest.mark.usefixtures("march_glaciers")
def test_march_profiler_spans_fire_only_above_the_cost_gate():
    # The march's discrete phases (graph build, ice solves, sea-level re-solves) earn
    # profiler spans only when the step may cost 500ms+ (MARCH_PROFILE_MIN_YEARS, #801);
    # short marches stay out of recorded trees.
    with trace.recording() as rec:
        hydrology.compute_hydrology(_flow_line_march_world(), np.full(12, 800.0), np.full(12, -3.0), years=5_000)
    labels = [" > ".join(path) for path in rec.snapshot()]
    assert any("Building the glacier-march graph" in p for p in labels)
    assert ("Resolving rivers and lakes", "Solving march ice") in rec.snapshot()
    assert any("Re-solving march sea level" in p for p in labels)

    # Just under the gate: a full march runs but records no phase spans.
    with trace.recording() as rec:
        hydrology.compute_hydrology(_flow_line_march_world(), np.full(12, 800.0), np.full(12, -3.0), years=4_999)
    labels = [" > ".join(path) for path in rec.snapshot()]
    assert not any("glacier-march" in p or "march ice" in p or "march sea level" in p for p in labels)

    with trace.recording() as rec:
        hydrology.compute_hydrology(_flow_line_march_world(), np.full(12, 800.0), np.full(12, -3.0), years=100)
    labels = [" > ".join(path) for path in rec.snapshot()]
    assert not any("glacier-march" in p or "march ice" in p or "march sea level" in p for p in labels)


def _march_with(monkeypatch, cost, years, world=None):
    """One march of the flow-line fixture under a #822 cost option; returns
    (fields, march log entry)."""
    monkeypatch.setattr(ice_sheet, "MARCH_COST", cost)
    ice_sheet.MARCH_LOG.clear()
    fields = hydrology.compute_hydrology(
        world or _flow_line_march_world(), np.full(12, 800.0), np.full(12, -3.0), years=years
    )
    return fields, ice_sheet.MARCH_LOG[-1]


@pytest.mark.usefixtures("march_glaciers")
def test_march_substep_cap_keeps_integrating_for_d3(monkeypatch):
    # D3 treats max_substeps as a cost diagnostic; it cannot hold the remaining time
    # because abrasion must keep changing the bed used by subsequent ice solves.
    fields, entry = _march_with(monkeypatch, ice_sheet.MarchCost(max_substeps=6), 10_000)
    assert entry["capped"] is True
    assert entry["settled"] is False
    assert entry["substeps"] == 40
    assert entry["marched_years"] == pytest.approx(10_000.0)
    assert entry["held_years"] == 0.0
    # The closing ice is the final integrated interval's state.
    assert float(np.dot(fields.glacier_depth, _node_areas(_flow_line_march_world()))) == pytest.approx(
        fields.ice.ledger.closing_m3
    )
    assert entry["volume_path_km3"][-1] == pytest.approx(fields.ice.ledger.closing_m3 / 1e9, rel=1e-5)


@pytest.mark.usefixtures("march_glaciers")
def test_march_substep_cap_endpoint_setting_keeps_d3_interval_size(monkeypatch):
    # D3 does not replace all remaining intervals with a single endpoint solve, regardless
    # of the D2 cap_fill setting.
    fields, entry = _march_with(monkeypatch, ice_sheet.MarchCost(max_substeps=6, cap_fill="endpoint"), 10_000)
    assert entry["capped"] is True
    assert entry["substeps"] == 40
    assert entry["marched_years"] == pytest.approx(10_000.0)
    assert entry["held_years"] == 0.0
    assert entry["max_substep_years"] == pytest.approx(250.0)
    ledger = fields.ice.ledger
    assert ledger.accumulation_m3 > 0.0
    assert abs(ledger.residual_m3) <= 1e-3 * ledger.accumulation_m3


@pytest.mark.usefixtures("march_glaciers")
def test_adaptive_march_grows_substeps_in_pairs(monkeypatch):
    # #822 option 2: with growth forced on every pair, substeps double per pair up to
    # the cap, the step still sums to its length, and the ledger closes.
    cost = ice_sheet.MarchCost(adaptive=True, adaptive_grow_below=10.0, adaptive_shrink_above=20.0,
                               adaptive_max_substep_years=1_000.0)
    fields, entry = _march_with(monkeypatch, cost, 10_000)
    # The first settle check needs five volumes: four 250 yr substeps, a 500 yr pair,
    # then 1000 yr substeps for the last 8000 yr.
    assert entry["substeps"] == 14
    assert entry["max_substep_years"] == pytest.approx(1_000.0)
    assert entry["marched_years"] + entry["held_years"] == pytest.approx(10_000.0)
    ledger = fields.ice.ledger
    assert abs(ledger.residual_m3) <= 1e-3 * ledger.accumulation_m3


@pytest.mark.usefixtures("march_glaciers")
def test_march_sea_level_skip_counts_resolves(monkeypatch):
    # #822 option 3: the D2 march re-solves after every substep but the last; a skip
    # threshold no debit can reach re-solves none, and the substeps are unchanged.
    _, d2 = _march_with(monkeypatch, ice_sheet.MarchCost(), 1_000)
    assert d2["substeps"] == 4
    assert (d2["sea_level_resolves"], d2["sea_level_skipped"]) == (3, 0)
    _, skip = _march_with(monkeypatch, ice_sheet.MarchCost(sea_level_skip_m=1e12), 1_000)
    assert (skip["sea_level_resolves"], skip["sea_level_skipped"]) == (0, 3)


@pytest.mark.usefixtures("march_glaciers")
def test_local_dijkstra_march_is_bit_identical_to_d2(monkeypatch):
    # #822 option 3: the local inside-distance search is exact, so a march with it is
    # the D2 march bit for bit.
    d2, _ = _march_with(monkeypatch, ice_sheet.MarchCost(), 2_000)
    local, _ = _march_with(monkeypatch, ice_sheet.MarchCost(local_dijkstra=True), 2_000)
    np.testing.assert_array_equal(local.glacier_depth, d2.glacier_depth)
    assert local.ice.ledger.closing_m3 == d2.ice.ledger.closing_m3


@pytest.mark.usefixtures("march_glaciers")
@pytest.mark.parametrize("preset", ["cap-hold-recur", "trend-adapt", "trend-hold", "trend-1k"])
def test_new_settle_presets_cover_the_step(monkeypatch, preset):
    fields, entry = _march_with(monkeypatch, ice_sheet.march_cost(preset), 10_000)
    assert entry["marched_years"] + entry["held_years"] == pytest.approx(10_000.0)
    assert entry["settle_test"] in (None, "pair", "recurrence", "trend")


def test_breach_surge_fires_when_a_dry_basin_opens_within_step_and_stops_when_reheld():
    # Issue #506: a dry basin (prev_lake_depth == 0) that fills and spills within the step
    # gets its breach surge this step, while a previously full basin whose level falls below
    # its rim under evaporation gets none.
    elevation = np.array(
        [500.0, 480.0, 460.0, 440.0, 420.0, 400.0, 380.0, 360.0, 340.0, 320.0]
        + [50.0]
        + [250.0, 300.0, 260.0, 200.0, 150.0, 100.0, 50.0, 20.0]
        + [-10.0, -50.0, -100.0]
    )
    n = len(elevation)
    theta = 0.002 * np.arange(n)

    dry_world = World(seed=0, plates=[_flow_line_plate_with_lake(0, theta, elevation, np.zeros(n))])
    opened = hydrology.compute_hydrology(dry_world, np.full(n, 2000.0), np.full(n, 5.0), years=10_000)
    assert opened.should_spill[10]
    assert opened.breach_surge[10] == pytest.approx(hydrology.LAKE_BREACH_EROSION_COEFFICIENT)
    assert opened.breach_surge_accum[14] > 0.0

    wet_depth = np.zeros(n)
    wet_depth[10] = 160.0
    wet_world = World(seed=0, plates=[_flow_line_plate_with_lake(0, theta, elevation, wet_depth)])
    reheld = hydrology.compute_hydrology(wet_world, np.zeros(n), np.full(n, 30.0), years=1_000)
    assert not reheld.should_spill[10]
    assert np.all(reheld.breach_surge == 0.0)
    assert np.all(reheld.breach_surge_accum == 0.0)


@pytest.mark.usefixtures("march_glaciers")
def test_real_march_keeps_integrating_after_recurrence_is_detected(monkeypatch):
    # Isolate the recurrence diagnostic from D3 bed feedback, which deliberately breaks
    # the fixture's exact period-3 cycle when abrasion is active. The separate abrasion
    # integration test verifies that the working bed changes while the march continues.
    monkeypatch.setattr(ice_sheet, "MARCH_SETTLE_TOLERANCE", 0.0)
    world = _flow_line_march_world()
    world.glacier_erosion_multiplier = 0.0
    world.glacier_stop_mode = "exhaust"  # keeps integrating past detection, by design
    _, entry = _march_with(monkeypatch, ice_sheet.MarchCost(recurrence=True), 200_000, world=world)
    assert entry["settle_test"] == "recurrence"
    assert entry["period"] == 3
    assert entry["marched_years"] == pytest.approx(200_000.0)
    assert entry["held_years"] == 0.0


@pytest.mark.usefixtures("march_glaciers")
def test_real_march_keeps_integrating_after_trend_is_detected(monkeypatch):
    monkeypatch.setattr(ice_sheet, "MARCH_SETTLE_TOLERANCE", 0.0)
    fields, entry = _march_with(monkeypatch, ice_sheet.MarchCost(trend=True, trend_grow=False), 200_000)
    assert entry["settle_test"] == "trend"
    assert entry["trend_changes"]
    assert entry["period"] is None
    assert entry["marched_years"] == pytest.approx(200_000.0)
    assert entry["held_years"] == 0.0
    # The ledger's closing ice is the march's final interval state.
    assert fields.ice.ledger.closing_m3 == pytest.approx(entry["volume_path_km3"][-1] * 1e9, rel=1e-2)


@pytest.mark.usefixtures("march_glaciers")
def test_trend_1k_march_never_substeps_past_one_kyr(monkeypatch):
    # #842 round 3's arm: the trend march may grow the substep, but only to 1 kyr.
    monkeypatch.setattr(ice_sheet, "MARCH_SETTLE_TOLERANCE", 0.0)
    _, entry = _march_with(monkeypatch, ice_sheet.march_cost("trend-1k"), 200_000)
    assert 0.0 < entry["max_substep_years"] <= 1_000.0
    assert entry["marched_years"] + entry["held_years"] == pytest.approx(200_000.0)


@pytest.mark.usefixtures("march_glaciers")
def test_march_hands_its_cost_options_to_every_ice_solve(monkeypatch):
    # #1100: the march never passed its MarchCost to step_ice, so `dijkstra_limit_m` never
    # bounded a march's distance search. Every substep's solve must now receive it.
    seen = []
    real = ice_sheet.step_ice

    def step_ice(*args, **kwargs):
        seen.append(kwargs.get("cost"))
        return real(*args, **kwargs)

    monkeypatch.setattr(ice_sheet, "step_ice", step_ice)
    cost = ice_sheet.MarchCost(trend=True, dijkstra_limit_m=750e3)
    _, entry = _march_with(monkeypatch, cost, 10_000)
    assert entry["substeps"] > 1
    assert len(seen) == entry["substeps"] and all(c is cost for c in seen)


@pytest.mark.usefixtures("march_glaciers")
def test_default_march_logs_pair_settles_only(monkeypatch):
    _, entry = _march_with(monkeypatch, ice_sheet.MarchCost(), 10_000)
    assert entry["settle_test"] in ("pair", None)
    assert entry["period"] is None and entry["trend_changes"] == []


@pytest.mark.usefixtures("march_glaciers")
@pytest.mark.parametrize(
    "preset",
    ["approx-root-loose", "approx-pred", "approx-bed-jump", "approx-fast-ramp", "approx-semi-2k", "approx-combined"],
)
def test_issue1263_approx_presets_cover_step_and_close_ledger(monkeypatch, preset):
    """#1263 opt-in approximate presets integrate the full step and keep ice/land ledgers closed."""
    fields, entry = _march_with(monkeypatch, ice_sheet.march_cost(preset), 40_000)
    assert entry["marched_years"] + entry["held_years"] == pytest.approx(40_000.0)
    ledger = fields.ice.ledger
    assert abs(ledger.residual_m3) <= 1e-3 * max(ledger.accumulation_m3, ledger.closing_m3, 1.0)


@pytest.mark.usefixtures("march_glaciers")
def test_bed_budget_jump_holds_settled_time_while_applying_abrasion(monkeypatch):
    """#1263 Avenue B: bed-budget jumps hold settled D3 time in bounded bed-cut chunks
    instead of stalling at the 1 cm per-substep threshold, while still abrading the bed."""
    cost = ice_sheet.MarchCost(
        trend=True, trend_max_substep_years=1_000.0, recurrence=True,
        bed_budget_max_cut_m=5.0, trend_fast_ramp=True,
    )
    fields, entry = _march_with(monkeypatch, cost, 100_000)
    assert entry["marched_years"] + entry["held_years"] == pytest.approx(100_000.0)
    assert entry["bed_budget_jumps"] >= 1
    assert entry["held_years"] > 0.0
    assert entry["applied_glacial_abrasion_m3"] > 0.0
    ledger = fields.ice.ledger
    assert abs(ledger.residual_m3) <= 1e-3 * max(ledger.accumulation_m3, ledger.closing_m3, 1.0)



def test_compute_hydrology_pit_with_uphill_spill_and_channel_ridge_has_no_flow_cycles():
    # Issue #1265: minimal pit-with-uphill-spill world where a channeled ridge node (11) has a
    # lower non-channel neighbor to the ocean (15) while channel preference routes it back into
    # pit 9. Without shared downhill catchments, 9 spills uphill to 11 and closes a 9 <-> 11 loop.
    elevation = np.array([
        200.0, 180.0, 160.0, 140.0, 120.0, 100.0, 80.0, 60.0, 40.0,
        14.6,  # 9: pit (all 8 nearest neighbors 5..8, 10..13 are higher)
        25.5, 29.6, 28.0, 27.0,  # 10..13: sill; 11 sees both pit 9 (chan) and ocean 15
        12.2, -10.0, -20.0, -30.0, -40.0, -50.0,
    ])
    n = len(elevation)
    channel_depth = np.zeros(n)
    channel_depth[9] = 46.0
    channel_depth[10] = 38.5
    channel_depth[11] = 44.2
    plate = quad_plate(
        0, "continental", columns=_row(n), elevation=elevation,
        lake_depth=np.zeros(n), channel_depth=channel_depth,
    )
    world = World(seed=0, plates=[plate])
    fields = hydrology.compute_hydrology(world, np.full(n, 2000.0), np.full(n, 20.0), years=100_000)

    assert hydrology.flow_cycles(fields.flow_target) == []
    assert fields.flow_target[11] == 9  # channel preference routes ridge node 11 into pit 9
    assert fields.flow_target[9] != 11  # pit 9 escapes past its catchment instead of looping
    assert float(fields.discharge_m3_s[fields.is_ocean].sum()) > 0.0


def _bypass_profile():
    elevation = np.full(40, 300.0)
    elevation[0:10] = -100.0
    elevation[10:25] = np.linspace(20.0, 280.0, 15)
    elevation[25:28] = 150.0
    elevation[28:31] = -60.0
    elevation[31:] = 300.0 + 10.0 * np.arange(9)
    return elevation


def _bypass_fields(share):
    theta = 0.05 * np.arange(40)
    world = World(seed=0, plates=[_flow_line_plate(0, theta, _bypass_profile())])
    world.groundwater_share = share
    return hydrology.compute_hydrology(world, np.full(40, 800.0), np.full(40, 15.0), years=100_000)


def test_groundwater_bypass_moves_runoff_past_the_pit_and_conserves_water():
    # #1285: a pit's catchment sends the share of its rain runoff underground to the node past
    # the rim (21); the river there gains it, rain input is unchanged and the ledger still closes.
    control, bypass = _bypass_fields(0.0), _bypass_fields(0.6)
    off, on = control.land_water_ledger, bypass.land_water_ledger
    assert off.groundwater_bypass_m3 == 0.0
    assert on.groundwater_bypass_m3 > 0.0
    assert on.rain_m3 == off.rain_m3
    assert abs(on.residual_m3) <= 1e-9 * on.rain_m3
    assert bypass.discharge_m3_s[21] > 5.0 * control.discharge_m3_s[21]
    assert bypass.lake_external_dry_runoff_m3_per_yr.sum() < control.lake_external_dry_runoff_m3_per_yr.sum()


def test_groundwater_bypass_off_is_bit_identical():
    explicit = _bypass_fields(0.0)
    theta = 0.05 * np.arange(40)
    world = World(seed=0, plates=[_flow_line_plate(0, theta, _bypass_profile())])
    default = hydrology.compute_hydrology(world, np.full(40, 800.0), np.full(40, 15.0), years=100_000)
    assert np.array_equal(explicit.discharge_m3_s, default.discharge_m3_s)
    assert explicit.land_water_ledger == default.land_water_ledger


def test_groundwater_bypass_closes_the_ledger_on_a_high_rim_between_pit_and_sea():
    # A tall rim near the sea: two nested roots both emerge past it. Whatever lands at the
    # ocean is booked in ocean export (the ocean-node case itself is covered in
    # test_groundwater.py), and the land ledger still closes.
    elevation = np.full(40, 300.0)
    elevation[0:10] = -100.0
    elevation[10:13] = 1500.0
    elevation[13:16] = 20.0
    elevation[16:] = 1500.0 + 10.0 * np.arange(24)
    theta = 0.05 * np.arange(40)
    world = World(seed=0, plates=[_flow_line_plate(0, theta, elevation)])
    world.groundwater_share = 0.6
    fields = hydrology.compute_hydrology(world, np.full(40, 800.0), np.full(40, 15.0), years=100_000)
    ledger = fields.land_water_ledger
    assert ledger.groundwater_bypass_m3 > 0.0
    assert abs(ledger.residual_m3) <= 1e-9 * ledger.rain_m3
    assert ledger.groundwater_to_ocean_m3 <= ledger.ocean_export_m3

@pytest.mark.parametrize(("mode", "expected", "ocean", "sea"), [
    ("kdtree", [0, 1, 2, 3, 4, 6, 7, 9, 10, 11], [1, 0, 1, 0, 1, 1, 0, 0, 1, 0], [0, 1, 0, 0, 1, 0, 1, 0, 1, 0]),
    ("healpix", [0, 0, 2, 2, 5, 5, 7, 9, 10, 11], [1, 1, 1, 1, 0, 0, 0, 0, 1, 0], [0, 0, 0, 0, 0, 0, 1, 0, 1, 0]),
])
def test_nearest_hydro_coastal_masks_match_baseline(mode, expected, ocean, sea, monkeypatch):
    # Independent b65af81f outputs on an equatorial coastline (#1374).
    from app import healpix_grid, spatial_index

    def equator(degrees):
        a = np.radians(degrees)
        return np.stack([np.cos(a), np.sin(a), np.zeros_like(a)], axis=1)

    hydro = SimpleNamespace(points=equator(np.arange(12) * 30 + 4), is_ocean=np.arange(12) % 2 == 0, is_sea=np.arange(12) % 3 == 1)
    world = World(seed=1, plates=[], node_cloud_resample_mode=mode, hydrology_cache=hydro)
    xyz = equator([8., 21., 52., 81., 136., 170., 203., 275., 304., 337.]).reshape(2, 5, 3)
    index = spatial_index.SpatialIndex if mode == "kdtree" else healpix_grid.NodePixelIndex
    original = index.query
    calls = []

    def query(self, rows, **kwargs):
        calls.append(len(rows))
        return original(self, rows, **kwargs)

    monkeypatch.setattr(index, "query", query)
    fallback = np.zeros((2, 5), dtype=bool)
    np.testing.assert_array_equal(hydrology.sample_is_ocean(world, xyz, fallback), np.reshape(ocean, (2, 5)))
    np.testing.assert_array_equal(hydrology.sample_is_sea(world, xyz, fallback), np.reshape(sea, (2, 5)))
    np.testing.assert_array_equal(hydrology._nearest_hydro_node_idx(hydro, xyz, mode), expected)
    assert calls == [10]


@pytest.mark.parametrize("mode", ["kdtree", "healpix"])
def test_empty_ice_snapshot_has_no_opening_frictional_heat(mode):
    ice = SimpleNamespace(sliding_speed_m_per_yr=np.zeros(0), warm_based=np.zeros(0, dtype=bool))
    hydro = SimpleNamespace(points=np.empty((0, 3)), ice=ice)
    world = World(seed=0, plates=[], node_cloud_resample_mode=mode, hydrology_cache=hydro)
    np.testing.assert_array_equal(hydrology._opening_frictional_heat(world, np.eye(3), np.zeros(3)), np.zeros(3))


def _deep_ocean_legacy_world(march_enabled: bool = True, stop_mode: str = "resolve", max_substeps: int | None = None):
    theta = 0.002 * np.arange(12)
    elevation = np.where(np.arange(12) < 6, 400.0, -4000.0)
    plate = _flow_line_plate(0, theta, elevation)
    # Place 4500 m physically grounded legacy ice on deep ocean nodes (6..11).
    legacy = np.where(np.arange(12) >= 6, 4500.0, 0.0)
    plate.set_fields_on_plate(glacier_depth=legacy)
    world = World(
        seed=0,
        plates=[plate],
        simulate_glacier_march=march_enabled,
        glacier_stop_mode=stop_mode,
        glacier_max_substeps=max_substeps,
    )
    return world


@pytest.mark.usefixtures("march_glaciers")
def test_legacy_deep_ocean_calves_under_zero_duration_and_disabled_march():
    # 1) Direct compute_hydrology(..., years=0.0): returns zeroed deep-ocean ice as diagnostic,
    #    leaves persisted plate glacier_depth and glacier_water_account_m3 untouched.
    world = _deep_ocean_legacy_world(march_enabled=False)
    world.glacier_water_account_m3 = 2.48e9
    fields = hydrology.compute_hydrology(world, np.zeros(12), np.full(12, -30.0), years=0.0)
    assert np.all(fields.glacier_depth[6:] == 0.0)
    assert fields.glacier_water_ledger is None
    assert np.all(world.plates[0].collect("glacier_depth")[6:] == 4500.0)
    assert world.glacier_water_account_m3 == pytest.approx(2.48e9)

    # 2) simulate_glacier_march=False on years > 0 via erosion.apply_erosion: commits zeroed
    #    deep-ocean ice and persists the closed glacier-water balance.
    from app.hydroclimate import erosion

    areas = _node_areas(world)
    expected_calved = float(np.dot(np.full(6, 4500.0), areas[6:]))
    erosion.apply_erosion(world, 250.0)
    committed = world.hydrology_cache
    assert np.all(world.plates[0].collect("glacier_depth")[6:] == 0.0)
    assert np.all(committed.ice.ice_release_depth_m[6:] == 0.0)
    assert committed.glacier_meltwater_ledger is not None
    assert committed.glacier_meltwater_ledger.input_m3 == 0.0
    assert committed.ice.ledger.calved_m3 == pytest.approx(expected_calved, rel=1e-12)
    assert abs(committed.ice.ledger.residual_m3) <= max(1.0, 1e-10 * committed.ice.ledger.opening_m3)
    gw = committed.glacier_water_ledger
    assert gw is not None
    assert gw.opening_m3 == pytest.approx(2.48e9, rel=1e-12)
    assert gw.calving_release_m3 == pytest.approx(2.48e9, rel=1e-12)
    assert gw.melt_release_m3 == 0.0
    assert gw.closing_m3 == pytest.approx(0.0, abs=1.0)
    assert abs(gw.residual_m3) <= max(1.0, 1e-10 * gw.opening_m3)
    assert world.glacier_water_account_m3 == pytest.approx(0.0, abs=1.0)

    # Next interval opens from 0 with no repeated release.
    fields_next = hydrology.compute_hydrology(world, np.zeros(12), np.full(12, -30.0), years=250.0)
    assert fields_next.glacier_water_ledger.opening_m3 == pytest.approx(0.0, abs=1.0)
    assert fields_next.glacier_water_ledger.calving_release_m3 == 0.0


@pytest.mark.usefixtures("march_glaciers")
@pytest.mark.parametrize("max_substeps", [1, 6])
def test_legacy_deep_ocean_calving_excluded_from_max_mode_hold_window(max_substeps):
    ice_sheet.MARCH_LOG.clear()
    world = _deep_ocean_legacy_world(march_enabled=True, stop_mode="max", max_substeps=max_substeps)
    areas = _node_areas(world)
    expected_calved = float(np.dot(np.full(6, 4500.0), areas[6:]))
    # Positive cold snowfall with no melt on land: one-time opening calving must NOT let
    # max-mode hold the growing sheet and book snowfall as calving.
    fields = hydrology.compute_hydrology(world, np.full(12, 10.0), np.full(12, -60.0), years=2500.0)
    entry = ice_sheet.MARCH_LOG[-1]
    assert entry["refused_holds"] > 0
    assert entry["held_years"] == 0.0
    assert np.all(fields.glacier_depth[6:] == 0.0)
    assert fields.ice.calved_m3.sum() == pytest.approx(fields.ice.ledger.calved_m3, rel=1e-12)
    assert fields.ice.ledger.calved_m3 == pytest.approx(expected_calved, rel=1e-12)
    assert np.all(fields.ice.ice_release_depth_m[6:] == 0.0)
    assert fields.glacier_water_ledger is not None
    assert abs(fields.glacier_water_ledger.residual_m3) <= max(
        1.0, 1e-10 * (fields.glacier_water_ledger.opening_m3 + fields.glacier_water_ledger.frozen.retained_m3),
    )
    assert fields.glacier_water_ledger.calving_release_m3 > 0.0
    assert abs(fields.ice.ledger.residual_m3) <= max(1.0, 1e-10 * (fields.ice.ledger.opening_m3 + fields.ice.ledger.accumulation_m3))
    # Next interval does not repeat the legacy calving loss.
    world.plates[0].set_fields_on_plate(glacier_depth=fields.glacier_depth)
    fields_next = hydrology.compute_hydrology(world, np.zeros(12), np.full(12, -60.0), years=250.0)
    assert fields_next.ice.ledger.calved_m3 == 0.0


@pytest.mark.usefixtures("march_glaciers")
@pytest.mark.parametrize("max_substeps", [1, 6])
def test_legacy_deep_ocean_mixed_early_hold_preserves_melt_and_shelf_split(monkeypatch, max_substeps):
    # Controlled substep fixture: land melt (node 0) + recurring shelf calving inside
    # body.domain_nodes (node 5) + one-time deep-ocean opening rejection outside all domains
    # (node 6) on substep 1 only. Early max-mode hold must preserve the 1:1 melt/shelf split
    # and assign zero held calving to node 6.
    ice_sheet.MARCH_LOG.clear()
    theta = 0.002 * np.arange(12)
    elevation = np.where(np.arange(12) < 6, 400.0, -4000.0)
    plate = _flow_line_plate(0, theta, elevation)
    opening = np.zeros(12)
    opening[0] = 100.0
    opening[5] = 100.0
    opening[6] = 4500.0
    plate.set_fields_on_plate(glacier_depth=opening)
    world = World(
        seed=0, plates=[plate], simulate_glacier_march=True,
        glacier_stop_mode="max", glacier_max_substeps=max_substeps,
    )
    areas = _node_areas(world)
    call_count = 0
    expected_reject = 4500.0 * float(areas[6])

    def fake_step_ice(points, neighbor_idx, area_m2, elev, defl, sea_level_m, prev_depth, climate, mobile, is_ocean, years, *a, **kw):
        nonlocal call_count
        call_count += 1
        n = len(points)
        new_d = np.zeros(n)
        new_d[0] = 100.0
        new_d[5] = 100.0
        calved = np.zeros(n)
        calved[5] = 1.0 * float(area_m2[5])
        rej = expected_reject if call_count == 1 else 0.0
        if call_count == 1:
            calved[6] = rej
        melt_depth = np.zeros(n)
        melt_depth[0] = 1.0 * float(area_m2[5]) / float(area_m2[0])
        sm = float(melt_depth[0] * area_m2[0])
        shelf_c = float(calved[5])
        acc = sm + shelf_c
        body = ice_sheet.BodyBalance(
            nodes=np.array([0, 5]), domain_nodes=np.array([0, 5]),
            opening_m3=float(opening[0] * area_m2[0] + opening[5] * area_m2[5]),
            accumulation_m3=acc, surface_melt_m3=sm, basal_melt_m3=0.0,
            calved_m3=shelf_c, overflow_m3=0.0,
            closing_m3=float(new_d[0] * area_m2[0] + new_d[5] * area_m2[5]),
            capped_m3=0.0, margin_m=0.0, saturated=False,
        )
        ledger = ice_sheet.IceLedger(
            opening_m3=float(np.dot(prev_depth, area_m2)),
            accumulation_m3=acc, surface_melt_m3=sm, basal_melt_m3=0.0,
            calved_m3=shelf_c + rej, overflow_m3=0.0,
            closing_m3=float(np.dot(new_d, area_m2)), capped_m3=0.0,
        )
        frozen = ice_sheet.FrozenPrecipitation(land_m3=acc, ocean_retained_m3=0.0, retained_m3=acc, bare_melted_m3=0.0)
        ice = ice_sheet.IceStep(
            thickness=new_d.copy(), covered=(new_d > 0.0).astype(float),
            warm_based=np.zeros(n, dtype=bool), balance_flux_m3_per_yr=np.zeros(n),
            sliding_speed_m_per_yr=np.zeros(n), calved_m3=calved, ledger=ledger,
            bodies=[body], frozen_precipitation=frozen,
            ice_release_depth_m=melt_depth, surface_melt_depth_m=melt_depth,
            bare_snowmelt_depth_m=np.zeros(n),
        )
        return new_d, melt_depth, ice

    monkeypatch.setattr(ice_sheet, "step_ice", fake_step_ice)
    fields = hydrology.compute_hydrology(world, np.full(12, 10.0), np.full(12, -30.0), years=2500.0)
    entry = ice_sheet.MARCH_LOG[-1]
    assert entry["substeps"] == max_substeps
    assert entry["held_years"] > 0.0
    assert fields.ice.calved_m3[6] == pytest.approx(expected_reject, rel=1e-12)
    recurring_calved = fields.ice.ledger.calved_m3 - expected_reject
    assert recurring_calved == pytest.approx(fields.ice.ledger.surface_melt_m3, rel=1e-12)
    assert fields.ice.calved_m3[5] == pytest.approx(recurring_calved, rel=1e-12)
    assert abs(fields.ice.ledger.residual_m3) <= max(1.0, 1e-10 * (fields.ice.ledger.opening_m3 + fields.ice.ledger.accumulation_m3))


@pytest.mark.usefixtures("march_glaciers")
def test_resolve_pair_settlement_rolls_past_first_substep_opening_rejection(monkeypatch):
    # Normal `resolve` mode: pair settlement holds after >= 8 substeps (6-step trailing window),
    # so substep 1's massive one-time deep-ocean rejection has rolled out of the hold window.
    theta = 0.002 * np.arange(12)
    elevation = np.where(np.arange(12) < 6, 400.0, -4000.0)

    def run_case(with_legacy: bool):
        ice_sheet.MARCH_LOG.clear()
        plate = _flow_line_plate(0, theta, elevation)
        opening = np.zeros(12)
        opening[0] = 100.0
        opening[5] = 100.0
        if with_legacy:
            opening[6] = 4500.0
        plate.set_fields_on_plate(glacier_depth=opening)
        world = World(seed=0, plates=[plate], simulate_glacier_march=True, glacier_stop_mode="resolve")
        areas = _node_areas(world)
        rej_vol = 4500.0 * float(areas[6]) if with_legacy else 0.0
        calls = 0

        def fake_step_ice(points, neighbor_idx, area_m2, elev, defl, sea_level_m, prev_depth, climate, mobile, is_ocean, years, *a, **kw):
            nonlocal calls
            calls += 1
            n = len(points)
            new_d = np.zeros(n)
            new_d[0] = 100.0
            new_d[5] = 100.0
            calved = np.zeros(n)
            calved[5] = 1.0 * float(area_m2[5])
            rej = rej_vol if calls == 1 else 0.0
            if rej > 0.0:
                calved[6] = rej
            melt_depth = np.zeros(n)
            melt_depth[0] = 1.0 * float(area_m2[5]) / float(area_m2[0])
            sm = float(melt_depth[0] * area_m2[0])
            shelf_c = float(calved[5])
            acc = sm + shelf_c
            body = ice_sheet.BodyBalance(
                nodes=np.array([0, 5]), domain_nodes=np.array([0, 5]),
                opening_m3=float(opening[0] * area_m2[0] + opening[5] * area_m2[5]),
                accumulation_m3=acc, surface_melt_m3=sm, basal_melt_m3=0.0,
                calved_m3=shelf_c, overflow_m3=0.0,
                closing_m3=float(new_d[0] * area_m2[0] + new_d[5] * area_m2[5]),
                capped_m3=0.0, margin_m=0.0, saturated=False,
            )
            ledger = ice_sheet.IceLedger(
                opening_m3=float(np.dot(prev_depth, area_m2)),
                accumulation_m3=acc, surface_melt_m3=sm, basal_melt_m3=0.0,
                calved_m3=shelf_c + rej, overflow_m3=0.0,
                closing_m3=float(np.dot(new_d, area_m2)), capped_m3=0.0,
            )
            frozen = ice_sheet.FrozenPrecipitation(land_m3=acc, ocean_retained_m3=0.0, retained_m3=acc, bare_melted_m3=0.0)
            ice = ice_sheet.IceStep(
                thickness=new_d.copy(), covered=(new_d > 0.0).astype(float),
                warm_based=np.zeros(n, dtype=bool), balance_flux_m3_per_yr=np.zeros(n),
                sliding_speed_m_per_yr=np.zeros(n), calved_m3=calved, ledger=ledger,
                bodies=[body], frozen_precipitation=frozen,
                ice_release_depth_m=melt_depth, surface_melt_depth_m=melt_depth,
                bare_snowmelt_depth_m=np.zeros(n),
            )
            return new_d, melt_depth, ice

        monkeypatch.setattr(ice_sheet, "step_ice", fake_step_ice)
        fields = hydrology.compute_hydrology(world, np.full(12, 10.0), np.full(12, -30.0), years=10_000.0)
        return fields, ice_sheet.MARCH_LOG[-1], rej_vol

    f_leg, log_leg, rej_vol = run_case(with_legacy=True)
    f_ctl, log_ctl, _ = run_case(with_legacy=False)
    assert log_leg["substeps"] >= 8 and log_leg["held_years"] > 0.0
    assert log_leg["substeps"] == log_ctl["substeps"]
    assert f_leg.ice.calved_m3[6] == pytest.approx(rej_vol, rel=1e-12)
    assert f_leg.ice.ledger.calved_m3 - rej_vol == pytest.approx(f_ctl.ice.ledger.calved_m3, rel=1e-12)
    assert f_leg.ice.ledger.surface_melt_m3 == pytest.approx(f_ctl.ice.ledger.surface_melt_m3, rel=1e-12)


@pytest.mark.usefixtures("march_glaciers")
def test_grounded_marine_glacier_march_receives_bed_air():
    n = 12
    z = np.full(n, -100.)
    plate = _flow_line_plate_with_lake(0, .002 * np.arange(n), z, np.zeros(n), glacier_depth=np.full(n, 300.))
    world = World(seed=0, plates=[plate])
    wet = np.full(n, 10.)
    fields = hydrology.compute_hydrology(
        world, np.full(n, 100.), wet, years=100., seasonal_amplitude_at_nodes=np.full(n, 5.),
        air_temperature_at_nodes=wet, ocean_temperature_at_nodes=wet,
        air_temperature_elevation_at_nodes=z, glacier_temperature_at_nodes=np.full(n, -20.),
    )
    assert fields.is_ocean.all()
    assert fields.ice.ledger.accumulation_m3 > 0
    assert fields.ice.ledger.surface_melt_m3 == 0.
    assert not np.any(fields.lake_ice_m)


def test_only_grounded_marine_ice_uses_the_bed_air_correction():
    # Headland, bare shelf, floating ice, grounded sheet and legacy deep ice.
    air = hydrology._glacier_air_at_opening(
        np.full(5, 8.), np.full(5, -12.), np.array([0., 0., 50., 300., 900.]),
        np.array([10., -100., -100., -100., -600.]), 0., np.array([False, True, True, True, True]),
        np.array([[1], [2], [3], [0], [3]]),
    )
    np.testing.assert_array_equal(air, [-12., 8., 8., -12., 8.])


def test_marine_facing_margin_uses_ocean_even_when_climate_cell_is_dry():
    air = hydrology._glacier_air_at_opening(
        np.full(7, -10.), np.full(7, -1.75), np.array([0., 0., 300., 300., 300., 300., 300.]),
        np.full(7, -100.), 0., np.ones(7, bool),
        np.array([[1, 2, 3, 4], [0, 2, 3, 4], [0, 1, 3, 4], [1, 2, 4, 5],
                  [2, 3, 5, 6], [2, 3, 4, 6], [2, 3, 4, 5]]),
        ocean_temperature=np.full(7, 4.),
    )
    # Open, straight front, embayment, then insulated marine interior.
    np.testing.assert_array_equal(air, [4., 4., 4., 1.125, -1.75, -1.75, -1.75])


def test_inland_lake_lapses_from_cell_to_surface_once_with_glacier_bed_air(monkeypatch):
    n = 12
    bed = np.full(n, 500.)
    bed[5] = 200.
    lake = np.zeros(n)
    lake[5] = 100.
    plate = _flow_line_plate_with_lake(0, .002 * np.arange(n), bed, lake)
    water = hydrology._lake_water_surface_temperature_c
    measured = []

    def sample(*args):
        level = args[5].level_from_depth(np.array([100.]), np.array([5]))[0]
        temperature = water(*args)
        measured.append((level, temperature[5]))
        return temperature

    monkeypatch.setattr(hydrology, "_lake_water_surface_temperature_c", sample)
    fields = hydrology.compute_hydrology(
        World(seed=0, plates=[plate]), np.zeros(n), np.full(n, -8.), years=1.,
        air_temperature_at_nodes=np.full(n, -8.), air_temperature_elevation_at_nodes=np.full(n, 1000.),
        glacier_temperature_at_nodes=-8. + .0075 * (1000. - bed),
    )
    assert not fields.is_ocean[5]
    level, temperature = measured[0]
    assert bed[5] < level < 1000.
    assert temperature == pytest.approx(-8. + .0075 * (1000. - level))


@pytest.mark.usefixtures("march_glaciers")
def test_exposed_marine_column_in_dry_pixel_melts_from_ocean_field():
    # One grounded marine cell, every neighbor open. The coarse pixel
    # is cold land, so using the general temperature would give no melt.
    n = 12
    glacier = np.zeros(n)
    glacier[5] = 300.
    plate = _flow_line_plate_with_lake(
        0, .002 * np.arange(n), np.full(n, -100.), np.zeros(n), glacier_depth=glacier,
    )
    fields = hydrology.compute_hydrology(
        World(seed=0, plates=[plate]), np.zeros(n), np.full(n, -10.), years=1.,
        ocean_temperature_at_nodes=np.full(n, 8.), glacier_temperature_at_nodes=np.full(n, -12.),
    )
    assert fields.is_ocean.all()
    assert fields.ice.surface_melt_depth_m[5] > 0.


def test_march_abrasion_kernel_matches_the_python_abrasion_law():
    # #304: the march abrades through a Rust copy of the law; its constants must not drift.
    sliding = np.array([0.0, 30.0, 900.0])
    raw = np.zeros(3)
    hydrology._apply_march_abrasion(
        sliding, 1000.0, 2.0, np.zeros(3, dtype=bool), np.zeros(3), np.full(3, 1e9), np.ones(3),
        raw, np.zeros(3), np.zeros(3),
    )
    np.testing.assert_allclose(raw, glacier_erosion.abrasion_depth_m(sliding, 1000.0, 2.0), rtol=1e-12)
