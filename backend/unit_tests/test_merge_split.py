import numpy as np
import pytest
from scipy.spatial import cKDTree

from app import collision_polarity, geometry, mantle, merge_split
from app import plates as plates_mod
from app.elevation_lines import line_spacing_rad
from app.plates import node_components
from app.sparse_quad_patch import pack_cell_keys
from app.world import World

from .quad_fixtures import lobed_plate, quad_plate, row_plate


def _test_plate(plate_id, seed_xyz, crust_type, theta, elevation, rows=range(1)):
    """A row of cells at the plate's own (phi=0, `theta`) positions (see
    `quad_fixtures.row_plate`), at reference Hc/Hm for `crust_type`. `elevation` may be a
    scalar (broadcast) or a per-node array."""
    elevation = np.asarray(elevation, dtype=float)
    count = len(theta) * len(rows)
    elevation = np.full(count, float(elevation)) if elevation.ndim == 0 else np.tile(elevation, len(rows))
    return row_plate(plate_id, crust_type, theta, frame=geometry.plate_frame_from_seed(seed_xyz), rows=rows, elevation=elevation)


def _converging_omega_pair(rate_cm_per_yr=5.0):
    """omega for (keep, absorb) such that -- given absorb is seeded at a small *positive*
    angle from keep around +z (see the tiny_angle rotation below) -- each plate's material
    moves toward the other's, matching test_boundary.py's closing-rate sign convention."""
    rate = mantle.cm_per_yr_to_rad_per_yr(rate_cm_per_yr)
    return np.array([0.0, 0.0, rate]), np.array([0.0, 0.0, -rate])


def _converging_pair_world(seed=123, keep_type="continental"):
    # See test_find_continental_collision_pairs_detects_close_and_converging_plates for why
    # these offsets are fractions of MERGE_CONTACT_DISTANCE_RAD rather than hardcoded angles.
    d = merge_split.MERGE_CONTACT_DISTANCE_RAD
    # Two rows each, so the contact band holds more than MERGE_MIN_CONTACT_NODES nodes.
    keep = _test_plate(0, [1.0, 0.0, 0.0], keep_type, np.linspace(-d, 0.0, 6), np.zeros(6), rows=range(2))
    seed_absorb = geometry.rotate_vectors(
        np.array([1.0, 0.0, 0.0])[None, :], axis=np.array([0.0, 0.0, 1.0]), angle=d * 0.3
    )[0]
    absorb = _test_plate(1, seed_absorb, "continental", np.linspace(-d * 0.2, d * 0.2, 6), np.full(6, 50.0), rows=range(2))
    keep_omega, absorb_omega = _converging_omega_pair()
    keep.set_omega(keep_omega)
    absorb.set_omega(absorb_omega)
    return World(seed=seed, plates=[keep, absorb], next_plate_id=2)


def test_remove_defunct_plates_drops_empty_and_negligible_plates():
    survives = _test_plate(0, [1.0, 0.0, 0.0], "oceanic", [0.0, 0.1, 0.2, 0.3], [1.0, 2.0, 3.0, 4.0])
    empty = quad_plate(1, "oceanic", keys=np.zeros(0, dtype=np.int64))
    # Fewer cells than can form a real 2D patch counts as "no land left" too, not just zero
    # cells (see Plate.has_negligible_territory).
    sliver = _test_plate(2, [1.0, 0.0, 0.0], "oceanic", [0.0, 0.1, 0.2], [1.0, 2.0, 3.0])
    world = World(seed=0, plates=[survives, empty, sliver])

    merge_split.remove_defunct_plates(world)
    assert [p.plate_id for p in world.plates] == [0]


def test_find_continental_collision_pairs_detects_close_and_converging_plates():
    # Every offset here is a fraction of MERGE_CONTACT_DISTANCE_RAD, not a hardcoded
    # absolute angle -- stays valid regardless of TARGET_LINE_SPACING_RAD (which that
    # constant scales with). Non-interleaved: keep's world-angle range ([-d, 0]) sits
    # entirely left of absorb's ([0.1d, 0.5d]), so nearest-neighbor pairing is unambiguous
    # and every closing-rate sign comes out consistent (an earlier version of this test used
    # symmetric, overlapping ranges around each plate's own seed, which interleaved the two
    # point sets and made nearest-neighbor pairing -- and therefore the sign of the closing
    # rate -- inconsistent from point to point). Most, but not all, of keep's points end up
    # within d of their nearest absorb point -- comfortably above MERGE_MIN_CONTACT_NODES.
    d = merge_split.MERGE_CONTACT_DISTANCE_RAD
    # Two rows each, so the contact band holds more than MERGE_MIN_CONTACT_NODES nodes.
    keep = _test_plate(0, [1.0, 0.0, 0.0], "continental", np.linspace(-d, 0.0, 6), np.zeros(6), rows=range(2))
    seed_absorb = geometry.rotate_vectors(
        np.array([1.0, 0.0, 0.0])[None, :], axis=np.array([0.0, 0.0, 1.0]), angle=d * 0.3
    )[0]
    absorb = _test_plate(1, seed_absorb, "continental", np.linspace(-d * 0.2, d * 0.2, 6), np.full(6, 50.0), rows=range(2))
    keep_omega, absorb_omega = _converging_omega_pair()
    keep.set_omega(keep_omega)
    absorb.set_omega(absorb_omega)

    world = World(seed=0, plates=[keep, absorb], next_plate_id=2)
    pairs = merge_split.find_continental_collision_pairs(world)
    assert (0, 1) in pairs


def test_find_continental_collision_pairs_ignores_close_but_not_converging_plates():
    """The actual bug this guards against: plates.py's tiling has no gaps, so any two
    neighboring plates are already touching the moment they're generated, regardless of
    whether that boundary is convergent, divergent, or transform. Proximity with zero (or
    non-convergent) relative motion must not be treated as a collision -- confirmed
    directly to fire on the very first simulation step, for any `years`, before this check
    was added."""
    theta = np.linspace(-0.01, 0.01, 5)
    keep = _test_plate(0, [1.0, 0.0, 0.0], "continental", theta, np.zeros(5))

    tiny_angle = merge_split.MERGE_CONTACT_DISTANCE_RAD * 0.3
    seed_absorb = geometry.rotate_vectors(
        np.array([1.0, 0.0, 0.0])[None, :], axis=np.array([0.0, 0.0, 1.0]), angle=tiny_angle
    )[0]
    absorb = _test_plate(1, seed_absorb, "continental", theta, np.full(5, 50.0))
    # Both plates motionless -- close, but nothing is actually colliding.
    world = World(seed=0, plates=[keep, absorb], next_plate_id=2)
    assert merge_split.find_continental_collision_pairs(world) == []


def test_find_continental_collision_pairs_ignores_far_plates():
    theta = np.linspace(-0.01, 0.01, 5)
    keep = _test_plate(0, [1.0, 0.0, 0.0], "continental", theta, np.zeros(5))
    far = _test_plate(1, [0.0, 1.0, 0.0], "continental", theta, np.zeros(5))
    keep_omega, far_omega = _converging_omega_pair()
    keep.set_omega(keep_omega)
    far.set_omega(far_omega)
    world = World(seed=0, plates=[keep, far], next_plate_id=2)
    assert merge_split.find_continental_collision_pairs(world) == []


def test_find_continental_collision_pairs_ignores_oceanic():
    theta = np.linspace(-0.01, 0.01, 5)
    tiny_angle = merge_split.MERGE_CONTACT_DISTANCE_RAD * 0.3
    seed_absorb = geometry.rotate_vectors(
        np.array([1.0, 0.0, 0.0])[None, :], axis=np.array([0.0, 0.0, 1.0]), angle=tiny_angle
    )[0]
    keep = _test_plate(0, [1.0, 0.0, 0.0], "oceanic", theta, np.zeros(5))
    absorb = _test_plate(1, seed_absorb, "continental", theta, np.zeros(5))
    keep_omega, absorb_omega = _converging_omega_pair()
    keep.set_omega(keep_omega)
    absorb.set_omega(absorb_omega)
    world = World(seed=0, plates=[keep, absorb], next_plate_id=2)
    assert merge_split.find_continental_collision_pairs(world) == []


def test_collision_does_not_merge_before_sustained_threshold():
    world = _converging_pair_world()
    threshold = merge_split._collision_threshold_years(world.seed, (0, 1))
    step_years = 5_000_000

    years_run = 0.0
    while years_run + step_years < threshold:
        events = merge_split.apply_topology_changes(world, step_years)
        years_run += step_years
        assert len(world.plates) == 2, f"merged early at {years_run} of {threshold} years"
        assert not any("merged" in e for e in events)


def test_collision_merges_once_sustained_threshold_is_crossed(monkeypatch):
    # This test isolates the sustained-duration mechanism -- neutralize the independent
    # size-based probability gate (see merge_split._merge_probability), since a synthetic
    # 2-plate world makes any pair's combined share of total world nodes trivially large.
    monkeypatch.setattr(merge_split, "MERGE_SIZE_UNLIKELY_FRACTION", 1e9)
    world = _converging_pair_world()
    threshold = merge_split._collision_threshold_years(world.seed, (0, 1))

    # Run right up to (but not past) the threshold first...
    step_years = 5_000_000
    years_run = 0.0
    while years_run + step_years < threshold:
        merge_split.apply_topology_changes(world, step_years)
        years_run += step_years
    assert len(world.plates) == 2

    # ...then one more step should cross it.
    events = merge_split.apply_topology_changes(world, step_years * 2)
    assert len(world.plates) == 1
    assert any("merged" in e and "million years" in e for e in events)


def test_collision_progress_resets_if_convergence_stops(monkeypatch):
    # Neutralize the merge roll entirely (see merge_split._merge_probability) -- this test is
    # isolating collision_progress's own bookkeeping, not whether a merge actually completes,
    # and COLLISION_MERGE_MIN_YEARS == 0 means the pair below could otherwise legitimately
    # merge within the first 10M-year step, which would empty collision_progress for a
    # different reason (the pair became one plate) than the one this test means to check.
    monkeypatch.setattr(merge_split, "_merge_probability", lambda world, pair: 0.0)
    world = _converging_pair_world()
    merge_split.apply_topology_changes(world, 10_000_000)
    assert (0, 1) in world.collision_progress

    # Convergence stops (both plates now motionless) -- progress must be dropped, not paused.
    for p in world.plates:
        p.set_omega(np.zeros(3))
    merge_split.apply_topology_changes(world, 10_000_000)
    assert (0, 1) not in world.collision_progress


def _cratonic_pair_world():
    world = _converging_pair_world()
    for p in world.plates:
        p.set_fields_on_plate(craton_crust_m=p.collect("crustal_thickness_m"))
    return world


def _topology_step(world, years=10_000_000):
    # The prepass that freezes this step's contacts, then topology, as world.step_world runs them.
    collision_polarity.observe_contacts(world, years)
    world.elapsed_years += years
    merge_split.apply_topology_changes(world, years)


def test_jammed_pair_keeps_collision_time_when_closing_stalls(monkeypatch):
    # RFC 0008 solution 5 (#401): a craton jam braking the contact below the closing threshold
    # must not reset the clock that would fuse it; separating still does.
    monkeypatch.setattr(merge_split, "_merge_probability", lambda world, pair: 0.0)
    world = _cratonic_pair_world()
    _topology_step(world)
    assert world.collision_progress[(0, 1)] == 10_000_000

    for p in world.plates:
        p.set_omega(np.zeros(3))
    _topology_step(world)
    assert merge_split.find_continental_collision_pairs(world) == []
    assert merge_split.find_jammed_pairs(world)[(0, 1)] > 0.0
    assert world.collision_progress[(0, 1)] == 20_000_000

    keep_omega, absorb_omega = _converging_omega_pair()
    world.plates[0].set_omega(-keep_omega)
    world.plates[1].set_omega(-absorb_omega)
    _topology_step(world)
    assert (0, 1) not in merge_split.find_jammed_pairs(world)
    assert (0, 1) not in world.collision_progress


def test_jammed_pair_rolls_for_merge_while_stalled(monkeypatch):
    monkeypatch.setattr(merge_split, "MERGE_SIZE_UNLIKELY_FRACTION", 1e9)
    world = _cratonic_pair_world()
    for p in world.plates:
        p.set_omega(np.zeros(3))
    world.collision_progress[(0, 1)] = merge_split._collision_threshold_years(world.seed, (0, 1)) + 1
    _topology_step(world)
    assert len(world.plates) == 1


def test_jammed_pair_is_dropped_when_a_plate_vanishes_after_the_prepass():
    # The jam map is the prepass's; topology removes defunct plates after it. A pair whose
    # plate is gone must not be kept, or its merge roll looks up a missing plate (#435 review).
    world = _cratonic_pair_world()
    for p in world.plates:
        p.set_omega(np.zeros(3))
    collision_polarity.observe_contacts(world, 10_000_000)
    assert (0, 1) in merge_split.find_jammed_pairs(world)
    world.collision_progress[(0, 1)] = merge_split._collision_threshold_years(world.seed, (0, 1)) + 1
    world.plates = [p for p in world.plates if p.plate_id != 1]

    merge_split.update_collision_progress(world, 10_000_000)

    assert world.collision_progress == {}


def test_a_jam_alone_does_not_start_collision_time():
    world = _cratonic_pair_world()
    for p in world.plates:
        p.set_omega(np.zeros(3))
    _topology_step(world)
    assert (0, 1) in merge_split.find_jammed_pairs(world)
    assert world.collision_progress == {}


def test_find_jammed_pairs_needs_enough_jammed_nodes_both_sides_and_no_divergence():
    from types import SimpleNamespace

    PairContact = collision_polarity.PairContact
    n = merge_split.MERGE_MIN_CONTACT_NODES
    diverging = -2.0 * merge_split.TRANSFORM_RATE_THRESHOLD
    contacts = {
        (0, 1): PairContact(sides=2, nodes=4 * n, jammed=n, edge=2, edge_closing_rad_per_yr=0.0),
        (0, 2): PairContact(sides=2, nodes=4 * n, jammed=n - 1),
        (0, 3): PairContact(sides=1, nodes=4 * n, jammed=n),
        (0, 4): PairContact(sides=2, nodes=4 * n, jammed=n, edge=2, edge_closing_rad_per_yr=2 * diverging),
    }
    world = SimpleNamespace(collision_polarity_frame=SimpleNamespace(contacts=contacts))
    assert merge_split.find_jammed_pairs(world) == {(0, 1): 0.25}
    assert merge_split.find_jammed_pairs(SimpleNamespace(collision_polarity_frame=None)) == {}


def test_apply_topology_changes_merges_at_most_one_pair_per_call(monkeypatch):
    # This test isolates the "at most one merge per call" cap -- neutralize the independent
    # size-based probability gate (see merge_split._merge_probability), since a synthetic
    # 3-plate world makes any pair's combined share of total world nodes trivially large.
    monkeypatch.setattr(merge_split, "MERGE_SIZE_UNLIKELY_FRACTION", 1e9)
    # Three mutually close, mutually converging continental plates clustered together --
    # every pairwise combination should register as a collision candidate.
    theta = np.linspace(-0.003, 0.003, 6)
    seeds = [
        [1.0, 0.0, 0.0],
        geometry.rotate_vectors(np.array([1.0, 0.0, 0.0])[None, :], np.array([0.0, 0.0, 1.0]), 0.005)[0],
        geometry.rotate_vectors(np.array([1.0, 0.0, 0.0])[None, :], np.array([0.0, 0.0, 1.0]), 0.010)[0],
    ]
    rate = mantle.cm_per_yr_to_rad_per_yr(5.0)
    omegas = [np.array([0.0, 0.0, rate]), np.zeros(3), np.array([0.0, 0.0, -rate])]
    plates = [
        _test_plate(i, seeds[i], "continental", theta, np.zeros(6)) for i in range(3)
    ]
    for p, om in zip(plates, omegas):
        p.set_omega(om)
    world = World(seed=7, plates=plates, next_plate_id=3)

    pairs = merge_split.find_continental_collision_pairs(world)
    assert len(pairs) >= 2, f"expected at least 2 candidate pairs to test the cap, got {pairs}"

    # Force every candidate pair to already be past its merge threshold.
    for pair in pairs:
        world.collision_progress[pair] = merge_split._collision_threshold_years(world.seed, pair) + 1
    events = merge_split.apply_topology_changes(world, 1_000_000)

    assert len(world.plates) == 2  # exactly one merge happened, not a cascade
    assert sum("merged" in e for e in events) == 1


def test_merge_plates_leaves_one_plate_with_nonzero_nodes():
    theta = np.linspace(-0.01, 0.01, 5)
    keep = _test_plate(0, [1.0, 0.0, 0.0], "continental", theta, np.zeros(5))
    tiny_angle = merge_split.MERGE_CONTACT_DISTANCE_RAD * 0.3
    seed_absorb = geometry.rotate_vectors(
        np.array([1.0, 0.0, 0.0])[None, :], axis=np.array([0.0, 0.0, 1.0]), angle=tiny_angle
    )[0]
    absorb = _test_plate(1, seed_absorb, "continental", theta, np.full(5, 50.0))
    world = World(seed=0, plates=[keep, absorb], next_plate_id=2)

    merge_split.merge_plates(world, id_keep=0, id_absorb=1)

    assert [p.plate_id for p in world.plates] == [0]
    assert world.plates[0].node_count() > 0


def test_merge_plates_books_stacked_material_it_could_not_place(monkeypatch):
    # Issue #276: material a merge leaves above its column (stacked past the suture cap with
    # nowhere to go) is booked as collision subduction, not left for erosion to clip.
    from app import continental_ledger

    theta = np.linspace(-0.01, 0.01, 5)
    keep = _test_plate(0, [1.0, 0.0, 0.0], "continental", theta, np.zeros(5))
    seed_absorb = geometry.rotate_vectors(
        np.array([1.0, 0.0, 0.0])[None, :], axis=np.array([0.0, 0.0, 1.0]), angle=merge_split.MERGE_CONTACT_DISTANCE_RAD * 0.3
    )[0]
    absorb = _test_plate(1, seed_absorb, "continental", theta, np.full(5, 50.0))
    world = World(seed=0, plates=[keep, absorb], next_plate_id=2)
    continental_ledger.ensure_initialized(world)
    real_merge = type(keep).merge_with

    def merge_leaving_excess(self, *args):
        real_merge(self, *args)
        self.set_fields_on_plate(continental_material_m=self.collect("crustal_thickness_m") + 100.0)

    monkeypatch.setattr(type(keep), "merge_with", merge_leaving_excess)

    merge_split.merge_plates(world, id_keep=0, id_absorb=1)

    merged = world.plates[0]
    assert np.allclose(merged.collect("continental_material_m"), merged.collect("crustal_thickness_m"))
    expected = 100.0 * float(merged.accounting_areas_m2(line_spacing_rad(world.node_density)).sum())
    assert world.continental_material_ledger["collision_subducted_m3"] == pytest.approx(expected)


def test_merge_plates_does_not_claim_another_plates_territory():
    """Old bug: a merge only checked distance to the merging pair's own old points, so if
    either parent carried a stray far-flung node (as a plate that's already been through an
    earlier merge can), it would claim ground near that stray point even where a completely
    unrelated, still-living plate already owns the space -- confirmed directly as the cause
    of large cross-plate node overlap in a real, long-run save file."""
    theta = np.linspace(-0.01, 0.01, 5)
    keep = _test_plate(0, [1.0, 0.0, 0.0], "continental", theta, np.zeros(5))
    tiny_angle = merge_split.MERGE_CONTACT_DISTANCE_RAD * 0.3
    seed_absorb = geometry.rotate_vectors(
        np.array([1.0, 0.0, 0.0])[None, :], axis=np.array([0.0, 0.0, 1.0]), angle=tiny_angle
    )[0]

    # A bystander plate on the opposite side of the sphere, with no relation to keep/absorb's
    # actual collision. Give `absorb` one stray cell right at the bystander's own seed -- the
    # centre of cube face 2 in absorb's frame -- standing in for a scattered leftover point a
    # plate that's already been through a prior merge can carry.
    bystander_seed = np.array([-1.0, 0.0, 0.0])
    bystander = _test_plate(2, bystander_seed, "continental", theta, np.zeros(5))
    proto = _test_plate(1, seed_absorb, "continental", theta, np.full(5, 50.0))
    n = proto.cells_per_edge
    stray = pack_cell_keys(np.array([2]), np.array([n // 2]), np.array([n // 2]))
    absorb = quad_plate(
        1, "continental", frame=proto.frame, n=n, keys=np.concatenate([proto.cell_keys, stray]),
        elevation=np.full(6, 50.0),
    )

    world = World(seed=0, plates=[keep, absorb, bystander], next_plate_id=3)
    bystander_points_before, _ = bystander.all_points_and_elevation()

    merge_split.merge_plates(world, id_keep=0, id_absorb=1)

    merged = next(p for p in world.plates if p.plate_id == 0)
    merged_points, _ = merged.all_points_and_elevation()
    bystander_after = next(p for p in world.plates if p.plate_id == 2)
    bystander_points_after, _ = bystander_after.all_points_and_elevation()

    # bystander is untouched by the merge...
    assert bystander_points_after.shape == bystander_points_before.shape
    assert np.allclose(np.sort(bystander_points_after, axis=0), np.sort(bystander_points_before, axis=0))

    # ...and the merged plate didn't claim anything near bystander's territory, even though
    # the stray node planted right at bystander's seed would have made it do so under the old
    # (merging-pair-only) exclusivity check.
    spacing_rad = line_spacing_rad(world.node_density)
    dist, _ = cKDTree(bystander_points_after).query(merged_points)
    assert dist.min() > 1.2 * spacing_rad


def test_merge_probability_decreases_with_combined_size_and_floors():
    theta = np.linspace(-0.01, 0.01, 5)
    small_a = _test_plate(0, [1.0, 0.0, 0.0], "continental", theta, np.zeros(5))
    small_b = _test_plate(1, [1.0, 0.0, 0.0], "continental", theta, np.zeros(5))
    filler = _test_plate(2, [0.0, 1.0, 0.0], "continental", np.linspace(-0.01, 0.01, 500), np.zeros(500))
    world = World(seed=0, plates=[small_a, small_b, filler], next_plate_id=3)

    small_pair_probability = merge_split._merge_probability(world, (0, 1))
    # small combined share of a big filler-padded world -- MERGE_PROBABILITY_SCALE is the
    # ceiling every pair's own probability is scaled against (see that constant's own
    # comment), so "near-certain" now reads as near that ceiling, not near 1.0.
    assert small_pair_probability > 0.85 * merge_split.MERGE_PROBABILITY_SCALE

    big_a = _test_plate(3, [1.0, 0.0, 0.0], "continental", np.linspace(-0.01, 0.01, 5000), np.zeros(5000))
    big_b = _test_plate(4, [1.0, 0.0, 0.0], "continental", np.linspace(-0.01, 0.01, 5000), np.zeros(5000))
    world_dominant = World(seed=0, plates=[big_a, big_b, filler], next_plate_id=5)
    big_pair_probability = merge_split._merge_probability(world_dominant, (3, 4))
    # combined share well past the unlikely threshold, so this bottoms out at the (scaled) floor
    assert np.isclose(big_pair_probability, merge_split.MERGE_PROBABILITY_FLOOR * merge_split.MERGE_PROBABILITY_SCALE)

    assert big_pair_probability < small_pair_probability


def test_maybe_split_plate_returns_none_for_small_plate():
    small = _test_plate(0, [1.0, 0.0, 0.0], "continental", [0.0, 0.1], [0.0, 0.0])
    world = World(seed=0, plates=[small], mantle_centers=[], next_plate_id=1)
    assert merge_split.maybe_split_plate(world, small) is None


def test_refine_split_cut_recovers_a_clean_spatial_split_from_noisy_labels():
    """GH #119: k-means clusters on velocity alone, so a node whose local flow sample is
    merely noisy relative to its true regime can be mislabeled even though it sits deep inside
    one spatial half -- fitting straight from those labels gives a daughter's Euler pole a
    spatially-intermingled body, and the great-circle cut plate.split() actually uses (fit
    from the same labels' centroids) is a poor separator too. Simulate that noise directly on
    a mask (bypassing k-means/velocities entirely) and confirm _refine_split_cut's alternating
    "refit the great circle from the current halves' centroids" / "resort every node to
    whichever side it's actually on" recovers the true spatially-contiguous split rather than
    carrying the scrambled labels through to the cut and the pole fit."""
    seed_xyz = np.array([1.0, 0.0, 0.0])
    frame = geometry.plate_frame_from_seed(seed_xyz)
    n = 2000
    theta = np.linspace(-0.5, 0.5, n)
    points = geometry.to_world(frame, geometry.local_xyz(np.zeros(n), theta))

    true_mask = theta < 0
    rng = np.random.default_rng(0)
    scrambled = true_mask.copy()
    flip_idx = rng.choice(n, size=round(0.15 * n), replace=False)
    scrambled[flip_idx] = ~scrambled[flip_idx]
    assert np.sum(scrambled != true_mask) > 0.1 * n  # the scramble actually did something

    refined = merge_split._refine_split_cut(points, scrambled)
    assert refined is not None
    mask_a, cut_normal = refined
    assert np.isclose(np.linalg.norm(cut_normal), 1.0)  # a genuine unit normal, not degenerate
    # Recovers the true theta=0 spatial split (mod which side is "a") to within a node or two
    # at the boundary -- nowhere close to the ~15% of nodes the scramble actually flipped.
    disagreement = min(np.sum(mask_a != true_mask), np.sum(mask_a != ~true_mask))
    assert disagreement <= 2


def _engineered_split_world():
    """The `test_maybe_split_plate_splits_under_engineered_flow_divergence` setup, shared with
    the rift-failure tests: the same split-eligible plate + engineered flow."""
    seed_xyz = np.array([1.0, 0.0, 0.0])
    frame = geometry.plate_frame_from_seed(seed_xyz)
    plate = _split_eligible_plate(0, seed_xyz)
    strong_rate = mantle.MANTLE_FLOW_REFERENCE_RATE * 20
    # Offset in *phi* (not just mirrored in theta) and same-signed, not opposite-signed: a
    # west/east-mirrored, opposite-strength pair (the original shape here) makes the whole
    # velocity field odd-symmetric about theta=0, so the west and east halves are point
    # reflections of each other and *always* fit to the same fit_euler_pole regardless of
    # placement/strength/falloff -- a single rigid rotation fits each half equally poorly (or
    # well), so there's no genuine two-regime split for a great-circle cut to find. The
    # pre-GH-119 code never noticed, because it fit each daughter's pole from k-means's raw
    # (velocity-only) label mask rather than from the actual geometric halves plate.split()
    # produces -- exactly the inconsistency that issue tracks. This phi-offset pair gives two
    # halves whose independently-fit poles genuinely differ (see the assertion below).
    west_pt = geometry.to_world(frame, geometry.local_xyz(np.array([0.5]), np.array([-0.3]))[0])
    east_pt = geometry.to_world(frame, geometry.local_xyz(np.array([-0.5]), np.array([0.3]))[0])
    centers = [
        mantle.ConvectionCenter(position=west_pt, strength=strong_rate, falloff=0.6),
        mantle.ConvectionCenter(position=east_pt, strength=strong_rate, falloff=0.6),
    ]
    world = World(seed=0, plates=[plate], mantle_centers=centers, next_plate_id=1, node_density=1.0)
    pts, _ = plate.all_points_and_elevation()
    plate.set_omega(mantle.fit_euler_pole(pts, mantle.flow_at(pts, centers)))
    return world, plate


def test_split_cooldown_counts_years_not_steps(monkeypatch):
    """#358: the cooldown is a span of time, so a plate one year short of it can't split
    however many steps that took, and one long step can carry it past."""
    monkeypatch.setattr(merge_split, "RIFT_SUCCESS_PROBABILITY", 1.0)
    world, plate = _engineered_split_world()
    plate.set_age_years(merge_split.SPLIT_MIN_AGE_YEARS - 1.0)
    assert merge_split.maybe_split_plate(world, plate) is None
    assert world.next_plate_id == 1

    plate.advance_age(1.0)
    assert merge_split.maybe_split_plate(world, plate) is not None


def test_apply_topology_changes_ages_plates_by_the_step_length():
    world = _converging_pair_world()
    merge_split.apply_topology_changes(world, 250_000)
    merge_split.apply_topology_changes(world, 750_000)
    assert [p.age_years for p in world.plates] == [1_000_000, 1_000_000]


def test_maybe_split_plate_with_failed_outcome_returns_none_and_resets_cooldown(monkeypatch):
    """A rift that clears every split gate but loses the outcome roll
    (`RIFT_SUCCESS_PROBABILITY`) leaves the plate whole -- no daughter, no plate id consumed
    -- and resets its split cooldown so it doesn't re-roll next step."""
    monkeypatch.setattr(merge_split, "RIFT_SUCCESS_PROBABILITY", 0.0)  # every rift fails
    world, plate = _engineered_split_world()
    nodes_before = plate.node_count()

    result = merge_split.maybe_split_plate(world, plate)

    assert result is None
    assert world.next_plate_id == 1  # no id consumed
    assert plate.age_years == 0.0  # cooldown reset
    assert plate.node_count() == nodes_before  # still one plate, nothing removed


def test_a_failed_rift_thins_the_mobile_cover_with_its_column(monkeypatch):
    """`maybe_split_plate`'s failed-rift branch thins the mobile cover with the column, like
    the craton, and books it to the cover ledger (issue #302)."""
    from app.hydroclimate import mobile_cover

    monkeypatch.setattr(merge_split, "RIFT_SUCCESS_PROBABILITY", 0.0)  # every rift fails
    world, plate = _engineered_split_world()
    n = plate.node_count()
    plate.set_fields_on_plate(mobile_cover_m=np.full(n, 200.0), mobile_cover_continental_m=np.full(n, 50.0))
    mobile_cover.ensure_ledger(world)
    hc_before = plate.collect("crustal_thickness_m")

    assert merge_split.maybe_split_plate(world, plate) is None

    ratio = plate.collect("crustal_thickness_m") / hc_before
    assert np.any(ratio < 1.0)
    np.testing.assert_allclose(plate.collect("mobile_cover_m"), 200.0 * ratio)
    np.testing.assert_allclose(plate.collect("mobile_cover_continental_m"), 50.0 * ratio)
    assert world.mobile_cover_ledger["rift_thinned_m3"] > 0.0
    assert abs(mobile_cover.balance_error_m3(world)) <= 1e-9 * mobile_cover.surface_volume_m3(world)


def test_a_failed_rift_thins_continental_material_with_its_column(monkeypatch):
    """Issue #276: the failed-rift branch thins the continental tracer with the column too,
    booked as `rift_thinned_m3`, rather than leaving it above Hc for erosion to clip."""
    from app import continental_ledger

    monkeypatch.setattr(merge_split, "RIFT_SUCCESS_PROBABILITY", 0.0)
    world, plate = _engineered_split_world()
    hc_before = plate.collect("crustal_thickness_m")
    plate.set_fields_on_plate(continental_material_m=0.5 * hc_before)
    continental_ledger.ensure_initialized(world)

    assert merge_split.maybe_split_plate(world, plate) is None

    hc = plate.collect("crustal_thickness_m")
    assert np.any(hc < hc_before)
    np.testing.assert_allclose(plate.collect("continental_material_m"), 0.5 * hc)
    assert world.continental_material_ledger["rift_thinned_m3"] > 0.0
    assert abs(continental_ledger.balance_error_m3(world)) <= 1e-9 * continental_ledger.surface_volume_m3(world)


def test_a_failed_rift_resists_a_craton_and_books_its_loss_and_cut_to_the_failed_rift_path(monkeypatch):
    """RFC 0003: a failed rift thins full-strength craton columns by at most a quarter of the
    plain amount (solution 2), books exactly the craton lost to `rifted_failed_m3` as well as
    `rifted_m3`, and counts its cut with the craton area inside its band (phase 1)."""
    from app import cratons

    monkeypatch.setattr(merge_split, "RIFT_SUCCESS_PROBABILITY", 0.0)
    world, plate = _engineered_split_world()
    hc_before = plate.collect("crustal_thickness_m")
    craton = np.minimum(hc_before, cratons.CRATON_FULL_STRENGTH_HC_M)
    plate.set_fields_on_plate(craton_crust_m=craton)
    full = craton >= cratons.CRATON_FULL_STRENGTH_HC_M
    cratons.ensure_ledger(world)
    before = cratons.plate_volume_m3(world, plate)

    assert merge_split.maybe_split_plate(world, plate) is None

    ledger = world.craton_ledger
    lost = before - cratons.plate_volume_m3(world, plate)
    assert lost > 0.0
    assert ledger["rifted_failed_m3"] == pytest.approx(lost, rel=1e-9)
    assert ledger["rifted_m3"] == ledger["rifted_failed_m3"]
    assert (ledger["failed_rift_cuts"], ledger["failed_rift_cuts_through_craton"], ledger["split_cuts"]) == (1.0, 1.0, 0.0)
    assert 0.0 < ledger["failed_rift_band_craton_area_m2"] == ledger["failed_rift_band_area_m2"]
    thinned = 1.0 - plate.collect("crustal_thickness_m") / hc_before
    assert np.any(full & (thinned > 0.0))
    assert np.all(thinned[full] <= (1.0 - cratons.CRATON_RIFT_RESISTANCE) * merge_split.FAILED_RIFT_THINNING_FRACTION + 1e-12)


def test_a_split_counts_its_cut_and_whether_the_band_holds_craton(monkeypatch):
    from app import cratons

    monkeypatch.setattr(merge_split, "RIFT_SUCCESS_PROBABILITY", 1.0)
    world, plate = _engineered_split_world()
    cratons.ensure_ledger(world)

    assert merge_split.maybe_split_plate(world, plate) is not None

    ledger = world.craton_ledger
    assert (ledger["split_cuts"], ledger["split_cuts_through_craton"], ledger["failed_rift_cuts"]) == (1.0, 0.0, 0.0)
    assert ledger["split_band_area_m2"] > 0.0
    assert ledger["split_band_craton_area_m2"] == 0.0


def test_a_merge_books_column_clips_and_unplaceable_craton_to_merge_capped(monkeypatch):
    """RFC 0001 (#441, #443): cap clips and remap volume without capacity are merge losses."""
    from app import cratons

    world, plate = _engineered_split_world()
    hc = plate.collect("crustal_thickness_m")
    plate.set_fields_on_plate(craton_crust_m=hc.copy())
    cratons.ensure_ledger(world)
    world.craton_ledger["initial_m3"] = cratons.live_volume_m3(world)
    capped = np.arange(plate.node_count()) < 5
    unplaced_cells = (np.arange(plate.node_count()) >= 5) & (np.arange(plate.node_count()) < 10)

    def merge_that_caps(w, keep, absorb):
        # Stand in for a merge with both cap loss and craton that had no host-column headroom.
        thinned = plate.collect("crustal_thickness_m")
        thinned[capped] *= 0.5
        craton = plate.collect("craton_crust_m")
        craton[unplaced_cells] *= 0.9
        plate.set_fields_on_plate(crustal_thickness_m=thinned, craton_crust_m=craton)

    monkeypatch.setattr(merge_split, "merge_plates", merge_that_caps)
    merge_split._merge_plates_with_craton_audit(world, plate.plate_id, plate.plate_id)

    ledger = world.craton_ledger
    clipped = float(0.5 * hc[capped] @ plate.node_areas_m2()[capped])
    unplaced = float(0.1 * hc[unplaced_cells] @ plate.node_areas_m2()[unplaced_cells])
    assert ledger["merge_capped_m3"] == pytest.approx(clipped + unplaced, rel=1e-9)
    assert ledger["unattributed_m3"] == 0.0
    assert ledger["delaminated_m3"] == 0.0
    assert abs(cratons.balance_error_m3(world)) <= 1e-9 * ledger["initial_m3"]


def test_maybe_split_plate_splits_under_engineered_flow_divergence(monkeypatch):
    monkeypatch.setattr(merge_split, "RIFT_SUCCESS_PROBABILITY", 1.0)  # this test pins the *cut*, not the outcome roll
    seed_xyz = np.array([1.0, 0.0, 0.0])
    frame = geometry.plate_frame_from_seed(seed_xyz)
    plate = _split_eligible_plate(0, seed_xyz)

    # Two strong convection centers, offset in *phi* (not mirrored in theta) and same-signed
    # (not opposite): a west/east-mirrored, opposite-strength pair makes the whole velocity
    # field odd-symmetric about theta=0, so the west and east halves are point reflections of
    # each other and always fit to the *same* Euler pole -- no genuine two-regime split for a
    # great-circle cut to find, however poorly a single rigid rotation fits the whole plate.
    # See _engineered_split_world's own comment (same shape, reused by the rift-failure
    # tests) for why this matters post-GH-119: daughter poles are now fit from the actual
    # geometric halves plate.split() produces, not from k-means's raw velocity-only labels,
    # so the test field itself has to contain two genuinely different rigid-rotation halves.
    west_pt = geometry.to_world(frame, geometry.local_xyz(np.array([0.5]), np.array([-0.3]))[0])
    east_pt = geometry.to_world(frame, geometry.local_xyz(np.array([-0.5]), np.array([0.3]))[0])
    strong_rate = mantle.MANTLE_FLOW_REFERENCE_RATE * 20
    centers = [
        mantle.ConvectionCenter(position=west_pt, strength=strong_rate, falloff=0.6),
        mantle.ConvectionCenter(position=east_pt, strength=strong_rate, falloff=0.6),
    ]
    # node_density pinned to 1.0 (not DEFAULT_NODE_DENSITY): the plate above is sized to
    # 4 * SPLIT_MIN_NODES total (2x that threshold per resulting half), but maybe_split_plate's
    # own min_nodes scales *up* with node_density (see that function's own comment) -- at
    # DEFAULT_NODE_DENSITY that threshold would be 4x SPLIT_MIN_NODES, well above what either
    # half of this engineered plate has, so the split it's testing for would be rejected.
    world = World(seed=0, plates=[plate], mantle_centers=centers, next_plate_id=1, node_density=1.0)

    points, _ = plate.all_points_and_elevation()
    velocities = mantle.flow_at(points, centers)
    plate.set_omega(mantle.fit_euler_pole(points, velocities))

    result = merge_split.maybe_split_plate(world, plate)
    assert result is not None
    plate_a, plate_b = result
    assert plate_a.plate_id == plate.plate_id
    assert plate_b.plate_id == 1  # drawn from world.next_plate_id
    assert world.next_plate_id == 2

    total_before = plate.node_count()
    total_after = plate_a.node_count() + plate_b.node_count()
    assert total_after == total_before


def _split_eligible_plate(plate_id: int, seed_xyz, rows=range(1)):
    """A continental row of `4 * SPLIT_MIN_NODES` cells per row -- comfortably more than
    2 * SPLIT_MIN_NODES, so each half of a split still clears the threshold -- past its split
    cooldown."""
    plate = _test_plate(plate_id, seed_xyz, "continental", np.linspace(-0.5, 0.5, 4 * merge_split.SPLIT_MIN_NODES), 0.0, rows=rows)
    plate.set_age_years(merge_split.SPLIT_MIN_AGE_YEARS)
    return plate


def _weak_flow_split_world(mult: float):
    """Same engineered-divergence shape as test_maybe_split_plate_splits_under_engineered_
    flow_divergence, but at a *weak* convection strength -- clears the mantle-flow-disagreement
    check (kmeans still finds two opposite-signed velocity clusters) without actually clearing
    SPLIT_RMS_RESIDUAL_THRESHOLD/SPLIT_MIN_POLE_SEPARATION at zero relaxation. A plate this
    small and this weakly split is exactly the case SPLIT_SIZE_CERTAIN_RIFT_RAD's own
    instantaneous-radius relaxation doesn't reach either -- isolating accumulated
    Plate.internal_stress (see merge_split's own "Accumulated breakup stress" comment) as the
    only thing that can still push it over the gate."""
    seed_xyz = np.array([1.0, 0.0, 0.0])
    frame = geometry.plate_frame_from_seed(seed_xyz)
    plate = _split_eligible_plate(0, seed_xyz)

    west_pt = geometry.to_world(frame, geometry.local_xyz(np.array([0.0]), np.array([-0.4]))[0])
    east_pt = geometry.to_world(frame, geometry.local_xyz(np.array([0.0]), np.array([0.4]))[0])
    rate = mantle.MANTLE_FLOW_REFERENCE_RATE * mult
    centers = [
        mantle.ConvectionCenter(position=west_pt, strength=rate, falloff=0.3),
        mantle.ConvectionCenter(position=east_pt, strength=-rate, falloff=0.3),
    ]
    world = World(seed=0, plates=[plate], mantle_centers=centers, next_plate_id=1, node_density=1.0)
    points, _ = plate.all_points_and_elevation()
    plate.set_omega(mantle.fit_euler_pole(points, mantle.flow_at(points, centers)))
    return world, plate


def test_maybe_split_plate_is_not_eligible_on_weak_flow_divergence_alone(monkeypatch):
    monkeypatch.setattr(merge_split, "RIFT_SUCCESS_PROBABILITY", 1.0)
    world, plate = _weak_flow_split_world(mult=1.0)
    assert plate.internal_stress == 0.0  # a fresh Plate starts unstressed
    assert merge_split.maybe_split_plate(world, plate) is None


def test_accumulated_stress_alone_can_push_a_weak_split_over_the_gate(monkeypatch):
    """The same plate/flow field as the previous (negative) test -- only `internal_stress`
    differs -- now splits, because STRESS_CERTAIN_RIFT-level accumulated stress relaxes the
    residual/pole-separation gates independently of the plate's own (here, small) angular
    radius. Confirms `Plate.internal_stress` is a genuine second channel into the split gate,
    not just cosmetic state."""
    monkeypatch.setattr(merge_split, "RIFT_SUCCESS_PROBABILITY", 1.0)
    world, plate = _weak_flow_split_world(mult=1.0)
    plate.set_internal_stress(merge_split.STRESS_CERTAIN_RIFT)

    result = merge_split.maybe_split_plate(world, plate)

    assert result is not None
    plate_a, plate_b = result
    # A completed rift fully releases the pressure that drove it -- both daughters start over.
    assert plate_a.internal_stress == 0.0
    assert plate_b.internal_stress == 0.0


def test_maybe_split_plate_with_failed_outcome_halves_accumulated_stress(monkeypatch):
    monkeypatch.setattr(merge_split, "RIFT_SUCCESS_PROBABILITY", 0.0)  # every rift fails
    world, plate = _engineered_split_world()
    plate.set_internal_stress(2.0)

    result = merge_split.maybe_split_plate(world, plate)

    assert result is None
    assert plate.internal_stress == 1.0  # halved, not zeroed -- see FAILED_RIFT_STRESS_RELIEF


def test_accumulate_plate_stress_grows_with_plate_radius():
    small = _test_plate(0, [1.0, 0.0, 0.0], "continental", np.linspace(-0.05, 0.05, 6), np.zeros(6))
    big = _test_plate(1, [-1.0, 0.0, 0.0], "continental", np.linspace(-0.7, 0.7, 200), np.zeros(200))
    world = World(seed=0, plates=[small, big], mantle_centers=[], next_plate_id=2, node_density=1.0)

    merge_split.accumulate_plate_stress(world, years=1_000_000.0, overlap={})

    assert small.internal_stress > 0.0  # background rate is strictly positive for any real plate
    assert big.internal_stress > small.internal_stress


def test_accumulate_plate_stress_decays_without_renewed_forcing():
    plate = _test_plate(0, [1.0, 0.0, 0.0], "continental", np.linspace(-0.05, 0.05, 6), np.zeros(6))
    plate.set_internal_stress(10.0)
    world = World(seed=0, plates=[plate], mantle_centers=[], next_plate_id=1, node_density=1.0)

    merge_split.accumulate_plate_stress(world, years=50_000_000.0, overlap={})

    # A small plate's own background accumulation is tiny -- over a long enough span with no
    # overlap, decay should win out and the accumulator should fall, not keep climbing.
    assert plate.internal_stress < 10.0


def test_accumulate_plate_stress_from_overlap_favours_the_larger_plate_in_the_pair():
    """Two plates overlapping each other by the same fraction of their own nodes -- the
    *larger* one (relative_largeness > 0.5) should accumulate more of the overlap-driven
    top-up than the smaller one it's overriding, not an equal split."""
    small = _test_plate(0, [1.0, 0.0, 0.0], "continental", np.linspace(-0.05, 0.05, 6), np.zeros(6))
    big = _test_plate(1, [-1.0, 0.0, 0.0], "continental", np.linspace(-0.7, 0.7, 200), np.zeros(200))
    world = World(seed=0, plates=[small, big], mantle_centers=[], next_plate_id=2, node_density=1.0)

    overlap = {
        0: {"overlap_mask": np.ones(small.node_count(), dtype=bool), "by_partner": {1: small.node_count()}},
        1: {"overlap_mask": np.ones(big.node_count(), dtype=bool), "by_partner": {0: big.node_count()}},
    }
    merge_split.accumulate_plate_stress(world, years=1_000_000.0, overlap=overlap)

    # Isolate the overlap term: subtract off each plate's own from-radius background stress
    # (computed the same way accumulate_plate_stress does) so only the overlap-driven,
    # size-biased top-up is being compared.
    def _background_only(p):
        w = World(seed=0, plates=[p], mantle_centers=[], next_plate_id=1, node_density=1.0)
        merge_split.accumulate_plate_stress(w, years=1_000_000.0, overlap={})
        return p.internal_stress

    small_overlap_component = small.internal_stress - _background_only(_test_plate(0, [1.0, 0.0, 0.0], "continental", np.linspace(-0.05, 0.05, 6), np.zeros(6)))
    big_overlap_component = big.internal_stress - _background_only(_test_plate(1, [-1.0, 0.0, 0.0], "continental", np.linspace(-0.7, 0.7, 200), np.zeros(200)))
    assert big_overlap_component > small_overlap_component


def test_apply_topology_changes_splits_at_most_one_plate_per_call(monkeypatch):
    """Two independently split-eligible plates -> only one rifts this call, the same
    incremental-change rule the merge path uses (so a freshly-generated world staggers its
    rifts over time instead of shattering on the first eligible step)."""
    monkeypatch.setattr(merge_split, "RIFT_SUCCESS_PROBABILITY", 1.0)  # pin the one-per-call rule, not the outcome roll
    strong_rate = mantle.MANTLE_FLOW_REFERENCE_RATE * 20
    plates_list = []
    all_centers = []
    for i, base in enumerate(([1.0, 0.0, 0.0], [0.0, 1.0, 0.0])):
        seed_xyz = np.array(base, dtype=float)
        frame = geometry.plate_frame_from_seed(seed_xyz)
        # A second row 0.05 rad north (140 cells at this lattice), as the line fixture had.
        plate = _split_eligible_plate(i, seed_xyz, rows=[0, 140])
        west = geometry.to_world(frame, geometry.local_xyz(np.array([0.0]), np.array([-0.4]))[0])
        east = geometry.to_world(frame, geometry.local_xyz(np.array([0.0]), np.array([0.4]))[0])
        all_centers += [
            mantle.ConvectionCenter(position=west, strength=strong_rate, falloff=0.3),
            mantle.ConvectionCenter(position=east, strength=-strong_rate, falloff=0.3),
        ]
        plates_list.append(plate)

    # steps_taken=1 so the DEFRAG_INTERVAL_STEPS-gated defragment pass doesn't run this call --
    # the split loop is what's under test.
    world = World(
        seed=0, plates=plates_list, mantle_centers=all_centers, next_plate_id=len(plates_list),
        node_density=1.0, steps_taken=1,
    )
    for plate in world.plates:
        pts, _ = plate.all_points_and_elevation()
        plate.set_omega(mantle.fit_euler_pole(pts, mantle.flow_at(pts, all_centers)))

    events = merge_split.apply_topology_changes(world, 1_000_000.0)
    assert sum("split into plates" in e for e in events) == 1
    assert len(world.plates) == 3


# -- Geometric defragmentation --------------------------------------------------------
#
# defragment_plates / Plate.defragment: subduction/transform can sever one Plate's node
# cloud into two disconnected landmasses, or strand a comb of one-node rows, and neither
# deform() nor maybe_split_plate (which only cuts on mantle-flow disagreement) notices.
# See test_plates.py for the plate-level mechanics; these cover the whole-world pass and
# how apply_topology_changes wires it in.

_FRAG_SPACING_RAD = line_spacing_rad(1.0)
_FRAG_CONNECT_RAD = merge_split.DEFRAG_CONNECT_RADIUS_MULT * _FRAG_SPACING_RAD
# A frame whose cube face 0 is centred well away from an identity-frame plate's.
_ELSEWHERE = geometry.plate_frame_from_seed(np.array([0.0, 1.0, 0.0]))


def _lobed_plate(lobes, plate_id, rows=12, per_row=8, **plate_kwargs):
    """See `quad_fixtures.lobed_plate`."""
    return lobed_plate(lobes, plate_id=plate_id, rows=rows, per_row=per_row, **plate_kwargs)


def _single_component(plate):
    points, _ = plate.all_points_and_elevation()
    return len(np.unique(node_components(points, _FRAG_CONNECT_RAD))) == 1


def test_defragment_plates_splits_a_severed_plate_and_consumes_a_fresh_id():
    severed = _lobed_plate([(0, 10), (30, 6)], plate_id=0)
    intact = _lobed_plate([0], plate_id=1, frame=_ELSEWHERE)
    world = World(seed=0, plates=[severed, intact], next_plate_id=2, node_density=1.0)

    events = merge_split.defragment_plates(world)

    assert world.next_plate_id == 3
    assert sorted(p.plate_id for p in world.plates) == [0, 1, 2]
    assert all(_single_component(p) for p in world.plates)
    assert any("fragmented into disconnected landmasses" in e and "plate(s) 2" in e for e in events)


def test_defragment_plates_sheds_stranded_nodes_and_logs_it():
    plate = _lobed_plate([(0, 10), (30, 1)], plate_id=5, frame=_ELSEWHERE)
    expected, _ = _lobed_plate([(30, 1)], plate_id=5, frame=_ELSEWHERE).all_points_and_elevation()
    before = plate.node_count()
    world = World(seed=0, plates=[plate], next_plate_id=6, node_density=1.0, elapsed_years=2e6)

    events = merge_split.defragment_plates(world)

    assert world.next_plate_id == 6  # nothing promoted to a new plate
    assert [p.plate_id for p in world.plates] == [5]
    assert world.plates[0].node_count() == before - 12
    assert events == ["Plate 5 shed 12 stranded nodes."]
    points, times, ids = zip(*world.removed_points_log)
    np.testing.assert_allclose(points, expected, rtol=0, atol=1e-14)
    assert set(times) == {2e6}
    assert set(ids) == {5}


def test_dropped_fragments_and_defunct_plates_book_their_continental_material():
    # Issue #276: dropping a stranded fragment or a plate with no territory left is a ledger
    # sink, not an unbooked loss.
    from app import continental_ledger

    plate = _lobed_plate([(0, 10), (30, 1)], plate_id=0)
    sliver = quad_plate(1, "continental", columns=range(2), frame=_ELSEWHERE, elevation=0.0)
    world = World(seed=0, plates=[plate, sliver], next_plate_id=2, node_density=1.0)
    for p in world.plates:
        p.set_fields_on_plate(continental_material_m=np.full(p.node_count(), 1_000.0))
    continental_ledger.ensure_initialized(world)
    areas = plate.accounting_areas_m2(line_spacing_rad(1.0))
    sliver_m3 = float(1_000.0 * sliver.accounting_areas_m2(line_spacing_rad(1.0)).sum())

    merge_split.defragment_plates(world)
    stranded_m3 = float(1_000.0 * areas.sum()) - float(
        1_000.0 * world.plates[0].accounting_areas_m2(line_spacing_rad(1.0)).sum()
    )
    merge_split.remove_defunct_plates(world)

    assert stranded_m3 > 0.0
    assert world.continental_material_ledger["topology_removed_m3"] == pytest.approx(stranded_m3 + sliver_m3)
    assert abs(continental_ledger.balance_error_m3(world)) < 1e-9 * world.continental_material_ledger["initial_continental_m3"]


def test_defragment_plates_leaves_a_contiguous_world_untouched():
    world = World(
        seed=0,
        plates=[_lobed_plate([0], plate_id=0), _lobed_plate([0], plate_id=1, frame=_ELSEWHERE)],
        next_plate_id=2,
        node_density=1.0,
    )
    originals = list(world.plates)

    assert merge_split.defragment_plates(world) == []
    assert world.plates == originals  # same objects, not rebuilt
    assert world.next_plate_id == 2


def test_defragment_plates_clears_collision_progress_touching_a_vanished_plate():
    # plate 5 is shed down to one lobe (no split, keeps its id); plate 7 is all debris and
    # untouched here. A stale key that names a plate id no longer in world.plates is dropped.
    shed = _lobed_plate([(0, 10), (30, 1)], plate_id=5)
    world = World(seed=0, plates=[shed], next_plate_id=6, node_density=1.0)
    world.collision_progress = {(5, 7): 3.0e6, (2, 5): 1.0e6}  # 7 and 2 aren't live

    merge_split.defragment_plates(world)

    assert world.collision_progress == {}


def test_apply_topology_changes_runs_defragment_only_on_cadence():
    def severed_world(steps_taken):
        w = World(seed=0, plates=[_lobed_plate([(0, 10), (30, 6)], plate_id=0)], next_plate_id=1, node_density=1.0)
        w.steps_taken = steps_taken
        return w

    off_cadence = severed_world(steps_taken=merge_split.DEFRAG_INTERVAL_STEPS + 1)
    merge_split.apply_topology_changes(off_cadence, years=1.0e6)
    assert [p.plate_id for p in off_cadence.plates] == [0]  # still one severed plate

    on_cadence = severed_world(steps_taken=merge_split.DEFRAG_INTERVAL_STEPS * 3)
    merge_split.apply_topology_changes(on_cadence, years=1.0e6)
    assert [p.plate_id for p in on_cadence.plates] == [0, 1]
    assert all(_single_component(p) for p in on_cadence.plates)


def test_apply_topology_changes_drops_a_defrag_debris_plate_via_the_territory_check():
    # Three stray cells in three disconnected clusters: no component is big enough to anchor a
    # plate, so defragment_plates declines -- then has_negligible_territory removes the whole
    # thing.
    debris = _lobed_plate([(0, 1), (25, 1), (50, 1)], plate_id=0, rows=1)
    assert debris.has_negligible_territory()
    healthy = _lobed_plate([0], plate_id=1, frame=_ELSEWHERE)
    world = World(seed=0, plates=[debris, healthy], next_plate_id=2, node_density=1.0)
    world.steps_taken = merge_split.DEFRAG_INTERVAL_STEPS

    events = merge_split.apply_topology_changes(world, years=1.0e6)

    assert [p.plate_id for p in world.plates] == [1]
    assert any("no land left" in e for e in events)


# -- speed-boosted merge probability + the forced-merge backstop for a stuck pile-up --------


def _overlapping_continental_pair_world(main_nodes=30):
    """Plates 0 and 1 share a frame and theta range, so 1's whole main row sits on top of 0's
    (a deep interpenetration). Plate 2 is a large padding continent elsewhere."""
    theta = np.linspace(-0.05, 0.05, main_nodes)
    a = _test_plate(0, [1.0, 0.0, 0.0], "continental", theta, np.zeros(main_nodes))
    b = _test_plate(1, [1.0, 0.0, 0.0], "continental", theta[: main_nodes - 6], np.zeros(main_nodes - 6))
    pad = _test_plate(2, [0.0, 1.0, 0.0], "continental", np.linspace(-0.05, 0.05, 400), np.zeros(400))
    return World(seed=0, plates=[a, b, pad], next_plate_id=3)


def _overlap_read(world):
    return plates_mod.compute_node_overlap(world.plates)


def test_merge_probability_speed_boost_raises_a_large_pairs_odds():
    theta = np.linspace(-0.01, 0.01, 5000)
    a = _test_plate(3, [1.0, 0.0, 0.0], "continental", theta, np.zeros(5000))
    b = _test_plate(4, [1.0, 0.0, 0.0], "continental", theta, np.zeros(5000))
    filler = _test_plate(2, [0.0, 1.0, 0.0], "continental", np.linspace(-0.01, 0.01, 500), np.zeros(500))
    world = World(seed=0, plates=[a, b, filler], next_plate_id=5)

    slow = merge_split._merge_probability(world, (3, 4))  # both plates motionless -> size floor
    assert np.isclose(slow, merge_split.MERGE_PROBABILITY_FLOOR * merge_split.MERGE_PROBABILITY_SCALE)

    a.set_omega(np.array([0.0, 0.0, mantle.MAX_PLATE_RATE]))
    b.set_omega(np.array([0.0, 0.0, -mantle.MAX_PLATE_RATE]))  # relative rate 2x MAX -> speed_frac clamps to 1
    fast = merge_split._merge_probability(world, (3, 4))
    assert fast > slow
    # MERGE_PROBABILITY_SCALE applies uniformly on top of the unscaled base+speed formula, so
    # the "remaining distance to certain" SPEED_MERGE_BOOST closes is the distance to the
    # scale's own ceiling, not to 1.0.
    assert np.isclose(fast, slow + (merge_split.MERGE_PROBABILITY_SCALE - slow) * merge_split.SPEED_MERGE_BOOST)


def test_forced_merge_fires_only_after_a_sustained_deep_overlap():
    world = _overlapping_continental_pair_world()
    step = 1_000_000.0

    merge_split.update_overlap_progress(world, step, _overlap_read(world))
    assert (0, 1) in world.overlap_progress  # tracking started
    assert merge_split.pop_ready_forced_merge(world) is None  # but nowhere near the threshold

    for _ in range(int(merge_split.FORCED_MERGE_SUSTAINED_YEARS // step) + 1):
        merge_split.update_overlap_progress(world, step, _overlap_read(world))

    pair = merge_split.pop_ready_forced_merge(world)
    assert pair == (0, 1)  # the larger plate is kept
    assert (0, 1) not in world.overlap_progress  # accumulator consumed


def test_forced_merge_progress_drops_when_the_overlap_separates():
    world = _overlapping_continental_pair_world()
    for _ in range(5):
        merge_split.update_overlap_progress(world, 1_000_000.0, _overlap_read(world))
    assert (0, 1) in world.overlap_progress

    world.plates[1].rotate(geometry.rotation_matrix_from_omega(np.array([0.0, 0.0, 1.0]), 1.0))
    merge_split.update_overlap_progress(world, 1_000_000.0, _overlap_read(world))
    assert (0, 1) not in world.overlap_progress  # dropped entirely, not paused


def test_apply_topology_changes_performs_the_forced_merge_and_logs_it():
    world = _overlapping_continental_pair_world()
    world.overlap_progress[(0, 1)] = merge_split.FORCED_MERGE_SUSTAINED_YEARS + 1.0

    events = merge_split.apply_topology_changes(world, 1_000_000.0)

    assert {p.plate_id for p in world.plates} == {0, 2}
    assert any("fused into plate 0" in e for e in events)


def test_forced_merge_yields_to_a_ready_closing_rate_merge_the_same_step(monkeypatch):
    """At most one continental fusion per step: a step that already resolved a closing-rate
    collision does not also run a forced merge."""
    monkeypatch.setattr(merge_split, "MERGE_SIZE_UNLIKELY_FRACTION", 1e9)
    world = _converging_pair_world()
    # Prime both an about-to-fire collision timer and an over-threshold overlap timer.
    world.collision_progress[(0, 1)] = merge_split._collision_threshold_years(world.seed, (0, 1))
    world.overlap_progress[(0, 1)] = merge_split.FORCED_MERGE_SUSTAINED_YEARS + 1.0

    events = merge_split.apply_topology_changes(world, 1_000_000.0)

    assert sum(("merged into" in e or "fused into" in e) for e in events) == 1


def _mixed_pair_world(keep_type: str, keep_codes):
    """`_converging_pair_world`, with keep of nominal `keep_type` and its nodes' crust codes set
    by `keep_codes(longitude / d)`."""
    world = _converging_pair_world(keep_type=keep_type)
    keep = world.plates[0]
    points = keep.all_points_and_elevation()[0]
    keep.set_fields_on_plate(crust_type_code=keep_codes(np.arctan2(points[:, 1], points[:, 0]) / merge_split.MERGE_CONTACT_DISTANCE_RAD))
    return world


def test_continental_collision_pairs_follow_each_nodes_crust_not_the_majority_type():
    """#447: a continent riding a mostly oceanic plate collides and can fuse; a continental
    plate whose contact is its own ocean floor doesn't."""
    from app.elevation_lines import CRUST_TYPE_CONTINENTAL, CRUST_TYPE_OCEANIC

    def terrane_at_contact(x):
        return np.where(x > -0.5, CRUST_TYPE_CONTINENTAL, 0).astype(np.int8)

    def ocean_at_contact(x):
        return np.where(x < -0.9, 0, CRUST_TYPE_OCEANIC).astype(np.int8)

    assert (0, 1) in merge_split.find_continental_collision_pairs(_mixed_pair_world("oceanic", terrane_at_contact))
    assert merge_split.find_continental_collision_pairs(_mixed_pair_world("continental", ocean_at_contact)) == []


def test_a_failed_rift_from_the_split_path_marks_its_thinned_band(monkeypatch):
    from app import cratons

    monkeypatch.setattr(merge_split, "RIFT_SUCCESS_PROBABILITY", 0.0)
    world, plate = _engineered_split_world()
    hc_before = plate.collect("crustal_thickness_m")

    assert merge_split.maybe_split_plate(world, plate) is None

    thinned = plate.collect("crustal_thickness_m") < hc_before
    assert np.any(thinned)
    np.testing.assert_array_equal(cratons.belt_mask(plate, world.elapsed_years), thinned)


def test_a_split_marks_the_band_along_its_cut_on_both_daughters(monkeypatch):
    """RFC 0009: both new margins are stretched crust, over the band a failed rift would
    have thinned; the rest of each daughter stays unmarked."""
    from app import cratons

    monkeypatch.setattr(merge_split, "RIFT_SUCCESS_PROBABILITY", 1.0)
    world, plate = _engineered_split_world()
    cuts = []
    split = plate.split
    monkeypatch.setattr(plate, "split", lambda plate_id, cut_normal, min_nodes: cuts.append(cut_normal) or split(plate_id, cut_normal, min_nodes))

    daughters = merge_split.maybe_split_plate(world, plate)

    assert daughters is not None
    band_sin = np.sin(merge_split.FAILED_RIFT_BAND_MULT * line_spacing_rad(world.node_density))
    for daughter in daughters:
        band = np.abs(daughter.all_points_and_elevation()[0] @ cuts[0]) < band_sin
        assert np.any(band) and not np.all(band)
        np.testing.assert_array_equal(cratons.belt_mask(daughter, world.elapsed_years), band)


def test_find_continental_collision_pairs_uses_front_normals_and_keeps_live_contact_gate():
    from app import contact_fronts

    world = _converging_pair_world()
    contact_fronts.initialize_fronts(world)
    assert any(f.plate_ids == (0, 1) for f in world.contact_fronts)
    assert (0, 1) in merge_split.find_continental_collision_pairs(world)

    # Separating plate 1 past merge_contact_distance_rad (0.4 * spacing) keeps the ContactFront
    # active in world.contact_fronts, yet the live 0.4-spacing contact gate returns [].
    p1 = world.plates[1]
    p1.rotate(geometry.rotation_matrix(np.array([0.0, 1.0, 0.0]), 2.0 * merge_split.MERGE_CONTACT_DISTANCE_RAD))
    assert merge_split.find_continental_collision_pairs(world) == []
    assert any(f.plate_ids == (0, 1) for f in world.contact_fronts)
