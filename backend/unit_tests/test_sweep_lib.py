"""Sweep terrain statistics use the same physical search radius as the map."""

from pathlib import Path

import pytest
from app.world import World

from .quad_fixtures import quad_plate


@pytest.mark.parametrize("mode", ["kdtree", "healpix"])
def test_plains_fraction_uses_exact_neighbors_at_the_planet_radius(monkeypatch, mode):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "bin" / "debug"))
    import sweep_lib

    # The 700 m step is 62.55 km away at Earth radius, 31.42 km on the small planet.
    plate = quad_plate(1, columns=range(2), n=160, elevation=[100., 800.])
    world = World(seed=1, plates=[plate], node_cloud_resample_mode=mode)
    assert sweep_lib._plains_fraction_of_world(world) == 1.
    world.planet_radius_km = 3200.
    assert sweep_lib._plains_fraction_of_world(world) == 0.
