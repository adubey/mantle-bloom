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
    accounts = dict.fromkeys(("hm_suture_budget", "ocean_water_volume_m3", "reference_water_volume_m3",
                              "glacier_water_account_m3", "phase_budget"))
    initial = {"step": 0, "ledgers": accounts, "markers": {"physical_volcanoes": 1, "marked_cells": 0},
               "sources": {"unknown_vent": 1, "known_vent": 0, "unknown_marker": 0,
                           "arc": 0, "tail": 0, "both_markers": 0}}
    final = {"step": 1, "ledgers": {**accounts, "phase_budget": {"calls": 1}},
             "markers": {"arc_added": 5, "tail_added": 5, "marked_cells": 0},
             "sources": {"arc": 0, "tail": 0, "both_markers": 0, "known_vent": 1, "unknown_marker": 0}}
    arm = {"records": [initial, final], "steps": 1, "compare_sources": True, "save_sha256": "same"}
    failures = []
    diagnostic["_check_sources"](arm, arm, failures)
    assert failures == ["No recorded arc evidence.", "No recorded tail evidence."]

    # Both producers reached one shared cell but another marker lost its history.
    final["sources"].update(arc=1, tail=1, both_markers=1)
    final["markers"]["marked_cells"] = 2
    failures.clear()
    diagnostic["_check_sources"](arm, arm, failures)
    assert failures == ["Step 1: source counts do not cover all markers."]


def test_normalize_saved_magma_coordinates():
    assert diagnostic["_normalize_ledger"]({"origin_xyz": np.eye(3)[0]}) == {"origin_xyz": [1., 0., 0.]}


def test_source_compare_rejects_physical_change(tmp_path):
    import json
    from argparse import Namespace

    plate = quad_plate(1, columns=range(1), is_volcano=True)
    world = World(seed=42, plates=[plate])
    world.phase_budget = {"calls": 1}
    record = diagnostic["_step_record"]
    start = record(world, 0, "branch", 0., 0, {}, sources=True)
    plate.set_fields_on_plate(volcano_marker=np.array([True]), volcano_sources=np.array([
        volcano_sources.ARC | volcano_sources.TAIL | volcano_sources.MELT]))
    end = record(world, 1, "branch", 0., 1, {}, sources=True)
    arm = dict(records=[start, end], steps=1, compare_sources=True, save_sha256="same",
               split_method="rift_lines", step_years=1, total_topo_bumps=1, total_wall_s=1., peak_rss_mb=1.)
    args = Namespace(base_dir=tmp_path / "baseline", branch_dir=tmp_path / "branch")
    for folder in (args.base_dir, args.branch_dir):
        folder.mkdir()
        (folder / "summary.json").write_text(json.dumps(dict(arm, arm=folder.name)))
    assert diagnostic["cmd_compare"](args) == 0
    end["ledgers"]["ocean_water_volume_m3"] = 123.
    (args.branch_dir / "summary.json").write_text(json.dumps(dict(arm, arm="branch")))
    assert diagnostic["cmd_compare"](args) == 1
