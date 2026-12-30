"""Geometry, navigation and read-only guarantees for the focused cut (#1318)."""
from dataclasses import replace
import io
import json
from types import SimpleNamespace
import zipfile

import numpy as np
import pytest

from app import contact_fronts, persistence, section_explorer as ex
from app.world import generate_world
from unit_tests.test_cross_section import _live_head, _make_plate, _make_ribbon


def _saved_fields(world):
    with zipfile.ZipFile(io.BytesIO(persistence.save_world_bytes(world))) as archive:
        return {key: archive.read(key) for key in archive.namelist()}


def test_unclassified_world_and_polar_plume_are_read_only():
    world = generate_world(3, num_plates=8, climate_density=0.5, fluid_density=0.5)
    world.contact_fronts = []
    world.mantle_plumes = [replace(_live_head([0., 0., 1.]), oceanic_host=True)]
    before = _saved_fields(world)
    empty = ex.explore(world, "slab", -1)
    assert empty["counts"]["slab"] == 0
    assert empty["kind"] == "free" and empty["slabs"] == []
    result = ex.explore(world, "plume", 79)
    assert result["index"] == 0
    assert result["plumes"] == [dict(position=result["position"], kind="head", id=result["id"])]
    assert result["footprint_km"] > 0
    assert len(result["surface"]) == len(result["base"]) == 121
    custom = ex.explore(world, "plume", 79, ex.custom_site(-179.98, 68, 140))
    assert custom["kind"] == "custom" and custom["pair"] is None and custom["lower"] is None
    assert custom["category"] == "plume" and custom["index"] == 0
    assert custom["counts"] == result["counts"] and custom["radius_km"] == ex.planet.radius_km(world)
    assert custom["position"] == [-179.98, 68] and custom["bearing"] == 140
    assert custom["surface"] != result["surface"]
    json.dumps(custom, allow_nan=False)
    json.dumps(result, allow_nan=False)
    assert _saved_fields(world) == before


@pytest.mark.parametrize("host", [True, False, None])
def test_head_radius_uses_emplacement_host(host):
    plume = replace(_live_head([1., 0., 0.]), oceanic_host=host, head_volume_m3=1e15)
    world = SimpleNamespace(mantle_plumes=[plume], elapsed_years=1e6)
    site, = ex._plume_sites(world)
    if host is None:
        assert site.footprint is None
    else:
        expected = ex.plumes._stage_kernel(plume, "head", host)[0] / 1000
        assert site.footprint == pytest.approx(expected)


def test_missing_data_and_stage_boundaries():
    with pytest.raises(ValueError, match="no active"):
        ex.explore(SimpleNamespace(plates=[]), "auto", 0)
    world = SimpleNamespace(elapsed_years=0.)
    assert not list(ex._plume_sites(world))
    plume = _live_head([1., 0., 0.])
    world.mantle_plumes = [plume]
    world.elapsed_years = plume.head_end_years
    site, = ex._plume_sites(world)
    assert site.kind == "tail" and site.footprint is None
    world.elapsed_years = plume.tail_end_years
    assert not list(ex._plume_sites(world))


def test_marker_only_vent_is_visible_but_never_active():
    world = SimpleNamespace(plates=[], node_density=1., elapsed_years=0.)
    fields = {
        "is_volcano": np.array([False, True, False]),
        "volcano_marker": np.array([True, True, False]),
        "volcano_active_years_remaining": np.ones(3),
    }
    catalog, active = ex._catalog(world, np.eye(3), fields)
    assert sorted(catalog.vents) == [0, 1]
    np.testing.assert_array_equal(active, [False, True, False])


def test_wrap_grouping_and_activity_preference():
    xyz = np.array([[1., 0., 0.], [1., 0., 0.], [0., 1., 0.]])
    active = np.array([False, True, False])
    ids = ex._vent_indices(xyz, np.ones(3, dtype=bool), active, 6371, [])
    assert sorted(ids) == [1, 2]
    catalog = ex.Catalog([], [], [], [], ids, [])
    counts, category, index, site = catalog.choose("auto", -1, xyz, active, 6371)
    assert counts["volcano"] == 2 and category == "volcano" and index == 1
    assert site.context is None and site.active == active[ids[1]]


def _front():
    trace = np.array([[1., 0., z] for z in (-.1, 0., .1)])
    trace /= np.linalg.norm(trace, axis=1)[:, None]
    return contact_fronts.ContactFront(1, (1, 2), trace, trace, np.array([0., 1., 0.]),
                                       1e6, boundary_class="convergent", attached_side=1)


def _plates():
    by_id = {i: _make_plate(i) for i in (1, 2)}
    for plate in by_id.values():
        plate.omega = np.zeros(3)
        plate.crust_type = "oceanic"
    return by_id


def test_lower_plate_must_be_recorded_and_live():
    front = _front()
    by_id = _plates()

    def chosen(**kwargs):
        return ex._front_site(replace(front, **kwargs), by_id, .001, 6371)

    assert chosen(inactive_since_years=0.) is None
    assert chosen(attached_side=-1).lower is None
    assert chosen(boundary_class="transform").lower == 1
    assert chosen(boundary_class="transform", attached_side=-1).lower is None
    assert chosen(attached_side=-1, polarity=SimpleNamespace(lower_plate_id=2)).lower == 2
    assert chosen().right @ chosen(attached_side=2).right == pytest.approx(-1)
    assert front.attached_side == 1


@pytest.mark.parametrize("angle", [0, 45, 180])
def test_projected_slab_dip_datum_and_scale(angle):
    by_id = _plates()
    front = ex._front_site(_front(), by_id, .001, 4000)
    cut = replace(front, right=np.array([0., np.cos(np.radians(angle)), np.sin(np.radians(angle))]))
    frame = ex._cut(cut, 4000)
    assert frame.planet_radius_km * frame.half_arc_angle == pytest.approx(300)
    assert frame.ve == 1
    rows = _make_ribbon([1], [0], [100000.])
    world = SimpleNamespace(plates=list(by_id.values()), slab_ribbons=rows)
    surface = np.full_like(ex.DISTANCE, 3.)
    catalog = ex.Catalog([front], [front], [], [], np.array([]), [])
    fields = {"plate_id": np.array([1]), "crustal_thickness_m": np.array([7000.])}
    slab, = ex._crossings(world, frame, catalog, surface, ex.cKDTree([front.center]), fields)
    assert slab["top"][0] == [0, 3]
    x, z = slab["top"][-1]
    assert (z - 3) / x == pytest.approx(np.cos(np.radians(angle)), abs=.02)
    # Apparent thickness changes, but true dip-plane thickness is invariant.
    bx, bz = slab["base"][0]
    assert np.hypot(bx * np.cos(np.radians(angle)), bz - 3) == pytest.approx(57, abs=.002)
    assert slab["crust_fraction"] == pytest.approx(7 / 57, abs=.0001)


def test_offscreen_slow_trench_agrees_with_overview(monkeypatch):
    by_id = _plates()
    front = replace(_front(), boundary_class="transform")
    world = SimpleNamespace(plates=list(by_id.values()), contact_fronts=[front], node_density=4., elapsed_years=0.,
                            slab_ribbons=_make_ribbon([1], [0], [220000.]), sea_level_m=1000.)
    xyz = np.array([[1., 0., 0.]])
    fields = {k: np.zeros(1) for k in ("is_volcano", "volcano_marker", "volcano_active_years_remaining")}
    catalog, _ = ex._catalog(world, xyz, fields)
    site, = catalog.sinking
    assert site.kind == "transform" and not catalog.settings
    angle = 320 / 6371
    cut = replace(site, center=np.array([np.cos(angle), np.sin(angle), 0.]),
                  right=np.array([-np.sin(angle), np.cos(angle), 0.]))
    frame = ex._cut(cut, 6371)

    def sample(_world, points):
        return {"elevation": np.full(len(points), -5000.),
                "crustal_thickness_m": np.zeros(len(points))}, None, None

    monkeypatch.setattr(ex.cs, "_sample_fields", sample)
    surface = np.zeros_like(ex.DISTANCE)
    fields = {"plate_id": np.array([1]), "crustal_thickness_m": np.zeros(1)}
    slab, = ex._crossings(world, frame, catalog, surface, ex.cKDTree(xyz), fields)
    segment = ex.cs._ribbon_section_segments(world, frame)[0]
    assert segment.front_id == slab["front"]
    assert slab["top"][0] == [-320., 6.]
    assert slab["top"][-1][0] > -300
    assert np.linalg.norm(np.subtract(slab["base"][0], slab["top"][0])) == pytest.approx(segment.h_perp_km, abs=.002)


def test_volcano_near_end_of_long_front_uses_trace_and_local_normal():
    site = ex._front_site(_front(), _plates(), .001, 6371)
    xyz = site.trace[-1:]
    active = np.array([True])
    ids = ex._vent_indices(xyz, active, active, 6371, [site])
    catalog = ex.Catalog([site], [site], [], [], ids, [site])
    _, _, _, vent = catalog.choose("volcano", 0, xyz, active, 6371)
    assert np.linalg.norm(vent.center - site.center) * 6371 > ex.CONTEXT_KM
    assert vent.context == site.kind and vent.context_id == site.number
    assert vent.right @ site.right == pytest.approx(1.)


def test_slip_sign_and_fault_eligibility():
    by_id = _plates()
    by_id[1].omega[1] = -1e-9
    sliding = replace(_front(), attached_side=-1, boundary_class="transform")
    site = ex._front_site(sliding, by_id, .001, 6371)
    cut = ex._supported_cut(site, 6371, ex.cKDTree(site.trace), np.ones(3), by_id)
    assert cut.slip == pytest.approx(.6371)
    world = SimpleNamespace(faults=None)
    assert not list(ex._fault_sites(world, by_id))
    fault = SimpleNamespace(active=True, boundary=False, plate_id=1, fault_id=7,
                            world_polyline=sliding.side_a_points, kind="normal", dip_deg=52)
    world.faults = [fault]
    site, = ex._fault_sites(world, by_id)
    assert site.number == 7 and site.dip == 52
    fault.boundary = True
    assert not list(ex._fault_sites(world, by_id))


def test_near_parallel_cut_cannot_see_past_either_strike_end():
    # The trench is outside B. Its underside would project back into the
    # window but the closest end of this short contact is still beyond B.
    site = ex._front_site(_front(), _plates(), .001, 6371)
    frame = ex._cut(site, 6371)
    for sign in (-1, 1):
        angle = sign * 514 / 6371
        hit = np.array([np.cos(angle), np.sin(angle), 0.])
        tangent = np.array([-np.sin(angle), np.cos(angle), 0.])
        normal = .1 * tangent + np.sqrt(.99) * np.array([0., 0., 1.])
        strike = np.cross(hit, normal)
        trace = np.array([hit + a * strike for a in [-.01, 0., .01]])
        short = replace(site, center=hit, right=normal, trace=trace, strike_extent=(hit, strike, -.01, .01))
        lo, hi = ex._strike_window(frame, short, hit, sign * 514., tangent)
        assert lo > hi


def test_incoming_crust_excludes_overriding_plate_and_missing_source():
    xyz = np.array([[1., 0., 0.], [1., .01, 0.], [1., .005, 0.]])
    tree = ex.cKDTree(xyz)
    fields = {"plate_id": np.array([2, 1, 1]), "crustal_thickness_m": np.array([75000., 10000., 12000.])}
    for thickness in (75000., 4000.):
        fields["crustal_thickness_m"][0] = thickness
        assert ex._incoming_crust(tree, fields, 1, xyz[0], 6371) == 11.
        assert ex._incoming_crust(tree, fields, 3, xyz[0], 6371) is None


def test_prefer_supported_crossing_when_midpoint_misses_second_plate():
    by_id = _plates()
    front = ex._front_site(_front(), by_id, .001, 6371)
    # Only the last vertex on this bent trace actually separates the pair.
    trace = front.trace.copy()
    trace[1] = np.array([np.cos(.05), -np.sin(.05), 0.])
    site = replace(front, trace=trace, center=trace[1])
    xyz = np.repeat(trace, 2, axis=0)
    xyz[:, 1] += np.tile([-.02, .02], len(trace))
    owners = np.array([1, 1, 1, 1, 1, 2])
    cut = ex._supported_cut(site, 6371, ex.cKDTree(xyz), owners, by_id)
    np.testing.assert_allclose(cut.center, trace[2])


@pytest.mark.parametrize("end", [0, 2])
def test_supported_normal_cut_at_a_bent_end_keeps_both_faces(end):
    by_id = _plates()
    front = ex._front_site(_front(), by_id, .001, 6371)
    trace = np.array([[1., -.02, -.08], [1., 0., 0.], [1., -.02, .08]])
    trace /= np.linalg.norm(trace, axis=1)[:, None]
    site = replace(front, trace=trace)
    xyz = np.repeat(trace, 2, axis=0)
    xyz[:, 1] += np.tile([-.015, .015], len(trace))
    owners = np.ones(6)
    owners[end * 2 + 1] = 2
    tree = ex.cKDTree(xyz)
    cut = ex._supported_cut(site, 6371, tree, owners, by_id)
    np.testing.assert_allclose(cut.center, trace[end])
    frame = ex._cut(cut, 6371)
    world = SimpleNamespace(plates=list(by_id.values()), slab_ribbons=_make_ribbon([1], [0], [120000.]))
    catalog = ex.Catalog([site], [site], [], [], np.array([]), [])
    fields = {"plate_id": owners, "crustal_thickness_m": np.ones(6) * 7000}
    slab, = ex._crossings(world, frame, catalog, np.zeros_like(ex.DISTANCE), tree, fields)
    assert slab["window"][0] < slab["base"][0][0] < 0
    assert 0 < slab["top"][-1][0] < slab["window"][1]


def test_map_traces_and_terrain_share_the_section_frame(monkeypatch):
    front = ex._front_site(_front(), _plates(), .001, 6371)
    frame = ex._cut(front, 6371)
    # North is up and B is right in this equatorial cut.
    x, y = np.array([-70., 50.]), np.array([80., 130.])
    trace = ex.geometry.latlon_to_xyz(y / 6371, x / 6371)
    selected = replace(front, trace=trace)
    fault = replace(front, kind="fault", trace=trace[::-1])
    catalog = ex.Catalog([selected], [], [], [fault], np.array([]), [])
    local, lines = ex._map_lines(frame, catalog, selected)
    assert local[0]["selected"] and not local[1]["selected"]
    assert local[0]["points"] == [[-70., -80.], [50., -130.]]
    assert local[1]["kind"] == "fault" and local[1]["points"] == local[0]["points"][::-1]
    np.testing.assert_allclose(lines[0]["points"], np.degrees(np.column_stack([x, y]) / 6371), atol=.001)

    def sample(_world, points):
        lat, lon = ex.geometry.xyz_to_latlon(points)
        assert lat[0] > 0 > lat[-1] and lon[0] < 0 < lon[-1]
        zeros = np.zeros(len(points))
        fields = {"elevation": (lon + lat) * 6371, "crustal_thickness_m": zeros,
                  "mantle_lithosphere_thickness_m": zeros, "plate_id": zeros}
        return fields, None, None

    monkeypatch.setattr(ex.cs, "_sample_fields", sample)
    _, surface, *_ = ex._terrain(SimpleNamespace(sea_level_m=0.), frame)
    np.testing.assert_allclose(surface, -ex.DISTANCE / 1000, atol=1e-10)


@pytest.mark.parametrize("lat", [90, -90, 0, 45])
def test_custom_cut_bearing(lat):
    site = ex.custom_site(180, lat, 315)
    assert np.linalg.norm(site.right) == pytest.approx(1)
    assert site.center @ site.right == pytest.approx(0)
    assert ex.bearing_deg(site.center, site.right) == pytest.approx(315)


def test_grouped_volcano_keeps_its_own_history_when_plate_rotates_away_from_tail():
    from app.world import World
    from .quad_fixtures import quad_plate

    plate = quad_plate(1, columns=range(2), n=1000, volcano_marker=True, volcano_sources=np.array([2, 1]),
                       is_volcano=np.array([False, True]), volcano_active_years_remaining=np.array([0., 5.]))
    point = plate.all_points_and_elevation()[0][1]
    world = World(seed=0, plates=[plate], elapsed_years=5e6, mantle_plumes=[_live_head(point)])
    plate._fields.pop("elevation", None)
    before = {key: values.copy() for key, values in plate._fields.items()}
    near = ex.explore(world, "volcano", 0)
    assert near["context"] == "tail" and near["active"] and near["counts"]["volcano"] == 1
    plate.rotate(np.diag([-1., -1., 1.]))
    far = ex.explore(world, "volcano", 0)
    assert far["context"] is None and far["position"] != near["position"]
    assert far["provenance"] == near["provenance"] == {"marker": ["continental_arc"], "vent": ["unknown"]}
    assert before.keys() == plate._fields.keys()
    for key in before:
        np.testing.assert_array_equal(before[key], plate._fields[key])
