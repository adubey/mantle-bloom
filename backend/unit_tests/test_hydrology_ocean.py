"""Supplied-array contracts for hydrology_ocean (#1193)."""

import numpy as np
from app.hydroclimate import hydrology_ocean as hydrology


def _normalize(v):
    v = np.asarray(v, dtype=float)
    return v / np.linalg.norm(v)



def test_connected_ocean_mask_excludes_an_enclosed_interior_pit():
    # 40 nodes along an arc: a wide ocean (0-14), a thick land ridge (15-27), a small
    # sub-sea-level pocket (28-30), then more land. The ridge is far wider than the k-NN
    # neighbour count, so no below-sea-level edge ever bridges it.
    theta = 0.05 * np.arange(40)
    xyz = np.stack([np.cos(theta), np.sin(theta), np.zeros_like(theta)], axis=1)
    elevation = np.full(40, 300.0)
    elevation[0:15] = -100.0   # the world ocean
    elevation[28:31] = -60.0   # an enclosed interior depression

    # Real cells, not 1/40 of the sphere each: at that size the pit would be an ocean basin.
    mask = hydrology.connected_ocean_mask(xyz, elevation, sea_level_m=0.0, areas_m2=np.full(40, 4.0e9))

    assert mask[0:15].all()          # the ocean is ocean
    assert not mask[28:31].any()     # the enclosed pit is not
    assert not mask[15:28].any() and not mask[31:].any()  # dry land never is



def test_connected_ocean_mask_leaves_a_single_connected_ocean_untouched():
    theta = 0.05 * np.arange(20)
    xyz = np.stack([np.cos(theta), np.sin(theta), np.zeros_like(theta)], axis=1)
    elevation = np.full(20, 100.0)
    elevation[0:12] = -200.0  # one contiguous below-sea-level body

    mask = hydrology.connected_ocean_mask(xyz, elevation, sea_level_m=0.0)
    assert mask.tolist() == [True] * 12 + [False] * 8



def _enclosed_basin_arc(basin_nodes: int, cell_km2: float = 1.0e6):
    """60 nodes along an arc, each `cell_km2`: a 20-node ocean (0-19), a land ridge far wider
    than the k-NN neighbour count (20-34), then an enclosed basin of `basin_nodes` nodes at
    -3,000 m starting at node 35. Returns (xyz, elevation, areas_m2, basin slice)."""
    theta = 0.05 * np.arange(60)
    xyz = np.stack([np.cos(theta), np.sin(theta), np.zeros_like(theta)], axis=1)
    elevation = np.full(60, 500.0)
    elevation[0:20] = -4_000.0
    basin = slice(35, 35 + basin_nodes)
    elevation[basin] = -3_000.0
    return xyz, elevation, np.full(60, cell_km2 * 1e6), basin



def test_connected_ocean_mask_counts_an_ocean_sized_enclosed_basin_as_ocean():
    # #758: a body cut off from the main ocean is ocean when it is ocean-sized, by its area in
    # km^2: 9 million km^2 here. A small enclosed pit is still a lake (3 million km^2).
    xyz, elevation, areas, basin = _enclosed_basin_arc(9)
    mask = hydrology.connected_ocean_mask(xyz, elevation, 0.0, areas_m2=areas)
    assert mask[basin].all() and mask[0:20].all()

    xyz, elevation, areas, pit = _enclosed_basin_arc(3)
    mask = hydrology.connected_ocean_mask(xyz, elevation, 0.0, areas_m2=areas)
    assert not mask[pit].any() and mask[0:20].all()



def test_connected_ocean_mask_keeps_a_basin_near_the_threshold_in_its_class():
    # An 8.1 million km^2 basin crosses the threshold when sea level, or a few metres of uplift
    # on its rim cell, moves one cell's worth of area. Its class follows last step's ocean,
    # so it doesn't flip with each small elevation change (design principle 10).
    xyz, elevation, areas, basin = _enclosed_basin_arc(5, cell_km2=1.62e6)
    rim = basin.stop - 1

    def classify(rim_elevation_m, prior):
        z = elevation.copy()
        z[rim] = rim_elevation_m
        return hydrology.connected_ocean_mask(xyz, z, 0.0, areas_m2=areas, prior_ocean=prior)

    entered = classify(-5.0, None)
    assert entered[basin].all()
    # The rim cell rises 10 m above the sea: 6.48 million km^2 left, but it was ocean.
    kept = classify(5.0, entered)
    assert kept[basin.start : rim].all() and not kept[rim]
    assert classify(-5.0, kept)[basin].all()
    # Without that history the same 6.48 million km^2 basin is a lake, and it stays one.
    assert not classify(5.0, None)[basin].any()
    assert not classify(5.0, np.zeros(60, dtype=bool))[basin].any()
    # The hysteresis has a floor: a former ocean cut down to 3.24 million km^2 is a lake.
    z = elevation.copy()
    z[basin.start + 2 : basin.stop] = 5.0
    shrunk = hydrology.connected_ocean_mask(xyz, z, 0.0, areas_m2=areas, prior_ocean=entered)
    assert not shrunk[basin].any()



def test_connected_ocean_mask_one_prior_ocean_cell_does_not_latch_hysteresis():
    # #758 review: `prior_ocean` is a nearest-neighbour resample, so a stray cell can alias
    # across a one-cell ridge. One aliased cell must not drop a lake between the keep and
    # entry areas (6.5 million km^2 here) to the keep threshold -- latched, its own cells
    # would become next step's prior and hold it ocean. Most of the body having been ocean
    # does keep it.
    xyz, elevation, areas, basin = _enclosed_basin_arc(5, cell_km2=1.3e6)

    stray = np.zeros(60, dtype=bool)
    stray[basin.start] = True
    assert not hydrology.connected_ocean_mask(xyz, elevation, 0.0, areas_m2=areas, prior_ocean=stray)[basin].any()

    majority = np.zeros(60, dtype=bool)
    majority[basin.start : basin.start + 3] = True
    assert hydrology.connected_ocean_mask(xyz, elevation, 0.0, areas_m2=areas, prior_ocean=majority)[basin].all()



def test_connected_ocean_mask_keeps_a_sea_that_splits_off_the_main_ocean():
    # A 5 million km^2 sea joined to the main ocean across a shallow sill (cells 20-25) is part
    # of the largest component. When the sill rises 20 m above the sea, the sea stays ocean: it
    # held last step's ocean, so it doesn't become a dry lake that eustasy must refill when the
    # sill next drops (the flicker test_sea_level_and_land_carry_over_and_the_world_keeps_
    # stepping caught, with a 41-47 million km^2 shelf sea and the earlier crust rule).
    xyz, elevation, areas, _ = _enclosed_basin_arc(0)
    sea = slice(26, 31)
    elevation[sea] = -3_000.0

    def classify(sill_elevation_m, prior):
        z = elevation.copy()
        z[20:26] = sill_elevation_m
        return hydrology.connected_ocean_mask(xyz, z, 0.0, areas_m2=areas, prior_ocean=prior)

    joined = classify(-10.0, None)
    assert joined[sea].all()
    assert classify(10.0, joined)[sea].all()
    assert not classify(10.0, None)[sea].any()



def test_below_sea_components_labels_match_scipy():
    # #147: the union-find must number components as scipy's connected_components did
    # (by lowest node), since callers pick the ocean by label.
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    rng = np.random.default_rng(147)
    for n, k, share in ((1, 1, 1.0), (40, 3, 0.5), (400, 6, 0.6), (400, 4, 0.0), (400, 5, 1.0)):
        neighbor_idx = rng.integers(0, n, size=(n, k))
        below = rng.random(n) < share
        rows = np.repeat(np.arange(n), k)
        cols = neighbor_idx.ravel()
        keep = below[rows] & below[cols]
        graph = coo_matrix((np.ones(keep.sum()), (rows[keep], cols[keep])), shape=(n, n))
        _, expected = connected_components(graph, directed=False)
        labels = hydrology._below_sea_components(below, neighbor_idx)
        assert labels.dtype == expected.dtype
        np.testing.assert_array_equal(labels, expected)


def test_custom_overlap_threshold_changes_enclosed_basin_retention():
    xyz, elevation, areas, basin = _enclosed_basin_arc(5, cell_km2=1.3e6)
    prior = np.zeros(len(xyz), dtype=bool)
    prior[basin.start:basin.start + 3] = True
    default = hydrology.connected_ocean_mask(xyz, elevation, 0.0, areas_m2=areas, prior_ocean=prior)
    strict = hydrology.connected_ocean_mask(
        xyz, elevation, 0.0, areas_m2=areas, prior_ocean=prior, enclosed_keep_overlap_fraction=0.75,
    )
    assert default[basin].all()
    assert not strict[basin].any()
    assert strict[:20].all()
