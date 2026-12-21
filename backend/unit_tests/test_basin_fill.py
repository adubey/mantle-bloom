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


def _fixture(precip_mm: float, pet_mm: float = 800.0):
    angle = 0.05 * np.arange(N)
    points = np.stack([np.cos(angle), np.sin(angle), np.zeros(N)], axis=1)
    idx = np.arange(N)
    neighbor_idx = np.stack([np.clip(idx - 1, 0, N - 1), np.clip(idx + 1, 0, N - 1)], axis=1)
    ocean = ELEVATION < 0.0
    reverse, undirected = basin_fill._graphs(points, neighbor_idx, 6371.0)
    return {
        "ocean": ocean, "neighbor_idx": neighbor_idx, "reverse": reverse, "undirected": undirected,
        "area_km2": np.full(N, 10_000.0), "precipitation_mm": np.full(N, precip_mm), "pet_mm": np.full(N, pet_mm),
    }


def _fill(precip_mm: float, share: float = 0.0, pet_mm: float = 800.0, z=ELEVATION):
    f = _fixture(precip_mm, pet_mm)
    return basin_fill.overflow_fill(
        z.copy(), f["ocean"], f["neighbor_idx"], f["reverse"], f["undirected"], f["area_km2"],
        f["precipitation_mm"], f["pet_mm"], share, 0.0,
    )


def test_overflowing_basin_is_filled_to_its_spill_path_at_the_drainage_gradient():
    z, log = _fill(precip_mm=1500.0)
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
    z, log = _fill(precip_mm=100.0)
    assert np.array_equal(z, ELEVATION)
    assert log[0]["overflowing"] == 0


def test_basin_holding_a_sub_sea_node_stays_closed():
    z0 = ELEVATION.copy()
    z0[7] = -30.0
    z, _ = _fill(precip_mm=1500.0, z=z0)
    assert np.array_equal(z, z0)


def test_raising_the_groundwater_share_stops_a_marginal_basin_overflowing():
    # Rain on the lake alone (700) falls short of evaporation (800); only runoff from the
    # plateau can make it overflow, and the bypass takes that away (D7).
    surface, _ = _fill(precip_mm=700.0, share=0.0)
    bypassed, _ = _fill(precip_mm=700.0, share=1.0)
    runoff = float(breaching.runoff_mm(np.array([700.0]), np.array([800.0]))[0])
    assert runoff * 5 > (800.0 - 700.0) * 3  # the plateau's runoff can cover the lake's deficit
    assert surface[BASIN].max() > ELEVATION[BASIN].max()
    assert np.array_equal(bypassed, ELEVATION)


def test_fill_converges_and_never_lowers_ground():
    z, log = _fill(precip_mm=1500.0)
    assert len(log) < basin_fill.MAX_PASSES
    assert log[-1]["overflowing"] == 0 or log[-1]["pass"] == len(log) - 1
    assert np.all(z >= ELEVATION)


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
    assert any("Filled overflowing closed basins" in str(event) for event in world.events)
