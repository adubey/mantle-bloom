"""The multi-world registry and sessions (#563)."""

import re
import threading

import pytest

from app.world_registry import UnknownWorldError, WorldLimitReached, WorldRegistry


def test_create_list_get_remove():
    registry = WorldRegistry(max_worlds=4)
    a = registry.create(name="A")
    b = registry.create()
    assert a.world_id != b.world_id
    # Unnamed worlds default to an exoplanet-style name (#597), not "Untitled world".
    assert re.fullmatch(r".+ [b-g]", b.name), b.name
    assert registry.get(a.world_id) is a
    assert [s.world_id for s in registry.list()] == [a.world_id, b.world_id]
    assert registry.remove(a.world_id) is a
    with pytest.raises(UnknownWorldError):
        registry.get(a.world_id)
    with pytest.raises(UnknownWorldError):
        registry.remove(a.world_id)


def test_cap_blocks_new_records_but_adopt_restores_past_it():
    registry = WorldRegistry(max_worlds=1)
    registry.create()
    with pytest.raises(WorldLimitReached):
        registry.create()
    from app.world_registry import WorldSession

    registry.adopt(WorldSession(world_id="restored"))
    assert len(registry) == 2


def test_record_round_trip_fields():
    registry = WorldRegistry(max_worlds=2)
    session = registry.create(name="Kepler", is_public=True)
    record = session.record()
    assert record == {
        "world_id": session.world_id,
        "name": "Kepler",
        "is_public": True,
        "is_default": False,
        "viewer_view": "combined",
        "viewer_rotation": None,
        "created_at": session.created_at,
        "updated_at": session.updated_at,
    }


def test_set_default_keeps_exactly_one_default_under_concurrency():
    # #755: at most one world is the /view default, even when two owner tabs
    # set different worlds at the same time.
    registry = WorldRegistry(max_worlds=4)
    sessions = [registry.create(name=name) for name in "ABCD"]
    threads = [
        threading.Thread(target=registry.set_default, args=(session.world_id,))
        for session in sessions
        for _ in range(5)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    defaults = [s for s in registry.list() if s.is_default]
    assert len(defaults) == 1
    assert registry.default() is defaults[0]
    registry.set_default(None)
    assert registry.default() is None
    assert not any(s.is_default for s in registry.list())


@pytest.mark.usefixtures("concurrent_compute")
def test_worlds_step_concurrently_with_sequential_results():
    # #1043: in automatic mode, several worlds step at the same time
    # and land exactly where sequential stepping lands. This is the
    # thread-safety claim the gate used to make unnecessary, exercised through
    # the real step path: a barrier guarantees the steps overlap, and the
    # whole world (not just points and elapsed years) must match. Compared by
    # replay fingerprint, not raw save bytes: saves carry wall-clock fields
    # that differ between any two runs, sequential ones included.
    import copy

    from app import debug_worlds, replay_log
    from app.world import step_world

    scenario = sorted(debug_worlds.DEBUG_SCENARIOS)[0]
    bases = [debug_worlds.generate_debug_world(scenario, seed=seed) for seed in (1, 2, 3, 4)]
    sequential = [copy.deepcopy(w) for w in bases]
    for w in sequential:
        step_world(w, 100_000.0)
        step_world(w, 100_000.0)

    barrier = threading.Barrier(len(bases))
    errors: list[BaseException] = []

    def run(world):
        try:
            barrier.wait(timeout=30)
            step_world(world, 100_000.0)
            step_world(world, 100_000.0)
        except BaseException as exc:  # noqa: BLE001 -- re-asserted below
            errors.append(exc)

    threads = [threading.Thread(target=run, args=(w,)) for w in bases]
    for t in threads:
        t.start()
    for t in threads:
        t.join(120)
        assert not t.is_alive()
    assert errors == []
    for got, want in zip(bases, sequential):
        assert got.elapsed_years == want.elapsed_years
        assert replay_log.fingerprint(got) == replay_log.fingerprint(want)




def test_session_operation_busy_flag():
    registry = WorldRegistry(max_worlds=1)
    session = registry.create()
    assert session.begin_operation() is True
    assert session.begin_operation() is False
    session.end_operation()
    assert session.begin_operation() is True


def test_queued_atmosphere_mode_switching_and_pruning():
    registry = WorldRegistry(max_worlds=1)
    session = registry.create()
    session.set_controls_snapshot({
        "atmosphere_mode": "manual",
        "atmosphere_pressure_bar": 1.01325,
        "greenhouse_optical_depth": 0.62,
        "co2_ppm": 400.0,
        "background_pressure_bar": 1.0128447,
    })
    session._accepting_pending_controls = True
    # Switch to composition and enqueue a follow-up CO2 edit against pending state.
    queued, _base, pending = session.try_queue_pending_controls({"atmosphere_mode": "composition", "co2_ppm": 1000.0})
    assert queued is True
    assert pending["atmosphere_mode"] == "composition"
    queued, _base, pending = session.try_queue_pending_controls({"co2_ppm": 1200.0})
    assert queued is True
    assert pending["co2_ppm"] == 1200.0
    # Manual key while pending mode is composition must be rejected without mutating pending.
    with pytest.raises(ValueError, match="atmosphere_mode='manual'"):
        session.try_queue_pending_controls({"atmosphere_pressure_bar": 1.5})
    assert session.get_pending_controls()["co2_ppm"] == 1200.0
    # Switching back to manual prunes incompatible pending composition keys.
    queued, _base, pending = session.try_queue_pending_controls({"atmosphere_mode": "manual", "greenhouse_optical_depth": 0.8})
    assert queued is True
    assert "co2_ppm" not in pending
    assert pending["greenhouse_optical_depth"] == 0.8
    # Reset rejects simultaneous explicit atmosphere fields.
    with pytest.raises(ValueError, match="reset_atmosphere_to_earth"):
        session.try_queue_pending_controls({"reset_atmosphere_to_earth": True, "co2_ppm": 500.0})
    queued, _base, pending = session.try_queue_pending_controls({"reset_atmosphere_to_earth": True})
    assert queued is True
    assert pending["greenhouse_optical_depth"] == 0.62
    assert pending["atmosphere_mode"] == "manual"
    assert "greenhouse_optical_depth" not in session.get_pending_controls()
    # Unrelated request with reset_atmosphere_to_earth=False must not cancel a pending reset.
    session.try_queue_pending_controls({"reset_atmosphere_to_earth": False, "star_temperature_k": 5000.0})
    assert session.get_pending_controls().get("reset_atmosphere_to_earth") is True

    # Pending reset overlays Earth manual defaults: follow-up manual edit keeps reset flag
    # separate (so drain+apply never mixes manual/composition keys); composition edit rejected.
    with pytest.raises(ValueError, match="atmosphere_mode='composition'"):
        session.try_queue_pending_controls({"co2_ppm": 1200.0})
    queued, _base, pending = session.try_queue_pending_controls({"atmosphere_pressure_bar": 1.5})
    assert queued is True
    assert session.get_pending_controls().get("reset_atmosphere_to_earth") is True
    assert pending["atmosphere_mode"] == "manual"
    assert pending["atmosphere_pressure_bar"] == 1.5
    assert pending["greenhouse_optical_depth"] == 0.62

    # Drain-to-publication window keeps drained authority visible in proposed state.
    session.clear_pending_controls()
    session.try_queue_pending_controls({"atmosphere_mode": "composition", "co2_ppm": 1000.0})
    drained = session.drain_pending_controls()
    assert drained["atmosphere_mode"] == "composition"
    base, unapplied = session.get_proposed_controls_state()
    assert base is not None and unapplied["atmosphere_mode"] == "composition"
    queued, _base, pending = session.try_queue_pending_controls({"co2_ppm": 1200.0})
    assert queued is True
    assert pending["co2_ppm"] == 1200.0
    with pytest.raises(ValueError, match="atmosphere_mode='manual'"):
        session.try_queue_pending_controls({"atmosphere_pressure_bar": 2.0})
    # Failed in-flight mode switch drops dependent CO2 edit while keeping independent edits.
    session.try_queue_pending_controls({"star_temperature_k": 4800.0})
    session.set_last_controls_error("failed to apply")
    after_err = session.get_pending_controls()
    assert "co2_ppm" not in after_err
    assert after_err["star_temperature_k"] == 4800.0

    # Reset -> manual edit -> explicit switch to composition prunes opposite-mode manual keys.
    session.clear_pending_controls()
    session.try_queue_pending_controls({"reset_atmosphere_to_earth": True})
    session.try_queue_pending_controls({"atmosphere_pressure_bar": 1.5})
    queued, _b, unapp = session.try_queue_pending_controls({
        "atmosphere_mode": "composition", "co2_ppm": 800.0, "star_temperature_k": 5100.0,
    })
    assert queued is True
    assert "atmosphere_pressure_bar" not in session.get_pending_controls()
    assert unapp["atmosphere_mode"] == "composition"
    assert unapp["co2_ppm"] == 800.0
    assert unapp["star_temperature_k"] == 5100.0

