import numpy as np
import pytest

from app.world import generate_world, generate_world_progress, step_world
from app.plate_partition import MICROPLATE_TARGETS_KM2

from .conftest import climate_enabled

# Coarse settings throughout -- this is a smoke test (nothing crashes, state stays finite and
# in a sane range across several real steps), not a physics-precision test; see
# unit_tests/test_lithosphere.py/test_torque.py/test_healpix_grid.py for those.
_COARSE_KWARGS = dict(node_density=0.5, climate_density=0.5, fluid_density=0.5, num_plates=6)


@pytest.fixture(scope="module")
def stepped_world():
    with climate_enabled():
        world = generate_world(seed=11, **_COARSE_KWARGS)
        for _ in range(3):
            step_world(world, 3_000_000.0)
    return world


def test_generate_world_progress_labels_each_phase():
    # The run overlay's phase text (#629): one label per phase boundary, with the
    # first phase naming the layout branch that actually ran.
    for cratons_first, first in ((False, "Creating continents"), (True, "Creating cratons")):
        messages = [
            m for m in generate_world_progress(seed=11, cratons_first=cratons_first, **_COARSE_KWARGS)
            if m[0] == "progress"
        ]
        assert [(fraction, phase) for _, fraction, phase in messages] == [
            (pytest.approx(1 / 3), first),
            (pytest.approx(2 / 3), "Starting mantle convection"),
            (pytest.approx(1.0), "Seeding climate and oceans"),
        ]


def test_generate_world_produces_plates_with_finite_elevation():
    world = generate_world(seed=11, **_COARSE_KWARGS)
    assert len(world.plates) == 6 + len(MICROPLATE_TARGETS_KM2)
    all_elevation = np.concatenate([p.collect("elevation") for p in world.plates])
    assert len(all_elevation) > 0
    assert np.all(np.isfinite(all_elevation))
    assert world.atmosphere_cfd_state is None


def test_step_world_advances_time_and_stays_finite(stepped_world):
    world = stepped_world
    assert world.elapsed_years == pytest.approx(9_000_000.0)
    all_elevation = np.concatenate([p.collect("elevation") for p in world.plates])
    assert np.all(np.isfinite(all_elevation))
    assert all_elevation.min() >= -11000.0
    assert all_elevation.max() <= 9000.0


@pytest.mark.usefixtures("climate_on")
def test_step_world_keeps_seasonal_wind_finite(stepped_world):
    assert stepped_world.atmosphere_cfd_state is None
    assert np.all(np.isfinite(stepped_world.climate_cache.wind_u))
    assert np.all(np.isfinite(stepped_world.climate_cache.wind_v))


@pytest.mark.usefixtures("climate_on")
def test_step_world_populates_hydrology_and_climate_caches(stepped_world):
    world = stepped_world
    assert world.climate_cache is not None
    assert world.hydrology_cache is not None


@pytest.mark.usefixtures("climate_on")
def test_finish_generation_records_one_seasonal_climate_baseline(monkeypatch):
    from app.hydroclimate import climate

    calls = 0
    real_compute_climate = climate.compute_climate

    def counting(*args, **kwargs):
        nonlocal calls
        calls += 1
        return real_compute_climate(*args, **kwargs)

    monkeypatch.setattr(climate, "compute_climate", counting)
    world = generate_world(seed=11, cratons_first=False, **_COARSE_KWARGS)
    assert calls == 1
    assert world.atmosphere_cfd_state is None
    assert world.climate_cache is None
    assert len(world.stats_history) == 1
    assert world.stats_history[0]["elapsed_years"] == 0.0


def test_isostasy_derived_elevation_matches_hc_hm_state_at_generation():
    """Immediately after generation (no deform/erosion has run yet), every plate's
    `elevation` is exactly `isostatic_elevation(Hc, Hm)` -- the derived-field contract
    lithosphere_plate.py/lithosphere.py establish at construction time."""
    from app import lithosphere

    world = generate_world(seed=11, **_COARSE_KWARGS)
    for plate in world.plates:
        rho_c = lithosphere.node_crust_density(plate.collect("crust_type_code"), plate.crust_type)
        expected = lithosphere.isostatic_elevation(plate.collect("crustal_thickness_m"), plate.collect("mantle_lithosphere_thickness_m"), rho_c)
        assert np.allclose(plate.collect("elevation"), expected, atol=1e-6)


def test_erosion_books_against_hc_and_survives_deform(stepped_world):
    """Erosion now hands its per-step rock change to Hc and moves `elevation` by the Airy
    response (erosion.apply_erosion), instead of mutating `elevation` alone. So after several
    real steps: (1) Hc has moved off its generation value on plenty of nodes -- erosion's
    contribution wasn't silently reset by deform(); and (2) `elevation` still
    tracks `isostatic_elevation(Hc, Hm)`, i.e. the derived-field contract that used to break
    the moment erosion ran now holds across a stepped world too."""
    from app import lithosphere

    world = stepped_world
    fresh = generate_world(seed=11, **_COARSE_KWARGS)
    fresh_hc_total = sum(float(p.collect("crustal_thickness_m") @ p.node_areas_m2()) for p in fresh.plates if p.node_count())

    residuals = []
    for plate in world.plates:
        if plate.node_count() == 0:
            continue
        rho_c = lithosphere.node_crust_density(plate.collect("crust_type_code"), plate.crust_type)
        pure_isostasy = lithosphere.isostatic_elevation(
            plate.collect("crustal_thickness_m"), plate.collect("mantle_lithosphere_thickness_m"), rho_c
        )
        residuals.append(np.abs(plate.collect("elevation") - pure_isostasy))
    # The invariant erosion used to violate: elevation is the isostatic readout of the column
    # (bar the odd MIN_CRUSTAL_THICKNESS / elevation-bound clamp).
    assert np.median(np.concatenate(residuals)) < 5.0

    # Erosion genuinely thinned crust somewhere (not a no-op that deform then papered over).
    stepped_hc_total = sum(float(p.collect("crustal_thickness_m") @ p.node_areas_m2()) for p in world.plates if p.node_count())
    assert stepped_hc_total != pytest.approx(fresh_hc_total, rel=1e-6)


def test_step_world_records_last_step_years(stepped_world):
    assert stepped_world.last_step_years == pytest.approx(3_000_000.0)
