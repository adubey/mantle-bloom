import base64
import copy
import io
import threading

import av
import numpy as np
import pytest
from PIL import Image
from app import animation_render, cratons, flow_arrows, geometry, healpix_grid, lithosphere, planet, plates, projections, render_image
from app.hydroclimate import biomes, climate, climate_wind, eustasy, hydrology, sea_ice
from app.world import World, generate_world, step_world

from .conftest import climate_enabled
from .quad_fixtures import quad_plate
from .river_fixtures import spill_hop_fields

# These render and read the climate, so they run with climate and biomes stepping (the
# suite default is off, see conftest.py; GitHub #1295).
pytestmark = pytest.mark.usefixtures("climate_on")



@pytest.mark.parametrize("channels", [1, 3])
@pytest.mark.parametrize("dtype", [np.uint8, np.float64])
def test_fill_rects_fallback_preserves_overlap_and_strided_buffers(channels, dtype):
    backing = np.zeros((4, 10, channels), dtype=dtype)
    pixels = backing[:, ::2, :]
    centers = np.array([[1.0, 1.0], [2.0, 1.0], [-2.0, -2.0]])
    colors = np.array([[3] * channels, [7] * channels, [9] * channels])
    render_image._fill_rects(pixels, centers, 1.0, 1.0, colors)
    expected = np.zeros((4, 5, channels), dtype=dtype)
    expected[0:2, 0:2] = 3
    expected[0:2, 1:3] = 7
    np.testing.assert_array_equal(pixels, expected)
    assert not backing[:, 1::2].any()

def _world(seed=1, num_plates=10, continental_fraction=0.4, *, coarse=True):
    # Coarse grids unless a test needs terrain detail (#1184): most of these check rendering
    # mechanics, and generation at default density dominated their time.
    grids = dict(node_density=0.5, climate_density=0.5, fluid_density=0.5) if coarse else {}
    return generate_world(
        seed, num_plates=num_plates, continental_fraction=continental_fraction, cratons_first=False, **grids
    )


def test_render_png_accepts_a_map_renderer_without_a_world(monkeypatch):
    class TinyRenderer:
        def __init__(self):
            self.request = None

        def prepare(self, world, request):
            assert world is marker
            self.request = request
            return "detached snapshot"

        def render(self, snapshot, *, want_rgb=False):
            assert snapshot == "detached snapshot"
            assert want_rgb is False
            return b"fake png", None

    marker = object()
    renderer = TinyRenderer()
    monkeypatch.setattr(render_image, "map_renderer", renderer)

    result = render_image.render_png(marker, "behrmann", "elevation", 80, 40)

    assert result == b"fake png"
    assert renderer.request.projection == "behrmann"
    assert renderer.request.view == "elevation"
    assert (renderer.request.width, renderer.request.height) == (80, 40)
    np.testing.assert_array_equal(renderer.request.view_rotation, np.eye(3))


@pytest.fixture(scope="module")
def _default_world_template():
    """One pristine default climate-on `_world()` reused via deepcopy (#1338).

    Each call to `_world()` runs `generate_world(..., cratons_first=False)` plus
    `finish_generation`'s initial `record_stats()` climate solve. Reusing copies of this
    template avoids repeating those initial solves while keeping every test isolated.
    """
    with climate_enabled(True):
        world = _world()
    assert world.simulate_climate_biomes is True
    return world


@pytest.fixture
def default_world(_default_world_template):
    """Fresh deep copy of the default climate-on `_world()` for one consumer."""
    return copy.deepcopy(_default_world_template)


@pytest.fixture
def make_default_world(_default_world_template):
    """Callable factory returning a fresh deep copy on each call (for multi-world tests)."""
    def _make() -> World:
        return copy.deepcopy(_default_world_template)

    return _make


def _ice_world_factory(seed):
    # Each view needs pristine ice fields and render caches for the same terrain (#1364).
    with climate_enabled(True):
        template = _world(seed=seed, num_plates=8, continental_fraction=0.5)

    def fresh_world():
        return copy.deepcopy(template)

    return fresh_world


@pytest.fixture(scope="module")
def make_glacier_world():
    return _ice_world_factory(seed=7)


@pytest.fixture(scope="module")
def make_sea_ice_world():
    return _ice_world_factory(seed=11)


def _set_one_node_channel(world, depth_m, width_m) -> int:
    """Carves a single land node's channel_depth/channel_width in place (the first land node
    of the first plate that has one) -- everything else in the world is untouched, so any
    resulting hillshade difference at that one node can only be this incision, not some
    unrelated terrain feature. Returns that node's index in the whole-world node order."""
    offset = 0
    for plate in world.plates:
        land = plate.collect("elevation") > world.sea_level_m
        if np.any(land):
            break
        offset += plate.node_count()
    index = int(np.argmax(land))
    depth = plate.collect("channel_depth").copy()
    width = plate.collect("channel_width").copy()
    depth[index] = depth_m
    width[index] = width_m
    plate.set_fields_on_plate(channel_depth=depth, channel_width=width)
    return offset + index


def test_hillshade_shows_a_deep_wide_channel_as_real_relief(default_world):
    # Issue #190: a deep-and-wide-enough channel should show up as genuinely lit/shadowed
    # relief via the same directional hillshade mountains already use, not a flat darken.
    world = default_world
    baseline = render_image._hillshade_for_world(world)

    world.node_hillshade_cache = None
    world.node_kdtree_cache = None
    node = _set_one_node_channel(world, depth_m=1200.0, width_m=3000.0)
    carved = render_image._hillshade_for_world(world)[node]
    baseline = baseline[node]

    assert carved != pytest.approx(baseline, abs=1e-9)


def test_hillshade_stays_flat_for_a_deep_but_skinny_channel(default_world):
    # The issue's own explicit requirement: even a deep channel may not show up if it's skinny.
    world = default_world
    baseline = render_image._hillshade_for_world(world)

    world.node_hillshade_cache = None
    world.node_kdtree_cache = None
    node = _set_one_node_channel(world, depth_m=1200.0, width_m=20.0)
    carved = render_image._hillshade_for_world(world)[node]
    baseline = baseline[node]

    assert carved == pytest.approx(baseline, abs=1e-9)


def test_render_grid_arrays_cover_the_sphere_with_no_gaps(default_world):
    world = default_world
    xy, elevation, plate_id, lake_depth, glacier_depth, is_volcano, is_sea, half_w, half_h, _hillshade = render_image._render_grid_arrays(world, "behrmann", np.eye(3))

    n = len(xy)
    assert n > 1000  # a real full-sphere sweep, not a token few points
    assert elevation.shape == (n,)
    assert plate_id.shape == (n,)
    assert half_w.shape == (n,)
    assert half_h.shape == (n,)
    # Every cell must have a real, positive footprint -- a zero or negative half-extent
    # would mean a hole in the map regardless of how densely the grid was swept.
    assert np.all(half_w > 0)
    assert np.all(half_h > 0)
    # Sizes must actually vary row to row (projection distortion differs by latitude) -- not
    # a single fixed value applied everywhere, which would reintroduce the original gap.
    assert len(set(half_w.tolist())) > 1
    # Every grid plate_id must reference a plate that actually exists.
    live_ids = {p.plate_id for p in world.plates}
    assert set(plate_id.tolist()) <= live_ids


def test_render_grid_arrays_match_selected_projection_shape():
    world = _world(num_plates=8)
    behrmann_xy, *_ = render_image._render_grid_arrays(world, "behrmann", np.eye(3))
    eckert4_xy, *_ = render_image._render_grid_arrays(world, "eckert4", np.eye(3))
    # Same sample count (same underlying sweep), different projected coordinates.
    assert len(behrmann_xy) == len(eckert4_xy)
    assert not np.allclose(behrmann_xy[0], eckert4_xy[0])


def _close_points(n: int, step_km: float = 5.0):
    """`n` points along the equator, `step_km` apart -- close enough together that every one
    sits within TERRAIN_RELIEF_RADIUS_KM of every other for a small `n` (used by the
    _classify_terrain_relief tests below, which need a controlled local neighbourhood)."""
    from app.plates import PLANET_RADIUS_KM

    theta = np.arange(n) * (step_km / PLANET_RADIUS_KM)
    return geometry.local_xyz(np.zeros(n), theta)


def test_classify_terrain_relief_flat_land_is_plains_plateau_not_mountain():
    from app.spatial_index import SpatialIndex

    points = _close_points(10)
    elevation = np.full(10, 300.0)  # flat, well above sea level, no relief anywhere
    codes = render_image._classify_terrain_relief(points, elevation, SpatialIndex(points), sea_level_m=0.0)
    assert np.all(codes == render_image._TERRAIN_PLAINS_PLATEAU)


def test_classify_terrain_relief_sharp_step_is_mountain_not_plains_plateau():
    from app.spatial_index import SpatialIndex

    points = _close_points(10)
    # Alternating land/deep-ocean elevation: every land node's neighbourhood spans ~2300 m,
    # well past MOUNTAIN_RELIEF_THRESHOLD_M -- a real cliff/escarmpent, not a gentle plain.
    elevation = np.where(np.arange(10) % 2 == 0, 300.0, -2000.0)
    codes = render_image._classify_terrain_relief(points, elevation, SpatialIndex(points), sea_level_m=0.0)
    is_land = elevation > 0.0
    assert np.all(codes[is_land] == render_image._TERRAIN_MOUNTAIN)
    assert np.all(codes[~is_land] == render_image._TERRAIN_NONE)


def test_classify_terrain_relief_empty_world_returns_empty():
    from app.spatial_index import SpatialIndex

    empty = np.zeros((0, 3))
    codes = render_image._classify_terrain_relief(empty, np.zeros(0), SpatialIndex(_close_points(1)), sea_level_m=0.0)
    assert codes.shape == (0,)


def test_render_grid_arrays_terrain_relief_is_opt_in():
    world = _world(num_plates=8)
    default_grid = render_image._render_grid_arrays(world, "behrmann", np.eye(3))
    assert len(default_grid) == 10  # unaffected -- every existing caller's unpack still matches

    full_grid = render_image._render_grid_arrays(world, "behrmann", np.eye(3), include_terrain_relief=True)
    assert len(full_grid) == 11
    terrain = full_grid[-1]
    elevation = full_grid[1]
    assert terrain.shape == elevation.shape
    is_land = elevation > world.sea_level_m
    assert np.all(terrain[~is_land] == render_image._TERRAIN_NONE)
    assert np.all(np.isin(terrain[is_land], [render_image._TERRAIN_MOUNTAIN, render_image._TERRAIN_PLAINS_PLATEAU]))


def test_render_png_terrain_toggles_only_change_the_elevation_view():
    world = _world(num_plates=8, coarse=False)  # needs enough relief for the tints to show
    plain = render_image.render_png(world, "behrmann", "elevation", 200, 111)
    with_mountains = render_image.render_png(world, "behrmann", "elevation", 200, 111, show_mountains=True)
    with_plains = render_image.render_png(world, "behrmann", "elevation", 200, 111, show_plains_plateaus=True)
    assert with_mountains != plain
    assert with_plains != plain

    # A view with no relief information to tint shouldn't error, and the toggles shouldn't
    # perturb it -- render_png silently ignores them outside "elevation" (see main.py's own
    # render() docstring for the same contract at the API layer).
    plates_plain = render_image.render_png(world, "behrmann", "plates", 200, 111)
    plates_toggled = render_image.render_png(world, "behrmann", "plates", 200, 111, show_mountains=True)
    assert plates_plain == plates_toggled


def test_elevation_colors_matches_known_stops():
    # Exact stops from the hypsometric table should map to their exact color.
    colors = render_image.elevation_colors(np.array([-11000.0, 0.0, 9000.0]))
    assert tuple(colors[0]) == (10, 10, 40)
    assert tuple(colors[1]) == (150, 195, 222)  # waterline: pale light blue, not sandy tan
    assert tuple(colors[2]) == (222, 217, 210)
    # Never pure white -- reserved exclusively for ice cover (GLACIER_COLOR_RGB), see
    # elevation_colors' own docstring.
    assert tuple(colors[2]) != (255, 255, 255)


def test_elevation_colors_clamps_outside_the_stop_range():
    colors = render_image.elevation_colors(np.array([-999999.0, 999999.0]))
    assert tuple(colors[0]) == (10, 10, 40)
    assert tuple(colors[1]) == (222, 217, 210)


def test_elevation_colors_shifts_with_sea_level():
    # A cell right at the new sea level should get the waterline stop's color (0m in the
    # unshifted table), the same way elevation=0 does at the default sea_level_m=0.0.
    shifted = render_image.elevation_colors(np.array([500.0]), sea_level_m=500.0)
    baseline = render_image.elevation_colors(np.array([0.0]), sea_level_m=0.0)
    assert tuple(shifted[0]) == tuple(baseline[0])


def test_channel_incision_needs_both_deep_and_wide():
    depth = np.array([0.0, 500.0, 500.0, 500.0])
    width = np.array([500.0, 0.0, 500.0, 500.0])
    incision = render_image._channel_incision_m(depth, width)
    assert incision[0] == 0.0  # no depth at all -- untouched regardless of width
    assert incision[1] == 0.0  # wide but no real depth -- untouched regardless of width
    assert incision[2] == incision[3]  # same (deep, wide) input -> same incision
    assert incision[2] > 0.0  # deep AND wide -- carves real relief


def test_channel_incision_stays_near_zero_for_a_deep_but_skinny_channel():
    # The issue's own explicit requirement: even a deep channel may not show up if it's skinny
    # -- a channel narrower than CHANNEL_INCISION_MIN_WIDTH_M incises ~nothing regardless of how
    # deep it is, so it stays invisible to hillshade the same way a real relief map sampled this
    # coarsely wouldn't resolve it either.
    deep_and_skinny = render_image._channel_incision_m(np.array([1500.0]), np.array([20.0]))
    deep_and_wide = render_image._channel_incision_m(np.array([1500.0]), np.array([5000.0]))
    assert deep_and_skinny[0] == 0.0
    assert deep_and_wide[0] > 0.0


def test_channel_incision_grows_with_depth_past_the_floor():
    modest = render_image._channel_incision_m(np.array([200.0]), np.array([500.0]))
    extreme = render_image._channel_incision_m(np.array([1800.0]), np.array([500.0]))
    assert 0.0 < modest[0] < extreme[0]


def test_plate_colors_is_stable_and_wraps():
    ids = np.array([0, 1, len(render_image.PLATE_PALETTE)])
    colors = render_image.plate_colors(ids)
    assert tuple(colors[0]) == tuple(render_image.PLATE_PALETTE[0])
    # Wraps around the palette rather than indexing out of bounds.
    assert tuple(colors[2]) == tuple(colors[0])


def test_render_png_is_decodable_at_requested_size(default_world):
    world = default_world
    for view in render_image.VIEWS:
        png = render_image.render_png(world, "behrmann", view, 320, 180)
        image = Image.open(io.BytesIO(png))
        assert image.format == "PNG"
        assert image.size == (320, 180)


@pytest.mark.parametrize(("now", "remaining", "host", "flux", "stage", "radius_km"), [
    (0, 1e15, True, 1e8, None, None),           # Before birth
    (1e6, 1e15, True, 1e8, "head", 189.519),   # Oceanic head at birth
    (2e6, 0, False, 1e8, "head", 1100),        # Exhaustion does not end the window
    (2e6, 1e15, None, 1e8, "head", None),      # Unknown original host
    (4e6, 0.125, True, 1e8, "tail", 150),      # Residue at the exact transition
    (4e6, 0, True, 0, None, None),             # No tail flux
    (84e6, 0, True, 1e8, None, None),          # Tail expiry
])
def test_plume_map_matches_explorer(now, remaining, host, flux, stage, radius_km):
    """Check the projected marker itself, including the stage boundaries (#676)."""
    from unittest.mock import Mock

    from app import plumes, section_explorer

    plume = plumes.MantlePlume(
        position=(1., 0., 0.), born_years=1e6, head_end_years=4e6, tail_end_years=84e6,
        head_volume_m3=1e15, head_remaining_m3=remaining, oceanic_host=host, tail_flux_m3_per_yr=flux,
    )
    world = World(seed=0, plates=[], elapsed_years=now, mantle_plumes=[plume])
    draw = Mock()
    render_image._draw_plume_markers(draw, world, "globe", 1, 0, 0, 1, np.eye(3))
    sites = list(section_explorer._plume_sites(world))
    if stage is None:
        assert not sites
        draw.ellipse.assert_not_called()
        draw.line.assert_not_called()
        return

    site, = sites
    assert site.kind == stage
    color = render_image.PLUME_VIEW_HEAD_RGB if stage == "head" else tuple(render_image.PLUME_VIEW_TAIL_RGB)
    draw.ellipse.assert_called_once()
    assert draw.ellipse.call_args.kwargs["fill"] == color
    if radius_km is None:
        assert site.footprint is None
        draw.line.assert_not_called()
        return

    draw.line.assert_called_once()
    assert draw.line.call_args.kwargs["fill"] == color
    # At the centre of an orthographic projection every ring point is sin(angle) from the origin.
    distances = np.linalg.norm(draw.line.call_args.args[0], axis=1)
    radii_km = np.arcsin(distances) * world.planet_radius_km
    np.testing.assert_allclose(radii_km, radius_km, atol=0.001)
    if stage == "head":
        np.testing.assert_allclose(radii_km, site.footprint)


def test_plumes_view_marks_active_heads_and_heat_halo(default_world):
    """RFC 0007 (#583): the plumes debug view paints the heat halo and marks
    active head centres, unlike a plume-free world."""
    from app import plumes

    world = default_world
    world.plume_stream = {"head": [10**9, 1e18], "tail": [10**9, 1e18]}
    plain = np.asarray(Image.open(io.BytesIO(render_image.render_png(world, "behrmann", "plumes", 320, 180))))
    world.mantle_plumes = [plumes.MantlePlume(
        plume_id=0,
        position=tuple(float(v) for v in world.plates[0].all_points_and_elevation()[0][0]),
        born_years=2e6,
        head_volume_m3=7e15,
        head_remaining_m3=7e15,
        head_end_years=5e6,
        tail_flux_m3_per_yr=0.0,
        tail_end_years=5e6,
    )]
    world.elapsed_years = 3e6
    plumes.apply(world, 1e6)
    assert world.plates[0].collect("plume_heat_myr").max() > 0.0
    headed = np.asarray(Image.open(io.BytesIO(render_image.render_png(world, "behrmann", "plumes", 320, 180))))
    assert headed.shape == plain.shape
    assert np.any(headed != plain)


def test_overlay_layers_are_transparent_except_where_painted():
    world = generate_world(7, num_plates=10, continental_fraction=0.4)
    cratons.ensure_initialized(world)
    for layer in render_image.LAYER_VIEWS:
        image = Image.open(io.BytesIO(render_image.render_png(world, "behrmann", layer, 320, 180)))
        assert image.mode == "RGBA"
        assert image.size == (320, 180)
        alpha = np.asarray(image)[:, :, 3]
        # Some cells painted, and the rest (land for water, non-craton for cratons, the
        # padding around the sphere for both) left see-through.
        assert np.any(alpha == 255), layer
        assert np.any(alpha == 0), layer


def test_stream_animation_mp4_stop_event_ends_the_run_early_but_still_yields_a_video(default_world):
    world = default_world
    stop_event = threading.Event()

    # Fire the stop signal after the 2nd frame's step -- stream_animation_mp4 checks
    # `stop_event` before every individual step_fn call, so with steps_per_frame=1 this
    # should stop the run after frame 3 (frame 1 is unstepped, frames 2 and 3 each call
    # step_fn once) rather than reaching the requested 10.
    steps_taken = []

    def _counting_step(w, years):
        steps_taken.append(years)
        step_world(w, years)
        if len(steps_taken) == 2:
            stop_event.set()

    messages = list(animation_render.stream_animation_mp4(
        world, "behrmann", "elevation", 64, 64, None, 1_000_000, 1, 10,
        step_fn=_counting_step, stop_event=stop_event,
    ))

    progress = [m for m in messages if m[0] == "progress"]
    assert [m[1] for m in progress] == [1, 2, 3]  # frames 1-3 completed, then the loop broke
    assert all(m[2] == 10 for m in progress)  # `total` still reports the requested ceiling
    # elapsed_years climbs by one step per frame after the first (frame 1 is the unstepped
    # starting state), and never goes backward.
    assert [m[4] for m in progress] == sorted(m[4] for m in progress)
    assert progress[-1][4] > progress[0][4]

    done = messages[-1]
    assert done[0] == "done"
    assert done[2] is True  # stopped_early
    with av.open(io.BytesIO(done[1])) as container:
        assert sum(1 for _ in container.decode(video=0)) == 3



def test_stream_animation_mp4_preserves_frames_when_step_fails(default_world):
    import os

    world = default_world
    calls = 0

    def failing_step(w, years):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("Lake slice failed to settle")
        step_world(w, years)

    messages = list(animation_render.stream_animation_mp4(
        world, "behrmann", "elevation", 64, 64, None, 1_000_000, 1, 4,
        step_fn=failing_step,
    ))
    pipelined = render_image.compute_threads.LIMIT is None and os.environ.get("MANTLE_BLOOM_PARALLEL_RENDER") != "0"
    # In pipelined mode frame 2 is rendered in the background during step 3 and flushed into
    # the MP4 on step-3 failure without emitting a "progress" checkpoint trigger (#638, #1039).
    assert [m[1] for m in messages if m[0] == "progress"] == ([1] if pipelined else [1, 2])
    done = messages[-1]
    assert done[3] == "RuntimeError: Lake slice failed to settle"
    with av.open(io.BytesIO(done[1])) as container:
        assert sum(1 for _ in container.decode(video=0)) == 2

def test_stream_animation_mp4_runs_to_completion_when_never_stopped(default_world):
    world = default_world
    messages = list(animation_render.stream_animation_mp4(
        world, "behrmann", "elevation", 64, 64, None, 1_000_000, 1, 3,
    ))
    done = messages[-1]
    assert done[0] == "done"
    assert done[2] is False  # stopped_early


def test_stream_animation_mp4_steps_per_frame_steps_every_time_but_renders_only_the_last(default_world):
    # steps_per_frame=3 real step_fn calls per frame after the first, but still only 2 frames
    # rendered/encoded (was 5 x 3 frames, #826) -- not one bigger step_fn(world, 3 * step_years) call per frame (see
    # stream_animation_mp4's own docstring for why that distinction matters).
    world = default_world
    step_calls = []

    def _counting_step(w, years):
        step_calls.append(years)
        step_world(w, years)

    messages = list(animation_render.stream_animation_mp4(
        world, "behrmann", "elevation", 64, 64, None, 200_000, 3, 2,
        step_fn=_counting_step,
    ))
    progress = [m for m in messages if m[0] == "progress"]
    assert [m[1] for m in progress] == [1, 2]
    assert [m[4] for m in progress] == [0.0, 600_000.0]  # 3 * 200_000 per frame

    assert step_calls == [200_000] * 3  # (2 - 1) * 3 real, individual step_fn calls
    assert world.steps_taken == 3

    done = messages[-1]
    with av.open(io.BytesIO(done[1])) as container:
        assert sum(1 for _ in container.decode(video=0)) == 2  # still only 2 frames encoded


def test_stream_animation_mp4_stop_event_can_interrupt_mid_frame_batch(default_world):
    # steps_per_frame=10 but the stop event fires after the 3rd sub-step of frame 2's batch --
    # that whole batch should be abandoned (frame 2 never renders) rather than either running
    # all 10 sub-steps or rendering a partially-stepped frame.
    world = default_world
    stop_event = threading.Event()
    step_calls = []

    def _counting_step(w, years):
        step_calls.append(years)
        step_world(w, years)
        if len(step_calls) == 3:
            stop_event.set()

    messages = list(animation_render.stream_animation_mp4(
        world, "behrmann", "elevation", 64, 64, None, 100_000, 10, 5,
        step_fn=_counting_step, stop_event=stop_event,
    ))
    progress = [m for m in messages if m[0] == "progress"]
    assert [m[1] for m in progress] == [1]  # only frame 1 (unstepped) ever rendered
    assert len(step_calls) == 3  # abandoned mid-batch, not run to completion or rendered

    done = messages[-1]
    assert done[2] is True  # stopped_early


def test_stream_animation_mp4_cancels_mid_step_and_rolls_back_world(default_world):
    # Firing stop_event *inside* an in-progress step_world call should abort the step
    # promptly via trace.StepCancelled, roll `world` back to its pre-step whole-step state,
    # and still flush and return the completed frames so far.
    world = default_world
    stop_event = threading.Event()
    calls = 0

    def _mid_step_cancelling_step(w, years):
        nonlocal calls
        calls += 1
        if calls == 1:
            step_world(w, years)
            return
        # Simulate being partway through step 2 (already mutated world) when Stop is pressed.
        w.steps_taken += 1
        w.elapsed_years += years * 0.5
        w.plates[0].set_fields_on_plate(elevation=np.full(w.plates[0].node_count(), -9999.0))
        stop_event.set()
        from app import trace
        trace.check_cancelled()
        pytest.fail("check_cancelled() should have aborted the in-progress step")

    messages = list(animation_render.stream_animation_mp4(
        world, "behrmann", "elevation", 64, 64, None, 1_000_000, 1, 5,
        step_fn=_mid_step_cancelling_step, stop_event=stop_event,
    ))
    progress = [m for m in messages if m[0] == "progress"]
    assert [m[1] for m in progress] == [1, 2]  # frame 1 (unstepped) + frame 2 (step 1)
    assert world.steps_taken == 1
    assert world.elapsed_years == 1_000_000.0
    assert not np.any(world.plates[0]._field_storage("elevation") == -9999.0)

    done = messages[-1]
    assert done[0] == "done"
    assert done[2] is True  # stopped_early
    assert done[3] is None  # no error
    with av.open(io.BytesIO(done[1])) as container:
        assert sum(1 for _ in container.decode(video=0)) == 2


def test_lake_and_hydrology_deepcopy_handles_deep_hierarchy_and_preserves_readouts():
    import copy
    from app.hydroclimate.lakes import Lake

    root = Lake(lake_id=0, members=np.array([0]), floor_elevation=0.0, min_depth=0.0, max_depth=1.0)
    cur = root
    for i in range(1, 350):
        child = Lake(lake_id=i, members=np.array([i]), floor_elevation=0.0, min_depth=0.0, max_depth=1.0)
        cur.children.append(child)
        cur = child

    copied = copy.deepcopy(root)
    depth = 0
    node = copied
    while node.children:
        node = node.children[0]
        depth += 1
    assert depth == 349
    assert copied is not root


def test_stream_animation_mp4_sends_a_heartbeat_while_a_frame_batch_runs_slowly(monkeypatch, default_world):
    # GitHub issue #611: a frame's batch of slow steps with no other output tripped the
    # client's idle watchdog, which aborts the stream as stalled. A heartbeat must flow
    # whenever a step lands more than ANIMATION_HEARTBEAT_INTERVAL_S after the last line.
    world = default_world
    now = [0.0]

    def _fast_clock():
        now[0] += animation_render.ANIMATION_HEARTBEAT_INTERVAL_S + 1.0
        return now[0]

    monkeypatch.setattr("app.world._monotonic", _fast_clock)
    messages = list(animation_render.stream_animation_mp4(
        world, "behrmann", "elevation", 64, 64, None, 100_000, 3, 2,
    ))
    assert [m[0] for m in messages] == ["progress", "heartbeat", "heartbeat", "heartbeat", "progress", "done"]
    heartbeats = [m for m in messages if m[0] == "heartbeat"]
    assert all(m[1] == 2 and m[2] == 2 for m in heartbeats)  # frame 2's batch, of 2
    assert [m[3] for m in heartbeats] == sorted(m[3] for m in heartbeats)  # elapsed climbs


def test_stream_animation_mp4_stays_silent_between_frames_when_steps_are_fast(default_world):
    # The mirror: fast batches already emit a progress line per frame, so no
    # heartbeat should pad the stream.
    world = default_world
    step_calls = []

    def _fast_step(w, years):
        step_calls.append(years)

    messages = list(animation_render.stream_animation_mp4(
        world, "behrmann", "elevation", 64, 64, None, 100_000, 3, 2,
        step_fn=_fast_step,
    ))
    assert [m[0] for m in messages] == ["progress", "progress", "done"]
    assert len(step_calls) == 3  # (2 - 1) * 3 real, individual step_fn calls


def test_stream_animation_mp4_reports_step_timing_and_renders_intermediate_previews(default_world):
    import time

    world = default_world
    timings: list[float] = []
    previews: list[tuple[bytes, float, float | None]] = []

    def _step(w, years):
        time.sleep(0.01)
        w.elapsed_years += years

    def _on_preview(png_bytes, elapsed_years, _stats, rate):
        previews.append((png_bytes, elapsed_years, rate))

    messages = list(animation_render.stream_animation_mp4(
        world, "behrmann", "elevation", 64, 64, None, 100_000, 4, 2,
        step_fn=_step,
        on_preview=_on_preview,
        on_step_timing=timings.append,
        parallel_render=False,
    ))

    # Encoded MP4 still has only the 2 animation frames, not the 3 intermediate previews.
    assert [m[0] for m in messages] == ["progress", "progress", "done"]
    assert len(timings) == 4
    assert all(t > 0 for t in timings)
    assert len(previews) == 3
    assert [elapsed for _, elapsed, _ in previews] == [100_000.0, 200_000.0, 300_000.0]
    assert previews[0][0][:8] == b"\x89PNG\r\n\x1a\n"
    assert previews[0][2] is not None and previews[0][2] > 0


def test_geomorph_colors_diverge_around_zero():
    # Neutral grey at no net change, warm where the step net-lowered a node, cool where it
    # net-raised one -- and clamped to the end stops past the +-60 m band.
    neutral, erosion, deposition = render_image.geomorph_colors(np.array([0.0, -50.0, 50.0]))
    assert tuple(neutral) == (232, 232, 232)
    assert erosion[0] > erosion[2]  # more red than blue
    assert deposition[2] > deposition[0]  # more blue than red
    lo, hi = render_image.geomorph_colors(np.array([-9999.0, 9999.0]))
    assert tuple(lo) == tuple(render_image._GEOMORPH_STOP_RGB[0].astype(int))
    assert tuple(hi) == tuple(render_image._GEOMORPH_STOP_RGB[-1].astype(int))


@pytest.mark.usefixtures("climate_on")
def test_geomorph_view_renders_neutral_before_a_step_then_varies_after():
    world = _world(seed=7, num_plates=8)
    # erosion_cache is None until the first climate/erosion step -- the view falls back to a
    # flat neutral field (plus the coastline) rather than erroring.
    before = np.asarray(Image.open(io.BytesIO(render_image.render_png(world, "behrmann", "geomorph", 320, 180))).convert("RGB"))
    assert world.erosion_cache is None

    step_world(world, years=1_000_000)
    assert world.erosion_cache is not None
    assert world.erosion_cache.net_elevation_change_m.shape == world.erosion_cache.points.shape[:1]

    after = np.asarray(Image.open(io.BytesIO(render_image.render_png(world, "behrmann", "geomorph", 320, 180))).convert("RGB"))
    # A real geomorph field has erosion and deposition both -- more than one distinct color
    # away from the background, unlike the pre-step neutral fill.
    assert len(np.unique(after.reshape(-1, 3), axis=0)) > len(np.unique(before.reshape(-1, 3), axis=0))


def test_elev_reason_view_is_all_none_before_a_step_then_gains_process_codes():
    from app import plates
    from app.elevation_lines import ELEV_CHANGE_LABELS

    world = _world(seed=7, num_plates=10)
    # Freshly generated: nothing has moved elevation yet, so every node reads NONE.
    assert np.all(plates.collect_all_elev_change_reason(world.plates) == 0.0)
    before = render_image.render_png(world, "behrmann", "elevReason", 320, 180)

    for _ in range(6):
        step_world(world, years=1_000_000)

    codes = np.unique(np.round(plates.collect_all_elev_change_reason(world.plates)).astype(int))
    # More than one process code now (at minimum an erosion/deposition/marine geomorphic one),
    # and every code is a real ELEV_CHANGE_* index.
    assert len(codes) > 1
    assert codes.max() < len(ELEV_CHANGE_LABELS)
    after = render_image.render_png(world, "behrmann", "elevReason", 320, 180)
    assert after != before


def test_elev_reason_colors_are_flat_per_code_and_clamp_out_of_range():
    from app.elevation_lines import ELEV_CHANGE_LABELS

    codes = np.arange(len(ELEV_CHANGE_LABELS), dtype=float)
    colors = render_image.elev_reason_colors(codes)
    assert colors.shape == (len(ELEV_CHANGE_LABELS), 3)
    assert len({tuple(c) for c in colors}) == len(ELEV_CHANGE_LABELS)  # every code a distinct swatch
    # a code past the table (or a fractional one from a resample) clamps, never indexes OOB
    assert tuple(render_image.elev_reason_colors(np.array([999.0]))[0]) == tuple(colors[-1])


def test_node_added_and_removed_colors_are_distinct_ramps():
    # Deliberately disjoint from each other and from _OVERLAP_AGE_STOP_RGB -- warm for added,
    # cool for removed, so the three debug views are never confusable at a glance.
    fresh_added, old_added = render_image.node_added_colors(np.array([0.0, 999.0]))
    fresh_removed, old_removed = render_image.node_removed_colors(np.array([0.0, 999.0]))
    assert tuple(fresh_added) == tuple(render_image._NODE_ADDED_STOP_RGB[0].astype(int))
    assert tuple(old_added) == tuple(render_image._NODE_ADDED_STOP_RGB[-1].astype(int))
    assert tuple(fresh_removed) == tuple(render_image._NODE_REMOVED_STOP_RGB[0].astype(int))
    assert tuple(old_removed) == tuple(render_image._NODE_REMOVED_STOP_RGB[-1].astype(int))
    assert fresh_added[0] > fresh_added[2]  # added ramp reads warm (more red than blue)
    assert fresh_removed[2] > fresh_removed[0]  # removed ramp reads cool (more blue than red)


def test_overlap_age_view_renders_gap_age_dots_once_tracked():
    from app import gaps

    world = _world(seed=7, num_plates=8)
    world.plates.pop(1)  # opens a real gap
    gaps.reconcile_gap_tracks(world)
    assert len(world.gap_tracks) >= 1

    png = render_image.render_png(world, "behrmann", "overlapAge", 320, 180)
    pixels = np.asarray(Image.open(io.BytesIO(png)).convert("RGB")).reshape(-1, 3)
    # A freshly-tracked gap's age is exactly 0 -- the gap-age ramp's own first stop colour --
    # so it must appear verbatim among the rendered pixels, not just "some new colour".
    assert np.any(np.all(pixels == render_image._GAP_AGE_STOP_RGB[0].astype(int), axis=1))


def test_node_age_view_renders_more_once_points_have_been_added_and_removed():
    world = _world(seed=7, num_plates=8)
    # Freshly generated nodes have negative genesis ages, not addition events, and nothing has
    # been removed yet -- keep the all-backdrop "quiet" convention of this recent-activity view.
    before = np.asarray(Image.open(io.BytesIO(render_image.render_png(world, "behrmann", "nodeAge", 320, 180))).convert("RGB"))

    for _ in range(6):
        step_world(world, years=1_000_000)

    from app import plates as plates_module

    created = plates_module.collect_all_node_created_years(world.plates)
    assert np.any(created >= 0.0), "expected at least one node to have been created by boundary growth"

    after = np.asarray(Image.open(io.BytesIO(render_image.render_png(world, "behrmann", "nodeAge", 320, 180))).convert("RGB"))
    assert len(np.unique(after.reshape(-1, 3), axis=0)) > len(np.unique(before.reshape(-1, 3), axis=0))


def test_combined_view_encodes_biome_ids_in_the_alpha_channel(default_world):
    # Combined's per-pixel class id rides in alpha (see render_image.COMBINED_LAKE_ID_CODE's
    # comment): alpha = 255 - code, code 0 only for gaps between cells, biome_id + 1 for every
    # classified land (Köppen) or ocean (pelagic) cell, lake/glacier overlays above that.
    world = default_world
    png = render_image.render_png(world, "behrmann", "combined", 320, 180)
    image = Image.open(io.BytesIO(png))
    assert image.mode == "RGBA"

    alpha = np.asarray(image.convert("RGBA"))[:, :, 3]
    codes = 255 - alpha.astype(int)
    assert codes.min() >= 0
    assert codes.max() <= render_image.COMBINED_SEA_ID_CODE
    # Both land and ocean carry real codes now (ocean is no longer code 0).
    assert np.count_nonzero(codes) > 0.5 * codes.size

    # Other views stay plain RGB -- alpha is a Combined-only channel.
    elev = Image.open(io.BytesIO(render_image.render_png(world, "behrmann", "elevation", 320, 180)))
    assert elev.mode == "RGB"


def _pile_ice_everywhere(world, depth_m):
    for plate in world.plates:
        plate.set_fields_on_plate(glacier_depth=np.full(plate.node_count(), depth_m))


@pytest.mark.parametrize("view", ["elevation", "combined"])
def test_glacier_overlay_is_shaded_by_hillshade_not_flat(view, make_glacier_world):
    # Regression for issue #169: ice caps read as flat, texture-less plateaus even over
    # genuinely varied terrain, because the glacier overlay painted a single flat
    # GLACIER_COLOR_RGB with no relation to the hillshade the land underneath it would show.
    # Glaciating the whole world (real, naturally rugged terrain from generation) means almost
    # every pixel is "under ice" with no glacier/non-glacier boundary to blur across, so any
    # color variation among those pixels can only come from hillshade, not edge antialiasing.
    world = make_glacier_world()
    _pile_ice_everywhere(world, hydrology.GLACIER_VISIBLE_DEPTH_M + 500.0)

    png = render_image.render_png(world, "behrmann", view, 320, 180)
    pixels = np.asarray(Image.open(io.BytesIO(png)).convert("RGB"))

    glacier_rgb = np.array(render_image.GLACIER_COLOR_RGB)
    near_glacier = np.all(np.abs(pixels.astype(int) - glacier_rgb) < 60, axis=-1)
    assert near_glacier.sum() > 500  # a real, sizeable ice-covered area to sample from

    # A handful of ice-adjacent pixels differ from the flat overlay color regardless -- blur
    # and the river-line overlay both blend a few pixels toward it without touching the code
    # under test (confirmed by running this same check against the pre-fix code: it produces
    # a couple hundred such incidental pixels out of ~40k). Real per-cell hillshade variation
    # is far larger -- roughly a third of the ice-covered area -- so the bar is set well above
    # that incidental-blend noise floor.
    not_flat = near_glacier & ~np.all(np.abs(pixels.astype(int) - glacier_rgb) < 3, axis=-1)
    assert not_flat.sum() > 2000


def test_d7_ice_palette_shades_grounded_ice_and_keeps_floating_ice_flat():
    depth = np.array([10.0, 400.0, 0.0, 0.0, 0.0, 0.0])
    lake = np.array([False, False, True, False, False, False])
    ocean = np.array([False, True, False, True, True, True])
    sea = sea_ice.annual_balance(
        np.array([10.0, 10.0, 10.0, -25.0, -1.8, 10.0]),
        np.full(6, 12.0), ocean & (depth == 0.0),
    )
    ice = render_image._SurfaceIce(depth, lake, sea)
    colors = render_image._surface_ice_colors(np.zeros((6, 3)), ice, np.full(6, 0.5), 1.0)
    ice_rgb = np.array(render_image.GLACIER_COLOR_RGB)
    np.testing.assert_array_equal(colors, np.array([ice_rgb / 2, ice_rgb / 2, ice_rgb, ice_rgb, [0, 0, 0], [0, 0, 0]]))


@pytest.mark.parametrize("view", ["combined", "biome"])
def test_sea_ice_classes_on_normal_maps_leave_the_water_budget_unchanged(view, make_sea_ice_world):
    world = make_sea_ice_world()
    before = eustasy.trapped_water_volume_m3(world)
    sea_level = world.sea_level_m
    png = render_image.render_png(world, "behrmann", view, 320, 180)
    pixels = np.asarray(Image.open(io.BytesIO(png)).convert("RGBA"))
    codes = 255 - pixels[:, :, 3].astype(int)
    assert np.count_nonzero(codes == biomes.POLAR_SEA_ICE + 1) > 100
    open_ocean_codes = [biome_id + 1 for biome_id in biomes.OCEAN_IDS - {biomes.POLAR_SEA_ICE}]
    assert np.count_nonzero(np.isin(codes, open_ocean_codes)) > 100
    assert not np.any(plates.collect_all_glacier_depth(world.plates))
    assert eustasy.trapped_water_volume_m3(world) == before
    assert world.sea_level_m == sea_level


def test_polar_state_at_nodes_matches_globe_map_and_inspector(make_sea_ice_world):
    from app import globe_mesh

    world = make_sea_ice_world()
    fields = climate.compute_climate_cached(world)
    xyz, bed = render_image._node_cloud_and_tree(world)[:2]
    mesh = globe_mesh.globe_mesh(world)
    lat, lon = np.degrees(geometry.xyz_to_latlon(xyz))
    wet = hydrology.sample_is_ocean(world, xyz, bed <= world.sea_level_m)
    zero = np.zeros_like(bed)
    for smooth in (True, False):
        surface = render_image._surface_ice(world, fields, xyz, bed, zero, zero, zero, wet, smooth_sea_ice=smooth)
        globe = globe_mesh.elevation_attributes(world, mesh, smooth_sea_ice=smooth, soft_sea_ice_edge=False)
        np.testing.assert_array_equal(globe["sea_ice_cover"] > 0, surface.sea.perennial[mesh.source_index])
        grid, ids, *_ = render_image._classify_biome_grid(world, smooth_sea_ice=smooth, soft_sea_ice_edge=False)
        wet_cells = grid[4] & (grid[9].glacier_depth_m == 0)
        expected = grid[9].sea.fraction[wet_cells] >= sea_ice.POLAR_SEA_ICE_FRACTION
        assert expected.any() and not expected.all()
        np.testing.assert_array_equal(ids.reshape(wet_cells.shape)[wet_cells] == biomes.POLAR_SEA_ICE, expected)
        for texture in (globe_mesh.biome_attributes, globe_mesh.combined_attributes):
            codes = texture(world, mesh, smooth_sea_ice=smooth, soft_sea_ice_edge=False)["biome_ocean_id"]
            np.testing.assert_array_equal(codes[:, :, 0][wet_cells] == biomes.POLAR_SEA_ICE + 1, expected)
    state = surface.sea  # nearest-cell map
    row, col = climate.grid_cell_indices(lat, lon, fields.is_ocean.shape)
    grid = sea_ice.climate_grid_balance(world, fields.lat_deg, fields.ocean_temperature_c,
                                        np.ones_like(fields.is_ocean), forcing=fields.forcing)
    np.testing.assert_array_equal(state.fraction[wet], grid.fraction[row, col][wet])
    state = sea_ice.sample_smooth(world, fields, lat, lon, wet)
    for mask, label in ((state.perennial, "perennial"), (state.seasonal, "seasonal"),
                        (wet & (state.fraction == 0), "ice-free")):
        i = np.flatnonzero(mask)[0]
        point = render_image.sample_surface_at(world, lat[i], lon[i])
        assert point["sea_ice_state"] == label
        assert point["sea_ice_fraction"] == pytest.approx(state.fraction[i])
        assert (point["biome_id"] == biomes.POLAR_SEA_ICE) == (state.fraction[i] >= .5)
    glaciated = render_image._surface_ice(world, fields, xyz, bed, 100 * state.perennial, zero, zero, wet)
    assert state.perennial.any() and not glaciated.sea.perennial.any()
    assert glaciated.glacier[state.perennial].all()


def test_soft_sea_ice_edge_blends_marginal_zone_and_toggles_cleanly():
    lat = np.array([67.5, 68.5, 69.5])
    heating = climate.compute_heating_index(lat, 23.5, 1.0)
    temperature = climate.compute_land_temperature(heating, np.zeros((len(lat), 1)))[:, 0]
    amplitude = biomes.seasonal_temp_amplitude(lat, np.zeros_like(lat), 23.5)
    sea = sea_ice.annual_balance(temperature, amplitude, np.ones(3, dtype=bool))
    ice = render_image._SurfaceIce(np.zeros(3), np.zeros(3, dtype=bool), sea)
    base = np.zeros((3, 3))
    ice_rgb = np.array(render_image.GLACIER_COLOR_RGB, dtype=float)

    soft = render_image._surface_ice_colors(base, ice, np.ones(3), 1.0, soft_sea_ice_edge=True)
    hard = render_image._surface_ice_colors(base, ice, np.ones(3), 1.0, soft_sea_ice_edge=False)

    np.testing.assert_array_equal(soft[0], [0, 0, 0])
    assert 0.0 < soft[1, 0] < ice_rgb[0]
    np.testing.assert_array_equal(soft[2], ice_rgb)
    np.testing.assert_array_equal(hard[1], [0, 0, 0])


@pytest.mark.parametrize("view", ["elevation", "combined", "biome"])
def test_sea_ice_smoothing_toggles_change_rendered_output(view, make_sea_ice_world):
    world = make_sea_ice_world()
    default_png = render_image.render_png(world, "behrmann", view, 320, 180)
    coarse_png = render_image.render_png(world, "behrmann", view, 320, 180, smooth_sea_ice=False)
    hard_png = render_image.render_png(world, "behrmann", view, 320, 180, soft_sea_ice_edge=False)

    assert default_png != coarse_png
    assert default_png != hard_png
    if view in ("combined", "biome"):
        # Softening the edge only blends RGB; the alpha-channel biome IDs stay identical.
        default_alpha = np.asarray(Image.open(io.BytesIO(default_png)).convert("RGBA"))[:, :, 3]
        hard_alpha = np.asarray(Image.open(io.BytesIO(hard_png)).convert("RGBA"))[:, :, 3]
        np.testing.assert_array_equal(default_alpha, hard_alpha)


def test_marine_glacier_surface_uses_the_unloaded_bed_for_grounding():
    world = _world(seed=11, num_plates=8)
    plate = world.plates[0]
    n = plate.node_count()
    elevation = np.full(n, -1000.0)
    depth = np.full(n, 1500.0)
    deflection = np.full(n, -200.0)
    depth[0] = 100.0
    plate.set_fields_on_plate(elevation=elevation, glacier_depth=depth, ice_load_deflection_m=deflection)
    points, bed, _ = plates.collect_all_points(world.plates)
    grounded = render_image._grounded_glacier_depth(world, points, bed)
    np.testing.assert_array_equal(grounded[:n], np.r_[0.0, depth[1:]])


def test_biome_view_smoothing_preserves_the_major_biomes_and_barely_moves_the_rest():
    # smooth_biome_field is a cleanup pass, not a reclassification: on the real biome render
    # grid it should change only a small slice of land and never erase a biome that has a
    # genuine regional presence.
    world = _world(seed=7, num_plates=12, continental_fraction=0.6)
    lat_deg, _lon, _xyz, elevation_m, is_ocean, air_temp, ocean_temp, precip, _lake, ice, _is_sea, _hillshade = render_image._biome_fields(
        world, *render_image.biome_grid_dimensions(world.climate_density)
    )
    display_temp = np.where(is_ocean, ocean_temp, air_temp)
    slope = biomes.grid_slope(elevation_m, lat_deg)
    lat_grid = np.broadcast_to(lat_deg[:, None], elevation_m.shape)
    # Same geometry inputs smooth_biome_field derives internally, so the diff isolates the
    # vote pass rather than the continentality/coast-distance inputs.
    raw = biomes.classify_biomes(
        display_temp, precip, elevation_m, slope, is_ocean, world.sea_level_m,
        lat_deg=lat_grid, axial_tilt_deg=world.axial_tilt_deg,
        continentality=biomes.grid_continentality(is_ocean),
        dist_to_land_rad=biomes.grid_dist_to_land_rad(is_ocean),
        has_sea_ice=ice.sea.fraction >= sea_ice.POLAR_SEA_ICE_FRACTION,
    )
    smoothed = biomes.smooth_biome_field(
        display_temp, precip, elevation_m, slope, is_ocean, world.sea_level_m,
        lat_deg=lat_deg, axial_tilt_deg=world.axial_tilt_deg, has_sea_ice=ice.sea.fraction >= sea_ice.POLAR_SEA_ICE_FRACTION,
    )

    land = ~is_ocean
    n_land = int(land.sum())
    assert int(np.count_nonzero(raw[land] != smoothed[land])) < 0.06 * n_land

    for biome_id in np.unique(raw[land]):
        raw_share = np.count_nonzero(raw[land] == biome_id) / n_land
        if raw_share >= 0.02:
            assert np.count_nonzero(smoothed[land] == biome_id) / n_land >= 0.01


def test_biome_grid_dimensions_matches_reference_at_density_one():
    assert render_image.biome_grid_dimensions(1.0) == (render_image.BIOME_GRID_HEIGHT, render_image.BIOME_GRID_WIDTH)


def test_biome_grid_dimensions_doubles_each_dimension_at_density_two():
    # Within 1 of an exact double, not necessarily exact -- BIOME_GRID_HEIGHT/WIDTH are
    # themselves already round()-derived from an irrational spacing ratio, so a second
    # independent round() at half the spacing doesn't always commute perfectly with "times 2"
    # (confirmed directly: BIOME_GRID_WIDTH=400 but biome_grid_dimensions(2.0)'s width is 801,
    # not 800). Unlike climate.grid_dimensions, whose GRID_HEIGHT/WIDTH reference values are
    # already nice round numbers, so that doubling happens to land exactly.
    height, width = render_image.biome_grid_dimensions(2.0)
    assert abs(height - render_image.BIOME_GRID_HEIGHT * 2) <= 1
    assert abs(width - render_image.BIOME_GRID_WIDTH * 2) <= 1


def test_render_png_is_decodable_at_requested_size_with_doubled_climate_density(default_world):
    # Same sweep as test_render_png_is_decodable_at_requested_size, but at
    # World.climate_density=2.0 -- confirms every view (climate-grid-derived and
    # biome-grid-derived alike) still renders correctly at the finer resolution, not just the
    # default one.
    world = default_world
    world.climate_density = 2.0
    for view in render_image.VIEWS:
        png = render_image.render_png(world, "behrmann", view, 320, 180)
        image = Image.open(io.BytesIO(png))
        assert image.format == "PNG"
        assert image.size == (320, 180)


def test_render_png_empty_world_returns_background_only():
    world = World(seed=1)  # plates defaults to [] -- shouldn't happen via the API, but shouldn't crash
    png = render_image.render_png(world, "behrmann", "elevation", 100, 60)
    image = Image.open(io.BytesIO(png)).convert("RGB")
    pixels = np.asarray(image)
    assert np.all(pixels == np.array(render_image.BACKGROUND_RGB))


def test_render_png_base64_round_trips(default_world):
    world = default_world
    encoded = render_image.render_png_base64(world, "behrmann", "elevation", 100, 60)
    decoded = base64.b64decode(encoded)
    image = Image.open(io.BytesIO(decoded))
    assert image.size == (100, 60)


# Every segment fully water, on its routed course: isolates the water-line mechanics (halo,
# spill paths, per-segment color) from the canyon ramp and the drawn-course bending (#933).
_ALL_WATER = render_image.RiverStyle(
    water_min_percentile=0.0, water_ramp_gamma=0.0, canyon_shade=0.0, meander_amplitude=0.0, smooth_passes=0
)


def _river_chain_world(n: int = 12) -> World:
    """One straight river of `n` nodes along the equator, discharge rising downstream, every
    node past the draw floors; the last node is the mouth."""
    lon = np.radians(np.arange(n) * 2.0)
    points = np.column_stack([np.cos(lon), np.sin(lon), np.zeros(n)])
    flow_target = np.r_[np.arange(1, n), -1]
    world = World(seed=0, plates=[])
    world.hydrology_cache = hydrology.HydrologyFields(
        points=points,
        elevation=np.linspace(100.0, 0.0, n),
        is_ocean=np.zeros(n, dtype=bool),
        neighbor_idx=np.zeros((n, 1), dtype=np.int64),
        flow_accum=np.zeros(n),
        discharge_m3_s=render_image.RIVER_VISIBLE_MIN_FLOW_M3_S * (2.0 + np.arange(n)),
        water_deposited=np.zeros(n),
        filled_elevation=np.zeros(n),
        spill_target=np.full(n, -1, dtype=np.int64),
        is_river=np.r_[np.ones(n - 1, dtype=bool), False],
        flow_target=flow_target,
        lake_depth=np.zeros(n),
        glacier_depth=np.zeros(n),
        plates_in_order=[],
        channel_width=np.full(n, 5000.0),
    )
    return world


def test_river_water_fraction_is_zero_in_the_headwaters_and_rises_to_one_at_the_largest_flow():
    # Issue #933: below RIVER_WATER_MIN_PERCENTILE a segment is canyon only, then water fades
    # in gradually downstream instead of switching on at one node.
    world = _river_chain_world(21)
    river_idx = np.arange(20)
    frac = render_image._river_water_fraction(world.hydrology_cache, river_idx)
    below = np.arange(20) / 19.0 < render_image.RIVER_WATER_MIN_PERCENTILE
    assert below.sum() > 0
    assert np.all(frac[below] == 0.0)
    assert frac[-1] == pytest.approx(1.0)
    assert np.all(np.diff(frac) >= 0.0)
    assert np.diff(frac).max() < 0.2  # no jump between neighbouring segments


def test_draw_rivers_canyon_changes_only_the_value_of_the_land_under_it():
    # Issue #933: a canyon is the land's own color, darker. With every segment forced to
    # canyon, drawn pixels keep the land's R:G:B ratios (hue and saturation) and none gains blue.
    world = _river_chain_world()
    land = np.array([120, 150, 80])
    style = render_image.RiverStyle(water_min_percentile=1.01)
    image = Image.new("RGB", (300, 200), tuple(int(c) for c in land))
    image = render_image._draw_rivers(image, world, "behrmann", 300.0, 20.0, 100.0, 1.0, np.eye(3), style=style)
    pixels = np.asarray(image).astype(float)
    changed = np.any(pixels != land, axis=-1)
    assert changed.sum() > 0
    factor = pixels[changed] / land
    assert np.all(factor <= 1.0)
    assert factor.min() >= 1.0 - render_image.RIVER_CANYON_SHADE - 0.02
    # One factor for all three channels, within 8-bit rounding.
    assert np.ptp(factor, axis=1).max() < 0.02


def test_draw_rivers_default_style_never_reaches_full_river_color():
    # Issue #933: full-strength RIVER_COLOR_RGB glowed against dark land. Even the largest
    # river now blends at most RIVER_COLOR_BLEND_MAX_FRACTION of the way there.
    world = _river_chain_world()
    land = np.array([40, 70, 30])
    image = Image.new("RGB", (300, 200), tuple(int(c) for c in land))
    image = render_image._draw_rivers(image, world, "behrmann", 300.0, 20.0, 100.0, 1.0, np.eye(3))
    pixels = np.asarray(image).astype(float)
    river_color = np.array(render_image.RIVER_COLOR_RGB)
    toward_river = ((pixels - land) @ (river_color - land)) / ((river_color - land) @ (river_color - land))
    assert toward_river.max() > 0.2
    assert toward_river.max() <= render_image.RIVER_COLOR_BLEND_MAX_FRACTION + 0.02


def test_river_course_points_bend_a_straight_run_but_keep_its_head_and_mouth():
    # Issue #933/#935: routing on a smooth slope runs dead straight. The drawn course is
    # displaced sideways by at most RIVER_MEANDER_AMPLITUDE node spacings; head, mouth and the
    # routing itself are untouched, and the same place always bends the same way.
    world = _river_chain_world()
    hydro = world.hydrology_cache
    river_idx = np.arange(len(hydro.points) - 1)
    spacing = np.radians(2.0)
    course = render_image._river_course_points(hydro, river_idx, render_image.RIVER_STYLE, spacing)
    moved = np.linalg.norm(course - hydro.points, axis=1)
    assert np.allclose(np.linalg.norm(course, axis=1), 1.0)
    assert moved[0] == 0.0 and moved[-1] == 0.0 and moved[-2] == 0.0
    assert np.abs(course[1:-2, 2]).max() > 0.0  # off the equator the routed run sits on
    assert moved.max() <= render_image.RIVER_MEANDER_AMPLITUDE * spacing * 1.01
    again = render_image._river_course_points(hydro, river_idx, render_image.RIVER_STYLE, spacing)
    assert np.array_equal(course, again)
    assert np.array_equal(render_image._river_course_points(hydro, river_idx, _ALL_WATER, spacing), hydro.points)


def test_draw_rivers_only_draws_segments_above_the_width_floor(default_world):
    # The main map views (unlike the River Inspector, which deliberately shows every
    # is_river-classified network regardless of size) additionally require channel_width to
    # clear the absolute RIVER_VISIBLE_MIN_WIDTH_M creek floor -- confirmed here by drawing the
    # exact same is_river/flow_target topology twice, once with channel_width below the floor
    # (no river pixels should appear at all) and once well above it (some must). Calls
    # _draw_rivers directly (rather than the full render_png) against a blank background so
    # any pixel that isn't BACKGROUND_RGB can only be the river line itself (now antialiased --
    # see RIVER_BLUR_RADIUS_PX -- so drawn pixels blend toward RIVER_COLOR_RGB rather than
    # matching it exactly).
    world = default_world
    world.node_density = 1.0
    world.climate_density = 1.0
    points = np.array([[1.0, 0.0, 0.0], [0.99, 0.05, 0.0], [0.0, 1.0, 0.0], [0.0, 0.95, 0.05]])
    points = points / np.linalg.norm(points, axis=1, keepdims=True)
    n = len(points)
    base_fields = dict(
        points=points,
        elevation=np.array([10.0, 5.0, 10.0, 5.0]),
        is_ocean=np.zeros(n, dtype=bool),
        neighbor_idx=np.zeros((n, 1), dtype=np.int64),
        flow_accum=np.zeros(n),
        # Above the discharge floor, so only the width floor decides what's drawn.
        discharge_m3_s=np.full(n, render_image.RIVER_VISIBLE_MIN_FLOW_M3_S * 2.0),
        water_deposited=np.zeros(n),
        filled_elevation=np.zeros(n),
        spill_target=np.full(n, -1, dtype=np.int64),
        is_river=np.array([True, False, True, False]),
        flow_target=np.array([1, -1, 3, -1]),
        lake_depth=np.zeros(n),
        glacier_depth=np.zeros(n),
        plates_in_order=[],
    )

    def river_pixel_count(channel_width):
        world.hydrology_cache = hydrology.HydrologyFields(channel_width=channel_width, **base_fields)
        image = Image.new("RGB", (300, 200), render_image.BACKGROUND_RGB)
        image = render_image._draw_rivers(image, world, "behrmann", 50.0, 150.0, 100.0, 1.0, np.eye(3))
        pixels = np.asarray(image)
        return int(np.any(pixels != np.array(render_image.BACKGROUND_RGB), axis=-1).sum())

    below_floor = river_pixel_count(np.full(n, render_image.RIVER_VISIBLE_MIN_WIDTH_M * 0.5))
    above_floor = river_pixel_count(np.full(n, render_image.RIVER_VISIBLE_MIN_WIDTH_M * 5.0))

    assert below_floor == 0
    assert above_floor > 0


def test_draw_rivers_wide_segment_has_a_dimmer_halo_than_its_own_core(monkeypatch, default_world):
    # A multi-pixel-wide river should show a real cross-sectional gradient -- a core close to
    # full RIVER_COLOR_RGB with a dimmer halo around it (RIVER_CORE_WIDTH_FRACTION/
    # RIVER_HALO_FILL_FRACTION) -- not one flat, uniformly-blended slab across its whole width.
    # _rivers_to_draw is monkeypatched to a single segment at a known, full color_alpha/
    # width_frac so this is a clean test of the halo/core drawing mechanism itself, not
    # entangled with the percentile-rank color scheme (which needs a large candidate pool to
    # behave sensibly and isn't what's under test here).
    world = default_world
    points = np.array([[1.0, 0.0, 0.0], [0.99, 0.05, 0.0]])
    points = points / np.linalg.norm(points, axis=1, keepdims=True)
    n = len(points)
    world.hydrology_cache = hydrology.HydrologyFields(
        points=points,
        elevation=np.array([10.0, 5.0]),
        is_ocean=np.zeros(n, dtype=bool),
        neighbor_idx=np.zeros((n, 1), dtype=np.int64),
        flow_accum=np.zeros(n),
        water_deposited=np.zeros(n),
        filled_elevation=np.zeros(n),
        spill_target=np.full(n, -1, dtype=np.int64),
        is_river=np.array([True, False]),
        flow_target=np.array([1, -1]),
        lake_depth=np.zeros(n),
        glacier_depth=np.zeros(n),
        plates_in_order=[],
        channel_width=np.array([5000.0, 0.0]),
    )
    monkeypatch.setattr(
        render_image,
        "_rivers_to_draw",
        lambda w, hide_short_networks=False, style=None: (np.array([0]), np.array([1.0]), np.array([1.0])),
    )

    image = Image.new("RGB", (300, 200), render_image.BACKGROUND_RGB)
    image = render_image._draw_rivers(image, world, "behrmann", 50.0, 150.0, 100.0, 10.0, np.eye(3), style=_ALL_WATER)
    pixels = np.asarray(image).astype(np.int64)
    background = np.array(render_image.BACKGROUND_RGB)
    river_color = np.array(render_image.RIVER_COLOR_RGB)

    is_river_px = np.any(pixels != background, axis=-1)
    assert is_river_px.sum() > 0
    near_full_color = is_river_px & np.all(np.abs(pixels - river_color) < 15, axis=-1)
    # A real halo ring: plenty of drawn pixels are neither background nor near-full color --
    # far more than the handful of pixels a purely edge-blur effect alone would leave, which is
    # what an all-one-fill single-pass line (see the width-floor test above) would show instead.
    halo_ring_px = int(is_river_px.sum()) - int(near_full_color.sum())
    assert halo_ring_px > int(near_full_color.sum()) * 0.2


def test_draw_rivers_stops_a_spill_hop_at_the_lake_it_crosses(monkeypatch):
    # Issue #520: sink 2 spills across lake nodes 3-4 to node 6 beyond rim 5. Its line must stop
    # at the lake, not run on across it. Nodes 0-2 are drawn, node 0 dimmer, so the line from
    # the sink also shows that each segment takes its own node's color (`owner`).
    world = World(seed=0, plates=[])
    world.hydrology_cache = spill_hop_fields(lake_m=15.0)
    monkeypatch.setattr(
        render_image,
        "_rivers_to_draw",
        lambda w, hide_short_networks=False, style=None: (np.array([0, 1, 2]), np.array([0.3, 1.0, 1.0]), np.zeros(3)),
    )
    scale, offset_x, offset_y = 2500.0, 20.0, 50.0
    image = Image.new("RGB", (240, 100), render_image.BACKGROUND_RGB)
    image = render_image._draw_rivers(image, world, "behrmann", scale, offset_x, offset_y, 1.0, np.eye(3), style=_ALL_WATER)
    pixels = np.asarray(image).astype(np.int64)
    background = np.array(render_image.BACKGROUND_RGB)
    node_px = render_image._to_pixels(scale, offset_x, offset_y, render_image._project_points("behrmann", world.hydrology_cache.points))

    def color_at(a: int, b: int) -> np.ndarray:
        x, y = np.round((node_px[a] + node_px[b]) / 2).astype(int)
        return pixels[y, x]

    assert np.any(color_at(1, 2) != background)
    assert np.any(color_at(2, 3) != background)
    assert np.all(color_at(4, 5) == background)
    assert np.all(color_at(5, 6) == background)
    assert np.abs(color_at(0, 1) - background).sum() < np.abs(color_at(2, 3) - background).sum()


def test_rivers_to_draw_does_not_carry_a_river_across_a_lake_into_a_hidden_outflow():
    # Issue #520: sink 2's spill crosses the lake into node 6's own network. That outflow is
    # below the discharge floor and its channel below the width floor, so it isn't drawn; the
    # inflow's downstream fill-in (#503) must stop at its own mouth rather than draw node 6.
    world = World(seed=0, plates=[])
    fields = spill_hop_fields(lake_m=15.0)
    fields.discharge_m3_s[[0, 1, 2]] = render_image.RIVER_VISIBLE_MIN_FLOW_M3_S * 2
    fields.discharge_m3_s[6] = render_image.RIVER_VISIBLE_MIN_FLOW_M3_S / 2
    fields.channel_width[6] = render_image.RIVER_VISIBLE_MIN_WIDTH_M / 2
    world.hydrology_cache = fields

    src_idx, _, _ = render_image._rivers_to_draw(world)
    assert sorted(src_idx.tolist()) == [0, 1, 2]


def _linear_rivers_world(mouth_widths, world_factory):
    """A synthetic world whose hydrology_cache holds one independent 3-node linear river per
    entry in `mouth_widths` (head -> mid -> mouth -> ocean sink). Node i of river r is index
    3*r + i; channel_width along each river is 20% / 50% / 100% of that river's own mouth
    width, so it tapers from head to mouth. discharge_m3_s is 100x channel_width (a real world's
    two are correlated too, just channel_width also saturates at a hard cap over time in a way
    discharge doesn't -- irrelevant for these small, freshly-built fixtures) so tests can
    exercise _rivers_to_draw's discharge-percentile width gate without a separate parameter,
    and every river with a mouth of at least 500 m clears RIVER_VISIBLE_MIN_FLOW_M3_S. Ocean
    sink nodes come last."""
    world = world_factory()
    world.node_density = 1.0
    world.climate_density = 1.0
    r = len(mouth_widths)
    n = 3 * r + 1
    ocean = n - 1

    points = np.zeros((n, 3))
    points[:, 0] = 1.0
    points[:, 1] = np.linspace(-0.4, 0.4, n)  # spread them out so segments are real hops
    points = points / np.linalg.norm(points, axis=1, keepdims=True)

    flow_target = np.full(n, -1, dtype=np.int64)
    channel_width = np.zeros(n)
    is_river = np.zeros(n, dtype=bool)
    is_ocean = np.zeros(n, dtype=bool)
    is_ocean[ocean] = True
    for ri_, mw in enumerate(mouth_widths):
        head, mid, mouth = 3 * ri_, 3 * ri_ + 1, 3 * ri_ + 2
        flow_target[head], flow_target[mid], flow_target[mouth] = mid, mouth, ocean
        channel_width[head], channel_width[mid], channel_width[mouth] = 0.2 * mw, 0.5 * mw, mw
        is_river[head] = is_river[mid] = is_river[mouth] = True

    world.hydrology_cache = hydrology.HydrologyFields(
        points=points,
        elevation=np.linspace(50.0, 0.0, n),
        is_ocean=is_ocean,
        neighbor_idx=np.zeros((n, 1), dtype=np.int64),
        water_deposited=np.zeros(n),
        filled_elevation=np.zeros(n),
        spill_target=np.full(n, -1, dtype=np.int64),
        is_river=is_river,
        flow_target=flow_target,
        flow_accum=channel_width.copy(),
        lake_depth=np.zeros(n),
        glacier_depth=np.zeros(n),
        plates_in_order=[],
        channel_width=channel_width,
        # Scaled with channel_width so every fixture river clears the map views' discharge
        # floor (RIVER_VISIBLE_MIN_FLOW_M3_S) and the flow percentile follows channel_width.
        discharge_m3_s=channel_width * 100.0,
    )
    return world


def test_rivers_to_draw_treats_a_stale_pre_channel_width_cache_as_absent(make_default_world):
    # A hydrology_cache loaded from a save written before channel_width existed (or any other
    # hand-built fixture that doesn't set it) must be treated the same as "no cache at all" --
    # not crash, and not draw anything -- the same stale-cache guard convention
    # hydrology.sample_is_sea already uses for its own is_sea field.
    world = _linear_rivers_world([5000], world_factory=make_default_world)

    # Simulate a pre-#190 cache: channel_width defaults to a shape-0 array, mismatched against
    # the real (nonzero) node count.
    stale = world.hydrology_cache
    stale.channel_width = np.zeros(0)
    src_idx, color_alpha, width_frac = render_image._rivers_to_draw(world)
    assert len(src_idx) == 0
    assert len(color_alpha) == 0
    assert len(width_frac) == 0

    # No hydrology_cache at all (before the world's first step) is the same case.
    world.hydrology_cache = None
    src_idx2, color_alpha2, width_frac2 = render_image._rivers_to_draw(world)
    assert len(src_idx2) == 0
    assert len(color_alpha2) == 0
    assert len(width_frac2) == 0


@pytest.mark.parametrize(
    ("num_nodes", "num_tributaries", "expected"),
    [
        (29, 4, False),
        (30, 0, True),
        (1, 5, True),
    ],
)
def test_legacy_river_network_is_long_enough_with_30_nodes_or_5_tributaries(num_nodes, num_tributaries, expected):
    river = _river_info(num_nodes=num_nodes, num_tributaries=num_tributaries)
    assert render_image._river_network_is_long_enough(river) is expected
    assert render_image._river_network_is_drawn(river, hide_short_networks=True) is expected
    # Views that don't hide short networks (the Plates views) draw it either way.
    assert render_image._river_network_is_drawn(river, hide_short_networks=False)


def _river_info(num_nodes=30, num_tributaries=0, flow_rate=render_image.RIVER_VISIBLE_MIN_FLOW_M3_S * 2.0):
    """A hand-built RiverInfo without length_m (the legacy node-count length rule)."""
    return hydrology.RiverInfo(
        member_idx=np.arange(num_nodes),
        mouth_idx=0,
        mouth_type="ocean",
        flow_rate=flow_rate,
        speed=1.0,
        num_tributaries=num_tributaries,
    )


@pytest.mark.parametrize("hide_short_networks", [False, True])
@pytest.mark.parametrize(("flow_rate", "expected"), [(9_999.0, False), (10_000.0, False), (10_001.0, True)])
def test_river_network_is_drawn_only_above_the_discharge_floor(flow_rate, expected, hide_short_networks):
    # Only rivers with more than 10,000 m^3/s at the mouth are drawn, in every map view (#508).
    river = _river_info(flow_rate=flow_rate)
    assert render_image._river_network_is_drawn(river, hide_short_networks=hide_short_networks) is expected


def test_rivers_to_draw_draws_every_wide_enough_network_regardless_of_count(make_default_world):
    # Unlike the old top-N-networks-by-flow scheme, there's no cap on how many distinct
    # drainage networks get drawn -- every one whose channel clears the width floor shows up,
    # including a 9th, 10th, ... river that an old fixed network-count cap would have dropped.
    mouth_widths = [4800, 4700, 4600, 4500, 4400, 4300, 4200, 4100, 4000]
    world = _linear_rivers_world(mouth_widths, world_factory=make_default_world)
    src_idx, _, _ = render_image._rivers_to_draw(world)
    drawn_rivers = {int(i) // 3 for i in src_idx}
    assert drawn_rivers == set(range(len(mouth_widths)))

    # A genuinely narrow/creek-scale river (well under RIVER_VISIBLE_MIN_WIDTH_M) among the
    # same set is still excluded -- the width floor still does real work, it's just no longer a
    # fixed count of networks.
    world_with_creek = _linear_rivers_world(mouth_widths + [30], world_factory=make_default_world)
    src_idx2, _, _ = render_image._rivers_to_draw(world_with_creek)
    assert len(mouth_widths) not in {int(i) // 3 for i in src_idx2}


@pytest.mark.parametrize("hide_short_networks", [False, True])
def test_rivers_to_draw_omits_networks_at_or_below_the_discharge_floor(monkeypatch, hide_short_networks, make_default_world):
    # Every map view draws only networks whose mouth discharge is above 10,000 m^3/s, whether
    # or not it also hides short networks (#508). The floor reads the mouth, so a drawn
    # river's headwaters below the floor are still drawn.
    world = _linear_rivers_world([5000, 5000, 5000], world_factory=make_default_world)
    hydro = world.hydrology_cache
    hydro.discharge_m3_s[:3] = [2_000.0, 6_000.0, 10_001.0]
    hydro.discharge_m3_s[3:6] = [2_000.0, 6_000.0, render_image.RIVER_VISIBLE_MIN_FLOW_M3_S]
    hydro.discharge_m3_s[6:9] = [2_000.0, 6_000.0, 9_999.0]
    src_idx, _, _ = render_image._rivers_to_draw(world, hide_short_networks=hide_short_networks)
    assert sorted(src_idx.tolist()) == [0, 1, 2]


def test_rivers_to_draw_carries_a_drawn_river_to_its_mouth_past_a_narrow_coastal_channel(make_default_world):
    # The mouth node's channel is still a 30 m creek (a new coastal cell), below the width floor.
    # The river upstream is drawn, so its last segment to the sea is drawn too, at the width
    # upstream -- not cut one node short of the coast (#503).
    world = _linear_rivers_world([5000], world_factory=make_default_world)
    world.hydrology_cache.channel_width[2] = 30.0
    src_idx, color_alpha, _ = render_image._rivers_to_draw(world)
    assert sorted(src_idx.tolist()) == [0, 1, 2]
    alpha = dict(zip(src_idx.tolist(), color_alpha.tolist()))
    assert alpha[2] >= alpha[1]  # not paler than the reach above it

    # A reach drawn in its own right keeps its own width: the river narrowing to 1,000 m at
    # its mouth is drawn narrowing, not at the 2,500 m width upstream.
    world.hydrology_cache.channel_width[2] = 1000.0
    src_idx, color_alpha, _ = render_image._rivers_to_draw(world)
    alpha = dict(zip(src_idx.tolist(), color_alpha.tolist()))
    assert alpha[2] < alpha[1]

    # A creek that never clears the floor anywhere is still left out.
    world.hydrology_cache.channel_width[:3] = 30.0
    assert len(render_image._rivers_to_draw(world)[0]) == 0


def test_rivers_to_draw_color_is_a_percentile_rank_not_an_absolute_fraction(make_default_world):
    # Color blend fraction is a percentile rank of channel_width among this call's own visible
    # drawn segments, not a fixed fraction of the physical MAX_CHANNEL_WIDTH_M cap (which most
    # real rivers eventually saturate to, reading as uniformly bright) or of each segment's own
    # network's widest point (which, since is_river already only selects each network's own
    # highest-flow tail, also reads as mostly-saturated) -- confirmed here across three
    # independent rivers of very different absolute scale.
    world = _linear_rivers_world([5000, 2500, 500], world_factory=make_default_world)
    src_idx, color_alpha, _ = render_image._rivers_to_draw(world)
    river_of = np.array([int(i) // 3 for i in src_idx])

    # This call's single widest segment overall (river 0's mouth, channel_width == 5000, the
    # unique global max among all 9 drawn nodes) reaches exactly the blend ceiling (#933: no
    # longer full color); its single narrowest (river 2's head, channel_width == 100, the
    # unique global min) sits exactly at the floor.
    assert color_alpha[river_of == 0].max() == pytest.approx(render_image.RIVER_COLOR_BLEND_MAX_FRACTION)
    assert color_alpha[river_of == 2].min() == pytest.approx(render_image.RIVER_COLOR_BLEND_MIN_FRACTION)

    # Monotonic within each individual tapering river (head -> mid -> mouth) regardless of how
    # the three rivers' absolute scales compare to each other -- the "gets bluer toward a
    # confluence/mouth" behavior.
    for r in (0, 1, 2):
        segs = color_alpha[river_of == r]
        assert segs[0] < segs[1] < segs[2]

    # A much bigger river's segments generally rank higher than a much smaller river's -- the
    # scheme isn't simply "every river looks equally blue regardless of its own scale."
    assert color_alpha[river_of == 0].mean() > color_alpha[river_of == 2].mean()


def test_rivers_to_draw_width_only_widens_for_a_steep_top_flow_percentile(make_default_world):
    # Line width is gated on a *discharge* percentile rank (RIVER_WIDE_MIN_PERCENTILE), not
    # channel_width -- and deliberately a much steeper bar than color's own rank, so only the
    # single biggest river's own mouth (this fixture's global top-flow node) ever draws wider
    # than 1px, not every node along it.
    world = _linear_rivers_world([5000, 500], world_factory=make_default_world)
    src_idx, _, width_frac = render_image._rivers_to_draw(world)
    river_of = np.array([int(i) // 3 for i in src_idx])

    # The big river's own mouth (this fixture's single highest-flow node) gets real extra
    # width...
    assert width_frac[river_of == 0].max() > 0.0
    # ...but nothing else does -- not even that same big river's own mid-course, and not the
    # small river anywhere along its length, despite both ranking reasonably on the (much more
    # generous) percentile color scale.
    assert width_frac[river_of == 0][:-1].max() == 0.0
    assert width_frac[river_of == 1].max() == 0.0


def test_drawn_river_segments_match_rivers_to_draw_and_empty_without_hydrology():
    empty_world = World(seed=0, plates=[])
    from_xyz, to_xyz, water_alpha, canyon_alpha, width_frac = render_image.drawn_river_segments(empty_world)
    assert from_xyz.shape == (0, 3) and to_xyz.shape == (0, 3)
    assert len(water_alpha) == len(canyon_alpha) == len(width_frac) == 0

    world = _river_chain_world(21)
    from_xyz, to_xyz, water_alpha, canyon_alpha, width_frac = render_image.drawn_river_segments(
        world, hide_short_networks=False,
    )
    expected_idx, expected_color, expected_width = render_image._rivers_to_draw(world, hide_short_networks=False)
    expected_water = render_image._river_water_fraction(world.hydrology_cache, expected_idx)
    from_idx, _target_idx, owner, _ = hydrology.flow_segments(world.hydrology_cache, expected_idx)
    assert len(from_xyz) == len(to_xyz) == len(from_idx)
    assert np.allclose(water_alpha, expected_color[owner] * expected_water[owner])
    assert np.allclose(canyon_alpha, 1.0 - expected_water[owner])
    assert np.allclose(width_frac, expected_width[owner])


def test_render_png_scales_visual_constants_with_resolution():
    """Doubling the requested width (the "sharper, same displayed size" retina use case)
    should double pixel_scale, so a fixed-size feature like the pole marker should occupy
    roughly proportionally more pixels at 2x than at 1x -- i.e. the map doesn't get
    thinner-looking lines/markers just because more pixels were requested."""
    world = _world(num_plates=6, continental_fraction=1.0)
    small = render_image.render_png(world, "behrmann", "plates", 550, 306)
    large = render_image.render_png(world, "behrmann", "plates", 1100, 611)

    def non_background_fraction(png_bytes, size):
        image = Image.open(io.BytesIO(png_bytes)).convert("RGB").resize(size, Image.NEAREST)
        pixels = np.asarray(image)
        return np.mean(np.any(pixels != np.array(render_image.BACKGROUND_RGB), axis=-1))

    # Downscale both to the same size before comparing -- if line/marker widths scaled
    # correctly, the two should cover a similar fraction of non-background pixels.
    frac_small = non_background_fraction(small, (275, 153))
    frac_large = non_background_fraction(large, (275, 153))
    assert frac_small > 0
    assert frac_large > 0
    assert abs(frac_small - frac_large) < 0.05


def test_plate_tectonics_pole_is_the_true_euler_pole():
    """Euler poles can be anywhere on the map, not necessarily near the plate they belong
    to (this is physically normal for real plate tectonics too) -- pole_xyz should be
    exactly +omega/|omega|, with no adjustment toward the plate's own territory."""
    world = _world(seed=9, num_plates=12, continental_fraction=0.7)
    for plate in world.plates:
        speed = np.linalg.norm(plate.omega)
        if speed < 1e-15:
            continue
        info = render_image._plate_tectonics("eckert4", plate, np.eye(3))
        assert np.allclose(info["rotation_arc"]["pole_xyz"], plate.omega / speed)


def test_pole_marker_uses_plate_color_not_a_fixed_color():
    """Since a plate's true Euler pole can project anywhere on the map, color -- not
    position -- is what ties a pole marker back to its plate (see render_png); confirms the
    marker no longer uses a fixed color regardless of which plate it belongs to."""
    world = _world(seed=3, num_plates=6, continental_fraction=1.0)
    png = render_image.render_png(world, "eckert4", "plates", 600, 400)
    image = Image.open(io.BytesIO(png)).convert("RGB")
    pixels = np.asarray(image).reshape(-1, 3)
    old_fixed_pole_color = np.array([255, 45, 85])
    assert not np.any(np.all(pixels == old_fixed_pole_color, axis=-1))


def test_climate_views_render_as_distinct_images():
    world = _world(seed=4, num_plates=10, continental_fraction=0.5)
    pngs = {view: render_image.render_png(world, "behrmann", view, 320, 180) for view in render_image.CLIMATE_VIEWS}
    views = list(pngs)
    for i in range(len(views)):
        for j in range(i + 1, len(views)):
            assert pngs[views[i]] != pngs[views[j]], f"{views[i]} and {views[j]} rendered identically"


def test_ocean_currents_view_marks_swells_at_synthetic_convergence(monkeypatch):
    # The oceanCurrents view draws swells at climate.ClimateFields' own swell_rows/swell_cols
    # (climate.compute_ocean_swells' picked convergence cells) resampled to xyz. Monkeypatch
    # that pick to a known grid cell and confirm render_png actually draws a white marker
    # there -- the same "does the drawing step work" contract as before.

    monkeypatch.setattr(climate, "compute_ocean_swells", lambda *a, **k: (np.array([20]), np.array([40])))

    png = render_image.render_png(_world(), "behrmann", "oceanCurrents", 320, 180)
    image = Image.open(io.BytesIO(png)).convert("RGB")
    pixels = np.asarray(image).reshape(-1, 3)
    swell_marker_white = np.array([255, 255, 255])
    assert np.any(np.all(pixels == swell_marker_white, axis=-1))


def _latlon_grid_points(n=12, spacing_deg=0.4):
    ii, jj = np.meshgrid(np.arange(n), np.arange(n), indexing="ij")
    pts = geometry.latlon_to_xyz(np.radians(ii.reshape(-1) * spacing_deg), np.radians(jj.reshape(-1) * spacing_deg))
    return pts, ii.reshape(-1), jj.reshape(-1)


def test_coastal_dither_fraction_flags_isolated_specks_but_not_a_coherent_coast():
    pts, ii, jj = _latlon_grid_points()

    # A mostly-ocean shelf with a scattering of lone, well-separated land nodes -- exactly the
    # single-pixel islands the investigation cared about. Each speck's whole neighbourhood is
    # the opposite class, so it pegs at 1.0 and clears the flag threshold.
    speck_elev = np.full(pts.shape[0], -20.0)
    speck_mask = (ii % 4 == 1) & (jj % 4 == 1)
    speck_elev[speck_mask] = 20.0
    speck_frac, speck_near = render_image.coastal_dither_fraction(pts, speck_elev, 0.0)
    assert speck_near.all()  # every |elev| = 20 < SPECKLE_NEAR_BAND_M
    assert np.all(speck_frac[speck_mask] >= 0.99)
    assert int((speck_frac >= render_image.SPECKLE_FLAG_FRACTION).sum()) == int(speck_mask.sum())

    # A gentle monotonic ramp across sea level is a coherent shoreline: only nodes straddling
    # the waterline see any disagreement at all, and none of it reaches the flag threshold.
    ramp_frac, ramp_near = render_image.coastal_dither_fraction(pts, (ii - 5.5) * 8.0, 0.0)
    assert not (ramp_frac >= render_image.SPECKLE_FLAG_FRACTION).any()
    assert speck_frac[speck_mask].max() > ramp_frac[ramp_near].max() + 0.3


def test_coastal_dither_fraction_is_zero_outside_the_near_band():
    pts, ii, jj = _latlon_grid_points()
    elev = np.where((ii + jj) % 2 == 0, 5000.0, -5000.0)  # a checkerboard, but nowhere near sea level
    frac, near = render_image.coastal_dither_fraction(pts, elev, 0.0)
    assert not near.any()
    assert np.all(frac == 0.0)


def test_speckle_view_differs_from_the_elevation_view(default_world):
    world = default_world
    assert render_image.render_png(world, "behrmann", "speckle", 320, 180) != render_image.render_png(
        world, "behrmann", "elevation", 320, 180
    )


def test_speckle_view_draws_flagged_nodes_in_the_flag_color(monkeypatch, default_world):
    # Feed the renderer a synthetic per-node fraction so a known slice of nodes clears
    # SPECKLE_FLAG_FRACTION -- those must show up as the oversized magenta flag marker.
    world = default_world
    all_points, _elev, _owner = render_image.plates.collect_all_points(world.plates)
    n = len(all_points)
    monkeypatch.setattr(
        render_image, "coastal_dither_fraction", lambda *a, **k: (np.linspace(0.0, 1.0, n), np.ones(n, dtype=bool))
    )
    png = render_image.render_png(world, "behrmann", "speckle", 500, 275)
    pixels = np.asarray(Image.open(io.BytesIO(png)).convert("RGB")).reshape(-1, 3)
    assert np.any(np.all(pixels == np.array(render_image.SPECKLE_FLAG_RGB), axis=-1))


def test_combined_view_draws_sea_color_for_a_sea_tier_lake_not_plain_lake_color(monkeypatch, default_world):
    # Force every node to read as "a lake" (plates.collect_all_lake_depth) and sea tier
    # (hydrology.sample_is_sea) -- easy to find on the rendered image, and isolates the
    # color-selection logic itself from needing a real, correctly-classified sea-scale basin.
    world = default_world
    all_points, _elev, _owner = render_image.plates.collect_all_points(world.plates)
    lake_depth = np.full(len(all_points), 50.0)
    monkeypatch.setattr(render_image.plates, "collect_all_lake_depth", lambda plates: lake_depth)
    monkeypatch.setattr(render_image.hydrology, "sample_is_sea", lambda world, xyz, fallback, **_: np.ones(fallback.shape, dtype=bool))

    png = render_image.render_png(world, "behrmann", "combined", 320, 180)
    pixels = np.asarray(Image.open(io.BytesIO(png)).convert("RGB")).reshape(-1, 3)
    assert np.any(np.all(pixels == np.array(render_image.SEA_COLOR_RGB), axis=-1))
    assert not np.any(np.all(pixels == np.array(render_image.LAKE_COLOR_RGB), axis=-1))


def test_combined_view_draws_plain_lake_color_when_not_sea_tier(monkeypatch, default_world):
    world = default_world
    all_points, _elev, _owner = render_image.plates.collect_all_points(world.plates)
    lake_depth = np.full(len(all_points), 50.0)
    monkeypatch.setattr(render_image.plates, "collect_all_lake_depth", lambda plates: lake_depth)
    monkeypatch.setattr(render_image.hydrology, "sample_is_sea", lambda world, xyz, fallback, **_: np.zeros(fallback.shape, dtype=bool))

    png = render_image.render_png(world, "behrmann", "combined", 320, 180)
    pixels = np.asarray(Image.open(io.BytesIO(png)).convert("RGB")).reshape(-1, 3)
    assert np.any(np.all(pixels == np.array(render_image.LAKE_COLOR_RGB), axis=-1))
    assert not np.any(np.all(pixels == np.array(render_image.SEA_COLOR_RGB), axis=-1))


def test_rotate_maps_a_known_point_to_its_expected_position():
    """The core operation the whole view-rotation feature rests on: a 180-degree rotation
    about the z-axis should send lat=0/lon=0 to lat=0/lon=180 (its antipode on the equator)."""
    rotation = geometry.rotation_matrix(np.array([0.0, 0.0, 1.0]), np.pi)
    origin = geometry.latlon_to_xyz(np.array([0.0]), np.array([0.0]))
    rotated = render_image._rotate(origin, rotation)
    lat, lon = geometry.xyz_to_latlon(rotated)
    assert np.isclose(lat[0], 0.0, atol=1e-9)
    assert np.isclose(abs(lon[0]), np.pi, atol=1e-9)


def test_render_grid_stays_gap_free_under_a_nontrivial_rotation():
    """The per-cell half-extent fix (see _render_grid_arrays) exists specifically so rotation
    doesn't reopen the gaps the render grid was built to avoid -- re-run the original
    no-gaps assertions at a rotation that mixes all three axes, not just identity/90/180."""
    world = _world(seed=8)
    rotation = geometry.rotation_matrix(np.array([0.4, -0.5, 0.7]), 1.3)
    xy, elevation, plate_id, lake_depth, glacier_depth, is_volcano, is_sea, half_w, half_h, _hillshade = render_image._render_grid_arrays(world, "eckert4", rotation)
    assert len(xy) > 1000
    assert np.all(half_w > 0)
    assert np.all(half_h > 0)
    assert len(set(half_w.round(6).tolist())) > 1  # genuinely per-cell now, not one value per row


def _assert_polar_coverage(pixels, projection):
    # Pixel centres on the full sphere, independent of any sampled grid bounds (#502).
    height, width = pixels.shape[:2]
    padding = render_image.PADDING_PX * width / render_image.REFERENCE_WIDTH_PX
    a, b = render_image._sphere_extent(projection)[1]
    scale = min((width / 2 - padding) / a, (height / 2 - padding) / b)
    x = np.abs(np.arange(width) + 0.5 - width / 2) / (scale * a)
    y = (height / 2 - np.arange(height)[:, None] - 0.5) / (scale * b)
    if projection == "globe":
        inside = x*x + y*y <= 1
    else:
        limit = 1 if projection == "behrmann" else (1 + np.sqrt(np.maximum(0, 1 - y*y))) / 2
        inside = (np.abs(y) <= 1) & (x <= limit)
    # In biome maps, blur can hide missing colour but alpha 255 still means no class.
    blank = pixels[:, :, 3] == 255 if pixels.shape[2] == 4 else np.all(pixels == render_image.BACKGROUND_RGB, axis=-1)
    assert blank[0, 0] and blank[-1, -1]
    if projection == "globe":
        assert blank[~inside].all()
    for region in (inside & (y > 0.95), inside & (y < -0.95), inside):
        assert region.any()
        assert np.count_nonzero(blank & region) == 0


@pytest.fixture(scope="module")
def polar_world(_default_world_template):
    # Share a single solved field across the render matrix (#502).
    world = copy.deepcopy(_default_world_template)
    climate.publish_climate(world, climate.require_climate(world))
    return world


def test_polar_repair_uses_the_rotated_source_and_preserves_painted_cells():
    grid = climate_wind.cached_wind_grid(32)
    colors = np.rint((grid.world_xyz + 1) * 127).astype(np.uint8)
    width, height = 550, 306
    rotation = geometry.rotation_matrix(np.array([0., 1., 0.]), np.pi / 2)
    centers, half_px, *_ = render_image._project_healpix_grid(grid, "behrmann", rotation, width, height, 10)
    original = np.zeros((height, width, 3), dtype=np.uint8)
    render_image._fill_rects(original, centers, half_px, half_px, colors)
    pixels = np.zeros_like(original)
    render_image._fill_sphere(pixels, centers, half_px, half_px, colors, "behrmann", rotation, grid)
    painted = np.any(original, axis=-1)
    np.testing.assert_array_equal(pixels[painted], original[painted])
    # The top of the map looks toward true -X, the bottom toward +X.
    rows, cols = np.nonzero(~painted & np.any(pixels, axis=-1))
    north = pixels[rows[rows < 45], cols[rows < 45]]
    south = pixels[rows[rows >= height - 45], cols[rows >= height - 45]]
    assert north.size and north[:, 0].max() < 15
    assert south.size and south[:, 0].min() > 240


@pytest.mark.parametrize("projection", ["behrmann", "eckert4", "globe"])
@pytest.mark.parametrize("view", render_image.CLIMATE_VIEWS)
@pytest.mark.parametrize("angle", [0.0, 0.67])
def test_climate_polar_coverage(polar_world, projection, view, angle):
    rotation = geometry.rotation_matrix(np.array([0., 1., 0.]), angle)
    png = render_image.render_png(polar_world, projection, view, 550, 306, rotation)
    _assert_polar_coverage(_png_array(png), projection)


@pytest.mark.parametrize("view", ["wind", "plates", "speckle"])
@pytest.mark.parametrize("angle", [0.0, 0.67])
def test_behrmann_polar_coverage_at_display_size(polar_world, view, angle):
    rotation = geometry.rotation_matrix(np.array([0., 1., 0.]), angle)
    png = render_image.render_png(polar_world, "behrmann", view, 2200, 1222, rotation)
    _assert_polar_coverage(_png_array(png), "behrmann")


@pytest.mark.parametrize("view", ["resources", "soilQuality", "crustType"])
def test_regular_map_polar_coverage_across_seam(polar_world, view):
    # Shift by half a column, so the outermost cell is split across the map edges.
    _, columns = render_image.biome_grid_dimensions(polar_world.climate_density)
    rotation = geometry.rotation_matrix(np.array([0., 0., 1.]), np.pi / columns)
    png = render_image.render_png(polar_world, "behrmann", view, 550, 306, rotation)
    _assert_polar_coverage(_png_array(png), "behrmann")


@pytest.mark.parametrize("view", ["biome", "combined", "elevation"])
@pytest.mark.parametrize("native", [False, True])
def test_public_map_polar_coverage_preserves_ids(polar_world, view, native):
    width, height = 2200, 1222
    if view == "elevation":
        rotation = geometry.rotation_matrix(np.array([0., 1., 0.]), 0.67)
    else:
        _, columns = render_image.biome_grid_dimensions(polar_world.climate_density)
        rotation = geometry.rotation_matrix(np.array([0., 0., 1.]), 0.98 * np.pi / columns)
    args = ("behrmann", view, width, height, rotation)
    if native:
        snap = render_image.map_renderer.prepare(polar_world, render_image.MapRenderRequest(*args))
        assert snap is not None
        png, _ = render_image.map_renderer.render(snap)
    else:
        png = render_image.render_python_png(polar_world, *args)
    _assert_polar_coverage(_png_array(png), "behrmann")


def test_biome_seam_wraps_colour_and_class_together(polar_world, monkeypatch):
    monkeypatch.setattr(render_image, "CELL_BLUR_RADIUS_PX", 0.0)
    monkeypatch.setattr(render_image, "_draw_rivers", lambda image, *args, **kwargs: image)
    grid = render_image._biome_grid(10, 20)
    ids = np.tile(np.arange(1, 21), 10)
    colors = np.column_stack((ids, ids + 20, ids + 40)).astype(np.uint8)
    rotation = geometry.rotation_matrix(np.array([0., 0., 1.]), 0.98 * np.pi / 20)
    png = render_image._encode_biome_cells(
        polar_world, "behrmann", 550, 306, rotation, grid, colors, ids,
    )
    row = _png_array(png)[153]
    # The final eastern cell wraps into the first interior pixel on the west.
    np.testing.assert_array_equal(row[10], [20, 40, 60, 235])
    np.testing.assert_array_equal(row[36], [1, 21, 41, 254])


def test_grid_shaped_colours_match_flat_colours_at_eckert_seam():
    grid = render_image._biome_grid(4, 8)
    rotation = geometry.rotation_matrix(np.array([0., 0., 1.]), 0.98 * np.pi / 8)
    centers, hw, hh, *_ = render_image._project_climate_grid(*grid, "eckert4", rotation, 550, 306, 10)
    colours = np.arange(4 * 8 * 3, dtype=np.uint8).reshape(4, 8, 3)
    flat = colours.reshape(-1, 3)
    rectangles = np.zeros((306, 550, 3), dtype=np.uint8)
    render_image._fill_rects(rectangles, centers, hw, hh, flat)
    # Just south of the equator, the eastern cell wraps into the western gap (#1420).
    assert not rectangles[153, 10].any()
    expected = np.zeros_like(rectangles)
    inside = render_image._fill_sphere(expected, centers, hw, hh, flat, "eckert4", rotation, (4, 8))
    assert inside[153, 10]
    np.testing.assert_array_equal(expected[153, 10], colours[2, 7])
    actual = np.zeros_like(rectangles)
    render_image._fill_sphere(actual, centers, hw, hh, colours, "eckert4", rotation, (4, 8))
    np.testing.assert_array_equal(actual, expected)


def test_globe_source_rows_stay_ordered_when_no_pixel_centre_is_inside():
    rows = render_image._globe_source_rows(np.array([0.9, -0.9]), scale=0.25, cy=1, height=2)
    np.testing.assert_array_equal(rows, [0, 1])


def test_polar_globe_samples_only_interior_source_rows(monkeypatch):
    def solid_map(_, projection, view, width, height, *_args):
        padding = render_image.PADDING_PX * width / render_image.REFERENCE_WIDTH_PX
        cy = height / 2
        half = (width - 2 * padding) / (2 * np.pi * 0.75)
        pixels = np.full((height, width, 3), render_image.BACKGROUND_RGB, dtype=np.uint8)
        pixels[np.abs(np.arange(height) + 0.5 - cy) <= half] = 255
        return render_image._encode_image(Image.fromarray(pixels))

    monkeypatch.setattr(render_image, "_render_map_png", solid_map)
    png = render_image.render_png(None, "globe", "wind", 508, 282)
    _assert_polar_coverage(_png_array(png), "globe")


def test_rotation_arc_direction_mirrors_when_omega_sign_flips():
    """Two plates at the same seed, rotating at the same rate but in opposite senses,
    should render different (mirror-image) arcs -- confirms the arc's sweep direction is
    actually sensitive to the sign of omega, not just its magnitude."""
    def make_plate(plate_id, omega_sign):
        seed_xyz = np.array([1.0, 0.0, 0.0])
        plate = quad_plate(
            plate_id, "continental", columns=range(-8, 8), rows=range(-8, 8),
            frame=geometry.plate_frame_from_seed(seed_xyz), elevation=100.0,
        )
        plate.set_omega(omega_sign * 0.03 * seed_xyz)  # pole exactly at the seed either way
        return plate

    world_pos = World(seed=1, plates=[make_plate(0, +1.0)])
    world_neg = World(seed=1, plates=[make_plate(0, -1.0)])
    png_pos = render_image.render_png(world_pos, "eckert4", "plates", 400, 400)
    png_neg = render_image.render_png(world_neg, "eckert4", "plates", 400, 400)
    assert png_pos != png_neg


# -- Issue #133 phase 1: node_cloud_resample_mode ---------------------------------------------


def test_node_cloud_resample_mode_default_is_kdtree_and_unaffected_by_the_new_flag_existing():
    """The default ("kdtree") path must render byte-identical output whether or not
    `node_cloud_resample_mode` is ever touched -- the flag is additive, opt-in only."""
    world_untouched = _world(seed=2, num_plates=8)
    world_explicit_default = _world(seed=2, num_plates=8)
    world_explicit_default.node_cloud_resample_mode = "kdtree"
    png_untouched = render_image.render_png(world_untouched, "eckert4", "elevation", 200, 100)
    png_explicit_default = render_image.render_png(world_explicit_default, "eckert4", "elevation", 200, 100)
    assert png_untouched == png_explicit_default


def test_node_cloud_and_tree_healpix_mode_returns_a_node_pixel_index():
    world = _world(seed=2, num_plates=8)
    world.node_cloud_resample_mode = "healpix"
    node_cloud = render_image._node_cloud_and_tree(world)
    assert node_cloud is not None
    all_points, all_elevation, all_owner, tree = node_cloud
    assert isinstance(tree, healpix_grid.NodePixelIndex)
    assert not np.any(tree.pixel_to_node == -1)
    # The 4th slot differs by mode, but the node cloud itself (points/elevation/owner) must
    # not -- both modes resample the exact same underlying data.
    world.node_cloud_resample_mode = "kdtree"
    world.node_kdtree_cache = None
    kd_points, kd_elevation, kd_owner, _kd_tree = render_image._node_cloud_and_tree(world)
    assert np.array_equal(all_points, kd_points)
    assert np.array_equal(all_elevation, kd_elevation)
    assert np.array_equal(all_owner, kd_owner)


def test_render_png_healpix_mode_renders_without_crashing_including_terrain_relief():
    """Exercises every `_node_cloud_and_tree` consumer end-to-end under "healpix" mode via a
    real `render_png` call, including the Elevation view's relief toggles -- the one path
    (`_classify_terrain_relief`'s radius search) that can't go through a `NodePixelIndex` at
    all and must request an exact neighborhood index."""
    world = _world(seed=3, num_plates=8)
    world.node_cloud_resample_mode = "healpix"
    for view in ("elevation", "combined", "biome", "crustType"):
        png = render_image.render_png(world, "eckert4", view, 200, 100)
        assert len(png) > 0
    png_relief = render_image.render_png(
        world, "eckert4", "elevation", 200, 100, show_mountains=True, show_plains_plateaus=True
    )
    assert len(png_relief) > 0
    assert world.node_kdtree_relief_cache is not None


@pytest.mark.usefixtures("climate_on")
def test_step_world_rebuilds_healpix_index_cache_but_keeps_the_grid_cache():
    world = _world(seed=4, num_plates=8)
    world.node_cloud_resample_mode = "healpix"
    render_image.render_png(world, "eckert4", "elevation", 200, 100)
    assert world.node_healpix_index_cache is not None
    index_before = world.node_healpix_index_cache
    grid_cache_before = world.node_healpix_grid_cache
    assert grid_cache_before is not None

    step_world(world, 1_000_000)
    # A node moved, so the stale index must not survive -- but since issue #133 phase 2,
    # climate._sample_elevation_and_crust shares this same cache and runs every step_world, so
    # by the time step_world returns the cache has already been rebuilt in-step (the exact same
    # "climate rebuilds it before the next render even asks" behavior node_position_tree_cache
    # already had under "kdtree" mode) -- not left None until the next render call the way it
    # was in phase 1, before climate had a healpix branch of its own.
    assert world.node_healpix_index_cache is not None
    assert world.node_healpix_index_cache is not index_before
    assert world.node_healpix_grid_cache is grid_cache_before  # node count unchanged -- reused

    render_image.render_png(world, "eckert4", "elevation", 200, 100)
    assert world.node_healpix_index_cache is not None


@pytest.fixture(scope="module")
def globe_world():
    return _world()


def _png_array(png: bytes) -> np.ndarray:
    return np.asarray(Image.open(io.BytesIO(png)))


def test_globe_projection_draws_a_disc_on_the_background(globe_world):
    image = _png_array(render_image.render_png(globe_world, "globe", "plates", 220, 122))
    assert tuple(int(c) for c in image[0, 0]) == render_image.BACKGROUND_RGB
    scale, offset_x, offset_y = render_image._globe_transform(220, 122)
    assert tuple(int(c) for c in image[int(offset_y), int(offset_x)]) != render_image.BACKGROUND_RGB
    assert tuple(int(c) for c in image[int(offset_y), int(offset_x + scale + 2)]) == render_image.BACKGROUND_RGB


def test_globe_pixels_show_the_point_the_frontend_unprojects_there(globe_world):
    """Each disc pixel must show the true point rotation.ts's inverseOrthographic puts under it
    (click probing, measuring and the drag graticule all assume this, #497). Checked against an
    independent forward Behrmann projection of that point into the source map, on the
    categorical "plates" view, off-centre and under a non-trivial rotation."""
    width, height = 220, 122
    rotation = geometry.rotation_matrix(np.array([0.3, -0.5, 0.8]), 0.9)
    globe = _png_array(render_image.render_png(globe_world, "globe", "plates", width, height, rotation))
    map_width, map_height = render_image._globe_source_size(width, height)
    token = render_image._STROKE_SCALE.set(width / (map_width * np.cos(np.radians(30.0))))
    try:
        flat = _png_array(render_image._render_map_png(globe_world, "behrmann", "plates", map_width, map_height, rotation))
    finally:
        render_image._STROKE_SCALE.reset(token)
    scale, offset_x, offset_y = render_image._globe_transform(width, height)
    map_scale, map_offset_x, map_offset_y = render_image._fit_view(
        render_image._sphere_extent("behrmann"), map_width, map_height,
        render_image.PADDING_PX * map_width / render_image.REFERENCE_WIDTH_PX,
    )
    rng = np.random.default_rng(0)
    matches = 0
    samples = 0
    while samples < 200:
        px, py = rng.integers(0, width), rng.integers(0, height)
        x = (px + 0.5 - offset_x) / scale
        y = (offset_y - (py + 0.5)) / scale
        if x * x + y * y > 0.9:
            continue
        lat, lon = np.arcsin(y), np.arctan2(x, np.sqrt(1 - x * x - y * y))
        bx, by = projections.behrmann(lat, lon)
        fx = int(np.floor(map_scale * bx + map_offset_x))
        fy = int(np.floor(map_offset_y - map_scale * by))
        samples += 1
        matches += np.array_equal(globe[py, px], flat[fy, fx])
    assert matches == samples


def test_globe_keeps_alpha_encoded_ids(monkeypatch):
    """Nearest-neighbour resampling must not invent alpha values: every id on the disc is one
    the flat map encodes (the Combined/Biome views carry biome ids there)."""
    ids = np.array([237, 240, 251, 255], dtype=np.uint8)
    rng = np.random.default_rng(1)

    def fake_map(world, projection, view, width, height, *args):
        pixels = rng.integers(0, 256, size=(height, width, 4), dtype=np.uint8)
        pixels[..., 3] = rng.choice(ids, size=(height, width))
        return render_image._encode_image(Image.fromarray(pixels, mode="RGBA"))

    monkeypatch.setattr(render_image, "_render_map_png", fake_map)
    globe = Image.open(io.BytesIO(render_image.render_png(None, "globe", "biome", 120, 80)))
    assert globe.mode == "RGBA"
    assert set(np.unique(np.asarray(globe)[..., 3])) <= set(ids)


def test_globe_strokes_are_scaled_back_to_the_requested_size():
    width = 2200
    map_width, _ = render_image._globe_source_size(width, 1222)
    token = render_image._STROKE_SCALE.set(width / map_width)
    try:
        assert np.isclose(render_image._stroke_scale(map_width), width / render_image.REFERENCE_WIDTH_PX)
    finally:
        render_image._STROKE_SCALE.reset(token)
    assert render_image._stroke_scale(width) == width / render_image.REFERENCE_WIDTH_PX


@pytest.mark.parametrize("projection", ["behrmann", "eckert4"])
def test_climate_grid_fits_the_whole_sphere_like_the_frontend(projection):
    """A coarse climate grid's cell centres stop short of the poles and the antimeridian; the
    fit must still be the full sphere's (rotation.ts's computeExtent), or every grid view is
    shifted against click probing -- by several pixels once the globe upsamples it (#497)."""
    lat_deg, lon_deg, world_xyz = render_image._biome_grid(18, 36)
    width, height = 1100, 611
    *_, scale, offset_x, offset_y = render_image._project_climate_grid(
        lat_deg, lon_deg, world_xyz, projection, np.eye(3), width, height, render_image.PADDING_PX,
    )
    expected = render_image._fit_view(render_image._sphere_extent(projection), width, height, render_image.PADDING_PX)
    assert np.allclose((scale, offset_x, offset_y), expected)


def test_globe_draws_rivers(globe_world, monkeypatch):
    """The globe's stroke scale reaches Pillow's river blur; a numpy scalar there made every
    globe Elevation render with rivers fail (#497)."""
    points = np.array([[1.0, 0.0, 0.0], [0.99, 0.05, 0.0]])
    points = points / np.linalg.norm(points, axis=1, keepdims=True)
    n = len(points)
    monkeypatch.setattr(globe_world, "hydrology_cache", hydrology.HydrologyFields(
        points=points,
        elevation=np.array([10.0, 5.0]),
        is_ocean=np.zeros(n, dtype=bool),
        neighbor_idx=np.zeros((n, 1), dtype=np.int64),
        flow_accum=np.zeros(n),
        water_deposited=np.zeros(n),
        filled_elevation=np.zeros(n),
        spill_target=np.full(n, -1, dtype=np.int64),
        is_river=np.array([True, False]),
        flow_target=np.array([1, -1]),
        lake_depth=np.zeros(n),
        glacier_depth=np.zeros(n),
        plates_in_order=[],
        channel_width=np.array([5000.0, 0.0]),
    ))
    monkeypatch.setattr(
        render_image,
        "_rivers_to_draw",
        lambda w, hide_short_networks=False, style=None: (np.array([0]), np.array([1.0]), np.array([1.0])),
    )
    image = Image.open(io.BytesIO(render_image.render_png(globe_world, "globe", "elevation", 220, 122)))
    assert image.size == (220, 122)


def test_flow_arrow_paths_split_where_they_cross_the_projection_seam():
    # An arrow crossing the view's antimeridian projects to two pieces at opposite map
    # edges; joining them would draw a stroke straight across the map.
    px = np.array([[990.0, 50.0], [995.0, 50.0], [1000.0, 50.0], [3.0, 50.0], [8.0, 50.0], [13.0, 50.0]])
    pieces = render_image._split_at_seams(px, 1000.0)
    assert [len(p) for p in pieces] == [3, 3]


def test_current_arrows_are_colored_by_actual_sst():
    def arrow(lat0, lat1, lon0, lon1):
        t = np.linspace(0, 1, 30)
        return flow_arrows.FlowArrow(geometry.latlon_to_xyz(np.radians(lat0 + (lat1 - lat0) * t), np.radians(lon0 + (lon1 - lon0) * t)), 1.0)

    # Synthetic SST grid: freezing at poles (-1.8 C), mild mid-latitudes, warm tropics (27 C).
    lat_deg = np.linspace(90.0, -90.0, 180)
    sst = np.repeat((27.0 - 28.8 * np.sin(np.radians(lat_deg)) ** 2)[:, None], 360, axis=1)

    arctic_poleward, equator, temperate = render_image._current_arrow_colors([
        arrow(68, 78, 0, 5),   # poleward in the Arctic: must still be cold blue, not red
        arrow(0, 2, 0, 20),    # tropical: warm red
        arrow(40, 42, 0, 20),  # mid-latitude: teal/intermediate
    ], sst)
    # Arctic poleward arrow is blue-dominated (B > R); tropical arrow is red-dominated (R > B).
    assert arctic_poleward[2] > arctic_poleward[0]
    assert equator[0] > equator[2]
    assert temperate[1] > temperate[0] or temperate[1] > temperate[2]


def test_flow_arrow_is_drawn_tapered_with_a_head_at_the_tip():
    # One eastward arrow along the equator, from lon -40 to +40, drawn on a blank
    # equirectangular-like Behrmann canvas: its colour must cover the path, the body must be
    # thinner at the tail than near the head, and the head must be wider than the body.
    width, height = 600, 300
    lon = np.radians(np.linspace(-40.0, 40.0, 120))
    arrow = flow_arrows.FlowArrow(geometry.latlon_to_xyz(np.zeros_like(lon), lon), 1.0)
    image = Image.new("RGB", (width, height), (0, 0, 0))
    scale, offset_x, offset_y = 150.0, width / 2, height / 2
    color = (255, 255, 255)
    out = render_image._draw_flow_arrows(image, [arrow], [color], "behrmann", scale, offset_x, offset_y, 1.0, np.eye(3))
    bright = np.asarray(out.convert("L")) > 128

    def column_thickness(lon_deg):
        x = render_image._to_pixels(scale, offset_x, offset_y, render_image._project_points("behrmann", geometry.latlon_to_xyz(np.zeros(1), np.radians([lon_deg]))))[0, 0]
        return int(np.count_nonzero(bright[:, int(round(x))]))

    tail, body, head = column_thickness(-38.0), column_thickness(20.0), column_thickness(37.0)
    assert 0 < tail < body < head
    assert column_thickness(-45.0) == 0 and column_thickness(45.0) == 0


def test_flow_arrows_leave_the_image_untouched_when_there_are_none():
    image = Image.new("RGB", (40, 20), (10, 20, 30))
    assert render_image._draw_flow_arrows(image, [], [], "behrmann", 10.0, 20.0, 10.0, 1.0, np.eye(3)) is image


def test_flow_arrow_keeps_its_head_when_the_seam_leaves_a_short_stub():
    # An arrow ending just past the seam leaves a stub at the far map edge, too short for a
    # head; the head goes at the end of the long piece instead so the arrow keeps its direction.
    long_piece = np.stack([np.linspace(0.0, 200.0, 50), np.full(50, 100.0)], axis=-1)
    stub = np.array([[997.0, 100.0], [1000.0, 100.0]])
    polygons = render_image._arrow_polygons([long_piece, stub], 4.0, 0.0, 7.0)
    head = polygons[-1]
    assert len(head) == 3
    np.testing.assert_allclose(head[0], long_piece[-1])
    assert all(np.max(poly[:, 0]) <= 200.0 + 1e-9 for poly in polygons)


def test_globe_hides_flow_arrows_on_the_far_side(monkeypatch):
    # The globe draws a climate view in Behrmann and samples only the facing hemisphere
    # (_render_globe), so super arrows need no clipping of their own. A rotated view with one
    # arrow crossing the limb and one wholly behind it: only the near part of the first may
    # show, at the disc's edge. Drawn without it, the hidden parts would land well inside.
    rotation = geometry.rotation_matrix(np.array([0.0, 0.0, 1.0]), np.radians(-40.0))
    t = np.linspace(0.0, 1.0, 60)
    crossing = flow_arrows.FlowArrow(geometry.latlon_to_xyz(np.zeros_like(t), np.radians(110.0 + 80.0 * t)), 1.0)
    hidden = flow_arrows.FlowArrow(geometry.latlon_to_xyz(np.full_like(t, np.radians(30.0)), np.radians(160.0 + 60.0 * t)), 1.0)

    def arrows_only(world, projection, view, width, height, view_rotation, **_kwargs):
        padding = render_image.PADDING_PX * width / render_image.REFERENCE_WIDTH_PX
        scale, offset_x, offset_y = render_image._fit_view(render_image._sphere_extent(projection), width, height, padding)
        image = Image.new("RGB", (width, height), (0, 0, 0))
        out = render_image._draw_flow_arrows(
            image, [crossing, hidden], [(255, 255, 255)] * 2, projection, scale, offset_x, offset_y, render_image._stroke_scale(width), view_rotation,
        )
        return render_image._encode_image(out)

    monkeypatch.setattr(render_image, "_render_climate_view", arrows_only)
    size = 300
    png = render_image.render_png(None, projections.GLOBE, "wind", size, size, rotation)
    bright = np.asarray(Image.open(io.BytesIO(png)).convert("L")) > 128
    scale, offset_x, _ = render_image._globe_transform(size, size)
    ys, xs = np.nonzero(bright)
    assert len(xs) > 0
    assert np.all((xs + 0.5 - offset_x) / scale > 0.85)


def test_flow_arrow_head_is_capped_by_the_length_left_after_a_stub_is_dropped():
    # A 30 px piece and a 15 px stub: sized from the 45 px total the head would be 15.75 px and
    # drop the stub, leaving it more than half of the 30 px drawn. It must be re-capped to 35%.
    long_piece = np.stack([np.linspace(0.0, 30.0, 20), np.full(20, 50.0)], axis=-1)
    stub = np.array([[985.0, 50.0], [1000.0, 50.0]])
    polygons = render_image._arrow_polygons([long_piece, stub], 40.0, 0.0, 7.0)
    tip, base_a, base_b = polygons[-1]
    head_px = float(np.hypot(*(tip - (base_a + base_b) / 2)))
    assert head_px <= render_image.FLOW_ARROW_HEAD_MAX_FRACTION * 30.0 + 1e-9


@pytest.mark.parametrize("view", ["temperature", "wind"])
def test_fresh_climate_views_render_without_cfd(view):
    world = generate_world(
        seed=3, num_plates=4, node_density=0.5, climate_density=0.5,
        cratons_first=False,
    )
    assert world.atmosphere_cfd_state is None
    png = render_image.render_png(world, "eckert4", view, 400, 222)
    with Image.open(io.BytesIO(png)) as image:
        pixels = np.asarray(image.convert("RGB"))
    assert np.any(np.any(pixels != render_image.BACKGROUND_RGB, axis=-1))
    if view == "wind":
        assert np.any(np.all(pixels == render_image.WIND_ARROW_COLOR, axis=-1))


def test_render_image_does_not_import_legacy_cfd_modules():
    # Keep legacy CFD state and solver out of this broad rendering suite (#1342).
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "bin" / "list_affected_tests.py"
    spec = importlib.util.spec_from_file_location("list_affected_tests", path)
    assert spec is not None and spec.loader is not None
    selector = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(selector)
    known = {
        selector.module_name(p)
        for p in selector.APP_DIR.rglob("*.py")
        if p.name != "__init__.py"
    }
    deps = selector.imported_app_modules(Path(__file__), known)
    assert deps is not None
    assert not deps & {"hydroclimate.atmosphere_cfd", "hydroclimate.atmosphere_cfd_solver"}


def test_thickness_view_cap_highlight_scales_with_gravity(monkeypatch):
    thickness = 0.75 * lithosphere.MAX_CRUSTAL_THICKNESS_M
    plate = quad_plate(0, "continental", columns=range(2), crustal_thickness_m=thickness)
    world = World(
        seed=0, plates=[plate], surface_gravity_m_s2=2.0 * planet.EARTH_GRAVITY_M_S2,
        climate_density=0.5,
    )
    captured = {}

    def capture(w, projection, width, height, view_rotation, cell_colors, extra_draw=None):
        captured["colors"] = cell_colors(np.zeros((2, 3)))
        return b""

    monkeypatch.setattr(render_image, "_render_resampled_view", capture)
    monkeypatch.setattr(render_image, "_nearest_node_indices", lambda w, xyz: np.array([0, 1]))
    render_image._render_thickness_view(world, "eckert4", "hc", 40, 22, np.eye(3))
    # At 2 g the crust cap halves, so a thickness below Earth's cap is capped and highlighted.
    assert np.all(captured["colors"] == np.array([255, 35, 210], dtype=np.uint8))


def test_small_high_density_climate_grid_paints_an_isolated_cell():
    width, height = 400, 222
    padding = render_image.PADDING_PX * width / render_image.REFERENCE_WIDTH_PX
    grid = healpix_grid.build(128)
    centers, half_px, *_ = render_image._project_healpix_grid(
        grid, "eckert4", np.eye(3), width, height, padding,
    )
    # Isolate the center closest to integer pixel coordinates so a neighboring
    # cell cannot hide an empty footprint after rounding.
    nearest = np.argmin(np.max(np.abs(centers - np.rint(centers)), axis=1))
    pixels = np.zeros((height, width, 3), dtype=np.uint8)
    render_image._fill_rects(pixels, centers[[nearest]], half_px, half_px, np.full((1, 3), 255))
    assert pixels.any()


def test_rendering_legacy_cached_climate_skips_wind_solver_geometry(monkeypatch):
    world = generate_world(
        seed=3, num_plates=4, node_density=0.5, climate_density=0.5,
        cratons_first=False,
    )
    world.climate_cache = climate.compute_climate_cached(world)
    world.climate_density = 4.0

    def unexpected(*_args, **_kwargs):
        pytest.fail("rendering cached climate should use the HEALPix grid alone")

    monkeypatch.setattr(climate_wind, "build_wind_geometry", unexpected)
    png = render_image.render_png(world, "eckert4", "wind", 400, 222)
    with Image.open(io.BytesIO(png)) as image:
        assert image.size == (400, 222)


def test_volcano_marker_paints_plates_view_without_changing_elevation_render(default_world):
    """Issue #1316: `volcano_marker` appears in `_render_grid_arrays` and the `plates`
    view while leaving the `elevation` raster byte-identical."""
    plate = default_world.plates[0]
    elev_before = render_image.render_png(default_world, "eckert4", "elevation", 320, 180)
    marker = np.ones(plate.node_count(), dtype=bool)
    plate.set_fields_on_plate(volcano_marker=marker, is_volcano=np.zeros(plate.node_count(), dtype=bool))
    elev_after = render_image.render_png(default_world, "eckert4", "elevation", 320, 180)
    assert elev_after == elev_before

    grid = render_image._render_grid_arrays(default_world, "eckert4", np.eye(3))
    assert grid is not None
    assert np.any(grid[5])  # is_volcano display mask includes marker-only nodes
    plates_png = render_image.render_png(default_world, "eckert4", "plates", 320, 180)
    with Image.open(io.BytesIO(plates_png)) as image:
        arr = np.asarray(image)
    volcano_rgb = np.array(render_image.VOLCANO_COLOR_RGB, dtype=np.uint8)
    assert np.any(np.all(arr == volcano_rgb, axis=-1))


def test_node_cloud_resource_map_accepts_indices_only_sampler(monkeypatch):
    from app import node_sampling

    class FixtureSampler:
        def indices(self, xyz):
            assert xyz.shape == (6, 3)
            return np.array([3, 0, 2, 2, 1, 3])

    plate = quad_plate(1, soil_depth=np.array([10., 20., 30., 40.]), elevation=np.array([-1., 1., -1., 1.]))
    world = World(seed=1, plates=[plate])
    monkeypatch.setattr(node_sampling, "render_sampler", lambda *_: FixtureSampler())
    fields = render_image._resource_fields(world, 2, 3)
    np.testing.assert_array_equal(fields[3], [[False, True, True], [True, False, False]])
    np.testing.assert_array_equal(fields[4], [[40., 10., 30.], [30., 20., 40.]])
    assert world.node_kdtree_cache is world.node_position_tree_cache is None


def test_node_cloud_tracks_mode_and_size_without_manual_clear():
    plate = quad_plate(1, rows=range(3), n=240)
    world = World(seed=1, plates=[plate])
    points = plate.all_points_and_elevation()[0]
    exact = render_image._node_cloud_and_tree(world)
    assert render_image._node_cloud_and_tree(world) is exact
    world.node_cloud_resample_mode = "healpix"
    np.testing.assert_array_equal(render_image._nearest_node_indices(world, points), np.zeros(12))
    pixels = render_image._node_cloud_and_tree(world)
    assert pixels is not exact and pixels[3] is world.node_healpix_index_cache
    world.node_cloud_resample_mode = "kdtree"
    np.testing.assert_array_equal(render_image._nearest_node_indices(world, points), np.arange(12))
    assert render_image._node_cloud_and_tree(world)[3] is exact[3]
    world.plates = [quad_plate(2)]
    assert render_image._node_cloud_and_tree(world)[3].n == 4
    world.plates = []
    assert render_image._node_cloud_and_tree(world) is None


@pytest.mark.parametrize("mode", ["kdtree", "healpix"])
def test_node_cloud_uses_one_exact_tree_for_climate_render_and_hillshade(mode, monkeypatch):
    from app import globe_mesh, node_sampling

    plate = quad_plate(1, rows=range(3), n=240, elevation=np.tile([10., 100., 120., 800.], 3))
    world = World(seed=1, plates=[plate], node_cloud_resample_mode=mode)
    points = plate.all_points_and_elevation()[0]
    builds = []
    init = node_sampling.SpatialIndex.__init__

    def record(tree, xyz):
        builds.append(tree)
        init(tree, xyz)

    monkeypatch.setattr(node_sampling.SpatialIndex, "__init__", record)
    climate._sample_elevation_and_crust(world, points.reshape(3, 4, 3))
    render_image._nearest_node_indices(world, points)
    assert len(builds) == (1 if mode == "kdtree" else 0)
    shade = render_image._hillshade_for_world(world)
    assert np.ptp(shade) > 0
    globe_mesh._terrain_flags(world)
    assert len(builds) == 1
    assert world.node_position_tree_cache[1] is builds[0]
    node_sampling.invalidate_geometry(world)
    assert world.node_hillshade_cache is None
    assert world.node_kdtree_cache is world.node_position_tree_cache is world.node_healpix_index_cache is None
    assert world.node_kdtree_relief_cache is None
    plate.rotate(np.array([[0., -1., 0.], [1., 0., 0.], [0., 0., 1.]]))
    render_image._hillshade_for_world(world)
    assert len(builds) == 2
    assert not np.array_equal(builds[0].data, builds[1].data)


def test_hillshade_first_resize_and_empty_without_a_render_tuple():
    world = World(seed=1, plates=[quad_plate(1)])
    assert render_image._hillshade_for_world(world).shape == (4,)
    assert world.node_kdtree_cache is None
    world.plates = [quad_plate(2, rows=range(3), n=240)]
    assert render_image._hillshade_for_world(world).shape == (12,)
    world.plates = []
    assert render_image._hillshade_for_world(world) is None


@pytest.mark.parametrize("change", ["mode", "radius", "gravity"])
def test_hillshade_recomputes_surface_but_reuses_tree(change):
    from types import SimpleNamespace
    from app import planet_transition

    fields = {"elevation": np.tile([-10., 100., 120., 800.], 3)}
    if change in ("mode", "gravity"):
        fields = {"elevation": -200., "glacier_depth": np.arange(1., 13.) * 10.}
    plate = quad_plate(1, rows=range(3), n=240, **fields)
    world = World(seed=1, plates=[plate], node_cloud_resample_mode="healpix")
    if change in ("mode", "gravity"):
        points = plate.all_points_and_elevation()[0]
        world.hydrology_cache = SimpleNamespace(points=points, is_ocean=np.arange(12) % 2 == 0)
    before = render_image._hillshade_for_world(world)
    assert render_image._hillshade_for_world(world) is before
    tree = world.node_position_tree_cache[1]
    if change == "mode":
        world.node_cloud_resample_mode = "kdtree"
    elif change == "gravity":
        planet_transition.apply_geometry_transition(world, surface_gravity_m_s2=8.)
    else:
        world.planet_radius_km = 3200.
    after = render_image._hillshade_for_world(world)
    world.node_hillshade_cache = None
    fresh = render_image._hillshade_for_world(world)
    assert not np.array_equal(before, fresh)
    np.testing.assert_array_equal(after, fresh)
    assert world.node_position_tree_cache[1] is tree


@pytest.mark.parametrize("mode", ["kdtree", "healpix"])
def test_hillshade_observing_empty_drops_old_geometry_before_count_returns(mode):
    fields = dict(rows=range(3), n=240, elevation=np.tile([100., 120., 800., 125.], 3))
    world = World(seed=1, plates=[quad_plate(1, **fields)], node_cloud_resample_mode=mode)
    render_image._hillshade_for_world(world)
    original = world.node_position_tree_cache[1]
    world.plates = []
    assert render_image._hillshade_for_world(world) is None
    world.plates = [quad_plate(2, frame=np.diag([-1., -1., 1.]), **fields)]
    actual = render_image._hillshade_for_world(world)
    assert world.node_position_tree_cache[1] is not original
    fresh = World(seed=1, plates=world.plates, node_cloud_resample_mode=mode)
    np.testing.assert_array_equal(actual, render_image._hillshade_for_world(fresh))


def test_paused_climate_cannot_be_classified_as_biomes():
    world = _world()
    # A paused world still holds the fields it had.
    climate.publish_climate(world, climate.compute_climate(world, *climate.grid_dimensions(world.climate_density)))
    world.simulate_climate_biomes = False
    # What a paused world holds no longer describes it, so no reader shows it (#1295).
    with pytest.raises(climate.ClimateUnavailable) as refused:
        render_image._classify_biome_grid(world)
    assert refused.value.availability == "off"
