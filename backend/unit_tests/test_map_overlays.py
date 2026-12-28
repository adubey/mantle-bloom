import io

import numpy as np
import pytest
from PIL import Image
from app import geometry, map_overlays, public_view, render_image
from app.world import generate_world

from .conftest import climate_enabled

# These render and read the climate, so they run with climate and biomes stepping (the
# suite default is off, see conftest.py; GitHub #1295).
pytestmark = pytest.mark.usefixtures("climate_on")


@pytest.fixture(scope="module")
def world():
    with climate_enabled():  # set up before the function-scoped `climate_on` runs
        return generate_world(seed=3, num_plates=4, node_density=0.5, climate_density=0.5, cratons_first=False)


def _rgba(world, layer, projection="eckert4", width=400, height=222):
    image = Image.open(io.BytesIO(render_image.render_png(world, projection, layer, width, height)))
    assert image.mode == "RGBA"
    assert image.size == (width, height)
    return np.asarray(image)


@pytest.mark.parametrize("projection", ["eckert4", "behrmann", "globe"])
@pytest.mark.parametrize("layer", map_overlays.OVERLAY_LAYERS)
def test_every_overlay_is_a_transparent_layer_in_every_projection(world, layer, projection):
    # #1132: each overlay composites over the base map, so it draws something and leaves the
    # padding around the sphere (the image corner) see-through.
    alpha = _rgba(world, layer, projection)[:, :, 3]
    assert alpha[0, 0] == 0
    assert np.count_nonzero(alpha) > 0


@pytest.mark.parametrize("layer", map_overlays.SCALAR_OVERLAY_LAYERS)
def test_scalar_overlays_are_a_translucent_wash_over_the_whole_sphere(world, layer):
    # The wash must let relief and biome colours through everywhere: no pixel is opaque, and
    # the sphere is painted at most at the wash's top opacity (isolines aside).
    spec = map_overlays.SCALAR_OVERLAYS[layer]
    alpha = _rgba(world, layer)[:, :, 3]
    assert alpha.max() < 255
    painted = alpha[alpha > 0]
    top = map_overlays.SCALAR_WASH_ALPHA if spec.alpha is None else spec.alpha[1]
    assert np.mean(painted <= round(255 * top) + 2) > 0.5


@pytest.mark.parametrize("blur", [0.0, map_overlays.SCALAR_BLUR_PX])
def test_humidity_polar_coverage_before_and_after_blur(monkeypatch, blur):
    monkeypatch.setattr(map_overlays, "SCALAR_BLUR_PX", blur)
    width, height = 1100, 611
    # Put a cell centre on the seam. Even the driest wash has positive opacity.
    grid = render_image._biome_grid(100, 200)
    monkeypatch.setattr(map_overlays, "scalar_field", lambda *_: (*grid, np.zeros(100 * 200)))
    angle = np.pi / 200
    rotation = geometry.rotation_matrix(np.array([0., 0., 1.]), angle)
    png = render_image.render_png(None, "behrmann", map_overlays.HUMIDITY_LAYER, width, height, rotation)
    alpha = np.asarray(Image.open(io.BytesIO(png)))[:, :, 3]
    scale, cx, cy = map_overlays._sphere_transform("behrmann", width, height)
    a, b = render_image._sphere_extent("behrmann")[1]
    rows = np.abs(np.arange(height) + 0.5 - cy) <= b * scale
    cols = np.abs(np.arange(width) + 0.5 - cx) <= a * scale
    assert alpha[0, 0] == 0
    assert np.count_nonzero(alpha[np.ix_(rows, cols)] == 0) == 0


def test_temperature_washes_the_sphere_at_one_opacity(world):
    alpha = _rgba(world, map_overlays.TEMPERATURE_LAYER)[:, :, 3]
    painted = alpha[alpha > 0]
    wash = round(255 * map_overlays.SCALAR_WASH_ALPHA)
    assert np.mean(np.abs(painted.astype(int) - wash) <= 2) > 0.5


@pytest.mark.parametrize(
    ("layer", "dry", "wet"),
    [(map_overlays.HUMIDITY_LAYER, 0.0, 16.0), (map_overlays.PRECIPITATION_LAYER, 0.0, 4000.0)],
)
def test_moisture_washes_are_clear_where_dry_and_strong_where_wet(layer, dry, wet):
    # Review of #1132: the humidity/precipitation washes reused the standalone views' tan ->
    # green -> blue ramps and vanished into the biome colours. They are now one off-palette hue
    # whose opacity rises with the value, and neither reuses those ramps.
    spec = map_overlays.SCALAR_OVERLAYS[layer]
    assert spec.alpha is not None
    low, high = spec.alpha
    assert low < 0.1 and high > 0.6
    assert spec.colors not in (render_image.humidity_colors, render_image.precipitation_colors)
    rgb = spec.colors(np.array([dry, wet])).astype(int)
    # Saturated and not green: red or blue dominates green by a wide margin at the wet end.
    assert max(rgb[1, 0], rgb[1, 2]) - rgb[1, 1] > 100


@pytest.mark.parametrize("layer", map_overlays.LINE_OVERLAY_LAYERS)
def test_line_overlays_leave_most_of_the_map_untouched(world, layer):
    # Arrows and boundaries are opaque strokes over a halo, and nothing else.
    alpha = _rgba(world, layer)[:, :, 3]
    assert np.any(alpha == 255)
    assert np.mean(alpha == 0) > 0.5


def test_overlays_place_the_sphere_like_the_base_maps(world):
    # Same fit as every base view, so a layer lines up with the map it's drawn over.
    base = _rgba(world, "combined")
    overlay = _rgba(world, map_overlays.TEMPERATURE_LAYER)
    on_map = np.any(base[:, :, :3] != render_image.BACKGROUND_RGB, axis=-1)
    covered = overlay[:, :, 3] > 0
    assert np.mean(covered[on_map]) > 0.97
    assert np.mean(on_map[covered]) > 0.97


def test_isolines_follow_the_levels_and_skip_the_map_outline():
    spec = map_overlays.ScalarOverlay(render_image.temperature_colors, lambda v: v / 100.0, (50.0,), (50.0,))
    # Encoded values ramp left to right across the threshold; the right quarter is off the map.
    value = np.tile(1.0 + 254.0 * np.linspace(0.0, 1.0, 40), (10, 1))
    inside = np.ones(value.shape, dtype=bool)
    inside[:, 30:] = False
    minor, major = map_overlays._isoline_masks(value, inside, spec)
    assert not minor.any()
    columns = np.flatnonzero(major.any(axis=0))
    assert len(columns) == 1 and abs(columns[0] - 19.5) <= 1
    assert not major[:, 29:].any()  # the edge of `inside` isn't a contour


def test_the_freezing_line_is_drawn_as_the_major_isotherm():
    spec = map_overlays.SCALAR_OVERLAYS[map_overlays.TEMPERATURE_LAYER]
    celsius = np.tile(np.linspace(-5.0, 5.0, 30), (6, 1))
    value = 1.0 + 254.0 * spec.encode(celsius)
    minor, major = map_overlays._isoline_masks(value, np.ones(value.shape, dtype=bool), spec)
    assert major.any() and not minor.any()


def test_unknown_overlay_layer_is_refused(world):
    with pytest.raises(ValueError):
        map_overlays.render_overlay_layer(world, "nope", "eckert4", 40, 22, np.eye(3))


def test_public_viewer_offers_exactly_the_overlay_layers():
    # public_view keeps its own copy so the hosted front process needn't import the renderer.
    assert public_view.GUEST_OVERLAY_LAYERS == map_overlays.OVERLAY_LAYERS
