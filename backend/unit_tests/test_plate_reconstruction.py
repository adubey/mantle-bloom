"""Small geometric checks for the offline plate comparisons (#1191)."""

import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bin/debug"))

from earth_trench_motion import match_trenches
from plate_reconstruction import boundary_stats, compare, remove_spin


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


def test_trench_matches_require_distance_and_correct_overriding_side():
    east = np.array([0, 1, 0])
    point = np.array([1, 0, 0])
    trench = np.array([[*point, *east, 20], [0, 0, 1, *east, 60]])
    keep = SimpleNamespace(midpoint=point, upper_normal=east)
    reversed_side = SimpleNamespace(midpoint=point, upper_normal=-east)
    distant = SimpleNamespace(midpoint=-point, upper_normal=east)
    selected, covered = match_trenches([keep, reversed_side, distant], trench)
    assert selected == [keep]
    assert covered == 0.25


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
