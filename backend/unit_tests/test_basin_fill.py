"""Basin fill at generation (#1285): the overflow test and flood on a small graph, the raise
written through isostatic backing on a generated world."""

import numpy as np
import pytest
from app import basin_fill, plates
from app.hydroclimate import breaching

N = 14
# Sea at 0-1, a coastal slope, a rim (4-5), a closed basin (6-8) and a high plateau draining
# into it (9-13).
ELEVATION = np.array([-100, -100, 50, 120, 400, 400, 60, 40, 60, 600, 620, 640, 660, 680], dtype=float)
BASIN = [6, 7, 8]


def _fixture(z, precip_mm, pet_mm: float = 800.0, radius_km: float = 6371.0):
    n = len(z)
    angle = 0.05 * np.arange(n)
    points = np.stack([np.cos(angle), np.sin(angle), np.zeros(n)], axis=1)
    idx = np.arange(n)
    neighbor_idx = np.stack([np.clip(idx - 1, 0, n - 1), np.clip(idx + 1, 0, n - 1)], axis=1)
    reverse, undirected = basin_fill._graphs(points, neighbor_idx, radius_km)
    return {
        "ocean": np.asarray(z) < 0.0, "neighbor_idx": neighbor_idx, "reverse": reverse, "undirected": undirected,
        "area_km2": np.full(n, 10_000.0), "precipitation_mm": np.broadcast_to(np.asarray(precip_mm, dtype=float), (n,)).copy(),
        "pet_mm": np.full(n, pet_mm),
    }


def _fill(precip_mm, share: float = 0.0, pet_mm: float = 800.0, z=ELEVATION, radius_km: float = 6371.0):
    f = _fixture(z, precip_mm, pet_mm, radius_km)
    return basin_fill.overflow_fill(
        np.asarray(z, dtype=float).copy(), f["ocean"], f["neighbor_idx"], f["reverse"], f["undirected"], f["area_km2"],
        f["precipitation_mm"], f["pet_mm"], share, 0.0,
    )


def test_overflowing_basin_is_filled_to_its_spill_path_at_the_drainage_gradient():
    z, log, _ = _fill(precip_mm=1500.0)
    assert log[0]["overflowing"] == 1
    # The basin now drains: every basin node sits at or above the rim, climbing away from it.
    assert np.all(z[BASIN] >= ELEVATION[4] - 1e-9)
    assert np.all(np.diff(z[[5, 6, 7, 8]]) >= 0.0)
    step_km = 2.0 * np.arcsin(0.5 * np.linalg.norm(np.array([np.cos(0.05) - 1.0, np.sin(0.05)]))) * 6371.0
    assert z[7] - z[6] == pytest.approx(0.01 * step_km, rel=0.05)
    # Ground already above the spill path, and the sea, are untouched.
    assert np.array_equal(z[9:], ELEVATION[9:]) and np.array_equal(z[:2], ELEVATION[:2])
    assert np.all(z >= ELEVATION)


def test_arid_basin_stays_closed():
    z, log, _ = _fill(precip_mm=100.0)
    assert np.array_equal(z, ELEVATION)
    assert log[0]["overflowing"] == 0


def test_basin_holding_a_sub_sea_node_stays_closed():
    z0 = ELEVATION.copy()
    z0[7] = -30.0
    z, _, _ = _fill(precip_mm=1500.0, z=z0)
    assert np.array_equal(z, z0)


def test_raising_the_groundwater_share_stops_a_marginal_basin_overflowing():
    # Rain on the lake alone (700) falls short of evaporation (800); only runoff from the
    # plateau can make it overflow, and the bypass takes that away (D7).
    surface, _, _ = _fill(precip_mm=700.0, share=0.0)
    bypassed, _, _ = _fill(precip_mm=700.0, share=1.0)
    runoff = float(breaching.runoff_mm(np.array([700.0]), np.array([800.0]))[0])
    assert runoff * 5 > (800.0 - 700.0) * 3  # the plateau's runoff can cover the lake's deficit
    assert surface[BASIN].max() > ELEVATION[BASIN].max()
    assert np.array_equal(bypassed, ELEVATION)


def test_fill_converges_and_never_lowers_ground():
    z, log, converged = _fill(precip_mm=1500.0)
    assert converged and len(log) < basin_fill.MAX_PASSES
    assert np.all(z >= ELEVATION)


def test_pit_whose_catchment_is_only_its_own_surface_does_not_crash():
    # Both rims drain to sea, so no runoff reaches the pit: supply is rain on the lake alone.
    z0 = np.array([-100.0, 400.0, 50.0, 400.0, -100.0])
    wet, _, converged = _fill(precip_mm=1500.0, z=z0)
    assert converged and wet[2] > z0[2]
    dry, _, _ = _fill(precip_mm=100.0, z=z0)
    assert np.array_equal(dry, z0)


def test_a_wet_basin_does_not_raise_a_dry_basin_beside_it():
    z0 = np.array([-100, 400, 50, 300, 60, 500, 600, 400, -100, 400, 50, 400, -100], dtype=float)
    rain = np.zeros(len(z0))
    rain[10] = 1500.0
    z, log, _ = _fill(precip_mm=rain, z=z0)
    assert log[0]["overflowing"] == 1 and log[0]["closed_basins"] == 2
    assert z[10] > z0[10]
    kept = [2, 3, 4]
    assert np.array_equal(z[kept], z0[kept])


def test_drainage_gradient_scales_with_the_planet_radius():
    big, _, _ = _fill(precip_mm=1500.0, radius_km=2 * 6371.0)
    small, _, _ = _fill(precip_mm=1500.0, radius_km=6371.0)
    assert (big[7] - big[6]) == pytest.approx(2.0 * (small[7] - small[6]), rel=1e-6)


def test_write_raise_books_cover_and_keeps_elevation_backed():
    from app.world import generate_world

    world = generate_world(5, num_plates=6, node_density=0.5)
    _, plate_list = basin_fill.gather_node_positions(world.plates)
    before = np.concatenate([p.collect("elevation") for p in plate_list])
    hc_before = plates.collect_all_crustal_thickness(world.plates)
    cover_before = np.concatenate([p.collect("mobile_cover_m") for p in world.plates])
    target = before.copy()
    land = np.flatnonzero(before > 100.0)
    assert len(land) > 10
    target[land[:10]] += 80.0
    basin_fill.write_raise(world, target)
    after = np.concatenate([p.collect("elevation") for p in plate_list])
    hc_after = plates.collect_all_crustal_thickness(world.plates)
    cover_after = np.concatenate([p.collect("mobile_cover_m") for p in world.plates])
    raised = land[:10]
    assert np.abs(after[raised] - target[raised]).max() < 1e-3
    assert np.allclose(hc_after[raised] - hc_before[raised], cover_after[raised] - cover_before[raised])
    assert np.all(hc_after[raised] > hc_before[raised])
    unchanged = np.setdiff1d(np.arange(len(before)), raised)
    assert np.array_equal(after[unchanged], before[unchanged])


def _spy_fill(monkeypatch):
    calls = []
    real = basin_fill.fill_overflowing_basins

    def spy(world):
        assert world.groundwater_share == 0.0  # the fill sees the full runoff; the bypass comes on after
        report = real(world)
        calls.append(report)
        return report

    monkeypatch.setattr(basin_fill, "fill_overflowing_basins", spy)
    return calls


def test_generated_worlds_carry_the_groundwater_defaults_and_loaded_saves_do_not():
    from app import persistence
    from app.hydroclimate.groundwater import GROUNDWATER_SHARE_DEFAULT
    from app.world import generate_world

    world = generate_world(5, num_plates=6, node_density=0.5)
    assert world.groundwater_share == GROUNDWATER_SHARE_DEFAULT
    assert world.lake_sediment_capture is True
    assert generate_world(5, num_plates=6, node_density=0.5, groundwater_share=0.25).groundwater_share == 0.25
    # A save written before the options existed keeps the feature off.
    for field in ("groundwater_share", "lake_sediment_capture"):
        world.__dict__.pop(field, None)
    loaded = persistence.load_world_bytes(persistence.save_world_bytes(world))
    assert loaded.groundwater_share == 0.0 and loaded.lake_sediment_capture is False


def test_debug_scenario_worlds_keep_the_class_defaults():
    from app import debug_worlds

    world = debug_worlds.generate_debug_world(sorted(debug_worlds.DEBUG_SCENARIOS)[0], seed=1)
    assert world.groundwater_share == 0.0 and world.lake_sediment_capture is False


def test_fill_runs_only_on_synthetic_relief_worlds_and_can_be_switched_off(monkeypatch):
    from app.world import generate_world

    calls = _spy_fill(monkeypatch)
    generate_world(5, num_plates=6, node_density=0.5, cratons_first=False)
    assert calls == []
    generate_world(5, node_density=0.5, land_fraction=0.29, cratons_first=True, synthetic_relief=False)
    assert calls == []
    generate_world(5, node_density=0.5, land_fraction=0.29, cratons_first=True, synthetic_relief=True, basin_fill=False)
    assert calls == []
    world = generate_world(5, node_density=0.5, land_fraction=0.29, cratons_first=True, synthetic_relief=True)
    assert len(calls) == 1 and calls[0].converged
    assert world.groundwater_share == 0.6
    assert any("Filled overflowing closed basins" in str(event) for event in world.events)


def test_generation_rejects_a_groundwater_share_outside_zero_to_one():
    from app.world import generate_world

    with pytest.raises(ValueError):
        generate_world(5, num_plates=6, node_density=0.5, groundwater_share=1.5)


def test_a_fill_that_runs_out_of_passes_reports_not_converged(monkeypatch):
    monkeypatch.setattr(basin_fill, "MAX_PASSES", 1)
    z, log, converged = _fill(precip_mm=1500.0)
    assert not converged and len(log) == 1
    report = basin_fill.FillReport()
    report.converged = False
    assert "NOT CONVERGED" in report.summary()


@pytest.mark.usefixtures("climate_on")
def test_land_area_ratio_compares_above_sea_land_before_and_after():
    from app.world import generate_world

    world = generate_world(5, num_plates=6, node_density=0.5)
    report = basin_fill.fill_overflowing_basins(world)
    assert report.land_area_ratio >= 1.0 - 1e-12


def test_reset_bootstrap_channels_zeroes_what_the_first_bootstrap_wrote():
    from app import initial_terrain
    from app.world import generate_world

    world = generate_world(5, num_plates=6, node_density=0.5)
    assert np.concatenate([p.collect("channel_depth") for p in world.plates]).max() > 0.0
    initial_terrain.reset_bootstrap_channels(world)
    for name in ("channel_depth", "channel_width", "breach_notch_depth_m"):
        assert np.concatenate([p.collect(name) for p in world.plates]).max() == 0.0


def test_write_raise_stops_at_the_crust_cap_headroom():
    from app import lithosphere
    from app.world import generate_world

    world = generate_world(5, num_plates=6, node_density=0.5)
    _, plate_list = basin_fill.gather_node_positions(world.plates)
    plate = next(p for p in plate_list if (p.collect("elevation") > 100.0).sum() > 3)
    cap = lithosphere.max_crustal_thickness_m(float(getattr(plate, "surface_gravity_m_s2", lithosphere.GRAVITY_M_S2)))
    land = np.flatnonzero(plate.collect("elevation") > 100.0)[:3]
    hc = plate.collect("crustal_thickness_m").copy()
    hc[land] = cap - 20.0
    plate.set_fields_on_plate(crustal_thickness_m=hc)
    lithosphere.sync_plate_elevation(plate)
    offset = 0
    for p in plate_list:
        if p is plate:
            break
        offset += len(p.cell_keys)
    target = np.concatenate([p.collect("elevation") for p in plate_list])
    target[offset + land] += 500.0
    cover_before = plate.collect("mobile_cover_m").copy()
    basin_fill.write_raise(world, target)
    after = plate.collect("crustal_thickness_m")
    assert after[land].max() <= cap + 1e-6
    assert np.allclose(plate.collect("mobile_cover_m")[land] - cover_before[land], after[land] - hc[land])


@pytest.mark.usefixtures("climate_on")
def test_report_counts_the_realized_raise_when_the_crust_cap_cuts_it_short(monkeypatch):
    from app import lithosphere
    from app.world import generate_world

    world = generate_world(5, num_plates=6, node_density=0.5)
    # A cap equal to every column's current Hc leaves no headroom: nothing can be realized.
    monkeypatch.setattr(lithosphere, "max_crustal_thickness_m", lambda g=0.0: 0.0)
    report = basin_fill.fill_overflowing_basins(world)
    assert report.raised_share_of_land == 0.0 and report.fill_volume_km3 == 0.0 and report.max_raise_m == 0.0
