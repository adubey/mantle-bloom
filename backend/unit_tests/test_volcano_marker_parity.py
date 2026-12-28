"""Guard the #1415 comparison against vacuous coverage and broad exclusions."""
import runpy
from pathlib import Path

import numpy as np

from app import surface_parity, volcano_sources
from app.world import World
from .quad_fixtures import quad_plate

diagnostic = runpy.run_path(str(Path(__file__).resolve().parents[2] / "bin/debug/volcano_marker_parity.py"))


def test_source_replay_keeps_visibility_physical_flags_and_countdowns_in_hash():
    plate = quad_plate(1, columns=range(1), is_volcano=True, volcano_marker=True)
    world = World(seed=42, plates=[plate])

    def snapshot():
        return diagnostic["_step_record"](world, 0, "branch", 0., 0, {}, sources=True)

    initial = snapshot()
    assert initial["sources"]["unknown_vent"] == initial["sources"]["unknown_marker"] == 1
    assert initial["state_hash"] == surface_parity.state_hash(world, exclude=("volcano_sources",))
    plate.set_fields_on_plate(volcano_sources=np.array([volcano_sources.ARC | volcano_sources.TAIL]))
    known = snapshot()
    assert known["state_hash"] == initial["state_hash"]
    assert known["sources"]["arc"] == known["sources"]["tail"] == known["sources"]["both_markers"] == 1
    assert known["sources"]["unknown_marker"] == 0
    for name, value in (("is_volcano", False), ("volcano_marker", False), ("volcano_active_years_remaining", 1.)):
        old = plate.collect(name)
        plate.set_fields_on_plate(**{name: np.array([value])})
        assert snapshot()["state_hash"] != initial["state_hash"], name
        plate.set_fields_on_plate(**{name: old})


def test_marker_counts_alone_cannot_pass_source_coverage():
    initial = {"step": 0, "markers": {"physical_volcanoes": 1},
               "sources": {"unknown_vent": 1, "known_vent": 0, "unknown_marker": 0}}
    final = {"step": 1, "ledgers": {"phase_budget": {"calls": 1}},
             "markers": {"arc_added": 5, "tail_added": 5},
             "sources": {"arc": 0, "tail": 0, "known_vent": 1, "unknown_marker": 0}}
    arm = {"records": [initial, final], "steps": 1, "compare_sources": True, "save_sha256": "same"}
    failures = []
    diagnostic["_check_sources"](arm, arm, failures)
    assert failures == ["No recorded arc evidence.", "No recorded tail evidence."]


def test_normalize_saved_magma_coordinates():
    assert diagnostic["_normalize_ledger"]({"origin_xyz": np.eye(3)[0]}) == {"origin_xyz": [1., 0., 0.]}
