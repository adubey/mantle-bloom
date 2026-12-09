"""Production route checks that cross registry and world-session boundaries."""

import threading

from fastapi.testclient import TestClient

from app import debug_worlds, main


def test_mutating_another_world_answers_while_one_world_is_locked():
    # #1043 (review): with no compute gate, a mutating route on world B must
    # not wait for world A's step. A holds its session lock; B's rename --
    # which takes only B's lock -- still answers promptly.
    scenario = sorted(debug_worlds.DEBUG_SCENARIOS)[0]
    session_a = main._wire_session(main._registry.create(name="parallel-a"))
    session_b = main._wire_session(main._registry.create(name="parallel-b"))
    session_a.world = debug_worlds.generate_debug_world(scenario, seed=1)
    session_b.world = debug_worlds.generate_debug_world(scenario, seed=2)
    result: dict = {}

    def patch_b():
        with TestClient(
            main.app,
            base_url="http://localhost",
            client=("127.0.0.1", 50000),
        ) as client:
            response = client.patch(
                f"/worlds/{session_b.world_id}", json={"name": "renamed-b"}
            )
        result["status"] = response.status_code

    try:
        with session_a.lock:
            worker = threading.Thread(target=patch_b)
            worker.start()
            worker.join(15)
            assert not worker.is_alive(), "world B's PATCH waited on world A's lock"
        assert result["status"] == 200
        assert session_b.name == "renamed-b"
    finally:
        for session in (session_a, session_b):
            if session.runner is not None:
                session.runner.close()
            main._registry.remove(session.world_id)
