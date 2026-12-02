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


def test_two_worlds_step_concurrently_with_sequential_results():
    # #1043: with the compute gate gone, two worlds step at the same time --
    # each under its own session lock -- and land exactly where sequential
    # stepping lands. This is the thread-safety claim the gate used to make
    # unnecessary, exercised through the real step path.
    import copy

    import numpy as np

    from app import debug_worlds, plates
    from app.world import step_world

    scenario = sorted(debug_worlds.DEBUG_SCENARIOS)[0]
    base_a = debug_worlds.generate_debug_world(scenario, seed=1)
    base_b = debug_worlds.generate_debug_world(scenario, seed=2)
    seq_a, seq_b = copy.deepcopy(base_a), copy.deepcopy(base_b)
    step_world(seq_a, 100_000.0)
    step_world(seq_b, 100_000.0)

    errors: list[BaseException] = []

    def run(world):
        try:
            step_world(world, 100_000.0)
        except BaseException as exc:  # noqa: BLE001 -- re-asserted below
            errors.append(exc)

    threads = [threading.Thread(target=run, args=(w,)) for w in (base_a, base_b)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert errors == []
    for got, want in ((base_a, seq_a), (base_b, seq_b)):
        assert got.elapsed_years == want.elapsed_years
        got_points = plates.collect_all_points(got.plates)
        want_points = plates.collect_all_points(want.plates)
        assert (got_points is None) == (want_points is None)
        if got_points is not None and want_points is not None:
            for got_arr, want_arr in zip(got_points, want_points):
                assert np.array_equal(got_arr, want_arr)


def test_session_operation_busy_flag():
    registry = WorldRegistry(max_worlds=1)
    session = registry.create()
    assert session.begin_operation() is True
    assert session.begin_operation() is False
    session.end_operation()
    assert session.begin_operation() is True

