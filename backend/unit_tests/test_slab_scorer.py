"""Unit tests for RFC 0023 Gate G0 (#1173): held-out seed preregistration, solve-time capture hook in `torque.py`,
and `bin/debug/slab_scorer.py` (partial, disjoint, overlapping and unevenly sampled sides; 3 Myr episode gap restart;
longest-parent merge age and lineage inheritance; smearing watch; non-attached consumption; S1w and S2)."""

from __future__ import annotations

import copy
import json
import subprocess
import sys
from pathlib import Path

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
