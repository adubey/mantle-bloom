"""Check #1485's motivating save with the current directory's engine.

    backend/.venv/bin/python <issue-tree>/bin/debug/polar_coast.py <save.bloom>

Report all ice-free Arctic lowland nodes adjoining the ocean, not a chosen site.
"""
import json
from pathlib import Path
import sys

import numpy as np
from scipy.spatial import cKDTree

sys.path.insert(0, str(Path.cwd() / "backend"))
from app import geometry, globe_mesh, persistence, render_image  # noqa: E402
from app.hydroclimate import biomes, climate, eustasy, hydrology, sea_ice  # noqa: E402


def coast(world):
    fields = climate.optional_climate(world)
    source = "cached"
    if fields is None:
        fields = climate.compute_climate(world, *climate.grid_dimensions(world.climate_density))
        climate.publish_climate(world, fields)
        source = "recomputed"
    xyz, bed = render_image._node_cloud_and_tree(world)[:2]
    depth = render_image._grounded_glacier_depth(world, xyz, bed)
    lat, lon = np.degrees(geometry.xyz_to_latlon(xyz))
    ocean = hydrology.sample_is_ocean(world, xyz, bed <= world.sea_level_m)
    low = ((lat >= 60) & ~ocean & (depth == 0) & (bed > world.sea_level_m)
           & (bed <= world.sea_level_m + 500) & (render_image._display_lake_depth(world) == 0))
    # Pick the nearest open ocean among each lowland's eight nearest neighbours.
    nbr = cKDTree(xyz).query(xyz[low], k=9)[1][:, 1:]
    wet = ocean[nbr] & (depth[nbr] == 0)
    shore = np.flatnonzero(low)[wet.any(axis=1)]
    idx = nbr[np.arange(len(nbr)), wet.argmax(axis=1)][wet.any(axis=1)]
    area = eustasy.hypsometry(world)[1][shore] / 1e6
    before = eustasy.trapped_water_volume_m3(world)
    mesh = globe_mesh.globe_mesh(world)
    result = dict(seed=world.seed, years=world.elapsed_years, climate=source,
                  lowland_nodes=len(idx), km2=area.sum(), sea_level_m=world.sea_level_m)
    for smooth in (False, True):
        surface = render_image._surface_ice(
            world, fields, xyz, bed, depth, render_image._display_lake_depth(world),
            render_image._display_lake_ice(world), ocean, smooth_sea_ice=smooth,
        )
        state = surface.sea
        attrs = globe_mesh.elevation_attributes(world, mesh, smooth_sea_ice=smooth, soft_sea_ice_edge=False)
        np.testing.assert_array_equal(attrs["sea_ice_cover"] > 0, state.perennial[mesh.source_index])
        assert not state.fraction[depth > 0].any()
        result["smooth" if smooth else "cell"] = {
            key: float(area[mask[idx]].sum()) for key, mask in (
                ("perennial", state.perennial), ("seasonal", state.seasonal),
                ("half_year", state.fraction >= sea_ice.POLAR_SEA_ICE_FRACTION),
                ("open", state.fraction == 0))}
    for mask, name in ((state.perennial, "perennial"), (state.seasonal, "seasonal"),
                       (state.fraction == 0, "ice-free")):
        sites = idx[mask[idx]]
        if len(sites):
            i = sites[0]
            point = render_image.sample_surface_at(world, lat[i], lon[i])
            assert point["sea_ice_state"] == name
            np.testing.assert_allclose(point["sea_ice_fraction"], state.fraction[i])
            assert (point["biome_id"] == biomes.POLAR_SEA_ICE) == (state.fraction[i] >= .5)
    assert eustasy.trapped_water_volume_m3(world) == before
    return result


if __name__ == "__main__":
    print(json.dumps(coast(persistence.load_world_bytes(Path(sys.argv[1]).read_bytes())), indent=2))

