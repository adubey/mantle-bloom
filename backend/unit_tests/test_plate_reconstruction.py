"""Small geometric checks for the offline plate comparisons (#1191)."""

import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bin/debug"))

from earth_trench_motion import coverage
from plate_reconstruction import boundary_stats, compare, remove_spin, vector_errors


def test_spin_removal_preserves_opposite_plate_motions():
    points = np.vstack([np.eye(3), -np.eye(3)])
    residual = np.array([[0, 2, 0], [0, 0, 0], [0, 0, 0]] * 2)
    rotated = residual + np.cross([3, 4, 5], points)
    np.testing.assert_allclose(remove_spin(points, rotated), residual, atol=1e-12)
    # Equal speed with reversed directions must fail the vector comparison.
    scores = compare(points, -rotated, residual)
    assert scores["vector_rmse_cm_yr"] == pytest.approx(4 / np.sqrt(3))
    assert scores["direction_points"] == 2
    assert scores["within_30_deg"] == 0
    assert compare(points, np.zeros_like(points), residual)["within_30_deg"] == 0


def test_trench_coverage_weights_arc_length_and_counts_each_arc_once():
    point = [1, 0, 0]
    trench = np.array([[*point, 0, 1, 0, 20], [0, 0, 1, 0, 1, 0, 60]])
    assert coverage([point, point], trench) == 0.25


def test_direction_mask_skips_slow_targets_and_counts_stationary_predictions_as_misses():
    reference = np.array([[1, 0, 0]] * 3 + [[0.5, 0, 0]])
    predicted = np.array([[2, 0, 0], [-1, 0, 0], [0, 0, 0], [0.5, 0, 0]])
    scores = vector_errors(predicted, reference)
    assert scores["speed_mae_cm_yr"] == 0.5
    assert scores["within_30_deg"] == scores["over_90_deg"] == 1 / 3
    assert scores["stationary_misses"] == 1
    assert scores["median_deg"] == 90
    assert vector_errors(predicted, reference * 0.1)["within_30_deg"] is None


def test_boundary_shares_use_length_and_right_polarity_reverses_left_normal():
    pg = SimpleNamespace(FeatureType=SimpleNamespace(gpml_subduction_zone="trench"),
                         PropertyName=SimpleNamespace(gpml_subduction_polarity="polarity"))

    def sample(length, normal_speed, kind):
        return SimpleNamespace(
            boundary_length=length, convergence_velocity_magnitude=2,
            convergence_velocity_orthogonal=normal_speed,
            boundary_feature=SimpleNamespace(get_feature_type=lambda: kind, get_enumeration=lambda _: "Right"),
            boundary_point=SimpleNamespace(to_xyz=lambda: (1, 0, 0)),
            boundary_normal=SimpleNamespace(to_xyz=lambda: (0, 1, 0)))

    stats, trenches = boundary_stats([sample(1, 1, "trench"), sample(2, -1, "ridge"),
                                      sample(5, 0.99, "fault"), sample(2, np.nan, "fault")], pg)
    assert stats["subduction_share"] == stats["converging_share"] == 1 / 8
    assert stats["diverging_share"] == 2 / 8
    assert stats["sliding_share"] == 5 / 8
    assert stats["excluded_km"] == 12742
    np.testing.assert_array_equal(trenches, [[1, 0, 0, 0, -1, 0, 6371]])


def test_rotation_id_area_counts_missing_samples_in_sphere():
    from plate_reconstruction import motion

    points = np.vstack([np.eye(3), -np.eye(3)])
    # Two samples meet the 0.1% threshold. Singletons count only in speed.
    scores = motion(points, np.zeros_like(points), [4, 4, 7, 7, 8, 9], grid_size=2000)
    assert scores["plates"] == 2
    assert scores["largest_area_share"] == 0.001


def test_source_inventory_scopes_feature_age_and_polarity():
    from io import BytesIO

    from plate_source_inventory import inventory

    stream = BytesIO(b"""<root><featureMember><SubductionZone>
        <validTime><timePosition>80</timePosition><timePosition>http://gplates.org/times/distantFuture</timePosition></validTime>
        <subductionPolarity><value>Left</value></subductionPolarity>
        <subductionZoneAge>37</subductionZoneAge>
        </SubductionZone></featureMember><featureMember><ContinentalRift>
        <validTime><timePosition>220</timePosition><timePosition>170</timePosition></validTime>
        </ContinentalRift></featureMember></root>""")
    rows = inventory(stream)
    assert rows[0] == dict(zones=1, left=1, right=0, zone_age_present=1, rifts=0)
    assert rows[200] == dict(zones=0, left=0, right=0, zone_age_present=0, rifts=1)


def test_flow_fit_obeys_strength_cap_and_penalizes_cancellation():
    from fit_earth_flow import fit_strengths

    response = np.array([[1, 0], [0, 1], [0, 0]])
    residual = np.array([[4.0, -0.75, 0.0]])
    # One point, two centres. Each coefficient gets a squared penalty of 1/2.
    np.testing.assert_allclose(fit_strengths(response, residual), [1, -0.5])


def test_flow_save_requires_improving_speed_direction_and_vector_error():
    from fit_earth_flow import improves

    base = dict(vector_rmse_cm_yr=3, speed_mae_cm_yr=2, within_30_deg=0.6)
    candidate = dict(vector_rmse_cm_yr=2, speed_mae_cm_yr=1, within_30_deg=0.7)
    assert improves(base, candidate)
    for key, value in base.items():
        assert not improves(base, {**candidate, key: value})


def test_pangaea_land_overlap_penalizes_false_land_and_ignores_common_ocean():
    from pangaea_motion import score_land

    land = np.array([True, False, True, False, False])
    earth = np.array([False, True, True, False, False])
    assert score_land(land, earth) == dict(iou=1/3, recall=0.5, land_share=0.4)


def test_pangaea_target_uses_short_arc_across_dateline_and_zero_for_stationary_site():
    from app.geometry import latlon_to_xyz
    from pangaea_motion import desired_velocity

    start = latlon_to_xyz(np.zeros(2), np.radians([179, 0]))
    end = latlon_to_xyz(np.zeros(2), np.radians([-179, 0]))
    velocity = desired_velocity(start, end)
    assert velocity[0, 1] < 0
    assert np.linalg.norm(velocity[0]) == pytest.approx(6371 * np.radians(2) / 2000)
    np.testing.assert_allclose(velocity[1], 0, atol=1e-12)


def test_pangaea_tracers_follow_the_pre_step_plate_through_retirement(monkeypatch):
    import pangaea_motion

    frame = np.array([[0., -1, 0], [1, 0, 0], [0, 0, 1]])
    carrier = SimpleNamespace(plate_id=7, frame=frame)
    world = SimpleNamespace(plates=[carrier])

    def advance_and_remove(world, years):
        assert years == 1e6
        carrier.frame = frame @ carrier.frame
        world.plates.clear()

    monkeypatch.setattr(pangaea_motion, "ownership", lambda *_: [7])
    monkeypatch.setattr(pangaea_motion, "step_world", advance_and_remove)
    np.testing.assert_allclose(pangaea_motion.advance(world, np.array([[1, 0, 0]])), [[0, 1, 0]])


def test_atlantic_opening_rate_rejects_common_rotation():
    from atlantic_flow import spacing_rates

    x, y, z = np.eye(3)
    points = np.array([x, y, x, z])
    spin = np.cross([1., 2., 3.], points)
    motion = np.array([-y, -2*x, z, x])
    np.testing.assert_allclose(spacing_rates(points, spin + motion), [3., -2.])


def test_south_atlantic_inheritance_preserves_stronger_damage_and_skips_ocean(monkeypatch):
    from app.elevation_lines import CRUST_TYPE_CONTINENTAL, CRUST_TYPE_OCEANIC
    from atlantic_flow import pangaea, seed_margin

    x, y, _ = np.eye(3)
    fields = dict(crust_type_code=np.array([CRUST_TYPE_CONTINENTAL] * 3 + [CRUST_TYPE_OCEANIC]),
                  rift_strain=np.array([0., 1.5, 0., 0.]))
    plate = SimpleNamespace(plate_id=7, crust_type="oceanic", collect=fields.__getitem__,
                            set_fields_on_plate=fields.update,
                            all_points_and_elevation=lambda: (np.array([x, x, y, x]), None))
    monkeypatch.setattr(pangaea, "reconstruction_ids", lambda _: {7: 701, 8: 101})
    world = SimpleNamespace(plates=[plate, SimpleNamespace(plate_id=8)])
    assert seed_margin(world, [x]) == {"changed_nodes": 1, "saturated_nodes": 1}
    np.testing.assert_array_equal(fields["rift_strain"], [1., 1.5, 0., 0.])


def test_overshoot_can_reduce_agreement_despite_sustained_opening():
    from atlantic_figure import outcome

    rows = [{"myr": i * 10, "gap": km} for i, km in enumerate((2000, 5000, 4500, 6000, 8000, 11000))]
    stats = outcome(rows, "gap", 6000)
    assert stats == dict(deficit_closed=2.25, last_50_km=9000, reversals_myr=[20], closer=False)


def test_transect_crosses_dateline_by_short_arc_and_counts_separate_oceans():
    from app.geometry import latlon_to_xyz
    from atlantic_sections import section, transect

    a, b = latlon_to_xyz(np.zeros(2), np.radians([179., -179.]))
    points, km = transect(a, b)
    assert len(points) == 9 and km < 25
    assert km * len(points) == pytest.approx(6371 * np.pi / 90)
    np.testing.assert_allclose(points[4], [-1., 0., 0.], atol=1e-12)
    assert section(np.array([True, False, True, True]), 25) == dict(ocean_km=75, longest_km=50)
    assert section(np.zeros(4, bool), 25) == dict(ocean_km=0, longest_km=0)


def test_atlantic_resume_continues_after_last_scored_step(tmp_path, monkeypatch):
    import pangaea_motion as motion

    world = SimpleNamespace(seed=6, mantle_centers=[], slab_ribbons=[], elapsed_years=190e6)
    called = []
    monkeypatch.setattr(motion, "fibonacci", lambda _: np.eye(3))
    monkeypatch.setattr(motion.real_plates, "load_real_land_mask", lambda: np.ones((2, 4), dtype=bool))
    monkeypatch.setattr(motion, "ownership", lambda *_: np.arange(4))
    monkeypatch.setattr(motion, "save", lambda *_: called.append("save"))
    monkeypatch.setattr(motion, "sample", lambda *_: {"myr": 200})
    monkeypatch.setattr(motion, "advance", lambda _, points: called.append("step") or points)
    rows = [{"myr": t} for t in range(0, 191, 10)]
    sites = np.vstack((np.eye(3), -np.eye(3)))
    motion.trajectory("atlantic", tmp_path, world, sites, sites, 0, {"rows": rows})
    assert called == ["step"] * 10 + ["save"]
    assert [row["myr"] for row in rows] == list(range(0, 201, 10))


def test_age_overlap_counts_the_equator_twice_as_much_as_60_degrees():
    from pangaea_history import overlap

    # One shared equatorial cell, one false land cell in the north, one miss in the south.
    target = np.array([[0, 0], [1, 0], [1, 0]], dtype=bool)
    model = target[::-1]
    assert overlap(model, target) == pytest.approx(0.5)


def test_divergence_dates_the_first_of_two_consecutive_samples():
    from pangaea_history import first_crossing

    errors = [0, 1240, 999, 1000, 1450, 1800]
    assert first_crossing(errors, 1000) == 30
    assert first_crossing(errors, 1500) is None


@pytest.mark.parametrize("duplicate_edges", [False, True])
def test_paleodem_wraps_the_seam_and_samples_north_to_south(duplicate_edges):
    from pangaea_history import dem_mask

    lon, lat = np.meshgrid(np.arange(-180, 180 + duplicate_edges), np.arange(-89 - duplicate_edges, 91))
    elevation = np.where((lon == -180) | (lat == 90), 1, 0)
    land = dem_mask(np.stack((lon, lat, elevation), axis=-1).reshape(-1, 3))
    assert land.shape == (360, 720)
    assert land[0].all()
    assert land[-1, 0] and land[-1, -1]
    assert not land[1:, 1:-1].any()
