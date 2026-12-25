"""Unit tests for bin/debug/planet_earth_parity.py (#1286)."""

from __future__ import annotations

import copy
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest


def _load_harness():
    path = Path(__file__).resolve().parents[2] / "bin" / "debug" / "planet_earth_parity.py"
    spec = importlib.util.spec_from_file_location("planet_earth_parity", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _synthetic_report(harness):
    base_stage_gen = {k: {"sha256": f"h-{k}", "shape": [2], "dtype": "float64"} for k in harness.REQUIRED_STAGE_FIELDS["generation"]}
    base_stage_gen["sea_level_m"] = float(0.0).hex()
    base_stage_gen["water"] = float(1.0).hex()
    base_stage_gen["meltwater_lifecycle"] = "not_yet_stepped"

    base_stage_step = {k: {"sha256": f"s-{k}", "shape": [2], "dtype": "float64"} for k in harness.REQUIRED_STAGE_FIELDS["step_1myr"]}
    base_stage_step["sea_level_m"] = float(0.0).hex()
    base_stage_step["water"] = float(1.0).hex()
    base_stage_step["meltwater_m3"] = float(0.0).hex()

    return {
        "config": dict(harness.SMOKE_CONFIG),
        "stages": {
            "generation": dict(base_stage_gen),
            "step_1myr": dict(base_stage_step),
            "reload_step_2myr": dict(base_stage_step),
            "display_step_2myr": dict(base_stage_step),
        },
    }


def test_compare_reports_passes_for_identical_reports():
    h = _load_harness()
    base = _synthetic_report(h)
    cand = copy.deepcopy(base)
    res = h.compare_reports(base, cand)
    assert res["pass"] is True
    assert res["mismatch_count"] == 0


@pytest.mark.parametrize(
    "field",
    ["soil_depth", "soil_organic_content", "glacier_depth", "lake_ice_m", "meltwater_m3", "lake_external_meltwater_m3_per_yr"],
)
def test_compare_reports_detects_single_field_change(field):
    h = _load_harness()
    base = _synthetic_report(h)
    cand = copy.deepcopy(base)
    cand["stages"]["step_1myr"][field] = "changed" if field == "meltwater_m3" else {"sha256": "diff", "shape": [2], "dtype": "float64"}
    res = h.compare_reports(base, cand)
    assert res["pass"] is False
    assert any(m["stage"] == "step_1myr" and m["field"] == field for m in res["mismatches"])


def test_compare_reports_rejects_config_mismatch_and_missing_field():
    h = _load_harness()
    base = _synthetic_report(h)
    cand = copy.deepcopy(base)
    cand["config"]["seed"] = 99
    assert h.compare_reports(base, cand)["reason"] == "config_mismatch"

    missing = copy.deepcopy(base)
    del missing["stages"]["step_1myr"]["meltwater_m3"]
    with pytest.raises(ValueError, match="meltwater_m3"):
        h.compare_reports(base, missing)


def test_hash_array_records_shape_dtype_and_detects_single_element_change():
    h = _load_harness()
    a = np.array([1.0, 2.0, 3.0], dtype=np.float64)
    b = np.array([1.0, 2.0 + 1e-12, 3.0], dtype=np.float64)
    ha, hb = h.hash_array(a), h.hash_array(b)
    assert ha["shape"] == [3]
    assert ha["dtype"] == "float64"
    assert ha["sha256"] != hb["sha256"]


def test_assert_import_origin_rejects_wrong_backend(tmp_path):
    h = _load_harness()
    expected = tmp_path / "baseline" / "backend"
    other = tmp_path / "issue" / "backend" / "app" / "world.py"
    other.parent.mkdir(parents=True)
    other.write_text("", encoding="utf-8")
    expected.mkdir(parents=True)
    with pytest.raises(RuntimeError, match="import origin mismatch"):
        h.assert_import_origin(expected, {"app.world": SimpleNamespace(__file__=str(other))})
