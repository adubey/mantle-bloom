"""Regression tests for the glacier capture and replay diagnostic (#1303)."""

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest


@pytest.fixture
def harness():
    path = Path(__file__).resolve().parents[2] / "bin/debug/march_parity.py"
    spec = importlib.util.spec_from_file_location("march_parity", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_capture_excludes_warmup_and_replays_effective_scalars(harness, monkeypatch, tmp_path):
    calls = []
    vector = np.array([1.0, 2.0])
    climate = SimpleNamespace(
        precipitation_mm=vector, temperature_c=vector, seasonal_amplitude_c=vector,
        frictional_heat_w_m2=vector, dry_snow_mm=None, bed_frozen_snow_mm=None,
        ice_contrast=1.75,
    )
    graph = SimpleNamespace(indptr=np.array([0, 0, 0]), indices=np.array([], dtype=int),
                            data=np.array([]), shape=(2, 2))
    monkeypatch.setattr(harness, "_open_world", lambda args: object())
    monkeypatch.setattr(harness, "_controls", lambda world, args: {})
    monkeypatch.setattr(harness._glacier_rust, "build_march_graph", lambda *args: object())
    monkeypatch.setattr(harness._glacier_rust, "step_ice", lambda *args, **kwargs: None)

    def step_world(world, years):
        rust_graph = harness._glacier_rust.build_march_graph(graph, 1000, np.array([[0], [1]]))
        harness._glacier_rust.step_ice(
            rust_graph, vector, vector, vector, 0.0, vector, climate, vector,
            np.array([False, False]), years, None, None, gravity_m_s2=3.7,
        )

    monkeypatch.setattr(harness.world_mod, "step_world", step_world)
    capture = tmp_path / "capture"
    args = SimpleNamespace(out_dir=str(capture), first=0, count=1, warmup=1, step_years=10)
    harness.cmd_capture(args)
    assert [p.name for p in capture.glob("step_ice_*.npz")] == ["step_ice_0000.npz"]
    manifest = json.loads((capture / "manifest.json").read_text())
    assert manifest["warmup_steps"] == 1
    assert manifest["step_years"] == 10
    monkeypatch.setattr(harness, "_march_graph", lambda path: (object(), None))

    def replay(*args, **kwargs):
        calls.append((args[6].ice_contrast, kwargs["gravity_m_s2"], args[6].frictional_heat_w_m2.copy()))
        return None, None, None

    monkeypatch.setattr(harness._glacier_rust, "step_ice", replay)
    monkeypatch.setattr(harness, "_ice_digest", lambda *args: {})
    result = harness._bench_step_ice(capture, 1)
    assert calls[0][:2] == (1.75, 3.7)
    np.testing.assert_array_equal(calls[0][2], vector)
    assert result[0]["call"] == "step_ice_0000"
    assert result[0]["median_cpu_ms"] >= 0


def test_bench_rejects_empty_capture(harness, tmp_path):
    with pytest.raises(SystemExit, match="benchmark requires"):
        harness.cmd_bench(SimpleNamespace(capture_dir=str(tmp_path), repeat=1))


def test_timing_only_records_world_march_and_hydrology_stages(harness, monkeypatch, tmp_path, capsys):
    from app.hydroclimate import hydrology

    monkeypatch.setattr(harness, "_open_world", lambda args: object())
    monkeypatch.setattr(harness, "_controls", lambda world, args: {})
    monkeypatch.setattr(harness, "_build_identity", lambda arm: {
        "source_revision": "test-rev", "rust_source_tree_sha256": "tree-sha",
        "extension_sha256": "extension-sha", "selected_arm": "C",
    })
    monkeypatch.setenv("MANTLE_BLOOM_ICE_PROFILE", "1")
    monkeypatch.setenv("MANTLE_BLOOM_ICE_AUDIT", "0")
    monkeypatch.setattr(harness._glacier_rust, "step_ice", lambda *args, **kwargs: (1, 2, 3))
    monkeypatch.setattr(hydrology, "_march_glacier", lambda *args, **kwargs: (1, 2, 3))
    monkeypatch.setattr(hydrology, "compute_hydrology", lambda *args, **kwargs: object())

    def step_world(world, step_years):
        harness._glacier_rust.step_ice()
        hydrology._march_glacier()
        hydrology.compute_hydrology()

    monkeypatch.setattr(harness.world_mod, "step_world", step_world)
    out = tmp_path / "timing.json"
    harness.cmd_digest(SimpleNamespace(
        arm=None, load="unused", step_years=1, steps=1, out=str(out), timing_only=True,
        seed=1,
    ))
    result = json.loads(out.read_text())
    assert len(result["march_timings"]) == 1
    assert len(result["world_step_timings"]) == 1
    assert len(result["hydrology_timings"]) == 1
    assert result["calls"] == [] and result["steps"] == []
    assert result["runtime"]["profile_call_count"] == 1
    assert result["profile_run"]["run_kind"] == "digest"
    assert result["profile_run"]["capture_identity"] == result["capture_identity"]
    assert result["runtime"]["sparse_density_threshold"] is None
    assert "MANTLE_BLOOM_ISSUE1303_PROFILE_RUN" in capsys.readouterr().err

    monkeypatch.setattr(harness, "_build_identity", lambda arm: {
        "source_revision": "test-rev", "rust_source_tree_sha256": "tree-sha",
        "extension_sha256": "extension-sha", "selected_arm": "CLS",
    })
    monkeypatch.setenv("MANTLE_BLOOM_ICE_SPARSE_THRESHOLD", "0.25")
    harness.cmd_digest(SimpleNamespace(
        arm="CLS", load="unused", step_years=1, steps=1, out=str(out), timing_only=True,
        seed=1,
    ))
    assert json.loads(out.read_text())["runtime"]["sparse_density_threshold"] == 0.25

    monkeypatch.setattr(harness, "_build_identity", lambda arm: {
        "source_revision": "test-rev", "rust_source_tree_sha256": "tree-sha",
        "extension_sha256": "extension-sha", "selected_arm": "CLSR",
    })
    for raw, expected in [("0", 0.0), ("0.75", 0.75)]:
        monkeypatch.setenv("MANTLE_BLOOM_ICE_SPARSE_THRESHOLD", raw)
        harness.cmd_digest(SimpleNamespace(
            arm="CLSR", load="unused", step_years=1, steps=1, out=str(out), timing_only=True,
            seed=1,
        ))
        assert json.loads(out.read_text())["runtime"]["sparse_density_threshold"] == expected


@pytest.mark.parametrize("raw", [" 0.25", "0.25 ", "2_5e-1"])
def test_sparse_threshold_rejects_python_only_float_forms(harness, monkeypatch, raw):
    monkeypatch.setenv("MANTLE_BLOOM_ICE_SPARSE_THRESHOLD", raw)
    assert harness._sparse_density_threshold() == 0.75


def test_nested_water_ledger_digest(harness):
    from app.hydroclimate.ice_sheet import FrozenPrecipitation, GlacierWaterLedger

    frozen = FrozenPrecipitation(1., 2., 3., 4.)
    ledger = GlacierWaterLedger(1., frozen, 2., 3., 4., 5., 6., False)
    fields = SimpleNamespace(glacier_water_ledger=ledger)
    digest = harness._ledger_digest(fields)
    assert digest["glacier_water_ledger"]["frozen"]["land_m3"] == harness._float_hex(1.)
    json.dumps(digest)
    assert harness._float_hex(-0.) != harness._float_hex(0.)


@pytest.mark.usefixtures("march_glaciers")
def test_march_digests_capture_integrated_ledgers_and_abrasion(harness):
    from app.hydroclimate import hydrology, ice_sheet
    try:
        from backend.unit_tests.test_hydrology_world import _flow_line_march_world
    except ModuleNotFoundError as exc:
        if exc.name != "backend":
            raise
        from unit_tests.test_hydrology_world import _flow_line_march_world

    ice_sheet.MARCH_LOG.clear()
    fields = hydrology.compute_hydrology(
        _flow_line_march_world(), np.full(12, 800.), np.full(12, -3.), years=750.,
    )
    assert ice_sheet.MARCH_LOG[-1]["marched_years"] == 750.
    ledgers = harness._ledger_digest(fields)
    assert ledgers["land_water_ledger"] is not None
    assert ledgers["glacier_water_ledger"]["frozen"] is not None
    ice = fields.ice
    digest = harness._ice_digest(fields.glacier_depth, ice.ice_release_depth_m + ice.bare_snowmelt_depth_m, ice)
    assert "abrasion_depth_m" in digest and "raw_abrasion_depth_m" in digest
    json.dumps({"ledgers": ledgers, "ice": digest})


def test_ice_digest_detects_body_order_ledger_and_abrasion(harness):
    from app.hydroclimate.ice_sheet import BodyBalance, FrozenPrecipitation, IceLedger, IceStep

    v = np.array([1., 2.])
    bodies = [BodyBalance(np.array([i]), 1., 2., 3., 4., 5., 6., 7., domain_nodes=np.array([i]))
              for i in (0, 1)]
    ice = IceStep(v, v, np.array([False, True]), v, v, v, IceLedger(), bodies,
                  FrozenPrecipitation(1., 2., 3., 4.), v.copy(), v.copy(), v, v, v)
    original = harness._ice_digest(v, v, ice)
    ice.bodies.reverse()
    assert harness._ice_digest(v, v, ice)["bodies"] != original["bodies"]
    ice.ledger.opening_m3 = 1.
    assert harness._ice_digest(v, v, ice)["ledger"] != original["ledger"]
    ice.abrasion_depth_m[0] = 3.
    assert harness._ice_digest(v, v, ice)["abrasion_depth_m"] != original["abrasion_depth_m"]


def test_bench_rejects_incomplete_manifest(harness, tmp_path):
    (tmp_path / "graph.npz").touch()
    (tmp_path / "step_ice_0000.npz").touch()
    (tmp_path / "manifest.json").write_text(json.dumps({"windows": [[0, 2]]}))
    with pytest.raises(SystemExit, match="do not match the manifest"):
        harness.cmd_bench(SimpleNamespace(capture_dir=str(tmp_path), repeat=1))


def test_capture_windows_reject_overlap(harness):
    args = SimpleNamespace(window=["0:3", "2:2"], first=0, count=1)
    with pytest.raises(SystemExit, match="nonoverlapping"):
        harness._capture_windows(args)
    args.window = ["5:2", "0:3"]
    assert harness._capture_windows(args) == [(0, 3), (5, 2)]


def test_bench_rejects_changed_capture_bytes(harness, tmp_path):
    (tmp_path / "graph.npz").write_bytes(b"graph")
    (tmp_path / "step_ice_0000.npz").write_bytes(b"changed")
    manifest = {"windows": [[0, 1]], "step_ice_calls": 1, "mask_calls": 0,
                "sha256": {"graph.npz": "wrong", "step_ice_0000.npz": "wrong"}}
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(SystemExit, match="checksums do not match"):
        harness.cmd_bench(SimpleNamespace(capture_dir=str(tmp_path), repeat=1))


def test_kernel_comparison_checks_order_counts_and_digests(harness):
    a = {"step_ice": [{"call": "step_ice_0000", "digest": {"depth": "a"}, "median_ms": 1}],
         "ocean_mask": {"calls": 1, "digest": "b"}, "capture_identity": "same",
         "build": {"selected_arm": "baseline", "extension_sha256": "base"}}
    b = {"step_ice": [{"call": "step_ice_0000", "digest": {"depth": "a"}, "median_ms": 99}],
         "ocean_mask": {"calls": 1, "digest": "b"}, "capture_identity": "same",
         "build": {"selected_arm": "R", "extension_sha256": "candidate"}}
    harness._compare_benchmarks(a, b)
    b["step_ice"][0]["digest"] = {"depth": "changed"}
    with pytest.raises(SystemExit, match="digests differ"):
        harness._compare_benchmarks(a, b)


def test_kernel_comparison_rejects_different_capture_inputs_with_same_outputs(harness):
    result = {"step_ice": [{"call": "step_ice_0000", "digest": {"depth": "same"}}],
              "ocean_mask": {"calls": 1, "digest": "same"}, "controls": {},
              "capture_identity": "graph-and-input-checksums-a",
              "build": {"selected_arm": "baseline", "extension_sha256": "base"}}
    other = {**result, "capture_identity": "graph-and-input-checksums-b",
             "build": {"selected_arm": "R", "extension_sha256": "candidate"}}
    with pytest.raises(SystemExit, match="kernel call identities"):
        harness._compare_benchmarks(result, other)


def test_kernel_comparison_rejects_same_candidate_extension_as_both_arms(harness):
    result = {"step_ice": [{"call": "step_ice_0000", "digest": {"depth": "same"}}],
              "ocean_mask": {"calls": 1, "digest": "same"}, "controls": {},
              "capture_identity": "same-inputs",
              "build": {"selected_arm": "R", "extension_sha256": "candidate"}}
    with pytest.raises(SystemExit, match="same implementation"):
        harness._compare_benchmarks(result, result)


def test_kernel_comparison_accepts_distinct_arms_in_same_extension(harness):
    common = {
        "step_ice": [{"call": "step_ice_0000", "digest": {"depth": "same"}}],
        "ocean_mask": {"calls": 1, "digest": "same"},
        "controls": {"opening": "registered"},
        "capture_identity": "same-inputs",
    }
    c = {**common, "build": {"selected_arm": "C", "supported_arms": ["C", "CL"],
                              "extension_sha256": "same-binary"}}
    cl = {**common, "build": {"selected_arm": "CL", "supported_arms": ["C", "CL"],
                               "extension_sha256": "same-binary"}}
    harness._compare_benchmarks(c, cl)


def test_kernel_comparison_rejects_shared_hash_without_both_capabilities(harness):
    common = {
        "step_ice": [{"call": "step_ice_0000", "digest": {"depth": "same"}}],
        "ocean_mask": {"calls": 1, "digest": "same"},
        "controls": {"opening": "registered"},
        "capture_identity": "same-inputs",
    }
    c = {**common, "build": {"selected_arm": "C", "supported_arms": ["C"],
                              "extension_sha256": "same-binary"}}
    cl = {**common, "build": {"selected_arm": "CL", "supported_arms": ["C"],
                               "extension_sha256": "same-binary"}}
    with pytest.raises(SystemExit, match="does not advertise both arms"):
        harness._compare_benchmarks(c, cl)


def test_build_expectation_rejects_wrong_loaded_extension(harness):
    build = {"selected_arm": "R", "extension_sha256": "candidate"}
    with pytest.raises(SystemExit, match="does not match expected"):
        harness._verify_expected_build(
            build, SimpleNamespace(expect_arm="baseline", expect_extension_sha256="baseline-sha"),
        )


def test_world_comparison_rejects_damaged_counts(harness, tmp_path):
    result = {"calls": [{"kind": "step_ice", "depth": "a"}], "counts": {"step_ice": 1},
              "steps": [{"elevation": "b"}], "controls": {}, "march_logs": []}
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    a.write_text(json.dumps(result))
    result["counts"]["step_ice"] = 2
    b.write_text(json.dumps(result))
    with pytest.raises(SystemExit, match="counts are inconsistent"):
        harness.cmd_compare(SimpleNamespace(a=str(a), b=str(b)))


def test_world_comparison_rejects_same_implementation(harness, tmp_path):
    result = {"calls": [{"kind": "step_ice", "depth": "a"}], "counts": {"step_ice": 1},
              "steps": [{"elevation": "b"}], "controls": {}, "march_logs": [],
              "build": {"selected_arm": "R", "extension_sha256": "candidate"}}
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    a.write_text(json.dumps(result))
    b.write_text(json.dumps(result))
    with pytest.raises(SystemExit, match="same implementation"):
        harness.cmd_compare(SimpleNamespace(a=str(a), b=str(b)))


def test_world_comparison_requires_both_build_identities(harness, tmp_path):
    base = {"calls": [{"kind": "step_ice", "depth": "a"}], "counts": {"step_ice": 1},
            "steps": [{"elevation": "b"}], "controls": {}, "march_logs": [],
            "build": {"selected_arm": "baseline", "extension_sha256": "baseline"}}
    candidate = {**base, "build": None}
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    a.write_text(json.dumps(base))
    b.write_text(json.dumps(candidate))
    with pytest.raises(SystemExit, match="require build identities"):
        harness.cmd_compare(SimpleNamespace(a=str(a), b=str(b)))


def test_arm_handshake_rejects_absent_and_unrecognized_arms(harness, monkeypatch):
    monkeypatch.setenv("MANTLE_BLOOM_ICE_ARM", "R")
    with pytest.raises(SystemExit, match="does not support|unsupported glacier implementation"):
        harness._build_identity("unsupported")


def test_rust_arm_selector_rejects_unsupported_configuration(monkeypatch):
    from app.hydroclimate import _glacier_rust

    monkeypatch.setenv("MANTLE_BLOOM_ICE_ARM", "CL")
    arms, selected, _ = _glacier_rust._rust.glacier_experiment_capabilities()
    assert "CL" in arms
    assert selected == "CL"

    monkeypatch.setenv("MANTLE_BLOOM_ICE_ARM", "CLS")
    arms, selected, _ = _glacier_rust._rust.glacier_experiment_capabilities()
    assert "CLS" in arms
    assert selected == "CLS"

    monkeypatch.setenv("MANTLE_BLOOM_ICE_ARM", "unregistered")
    with pytest.raises(ValueError, match="unsupported glacier implementation: unregistered"):
        _glacier_rust._rust.glacier_experiment_capabilities()


def test_replay_matches_direct_rust_with_nondefault_inputs(harness, monkeypatch, tmp_path):
    from scipy.sparse import csr_matrix
    from app.hydroclimate import ice_sheet

    graph = csr_matrix(np.array([[0., 1000., 0.], [1000., 0., 1000.], [0., 1000., 0.]]))
    neighbor = np.array([[1], [0], [1]], dtype=np.int32)
    np.savez(tmp_path / "graph.npz", indptr=graph.indptr, indices=graph.indices, data=graph.data,
             shape=np.array(graph.shape), step_m=np.array(1000.), neighbor_idx=neighbor)
    z = dict(area_m2=np.full(3, 1e6), elevation=np.array([100., 200., 300.]),
             prior_deflection_m=np.zeros(3), sea_level_m=np.array(0.), prev_depth=np.full(3, 50.),
             precipitation_mm=np.full(3, 600.), temperature_c=np.full(3, -5.),
             seasonal_amplitude_c=np.full(3, 10.), frictional_heat_w_m2=np.full(3, 0.03),
             dry_snow_mm=np.full(3, 250.), bed_frozen_snow_mm=np.full(3, 20.),
             mobile_cover_m=np.full(3, 3.), is_ocean=np.zeros(3, dtype=bool), years=np.array(250.),
             ice_contrast=np.array(1.7), gravity_m_s2=np.array(3.7))
    np.savez(tmp_path / "step_ice_0000.npz", **z)
    climate = ice_sheet.SurfaceClimate(
        z["precipitation_mm"], z["temperature_c"], z["seasonal_amplitude_c"], z["temperature_c"] < 0,
        frictional_heat_w_m2=z["frictional_heat_w_m2"], dry_snow_mm=z["dry_snow_mm"],
        bed_frozen_snow_mm=z["bed_frozen_snow_mm"], ice_contrast=1.7,
    )
    rust_graph = harness._glacier_rust.build_march_graph(graph, 1000., neighbor)
    result = harness._glacier_rust.step_ice(
        rust_graph, z["area_m2"], z["elevation"], z["prior_deflection_m"], 0., z["prev_depth"], climate,
        z["mobile_cover_m"], z["is_ocean"], 250., None, None, gravity_m_s2=3.7,
        body_cls=ice_sheet.BodyBalance, ledger_cls=ice_sheet.IceLedger,
        frozen_cls=ice_sheet.FrozenPrecipitation, ice_step_cls=ice_sheet.IceStep,
    )
    digest = harness._ice_digest(*result)
    assert harness._bench_step_ice(tmp_path, 1)[0]["digest"] == digest
    monkeypatch.setenv("MANTLE_BLOOM_ICE_PROFILE", "1")
    assert harness._bench_step_ice(tmp_path, 1)[0]["digest"] == digest
