import math

import numpy as np
import pytest

from app import persistence, terranes
from app.world import World, generate_world
from .quad_fixtures import quad_plate


def test_docking_probability_matches_rfc_examples():
    """Ontong-Java-like resists, old Caribbean-like subducts (#580)."""
    assert terranes.docking_probability(23_500.0, 100.0) == pytest.approx(0.95, abs=0.005)
    assert terranes.docking_probability(5_000.0, 100.0) == pytest.approx(0.04, abs=0.005)
    assert terranes.docking_probability(23_500.0, 100.0, width_m=100.0) > 0.99
    with pytest.raises(ValueError):
        terranes.docking_probability(math.nan, 100.0)
    with pytest.raises(ValueError):
        terranes.docking_probability(5_000.0, math.inf)


def test_docking_probability_stays_a_probability_and_orders_hosts():
    """In [0, 1], rising with excess and falling with age (#580)."""
    assert 0.0 <= terranes.docking_probability(-5_000.0, 1e9) <= 1.0
    assert terranes.docking_probability(20_000.0, 2.0) > terranes.docking_probability(5_000.0, 2.0)
    assert terranes.docking_probability(8_000.0, 2.0) > terranes.docking_probability(8_000.0, 100.0)


def test_docking_knobs_default_to_module_constants_at_call_time():
    """RFC 0007 (#584): None resolves to the module knobs, so tuning sweeps can
    override them by setattr and unset means exactly the old defaults."""
    assert terranes.threshold_excess_m(100.0) == terranes.threshold_excess_m(
        100.0, terranes.DOCK_E_YOUNG_M, terranes.DOCK_E_OLD_M, terranes.DOCK_COOLING_MYR
    )
    assert terranes.docking_probability(8_000.0, 2.0) == terranes.docking_probability(
        8_000.0, 2.0, terranes.DOCK_E_YOUNG_M, terranes.DOCK_E_OLD_M, terranes.DOCK_COOLING_MYR, terranes.DOCK_WIDTH_M
    )
    plateau = np.full(4, 1000.0)
    arc = np.full(4, 500.0)
    moment = np.full(4, 1e6)
    kept_default, lost_default = terranes.split_docking_loss(plateau, arc, moment)
    kept_explicit, lost_explicit = terranes.split_docking_loss(plateau, arc, moment, terranes.DOCK_LOWER_CRUST_LOSS)
    for default, explicit in zip(kept_default + lost_default, kept_explicit + lost_explicit):
        np.testing.assert_array_equal(default, explicit)
    juvenile_default, foundered_default = terranes.conversion_split(plateau, arc)
    juvenile_explicit, foundered_explicit = terranes.conversion_split(plateau, arc, terranes.PLATEAU_PRESERVED_FRACTION)
    np.testing.assert_array_equal(juvenile_default, juvenile_explicit)
    np.testing.assert_array_equal(foundered_default, foundered_explicit)


def test_docking_knob_setattr_reaches_none_path(monkeypatch):
    """RFC 0007 (#584): moving a module knob moves the None path, proving the
    resolution reads the live module value instead of a stale default."""
    young_before = terranes.threshold_excess_m(0.0)
    monkeypatch.setattr(terranes, "DOCK_E_YOUNG_M", terranes.DOCK_E_YOUNG_M + 1000.0)
    assert terranes.threshold_excess_m(0.0) == young_before + 1000.0

    plateau = np.full(2, 1000.0)
    arc = np.full(2, 500.0)
    juvenile_before, _ = terranes.conversion_split(plateau, arc)
    monkeypatch.setattr(terranes, "PLATEAU_PRESERVED_FRACTION", 0.5)
    juvenile_after, _ = terranes.conversion_split(plateau, arc)
    # 0.9 before the patch, 0.5 after: juvenile scales with the live fraction.
    np.testing.assert_allclose(juvenile_after, juvenile_before * (0.5 / 0.9))


def test_threshold_excess_limits():
    """New crust faces the young threshold, ancient crust the old one (#580)."""
    assert terranes.threshold_excess_m(0.0) == pytest.approx(terranes.DOCK_E_YOUNG_M)
    assert terranes.threshold_excess_m(-5.0) == pytest.approx(terranes.DOCK_E_YOUNG_M)
    assert terranes.threshold_excess_m(1e9) == pytest.approx(terranes.DOCK_E_OLD_M)
    assert terranes.threshold_excess_m(100.0, e_young_m=1e4, e_old_m=2e4) == pytest.approx(
        1e4 + 1e4 * (1.0 - math.exp(-5.0))
    )
    with pytest.raises(ValueError):
        terranes.threshold_excess_m(math.nan)


def test_docking_draw_stable_per_encounter():
    """Same encounter always draws the same outcome; edges are exact (#580)."""
    args = (11, 3, 42, 12e6)
    first = terranes.docking_draw(*args, 0.5)
    assert isinstance(first, bool)
    assert terranes.docking_draw(*args, 0.5) == first
    assert terranes.docking_draw(11, 3, 42, 12e6, 1.0) is True
    assert terranes.docking_draw(11, 3, 42, 12e6, 0.0) is False
    with pytest.raises(ValueError):
        terranes.docking_draw(11, 3, 42, 12e6, math.nan)
    with pytest.raises(ValueError):
        terranes.docking_draw(11, 3, 42, 12e6, 1.5)


def test_group_patches_finds_components():
    """Union-find over explicit pairs, members only, sorted by minimum (#580)."""
    pairs = np.array([[0, 1], [1, 2], [0, 2], [4, 5], [6, 7]])
    mask = np.array([True, True, True, False, True, True, False, True])
    groups = terranes.group_patches(8, pairs, mask)
    assert [list(g) for g in groups] == [[0, 1, 2], [4, 5], [7]]
    assert terranes.group_patches(4, np.zeros((0, 2), dtype=int), np.zeros(4, dtype=bool)) == []
    with pytest.raises(ValueError):
        terranes.group_patches(4, np.zeros((0, 2), dtype=int), np.zeros(3, dtype=bool))
    with pytest.raises(ValueError):
        terranes.group_patches(4, np.array([[0.5, 1.5]]), np.ones(4, dtype=bool))


def test_patch_excess_and_age():
    """Area-weighted excess and volume-weighted age (#580)."""
    hc = np.array([26_000.0, 26_000.0, 11_000.0])
    areas = np.array([1e12, 3e12, 1e12])
    mask = np.array([True, True, False])
    assert terranes.patch_excess_m(hc, areas, mask, 0.0) == pytest.approx(15_000.0)
    plateau = np.array([15_000.0, 15_000.0, 0.0])
    arc = np.zeros(3)
    moment = np.array([15_000.0 * 10e6, 15_000.0 * 10e6, 0.0])
    assert terranes.patch_age_years(plateau, arc, moment, mask, 50e6) == pytest.approx(40e6)
    assert terranes.patch_age_years(np.zeros(3), np.zeros(3), np.zeros(3), mask, 50e6) == 0.0


def test_docking_loss_keeps_exact_lower_crust_share():
    """The trench takes exactly the lower-crust fraction (#580)."""
    plateau = np.array([15_000.0, 8_000.0])
    arc = np.array([0.0, 2_000.0])
    moment = np.array([15_000.0 * 10e6, 10_000.0 * 30e6])
    (kept_p, kept_a, kept_m), (lost_p, lost_a, lost_m) = terranes.split_docking_loss(
        plateau, arc, moment
    )
    assert kept_p == pytest.approx(plateau * 0.8)
    assert kept_a == pytest.approx(arc * 0.8)
    assert lost_a == pytest.approx(arc * 0.2)
    assert kept_p + lost_p == pytest.approx(plateau)
    assert kept_m + lost_m == pytest.approx(moment)


def test_add_tracers_carries_shares_with_hc():
    """Transfers and accretion sum the riding shares elementwise (#580)."""
    carried = terranes.add_tracers(
        np.array([1_000.0, 0.0]),
        np.array([0.0, 2_000.0]),
        np.array([1_000.0 * 5e6, 2_000.0 * 7e6]),
        np.array([500.0, 500.0]),
        np.array([500.0, 500.0]),
        np.array([500.0 * 9e6, 500.0 * 9e6]),
    )
    assert carried[0].tolist() == pytest.approx([1_500.0, 500.0])
    assert carried[1].tolist() == pytest.approx([500.0, 2_500.0])
    assert carried[2].tolist() == pytest.approx([1_000.0 * 5e6 + 500.0 * 9e6, 2_000.0 * 7e6 + 500.0 * 9e6])


def test_conversion_splits_preserved_and_foundered():
    """Preserved juvenile plus foundered mafic equals the docked crust (#580)."""
    plateau = np.array([12_000.0, 0.0])
    arc = np.array([0.0, 9_000.0])
    juvenile, foundered = terranes.conversion_split(plateau, arc)
    assert juvenile + foundered == pytest.approx(plateau + arc)
    assert juvenile == pytest.approx((plateau + arc) * terranes.PLATEAU_PRESERVED_FRACTION)
    custom, _ = terranes.conversion_split(plateau, arc, 0.5)
    assert custom == pytest.approx((plateau + arc) * 0.5)


def test_lifecycle_matrix_closes_ledger_every_stage():
    """Emplace, thin, reset, dock twice, convert, audit: balance holds (#580)."""
    areas = np.full(6, 1e12)
    ledger = terranes.new_ledger()

    plateau = np.full(6, 15_000.0)
    arc = np.zeros(6)
    moment = np.full(6, 15_000.0 * 10e6)
    hc = np.full(6, 26_000.0)
    oceanic = np.zeros(6, dtype=bool)
    live = {"plume_head": float(np.sum(plateau) * 1e12)}
    terranes.record(ledger, "plume_head", "emplaced_m3", live["plume_head"])
    assert terranes.balance_residual(ledger, live)["plume_head"] == pytest.approx(0.0, abs=1e6)

    plateau, arc, moment = terranes.scale_tracers(plateau, arc, moment, 0.8)
    thinned = live["plume_head"] * 0.2
    terranes.record(ledger, "plume_head", "thinned_m3", thinned)
    live["plume_head"] *= 0.8
    assert terranes.balance_residual(ledger, live)["plume_head"] == pytest.approx(0.0, abs=1e6)

    reset_cells = np.array([True, True, False, False, False, False])
    reset_vol = float(np.sum(plateau[reset_cells]) * 1e12)
    cleared = terranes.clear_tracers(int(np.sum(reset_cells)))
    plateau[reset_cells], arc[reset_cells], moment[reset_cells] = (column for column in cleared)
    terranes.record(ledger, "plume_head", "reset_m3", reset_vol)
    live["plume_head"] = float(np.sum(plateau) * 1e12)
    assert terranes.balance_residual(ledger, live)["plume_head"] == pytest.approx(0.0, abs=1e6)

    loss_cells = np.array([False, False, True, True, False, False])
    (kept_p, _, kept_m), (lost_p, _, _) = terranes.split_docking_loss(
        plateau[loss_cells], arc[loss_cells], moment[loss_cells]
    )
    lost_vol = float(np.sum(lost_p) * 1e12)
    terranes.record(ledger, "plume_head", "subducted_m3", lost_vol)
    plateau[loss_cells], moment[loss_cells] = kept_p, kept_m
    live["plume_head"] = float(np.sum(plateau) * 1e12)
    assert terranes.balance_residual(ledger, live)["plume_head"] == pytest.approx(0.0, abs=1e6)

    terranes.record_docked(ledger, "plume_head", 1e15)
    terranes.record_docked(ledger, "plume_head", 1e15)
    assert ledger["plume_head"][terranes.DOCKED_ACCOUNT] == pytest.approx(2e15)
    assert terranes.balance_residual(ledger, live)["plume_head"] == pytest.approx(0.0, abs=1e6)

    weathered_hc = hc.copy()
    weathered_hc[2] = 12_000.0
    clipped = terranes.apply_phase_audit(
        plateau, arc, moment, weathered_hc, areas, oceanic, ledger, "plume_head", "eroded"
    )
    assert clipped == pytest.approx(8.6e15)
    assert moment[2] == pytest.approx(9.6e10 / 9.6)
    assert ledger["plume_head"][terranes.CLIPPED_BY_PHASE]["eroded"] == pytest.approx(clipped)
    live["plume_head"] = float(np.sum(plateau) * 1e12)
    assert terranes.balance_residual(ledger, live)["plume_head"] == pytest.approx(0.0, abs=1e6)

    juvenile, foundered = terranes.conversion_split(plateau, arc)
    terranes.record(ledger, "plume_head", "converted_m3", float(np.sum(juvenile) * 1e12))
    terranes.record(ledger, "plume_head", "foundered_m3", float(np.sum(foundered) * 1e12))
    plateau[:], arc[:], moment[:] = 0.0, 0.0, 0.0
    live["plume_head"] = 0.0
    terranes.record(ledger, "plume_head", "unattributed_m3", 0.0)
    assert terranes.balance_residual(ledger, live)["plume_head"] == pytest.approx(0.0, abs=1e6)
    assert terranes.balance_residual(ledger, {"arc": 0.0, "plume_tail": 0.0})["arc"] == 0.0


def test_phase_audit_clips_continental_and_oceanic_overfill():
    """Tracers vanish on continental hosts and cap at excess on oceanic ones (#580)."""
    ledger = terranes.new_ledger()
    plateau = np.array([15_000.0, 15_000.0, 4_000.0])
    arc = np.zeros(3)
    moment = np.array([15_000.0 * 10e6, 15_000.0 * 10e6, 4_000.0 * 10e6])
    hc = np.array([26_000.0, 12_000.0, 26_000.0])
    areas = np.full(3, 1e12)
    host = np.array([False, False, True])
    terranes.record(ledger, "plume_head", "emplaced_m3", float(np.sum(plateau) * 1e12))
    clipped = terranes.apply_phase_audit(
        plateau, arc, moment, hc, areas, host, ledger, "plume_head", "rift"
    )
    assert clipped == pytest.approx((14_000.0 + 4_000.0) * 1e12)
    assert plateau.tolist() == pytest.approx([15_000.0, 1_000.0, 0.0])
    assert moment.tolist() == pytest.approx([15_000.0 * 10e6, 15_000.0 * 10e6 / 15.0, 0.0])
    assert ledger["plume_head"]["clipped_m3"] == pytest.approx(clipped)
    assert ledger["plume_head"][terranes.CLIPPED_BY_PHASE]["rift"] == pytest.approx(clipped)
    live = {"plume_head": float(np.sum(plateau) * 1e12)}
    assert terranes.balance_residual(ledger, live)["plume_head"] == pytest.approx(0.0, abs=1e6)
    with pytest.raises(TypeError):
        terranes.apply_phase_audit(
            [1_000.0], [0.0], [0.0], hc[:1], areas[:1], host[:1], ledger, "plume_head", "rift"
        )
    with pytest.raises(ValueError):
        terranes.apply_phase_audit(
            plateau, arc, moment, np.array([math.nan, 12_000.0, 26_000.0]), areas, host,
            ledger, "plume_head", "rift",
        )


def test_ledger_rejects_unknown_names_and_bad_volumes():
    """Unknown sources/accounts, negative and NaN volumes fail fast (#580)."""
    ledger = terranes.new_ledger()
    with pytest.raises(KeyError):
        terranes.record(ledger, "ocean", "emplaced_m3", 1.0)
    with pytest.raises(KeyError):
        terranes.record(ledger, "arc", "sunk_m3", 1.0)
    with pytest.raises(ValueError):
        terranes.record(ledger, "arc", "emplaced_m3", -1.0)
    with pytest.raises(ValueError):
        terranes.record(ledger, "arc", "emplaced_m3", math.nan)
    with pytest.raises(KeyError):
        terranes.record_docked(ledger, "ocean", 1.0)
    with pytest.raises(ValueError):
        terranes.record(ledger, "arc", terranes.CLIPPED_BY_PHASE, 1.0)
    with pytest.raises(ValueError):
        terranes.record(ledger, "arc", terranes.DOCKED_ACCOUNT, 1.0)
    with pytest.raises(ValueError):
        terranes.record_docked(ledger, "arc", -1.0)
    with pytest.raises(ValueError):
        terranes.record_docked(ledger, "arc", math.nan)
    with pytest.raises(KeyError):
        terranes.record_docked(ledger, "nope", 1.0)
    with pytest.raises(KeyError):
        terranes.balance_residual({"ocean": {}}, {})
    terranes.record(ledger, "arc", "unattributed_m3", 0.0)
    assert ledger["arc"]["unattributed_m3"] == 0.0


def test_world_ledger_field_and_backfill():
    """New saves carry a full ledger; old and partial saves backfill it (#580)."""
    world = World(seed=11, plates=[])
    assert world.buoyant_crust_ledger == terranes.new_ledger()
    terranes.record(world.buoyant_crust_ledger, "arc", "emplaced_m3", 1e12)
    del world.__dict__["buoyant_crust_ledger"]
    persistence._backfill_added_fields(world)
    assert world.buoyant_crust_ledger == terranes.new_ledger()
    world.buoyant_crust_ledger = {"plume_head": {"emplaced_m3": 5.0}}
    persistence._backfill_added_fields(world)
    repaired = world.buoyant_crust_ledger["plume_head"]
    assert repaired["emplaced_m3"] == 5.0
    assert repaired["docked_m3"] == 0.0
    assert repaired["clipped_by_phase"] == {}
    assert repaired["foundered_m3"] == 0.0


def test_round_trip_preserves_buoyant_ledger():
    """Booked ledger entries survive a save/load round trip (#580)."""
    world = generate_world(seed=11, node_density=0.5, num_plates=6)
    terranes.record(world.buoyant_crust_ledger, "plume_head", "emplaced_m3", 1e12)
    terranes.record_docked(world.buoyant_crust_ledger, "plume_head", 2e12)
    terranes.record_clipped_by_phase(world.buoyant_crust_ledger, "plume_head", "fault_shear", 3e9)
    terranes.record_clipped_by_phase(world.buoyant_crust_ledger, "plume_head", "fault_relief", 4e9)
    loaded = persistence.load_world_bytes(persistence.save_world_bytes(world))
    assert loaded.buoyant_crust_ledger == world.buoyant_crust_ledger


def test_record_clipped_by_phase_validates():
    """Per-phase clips need finite non-negative volumes (#580)."""
    ledger = terranes.new_ledger()
    with pytest.raises(ValueError):
        terranes.record_clipped_by_phase(ledger, "arc", "eroded", -1.0)
    with pytest.raises(ValueError):
        terranes.record_clipped_by_phase(ledger, "arc", "eroded", math.nan)
    terranes.record_clipped_by_phase(ledger, "arc", "eroded", 3.0)
    assert ledger["arc"]["clipped_m3"] == 3.0
    assert ledger["arc"][terranes.CLIPPED_BY_PHASE] == {"eroded": 3.0}


def test_old_plates_default_tracers_to_zero():
    """Plates made before the tracers read zero plateau and age moment (#580)."""
    plate = quad_plate(0, "oceanic")
    assert np.all(plate.collect("plateau_crust_m") == 0.0)
    assert np.all(plate.collect("buoyant_crust_time_m_yr") == 0.0)


def test_allocation_shares_a_donor_and_conserves_both_integrals():
    """Two recipients sample one donor, one samples none; the leftovers are pooled (#838)."""
    supply = np.array([4.0, 6.0, 0.0])
    moment = supply * np.array([10.0, 30.0, 0.0])
    demand = np.array([4.0, 4.0, 1.0, 0.0])

    result, unplaced, unplaced_moment = terranes.allocate_buoyant_moment(supply, moment, demand, np.array([0, 0, -1, 2]))

    np.testing.assert_allclose(result[:2], 2.0 * 10.0 + 2.0 * 30.0)  # half from donor 0, half pooled
    assert result[2] == pytest.approx(30.0)
    assert result[3] == 0.0
    assert unplaced == pytest.approx(1.0)
    assert result.sum() + unplaced_moment == pytest.approx(moment.sum(), rel=1e-12)


def test_allocation_handles_nothing_and_refuses_to_create():
    empty = np.zeros(0)
    result, unplaced, moment = terranes.allocate_buoyant_moment(empty, empty, np.zeros(2), np.full(2, -1))
    assert result.tolist() == [0.0, 0.0] and unplaced == 0.0 and moment == 0.0
    with pytest.raises(ValueError):
        terranes.allocate_buoyant_moment(np.ones(1), np.ones(1), np.array([2.0]), np.array([0]))
    with pytest.raises(ValueError):
        terranes.allocate_buoyant_moment(np.ones(1), np.ones(1), np.array([-1.0]), np.array([0]))
    with pytest.raises(ValueError):
        terranes.allocate_buoyant_moment(np.ones(1), np.ones(1), np.ones(1), np.array([1]))
    with pytest.raises(ValueError):
        terranes.allocate_buoyant_moment(np.ones(2), np.ones(2), np.ones(1), np.array([-2]))
    with pytest.raises(ValueError):
        terranes.allocate_buoyant_moment(np.ones(1), np.ones(1), np.ones(1), np.array([0.5]))
    with pytest.raises(ValueError):
        terranes.allocate_buoyant_moment(np.ones(1), np.array([np.nan]), np.ones(1), np.array([0]))
    result, _, _ = terranes.allocate_buoyant_moment(np.ones(1), np.zeros(1), np.ones(1), np.array([0]))
    assert result.tolist() == [0.0]  # material dated 0 is ordinary material


def test_phase_audit_clears_a_moment_with_no_material():
    """An orphan moment would misdate the next deposit, and a plate holding only that must
    still be audited (#838)."""
    plate = quad_plate(0, "oceanic", buoyant_crust_time_m_yr=np.array([5e11, 0.0, 0.0, 0.0]))
    world = World(seed=1, plates=[plate])

    assert terranes.audit_world(world, "tectonic") == 0.0
    assert np.all(plate.collect("buoyant_crust_time_m_yr") == 0.0)


def test_loading_a_save_clears_orphan_moments_before_any_transfer():
    """A transfer would mix an old save's orphan moment into real plateau before the first
    audit, so the load clears it; a moment with material under it is kept (#838)."""
    plateau = np.array([3_000.0, 0.0, 0.0, 0.0])
    world = generate_world(seed=11, node_density=0.5, num_plates=6)
    plate = world.plates[0]
    moment = np.zeros(plate.node_count())
    moment[:4] = [3_000.0 * 90e6, 3e11, 0.0, 0.0]
    stored = np.zeros(plate.node_count())
    stored[:4] = plateau
    plate.set_fields_on_plate(plateau_crust_m=stored, buoyant_crust_time_m_yr=moment)

    loaded = persistence.load_world_bytes(persistence.save_world_bytes(world))

    after = loaded.plates[0].collect("buoyant_crust_time_m_yr")
    assert after[0] == pytest.approx(3_000.0 * 90e6)
    assert np.all(after[1:] == 0.0)


def test_orphan_cleanup_leaves_a_plate_without_tracers_untouched():
    """Creating the zero fields would change an otherwise identical save (#838)."""
    bare = quad_plate(0, "oceanic")
    orphaned = quad_plate(1, "oceanic", buoyant_crust_time_m_yr=np.array([5e11, 0.0, 0.0, 0.0]))
    stored = set(bare._fields)

    terranes.clear_orphan_moments(World(seed=1, plates=[bare, orphaned]))

    assert set(bare._fields) == stored
    assert np.all(orphaned.collect("buoyant_crust_time_m_yr") == 0.0)
    assert "plateau_crust_m" not in orphaned._fields


def test_sink_snapshot_repairs_partial_ledger_and_excludes_diagnostics():
    world = World(seed=0, plates=[])
    ledger = world.buoyant_crust_ledger
    del ledger["arc"]
    del ledger["plume_head"]["reset_m3"]
    terranes.record(ledger, "plume_head", "emplaced_m3", 20.0)
    terranes.record_docked(ledger, "plume_head", 7.0)
    terranes.record_clipped_by_phase(ledger, "plume_head", "tectonic", 3.0)
    before = terranes.sink_snapshot_m3(world)
    terranes.record(ledger, "plume_head", "thinned_m3", 2.0)

    assert set(before["plume_head"]) == set(terranes.BALANCE_ACCOUNTS) - {"emplaced_m3"}
    assert sum(before["plume_head"].values()) == 3.0
    assert sum(before["arc"].values()) == 0.0
    assert terranes.balance_residual(ledger, {"plume_head": 15.0})["plume_head"] == 0.0
