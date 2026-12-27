"""Unit tests for live radius/gravity transitions (#1291)."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from app import lithosphere, planet, planet_transition


def _make_plate(hc: np.ndarray, hm: np.ndarray, *, radius_km: float = 6371.0, gravity: float = 9.81):
    fault = SimpleNamespace(birth_distance_from_boundary_km=120.0)
    data = {"crustal_thickness": hc, "mantle_lithosphere_thickness": hm}
    return SimpleNamespace(
        planet_radius_km=radius_km,
        surface_gravity_m_s2=gravity,
        _node_areas_m2=np.ones(len(hc)),
        faults=[fault],
        collect=lambda key: data[key],
    )


def _make_world(hc: np.ndarray, hm: np.ndarray, **overrides):
    defaults = dict(
        planet_radius_km=planet.EARTH_RADIUS_KM,
        surface_gravity_m_s2=planet.EARTH_GRAVITY_M_S2,
        ocean_water_volume_m3=1.3324e18,
        reference_water_volume_m3=1.3324e18,
        glacier_water_account_m3=2.4e16,
        craton_formation_credit_m2=1.0e12,
        continental_ledger={"initial_m3": 1.0e19, "eroded_m3": 2.0e17},
        craton_ledger={"initial_m3": 5.0e18},
        buoyant_ledger={"arc": {"added_m3": 3.0e17}},
        climate_cache="cached_climate",
        hydrology_cache="cached_hydro",
        plates=[_make_plate(hc, hm)],
    )
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def test_noop_transition_preserves_caches():
    w = _make_world(np.array([35000.0]), np.array([100000.0]))
    res = planet_transition.apply_geometry_transition(
        w, planet_radius_km=planet.EARTH_RADIUS_KM, surface_gravity_m_s2=planet.EARTH_GRAVITY_M_S2,
    )
    assert res["radius_ratio"] == 1.0
    assert res["area_ratio"] == 1.0
    assert w.climate_cache == "cached_climate"
    assert w.hydrology_cache == "cached_hydro"


def test_radius_double_scales_areas_volumes_ledgers_and_faults():
    w = _make_world(np.array([35000.0]), np.array([100000.0]))
    orig_ocean = w.ocean_water_volume_m3
    orig_cont = w.continental_ledger["initial_m3"]
    orig_arc = w.buoyant_ledger["arc"]["added_m3"]
    res = planet_transition.apply_geometry_transition(w, planet_radius_km=2.0 * planet.EARTH_RADIUS_KM)
    assert res["radius_ratio"] == pytest.approx(2.0)
    assert res["area_ratio"] == pytest.approx(4.0)
    assert w.ocean_water_volume_m3 == pytest.approx(4.0 * orig_ocean)
    assert w.reference_water_volume_m3 == pytest.approx(4.0 * orig_ocean)
    assert w.glacier_water_account_m3 == pytest.approx(4.0 * 2.4e16)
    assert w.craton_formation_credit_m2 == pytest.approx(4.0e12)
    assert w.continental_ledger["initial_m3"] == pytest.approx(4.0 * orig_cont)
    assert w.buoyant_ledger["arc"]["added_m3"] == pytest.approx(4.0 * orig_arc)
    assert w.plates[0].planet_radius_km == pytest.approx(2.0 * planet.EARTH_RADIUS_KM)
    assert w.plates[0]._node_areas_m2 is None
    assert w.plates[0].faults[0].birth_distance_from_boundary_km == pytest.approx(240.0)
    assert w.climate_cache is None
    assert w.hydrology_cache is None


def test_gravity_increase_rejected_when_columns_exceed_new_cap():
    high_g = 2.0 * planet.EARTH_GRAVITY_M_S2
    hc_cap_2g = lithosphere.max_crustal_thickness_m(high_g)
    w = _make_world(np.array([hc_cap_2g + 1000.0]), np.array([100000.0]))
    with pytest.raises(ValueError, match="crust column"):
        planet_transition.apply_geometry_transition(w, surface_gravity_m_s2=high_g)
    # No partial mutation.
    assert w.surface_gravity_m_s2 == planet.EARTH_GRAVITY_M_S2
    assert w.climate_cache == "cached_climate"
    assert w.hydrology_cache == "cached_hydro"


def test_out_of_range_radius_or_gravity_rejected():
    w = _make_world(np.array([35000.0]), np.array([100000.0]))
    with pytest.raises(ValueError, match="planet_radius_km"):
        planet_transition.apply_geometry_transition(w, planet_radius_km=100.0)
    with pytest.raises(ValueError, match="surface_gravity_m_s2"):
        planet_transition.apply_geometry_transition(w, surface_gravity_m_s2=100.0)
