"""Whole-world checks of painted-map generation (#1161), too slow for unit_tests."""

import numpy as np
import pytest

from app import painted_world, worldsketch
from app import world as world_mod

SEED = 7
H, W = painted_world.PAINT_GRID_H, painted_world.PAINT_GRID_W


def _painted_masks() -> worldsketch.SketchMasks:
    """A large continent with a painted mountain range, an island, and a landmass across the
    antimeridian."""
    yy, xx = np.mgrid[0:H, 0:W]
    land = ((xx - 500) / 300) ** 2 + ((yy - 300) / 150) ** 2 < 1.0
    land |= (xx - 1000) ** 2 + (yy - 500) ** 2 < 40**2
    land |= ((xx < 80) | (xx > 1380)) & (yy > 200) & (yy < 330)
    mountain = land & (np.abs(xx - 500) < 15) & (np.abs(yy - 300) < 100)
    return worldsketch.SketchMasks(land=land, mountain=mountain, river=np.zeros_like(land))


@pytest.fixture(scope="module")
def masks():
    return _painted_masks()


@pytest.fixture(scope="module")
def worlds(masks):
    with_cratons = world_mod.generate_world(SEED, node_density=0.5, painted=masks)
    without = world_mod.generate_world(SEED, node_density=0.5, painted=masks, painted_cratons=False)
    return with_cratons, without


def test_generated_land_is_exactly_the_painted_land(worlds, masks):
    # After every relief pass, river seeding and the stats baseline, not only after plates.
    for world in worlds:
        assert painted_world.coastline_mismatch(world, masks) == 0


def test_painted_mountains_stand_higher_than_the_rest_of_the_continent(worlds, masks):
    world, _ = worlds
    on_mountain, elsewhere = [], []
    for plate in world.plates:
        points, elevation = plate.all_points_and_elevation()
        land = masks.sample_land(points)
        mountain = masks.sample_mountain(points)
        on_mountain.append(elevation[mountain])
        elsewhere.append(elevation[land & ~mountain])
    assert np.median(np.concatenate(on_mountain)) > np.median(np.concatenate(elsewhere)) + 500.0


def test_cratons_seed_only_when_asked(worlds):
    with_cratons, without = worlds
    assert with_cratons.craton_ledger["initial_m3"] > 0.0
    assert without.craton_ledger["initial_m3"] == 0.0
    assert all(np.all(p.collect("craton_crust_m") <= 0.0) for p in without.plates)


@pytest.fixture(scope="module")
def drawn_world(masks):
    """Four drawn plates, one per 90 degrees of longitude: the first two driven toward each
    other, the third north, the fourth left to the mantle."""
    label = np.broadcast_to(np.arange(W) // (W // 4), (H, W)).copy()
    motions = [
        painted_world.PlateMotion(0.0, -135.0, 5.0, 0.0),
        painted_world.PlateMotion(0.0, -45.0, -5.0, 0.0),
        painted_world.PlateMotion(-20.0, 45.0, 0.0, 5.0),
        None,
    ]
    settings = [painted_world.PaintedPlate("oceanic" if i == 1 else "auto", m) for i, m in enumerate(motions)]
    drawn = painted_world.PaintedPlates(label=label, plates=settings)
    return world_mod.generate_world(SEED, node_density=0.5, painted=masks, painted_plates=drawn), drawn


def test_drawn_plates_keep_the_coastline_and_the_drawing(drawn_world, masks):
    world, drawn = drawn_world
    assert painted_world.coastline_mismatch(world, masks) == 0
    assert len(world.plates) == 4
    for plate in world.plates:
        points, _ = plate.all_points_and_elevation()
        assert np.mean(drawn.sample(points) == plate.plate_id) > 0.97


def test_drawn_plates_start_moving_roughly_as_requested(drawn_world):
    """Under the UI's default controls (uiDefaults.ts), each plate with an arrow starts
    within ~45 degrees and a factor of two of it."""
    from app import torque

    world, drawn = drawn_world
    world.mantle_flow_multiplier = 4.0
    world.contact_drag_multiplier = 0.5
    world.ridge_push_form = "potential_energy"
    world.slab_drag_form = "trench_normal"
    world.age_force_column = True
    omegas = torque.solve_plates_quasistatic(world)
    for plate in world.plates:
        motion = drawn.plates[plate.plate_id].motion
        if motion is None:
            continue
        points, _ = plate.all_points_and_elevation()
        got = np.cross(omegas[plate.plate_id], points)
        want = np.cross(motion.omega(), points)
        cosine = np.sum(got * want, axis=1) / (np.linalg.norm(got, axis=1) * np.linalg.norm(want, axis=1))
        ratio = np.linalg.norm(got, axis=1).mean() / np.linalg.norm(want, axis=1).mean()
        assert cosine.mean() > np.cos(np.radians(45.0)), plate.plate_id
        assert 0.5 < ratio < 2.0, (plate.plate_id, ratio)
