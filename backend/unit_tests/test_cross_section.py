import base64
import io
import math
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image, ImageDraw

from app import cross_section, planet
from app.elevation_lines import CRUST_TYPE_CONTINENTAL, CRUST_TYPE_OCEANIC
from app.world import World
from .quad_fixtures import node_points, row_plate


@pytest.fixture
def section_world():
    theta = np.linspace(-0.3, 0.3, 61)
    elevation = np.linspace(-8000.0, 3000.0, len(theta))
    plate = row_plate(
        1,
        "continental",
        theta,
        elevation=elevation,
        crustal_thickness_m=np.linspace(20_000.0, 50_000.0, len(theta)),
        mantle_lithosphere_thickness_m=np.linspace(80_000.0, 160_000.0, len(theta)),
        crust_type_code=np.where(np.arange(len(theta)) < len(theta) // 2, CRUST_TYPE_OCEANIC, CRUST_TYPE_CONTINENTAL),
        glacier_depth=np.where(elevation > 0.0, 150.0, 0.0),
        is_volcano=np.arange(len(theta)) % 12 == 0,
        volcano_active_years_remaining=np.where(np.arange(len(theta)) % 24 == 0, 1_000_000.0, 0.0),
        moho_thermal_lag_c=np.zeros(len(theta)),
    )
    return SimpleNamespace(
        plates=[plate],
        node_density=4.0,
        sea_level_m=0.0,
        solar_multiplier=1.0,
        elapsed_years=0.0,
        steps_taken=0,
        mantle_centers=[],
        pending_magma_parcels=[SimpleNamespace(origin_xyz=node_points(plate)[30], volume_m3=1e12)],
        node_position_tree_cache=None,
    )


def test_great_circle_samples_follow_rotated_plane_and_fixed_arc_length():
    points, tangent, distance_km = cross_section._great_circle_samples(90.0, 30, 60.0)

    assert np.allclose(np.linalg.norm(points, axis=1), 1.0)
    assert np.allclose(np.sum(points * tangent, axis=1), 0.0, atol=1e-12)
    assert distance_km[0] == pytest.approx(-cross_section.ARC_LENGTH_KM / 2.0)
    assert distance_km[-1] == pytest.approx(cross_section.ARC_LENGTH_KM / 2.0)
    assert points[len(points) // 2] == pytest.approx([0.0, 1.0, 0.0])


def test_section_sampling_keeps_categorical_crust_values_discrete(section_world):
    plate = section_world.plates[0]
    points = node_points(plate)[[0, -1]]
    sampled, continental, _ = cross_section._sample_fields(section_world, points)

    assert np.array_equal(sampled["crust_type_code"], plate.collect("crust_type_code")[[0, -1]])
    assert continental.tolist() == [False, True]
    assert np.array_equal(sampled["nearest_node"], [0, 60])


def test_section_sampling_blends_continuous_fields_along_the_arc(section_world):
    """#702: copying the nearest node drew each interface as a node-wide staircase."""
    plate = section_world.plates[0]
    nodes = node_points(plate)
    t = np.linspace(0.0, 1.0, 101)[:, None]
    points = nodes[29] * (1.0 - t) + nodes[31] * t
    points /= np.linalg.norm(points, axis=1, keepdims=True)
    sampled, _, _ = cross_section._sample_fields(section_world, points)

    node_step = float(np.diff(plate.collect("elevation"))[0])
    steps = np.diff(sampled["elevation"])
    assert np.all(steps > 0.0)
    assert steps.max() < 0.1 * node_step


def test_sampling_handles_worlds_with_fewer_nodes_than_the_kernel(monkeypatch):
    nodes = np.array([[1.0, -0.005, 0.0], [1.0, 0.005, 0.0]])
    nodes /= np.linalg.norm(nodes, axis=1, keepdims=True)
    fields = {name: np.zeros(2) for name in cross_section.CONTINUOUS_FIELDS}
    fields["elevation"] = np.array([0.0, 10.0])
    monkeypatch.setattr(cross_section, "_world_surface", lambda _world: (nodes, fields, np.zeros(2, dtype=bool)))
    world = SimpleNamespace(node_density=4.0, node_position_tree_cache=None)

    sampled, _, _ = cross_section._sample_fields(world, np.array([[1.0, 0.0, 0.0]]))

    assert sampled["elevation"][0] == pytest.approx(5.0)


def test_biome_colors_interpolate_display_colors_between_cells(monkeypatch):
    """#702: blend colours, not ids -- the mean of two ids is an unrelated biome."""
    ids = np.zeros((2, 4), dtype=int)
    ids[:, 2:] = 1
    monkeypatch.setattr(
        cross_section.climate, "require_climate", lambda _world: SimpleNamespace(biome_ids=ids)
    )
    # Longitude 0 is the shared edge of columns 1 and 2, midway between their centres.
    colors = cross_section._biome_colors(None, np.array([[1.0, 0.0, 0.0]]), np.zeros(1))
    palette = cross_section.biomes.BIOME_COLORS.astype(float)
    assert colors[0] == pytest.approx((palette[0] + palette[1]) / 2.0)


@pytest.mark.usefixtures("climate_on")
def test_biome_colors_show_d6_polar_sea_ice():
    pole = np.array([[0.0, 0.0, 1.0]])
    colors = cross_section._biome_colors(World(seed=0), pole, np.array([-4000.0]))
    np.testing.assert_array_equal(colors[0], cross_section.biomes.BIOME_COLORS[cross_section.biomes.POLAR_SEA_ICE])


def test_vent_samples_give_each_volcano_node_one_middle_sample():
    """#702: the fine arc gives a node many samples, and neighbouring vents stay separate."""
    node_ids = np.array([5, 5, 5, 8, 8, 9, 9, 9, 9, 2])
    volcano = np.array([False] * 3 + [True] * 2 + [True] * 4 + [False])
    assert cross_section._vent_samples(volcano, node_ids).tolist() == [3, 6]


def test_render_returns_png_and_section_revision(section_world, monkeypatch):
    monkeypatch.setattr(
        cross_section.climate,
        "require_climate",
        lambda _world: SimpleNamespace(biome_ids=np.zeros((90, 180), dtype=int)),
    )

    image_base64, metadata = cross_section.render_png_base64(section_world, 0.0, 0, 320, 180)

    image = Image.open(io.BytesIO(base64.b64decode(image_base64)))
    assert image.format == "PNG"
    assert image.size == (320, 180)
    assert len(image.getcolors(maxcolors=320 * 180)) > 10
    assert metadata["image_base64"] == image_base64
    assert metadata["world_revision"].startswith(f"{id(section_world):x}:")
    assert metadata["arc_length_km"] == cross_section.ARC_LENGTH_KM
    assert metadata["section_depth_km"] == cross_section.SECTION_DEPTH_KM

    base_rev = metadata["world_revision"]
    section_world.eccentricity = 0.1
    _, ecc_meta = cross_section.render_png_base64(section_world, 0.0, 0, 320, 180)
    assert ecc_meta["world_revision"] != base_rev
    section_world.perihelion_longitude_deg = 90.0
    _, peri_meta = cross_section.render_png_base64(section_world, 0.0, 0, 320, 180)
    assert peri_meta["world_revision"] != ecc_meta["world_revision"]


def test_moon_edit_refreshes_section_revision_at_fixed_time(section_world, monkeypatch):
    fields = SimpleNamespace(biome_ids=np.zeros((90, 180), dtype=int))
    monkeypatch.setattr(cross_section.climate, "require_climate", lambda _: fields)
    section_world.obliquity_wobble_deg = 5
    section_world.moon_wobble_coupling = 1
    section_world.elapsed_years = 10250
    tilt = planet.effective_axial_tilt_deg(section_world)
    _, before = cross_section.render_png_base64(section_world, 0.0, 0, 320, 180)
    section_world.moon_distance_km = 192200
    _, after = cross_section.render_png_base64(section_world, 0.0, 0, 320, 180)
    assert planet.effective_axial_tilt_deg(section_world) != tilt
    assert before["world_revision"] != after["world_revision"]


def test_tidal_mixing_alone_refreshes_the_section_revision_but_weaker_tides_do_not(section_world, monkeypatch):
    fields = SimpleNamespace(biome_ids=np.zeros((90, 180), dtype=int))
    monkeypatch.setattr(cross_section.climate, "require_climate", lambda _: fields)

    def revision():
        return cross_section.render_png_base64(section_world, 0.0, 0, 320, 180)[1]["world_revision"]

    earth = revision()
    section_world.moon_distance_km = 768800
    assert revision() == earth  # no wobble, and no extra mixing below Earth forcing
    section_world.moon_distance_km = 192200
    assert revision() != earth


def test_render_keeps_sampled_crust_and_lithosphere_above_schematic_asthenosphere(monkeypatch):
    sample_xyz = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [-1.0, 0.0, 0.0]])
    tangent = np.tile([0.0, 1.0, 0.0], (len(sample_xyz), 1))
    distances = np.array([-1500.0, 0.0, 1500.0])
    fields = {
        "elevation": np.zeros(3),
        "crustal_thickness_m": np.full(3, 35_000.0),
        "mantle_lithosphere_thickness_m": np.full(3, 120_000.0),
        "crust_type_code": np.full(3, CRUST_TYPE_OCEANIC),
        "glacier_depth": np.zeros(3),
        "is_volcano": np.zeros(3, dtype=bool),
        "volcano_active_years_remaining": np.zeros(3),
        "moho_thermal_lag_c": np.zeros(3),
    }
    monkeypatch.setattr(cross_section, "_great_circle_samples", lambda *_args, **_kwargs: (sample_xyz, tangent, distances))
    monkeypatch.setattr(cross_section, "_sample_fields", lambda *_: (fields, np.zeros(3, dtype=bool), sample_xyz))
    monkeypatch.setattr(cross_section, "_biome_colors", lambda *_: np.zeros((3, 3)))
    monkeypatch.setattr(cross_section.orogeny, "moho_temperature_c", lambda hc, hm, lag: np.zeros_like(hc))
    monkeypatch.setattr(cross_section, "_geotherm_temperature", lambda hc, hm, lag, depth: np.zeros_like(depth))
    monkeypatch.setattr(
        cross_section.mantle,
        "flow_at",
        lambda points, _centers: np.tile([0.0, 1.0, 0.0], (len(points), 1)),
    )
    world = SimpleNamespace(
        node_density=4.0,
        sea_level_m=1000.0,
        elapsed_years=0.0,
        solar_multiplier=1.0,
        steps_taken=0,
        mantle_centers=[],
        pending_magma_parcels=[],
    )

    image_base64, _ = cross_section.render_png_base64(world, 0.0, 0, 800, 500)
    image = Image.open(io.BytesIO(base64.b64decode(image_base64))).convert("RGB")
    margin_x, margin_top = 20, 38
    arc_width = (800 - 2 * margin_x) * (690.0 / 820.0)
    horizontal_scale = arc_width / (
        2.0 * cross_section.PLANET_RADIUS_KM
        * np.sin(cross_section.ARC_LENGTH_KM / (2.0 * cross_section.PLANET_RADIUS_KM))
    )
    vertical_scale = cross_section.VERTICAL_EXAGGERATION * horizontal_scale
    surface_y = margin_top + round(500 * 0.08)
    sample_x = 800 // 2

    assert image.getpixel((sample_x, surface_y + 10)) == cross_section.CRUST_OCEANIC
    assert image.getpixel((sample_x, surface_y + round(70 * vertical_scale))) == cross_section.MANTLE_LITHOSPHERE
    assert image.getpixel((sample_x + 40, surface_y + round(300 * vertical_scale))) == cross_section.ASTHENOSPHERE
    flow_depth_km = (35_000.0 + 120_000.0) / 1000.0
    flow_depth_km += (cross_section.SECTION_DEPTH_KM - flow_depth_km) * 0.5
    flow_y = int(surface_y + flow_depth_km * vertical_scale)
    assert image.getpixel((sample_x + 1, flow_y)) == (71, 236, 210)
    # With the 2.5D isometric top deck (#1318), sky lies above the oblique deck offset.
    assert image.getpixel((sample_x, surface_y - 30)) == (14, 20, 34)
    arc_half_angle = cross_section.ARC_LENGTH_KM / (2.0 * cross_section.PLANET_RADIUS_KM)
    # Option A radial geometry: at depth z=20 km, elev=-1 km, the crust edge slopes inward along the radius.
    edge_r = cross_section.PLANET_RADIUS_KM - 21.0
    edge_x = 800 / 2 + edge_r * np.sin(arc_half_angle) * horizontal_scale
    edge_surface_y = surface_y + (
        cross_section.VERTICAL_EXAGGERATION
        * (cross_section.PLANET_RADIUS_KM - edge_r * np.cos(arc_half_angle))
        * horizontal_scale
    )
    inside_edge = image.getpixel((int(np.floor(edge_x)) - 2, round(edge_surface_y)))
    outside_edge = image.getpixel((int(np.ceil(edge_x)) + 3, round(edge_surface_y)))
    assert inside_edge == cross_section.CRUST_OCEANIC
    assert outside_edge == cross_section.BACKGROUND_COLOR
    assert image.getpixel((40, surface_y + 20)) == cross_section.BACKGROUND_COLOR


def test_sampling_empty_world_reports_no_active_surface_nodes():
    world = SimpleNamespace(plates=[], node_position_tree_cache=None)

    with pytest.raises(ValueError, match="no active surface nodes"):
        cross_section._sample_fields(world, np.array([[1.0, 0.0, 0.0]]))


def _marker_world(plumes):
    return SimpleNamespace(mantle_plumes=plumes, elapsed_years=1_000_000.0)


def _live_head(position, head_end_years=3_000_000.0, tail_end_years=80_000_000.0):
    from app import plumes as plumes_mod

    return plumes_mod.MantlePlume(
        plume_id=0,
        position=tuple(position),
        born_years=0.0,
        head_volume_m3=8e15,
        head_remaining_m3=8e15,
        oceanic_host=True,
        head_end_years=head_end_years,
        tail_flux_m3_per_yr=1e8,
        tail_end_years=tail_end_years,
    )


def _tail_only(position):
    import dataclasses

    return dataclasses.replace(
        _live_head(position),
        plume_id=-1,
        head_volume_m3=0.0,
        head_remaining_m3=0.0,
        head_end_years=0.0,
    )


@pytest.mark.parametrize(("host", "footprint"), [(True, [1]), (False, [1, 2]), (None, [])])
def test_plume_section_uses_original_host_for_footprint(host, footprint):
    # An 8e15 m³ head reaches about 438 km on oceanic crust and 1,100 km on land (#676).
    angles = np.array([0., 300., 800., 1200.]) / cross_section.PLANET_RADIUS_KM
    samples = np.column_stack((np.cos(angles), np.sin(angles), np.zeros_like(angles)))
    plume = _live_head(samples[0])
    plume.oceanic_host = host
    markers = cross_section._plume_markers(_marker_world([plume]), samples, 60.)
    assert sorted(markers) == [(0, "head")] + [(i, "head_footprint") for i in footprint]


def test_plume_markers_flag_head_footprint_and_tail_roles():
    """RFC 0007 (#669): a live head marks its nearest sample plus the
    intersected footprint extent; a live tail-only plume marks tail."""
    from app import plumes as plumes_mod

    sample_xyz, _, _ = cross_section._great_circle_samples(0.0, 0, 60.0)
    middle = len(sample_xyz) // 2
    world = _marker_world([_live_head(sample_xyz[middle]), _tail_only(sample_xyz[0])])

    markers = dict(cross_section._plume_markers(world, sample_xyz, 60.0))

    assert markers[middle] == "head"
    radius_km = (
        plumes_mod.head_kernel_radius_m(plumes_mod.head_footprint_area_m2(8e15)) / 1000.0
    )
    # Along-arc step between adjacent samples, from the sample geometry itself.
    step_km = float(
        np.arccos(np.clip(sample_xyz[0] @ sample_xyz[1], -1.0, 1.0))
        * cross_section.PLANET_RADIUS_KM
    )
    expected_footprint = {
        index
        for index in range(len(sample_xyz))
        if index != middle and abs(index - middle) * step_km <= radius_km
    }
    assert radius_km > 60.0  # the test only means something with real extent
    footprint = {index for index, role in markers.items() if role == "head_footprint"}
    assert footprint == expected_footprint
    tail_samples = [index for index, role in markers.items() if role == "tail"]
    assert tail_samples == [0]  # the tail-only plume's nearest sample


def test_render_draws_plume_conduit_and_glyphs_once(monkeypatch):
    """RFC 0007 (#669): the render loop visits every pixel column, so surface
    glyphs must paint once -- the head ellipse keeps its fill instead of being
    buried by repeated outlines. #702: the tail is a conduit of its schematic
    width, open at the section floor rather than a hairline."""
    sample_xyz = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [-1.0, 0.0, 0.0]])
    tangent = np.tile([0.0, 1.0, 0.0], (len(sample_xyz), 1))
    distances = np.array([-1500.0, 0.0, 1500.0])
    fields = {
        "elevation": np.zeros(3),
        "crustal_thickness_m": np.full(3, 35_000.0),
        "mantle_lithosphere_thickness_m": np.full(3, 120_000.0),
        "crust_type_code": np.full(3, CRUST_TYPE_OCEANIC),
        "glacier_depth": np.zeros(3),
        "is_volcano": np.zeros(3, dtype=bool),
        "volcano_active_years_remaining": np.zeros(3),
        "moho_thermal_lag_c": np.zeros(3),
    }
    monkeypatch.setattr(cross_section, "_great_circle_samples", lambda *_args, **_kwargs: (sample_xyz, tangent, distances))
    monkeypatch.setattr(cross_section, "_sample_fields", lambda *_: (fields, np.zeros(3, dtype=bool), sample_xyz))
    monkeypatch.setattr(cross_section, "_biome_colors", lambda *_: np.zeros((3, 3)))
    monkeypatch.setattr(cross_section.orogeny, "moho_temperature_c", lambda hc, hm, lag: np.zeros_like(hc))
    monkeypatch.setattr(cross_section, "_geotherm_temperature", lambda hc, hm, lag, depth: np.zeros_like(depth))
    monkeypatch.setattr(
        cross_section.mantle,
        "flow_at",
        lambda points, _centers: np.zeros((len(points), 3)),
    )
    world = SimpleNamespace(
        node_density=4.0,
        sea_level_m=1000.0,
        elapsed_years=0.0,
        solar_multiplier=1.0,
        steps_taken=0,
        mantle_centers=[],
        pending_magma_parcels=[],
        mantle_plumes=[_live_head(sample_xyz[1]), _tail_only(sample_xyz[0])],
    )

    image_base64, _ = cross_section.render_png_base64(world, 0.0, 0, 800, 500, show_plumes=True)
    image = Image.open(io.BytesIO(base64.b64decode(image_base64))).convert("RGB")
    pixels = np.asarray(image)
    conduit = np.all(pixels == cross_section.PLUME_TAIL_FILL, axis=-1)
    arc_width = (800 - 2 * 20) * (690.0 / 820.0)
    horizontal_scale = arc_width / (
        2.0 * cross_section.PLANET_RADIUS_KM
        * np.sin(cross_section.ARC_LENGTH_KM / (2.0 * cross_section.PLANET_RADIUS_KM))
    )
    # The tail sits on the arc's first sample, so the section edge clips its left half.
    half_width_px = cross_section.PLUME_TAIL_CONDUIT_RADIUS_KM * horizontal_scale
    assert conduit.sum(axis=1).max() == pytest.approx(half_width_px, abs=3.0)
    # Flush with the curved floor along the tail's radial ray: the deepest conduit pixel
    # sits on the section background with no asthenosphere beneath it.
    column = int(np.argmax(conduit.sum(axis=0)))
    floor_row = int(np.flatnonzero(conduit[:, column])[-1])
    assert tuple(pixels[floor_row + 2, column]) == cross_section.BACKGROUND_COLOR
    assert not np.any(np.all(pixels[:, column] == cross_section.ASTHENOSPHERE, axis=-1)[floor_row:])
    # One head ellipse plus one tail ellipse worth of dark outline: the
    # per-column repaint drew one outline per owned column (~250 each here).
    # Found by colour so the pin survives layout changes.
    outlines = int(np.all(pixels == (45, 24, 24), axis=-1).sum())
    assert outlines <= 80


def _sized_ocean_fields(count):
    return {
        "elevation": np.zeros(count),
        "crustal_thickness_m": np.full(count, 35_000.0),
        "mantle_lithosphere_thickness_m": np.full(count, 120_000.0),
        "crust_type_code": np.full(count, CRUST_TYPE_OCEANIC),
        "glacier_depth": np.zeros(count),
        "is_volcano": np.zeros(count, dtype=bool),
        "volcano_marker": np.zeros(count, dtype=bool),
        "volcano_active_years_remaining": np.zeros(count),
        "moho_thermal_lag_c": np.zeros(count),
    }


def test_cross_section_draws_dormant_marker_and_suppresses_coincident_tail_glyph(monkeypatch):
    """Milestone 1 (#1316): marker-only nodes render as dormant cutaways, keep active
    overlap active, and suppress the redundant surface tail ellipse on the same sample."""
    import base64
    from io import BytesIO
    from PIL import Image

    seen_cutaways = []
    seen_glyphs = []
    orig_cutaway = cross_section._draw_volcano_cutaway
    orig_glyphs = cross_section._draw_sample_glyphs

    def spy_cutaway(draw, frame, angle, elev_km, hc_km, is_active):
        seen_cutaways.append(bool(is_active))
        return orig_cutaway(draw, frame, angle, elev_km, hc_km, is_active)

    def spy_glyphs(draw, x, top, parcel_strength, plume_role, line):
        seen_glyphs.append(plume_role)
        return orig_glyphs(draw, x, top, parcel_strength, plume_role, line)

    monkeypatch.setattr(cross_section, "_draw_volcano_cutaway", spy_cutaway)
    monkeypatch.setattr(cross_section, "_draw_sample_glyphs", spy_glyphs)

    def sample_fields(_world, points):
        n = len(points)
        fields = _sized_ocean_fields(n)
        node_ids = np.arange(n, dtype=np.int64)
        mid = (n // 2) // 2
        # Contiguous 3-sample run owned by node 99999: cone sits at `mid`, while the
        # tail marker sits at the offset sample `mid - 1` of the same node (#1316).
        node_ids[mid - 1:mid + 2] = 99999
        fields["nearest_node"] = node_ids
        fields["volcano_marker"][mid - 1:mid + 2] = True
        return fields, np.zeros(n, dtype=bool), points

    monkeypatch.setattr(cross_section, "_sample_fields", sample_fields)
    monkeypatch.setattr(cross_section, "_biome_colors", lambda _w, pts, _e: np.zeros((len(pts), 3)))
    monkeypatch.setattr(cross_section, "_merge_plume_markers", lambda _w, pts, _s: {len(pts) // 2 - 1: "tail"})
    monkeypatch.setattr(cross_section.mantle, "world_flow_at", lambda _w, pts: np.zeros_like(pts))
    world = SimpleNamespace(
        node_density=2.0, planet_radius_km=6371.0, sea_level_m=0.0, plates=[], faults=[],
        boundary_faults=[], pending_magma_parcels=[], mantle_plumes=[], mantle_centers=[],
        steps_taken=0, elapsed_years=0.0,
    )
    png_b64, _meta = cross_section.render_png_base64(world, 0.0, 0, 320, 180, show_plumes=True, show_slabs=False)
    assert Image.open(BytesIO(base64.b64decode(png_b64))).size == (320, 180)
    assert seen_cutaways == [False]
    assert "tail" not in seen_glyphs


def test_render_draws_conduit_for_every_tail_marker_at_fractional_widths(monkeypatch):
    """RFC 0007 (#669): real sections have fractional sample x positions, and
    a marker must survive them -- over several render widths every tail marker
    gets its conduit (round() used to land on the neighbour's column for ~half
    the samples, dropping their glyphs)."""
    # Real geometry (fractional x_samples); everything else schematic.
    monkeypatch.setattr(
        cross_section, "_sample_fields",
        lambda _world, points: (
            _sized_ocean_fields(len(points)), np.zeros(len(points), dtype=bool), points,
        ),
    )
    monkeypatch.setattr(
        cross_section, "_biome_colors", lambda _w, pts, _e: np.zeros((len(pts), 3))
    )
    monkeypatch.setattr(cross_section.orogeny, "moho_temperature_c", lambda hc, hm, lag: np.zeros_like(hc))
    monkeypatch.setattr(cross_section, "_geotherm_temperature", lambda hc, hm, lag, depth: np.zeros_like(depth))
    monkeypatch.setattr(
        cross_section.mantle, "flow_at", lambda points, _c: np.zeros((len(points), 3))
    )
    sample_xyz, _, _ = cross_section._great_circle_samples(0.0, 0, 60.0)
    world = SimpleNamespace(
        node_density=4.0,
        sea_level_m=1000.0,
        elapsed_years=0.0,
        solar_multiplier=1.0,
        steps_taken=0,
        mantle_centers=[],
        pending_magma_parcels=[],
        mantle_plumes=[_tail_only(sample_xyz[i]) for i in (10, 40, 70)],
    )

    for width in (700, 1100, 1600):
        image_base64, _ = cross_section.render_png_base64(world, 0.0, 0, width, 500, show_plumes=True)
        image = Image.open(io.BytesIO(base64.b64decode(image_base64))).convert("RGB")
        pixels = np.asarray(image)
        conduit = np.all(pixels == cross_section.PLUME_TAIL_FILL, axis=-1)
        widest_row = conduit[int(np.argmax(conduit.sum(axis=1)))].astype(int)
        assert int(np.count_nonzero(np.diff(widest_row) == 1)) == 3


def test_plume_markers_omit_plumes_outside_corridor_and_dead_stages():
    """RFC 0007 (#669): a plume off the section plane is omitted, as is a plume
    whose head and tail stages both ended."""
    sample_xyz, _, _ = cross_section._great_circle_samples(0.0, 0, 60.0)
    middle = len(sample_xyz) // 2
    off_plane = _live_head(-sample_xyz[middle])
    assert dict(cross_section._plume_markers(_marker_world([off_plane]), sample_xyz, 60.0)) == {}
    spent = _live_head(sample_xyz[middle], head_end_years=100.0, tail_end_years=100.0)
    assert dict(cross_section._plume_markers(_marker_world([spent]), sample_xyz, 60.0)) == {}


def test_plume_markers_skip_nonfinite_positions():
    """RFC 0007 (#669): a plume with a NaN position must not mark sample 0 --
    argmax over NaNs returns 0 and a NaN distance passes a plain range check."""
    sample_xyz, _, _ = cross_section._great_circle_samples(0.0, 0, 60.0)
    bad = _live_head((float("nan"), float("nan"), float("nan")))
    assert dict(cross_section._plume_markers(_marker_world([bad]), sample_xyz, 60.0)) == {}


def test_plume_markers_draw_cut_footprint_without_ellipse_outside_corridor():
    """RFC 0007 (#669): a head whose centre is just outside the corridor still
    paints the footprint band where the section cuts it -- only the head
    ellipse requires the centre within the corridor. A tail outside the
    corridor stays fully omitted."""
    from app import plumes as plumes_mod

    sample_xyz, _, _ = cross_section._great_circle_samples(0.0, 0, 60.0)
    middle = len(sample_xyz) // 2
    # 200 km off the section plane: outside the 90 km corridor, well inside
    # the ~438 km footprint radius. (Plane 0 samples lie in the x-y plane.)
    off = sample_xyz[middle] + 0.0314 * np.array([0.0, 0.0, 1.0])
    off = tuple(off / np.linalg.norm(off))
    head = _live_head(off)
    markers = dict(cross_section._plume_markers(_marker_world([head]), sample_xyz, 60.0))
    assert "head" not in markers.values()
    # The centre misses the cut, and a legacy save gives no radius for a band (#676).
    head.oceanic_host = None
    assert cross_section._plume_markers(_marker_world([head]), sample_xyz, 60.0) == []
    radius_km = (
        plumes_mod.head_kernel_radius_m(plumes_mod.head_footprint_area_m2(8e15)) / 1000.0
    )
    # Measured from the off-plane plume position, so the band is narrower than
    # the centred 29-sample extent -- it shrinks smoothly instead of vanishing.
    off_hat = np.asarray(off)
    expected = {
        index
        for index in range(len(sample_xyz))
        if np.arccos(np.clip(sample_xyz[index] @ off_hat, -1.0, 1.0))
        * cross_section.PLANET_RADIUS_KM
        <= radius_km
    }
    assert 0 < len(expected) < 29
    assert {index for index, role in markers.items() if role == "head_footprint"} == expected
    assert (
        dict(cross_section._plume_markers(_marker_world([_tail_only(off)]), sample_xyz, 60.0))
        == {}
    )


def test_merge_plume_markers_prefers_head_then_tail_over_footprint():
    """RFC 0007 (#669): at a shared sample the head glyph wins over another
    plume's footprint, and a tail wins over a footprint -- the render merge
    must not depend on plume order."""
    sample_xyz, _, _ = cross_section._great_circle_samples(0.0, 0, 60.0)
    middle = len(sample_xyz) // 2
    # B's footprint (radius ~437 km, samples ~30 km apart) covers the middle
    # and middle+5, but B sorts after the tail so a naive last-wins dict would
    # bury both the head and the tail under footprint paint.
    world = _marker_world(
        [
            _live_head(sample_xyz[middle]),
            _tail_only(sample_xyz[middle + 5]),
            _live_head(sample_xyz[middle + 10]),
        ]
    )
    merged = cross_section._merge_plume_markers(world, sample_xyz, 60.0)
    assert merged[middle] == "head"
    assert merged[middle + 5] == "tail"
    assert merged[middle + 10] == "head"


def test_parcel_markers_keep_only_parcels_inside_the_corridor():
    """#702: the bounded tree lookup must match the corridor rule and still scale
    strength by the largest parcel anywhere, including ones off the section."""
    sample_xyz, _, _ = cross_section._great_circle_samples(0.0, 0, 60.0)
    middle = len(sample_xyz) // 2
    off_plane = np.array([0.0, 0.0, 1.0])
    near = sample_xyz[middle] + (80.0 / cross_section.PLANET_RADIUS_KM) * off_plane
    far = sample_xyz[middle] + (120.0 / cross_section.PLANET_RADIUS_KM) * off_plane
    world = SimpleNamespace(pending_magma_parcels=[
        SimpleNamespace(origin_xyz=near / np.linalg.norm(near), volume_m3=1.0e9),
        SimpleNamespace(origin_xyz=far / np.linalg.norm(far), volume_m3=4.0e9),
    ])

    assert cross_section._parcel_markers(world, sample_xyz, 60.0) == [(middle, 0.25)]


# Shared numeric (depth_km, VE, arc_length_km) vectors (to be pinned in frontend/tests/crossSectionApi.test.ts in Milestone 3).
ZOOM_VECTOR_FIXTURES = (
    (350.0, 2.0, 3000.0),
    (700.0, 1.5929070369483649, 4970.027563593128),
    (1400.0, 1.26867641417981, 6940.055127186257),
    (2890.0, 1.0, 9000.0),
)


@pytest.mark.parametrize(("depth_km", "expected_ve", "expected_arc"), ZOOM_VECTOR_FIXTURES)
def test_section_geometry_params_matches_shared_vectors(depth_km, expected_ve, expected_arc):
    clamped, u, arc_length_km, ve = cross_section.section_geometry_params(depth_km)
    assert clamped == pytest.approx(depth_km)
    assert 0.0 <= u <= 1.0
    assert ve == pytest.approx(expected_ve, rel=1e-12)
    assert arc_length_km == pytest.approx(expected_arc, rel=1e-12)
    if depth_km == 350.0:
        assert u == 0.0
    elif depth_km == 2890.0:
        assert u == 1.0


def test_section_geometry_params_clamps_finite_and_rejects_non_finite():
    assert cross_section.section_geometry_params(50.0)[0] == 350.0
    assert cross_section.section_geometry_params(9999.0)[0] == 2890.0
    for bad in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValueError, match="finite"):
            cross_section.section_geometry_params(bad)


def test_two_axis_viewport_fit_keeps_cmb_inside_320x180_frame():
    frame = cross_section._build_section_frame(0.0, 0, 320, 180, 2890.0, line=1)
    assert frame.u == 1.0
    # Height binds on 320x180 at 2,890 km (~0.0244 vs ~0.0293 px/km).
    assert frame.horizontal_scale == pytest.approx(0.024444, abs=1e-4)
    for angle in np.linspace(-frame.half_arc_angle, frame.half_arc_angle, 21):
        x, y = cross_section._project_arc_depth(frame, float(angle), frame.depth_km)
        assert 0.0 <= x <= frame.width
        assert 0.0 <= y <= frame.height - frame.margin_bottom + 1e-6


def test_horizons_and_tick_labels_obey_triggers_and_min_gap():
    for output_width, output_height in ((1100, 611), (320, 180)):
        for depth_km in (350.0, 659.9, 660.0, 700.0, 1400.0, 2889.0, 2890.0):
            frame = cross_section._build_section_frame(0.0, 0, output_width, output_height, depth_km, line=1)
            image = Image.new("RGB", (frame.width, frame.height), cross_section.BACKGROUND_COLOR)
            draw = ImageDraw.Draw(image)
            labels = cross_section._draw_horizons_and_ticks(draw, frame)
            texts = [text for text, _, _, _ in labels]
            assert ("660 km transition zone" in texts) == (depth_km >= 660.0)
            assert ("2,890 km CMB" in texts) == (depth_km == 2890.0)
            ys = sorted(y for _, _, y, _ in labels)
            for a, b in zip(ys, ys[1:]):
                assert b - a >= cross_section.MIN_LABEL_GAP_PX


def test_render_draws_660_and_cmb_horizons_and_upper_mantle_only_flow(monkeypatch):
    monkeypatch.setattr(
        cross_section, "_sample_fields",
        lambda _world, points: (
            _sized_ocean_fields(len(points)), np.zeros(len(points), dtype=bool), points,
        ),
    )
    monkeypatch.setattr(cross_section, "_biome_colors", lambda _w, pts, _e: np.zeros((len(pts), 3)))
    monkeypatch.setattr(cross_section.orogeny, "moho_temperature_c", lambda hc, hm, lag: np.zeros_like(hc))
    monkeypatch.setattr(cross_section, "_geotherm_temperature", lambda hc, hm, lag, depth: np.zeros_like(depth))
    monkeypatch.setattr(
        cross_section.mantle, "world_flow_at", lambda _w, pts: np.tile([0.0, 1.0, 0.0], (len(pts), 1)),
    )
    world = SimpleNamespace(
        node_density=4.0,
        sea_level_m=0.0,
        elapsed_years=0.0,
        solar_multiplier=1.0,
        steps_taken=0,
        mantle_centers=[],
        pending_magma_parcels=[],
    )
    b64, meta = cross_section.render_png_base64(world, 0.0, 0, 800, 500, depth_km=2890.0)
    pixels = np.asarray(Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGB"))
    assert meta["section_depth_km"] == 2890.0
    assert meta["arc_length_km"] == 9000.0
    assert meta["vertical_exaggeration"] == 1.0
    assert meta["show_slabs"] is True
    assert np.any(np.all(pixels == cross_section.LOWER_MANTLE_FILL, axis=-1))
    assert np.any(np.all(pixels == cross_section.HORIZON_CMB_COLOR, axis=-1))
    # Upper-mantle flow arrows stay strictly above the curved 660 km arc at their own x.
    frame = cross_section._build_section_frame(0.0, 0, 800, 500, 2890.0, line=1)
    r660 = cross_section.PLANET_RADIUS_KM - 660.0
    flow_mask = np.all(pixels == (71, 236, 210), axis=-1)
    assert np.any(flow_mask)
    ys, xs = np.nonzero(flow_mask)
    sin_a = np.clip((xs - frame.width / 2.0) / (r660 * frame.horizontal_scale), -1.0, 1.0)
    cos_a = np.sqrt(np.maximum(1.0 - sin_a**2, 0.0))
    y660_at_x = frame.surface_center_y + frame.ve * (cross_section.PLANET_RADIUS_KM - r660 * cos_a) * frame.horizontal_scale
    assert np.all(ys < y660_at_x)


def test_radial_surface_columns_stay_flush_with_crust_and_lithosphere_at_30_deg(monkeypatch):
    monkeypatch.setattr(
        cross_section, "_sample_fields",
        lambda _world, points: (
            _sized_ocean_fields(len(points)), np.zeros(len(points), dtype=bool), points,
        ),
    )
    monkeypatch.setattr(cross_section, "_biome_colors", lambda _w, pts, _e: np.zeros((len(pts), 3)))
    monkeypatch.setattr(cross_section.orogeny, "moho_temperature_c", lambda hc, hm, lag: np.zeros_like(hc))
    monkeypatch.setattr(cross_section, "_geotherm_temperature", lambda hc, hm, lag, depth: np.zeros_like(depth))
    monkeypatch.setattr(
        cross_section.mantle, "world_flow_at", lambda _w, pts: np.zeros((len(pts), 3)),
    )
    world = SimpleNamespace(
        node_density=4.0,
        sea_level_m=0.0,
        elapsed_years=0.0,
        solar_multiplier=1.0,
        steps_taken=0,
        mantle_centers=[],
        pending_magma_parcels=[],
    )
    b64, _ = cross_section.render_png_base64(world, 0.0, 0, 1100, 611, depth_km=2890.0)
    img = Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGB")
    frame = cross_section._build_section_frame(0.0, 0, 1100, 611, 2890.0, line=1)
    alpha = np.radians(30.0)
    # Check lithosphere base midpoint at alpha=+30 deg lies inside MANTLE_LITHOSPHERE above and ASTHENOSPHERE below.
    x_in, y_in = cross_section._project_arc_depth(frame, alpha, 100.0)
    x_out, y_out = cross_section._project_arc_depth(frame, alpha, 250.0)
    assert img.getpixel((round(x_in), round(y_in))) == cross_section.MANTLE_LITHOSPHERE
    assert img.getpixel((round(x_out), round(y_out))) == cross_section.ASTHENOSPHERE


def test_plume_tail_conduit_clips_against_sloping_lithosphere_base(monkeypatch):
    """Regression (#1275 review): a conduit must not paint into thickening lithosphere beside its center."""
    def _sloping_fields(_world, points):
        fields = _sized_ocean_fields(len(points))
        # Center sample has 120 km lithosphere (35 + 85), thickening sharply to 155 km off-center.
        hm = np.where(np.abs(points[:, 1]) > 0.002, 120_000.0, 85_000.0)
        fields["mantle_lithosphere_thickness_m"] = hm
        return fields, np.zeros(len(points), dtype=bool), points

    monkeypatch.setattr(cross_section, "_sample_fields", _sloping_fields)
    monkeypatch.setattr(cross_section, "_biome_colors", lambda _w, pts, _e: np.zeros((len(pts), 3)))
    monkeypatch.setattr(cross_section.orogeny, "moho_temperature_c", lambda hc, hm, lag: np.zeros_like(hc))
    monkeypatch.setattr(cross_section, "_geotherm_temperature", lambda hc, hm, lag, depth: np.zeros_like(depth))
    monkeypatch.setattr(cross_section.mantle, "world_flow_at", lambda _w, pts: np.zeros((len(pts), 3)))
    sample_xyz, _, _ = cross_section._great_circle_samples(0.0, 0, 60.0)
    middle = len(sample_xyz) // 2
    world = SimpleNamespace(
        node_density=4.0, sea_level_m=0.0, elapsed_years=0.0, solar_multiplier=1.0,
        steps_taken=0, mantle_centers=[], pending_magma_parcels=[],
        mantle_plumes=[_tail_only(sample_xyz[middle])],
    )
    b64, _ = cross_section.render_png_base64(world, 0.0, 0, 800, 500, depth_km=350.0, show_plumes=True)
    img = Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGB")
    frame = cross_section._build_section_frame(0.0, 0, 800, 500, 350.0, line=1)
    # +30 km along arc and 130 km deep sits inside the thickened 155 km lithosphere.
    x, y = cross_section._project_arc_depth(frame, 30.0 / cross_section.PLANET_RADIUS_KM, 130.0)
    assert img.getpixel((round(x), round(y))) == cross_section.MANTLE_LITHOSPHERE


def test_flow_arrows_stay_inside_wedge_at_320x180_cmb(monkeypatch):
    """Regression (#1275 review): endpoint flow arrows must not spill past wedge angle bounds."""
    monkeypatch.setattr(
        cross_section, "_sample_fields",
        lambda _world, points: (_sized_ocean_fields(len(points)), np.zeros(len(points), dtype=bool), points),
    )
    monkeypatch.setattr(cross_section, "_biome_colors", lambda _w, pts, _e: np.zeros((len(pts), 3)))
    monkeypatch.setattr(cross_section.orogeny, "moho_temperature_c", lambda hc, hm, lag: np.zeros_like(hc))
    monkeypatch.setattr(cross_section, "_geotherm_temperature", lambda hc, hm, lag, depth: np.zeros_like(depth))
    monkeypatch.setattr(cross_section.mantle, "world_flow_at", lambda _w, pts: np.tile([0.0, 1.0, 0.0], (len(pts), 1)))
    world = SimpleNamespace(
        node_density=4.0, sea_level_m=0.0, elapsed_years=0.0, solar_multiplier=1.0,
        steps_taken=0, mantle_centers=[], pending_magma_parcels=[],
    )
    b64, _ = cross_section.render_png_base64(world, 0.0, 0, 320, 180, depth_km=2890.0)
    pixels = np.asarray(Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGB"))
    teal = np.all(pixels == (71, 236, 210), axis=-1)
    assert np.any(teal)
    frame = cross_section._build_section_frame(0.0, 0, 320, 180, 2890.0, line=1)
    ys, xs = np.nonzero(teal)
    for y, x in zip(ys, xs):
        alpha, depth = cross_section._inverse_project_arc_depth(frame, float(x) + 0.5, float(y) + 0.5)
        assert abs(alpha) <= frame.half_arc_angle + 1e-3
        assert 155.0 - 20.0 <= depth <= 660.0 + 20.0


def _unit_vec(v):
    arr = np.asarray(v, dtype=float)
    return arr / np.linalg.norm(arr)


def _rotation_frame(axis, angle_rad):
    """Rotation matrix matching ``geometry.to_world``."""
    from app import geometry as geo_mod

    return geo_mod.rotation_matrix(_unit_vec(axis), float(angle_rad))


def _make_front(
    front_id,
    side_a_pts,
    side_b_pts,
    normal,
    *,
    plate_ids=(1, 2),
    attached_side=1,
    length_m=1_000_000.0,
):
    return SimpleNamespace(
        front_id=front_id,
        plate_ids=plate_ids,
        attached_side=attached_side,
        side_a_points=np.asarray(side_a_pts, dtype=float),
        side_b_points=np.asarray(side_b_pts, dtype=float),
        normal=_unit_vec(normal),
        length_m=length_m,
    )


def _make_ribbon(
    front_ids,
    windows,
    lengths_m,
    *,
    dip_shallow_deg=45.0,
    dip_deep_deg=45.0,
    hm_m=50_000.0,
    area_m2=1e11,
    plateau_m=0.0,
    arc_m=0.0,
):
    from app import slabs as slabs_mod

    n = len(front_ids)
    areas = np.full(n, area_m2, dtype=np.float64)
    vols = areas * np.asarray(hm_m, dtype=np.float64)
    return slabs_mod.SlabRibbon(
        front_id=np.asarray(front_ids, dtype=np.int64),
        window=np.asarray(windows, dtype=np.int64),
        volume_m3=vols,
        area_m2=areas,
        age_years=np.full(n, 40_000_000.0, dtype=np.float64),
        load_n=np.full(n, 1e18, dtype=np.float64),
        plateau_crust_m=np.broadcast_to(np.asarray(plateau_m, dtype=np.float64), (n,)).copy(),
        arc_crust_m=np.broadcast_to(np.asarray(arc_m, dtype=np.float64), (n,)).copy(),
        down_dip_length_m=np.asarray(lengths_m, dtype=np.float64),
        dip_shallow_rad=np.broadcast_to(np.radians(dip_shallow_deg), (n,)).copy(),
        dip_deep_rad=np.broadcast_to(np.radians(dip_deep_deg), (n,)).copy(),
    )


def _make_plate(plate_id, frame=None):
    return SimpleNamespace(
        plate_id=plate_id,
        frame=np.eye(3) if frame is None else frame,
        node_count=lambda: 0,
    )


def _slab_test_world(fronts, ribbon, inventory=None, *, plates=None, node_density=4.0, sea_level_m=0.0):
    from app import slabs as slabs_mod

    return SimpleNamespace(
        plates=[_make_plate(1), _make_plate(2)] if plates is None else plates,
        node_density=node_density,
        sea_level_m=sea_level_m,
        elapsed_years=0.0,
        solar_multiplier=1.0,
        steps_taken=0,
        mantle_centers=[],
        pending_magma_parcels=[],
        contact_fronts=fronts,
        slab_ribbons=ribbon,
        slab_inventory=slabs_mod.SlabInventory() if inventory is None else inventory,
    )


def _mock_flat_ocean(monkeypatch, elev_m=0.0):
    def _fields(_world, points):
        fields = _sized_ocean_fields(len(points))
        fields["elevation"] = np.full(len(points), elev_m)
        return fields, np.zeros(len(points), dtype=bool), points

    monkeypatch.setattr(cross_section, "_sample_fields", _fields)
    monkeypatch.setattr(cross_section, "_biome_colors", lambda _w, pts, _e: np.zeros((len(pts), 3)))
    monkeypatch.setattr(cross_section.orogeny, "moho_temperature_c", lambda hc, hm, lag: np.zeros_like(hc))
    monkeypatch.setattr(cross_section, "_geotherm_temperature", lambda hc, hm, lag, depth: np.zeros_like(depth))
    monkeypatch.setattr(cross_section.mantle, "world_flow_at", lambda _w, pts: np.zeros((len(pts), 3)))


def _straight_front_along_azimuth(az_deg, half_span_km=500.0, *, center_xyz=(1.0, 0.0, 0.0), attached_side=1):
    """Build a finite straight front centered at ``center_xyz``, rotated so its upper normal
    makes angle ``az_deg`` with section tangent ``+y`` at plane_angle=0, position_index=0."""
    m = _unit_vec(center_xyz)
    az = np.radians(az_deg)
    u_hat = _unit_vec(np.array([0.0, np.cos(az), np.sin(az)]))
    s_hat = _unit_vec(np.cross(m, u_hat))
    d_rad = half_span_km / cross_section.PLANET_RADIUS_KM
    pts = np.asarray([_unit_vec(m + s * s_hat) for s in np.linspace(-d_rad, d_rad, 11)])
    return _make_front(1, pts, pts, u_hat, attached_side=attached_side, length_m=2.0 * half_span_km * 1000.0)


def test_ribbon_apparent_dip_normal_and_mirrored_oblique_cuts():
    """Normal cut (0 deg) gives 45 deg; +60 and -60 deg both give atan(0.5) ~ 26.565 deg
    with equal positive travel distance (catching the signed exit-clipping bug)."""
    frame = cross_section._build_section_frame(0.0, 0, 1100, 611, 700.0, line=1)
    ribbon = _make_ribbon([1], [0], [900_000.0], dip_shallow_deg=45.0, dip_deep_deg=45.0)

    segs_0 = cross_section._ribbon_section_segments(
        _slab_test_world([_straight_front_along_azimuth(0.0)], ribbon), frame,
    )
    assert len(segs_0) == 1
    assert math.degrees(segs_0[0].dip_app_rad) == pytest.approx(45.0, abs=1e-6)

    segs_pos = cross_section._ribbon_section_segments(
        _slab_test_world([_straight_front_along_azimuth(60.0)], ribbon), frame,
    )
    segs_neg = cross_section._ribbon_section_segments(
        _slab_test_world([_straight_front_along_azimuth(-60.0)], ribbon), frame,
    )
    assert len(segs_pos) == 1 and len(segs_neg) == 1
    expected_app_deg = math.degrees(math.atan(0.5))
    assert math.degrees(segs_pos[0].dip_app_rad) == pytest.approx(expected_app_deg, abs=1e-4)
    assert math.degrees(segs_neg[0].dip_app_rad) == pytest.approx(expected_app_deg, abs=1e-4)
    expected_run = 500.0 / math.sin(math.radians(60.0))
    assert (segs_pos[0].arc_end_km - segs_pos[0].arc_start_km) == pytest.approx(expected_run, abs=1.5)
    assert (segs_neg[0].arc_end_km - segs_neg[0].arc_start_km) == pytest.approx(expected_run, abs=1.5)
    assert segs_pos[0].z_bot_km == pytest.approx(expected_run * 0.5, abs=1.5)
    assert segs_neg[0].z_bot_km == pytest.approx(expected_run * 0.5, abs=1.5)


def test_ribbon_near_strike_terminates_monotonically_without_stacking():
    """At theta=85 deg, segments past h_max_km must be omitted; at mirrored 89.999 / 90.001 deg
    cuts, both emit the same horizontal band of thickness h_perp_km (not full wedge depth)."""
    frame = cross_section._build_section_frame(0.0, 0, 1100, 611, 350.0, line=1)
    ribbon = _make_ribbon(
        [1, 1, 1, 1], [3, 2, 1, 0], [100_000.0, 100_000.0, 100_000.0, 600_000.0],
        dip_shallow_deg=45.0, dip_deep_deg=45.0, hm_m=50_000.0,
    )
    front_85 = _straight_front_along_azimuth(85.0, half_span_km=625.0)
    segs_85 = cross_section._ribbon_section_segments(_slab_test_world([front_85], ribbon), frame)
    assert 1 <= len(segs_85) < 4
    # Runs must advance monotonically without collapsing into a vertical stack.
    for s in segs_85:
        assert s.arc_end_km > s.arc_start_km

    expected_h_perp = 50.0 / math.cos(math.radians(45.0))
    for az in (89.999, 90.001):
        front = _straight_front_along_azimuth(az, half_span_km=625.0)
        segs = cross_section._ribbon_section_segments(_slab_test_world([front], ribbon), frame)
        assert len(segs) == 1
        assert segs[0].is_strike_parallel is True
        assert segs[0].arc_start_km == pytest.approx(-625.0, abs=1.0)
        assert segs[0].arc_end_km == pytest.approx(625.0, abs=1.0)
        assert segs[0].z_top_km == pytest.approx(0.0, abs=1e-6)
        assert segs[0].z_bot_km == pytest.approx(expected_h_perp, abs=0.2)


def test_off_viewport_trench_remains_visible_when_body_enters_frame():
    """Regression (#1275 review): a trench at +1,600 km dipping left at 45 deg enters a
    ±1,500 km frame at 100 km depth and reaches +1,250 km at the 350 km floor."""
    frame = cross_section._build_section_frame(0.0, 0, 1100, 611, 350.0, line=1)
    alpha = 1600.0 / cross_section.PLANET_RADIUS_KM
    center = (math.cos(alpha), math.sin(alpha), 0.0)
    # Normal cut dipping toward -arc (attached_side=2 flips upper normal to -tangent).
    t_vec = _unit_vec([-math.sin(alpha), math.cos(alpha), 0.0])
    s_hat = _unit_vec(np.cross(center, t_vec))
    d_rad = 500.0 / cross_section.PLANET_RADIUS_KM
    pts = np.asarray([_unit_vec(np.asarray(center) + s * s_hat) for s in np.linspace(-d_rad, d_rad, 11)])
    front = _make_front(1, pts, pts, t_vec, attached_side=2, length_m=1_000_000.0)
    ribbon = _make_ribbon([1], [0], [600_000.0], dip_shallow_deg=45.0, dip_deep_deg=45.0, hm_m=50_000.0)
    segs = cross_section._ribbon_section_segments(_slab_test_world([front], ribbon), frame)
    assert len(segs) == 1
    assert segs[0].arc_start_km == pytest.approx(1600.0, abs=1.0)
    assert segs[0].arc_end_km == pytest.approx(1250.0, abs=1.0)
    assert segs[0].z_bot_km == pytest.approx(350.0, abs=1.0)


def test_oblique_off_viewport_trench_enters_frame_via_apparent_run():
    """Regression (#1275 review): apparent run exceeds down-dip length on oblique cuts, so a
    trench at +2,000 km dipping 45 deg across a 75 deg oblique cut must still enter ±1,500 km."""
    frame = cross_section._build_section_frame(0.0, 0, 1100, 611, 350.0, line=1)
    alpha = 2000.0 / cross_section.PLANET_RADIUS_KM
    center = np.array([math.cos(alpha), math.sin(alpha), 0.0])
    t_vec = _unit_vec([-math.sin(alpha), math.cos(alpha), 0.0])
    p_vec = np.array([0.0, 0.0, 1.0])
    # Upper normal angled 75 deg from -t_vec (toward viewport along -arc, with strike component).
    az = math.radians(75.0)
    u_hat = _unit_vec(-math.cos(az) * t_vec + math.sin(az) * p_vec)
    s_hat = _unit_vec(np.cross(center, u_hat))
    d_rad = 900.0 / cross_section.PLANET_RADIUS_KM
    pts = np.asarray([_unit_vec(center + s * s_hat) for s in np.linspace(-d_rad, d_rad, 19)])
    front = _make_front(1, pts, pts, u_hat, attached_side=1, length_m=1_800_000.0)
    ribbon = _make_ribbon([1], [0], [200_000.0], dip_shallow_deg=45.0, dip_deep_deg=45.0, hm_m=50_000.0)
    segs = cross_section._ribbon_section_segments(_slab_test_world([front], ribbon), frame)
    assert len(segs) == 1
    assert segs[0].arc_end_km == pytest.approx(1453.6, abs=1.0)
    assert segs[0].z_bot_km == pytest.approx(141.4, abs=1.0)


def test_flow_arrows_do_not_paint_into_thick_neighbor_lithosphere(monkeypatch):
    """Regression (#1275 review): arrow vertices must check each neighboring column's base."""
    def _stepped_fields(_world, points):
        fields = _sized_ocean_fields(len(points))
        # 100 km total lithosphere (35 + 65) left of +100 km, stepping to 420 km (35 + 385) right.
        arc_km = np.arctan2(points[:, 1], points[:, 0]) * cross_section.PLANET_RADIUS_KM
        fields["mantle_lithosphere_thickness_m"] = np.where(arc_km >= 100.0, 385_000.0, 65_000.0)
        return fields, np.zeros(len(points), dtype=bool), points

    monkeypatch.setattr(cross_section, "_sample_fields", _stepped_fields)
    monkeypatch.setattr(cross_section, "_biome_colors", lambda _w, pts, _e: np.zeros((len(pts), 3)))
    monkeypatch.setattr(cross_section.orogeny, "moho_temperature_c", lambda hc, hm, lag: np.zeros_like(hc))
    monkeypatch.setattr(cross_section, "_geotherm_temperature", lambda hc, hm, lag, depth: np.zeros_like(depth))
    monkeypatch.setattr(cross_section.mantle, "world_flow_at", lambda _w, pts: np.tile([0.0, 1.0, 0.0], (len(pts), 1)))
    world = SimpleNamespace(
        node_density=4.0, sea_level_m=0.0, elapsed_years=0.0, solar_multiplier=1.0,
        steps_taken=0, mantle_centers=[], pending_magma_parcels=[],
    )
    b64, _ = cross_section.render_png_base64(world, 0.0, 0, 1100, 611, depth_km=2890.0)
    pixels = np.asarray(Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGB"))
    teal = np.all(pixels == (71, 236, 210), axis=-1)
    frame = cross_section._build_section_frame(0.0, 0, 1100, 611, 2890.0, line=1)
    ys, xs = np.nonzero(teal)
    for y, x in zip(ys, xs):
        alpha, depth = cross_section._inverse_project_arc_depth(frame, float(x) + 0.5, float(y) + 0.5)
        if alpha * cross_section.PLANET_RADIUS_KM >= 105.0:
            assert depth >= 420.0 - 15.0


def test_flow_arrows_do_not_cross_narrow_lithospheric_root(monkeypatch):
    """Regression (#1275 review): a shaft must be masked out across a root between its endpoints."""
    def _root_fields(_world, points):
        fields = _sized_ocean_fields(len(points))
        arc_km = np.arctan2(points[:, 1], points[:, 0]) * cross_section.PLANET_RADIUS_KM
        # 100 km base everywhere except a narrow 420 km root from +50 to +110 km.
        in_root = (arc_km >= 50.0) & (arc_km <= 110.0)
        fields["mantle_lithosphere_thickness_m"] = np.where(in_root, 385_000.0, 65_000.0)
        return fields, np.zeros(len(points), dtype=bool), points

    monkeypatch.setattr(cross_section, "_sample_fields", _root_fields)
    monkeypatch.setattr(cross_section, "_biome_colors", lambda _w, pts, _e: np.zeros((len(pts), 3)))
    monkeypatch.setattr(cross_section.orogeny, "moho_temperature_c", lambda hc, hm, lag: np.zeros_like(hc))
    monkeypatch.setattr(cross_section, "_geotherm_temperature", lambda hc, hm, lag, depth: np.zeros_like(depth))
    monkeypatch.setattr(cross_section.mantle, "world_flow_at", lambda _w, pts: np.tile([0.0, 1.0, 0.0], (len(pts), 1)))
    world = SimpleNamespace(
        node_density=4.0, sea_level_m=0.0, elapsed_years=0.0, solar_multiplier=1.0,
        steps_taken=0, mantle_centers=[], pending_magma_parcels=[],
    )
    b64, _ = cross_section.render_png_base64(world, 0.0, 0, 1100, 611, depth_km=2890.0)
    pixels = np.asarray(Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGB"))
    teal = np.all(pixels == (71, 236, 210), axis=-1)
    frame = cross_section._build_section_frame(0.0, 0, 1100, 611, 2890.0, line=1)
    ys, xs = np.nonzero(teal)
    for y, x in zip(ys, xs):
        alpha, depth = cross_section._inverse_project_arc_depth(frame, float(x) + 0.5, float(y) + 0.5)
        arc_km = alpha * cross_section.PLANET_RADIUS_KM
        if 55.0 <= arc_km <= 105.0:
            assert depth >= 420.0 - 15.0


def test_zero_thickness_ribbon_row_still_advances_horizontal_run():
    """Regression (#1275 review): a zero-volume row must advance h_cum rather than stall."""
    frame = cross_section._build_section_frame(0.0, 0, 1100, 611, 700.0, line=1)
    ribbon = _make_ribbon(
        [1, 1, 1], [2, 1, 0], [100_000.0, 100_000.0, 100_000.0],
        dip_shallow_deg=45.0, dip_deep_deg=45.0, hm_m=[50_000.0, 0.0, 50_000.0],
    )
    segs = cross_section._ribbon_section_segments(
        _slab_test_world([_straight_front_along_azimuth(0.0)], ribbon), frame,
    )
    assert len(segs) == 2
    step = 100.0 * math.cos(math.radians(45.0))
    assert segs[0].arc_end_km == pytest.approx(step, abs=0.5)
    assert segs[1].arc_start_km == pytest.approx(2.0 * step, abs=0.5)


def test_strike_parallel_strip_subdivides_along_curved_arc():
    """A 1,250 km strike-parallel strip must follow the curved depth arc (no ~18 px chord sag)."""
    frame = cross_section._build_section_frame(0.0, 0, 1100, 611, 350.0, line=1)
    seg = cross_section._RibbonSectionSegment(
        front_id=1, arc_start_km=-625.0, arc_end_km=625.0,
        z_top_km=100.0, z_bot_km=150.0, elev_offset_km=0.0, h_perp_km=50.0,
        dip_app_rad=0.0, cos_theta=0.0,
        is_flat=False, is_strike_parallel=True,
    )
    poly = cross_section._subdivided_slab_polygon(seg, frame, max_step_km=100.0)
    assert len(poly) >= 28  # >= 14 top + 14 bottom vertices
    mid_top = poly[len(poly) // 4]
    _, expected_mid_y = cross_section._project_arc_depth(frame, 0.0, 100.0)
    assert mid_top[1] == pytest.approx(expected_mid_y, abs=0.5)


def test_ribbon_dip_direction_symmetry_and_multi_front_slicing():
    frame = cross_section._build_section_frame(0.0, 0, 1100, 611, 700.0, line=1)
    front_a = _straight_front_along_azimuth(0.0, attached_side=1)
    front_b = _straight_front_along_azimuth(0.0, attached_side=2)
    front_b.front_id = 2
    ribbon_interleaved = _make_ribbon(
        [1, 2, 1, 2], [1, 1, 0, 0], [100_000.0, 150_000.0, 100_000.0, 150_000.0],
        dip_shallow_deg=45.0, dip_deep_deg=45.0,
    )
    segs_a = cross_section._ribbon_section_segments(_slab_test_world([front_a], ribbon_interleaved), frame)
    segs_b = cross_section._ribbon_section_segments(_slab_test_world([front_b], ribbon_interleaved), frame)
    assert len(segs_a) == 2 and all(s.front_id == 1 for s in segs_a)
    assert len(segs_b) == 2 and all(s.front_id == 2 for s in segs_b)
    # Flipping attached_side mirrors the slab dip sign across the trench.
    assert segs_a[-1].arc_end_km > 0.0
    assert segs_b[-1].arc_end_km < 0.0


def test_front_trace_uses_dual_plate_frames_and_intersects_multiple_crossings():
    from app import geometry as geo_mod

    rot_a = _rotation_frame([0.0, 0.0, 1.0], 0.2)
    rot_b = _rotation_frame([0.0, 0.0, 1.0], -0.2)
    # Local points rotate into the same world-frame front along the z-meridian at x=1, y=0.
    zs = np.linspace(-0.08, 0.08, 9)
    world_pts = np.asarray([_unit_vec([1.0, 0.0, z]) for z in zs])
    local_a = geo_mod.to_local(rot_a, world_pts)
    local_b = geo_mod.to_local(rot_b, world_pts)
    front_dual = _make_front(1, local_a, local_b, [0.0, 1.0, 0.0], length_m=1_000_000.0)
    front_world = _make_front(1, world_pts, world_pts, [0.0, 1.0, 0.0], length_m=1_000_000.0)
    info_dual = cross_section._front_trace_world(front_dual, _make_plate(1, rot_a), _make_plate(2, rot_b), 0.02)
    info_world = cross_section._front_trace_world(front_world, _make_plate(1), _make_plate(2), 0.02)
    assert info_dual is not None and info_world is not None
    np.testing.assert_allclose(info_dual[0], info_world[0], atol=1e-10)

    # Curved front crossing plane z=0 twice renders both distinct crossings deterministically.
    frame = cross_section._build_section_frame(0.0, 0, 1100, 611, 700.0, line=1)
    ys = np.linspace(-0.15, 0.15, 31)
    curved = np.asarray([_unit_vec([1.0, y, 0.05 * (1.0 - (y / 0.08) ** 2)]) for y in ys])
    crossings = cross_section._intersect_trace_with_plane(curved, frame, 0.01)
    assert len(crossings) == 2


def test_trace_intersection_off_plane_inclusion_and_exclusion():
    frame = cross_section._build_section_frame(0.0, 0, 1100, 611, 700.0, line=1)
    spacing = 0.02
    near = np.asarray([_unit_vec([1.0, 0.0, 0.8 * spacing])])
    far = np.asarray([_unit_vec([1.0, 0.0, 1.2 * spacing])])
    assert len(cross_section._intersect_trace_with_plane(near, frame, spacing)) == 1
    assert len(cross_section._intersect_trace_with_plane(far, frame, spacing)) == 0
    # Finite trace ending > 1 spacing short of plane is excluded.
    short_trace = np.asarray([_unit_vec([1.0, 0.0, z]) for z in np.linspace(1.2 * spacing, 3.0 * spacing, 5)])
    assert len(cross_section._intersect_trace_with_plane(short_trace, frame, spacing)) == 0


def test_flat_slab_hatch_and_trench_elevation_datum(monkeypatch):
    _mock_flat_ocean(monkeypatch, elev_m=-6000.0)
    front = _straight_front_along_azimuth(0.0, half_span_km=600.0)
    ribbon = _make_ribbon(
        [1, 1], [1, 0], [300_000.0, 300_000.0],
        dip_shallow_deg=35.0, dip_deep_deg=60.0, plateau_m=4000.0, arc_m=0.0,
    )
    world = _slab_test_world([front], ribbon, sea_level_m=0.0)
    frame = cross_section._build_section_frame(0.0, 0, 1100, 611, 350.0, line=1)
    segs = cross_section._ribbon_section_segments(world, frame)
    assert segs[0].is_flat is True
    assert math.degrees(segs[0].dip_app_rad) == pytest.approx(10.0, abs=1e-6)
    assert segs[0].elev_offset_km == pytest.approx(-6.0, abs=1e-6)

    b64, _ = cross_section.render_png_base64(world, 0.0, 0, 1100, 611, depth_km=350.0, show_slabs=True)
    pixels = np.asarray(Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGB"))
    assert np.any(np.all(pixels == cross_section.SLAB_FLAT_FILL, axis=-1))
    # 1-px diagonal hatch lines are box-filter antialiased with SLAB_FLAT_FILL at 3x supersampling.
    hatch_like = (
        (pixels[..., 0] > cross_section.SLAB_FLAT_FILL[0] + 25)
        & (pixels[..., 1] > cross_section.SLAB_FLAT_FILL[1] + 15)
        & (pixels[..., 2] > cross_section.SLAB_FLAT_FILL[2] + 8)
        & (pixels[..., 0] <= cross_section.SLAB_FLAT_HATCH[0])
        & (pixels[..., 2] <= cross_section.SLAB_FLAT_HATCH[2])
    )
    assert np.any(hatch_like)


def test_attached_slab_meets_radial_column_at_30_deg_within_1px(monkeypatch):
    _mock_flat_ocean(monkeypatch, elev_m=0.0)
    alpha = math.radians(30.0)
    center = (math.cos(alpha), math.sin(alpha), 0.0)
    front = _straight_front_along_azimuth(0.0, center_xyz=center, half_span_km=600.0)
    ribbon = _make_ribbon([1], [0], [600_000.0], dip_shallow_deg=45.0, dip_deep_deg=45.0, hm_m=80_000.0)
    world = _slab_test_world([front], ribbon)
    b64, _ = cross_section.render_png_base64(world, 0.0, 0, 1100, 611, depth_km=2890.0, show_slabs=True)
    img = Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGB")
    frame = cross_section._build_section_frame(0.0, 0, 1100, 611, 2890.0, line=1)
    # Sample just below the trench anchor at (alpha, 20 km).
    tx, ty = cross_section._project_arc_depth(frame, alpha, 20.0)
    nearby = [
        img.getpixel((round(tx) + dx, round(ty) + dy))
        for dx in (-1, 0, 1)
        for dy in (-1, 0, 1)
    ]
    # Slab inherits its originating plate's (#1, since attached_side stores plate_id=1) tint (#1318).
    expected_slab_crust = cross_section._plate_shade_tint(cross_section.CRUST_OCEANIC, 1)
    expected_slab_body = cross_section._plate_shade_tint(cross_section.SLAB_ATTACHED_FILL, 1)
    assert expected_slab_crust in nearby or expected_slab_body in nearby


def test_inventory_parcels_corridor_shading_monotonic_and_size_cap():
    from app import slabs as slabs_mod

    frame = cross_section._build_section_frame(0.0, 0, 1100, 611, 2890.0, line=1)
    r_km = cross_section.PLANET_RADIUS_KM
    pos = np.asarray([
        _unit_vec([1.0, 0.0, 0.0]),                  # 800 km, in corridor
        _unit_vec([1.0, 0.05, 0.0]),                 # 1,700 km, in corridor
        _unit_vec([1.0, -0.05, 0.0]),                # 2,700 km, in corridor
        _unit_vec([1.0, 0.0, 240.0 / r_km]),         # 240 km off-plane, included
        _unit_vec([1.0, 0.0, 300.0 / r_km]),         # 300 km off-plane, excluded
        _unit_vec([1.0, 0.0, 0.0]),                  # huge volume -> capped
    ])
    inv = slabs_mod.SlabInventory(
        position=pos,
        depth_m=np.asarray([800_000.0, 1_700_000.0, 2_700_000.0, 1_000_000.0, 1_000_000.0, 1_500_000.0]),
        volume_m3=np.asarray([1e16, 1e16, 1e16, 1e16, 1e16, 1e22]),
        load_n=np.zeros(6),
        age_years=np.zeros(6),
        placed_years=np.zeros(6),
        placed_depth_m=np.zeros(6),
        origin=np.zeros(6, dtype=np.int8),
        front_id=np.full(6, -1, dtype=np.int64),
    )
    projected = cross_section._project_inventory_parcels(_slab_test_world([], slabs_mod.SlabRibbon(), inv), frame)
    assert len(projected) == 5  # 300 km off-plane excluded
    by_depth = sorted((p for p in projected if p.volume_m3 == 1e16 and abs(p.perp_km) < 1.0), key=lambda p: p.depth_km)
    assert len(by_depth) == 3
    # Shading darkens monotonically from 800 -> 1,700 -> 2,700 km.
    assert by_depth[0].color[0] > by_depth[1].color[0] > by_depth[2].color[0]
    # Huge-volume cap holds strictly.
    huge = max(projected, key=lambda p: p.volume_m3)
    assert huge.rx_px <= 0.08 * frame.width + 1e-6
    assert huge.ry_px <= 0.12 * frame.height + 1e-6

    # True perpendicular distance at depth: 200 km true off-plane at CMB (~366 km surface arc) is included.
    r_cmb = r_km - 2890.0
    cmb_inv = slabs_mod.SlabInventory(
        position=np.asarray([
            _unit_vec([1.0, 0.0, 200.0 / r_cmb]),
            _unit_vec([1.0, 0.0, 280.0 / r_cmb]),
        ]),
        depth_m=np.asarray([2_890_000.0, 2_890_000.0]),
        volume_m3=np.asarray([1e16, 1e16]),
        load_n=np.zeros(2),
        age_years=np.zeros(2),
        placed_years=np.zeros(2),
        placed_depth_m=np.zeros(2),
        origin=np.zeros(2, dtype=np.int8),
        front_id=np.full(2, -1, dtype=np.int64),
    )
    cmb_proj = cross_section._project_inventory_parcels(_slab_test_world([], slabs_mod.SlabRibbon(), cmb_inv), frame)
    assert len(cmb_proj) == 1


def test_show_slabs_false_exact_zero_pixel_parity_across_depths(monkeypatch):
    from app import slabs as slabs_mod

    _mock_flat_ocean(monkeypatch, elev_m=0.0)
    front = _straight_front_along_azimuth(0.0, half_span_km=600.0)
    ribbon = _make_ribbon([1, 1], [1, 0], [300_000.0, 300_000.0], dip_shallow_deg=40.0, dip_deep_deg=60.0)
    inv = slabs_mod.SlabInventory(
        position=np.asarray([[1.0, 0.0, 0.0], [1.0, 0.02, 0.0]]),
        depth_m=np.asarray([900_000.0, 2_200_000.0]),
        volume_m3=np.asarray([5e16, 5e16]),
        load_n=np.zeros(2),
        age_years=np.zeros(2),
        placed_years=np.zeros(2),
        placed_depth_m=np.zeros(2),
        origin=np.zeros(2, dtype=np.int8),
        front_id=np.full(2, -1, dtype=np.int64),
    )
    with_slabs = _slab_test_world([front], ribbon, inv)
    without_slabs = _slab_test_world([front], slabs_mod.SlabRibbon(), slabs_mod.SlabInventory())
    for depth_km in (350.0, 1000.0, 2890.0):
        b64_off, meta_off = cross_section.render_png_base64(with_slabs, 0.0, 0, 800, 450, depth_km=depth_km, show_slabs=False)
        b64_empty, _ = cross_section.render_png_base64(without_slabs, 0.0, 0, 800, 450, depth_km=depth_km, show_slabs=True)
        arr_off = np.asarray(Image.open(io.BytesIO(base64.b64decode(b64_off))).convert("RGB"))
        arr_empty = np.asarray(Image.open(io.BytesIO(base64.b64decode(b64_empty))).convert("RGB"))
        assert meta_off["show_slabs"] is False
        assert np.array_equal(arr_off, arr_empty)


def test_cross_section_interior_depths_and_geometry_scale_with_planet_radius():
    earth = cross_section._build_section_frame(0.0, 0, 800, 450, 350.0, line=1)
    large = cross_section._build_section_frame(
        0.0, 0, 800, 450, 700.0, line=1, planet_radius_km=2.0 * cross_section.PLANET_RADIUS_KM,
    )
    assert large.planet_radius_km == pytest.approx(2.0 * cross_section.PLANET_RADIUS_KM)
    assert large.transition_depth_km == pytest.approx(2.0 * cross_section.TRANSITION_ZONE_DEPTH_KM)
    assert large.max_depth_km == pytest.approx(2.0 * cross_section.MAX_DEPTH_KM)
    # Arc length scales with radius, keeping the same angular wedge at every planet size.
    assert large.half_arc_angle == pytest.approx(earth.half_arc_angle)
    clamped, u, arc_length, ve = cross_section.section_geometry_params(
        2.0 * cross_section.MAX_DEPTH_KM, planet_radius_km=2.0 * cross_section.PLANET_RADIUS_KM,
    )
    assert clamped == pytest.approx(2.0 * cross_section.MAX_DEPTH_KM)
    assert u == 1.0 and arc_length == pytest.approx(2.0 * cross_section.MAX_ARC_LENGTH_KM) and ve == 1.0
    # An Earth-scale depth on a 2 R planet clamps to the scaled minimum, not to the Earth minimum.
    assert cross_section.section_geometry_params(
        50.0, planet_radius_km=2.0 * cross_section.PLANET_RADIUS_KM,
    )[0] == pytest.approx(2.0 * cross_section.MIN_DEPTH_KM)
    # Projection of a fixed angular arc scales with the world radius.
    earth_x, _ = cross_section._project_arc_depth(earth, 0.1, 0.0)
    large_x, _ = cross_section._project_arc_depth(large, 0.1, 0.0)
    assert large_x - large.width / 2.0 == pytest.approx(
        2.0 * (earth_x - earth.width / 2.0) * (large.horizontal_scale / earth.horizontal_scale)
    )


def test_small_planet_cross_section_wedge_stays_monotonic_past_cmb_zoom():
    small_radius = 0.4 * cross_section.PLANET_RADIUS_KM
    frame = cross_section._build_section_frame(
        0.0, 0, 800, 450, cross_section.MAX_DEPTH_KM * 0.4, line=1, planet_radius_km=small_radius,
    )
    assert frame.half_arc_angle < 0.5 * np.pi
    angles = np.linspace(-frame.half_arc_angle, frame.half_arc_angle, 21)
    xs = [cross_section._project_arc_depth(frame, float(angle), frame.depth_km)[0] for angle in angles]
    assert np.all(np.diff(xs) > 0.0)


def test_asthenosphere_and_lower_mantle_are_red_hot():
    """Issue #1318: asthenosphere and lower mantle use red-hot colors contrasting with slabs."""
    r, g, b = cross_section.ASTHENOSPHERE
    assert r > g + 80 and r > b + 80
    lr, lg, lb = cross_section.LOWER_MANTLE_FILL
    assert lr > lg + 50 and lr > lb + 50


def test_plate_shade_tint_neutral_at_zero_and_distinct_for_neighbors():
    """Issue #1318: adjacent plates get distinct shades so boundaries stand out."""
    base = cross_section.CRUST_OCEANIC
    assert cross_section._plate_shade_tint(base, 0) == base
    assert cross_section._plate_shade_tint(base, 1) != cross_section._plate_shade_tint(base, 2)
    assert cross_section._plate_shade_tint(base, 1) != base


@pytest.mark.parametrize(
    ("type_a", "type_b", "attached_side", "expected_upper_cont"),
    [
        ("oceanic", "oceanic", 1, False),
        ("oceanic", "continental", 1, True),
        ("continental", "oceanic", 2, True),
        ("continental", "oceanic", 1, False),
    ],
)
def test_unstored_deep_dip_uses_upper_plate_fallback_angle(
    monkeypatch, type_a, type_b, attached_side, expected_upper_cont,
):
    """Issue #1315: attached_side is a plate_id (not 0/1); fallback dip comes from the upper plate."""
    from app import slabs as slabs_mod

    _mock_flat_ocean(monkeypatch, elev_m=0.0)
    plate_a = _make_plate(1)
    plate_b = _make_plate(2)
    plate_a.crust_type = type_a
    plate_b.crust_type = type_b
    front = _straight_front_along_azimuth(0.0, center_xyz=(1.0, 0.0, 0.0), half_span_km=600.0)
    front.attached_side = attached_side
    # Two segments (youngest-first descending window) so the older row starts below 125 km with dip_deep_rad=nan.
    ribbon = _make_ribbon(
        [1, 1], [1, 0], [300_000.0, 300_000.0],
        dip_shallow_deg=30.0, dip_deep_deg=float("nan"), hm_m=80_000.0,
    )
    world = _slab_test_world([front], ribbon, plates=[plate_a, plate_b])
    frame = cross_section._build_section_frame(0.0, 0, 1100, 611, 660.0, line=1)
    segs = cross_section._ribbon_section_segments(world, frame)
    deep_segs = [s for s in segs if s.z_top_km >= 120.0]
    assert deep_segs
    expected_deep_deg = math.degrees(slabs_mod.compute_dips_rad(expected_upper_cont)[1])
    assert math.degrees(deep_segs[0].dip_app_rad) == pytest.approx(expected_deep_deg, abs=1.0)
    assert deep_segs[0].source_plate_id == attached_side


def test_cmb_zoom_isometric_backing_and_volcano_render_cleanly(monkeypatch):
    """Issue #1318 review: 2,890 km CMB zoom renders without folding side face or crashing."""
    _mock_flat_ocean(monkeypatch, elev_m=-1000.0)
    world = _slab_test_world([], _make_ribbon([], [], []))
    b64, _ = cross_section.render_png_base64(world, 0.0, 0, 800, 500, depth_km=2890.0, show_boundaries=True)
    img = Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGB")
    assert img.size == (800, 500)
    # 320x180 compact thumbnail must also render cleanly.
    b64_small, _ = cross_section.render_png_base64(world, 0.0, 0, 320, 180, depth_km=2890.0, show_boundaries=True)
    img_small = Image.open(io.BytesIO(base64.b64decode(b64_small))).convert("RGB")
    assert img_small.size == (320, 180)
