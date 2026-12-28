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
    world.mantle_plumes = [_live_head([0., 0., 1.])]
    before = _saved_fields(world)
    empty = ex.explore(world, "slab", -1)
    assert empty["counts"]["slab"] == 0
    assert empty["kind"] == "free" and empty["slabs"] == []
    result = ex.explore(world, "plume", 79)
    assert result["index"] == 0
    assert result["plumes"] == [dict(position=result["position"], kind="head", id=result["id"])]
    assert result["footprint_km"] > 0
    assert len(result["surface"]) == len(result["base"]) == 121
    json.dumps(result, allow_nan=False)
    assert _saved_fields(world) == before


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
    slab, = ex._crossings(world, frame, catalog, surface, surface + 7)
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
    slab, = ex._crossings(world, frame, catalog, surface, surface)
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
    assert ex._front_site(sliding, by_id, .001, 6371).slip == pytest.approx(.6371)
    world = SimpleNamespace(faults=None)
    assert not list(ex._fault_sites(world, by_id))
    fault = SimpleNamespace(active=True, boundary=False, plate_id=1, fault_id=7,
                            world_polyline=sliding.side_a_points, kind="normal", dip_deg=52)
    world.faults = [fault]
    site, = ex._fault_sites(world, by_id)
    assert site.number == 7 and site.dip == 52
    fault.boundary = True
    assert not list(ex._fault_sites(world, by_id))
