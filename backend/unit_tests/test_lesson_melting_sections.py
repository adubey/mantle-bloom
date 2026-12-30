"""The melting lesson's site rules and section geometry (#1219), on hand-made sections and slabs."""

import dataclasses
import math

import numpy as np
import pytest

from app import lesson_melting_sections as sections
from app import geometry, plumes, slabs

TRENCH_DEPTH_KM = 5.0
# (crust, mantle lid) in km for an upper plate: a mature ocean floor, and a continent.
OCEAN, CONTINENT = (11.0, 40.0), (35.0, 100.0)


def _ribbon(shallow_deg, deep_deg, lengths_km=(50.0,) * 8, flat_row=None, thickness_km=40.0):
    """Rows youngest first: `window` falls with each row."""
    n = len(lengths_km)
    area = np.full(n, 1.0e10)
    plateau = np.zeros(n)
    if flat_row is not None:
        plateau[flat_row] = slabs.H_FLAT_M + 1.0
    return slabs.SlabRibbon(
        front_id=np.full(n, 1), window=np.arange(n)[::-1], volume_m3=area * thickness_km * 1000.0, area_m2=area,
        age_years=np.full(n, 4e7), load_n=np.zeros(n), plateau_crust_m=plateau, arc_crust_m=np.zeros(n),
        down_dip_length_m=np.array(lengths_km) * 1000.0, dip_shallow_rad=np.full(n, math.radians(shallow_deg)),
        dip_deep_rad=np.full(n, math.radians(deep_deg) if deep_deg is not None else np.nan),
    )


def _profile(window=sections.TRENCH_WINDOW_KM, *, surface=5.0, crust=11.0, lid=40.0, owners=(1, 2)):
    x = np.arange(window[0], window[1] + 1.0, 10.0)
    surface = np.broadcast_to(np.asarray(surface, dtype=float), x.shape).copy()
    base = surface + crust
    return sections.Profile(
        distance_km=x, surface_depth_km=surface, crust_base_depth_km=base,
        plate_base_depth_km=base + np.broadcast_to(np.asarray(lid, dtype=float), x.shape),
        continental=np.zeros(len(x), dtype=bool), plate_id=np.where(x < 0, owners[0], owners[1]),
        covered=np.ones(len(x), dtype=bool),
    )


def _upper(column):
    crust, lid = column
    return _profile(crust=crust, lid=lid)


def _slab(shallow=42.5, deep=68.0, **kwargs):
    return sections.slab_path(_ribbon(shallow, deep, **kwargs), TRENCH_DEPTH_KM)


@pytest.mark.parametrize("shallow,deep,expected_km", [
    (42.5, 68.0, 95.0 / math.tan(math.radians(42.5))),
    (27.5, 48.0, 95.0 / math.tan(math.radians(27.5))),
])
def test_depth_is_measured_below_sea_level(shallow, deep, expected_km):
    slab = _slab(shallow, deep)
    assert slab.depth_km[0] == TRENCH_DEPTH_KM
    assert slab.x_at_depth(100.0) == pytest.approx(expected_km, abs=0.01)


def test_a_trench_floor_at_another_height_moves_the_crossing():
    deeper = sections.slab_path(_ribbon(42.5, 68.0), 8.0)
    assert deeper.x_at_depth(100.0) == pytest.approx(92.0 / math.tan(math.radians(42.5)), abs=0.01)


def test_a_short_slab_has_no_crossing_and_fails():
    slab = _slab(lengths_km=(50.0, 50.0))
    assert slab.x_at_depth(100.0) is None
    assert "does not reach" in sections.check_slab(slab)


def test_a_missing_deep_angle_bends_at_the_ocean_value():
    path = sections.slab_path(_ribbon(42.5, None), TRENCH_DEPTH_KM)
    last = path.segments[-1]
    assert math.degrees(last.dip_deep_eff_rad) == pytest.approx(68.0)


def test_a_changed_stored_angle_is_followed():
    steeper = _slab(50.0, 68.0)
    assert steeper.x_at_depth(100.0) == pytest.approx(95.0 / math.tan(math.radians(50.0)), abs=0.01)
    assert "ocean-floor angle" in sections.check_slab(steeper)


def test_only_a_flat_stretch_above_200_km_counts():
    # Twelve 50 km rows reach well past 400 km depth; row 0 is the shallowest.
    assert sections.check_slab(_slab(lengths_km=(50.0,) * 14, flat_row=12)) is None
    assert "flat" in sections.check_slab(_slab(lengths_km=(50.0,) * 14, flat_row=2))


def test_the_drawn_path_ends_exactly_at_the_deepest_marker():
    # A long last segment jumps from well above 200 km to far below it.
    slab = _slab(lengths_km=(50.0, 50.0, 50.0, 50.0, 180.0))
    x, depth = slab.down_to(sections.MARKER_MAX_DEPTH_KM)
    assert depth[-1] == sections.MARKER_MAX_DEPTH_KM and x[-1] == slab.x_at_depth(sections.MARKER_MAX_DEPTH_KM)
    assert np.all(np.diff(depth) > 0)


def test_no_two_drawn_points_round_to_one():
    path = sections.SlabPath(np.array([0.0, 100.0, 213.99998, 260.0]), np.array([5.0, 90.0, 199.99998, 260.0]), 40.0, [])
    x, depth = path.down_to(sections.MARKER_MAX_DEPTH_KM)
    rounded = np.stack([np.round(x, sections.DECIMALS), np.round(depth, sections.DECIMALS)])
    assert np.all(np.hypot(*np.diff(rounded, axis=1)) > 0)
    assert depth[-1] == sections.MARKER_MAX_DEPTH_KM
    assert np.all(np.isfinite(sections.lower_face(rounded[0], rounded[1], 40.0)))


def test_a_short_path_is_not_extended():
    x, depth = _slab(lengths_km=(50.0,)).down_to(sections.MARKER_MAX_DEPTH_KM)
    assert len(x) == 2 and depth[-1] < sections.MARKER_MAX_DEPTH_KM


@pytest.mark.parametrize("dip_deg", [42.5, 68.0])
def test_the_underside_is_the_full_thickness_across_the_plate(dip_deg):
    along = np.array([0.0, 100.0, 200.0])
    x, depth = along * math.cos(math.radians(dip_deg)), along * math.sin(math.radians(dip_deg))
    under_x, under_depth = sections.lower_face(x, depth, 40.0)
    normal = np.array([-math.sin(math.radians(dip_deg)), math.cos(math.radians(dip_deg))])
    across = np.stack([under_x - x, under_depth - depth], axis=1) @ normal
    np.testing.assert_allclose(across, 40.0)


def test_the_underside_keeps_its_thickness_through_a_bend():
    x, depth = np.array([0.0, 100.0, 140.0]), np.array([5.0, 80.0, 180.0])
    under_x, under_depth = sections.lower_face(x, depth, 30.0)
    for i in (0, 1):
        step = np.array([x[i + 1] - x[i], depth[i + 1] - depth[i]])
        normal = np.array([-step[1], step[0]]) / np.linalg.norm(step)
        for j in (i, i + 1):
            assert float(np.array([under_x[j] - x[j], under_depth[j] - depth[j]]) @ normal) == pytest.approx(30.0)


def test_the_plate_thickness_is_the_mean_lid_plus_the_crust():
    assert _slab(thickness_km=33.0).thickness_km == pytest.approx(33.0)
    with_crust = sections.slab_path(_ribbon(42.5, 68.0, thickness_km=33.0), TRENCH_DEPTH_KM, crust_km=11.0)
    assert with_crust.thickness_km == pytest.approx(44.0)


def test_hot_rock_close_beside_the_plate_is_refused():
    # A plate so steep that the point 20 km above it is only a few kilometres away sideways.
    steep = sections.SlabPath(np.array([0.0, 20.0, 45.0]), np.array([5.0, 100.0, 200.0]), 40.0, [])
    assert "too close" in sections.check_gap(_upper(OCEAN), steep)


def test_a_plume_counts_only_while_its_tail_lasts():
    plume = plumes.MantlePlume(born_years=0.0, head_volume_m3=1e15, head_end_years=2e6,
                               tail_flux_m3_per_yr=1e8, tail_end_years=5e7)
    assert not sections.tail_is_live(plume, 1e6)
    assert sections.tail_is_live(plume, 2e6)
    assert not sections.tail_is_live(plume, 5e7)


def test_the_gap_gate_accepts_ocean_and_rejects_continent():
    assert sections.check_gap(_upper(OCEAN), _slab()) is None
    assert "no room" in sections.check_gap(_upper(CONTINENT), _slab(27.5, 48.0))


def _trench(profile=None, slab=None, closing=5.0):
    return sections.check_trench(profile or _profile(), slab or _slab(), closing, 1, 2)


def test_a_good_trench_passes_and_each_rule_rejects():
    assert _trench() is None
    assert "slowly" in _trench(closing=0.5)
    continental = dataclasses.replace(_profile(), continental=_profile().distance_km > 0)
    assert "ocean crust" in _trench(continental)
    assert "sinking side" in _trench(_profile(owners=(3, 2)))
    assert "upper side" in _trench(_profile(owners=(1, 3)))
    gap = dataclasses.replace(_profile(), covered=_profile().distance_km != 0)
    assert "gap" in _trench(gap)
    assert "thinner" in _trench(_profile(lid=1.0))


def _ridge_profile(left_lid=40.0, right_lid=40.0, axis_lid=8.0):
    x = np.arange(-300.0, 301.0, 10.0)
    side = np.where(x < 0, left_lid, right_lid)
    lid = axis_lid + (side - axis_lid) * np.minimum(np.abs(x) / 200.0, 1.0)
    return _profile(sections.OPEN_WINDOW_KM, surface=3.0, lid=lid)


def test_a_good_ridge_passes_and_each_rule_rejects():
    assert sections.check_ridge(_ridge_profile(), 800.0, 5.0) is None
    assert "short" in sections.check_ridge(_ridge_profile(), 400.0, 5.0)
    flank = dataclasses.replace(_ridge_profile(), continental=_ridge_profile().distance_km > 100)
    assert "ocean crust" in sections.check_ridge(flank, 800.0, 5.0)
    assert "speed" in sections.check_ridge(_ridge_profile(), 800.0, -5.0)
    assert "speed" in sections.check_ridge(_ridge_profile(), 800.0, 25.0)
    assert "both sides" in sections.check_ridge(_ridge_profile(right_lid=8.0), 800.0, 5.0)
    assert "too deep" in sections.check_ridge(_ridge_profile(axis_lid=60.0, left_lid=90.0, right_lid=90.0), 800.0, 5.0)


def _hotspot_profile(peak=3.0, floor=5.0, trail_side=None, crust=11.0, lid=40.0):
    x = np.arange(-300.0, 301.0, 10.0)
    surface = np.where(np.abs(x) <= 60.0, peak, floor)
    if trail_side is not None:
        surface = np.where(np.sign(x) == trail_side, np.minimum(surface, peak), surface)
    return _profile(sections.OPEN_WINDOW_KM, surface=surface, crust=crust, lid=lid)


def test_a_good_hotspot_passes_and_each_rule_rejects():
    assert sections.check_hotspot(_hotspot_profile(), 900.0) is None
    assert "boundary" in sections.check_hotspot(_hotspot_profile(), 600.0)
    ashore = dataclasses.replace(_hotspot_profile(), continental=np.abs(_hotspot_profile().distance_km) <= 20)
    assert "ocean crust" in sections.check_hotspot(ashore, 900.0)
    assert "surface" in sections.check_hotspot(_hotspot_profile(peak=-0.2), 900.0)
    # A trail along the section leaves high ground on one side only.
    assert "both sides" in sections.check_hotspot(_hotspot_profile(trail_side=1), 900.0)
    assert "both sides" in sections.check_hotspot(_hotspot_profile(peak=4.8), 900.0)
    assert "crust too thick" in sections.check_hotspot(_hotspot_profile(crust=31.0), 900.0)
    assert "too deep" in sections.check_hotspot(_hotspot_profile(lid=130.0), 900.0)


def test_heights_are_relative_to_the_models_sea_level():
    class World:
        sea_level_m = 300.0

    assert sections.above_sea_m(World(), np.array([-4700.0]))[0] == -5000.0


def test_ownership_change_finds_the_trench_nearest_the_front():
    profile = _profile(owners=(1, 2))
    assert sections.ownership_change(profile, 1, 2) == -5.0
    assert sections.ownership_change(profile, 2, 1) is None


def test_bearing_and_advance_run_along_a_great_circle():
    centre, east = np.array([1.0, 0.0, 0.0]), np.array([0.0, 1.0, 0.0])
    assert sections.bearing_deg(centre, east) == pytest.approx(90.0)
    point, direction = sections.advance(centre, east, math.pi / 2 * 6371.0, 6371_000.0)
    np.testing.assert_allclose(point, east, atol=1e-12)
    np.testing.assert_allclose(direction, -centre, atol=1e-12)


def test_button_positions_are_percentages_of_the_picture():
    middle = sections.button_position(np.array([1.0, 0.0, 0.0]))
    assert middle == {"x_pct": pytest.approx(50.0, abs=0.01), "y_pct": pytest.approx(50.0, abs=0.01)}
    north = sections.button_position(np.array([0.0, 0.0, 1.0]))
    assert north["x_pct"] == pytest.approx(50.0, abs=0.01) and north["y_pct"] < 5.0
    east = sections.button_position(np.array([0.0, 1.0, 0.0]))
    assert east["x_pct"] > 60.0 and east["y_pct"] == pytest.approx(50.0, abs=0.01)


def _sites(*ids):
    return [{"id": name, "lat_deg": 10.0, "lon_deg": 20.0, "bearing_deg": 359.8, "gates": {"base": 50.0},
             "profile": {"plate_base_depth_km": [54.0, 30.0]}} for name in ids]


@pytest.mark.parametrize(("lat", "lon", "x_pct", "y_pct"), [
    (0, 0, 50.0, 50.0),
    (80, 0, 50.0, 4.6238),
    (-80, 170, 77.6764, 95.3762),
    (45, -170, 10.0878, 19.4801),
    (0, 179, 97.9141, 50.0),
])
def test_button_positions_did_not_move_when_the_projection_became_a_leaf(lat, lon, x_pct, y_pct):
    centre = geometry.latlon_to_xyz(np.radians(lat), np.radians(lon))
    assert sections.button_position(centre) == {"x_pct": x_pct, "y_pct": y_pct}


def test_a_rebuild_is_held_to_the_approved_sites():
    approved = sections.approval_record(1, 60, _sites("ridge-1", "trench-2"))
    same = sections.approval_record(1, 60, _sites("ridge-1", "trench-2"))
    same["sites"][0].update(bearing_deg=0.3, lat_deg=10.005)
    assert sections.approval_differences(approved, same, 6371.0) == []
    assert sections.approval_differences(approved, sections.approval_record(1, 40, _sites("ridge-1", "trench-2")), 6371.0)
    assert "sites" in sections.approval_differences(approved, sections.approval_record(1, 60, _sites("ridge-1")), 6371.0)[0]
    # The last change is a flank that thinned while every gate still passed.
    for change in ({"lat_deg": 10.05}, {"bearing_deg": 2.0}, {"gates": {"base": 52.0}},
                   {"profile": {"plate_base_depth_km": [24.0, 30.0]}}):
        moved = sections.approval_record(1, 60, _sites("ridge-1", "trench-2"))
        moved["sites"][1].update(change)
        assert sections.approval_differences(approved, moved, 6371.0), change


def _trench_record(**changes):
    slab = {"distance_km": [0.0, 110.0, 165.0], "top_depth_km": [5.0, 107.0, 200.0], "thickness_km": 40.0}
    marker = changes.pop("marker_max_km", 165.0)
    site = {**_sites("trench-2")[0], "slab": {**slab, **changes}, "marker_max_km": marker}
    return sections.approval_record(1, 60, [site])


def test_a_moved_sinking_plate_needs_approval_again():
    approved = _trench_record()
    same_shape = _trench_record(distance_km=[0.0, 55.0, 110.0, 165.0], top_depth_km=[5.0, 56.0, 107.0, 200.0])
    assert sections.approval_differences(approved, same_shape, 6371.0) == []
    for change in ({"top_depth_km": [5.0, 90.0, 200.0]}, {"thickness_km": 15.0}, {"marker_max_km": 200.0},
                   {"distance_km": [0.0, 110.0, 200.0]}):
        found = sections.approval_differences(approved, _trench_record(**change), 6371.0)
        assert any("sinking plate" in line for line in found), change


def test_the_strongest_site_of_each_kind_is_guided():
    def considered(kind):
        return [(1.0, {"id": f"{kind}-1"}, None), (3.0, {"id": f"{kind}-2"}, None), (9.0, None, "too short")]

    chosen = sections.select_sites({kind: considered(kind) for kind in ("ridge", "trench", "hotspot")})
    assert [s["id"] for s in chosen if s["guided"]] == ["ridge-2", "trench-2", "hotspot-2"]
    with pytest.raises(ValueError, match="no ridge passes.*2 x too short"):
        sections.select_sites({"ridge": [(1.0, None, "too short"), (2.0, None, "too short")]})
