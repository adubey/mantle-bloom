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
    base_stage_gen["atmospheric_residual"] = base_stage_gen["interface_residual"] = float(0.0).hex()

    base_stage_step = {k: {"sha256": f"s-{k}", "shape": [2], "dtype": "float64"} for k in harness.REQUIRED_STAGE_FIELDS["step_1myr"]}
    for scalar in ("atmospheric_residual", "interface_residual", "sea_level_m", "water", "meltwater_m3", "glacier_meltwater_m3", "bare_snowmelt_m3", "lake_storage_m3", "ice_ledger_residual_m3"):
        base_stage_step[scalar] = float(0.0).hex()

    return {
        "config": dict(harness.SMOKE_CONFIG),
        "stages": {
            "generation": dict(base_stage_gen),
            "step_1myr": dict(base_stage_step),
            "step_2myr": dict(base_stage_step),
            "reload_step_2myr": dict(base_stage_step),
            "display_step_2myr": dict(base_stage_step),
        },
    }


def test_compare_reports_passes_for_identical_reports_and_ignores_save_metadata():
    h = _load_harness()
    base = _synthetic_report(h)
    cand = copy.deepcopy(base)
    cand["backend_identity"] = {"commit": "candidate-sha", "dirty_diff_sha256": "abc"}
    res = h.compare_reports(base, cand)
    assert res["pass"] is True
    assert res["mismatch_count"] == 0


@pytest.mark.parametrize(
    "field",
    [
        "soil_depth",
        "seasonal_humidity",
        "atmospheric_residual",
        "interface_residual",
        "soil_organic_content",
        "glacier_depth",
        "lake_ice_m",
        "meltwater_m3",
        "lake_external_meltwater_m3_per_yr",
        "glacier_meltwater_m3",
        "bare_snowmelt_m3",
        "lake_storage_m3",
        "ice_ledger_residual_m3",
    ],
)
def test_compare_reports_detects_single_field_change(field):
    h = _load_harness()
    base = _synthetic_report(h)
    cand = copy.deepcopy(base)
    is_scalar = field in ("atmospheric_residual", "interface_residual", "meltwater_m3", "glacier_meltwater_m3", "bare_snowmelt_m3", "lake_storage_m3", "ice_ledger_residual_m3")
    cand["stages"]["step_1myr"][field] = "changed" if is_scalar else {"sha256": "diff", "shape": [2], "dtype": "float64"}
    res = h.compare_reports(base, cand)
    assert res["pass"] is False
    assert any(m["stage"] == "step_1myr" and m["field"] == field for m in res["mismatches"])


def test_compare_reports_rejects_config_mismatch_missing_and_null_fields():
    h = _load_harness()
    base = _synthetic_report(h)
    cand = copy.deepcopy(base)
    cand["config"]["seed"] = 99
    assert h.compare_reports(base, cand)["reason"] == "config_mismatch"

    missing = copy.deepcopy(base)
    del missing["stages"]["step_1myr"]["meltwater_m3"]
    with pytest.raises(ValueError, match="meltwater_m3"):
        h.compare_reports(base, missing)

    both_null = copy.deepcopy(base)
    both_null["stages"]["step_1myr"]["lake_external_meltwater_m3_per_yr"] = None
    with pytest.raises(ValueError, match="lake_external_meltwater_m3_per_yr"):
        h.compare_reports(both_null, copy.deepcopy(both_null))


def test_snapshot_stage_rejects_completed_step_without_ledger():
    h = _load_harness()
    cache = SimpleNamespace(**{k: np.zeros(2) for k in h.CLIMATE_FIELDS})
    world = SimpleNamespace(
        climate_cache=cache,
        plates=[],
        sea_level_m=0.0,
        ocean_water_volume_m3=1.0,
    )
    plates_mod = SimpleNamespace(
        collect_all_elevation=lambda _p: np.zeros(2),
        collect_all_soil_depth=lambda _p: np.zeros(2),
        collect_all_soil_organic_content=lambda _p: np.zeros(2),
        collect_all_soil_mineral_content=lambda _p: np.zeros(2),
        collect_all_glacier_depth=lambda _p: np.zeros(2),
        collect_all_lake_ice=lambda _p: np.zeros(2),
    )
    climate_mod = SimpleNamespace(compute_climate_cached=lambda _w: cache)
    with pytest.raises(RuntimeError, match="missing hydro_capture"):
        h._snapshot_stage(world, plates_mod, climate_mod, step_completed=True, hydro_capture=None)


def test_hash_array_records_shape_dtype_and_rejects_none():
    h = _load_harness()
    a = np.array([1.0, 2.0, 3.0], dtype=np.float64)
    b = np.array([1.0, 2.0 + 1e-12, 3.0], dtype=np.float64)
    ha, hb = h.hash_array(a), h.hash_array(b)
    assert ha["shape"] == [3]
    assert ha["dtype"] == "float64"
    assert ha["sha256"] != hb["sha256"]
    with pytest.raises(ValueError, match="required array field is None"):
        h.hash_array(None)


def test_assert_import_origin_rejects_wrong_backend_and_omits_abs_paths(tmp_path):
    h = _load_harness()
    expected = tmp_path / "baseline" / "backend"
    good = expected / "app" / "world.py"
    good.parent.mkdir(parents=True)
    good.write_text("", encoding="utf-8")
    out = h.assert_import_origin(expected, {"app.world": SimpleNamespace(__file__=str(good))})
    assert out == ["app.world:app/world.py"]

    other = tmp_path / "issue" / "backend" / "app" / "world.py"
    other.parent.mkdir(parents=True)
    other.write_text("", encoding="utf-8")
    with pytest.raises(RuntimeError, match="import origin mismatch"):
        h.assert_import_origin(expected, {"app.world": SimpleNamespace(__file__=str(other))})


def test_snapshot_moisture_state_is_bit_sensitive_and_required():
    h = _load_harness()
    states = (np.ones((2, 2)), np.ones((2, 2)))
    history = SimpleNamespace(seasonal_humidity=states, atmospheric_residual=0.0, interface_residual=0.0)
    before = h._snapshot_moisture_state(SimpleNamespace(moisture_history=history))
    states[1][0, 0] = np.nextafter(1.0, 2.0)
    after = h._snapshot_moisture_state(SimpleNamespace(moisture_history=history))
    assert before["seasonal_humidity"] != after["seasonal_humidity"]
    absent = h._snapshot_moisture_state(SimpleNamespace(moisture_history=None))
    assert set(absent) == set(h.MOISTURE_STATE_FIELDS) and not any(absent.values())


@pytest.mark.parametrize(
    "info, supported, want",
    [
        # A pre-#1286 3000 K fixture (no recorded convention) migrates once.
        ({"star_temperature_k": 3000.0}, {1, 2, 3}, 1),
        # A #1286 3000 K fixture is already current at Earth pressure and gravity.
        ({"star_temperature_k": 3000.0, "source_forcing_convention": 3}, {1, 2, 3, 4}, 0),
        ({"non_earth_atmosphere": True, "source_forcing_convention": 3}, {1, 2, 3}, 0),
        ({"non_earth_atmosphere": True, "source_forcing_convention": 3}, {1, 2, 3, 4}, 1),
        ({"non_earth_atmosphere": True, "source_forcing_convention": 4}, {1, 2, 3, 4}, 0),
    ],
)
def test_expected_rebuilds_follows_the_source_convention(info, supported, want):
    assert _load_harness().expected_rebuilds(info, supported) == want


def _stub_backend(first, second):
    """A convention-4 backend whose two loads return `first` then `second` caches."""
    loads = []
    climate_mod = SimpleNamespace(rebuild_climate_cache=lambda _w, _c, **_k: None)

    def load(_data):
        loads.append(None)
        if len(loads) == 1:
            climate_mod.rebuild_climate_cache(None, None, prefer_current_rain=True)
        return SimpleNamespace(climate_cache=first if len(loads) == 1 else second)

    persistence = SimpleNamespace(
        load_world_bytes=load, save_world_bytes=lambda _w: b"",
        _SUPPORTED_FORCING_CONVENTIONS={1, 2, 3, 4},
    )
    return persistence, climate_mod


def _cache(pressure=2.0, gravity=9.81, convention=4):
    return SimpleNamespace(forcing=SimpleNamespace(
        forcing_convention=convention, effective_pressure_bar=pressure, surface_gravity_m_s2=gravity,
    ))


@pytest.mark.parametrize("first, second, message", [
    (_cache(), _cache(), None),
    (_cache(pressure=1.01325), _cache(), "first load: expected effective_pressure_bar"),
    (_cache(), _cache(gravity=3.0), "resaved load: expected surface_gravity_m_s2"),
    (_cache(), None, "resaved load: lost climate forcing snapshot"),
    (_cache(), _cache(convention=3), "resaved load: expected forcing_convention 4"),
])
def test_rebuild_check_verifies_the_migrated_state_on_both_loads(first, second, message):
    info = {
        "non_earth_atmosphere": True, "source_forcing_convention": 3,
        "effective_pressure_bar": 2.0, "surface_gravity_m_s2": 9.81,
    }
    persistence, climate_mod = _stub_backend(first, second)
    _, error = _load_harness()._rebuild_errors(info, b"", persistence, climate_mod)
    assert error is None if message is None else message in error
