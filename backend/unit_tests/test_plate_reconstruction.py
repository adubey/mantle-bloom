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
