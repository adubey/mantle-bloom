"""Unit tests for RFC 0023 Gate G0 (#1173): held-out seed preregistration, solve-time capture hook in `torque.py`,
and `bin/debug/slab_scorer.py` (partial, disjoint, overlapping and unevenly sampled sides; 3 Myr episode gap restart;
longest-parent merge age and lineage inheritance; smearing watch; non-attached consumption; S1w and S2)."""

from __future__ import annotations

import copy
import json
import math
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / "bin/debug"), str(REPO / "backend")]

import freeze_rfc0023_heldout as freeze0023  # noqa: E402
import slab_scorer as scorer  # noqa: E402
from app import lithosphere, torque  # noqa: E402
from app.elevation_lines import line_spacing_rad  # noqa: E402
from app.sparse_quad_patch import PlateWithSparseQuadPatch, cells_per_face_edge, pack_cell_keys  # noqa: E402
from app.world import World  # noqa: E402


def _make_front(
    along_a: list[float],
    weight_a: list[float],
    pull_a: list[bool],
    along_b: list[float],
    weight_b: list[float],
    pull_b: list[bool],
    length_m: float = 1_000_000.0,
) -> dict:
    return {
        "length_m": length_m,
        "along_a_m": np.array(along_a, dtype=float),
        "weight_a_m": np.array(weight_a, dtype=float),
        "pull_a": np.array(pull_a, dtype=bool),
        "along_b_m": np.array(along_b, dtype=float),
        "weight_b_m": np.array(weight_b, dtype=float),
        "pull_b": np.array(pull_b, dtype=bool),
    }


def _arc_points(theta_start: float, theta_end: float, phi_offset: float, count: int) -> np.ndarray:
    """Points along a near-equatorial line (`lat = phi_offset`, `lon in [theta_start, theta_end]`)."""
    lon = np.linspace(theta_start, theta_end, count)
    lat = np.full(count, phi_offset)
    return np.column_stack((np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)))


def _synthetic_chunk(
    plates: tuple[int, int],
    lon_lo: float,
    lon_hi: float,
    n_a: int = 8,
    n_b: int = 8,
    pull_a: bool = True,
    pull_b: bool = False,
    seeded: bool = False,
) -> dict:
    spacing = 0.02
    pts_a = _arc_points(lon_lo, lon_hi, -0.5 * spacing, n_a)
    pts_b = _arc_points(lon_lo, lon_hi, +0.5 * spacing, n_b)
    pts = np.concatenate([pts_a, pts_b], axis=0)
    owner = np.concatenate([np.full(n_a, plates[0], dtype=np.int64), np.full(n_b, plates[1], dtype=np.int64)])
    tangent, normal, aspect = scorer._tangent_normal(pts, pts_a, pts_b)
    mid = pts.mean(axis=0)
    mid /= np.linalg.norm(mid)
    proj = (pts - mid) @ tangent
    p_min = float(proj.min()) - 0.5 * spacing
    length_m = (float(proj.max() - proj.min()) + spacing) * scorer.RADIUS_M
    along_m = np.clip((proj - p_min) * scorer.RADIUS_M, 0.0, length_m)
    wa = np.full(n_a, length_m / n_a)
    wb = np.full(n_b, length_m / n_b)
    return {
        "plates": plates,
        "midpoint": mid,
        "tangent": tangent,
        "normal": normal,
        "origin": mid + p_min * tangent,
        "length_m": length_m,
        "aspect": aspect,
        "pts": pts,
        "owner": owner,
        "along_a_m": along_m[:n_a],
        "along_b_m": along_m[n_a:],
        "weight_a_m": wa,
        "weight_b_m": wb,
        "pull_a": np.full(n_a, pull_a, dtype=bool),
        "pull_b": np.full(n_b, pull_b, dtype=bool),
        "initial_seeded": seeded,
    }


# --- Held-out seed preregistration tests -----------------------------------------------------------------------------


def test_freeze_rfc0023_heldout_check_and_disjointness():
    derived = freeze0023.derive()
    seeds = set(derived["heldout_seeds"])
    assert len(seeds) == 20
    assert 0 not in seeds
    assert derived["fullstep_seed"] in seeds

    prereg797 = json.loads((REPO / "analysis/issue797/g2-seed-preregistration.json").read_text())
    rfc0018 = (
        freeze0023._ids(prereg797["excluded_sets"])
        | freeze0023._ids(prereg797["heldout_seeds"])
        | freeze0023._ids(prereg797["reserve_seeds"])
    )
    dev = {int(s) for s in json.loads((REPO / "analysis/issue958/development-seeds.json").read_text())["seeds"]}
    held0021 = {int(s) for s in json.loads((REPO / "analysis/issue958/heldout-seeds.json").read_text())["heldout_seeds"]}

    assert not (seeds & rfc0018)
    assert not (seeds & dev)
    assert not (seeds & held0021)

    proc = subprocess.run(
        [sys.executable, str(REPO / "bin/debug/freeze_rfc0023_heldout.py"), "--check"],
        capture_output=True, text=True, check=False,
    )
    assert proc.returncode == 0, proc.stderr


# --- Side projection: partial, disjoint, overlapping and unevenly sampled sides --------------------------------------


def test_partial_one_sided_pull():
    # Side A pulls over half the 1,000 km front (two 250 km intervals); side B does not pull.
    front = _make_front(
        along_a=[125_000.0, 375_000.0, 625_000.0, 875_000.0],
        weight_a=[250_000.0] * 4,
        pull_a=[True, True, False, False],
        along_b=[125_000.0, 375_000.0, 625_000.0, 875_000.0],
        weight_b=[250_000.0] * 4,
        pull_b=[False, False, False, False],
    )
    res = scorer.front_pull_shares([front])
    assert res["s1_pulling_share_once"] == pytest.approx(0.50)
    assert res["two_sided_share"] == pytest.approx(0.0)


def test_disjoint_sides_sum_union_with_zero_intersection():
    # Side A pulls [0, 400 km]; side B pulls [600, 1,000 km]: union = 800 km (S1 = 0.8), intersection = 0.
    front = _make_front(
        along_a=[100_000.0, 300_000.0, 700_000.0, 900_000.0],
        weight_a=[200_000.0] * 4,
        pull_a=[True, True, False, False],
        along_b=[100_000.0, 300_000.0, 700_000.0, 900_000.0],
        weight_b=[200_000.0] * 4,
        pull_b=[False, False, True, True],
    )
    res = scorer.front_pull_shares([front])
    assert res["s1_pulling_share_once"] == pytest.approx(0.80)
    assert res["two_sided_share"] == pytest.approx(0.0)


def test_overlapping_sides_counted_once_in_s1():
    # Side A pulls [0, 600 km]; side B pulls [300, 900 km]: union = 900 km (S1 = 0.9), intersection = 300 km (1/3).
    front = _make_front(
        along_a=[150_000.0, 450_000.0, 750_000.0],
        weight_a=[300_000.0, 300_000.0, 400_000.0],
        pull_a=[True, True, False],
        along_b=[150_000.0, 450_000.0, 750_000.0],
        weight_b=[300_000.0, 300_000.0, 300_000.0],
        pull_b=[False, True, True],
    )
    res = scorer.front_pull_shares([front])
    assert res["s1_pulling_share_once"] == pytest.approx(0.90)
    assert res["two_sided_share"] == pytest.approx(300_000.0 / 900_000.0)


def test_unevenly_sampled_band_rows_preserve_shared_ds():
    # Three band rows on side A map to the same neighbour front node at x = 250 km, each carrying ds/3 = 100 km
    # (`boundary_node_length_m` band-width invariance); side B has one row of 300 km at x = 250 km.
    # Both sides cover [100 km, 400 km]: union = 300 km (counted once, never 600 km, and never collapsed to 100 km).
    front = _make_front(
        along_a=[250_000.0, 250_000.0, 250_000.0, 700_000.0],
        weight_a=[100_000.0, 100_000.0, 100_000.0, 700_000.0],
        pull_a=[True, True, True, False],
        along_b=[250_000.0, 700_000.0],
        weight_b=[300_000.0, 700_000.0],
        pull_b=[True, False],
    )
    res = scorer.front_pull_shares([front])
    assert res["s1_pulling_share_once"] == pytest.approx(0.30)
    assert res["two_sided_share"] == pytest.approx(1.0)


# --- Episode age, 3 Myr gap restart, and longest-parent merge inheritance --------------------------------------------


def test_episode_survives_3myr_gap_and_restarts_past_allowance():
    tracker = scorer.OfflineFrontTracker(spacing_rad=0.02, episode_gap_myr=3.0)
    chunk = _synthetic_chunk((1, 2), 0.0, 0.20)
    consume = [{
        "plate_id": 1,
        "points": chunk["pts"][:2],
        "areas_m2": np.array([1e10, 1e10]),
        "hm_m": np.array([80_000.0, 80_000.0]),
        "is_oceanic": np.array([True, True]),
        "subducted": np.array([True, True]),
    }]

    # Consume at t = 1, 2 Myr -> episode onset = 1.0 Myr.
    tracker.step(1.0, [copy.deepcopy(chunk)], consume)
    ch2 = [copy.deepcopy(chunk)]
    tracker.step(2.0, ch2, consume)
    assert tracker.score_episodes_and_smearing(2.0, ch2)["trench_age_all_median_myr"] == pytest.approx(1.0)

    # Quiet at 3, 4 Myr, then consume at 5.0 Myr (elapsed gap = 5.0 - 2.0 = 3.0 Myr <= 3.0 Myr allowance): continues!
    for t in (3.0, 4.0):
        tracker.step(t, [copy.deepcopy(chunk)], [])
    ch5 = [copy.deepcopy(chunk)]
    tracker.step(5.0, ch5, consume)
    assert tracker.score_episodes_and_smearing(5.0, ch5)["trench_age_all_median_myr"] == pytest.approx(4.0)

    # Quiet until 9.0 Myr (elapsed gap = 9.0 - 5.0 = 4.0 Myr > 3.0 Myr allowance), then consume at 9.0 Myr: new episode at age 0!
    for t in (6.0, 7.0, 8.0):
        tracker.step(t, [copy.deepcopy(chunk)], [])
    ch9 = [copy.deepcopy(chunk)]
    tracker.step(9.0, ch9, consume)
    assert tracker.score_episodes_and_smearing(9.0, ch9)["trench_age_all_median_myr"] == pytest.approx(0.0)


def test_merged_fronts_inherit_longer_parent_age_and_lineage():
    tracker = scorer.OfflineFrontTracker(spacing_rad=0.02, episode_gap_myr=3.0)
    # Short older initial-slab front [0.00, 0.08] born at t = 1 Myr, and longer fresh front [0.14, 0.34] born at t = 10 Myr.
    short_old = _synthetic_chunk((1, 2), 0.00, 0.08, n_a=5, n_b=5, seeded=True)
    long_fresh = _synthetic_chunk((1, 2), 0.14, 0.34, n_a=12, n_b=12, seeded=False)

    def eat(ch, pid=1):
        return [{
            "plate_id": pid,
            "points": ch["pts"][:2],
            "areas_m2": np.array([1e10, 1e10]),
            "hm_m": np.array([80_000.0, 80_000.0]),
            "is_oceanic": np.array([True, True]),
            "subducted": np.array([True, True]),
        }]

    # Step short_old from 1 to 9 Myr while consuming every 2 Myr.
    for t in (1.0, 3.0, 5.0, 7.0, 9.0):
        tracker.step(t, [copy.deepcopy(short_old)], eat(short_old))

    # At t = 10 Myr, long_fresh appears alongside short_old; both consume.
    c10 = [copy.deepcopy(short_old), copy.deepcopy(long_fresh)]
    tracker.step(10.0, c10, eat(short_old) + eat(long_fresh))

    # At t = 11 Myr, they coalesce into one span [0.00, 0.34] overlapping both parents; longer parent (onset 10, fresh) wins!
    merged = [_synthetic_chunk((1, 2), 0.00, 0.34, n_a=17, n_b=17)]
    tracker.step(11.0, merged, eat(merged[0]))
    ep = tracker.score_episodes_and_smearing(11.0, merged)
    assert ep["trench_age_all_median_myr"] == pytest.approx(1.0)
    assert ep["trench_age_fresh_median_myr"] == pytest.approx(1.0)
    assert ep["fresh_trench_share"] == pytest.approx(1.0)


def test_smearing_watch_and_non_attached_consumption():
    tracker = scorer.OfflineFrontTracker(spacing_rad=0.02, episode_gap_myr=3.0, chunk_m=500_000.0)
    # A 3,000 km chunk (~0.47 rad) pulling everywhere on side A, with consumption only near the left tip (lon = 0.0).
    long_front = _synthetic_chunk((1, 2), 0.0, 0.47, n_a=20, n_b=20, pull_a=True, pull_b=False)
    # Consume 3e10 m^2 on plate 1 (attached) and 1e10 m^2 on plate 2 (non-attached) at the left tip.
    rem = [
        {
            "plate_id": 1, "points": long_front["pts"][:1], "areas_m2": np.array([3e10]),
            "hm_m": np.array([80_000.0]), "is_oceanic": np.array([True]), "subducted": np.array([True]),
        },
        {
            "plate_id": 2, "points": long_front["pts"][20:21], "areas_m2": np.array([1e10]),
            "hm_m": np.array([80_000.0]), "is_oceanic": np.array([True]), "subducted": np.array([True]),
        },
    ]
    c1 = [copy.deepcopy(long_front)]
    att = tracker.step(1.0, c1, rem)
    assert att["non_attached_ocean_area_m2"] / att["fronted_ocean_area_m2"] == pytest.approx(0.25)
    ep = tracker.score_episodes_and_smearing(1.0, c1)
    # Only within 500 km of the left tip has nearby consumption; the rest (> 2,400 km of ~3,000 km) is smeared.
    assert 0.70 < ep["smearing_no_consumption_share"] < 0.90


def test_triple_junction_attribution_ignores_unrelated_closer_front():
    tracker = scorer.OfflineFrontTracker(spacing_rad=0.02, episode_gap_myr=3.0)
    # Front (1, 2) at lon [0.00, 0.10] and closer unrelated front (2, 3) at lon [0.11, 0.21].
    f12 = _synthetic_chunk((1, 2), 0.00, 0.10, n_a=6, n_b=6)
    f23 = _synthetic_chunk((2, 3), 0.11, 0.21, n_a=6, n_b=6)
    # Plate 1's subducted cell sits at lon = 0.108, closer to f23 (0.11) than f12 (0.10), yet within match_rad (0.03).
    pt = _arc_points(0.108, 0.108, 0.0, 1)
    rem = [{
        "plate_id": 1, "points": pt, "areas_m2": np.array([2e10]),
        "hm_m": np.array([80_000.0]), "is_oceanic": np.array([True]), "subducted": np.array([True]),
    }]
    att = tracker.step(1.0, [copy.deepcopy(f12), copy.deepcopy(f23)], rem)
    assert att["unfronted_ocean_area_m2"] == 0.0
    assert att["fronted_ocean_area_m2"] == pytest.approx(2e10)
    assert att["unfronted_hm_volume_m3"] == 0.0


# --- Solve capture hook in `backend/app/torque.py` -------------------------------------------------------------------


def _two_plate_world() -> World:
    density = 0.5
    spacing = line_spacing_rad(density)
    n = cells_per_face_edge(spacing)
    jj, ii_a = np.meshgrid(np.arange(12, 20), np.arange(8, 16), indexing="ij")
    _, ii_b = np.meshgrid(np.arange(12, 20), np.arange(16, 24), indexing="ij")
    hc, hm = lithosphere.reference_thickness("oceanic")

    def make_plate(pid: int, keys: np.ndarray, omega: list[float]) -> PlateWithSparseQuadPatch:
        p = PlateWithSparseQuadPatch(
            pid, np.eye(3), "oceanic", n, keys,
            fields={
                "crustal_thickness_m": np.full(len(keys), hc),
                "mantle_lithosphere_thickness_m": np.full(len(keys), hm),
            },
        )
        lithosphere.sync_plate_elevation(p)
        p.set_omega(np.array(omega, dtype=float))
        return p

    # Converging toward the shared meridian i = 16 on face 0 (+X).
    pa = make_plate(1, pack_cell_keys(np.zeros(ii_a.size, dtype=int), ii_a.ravel(), jj.ravel()), [0.0, 0.0, +1e-8])
    pb = make_plate(2, pack_cell_keys(np.zeros(ii_b.size, dtype=int), ii_b.ravel(), jj.ravel()), [0.0, 0.0, -1e-8])
    return World(seed=42, plates=[pa, pb], mantle_centers=[], node_density=density)


def test_torque_solve_capture_hook_bit_identical_and_captures_pull():
    w_off = _two_plate_world()
    w_on = copy.deepcopy(w_off)

    assert torque.SOLVE_CAPTURE is None
    omegas_off = torque.solve_plates_quasistatic(w_off)

    captured: list[dict] = []
    torque.SOLVE_CAPTURE = captured
    try:
        omegas_on = torque.solve_plates_quasistatic(w_on)
    finally:
        torque.SOLVE_CAPTURE = None

    for pid in omegas_off:
        np.testing.assert_array_equal(omegas_off[pid], omegas_on[pid])
    assert len(captured) == 2
    assert sum(int((c["pull_n"] > 0.0).sum()) for c in captured) > 0
    plate_scores = scorer.score_plate_pull(captured)
    assert 0.0 < plate_scores["s1w_force_weighted"] <= 1.0
    built = scorer.build_offline_fronts(captured, line_spacing_rad(w_on.node_density))
    assert len(built["fronts"]) >= 1
    shares = scorer.front_pull_shares(built["fronts"])
    assert 0.0 < shares["s1_pulling_share_once"] <= 1.0


# --- Stage 3 scorer extensions: FrozenModelLineage, O(3) scramble, 5-channel lifecycle, fail-closed heldout -----


def _make_contact_front_for_lineage(
    front_id: int,
    plate_ids: tuple[int, int],
    attached_side: int,
    pts_a: np.ndarray,
    pts_b: np.ndarray,
    *,
    initial_a: bool = False,
    initial_b: bool = False,
    inactive_since_years: float = float("nan"),
    last_consumed_a_years: float = 0.0,
    last_consumed_b_years: float = float("nan"),
):
    from app.contact_fronts import ContactFront

    return ContactFront(
        front_id=front_id,
        plate_ids=plate_ids,
        side_a_points=pts_a.copy(),
        side_b_points=pts_b.copy(),
        normal=np.array([0.0, 1.0, 0.0]),
        length_m=1_000_000.0,
        attached_side=attached_side,
        initial_slab_a=initial_a,
        initial_slab_b=initial_b,
        inactive_since_years=inactive_since_years,
        last_consumption_a_years=last_consumed_a_years,
        last_consumption_b_years=last_consumed_b_years,
    )


def test_frozen_model_lineage_seeded_split_merge_silence_death_and_fail_closed():
    from app import geometry

    w = _two_plate_world()
    pts_a = _arc_points(0.00, 0.20, -0.01, 10)
    pts_b = _arc_points(0.00, 0.20, +0.01, 10)
    pts_unseeded_a = _arc_points(0.40, 0.60, -0.01, 10)
    pts_unseeded_b = _arc_points(0.40, 0.60, +0.01, 10)

    f_seed = _make_contact_front_for_lineage(
        10, (1, 2), attached_side=1, pts_a=pts_a, pts_b=pts_b, initial_a=True, last_consumed_a_years=0.0
    )
    f_unseed = _make_contact_front_for_lineage(
        20, (1, 2), attached_side=1, pts_a=pts_unseeded_a, pts_b=pts_unseeded_b, initial_a=False, last_consumed_a_years=0.0
    )
    w.contact_fronts = [f_seed, f_unseed]
    w.elapsed_years = 1_000_000.0

    lineage = scorer.FrozenModelLineage(w, spacing_rad=0.02)
    tracker = scorer.OfflineFrontTracker(spacing_rad=0.02, episode_gap_myr=3.0)

    def _consume(pts):
        return [{
            "plate_id": 1, "points": pts[:2], "areas_m2": np.array([1e10, 1e10]),
            "hm_m": np.array([80_000.0, 80_000.0]), "is_oceanic": np.array([True, True]), "subducted": np.array([True, True]),
        }]

    # Step 1: initial seeded front snapshots pre-rotation -> 0% fresh & fail-closed fresh age flag.
    snaps1 = lineage.snapshot_pre_rotation(w, max_shift_rad=0.0)
    ch1 = [_synthetic_chunk((1, 2), 0.00, 0.20, n_a=10, n_b=10)]
    tracker.step(
        1.0, ch1, _consume(ch1[0]["pts"]),
        model_initial_matcher=lambda ch: lineage.match_chunk(ch, snaps1, 0.0)[0],
        model_attached_side=lambda ch: lineage.match_chunk(ch, snaps1, 0.0)[1],
    )
    ep1 = tracker.score_episodes_and_smearing(1.0, ch1)
    assert ep1["fresh_trench_share"] == pytest.approx(0.0)
    assert ep1["fresh_trench_age_fail_closed"] is True

    # Step 2: simulate plate frame rotation between snapshot_pre_rotation and chunk split (`front_id` changes to 11,
    # overlapping >= 0.35 on attached_side=1; also unseeded front stays False).
    w.elapsed_years = 2_000_000.0
    child_seed = _make_contact_front_for_lineage(
        11, (1, 2), attached_side=1, pts_a=pts_a[:6], pts_b=pts_b[:6], initial_a=False, last_consumed_a_years=2_000_000.0
    )
    child_unseed_merge = _make_contact_front_for_lineage(
        21, (1, 2), attached_side=1, pts_a=pts_unseeded_a[:8], pts_b=pts_unseeded_b[:8], initial_a=False, last_consumed_a_years=2_000_000.0
    )
    # Build pre-rotation chunk in frame before plate 1 rotates!
    ch2_seed = _synthetic_chunk((1, 2), 0.00, 0.11, n_a=6, n_b=6)
    ch2_unseed = _synthetic_chunk((1, 2), 0.40, 0.55, n_a=8, n_b=8)
    w.contact_fronts = [child_seed, child_unseed_merge]
    snaps2 = lineage.snapshot_pre_rotation(w, max_shift_rad=0.05)
    # Rotate live plate frame after snapshot_pre_rotation (mimicking step_world rotation).
    w.plates[0]._frame = geometry.rotation_matrix(np.array([0.0, 0.0, 1.0]), 0.15) @ w.plates[0].frame

    tracker.step(
        2.0, [ch2_seed, ch2_unseed], _consume(ch2_seed["pts"]),
        model_initial_matcher=lambda ch: lineage.match_chunk(ch, snaps2, 0.05)[0],
        model_attached_side=lambda ch: lineage.match_chunk(ch, snaps2, 0.05)[1],
    )
    ep2 = tracker.score_episodes_and_smearing(2.0, [ch2_seed, ch2_unseed])
    # Child from initial split inherited frozen_initial -> 0% fresh; unseeded chunk stayed unseeded & silent.
    assert ep2["fresh_trench_share"] == pytest.approx(0.0)
    # Now unseeded front consumes cleanly -> becomes 100% fresh!
    tracker.step(
        2.5, [ch2_unseed], _consume(ch2_unseed["pts"]),
        model_initial_matcher=lambda ch: lineage.match_chunk(ch, snaps2, 0.05)[0],
        model_attached_side=lambda ch: lineage.match_chunk(ch, snaps2, 0.05)[1],
    )
    ep2b = tracker.score_episodes_and_smearing(2.5, [ch2_unseed])
    assert ep2b["fresh_trench_share"] == pytest.approx(1.0)
    assert ep2b["fresh_trench_age_fail_closed"] is False

    # Step 3: death of seeded front followed by brand-new reattachment on exact same plate pair starts fresh.
    w.plates[0]._frame = np.eye(3)
    w.elapsed_years = 3_000_000.0
    dead_seed = _make_contact_front_for_lineage(
        11, (1, 2), attached_side=1, pts_a=pts_a[:6], pts_b=pts_b[:6],
        inactive_since_years=3_000_000.0, last_consumed_a_years=2_000_000.0,
    )
    w.contact_fronts = [dead_seed]
    snaps3 = lineage.snapshot_pre_rotation(w, max_shift_rad=0.0)
    tracker.step(
        3.0, [], [],
        model_initial_matcher=lambda ch: lineage.match_chunk(ch, snaps3, 0.0)[0],
        model_attached_side=lambda ch: lineage.match_chunk(ch, snaps3, 0.0)[1],
    )

    w.elapsed_years = 3_500_000.0
    reattached = _make_contact_front_for_lineage(
        30, (1, 2), attached_side=1, pts_a=pts_a[:6], pts_b=pts_b[:6],
        initial_a=False, last_consumed_a_years=3_500_000.0,
    )
    w.contact_fronts = [reattached]
    snaps4 = lineage.snapshot_pre_rotation(w, max_shift_rad=0.0)
    ch4 = [_synthetic_chunk((1, 2), 0.00, 0.11, n_a=6, n_b=6)]
    tracker.step(
        3.5, ch4, _consume(ch4[0]["pts"]),
        model_initial_matcher=lambda ch: lineage.match_chunk(ch, snaps4, 0.0)[0],
        model_attached_side=lambda ch: lineage.match_chunk(ch, snaps4, 0.0)[1],
    )
    ep4 = tracker.score_episodes_and_smearing(3.5, ch4)
    assert ep4["fresh_trench_share"] == pytest.approx(1.0)
    assert ep4["trench_age_fresh_median_myr"] == pytest.approx(0.0)


def test_spatial_scramble_o3_preserves_power_spectrum_rms_parity():
    from app import healpix_grid, mantle

    rng = np.random.default_rng(7)
    pos = rng.standard_normal((24, 3))
    pos /= np.linalg.norm(pos, axis=1, keepdims=True)
    depths = rng.uniform(50_000.0, 1_500_000.0, size=24)
    loads = rng.uniform(1e18, 5e19, size=24)

    grid_xyz = healpix_grid.build(16).world_xyz
    v_orig = mantle.evaluate_slab_sources_at(grid_xyz, pos, depths, loads, k_suction=mantle.K_SUCTION_REF)
    q = scorer.random_o3_matrix(seed=106533960, step_index=17)
    assert q.shape == (3, 3)
    np.testing.assert_allclose(q.T @ q, np.eye(3), atol=1e-12)
    v_scr = mantle.evaluate_slab_sources_at(grid_xyz, pos @ q.T, depths, loads, k_suction=mantle.K_SUCTION_REF)

    rms_orig = float(np.sqrt(np.mean(np.sum(v_orig * v_orig, axis=1))))
    rms_scr = float(np.sqrt(np.mean(np.sum(v_scr * v_scr, axis=1))))
    assert rms_scr == pytest.approx(rms_orig, rel=5e-3)
    # Scrambled locations decouple spatial alignment.
    assert float(np.mean(np.sum(v_orig * v_scr, axis=1)) / (rms_orig * rms_scr)) < 0.7


def test_plate_lifecycle_tracker_five_channels_and_dual_populations():
    w = _two_plate_world()
    life = scorer.PlateLifecycleTracker(w)
    life.last_area_sr = {1: 0.40, 2: 0.10, 3: 0.08, 4: 0.30}
    life.birth_myr = {1: 0.0, 2: 0.0, 3: 5.0, 4: 2.0}

    life.observe_topology(
        w,
        [
            "Plate 1 (continental) split into plates 1 and 5.",
            "Plate 2 (oceanic) fragmented into disconnected landmasses; spawned plate(s) 6, 7.",
            "Plate 3 (oceanic) was fully subducted and disappeared.",
            "Plate 2 (oceanic) had no land left and disappeared.",
            "Plates 1 and 4 collided and merged into plate 1.",
        ],
        myr=10.0,
    )
    m = life.sample_metrics(100.0, live_plates=4)
    assert m["plates_0myr"] == 2
    assert m["births_rift_split"] == 1
    assert m["births_defrag_spawn"] == 2
    assert m["deaths_subducted"] == 1
    assert m["deaths_negligible"] == 1
    assert m["deaths_merged"] == 1
    # Dead ages: pid 3 (5.0 Myr, small 0.08 sr), pid 2 (10.0 Myr, small 0.10 sr), pid 4 (8.0 Myr, large 0.30 sr).
    assert m["median_plate_lifetime_myr"] == pytest.approx(8.0)
    assert m["median_small_plate_lifetime_myr"] == pytest.approx(7.5)


def test_refused_seeds_blocks_heldout_unless_verified_manifest(tmp_path: Path):
    import hashlib

    blocked = scorer.refused_seeds(allow_heldout=False)
    assert scorer.FULLSTEP_SEED_0023 in blocked
    held = json.loads((REPO / "analysis/rfc0023/heldout-seeds.json").read_text())
    sample_held = int(held["heldout_seeds"][0])
    assert sample_held in blocked

    bad_manifest = tmp_path / "bad.json"
    bad_manifest.write_text("{}")
    with pytest.raises(ValueError):
        scorer.refused_seeds(allow_heldout=True, freeze_manifest=bad_manifest)

    sha = subprocess.check_output(["git", "-C", str(REPO), "rev-parse", "HEAD"], text=True).strip()
    body = {
        "protocol": "RFC0023-Stage3-freeze-v1",
        "git_sha": sha,
        "k_suction_ref_rad_yr_per_n": 1.2847832592769849e-28,
        "frozen_defaults": {"k_suction_scale": 1.0},
    }
    raw = json.dumps(body, sort_keys=True, indent=1)
    body["sha256"] = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    good_manifest = tmp_path / "freeze.json"
    good_manifest.write_text(json.dumps(body, indent=1))

    allowed = scorer.refused_seeds(allow_heldout=True, freeze_manifest=good_manifest)
    assert sample_held not in allowed
    assert scorer.FULLSTEP_SEED_0023 not in allowed

    # Tampered SHA256 fails closed.
    body["sha256"] = "0" * 64
    good_manifest.write_text(json.dumps(body, indent=1))
    with pytest.raises(ValueError):
        scorer.refused_seeds(allow_heldout=True, freeze_manifest=good_manifest)


def test_freeze_manifest_binds_sha_gain_defaults_and_preserves_other_exclusions(tmp_path: Path):
    import hashlib
    from app import mantle
    import calibrate_plate_forces as cal

    sha = subprocess.check_output(["git", "-C", str(REPO), "rev-parse", "HEAD"], text=True).strip()
    active = {"setting": "flow4-brake0.5", "k_suction_scale": 1.0}

    idx = [0]

    def _write_manifest(**overrides) -> Path:
        body = {
            "protocol": "RFC0023-Stage3-freeze-v1",
            "git_sha": sha,
            "k_suction_ref_rad_yr_per_n": mantle.K_SUCTION_REF,
            "frozen_defaults": dict(active),
        }
        body.update(overrides)
        body["sha256"] = hashlib.sha256(json.dumps(body, sort_keys=True, indent=1).encode("utf-8")).hexdigest()
        idx[0] += 1
        p = tmp_path / f"manifest_{idx[0]}.json"
        p.write_text(json.dumps(body, indent=1))
        return p

    m_ok = _write_manifest()
    allowed = scorer.refused_seeds(allow_heldout=True, freeze_manifest=m_ok, active_config=active)
    assert allowed == cal.refused_seeds()

    with pytest.raises(ValueError, match="git_sha"):
        scorer.verify_freeze_manifest(_write_manifest(git_sha="deadbeef"), active_config=active)
    with pytest.raises(ValueError, match="K_SUCTION_REF"):
        scorer.verify_freeze_manifest(_write_manifest(k_suction_ref_rad_yr_per_n=0.0), active_config=active)
    with pytest.raises(ValueError, match="frozen_defaults"):
        scorer.verify_freeze_manifest(m_ok, active_config={"setting": "flow4-brake0.5", "k_suction_scale": 2.0})


def test_lineage_merge_order_independence_and_continuous_offline_detachment_reset():
    w = _two_plate_world()
    pts_a_seed = _arc_points(0.00, 0.20, -0.01, 10)
    pts_b_seed = _arc_points(0.00, 0.20, +0.01, 10)
    pts_a_un = _arc_points(0.20, 0.40, -0.01, 10)
    pts_b_un = _arc_points(0.20, 0.40, +0.01, 10)

    # Codex #6 part a: 50/50 same-side merge must yield identical lineage regardless of which parent front_id survives.
    for keep_id in (10, 20, 30):
        f_seed = _make_contact_front_for_lineage(
            10, (1, 2), attached_side=1, pts_a=pts_a_seed, pts_b=pts_b_seed, initial_a=True, last_consumed_a_years=0.0
        )
        f_un = _make_contact_front_for_lineage(
            20, (1, 2), attached_side=1, pts_a=pts_a_un, pts_b=pts_b_un, initial_a=False, last_consumed_a_years=0.0
        )
        w.contact_fronts = [f_seed, f_un]
        w.elapsed_years = 1_000_000.0
        lin = scorer.FrozenModelLineage(w, spacing_rad=0.02)
        merged = _make_contact_front_for_lineage(
            keep_id, (1, 2), attached_side=1,
            pts_a=np.concatenate([pts_a_seed, pts_a_un]),
            pts_b=np.concatenate([pts_b_seed, pts_b_un]),
            initial_a=False, last_consumed_a_years=1_000_000.0,
        )
        w.contact_fronts = [merged]
        lin.snapshot_pre_rotation(w, max_shift_rad=0.0)
        assert lin.frozen_initial_by_front_id[keep_id] is True

    # Codex #6 part b: continuous offline chunk across model detachment -> reattachment starts fresh age = 0.0.
    w.contact_fronts = [
        _make_contact_front_for_lineage(10, (1, 2), attached_side=1, pts_a=pts_a_seed, pts_b=pts_b_seed, initial_a=True)
    ]
    w.elapsed_years = 1_000_000.0
    lin2 = scorer.FrozenModelLineage(w, spacing_rad=0.02)
    tracker = scorer.OfflineFrontTracker(spacing_rad=0.02, episode_gap_myr=3.0)
    ch = _synthetic_chunk((1, 2), 0.00, 0.20, n_a=10, n_b=10)
    consume = [{
        "plate_id": 1, "points": ch["pts"][:2], "areas_m2": np.array([1e10, 1e10]),
        "hm_m": np.array([80_000.0, 80_000.0]), "is_oceanic": np.array([True, True]), "subducted": np.array([True, True]),
    }]

    s1 = lin2.snapshot_pre_rotation(w, max_shift_rad=0.0)
    tracker.step(1.0, [copy.deepcopy(ch)], consume, model_initial_matcher=lambda c: lin2.match_chunk(c, s1, 0.0)[0], model_attached_side=lambda c: lin2.match_chunk(c, s1, 0.0)[1])

    # Step 2: model front detached (attached_side = -1) while offline chunk remains continuous!
    w.elapsed_years = 2_000_000.0
    w.contact_fronts = [
        _make_contact_front_for_lineage(10, (1, 2), attached_side=-1, pts_a=pts_a_seed, pts_b=pts_b_seed, initial_a=False)
    ]
    s2 = lin2.snapshot_pre_rotation(w, max_shift_rad=0.0)
    tracker.step(2.0, [copy.deepcopy(ch)], [], model_initial_matcher=lambda c: lin2.match_chunk(c, s2, 0.0)[0], model_attached_side=lambda c: lin2.match_chunk(c, s2, 0.0)[1])

    # Step 3: fresh model reattachment consumes -> age MUST be 0.0 (not 2.0 inherited across death).
    w.elapsed_years = 3_000_000.0
    w.contact_fronts = [
        _make_contact_front_for_lineage(99, (1, 2), attached_side=1, pts_a=pts_a_seed, pts_b=pts_b_seed, initial_a=False, last_consumed_a_years=3_000_000.0)
    ]
    s3 = lin2.snapshot_pre_rotation(w, max_shift_rad=0.0)
    ch3 = [copy.deepcopy(ch)]
    tracker.step(3.0, ch3, consume, model_initial_matcher=lambda c: lin2.match_chunk(c, s3, 0.0)[0], model_attached_side=lambda c: lin2.match_chunk(c, s3, 0.0)[1])
    ep3 = tracker.score_episodes_and_smearing(3.0, ch3)
    assert ep3["fresh_trench_share"] == pytest.approx(1.0)
    assert ep3["trench_age_fresh_median_myr"] == pytest.approx(0.0)


def test_a1m_closing_pull_mode_strictly_one_sided_on_ocean_ocean(tmp_path: Path):
    w = _two_plate_world()
    wrap_gather, wrap_sub = scorer.make_a1m_closing_wrappers()
    spacing = line_spacing_rad(w.node_density)
    reach = torque.boundary_force_reach_rad(spacing)
    pa, pb = w.plates[0], w.plates[1]
    inp_a = wrap_gather(pa, [pb], spacing, reach, world=w)
    inp_b = wrap_gather(pb, [pa], spacing, reach, world=w)
    ma = wrap_sub(pa, inp_a, reach)
    mb = wrap_sub(pb, inp_b, reach)
    assert np.any(ma)
    assert not np.any(mb)

    # Codex #4: cmd_k_suction_ref runs cleanly uncapped on a single seed.
    out_json = tmp_path / "kref.json"
    args = scorer.build_arg_parser().parse_args([
        "k-suction-ref", "--seeds", "106533960", "--out", str(out_json),
    ])
    args.fn(args)
    loaded = json.loads(out_json.read_text())
    assert loaded["pooled_unit_rms_rad_per_yr"] > 1e15


def test_established_slab_age_counts_only_fresh_attached_slabs_past_150km():
    def front(onset_myr, c_km, length_m, **over):
        values = dict(
            inactive_since_years=float("nan"), attached_side=2, plate_ids=(1, 2), length_m=length_m,
            onset_a_years=float("nan"), onset_b_years=onset_myr * 1e6, initial_slab_a=False, initial_slab_b=False,
        )
        values.update(over)
        return SimpleNamespace(side_c=lambda plate_id: c_km * 1e3 if plate_id == 2 else 0.0, **values)

    world = SimpleNamespace(elapsed_years=100e6, contact_fronts=[
        front(60.0, 150.0, 1.0e6),  # 40 Myr, exactly at the threshold
        front(50.0, 400.0, 3.0e6),  # 50 Myr, carries the weighted median
        front(95.0, 149.0, 4.0e6),  # too little consumed
        front(1.0, 900.0, 9.0e6, initial_slab_b=True),  # seeded
        front(1.0, 900.0, 9.0e6, inactive_since_years=99e6),
        front(1.0, 900.0, 9.0e6, attached_side=-1),
    ])
    row = scorer.established_slab_ages(world)
    assert row["established_slab_age_median_myr"] == pytest.approx(50.0)
    assert row["established_slab_age_fail_closed"] is False
    assert row["established_slab_length_share"] == pytest.approx(0.5)
    assert row["fresh_attached_slab_age_median_myr"] == pytest.approx(5.0)

    world.contact_fronts = [front(95.0, 149.0, 4.0e6)]
    empty = scorer.established_slab_ages(world)
    assert empty["established_slab_age_fail_closed"] is True
    assert math.isnan(empty["established_slab_age_median_myr"])
    rows = [{"myr": 100.0, **row}, {"myr": 100.0, **empty}]
    agg = scorer._aggregate_sample_rows(rows)
    assert agg["established_slab_age_fail_closed_count"] == 1
    assert agg["established_slab_age_median_myr"] == pytest.approx(50.0)

