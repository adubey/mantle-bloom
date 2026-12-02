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


def test_worlds_step_concurrently_with_sequential_results():
    # #1043: with the compute gate gone, several worlds step at the same time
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


def test_mutating_another_world_answers_while_one_world_is_locked():
    # #1043 (review): with no compute gate, a mutating route on world B must
    # not wait for world A's step. A holds its session lock; B's rename --
    # which takes only B's lock -- still answers promptly.
    from fastapi.testclient import TestClient

    from app import debug_worlds, main

    scenario = sorted(debug_worlds.DEBUG_SCENARIOS)[0]
    session_a = main._registry.create(name="parallel-a")
    session_b = main._registry.create(name="parallel-b")
    main._wire_session(session_a)
    main._wire_session(session_b)
    session_a.world = debug_worlds.generate_debug_world(scenario, seed=1)
    session_b.world = debug_worlds.generate_debug_world(scenario, seed=2)
    result: dict = {}

    def patch_b():
        with TestClient(main.app, base_url="http://localhost", client=("127.0.0.1", 50000)) as client:
            resp = client.patch(f"/worlds/{session_b.world_id}", json={"name": "renamed-b"})
        result["status"] = resp.status_code

    try:
        with session_a.lock:
            worker = threading.Thread(target=patch_b)
            worker.start()
            worker.join(15)
            assert not worker.is_alive(), "world B's PATCH waited on world A's lock"
        assert result["status"] == 200
        assert session_b.name == "renamed-b"
    finally:
        main._registry.remove(session_a.world_id)
        main._registry.remove(session_b.world_id)


def test_session_operation_busy_flag():
    registry = WorldRegistry(max_worlds=1)
    session = registry.create()
    assert session.begin_operation() is True
    assert session.begin_operation() is False
    session.end_operation()
    assert session.begin_operation() is True

