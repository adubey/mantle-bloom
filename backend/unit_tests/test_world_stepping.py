import copy
from contextlib import closing

import numpy as np
import pytest
from app import faults, geometry, lithosphere, merge_split, terranes, trace
from app.elevation_lines import line_spacing_rad
from app.hydroclimate import climate
from app.torque import shift_plates_quasistatic
from app.world import (
    PROGRESS_HEARTBEAT_INTERVAL_S,
    World,
    generate_world,
    generate_world_progress,
    step_world,
    step_world_progress,
)

from .conftest import climate_enabled
from .quad_fixtures import quad_plate


def _step_world_factory(*, climate_on):
    # Pin the generation default before function-scoped fixtures run. The initial
    # climate cache and baseline stats depend on it (#1364).
    with climate_enabled(climate_on):
        template = generate_world(seed=10, num_plates=8)

    def fresh_world():
        return copy.deepcopy(template)

    return fresh_world


@pytest.fixture(scope="module")
def make_step_world():
    return _step_world_factory(climate_on=False)


@pytest.fixture(scope="module")
def make_climate_step_world():
    return _step_world_factory(climate_on=True)


def test_generate_world_starts_plates_at_rest():
    # Motion is torque-driven (see torque.py) rather than fit from the mantle flow field at
    # generation time. Freshly generated plates acquire omega in the first coupled step.
    world = generate_world(seed=10, num_plates=8)
    rates = [np.linalg.norm(p.omega) for p in world.plates]
    assert all(r == 0.0 for r in rates)


def test_coupled_motion_returns_zero_displacement_for_empty_plates():
    world = generate_world(seed=10, num_plates=4)
    empty = world.plates[0]
    empty._keys = np.array([], dtype=np.int64)

    distances = shift_plates_quasistatic(world, years=1_000_000)

    assert distances[empty.plate_id] == 0.0


@pytest.mark.usefixtures("climate_on")
def test_generate_world_records_baseline_stats_without_leaking_a_climate_cache():
    # finish_generation's own record_stats computes stats.compute_stats once for the baseline
    # stats_history entry, but must not leave world.climate_cache populated as a side effect
    # of that -- other code (coastline.py, climate.py's vegetation-transpiration source) reads
    # climate_cache is None as "no step has run yet."
    world = generate_world(seed=10, num_plates=8, cratons_first=False)
    assert len(world.stats_history) == 1
    assert world.stats_history[0]["elapsed_years"] == 0.0
    assert world.stats_history[0]["land_fraction"] is not None
    assert world.climate_cache is None


@pytest.mark.parametrize("cratons_first", [False, True])
def test_climate_off_run_records_a_partial_row_every_step_without_solving_climate(monkeypatch, cratons_first):
    # A climate-off run keeps its ledger/plate history complete (calibration and scoring scripts
    # read it) but never solves climate for a snapshot, and its climate-grid metrics are null
    # rather than a frozen grid presented as current (#1295). Generation records the baseline
    # whether or not it seeded rivers, so both generation paths are covered.
    world = generate_world(seed=10, num_plates=8, cratons_first=cratons_first)
    world.simulate_climate_biomes = False

    def refuse(*_args, **_kwargs):
        raise AssertionError("climate solved while recording stats with climate off")

    monkeypatch.setattr(climate, "compute_climate", refuse)
    monkeypatch.setattr(climate, "compute_climate_cached", refuse)
    steps = 3
    for _ in range(steps):
        step_world(world, years=1_000_000)
    assert len(world.stats_history) == steps + 1
    for row in world.stats_history[1:]:
        assert row["land_fraction"] is None and row["ocean_fraction"] is None
        assert row["elevation_mean_m"] is None and row["precipitation_mean_mm"] is None
        assert row["biome_land_fraction"] == {} and row["land_fraction_stale"] is False
        assert row["hc_mean_m"] is not None and row["land_fraction_node"] is not None
        assert row["continental_material_ledger"]


def test_a_zero_year_step_records_no_second_history_row():
    world = generate_world(seed=10, num_plates=8, cratons_first=False)
    world.simulate_climate_biomes = False
    step_world(world, years=0)
    assert len(world.stats_history) == 1


@pytest.mark.usefixtures("climate_on")
def test_step_world_progress_labels_phases_in_order(make_climate_step_world):
    # The run overlay's phase text (#629): per-pass labels plus one label per tail
    # phase boundary, fractions non-decreasing to exactly 1.0.
    world = make_climate_step_world()
    progress = [m for m in step_world_progress(world, years=1_000_000) if m[0] == "progress"]
    fractions = [fraction for _, fraction, _ in progress]
    assert fractions[-1] == 1.0
    assert all(b >= a for a, b in zip(fractions, fractions[1:]))
    phases = [phase for _, _, phase in progress]
    assert phases[0] == "Moving plates"
    assert phases[-1] == "Balancing sea level"
    assert "Raising mantle plumes" in phases
    ordered = [
        "Moving plates",
        "Reshaping plates",
        "Merging and splitting plates",
        "Filling seafloor gaps",
        "Resolving glaciers",
        "Raising volcanoes",
        "Forming natural resources",
        "Balancing sea level",
    ]
    positions = [phases.index(phase) for phase in ordered]
    assert positions == sorted(positions)


def test_step_world_progress_with_everything_off_labels_only_the_final_pass(make_step_world):
    # Movement and climate off: no per-plate units and no tail phases, so the only
    # labels are the sea-level pass's own boundary and completion lines.
    world = make_step_world()
    world.simulate_plate_movement = False
    world.simulate_climate_biomes = False
    assert list(step_world_progress(world, years=1_000_000)) == [
        ("progress", 0.0, "Balancing sea level"),
        ("progress", 1.0, "Balancing sea level"),
    ]


def test_step_world_gives_plates_nonzero_omega(make_step_world):
    world = make_step_world()
    step_world(world, years=1_000_000)
    rates = [np.linalg.norm(p.omega) for p in world.plates]
    assert any(r > 0 for r in rates)


@pytest.mark.usefixtures("climate_on")
def test_hydrology_cache_step_freezes_when_climate_toggled_off(make_climate_step_world):
    # World.hydrology_cache_step (see its own docstring, GitHub issue #121) is how
    # stats.compute_stats tells "hydrology_cache reflects this step" apart from "hydrology_
    # cache is frozen from whenever simulate_climate_biomes was last on" -- it must track
    # World.steps_taken exactly while climate is on, then stop advancing the instant it's
    # toggled off, even though tectonics (and steps_taken itself) keep moving.
    world = make_climate_step_world()
    step_world(world, years=1_000_000)
    assert world.hydrology_cache is not None
    assert world.hydrology_cache_step == world.steps_taken

    world.simulate_climate_biomes = False
    step_world(world, years=1_000_000)
    assert world.hydrology_cache is not None  # last-good value, not cleared
    assert world.hydrology_cache_step != world.steps_taken


def test_different_plates_generally_acquire_different_omegas_after_a_step():
    world = generate_world(seed=14, num_plates=10)
    step_world(world, years=1_000_000)
    omegas = np.array([p.omega for p in world.plates])
    # Not every plate should have picked up an identical rotation from a spatially-varying
    # mantle flow field.
    assert not np.allclose(omegas, omegas[0], atol=1e-12)


def test_generate_world_logs_a_generation_event():
    world = generate_world(seed=15, num_plates=8, continental_fraction=3 / 8, cratons_first=False)
    assert len(world.events) == 1
    elapsed, message = world.events[0]
    assert elapsed == 0.0
    assert "8 plates" in message and "3 continental" in message


def test_step_world_advances_the_step_counter(make_step_world):
    # steps_taken drives merge_split.py's defragmentation cadence (see DEFRAG_INTERVAL_STEPS)
    # -- one increment per step_world call regardless of years, since that pass tracks
    # accumulated topology drift, not elapsed time.
    world = make_step_world()
    assert world.steps_taken == 0
    step_world(world, years=1_000_000)
    step_world(world, years=50_000)
    assert world.steps_taken == 2


@pytest.mark.usefixtures("climate_on")
def test_step_world_at_doubled_climate_density_does_not_crash_and_uses_the_finer_grid():
    # End-to-end: erosion.py (every step) and main.py's controls route both compute climate
    # against world.climate_density -- this confirms that actually happens, not just that
    # climate.compute_climate itself accepts a height/width override.
    world = generate_world(seed=16, num_plates=8, continental_fraction=0.5, land_fraction=0.35, climate_density=2.0)
    step_world(world, years=1_000_000)
    assert world.climate_cache is not None
    assert world.climate_cache.elevation_m.shape == climate.grid_dimensions(2.0)


def test_pinned_omega_overrides_the_real_torque_balance(make_step_world):
    """World.pinned_omegas prescribes one plate's rate while the other plates still solve."""
    world = make_step_world()
    pinned_plate = world.plates[0]
    pinned_omega = np.array([0.0, 0.0, 0.05])
    world.pinned_omegas[pinned_plate.plate_id] = pinned_omega

    step_world(world, years=1_000_000)

    assert np.allclose(pinned_plate.omega, pinned_omega)
    # Every other plate still goes through the real torque balance and (almost certainly)
    # doesn't land on this exact hand-picked value.
    others = [p for p in world.plates if p.plate_id != pinned_plate.plate_id]
    assert any(not np.allclose(p.omega, pinned_omega) for p in others)


def test_pinned_omegas_backfilled_on_load_of_an_older_save():
    from app import persistence

    world = generate_world(seed=10, num_plates=4)
    del world.__dict__["pinned_omegas"]

    loaded = persistence.load_world_bytes(persistence.save_world_bytes(world))
    assert loaded.pinned_omegas == {}


def test_step_world_reconciles_gap_tracks_alongside_fill_gaps(make_step_world):
    from app import gaps

    world = make_step_world()
    assert world.gap_tracks == []
    for _ in range(gaps.GAP_FILL_INTERVAL_STEPS):
        step_world(world, years=1_000_000)
    # Ordinary boundary-growth catch-up lag can leave small (sub-MIN_GAP_NODES) transient
    # slivers even on a healthy world -- GAP_AGE_MIN_CLUSTER_NODES is deliberately far below
    # MIN_GAP_NODES so the tracker surfaces those too (see gaps.py's own module docstring on
    # "ordinary catch-up lag" vs a genuine void). The real health signal is that none of them
    # are big enough for fill_gaps to react to.
    assert isinstance(world.gap_tracks, list)
    assert all(track.node_count < gaps.MIN_GAP_NODES for track in world.gap_tracks)


def test_quad_world_keeps_its_represented_area_between_gap_fill_intervals():
    """Issue #259: quad retreat removes cells every step, so gap repair has to keep up every
    step -- otherwise the area the surface represents sags ~0.5% of the sphere per step until
    the next interval and eustatic sea level jumps with it."""
    from app.sparse_quad_patch import PLANET_RADIUS_M

    world = generate_world(seed=3, node_density=0.5, cratons_first=False)
    sphere_m2 = 4.0 * np.pi * PLANET_RADIUS_M**2
    for _ in range(2):
        step_world(world, years=1_000_000)
        represented = sum(float(np.sum(p.surface_nodes().area_m2)) for p in world.plates if p.node_count())
        assert represented / sphere_m2 > 0.995


def test_a_step_reports_reshaping_plates_as_one_span_not_one_per_plate():
    """Regression (#809 review): the overlay credits a phase's share of the bar when its span
    finishes, so a span per plate would add the whole share after the first plate and then stall."""
    world = generate_world(seed=3, node_density=0.5, cratons_first=False)
    with trace.recording() as recorder:
        step_world(world, years=1_000_000)

    assert len(world.plates) > 1
    assert recorder.stats[("Reshaping plates",)][2] == 1
    assert recorder.groups["Reshaping plates"] == trace.PLATES


def test_record_removed_points_is_a_noop_for_an_empty_array():
    world = generate_world(seed=10, num_plates=4)
    world.record_removed_points(np.zeros((0, 3)), plate_id=0)
    assert world.removed_points_log == []


def test_record_removed_points_appends_with_current_elapsed_years():
    from app.world import World

    world = World(seed=0, plates=[], mantle_centers=[])
    world.elapsed_years = 5_000_000.0
    points = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
    world.record_removed_points(points, plate_id=3)
    assert len(world.removed_points_log) == 2
    for point, removed_years, plate_id in world.removed_points_log:
        assert removed_years == 5_000_000.0
        assert plate_id == 3
    np.testing.assert_array_equal(np.array([p for p, _, _ in world.removed_points_log]), points)


def test_record_removed_points_caps_the_log_evicting_oldest_first():
    from app.world import MAX_REMOVED_POINTS_LOG, World

    world = World(seed=0, plates=[], mantle_centers=[])
    over_cap = MAX_REMOVED_POINTS_LOG + 50
    for i in range(over_cap):
        world.elapsed_years = float(i)
        world.record_removed_points(np.array([[float(i), 0.0, 0.0]]), plate_id=0)
    assert len(world.removed_points_log) == MAX_REMOVED_POINTS_LOG
    # Oldest entries (elapsed_years 0..49) were evicted; the most recent ones survive.
    surviving_years = {removed_years for _, removed_years, _ in world.removed_points_log}
    assert min(surviving_years) == float(over_cap - MAX_REMOVED_POINTS_LOG)
    assert max(surviving_years) == float(over_cap - 1)


def test_step_world_ends_with_every_column_inside_its_caps(monkeypatch):
    """Issue #256: "Hc, Hm within caps" is a hard per-step invariant (docs/plate-surface-
    baseline.md section 3.1). A writer that leaves a column outside them -- simulated here by
    the last Hc/Hm writer in the step -- is caught by the end-of-step clamp, which books what
    it changed in `phase_budget`."""
    from app import lithosphere
    from app.hydroclimate import volcanism

    world = generate_world(seed=3, node_density=0.5, cratons_first=False)
    world.simulate_climate_biomes = False
    world.debug_diagnostics = True
    original = volcanism.apply_volcanic_activity

    def breach(world, years):
        original(world, years)
        plate = max(world.plates, key=lambda p: p.node_count())
        hm = plate.collect("mantle_lithosphere_thickness_m").copy()
        hc = plate.collect("crustal_thickness_m").copy()
        hm[0], hm[1], hc[2] = 1.0, 1.5 * lithosphere.MAX_MANTLE_LITHOSPHERE_THICKNESS_M, 0.0
        plate.set_fields_on_plate(crustal_thickness_m=hc, mantle_lithosphere_thickness_m=hm)

    monkeypatch.setattr(volcanism, "apply_volcanic_activity", breach)
    step_world(world, years=1_000_000)

    for plate in world.plates:
        hc = plate.collect("crustal_thickness_m")
        hm = plate.collect("mantle_lithosphere_thickness_m")
        assert np.all((hc >= lithosphere.MIN_CRUSTAL_THICKNESS_M) & (hc <= lithosphere.MAX_CRUSTAL_THICKNESS_M))
        assert np.all((hm >= lithosphere.MIN_MANTLE_LITHOSPHERE_THICKNESS_M) & (hm <= lithosphere.MAX_MANTLE_LITHOSPHERE_THICKNESS_M))
    clamp = world.phase_budget["column_cap_clamp"]["scopes"]["all"]
    assert clamp["sum_hc_after"] > clamp["sum_hc_before"]
    assert clamp["sum_hm_after"] != clamp["sum_hm_before"]


@pytest.mark.usefixtures("climate_on")
def test_step_world_progress_sends_heartbeats_from_its_slow_tail(monkeypatch, make_climate_step_world):
    # GitHub issue #611: the tail past the plate loops (topology, climate/erosion,
    # caps, sea level) has no per-plate loop of its own, so a slow step went silent.
    # An overdue tick must fire at each slow sub-boundary carrying the tail fraction --
    # while a fast step stays exactly as silent as before. Progress lines are tagged
    # ("progress", fraction, phase) (#629); heartbeats stay ("heartbeat", fraction).
    world = make_climate_step_world()
    now = [0.0]

    def _fast_clock():
        now[0] += PROGRESS_HEARTBEAT_INTERVAL_S + 1.0
        return now[0]

    monkeypatch.setattr("app.world._monotonic", _fast_clock)
    messages = list(step_world_progress(world, 1_000_000))
    progress = [m for m in messages if m[0] == "progress"]
    heartbeats = [m for m in messages if m[0] == "heartbeat"]
    assert len(progress) == 2 * len(world.plates) + 8  # per-plate units plus one labeled line per tail phase
    fractions = [m[1] for m in progress]
    assert fractions == sorted(fractions) and fractions[-1] == 1.0
    assert len(heartbeats) == 4  # topology, erosion, geology, caps
    assert all(m[1] == fractions[-2] for m in heartbeats)  # tail fraction, no progress implied


@pytest.mark.usefixtures("climate_on")
def test_step_world_progress_stays_silent_between_ticks_when_fast(make_climate_step_world):
    # The mirror: a fast step's own per-plate ticks already prove life, so no
    # heartbeat should pad the stream (progress lines still carry their labels, #629).
    world = make_climate_step_world()
    messages = list(step_world_progress(world, 1_000_000))
    assert all(m[0] == "progress" for m in messages)
    assert len(messages) == 2 * len(world.plates) + 8
    assert "Moving magma" not in [m[2] for m in messages]  # interval-gated: step 1 isn't its turn


def test_step_world_progress_labels_interval_gated_tail_passes(make_step_world):
    # Interval-gated tail passes label only on their own steps (#629): with steps_taken
    # at 3, the increment to 4 fires the magma-transport interval.
    world = make_step_world()
    world.steps_taken = 3
    progress = [m for m in step_world_progress(world, years=1_000_000) if m[0] == "progress"]
    assert "Moving magma" in [phase for _, _, phase in progress]


def test_generate_world_progress_sends_heartbeats_from_its_slow_tail(monkeypatch):
    # Same #611 reasoning for world creation: the relief/soil/finish-bootstrap
    # sub-calls subdivide the final third so a multi-minute generation reads as alive.
    now = [0.0]

    def _fast_clock():
        now[0] += PROGRESS_HEARTBEAT_INTERVAL_S + 1.0
        return now[0]

    monkeypatch.setattr("app.world._monotonic", _fast_clock)
    messages = list(generate_world_progress(seed=10, num_plates=8))
    assert [m[0] for m in messages] == ["progress", "progress", "heartbeat", "heartbeat", "heartbeat", "progress", "done"]
    assert [m[1] for m in messages if m[0] != "done"] == [1 / 3, 2 / 3, 3 / 4, 5 / 6, 11 / 12, 1.0]


def test_step_world_progress_enables_partial_fill(monkeypatch):
    # Ordinary evolution must opt in to Branch B partial filling (#1321) while generation
    # snapping and live edits leave update_sea_level's default False.
    from app.hydroclimate import eustasy

    calls = []
    real_update = eustasy.update_sea_level

    def spy(w, *args, **kwargs):
        calls.append(dict(kwargs))
        return real_update(w, *args, **kwargs)

    monkeypatch.setattr(eustasy, "update_sea_level", spy)
    world = generate_world(seed=10, num_plates=6, node_density=0.3, climate_density=0.3, fluid_density=0.3)
    calls.clear()
    list(step_world_progress(world, 1_000_000))
    assert calls == [{"partial_fill": True}]


def test_step_world_audits_buoyant_crust_straight_after_the_faults(make_step_world, monkeypatch):
    """Fault losses are attributed to the fault phase, before topology moves anything (#838)."""
    world = make_step_world()
    calls = []
    real_audit, real_faults = terranes.audit_world, faults.update_faults
    real_snapshot = terranes.world_live_volumes_m3
    real_topology, real_reconcile = merge_split.apply_topology_changes, faults.reconcile_faults
    monkeypatch.setattr(merge_split, "apply_topology_changes", lambda w, y: calls.append("changes") or real_topology(w, y))
    monkeypatch.setattr(faults, "reconcile_faults", lambda w: calls.append("reconcile") or real_reconcile(w))
    monkeypatch.setattr(terranes, "audit_world", lambda w, phase: calls.append(phase) or real_audit(w, phase))
    monkeypatch.setattr(faults, "update_faults", lambda w, y: calls.append("faults") or real_faults(w, y))
    monkeypatch.setattr(
        terranes, "world_live_volumes_m3", lambda w: calls.append("snapshot") or real_snapshot(w)
    )

    step_world(world, 1_000_000)

    assert calls[:8] == [
        "tectonic", "faults", "fault_relief", "snapshot", "changes", "snapshot", "topology", "reconcile",
    ]


def _plateau_volume(plate):
    return plate.collect("plateau_crust_m") @ plate.node_areas_m2()


def _check_buoyant_topology(monkeypatch, plates, change):
    """Isolate topology between progress yields, before gap fill can grow the tiny patches (#1453)."""
    world = World(seed=0, plates=[], node_density=1.0, simulate_climate_biomes=False, plume_multiplier=0.0)
    expected = {}

    def apply(w, years):
        expected.update(change(w, years))
        return []

    monkeypatch.setattr(merge_split, "apply_topology_changes", apply)
    with closing(step_world_progress(world, 1e6)) as progress:
        assert next(progress)[2] == "Merging and splitting plates"
        world.plates = plates
        ledger = terranes.ensure_ledger(world)
        initial = sum(map(_plateau_volume, plates))
        # Existing thinning belongs to an earlier step and must not offset today's removal.
        prior = 0.1 * initial
        terranes.record(ledger, "plume_head", "emplaced_m3", initial + prior)
        terranes.record(ledger, "plume_head", "thinned_m3", prior)
        assert next(progress)[2] == "Filling seafloor gaps"

        accounts = ledger["plume_head"]
        residual = terranes.balance_residual(ledger, terranes.world_live_volumes_m3(world))
        expected["thinned_m3"] = prior + expected.get("thinned_m3", 0.0)
        for name in terranes.BALANCE_ACCOUNTS:
            if name != "emplaced_m3":
                assert accounts[name] == pytest.approx(expected.get(name, 0.0), rel=1e-12), name
        clip = expected.get("clipped_m3", 0.0)
        assert accounts["clipped_by_phase"] == pytest.approx({"topology": clip} if clip else {}, rel=1e-12)
        for source, error in residual.items():
            assert abs(error) <= 1e-9 * max(ledger[source]["emplaced_m3"], 1.0)
        for plate in world.plates:
            capacity = np.maximum(plate.collect("crustal_thickness_m") - lithosphere.REFERENCE_HC_OCEANIC_M, 0)
            assert np.all(plate.collect("plateau_crust_m") <= capacity + 1e-9)


@pytest.mark.parametrize("hc,remove_sliver", [(20_000.0, False), (17_000.0, False), (20_000.0, True)])
def test_buoyant_topology_failed_rift(monkeypatch, hc, remove_sliver):
    plate = quad_plate(1, crustal_thickness_m=hc, plateau_crust_m=6_000.0)
    plates = [plate]
    if remove_sliver:
        plates.append(quad_plate(2, columns=[10], crustal_thickness_m=17_000.0, plateau_crust_m=6_000.0))

    def rift(world, years):
        removed = _plateau_volume(plates[1]) if remove_sliver else 0.0
        merge_split.remove_defunct_plates(world)
        assert world.plates == [plate]
        before = _plateau_volume(plate)
        plate.apply_failed_rift(np.array([0.0, 0.0, 1.0]), line_spacing_rad(world.node_density), world, years)
        thinned = before - _plateau_volume(plate)
        assert thinned > 0
        over = plate.collect("plateau_crust_m") - (plate.collect("crustal_thickness_m") - 11_000.0)
        clip = np.maximum(over, 0) @ plate.node_areas_m2()
        assert (clip > 0) == (hc == 17_000.0)
        return {"thinned_m3": thinned, "topology_removed_m3": removed, "clipped_m3": clip}

    _check_buoyant_topology(monkeypatch, plates, rift)


def test_buoyant_topology_partial_merge(monkeypatch):
    keep = quad_plate(1, columns=range(-8, -3))
    # The rotated patch partially covers a rim of new cells. Their combined area
    # exceeds the donor's, so volume restoration scales down both thicknesses (#1453).
    frame = geometry.rotation_matrix(np.array([1.0, 0.0, 0.0]), np.deg2rad(10))
    absorb = quad_plate(
        2, columns=range(6), rows=range(6), frame=frame, crustal_thickness_m=17_000.0, plateau_crust_m=6_000.0
    )

    def merge(world, years):
        old_keys = keep.cell_keys.copy()
        merge_split.merge_plates(world, 1, 2)
        new = ~np.isin(keep.cell_keys, old_keys)
        assert new.any()
        area = keep.node_areas_m2()[new].sum()
        ratio = absorb.node_areas_m2().sum() / area
        assert 0 < ratio < 1
        # A 17/6 km column scaled by r overfills by 6r - (17r - 11) km.
        clip = 11_000.0 * (1 - ratio) * area
        over = keep.collect("plateau_crust_m") - (keep.collect("crustal_thickness_m") - 11_000.0)
        assert np.maximum(over, 0) @ keep.node_areas_m2() == pytest.approx(clip, rel=1e-12)
        return {"clipped_m3": clip}

    _check_buoyant_topology(monkeypatch, [keep, absorb], merge)
