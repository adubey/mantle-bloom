"""Unit tests for RFC 0023 Gate G2 runner and scorecard evaluator (`bin/debug/g2_slab_eval.py`, #1180)."""

from __future__ import annotations

import json
import sys
from argparse import Namespace
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / "bin/debug"), str(REPO / "backend")]

import g2_slab_eval as g2  # noqa: E402


def _sample_row(
    *,
    s2: float,
    s1: float,
    two_sided: float,
    age_all: float,
    age_fresh: float,
    fresh_share: float,
    speed: float = 3.5,
    plates: float = 30.0,
    unfronted: float = 0.01,
    init_pull: float = 0.70,
) -> dict:
    return {
        "s2_area_share_plates_pulled_under_10pct": s2,
        "s1_pulling_share_once": s1,
        "two_sided_share": two_sided,
        "trench_age_all_median_myr": age_all,
        "trench_age_fresh_median_myr": age_fresh,
        "fresh_trench_share": fresh_share,
        "mean_crust_speed_cm_per_yr": speed,
        "plates": plates,
        "unfronted_routed_volume_share_cum": unfronted,
        "initial_slab_pulling_share": init_pull,
    }


def _make_run(seed: int, arm: str, by_myr: dict[str, dict], residual: float = 1e-14, hm_residual: float = 1e-14) -> dict:
    return {
        "protocol": "RFC0023-g2-slab-eval-v1",
        "arm": arm,
        "seed": seed,
        "max_slab_ledger_relative_residual": residual,
        "max_hm_crosscheck_relative_residual": hm_residual,
        "samples": by_myr,
    }


def test_hm_crosscheck_residual_uses_routed_vs_sink():
    # RFC 0023 cross-check (#1180): routed subduction == hm sink, not inventory closure.
    class _Ledger:
        routed_subduction_m3 = 2.0e18

    class _World:
        slab_ledger = _Ledger()
        hm_source_sink_ledger = {
            "oceanic_and_deep_subduction": {"scopes": {"all": {"sink_m3": 2.0e18 * (1.0 - 5e-10)}}}
        }

    assert g2._hm_crosscheck_residual(_World()) == pytest.approx(5e-10)
    _World.hm_source_sink_ledger["oceanic_and_deep_subduction"]["scopes"]["all"]["sink_m3"] = 1.0e18
    assert g2._hm_crosscheck_residual(_World()) == pytest.approx(0.5)
    _World.slab_ledger = None
    assert g2._hm_crosscheck_residual(_World()) == 0.0


def test_arm_generation_kwargs():
    assert g2.arm_generation_kwargs("A0", {"age_force_column": True}) == {"slab_memory": False}
    assert g2.arm_generation_kwargs("A1p", {"age_force_column": True}) == {
        "slab_memory": True, "slab_arm": "A1p", "age_force_column": True,
    }
    assert g2.arm_generation_kwargs("A4", {}, f_seed=0.25) == {
        "slab_memory": True, "slab_arm": "A4", "age_force_column": False, "slab_f_seed": 0.25,
    }
    with pytest.raises(ValueError, match="unknown G2 arm"):
        g2.arm_generation_kwargs("A9", {})


def test_attribution_deltas_and_passing_gate():
    a0_samples = {
        "50": _sample_row(s2=0.19, s1=0.42, two_sided=0.43, age_all=12.0, age_fresh=12.0, fresh_share=1.0),
        "100": _sample_row(s2=0.19, s1=0.41, two_sided=0.47, age_all=10.0, age_fresh=10.0, fresh_share=1.0),
        "150": _sample_row(s2=0.19, s1=0.42, two_sided=0.48, age_all=8.0, age_fresh=8.0, fresh_share=1.0),
        "200": _sample_row(s2=0.27, s1=0.38, two_sided=0.50, age_all=10.5, age_fresh=10.5, fresh_share=1.0),
    }
    arm_runs = {
        "A0": [_make_run(s, "A0", a0_samples) for s in range(20)],
        "A1p": [_make_run(s, "A1p", {t: _sample_row(s2=0.22, s1=0.25, two_sided=0.05, age_all=15.0, age_fresh=15.0, fresh_share=0.6) for t in ("50", "100", "150", "200")}) for s in range(10)],
        "A1m": [_make_run(s, "A1m", {t: _sample_row(s2=0.30, s1=0.22, two_sided=0.04, age_all=25.0, age_fresh=25.0, fresh_share=0.6) for t in ("50", "100", "150", "200")}) for s in range(10)],
        "A1": [_make_run(s, "A1", {t: _sample_row(s2=0.36, s1=0.21, two_sided=0.02, age_all=30.0, age_fresh=30.0, fresh_share=0.5) for t in ("50", "100", "150", "200")}) for s in range(10)],
        "A2": [_make_run(s, "A2", {t: _sample_row(s2=0.44, s1=0.20, two_sided=0.02, age_all=35.0, age_fresh=35.0, fresh_share=0.45) for t in ("50", "100", "150", "200")}) for s in range(10)],
        "A3": [_make_run(s, "A3", {t: _sample_row(s2=0.48, s1=0.20, two_sided=0.02, age_all=40.0, age_fresh=35.0, fresh_share=0.40) for t in ("50", "100", "150", "200")}) for s in range(10)],
        "A4": [_make_run(s, "A4", {t: _sample_row(s2=0.52, s1=0.20, two_sided=0.02, age_all=45.0, age_fresh=36.0, fresh_share=0.42, init_pull=0.75 if s < 16 else 0.30) for t in ("50", "100", "150", "200")}) for s in range(20)],
    }
    summaries = {arm: g2.aggregate_arm_runs(runs) for arm, runs in arm_runs.items()}
    deltas = g2.compute_attribution_deltas(arm_runs)
    assert deltas["A1m-A1p"]["n"] == 10
    assert deltas["A4-A3"]["n"] == 10
    assert deltas["A4-A0"]["n"] == 20
    assert deltas["A1m-A1p"]["200"]["s2_area_share_plates_pulled_under_10pct"] == pytest.approx(0.08)
    assert deltas["A2-A1"]["200"]["s2_area_share_plates_pulled_under_10pct"] == pytest.approx(0.08)

    step2 = [_make_run(s, "A4", {t: _sample_row(s2=0.50, s1=0.21, two_sided=0.02, age_all=42.0, age_fresh=35.0, fresh_share=0.40) for t in ("50", "100", "150", "200")}) for s in range(5)]
    sc = g2.check_step_consistency(arm_runs["A4"][:5], step2)
    assert sc["passed"] is True

    gate = g2.evaluate_g2_gate(summaries, deltas, step_check=sc)
    assert gate["passed"] is True
    assert not any(gate["falsification"].values())


def test_gate_falsification_and_step_check_failures():
    a0_samples = {t: _sample_row(s2=0.20, s1=0.40, two_sided=0.45, age_all=10.0, age_fresh=10.0, fresh_share=1.0) for t in ("50", "100", "150", "200")}
    a4_samples = {t: _sample_row(s2=0.24, s1=0.20, two_sided=0.05, age_all=12.0, age_fresh=20.0, fresh_share=0.10, init_pull=0.20) for t in ("50", "100", "150", "200")}
    arm_runs = {
        "A0": [_make_run(s, "A0", a0_samples) for s in range(10)],
        "A1p": [_make_run(s, "A1p", a4_samples) for s in range(10)],
        "A1m": [_make_run(s, "A1m", a4_samples) for s in range(10)],
        "A1": [_make_run(s, "A1", a4_samples) for s in range(10)],
        "A2": [_make_run(s, "A2", a4_samples) for s in range(10)],
        "A4": [_make_run(s, "A4", a4_samples, residual=1e-5, hm_residual=1e-5) for s in range(10)],
    }
    summaries = {arm: g2.aggregate_arm_runs(runs) for arm, runs in arm_runs.items()}
    deltas = g2.compute_attribution_deltas(arm_runs)
    bad_step2 = [_make_run(s, "A4", {t: _sample_row(s2=0.40, s1=0.20, two_sided=0.05, age_all=12.0, age_fresh=20.0, fresh_share=0.10) for t in ("50", "100", "150", "200")}) for s in range(5)]
    sc = g2.check_step_consistency([_make_run(s, "A4", a4_samples) for s in range(5)], bad_step2)
    assert sc["passed"] is False

    gate = g2.evaluate_g2_gate(summaries, deltas, step_check=sc)
    assert gate["passed"] is False
    assert gate["checks"]["slab_ledger_closure"] is False
    assert gate["checks"]["hm_ledger_closure"] is False
    assert gate["checks"]["cohort_20_seeds"] is False
    assert gate["falsification"]["memory_does_not_concentrate"] is True
    assert gate["falsification"]["memory_adds_nothing_beyond_one_sided"] is True
    assert gate["falsification"]["concentration_only_imposed"] is True
    assert gate["falsification"]["initial_slabs_dont_survive"] is True


def test_cmd_evaluate_with_g0_baseline(tmp_path: Path):
    dev = json.loads((REPO / "analysis/issue958/development-seeds.json").read_text())
    a4_dir = tmp_path / "runs" / "A4"
    step2_dir = tmp_path / "step2"
    a4_dir.mkdir(parents=True)
    step2_dir.mkdir(parents=True)
    for s in dev["seeds"]:
        run = _make_run(int(s), "A4", {t: _sample_row(s2=0.55, s1=0.20, two_sided=0.02, age_all=45.0, age_fresh=38.0, fresh_share=0.45, plates=45.0) for t in ("50", "100", "150", "200")})
        (a4_dir / f"{s}.json").write_text(json.dumps(run))
    for s in dev["stage1"]:
        run = _make_run(int(s), "A4", {t: _sample_row(s2=0.53, s1=0.21, two_sided=0.02, age_all=43.0, age_fresh=36.0, fresh_share=0.44, plates=45.0) for t in ("50", "100", "150", "200")})
        (step2_dir / f"{s}.json").write_text(json.dumps(run))
    out = tmp_path / "eval.json"
    g2.cmd_evaluate(Namespace(
        runs=tmp_path / "runs",
        a0_baseline=REPO / "analysis/rfc0023/g0-baseline.json",
        step2_runs=step2_dir,
        no_initial_slabs=False,
        out=out,
    ))
    data = json.loads(out.read_text())
    assert "A0" in data["arms"] and "A4" in data["arms"]
    assert data["attribution_deltas"]["A4-A0"]["n"] == 20
    assert data["gate"]["passed"] is True


def test_truncated_cohort_and_missing_step_check_fail_closed(tmp_path: Path):
    dev = json.loads((REPO / "analysis/issue958/development-seeds.json").read_text())
    a4_dir = tmp_path / "runs" / "A4"
    a4_dir.mkdir(parents=True)
    for s in dev["seeds"]:
        run = _make_run(int(s), "A4", {t: _sample_row(s2=0.55, s1=0.20, two_sided=0.02, age_all=45.0, age_fresh=38.0, fresh_share=0.45, plates=45.0) for t in ("50", "100")})
        (a4_dir / f"{s}.json").write_text(json.dumps(run))
    out = tmp_path / "eval_trunc.json"
    g2.cmd_evaluate(Namespace(
        runs=tmp_path / "runs",
        a0_baseline=REPO / "analysis/rfc0023/g0-baseline.json",
        step2_runs=None,
        no_initial_slabs=False,
        out=out,
    ))
    data = json.loads(out.read_text())
    assert data["gate"]["passed"] is False
    assert "step_check_2myr" in data["gate"]["missing"]
    assert "fresh_trench_share_200" in data["gate"]["missing"]


def test_seed_subprocess_cmd_forwards_heldout(tmp_path: Path):
    args = Namespace(
        settings=Path("s.json"), setting="flow4-brake0.5", years=200.0, step_myr=1.0,
        node_density=1.0, chunk_km=1250.0, at=[0.0, 50.0, 100.0, 150.0, 200.0],
        pb2002_steps=None, f_seed=None, world_knobs={}, heldout=True,
    )
    cmd = g2._seed_subprocess_cmd(args, "A4", 123, tmp_path / "out.json")
    assert "--heldout" in cmd


def test_slab_ribbons_and_initial_persistence_denominator():
    import numpy as np
    from app import contact_fronts as cf_mod
    from app import slabs
    from app.world import World

    w = World(seed=1, plates=[])
    ribbon = slabs.ribbon_add(
        slabs.SlabRibbon(), front_id=1, t0_years=0.0, t1_years=1e6,
        volume_m3=1e15, area_m2=1e10, age_years=50e6, load_n=1e17,
    )
    w.slab_ribbons = ribbon
    w.slab_ledger.opening_balance_m3 = 1e15
    assert g2._slab_ledger_residual(w) == pytest.approx(0.0)
    scale = g2._seeded_scale_metrics(w)
    assert scale["seeded_ribbon_volume_m3"] == pytest.approx(1e15)

    # 1,000 km active initial front vs 2,500 km seeded at t=0 -> 0.40 persistence (not 1.0 from survivorship bias).
    w.contact_fronts = [
        cf_mod.ContactFront(
            front_id=1, plate_ids=(1, 2), side_a_points=np.zeros((1, 3)), side_b_points=np.zeros((1, 3)),
            normal=np.array([1.0, 0.0, 0.0]), length_m=1_000_000.0, attached_side=1,
            c_a_m=100_000.0, initial_slab_a=True,
        ),
        cf_mod.ContactFront(
            front_id=2, plate_ids=(1, 3), side_a_points=np.zeros((1, 3)), side_b_points=np.zeros((1, 3)),
            normal=np.array([1.0, 0.0, 0.0]), length_m=1_500_000.0, attached_side=-1,
            c_a_m=0.0, initial_slab_a=True,
        ),
    ]
    pers = g2._initial_slab_persistence(w, 2_500_000.0)
    assert pers["initial_slab_pulling_share"] == pytest.approx(0.40)
