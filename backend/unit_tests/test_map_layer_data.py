import base64

import numpy as np
import pytest
from app import geometry, map_layer_data, map_overlays, mantle
from app.world import generate_world

from .conftest import climate_enabled

# These render and read the climate, so they run with climate and biomes stepping (the
# suite default is off, see conftest.py; GitHub #1295).
pytestmark = pytest.mark.usefixtures("climate_on")


@pytest.fixture(scope="module")
def world():
    with climate_enabled():  # set up before the function-scoped `climate_on` runs
        return generate_world(seed=3, num_plates=4, node_density=0.5, climate_density=0.5, cratons_first=False)


@pytest.mark.parametrize("layer", map_overlays.SCALAR_OVERLAY_LAYERS)
def test_scalar_layers_carry_a_whole_grid_of_colour_and_value(world, layer):
    data = map_layer_data.layer_data(world, {layer})[layer]
    cells = np.frombuffer(base64.b64decode(data["rgba_base64"]), dtype=np.uint8)
    assert cells.size == data["width"] * data["height"] * 4
    assert cells[3::4].min() >= 1  # 0 is not a value code
    spec = map_overlays.SCALAR_OVERLAYS[layer]
    assert [level["major"] for level in data["levels"]] == [v in spec.major_levels for v in spec.levels]
    assert 0.0 <= data["alpha"][0] <= data["alpha"][1] <= 1.0


@pytest.mark.parametrize("layer", [map_overlays.WIND_LAYER, map_overlays.OCEAN_CURRENTS_LAYER])
def test_flow_layers_send_unit_sphere_arrows_slowest_first(world, layer):
    data = map_layer_data.layer_data(world, {layer})[layer]
    assert data["arrows"]
    widths = [a["width_frac"] for a in data["arrows"]]
    assert widths == sorted(widths)
    points = np.array(data["arrows"][0]["points"])
    np.testing.assert_allclose(np.linalg.norm(points, axis=1), 1.0, atol=1e-3)


def test_plate_motion_arrows_follow_each_plate_velocity():
    world = generate_world(seed=3, num_plates=4, node_density=0.5, climate_density=0.5, cratons_first=False)
    omega = np.array([0.0, 0.0, mantle.cm_per_yr_to_rad_per_yr(4.0)])
    for plate in world.plates:
        plate.set_omega(omega)
    arrows = map_layer_data.layer_data(world, {map_layer_data.PLATE_MOTION_LAYER})[map_layer_data.PLATE_MOTION_LAYER]["arrows"]
    equatorial = [np.array(a["points"]) for a in arrows if abs(np.array(a["points"])[3, 2]) < 0.1]
    assert equatorial
    for points in equatorial:
        # Eastward (a positive spin about +z), about 4 cm/yr times the arrow scale long.
        assert np.dot(points[-1] - points[0], np.cross([0.0, 0.0, 1.0], points[3])) > 0
        length_deg = np.degrees(geometry.angular_distance(points[0], points[-1]))
        assert length_deg == pytest.approx(4.0 * map_layer_data.PLATE_MOTION_DEG_PER_CM_YR, rel=0.02)


def test_still_plates_have_no_motion_arrows():
    world = generate_world(seed=3, num_plates=4, node_density=0.5, climate_density=0.5, cratons_first=False)
    for plate in world.plates:
        plate.set_omega(np.zeros(3))
    data = map_layer_data.layer_data(world, {map_layer_data.PLATE_MOTION_LAYER})
    assert data[map_layer_data.PLATE_MOTION_LAYER]["arrows"] == []


def test_only_the_requested_layers_come_back(world):
    assert set(map_layer_data.layer_data(world, {map_overlays.WIND_LAYER})) == {map_overlays.WIND_LAYER}
    with pytest.raises(ValueError):
        map_layer_data.layer_data(world, {"plateBoundariesLayer"})
