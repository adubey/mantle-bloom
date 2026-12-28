"""Check the #1403 profiler on small spill graphs with known schedules."""
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def graph(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "bin/debug"))
    import lake_components
    return lake_components


def test_components_join_feeders_to_cycles_and_keep_sinks_separate(graph):
    labels, cycles = graph.components({0: 1, 1: 2, 2: 1, 3: 2, 4: None, 5: 4, 6: None})
    assert labels[0] == labels[1] == labels[2] == labels[3]
    assert cycles == {labels[0]: 2}
    assert labels[4] == labels[5]
    assert len({labels[0], labels[4], labels[6]}) == 3


def test_schedule_accounts_for_imbalance_and_serial_barriers(graph):
    assert graph.makespan([12, 3, 1], 1) == 16
    assert graph.makespan([12, 3, 1], 4) == 12
    assert graph.makespan([7, 6, 5, 4], 2) == 11
    assert graph.makespan([], 4) == 0


def test_pass_distinguishes_inactive_bodies_and_actual_deliveries(graph):
    trace = graph.LakeComponents()
    trace.pass_index = 0
    trace.order = lambda bodies, *_: bodies
    trace.transfer = lambda *a, **kw: None
    trace.transitions = lambda *a: None
    trace.accounting = SimpleNamespace(deferred={})
    bodies = [SimpleNamespace(outlet_target_idx=t, members=[i]) for i, t in enumerate([1, 2, 1, -1])]
    owners = dict(enumerate(bodies))
    trace.start_pass(bodies, range(4), owners, {}, 4)

    def advance(body, pending, processed):
        # Only the first lake spills. The return edge in the cycle is dormant.
        if body is bodies[0]:
            pending[id(bodies[1])] = 1
            trace.record_transfer(trace.accounting, body, bodies[1], 1, 1, internal=True, depth=None)
        pending.pop(id(body), None)

    trace.advance = advance
    pending, processed = {}, set()
    for body in bodies[:3]:
        trace.time_body(body, pending, processed)
        processed.add(id(body))
    trace.finish_pass(bodies, bodies)
    assert trace.counts["longest_forward"] == 2
    assert trace.counts["longest_delivery"] == 1
    assert trace.counts["cycles"] == 1
    assert trace.widths == [1]
    assert trace.counts["active"] == 4
    assert trace.counts["advances"] == 3
    assert trace.schedule[4] == trace.schedule[1] == trace.counts["cyclic_component_ns"]


@pytest.mark.parametrize("threads", [0, -3])
def test_invalid_thread_limit_is_rejected(graph, threads):
    import profile_step_scaling

    with pytest.raises(SystemExit, match="positive"):
        profile_step_scaling.configure_workers(threads)
