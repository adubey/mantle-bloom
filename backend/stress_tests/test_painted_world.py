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
