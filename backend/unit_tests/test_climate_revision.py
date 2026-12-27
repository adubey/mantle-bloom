"""Which plate geometry a world's climate describes, through steps, controls and saves (GitHub #1295)."""

import copy
import io
import json
import threading
import zipfile

import pytest

from app import persistence
from app.hydroclimate import climate
from app.world import generate_world, step_world

from .conftest import climate_default_on


@pytest.fixture(scope="module")
def stepped():
    """One small world that simulates climate and has stepped twice. Tests copy it."""
    from .conftest import climate_enabled

    with climate_enabled():
        world = generate_world(seed=11, num_plates=6, node_density=0.5, climate_density=0.5)
        for _ in range(2):
            step_world(world, 1_000_000.0)
    return world


@pytest.fixture
def world(stepped):
    return copy.deepcopy(stepped)


def _forbid_solves(monkeypatch):
    def fail(*_args, **_kwargs):
        pytest.fail("a climate was solved")

    monkeypatch.setattr(climate, "compute_climate", fail)


def test_a_step_publishes_the_climate_it_solved(world):
    assert world.simulate_climate_biomes and world.steps_taken == 2
    assert world.climate_cache_step == world.steps_taken
    assert climate.climate_availability(world) == "available"
    step_world(world, 1_000_000.0)
    assert world.climate_cache_step == world.steps_taken == 3


def test_a_world_that_stepped_without_climate_is_pending_once_it_is_enabled_again(world, monkeypatch):
    world.simulate_climate_biomes = False
    assert climate.climate_availability(world) == "off"
    climate.discard_climate(world)
    step_world(world, 1_000_000.0)
    assert world.climate_cache is None
    world.simulate_climate_biomes = True
    assert climate.climate_availability(world) == "pending"
    _forbid_solves(monkeypatch)
    assert climate.optional_climate(world) is None
    with pytest.raises(climate.ClimateUnavailable) as refused:
        climate.require_climate(world)
    assert refused.value.availability == "pending"


def test_one_enabled_step_makes_a_pending_world_available(world):
    climate.discard_climate(world)
    assert climate.climate_availability(world) == "pending"
    step_world(world, 1_000_000.0)
    assert climate.climate_availability(world) == "available"
    assert world.climate_cache_step == world.steps_taken


def test_a_cache_one_step_behind_is_pending_not_current(world):
    # What an interrupted step leaves: the step began (`steps_taken` moved) and no climate was solved.
    world.steps_taken += 1
    assert world.climate_cache is not None and world.climate_cache_step == world.steps_taken - 1
    assert climate.climate_availability(world) == "pending"


def test_a_step_with_climate_off_drops_even_a_cache_with_no_recorded_step(world):
    world.climate_cache_step = None  # a hand-built world's cache
    world.simulate_climate_biomes = False
    step_world(world, 1_000_000.0)
    assert world.climate_cache is None
    world.simulate_climate_biomes = True
    assert climate.climate_availability(world) == "pending"


def test_a_solve_starts_cold_from_a_cache_older_than_the_previous_step(world):
    from app.hydroclimate import coupled_climate

    assert coupled_climate._solver_cache(world) is world.climate_cache
    world.steps_taken += 1  # the step in progress: the cache is the previous step's
    assert coupled_climate._solver_cache(world) is world.climate_cache
    world.steps_taken += 1  # one more step that skipped the solve
    assert coupled_climate._solver_cache(world) is None


def test_the_state_is_fixed_at_generation_for_a_world_without_climate():
    assert not climate_default_on()
    world = generate_world(seed=11, num_plates=6, node_density=0.5, climate_density=0.5)
    assert not world.simulate_climate_biomes
    assert world.climate_cache is None and world.climate_cache_step is None
    assert climate.climate_availability(world) == "off"


@pytest.mark.parametrize("save", ["save_world_bytes", "save_exact_bytes", "save_compact_bytes"])
def test_a_current_climate_survives_every_save_profile(world, save):
    loaded = persistence.load_world_bytes(getattr(persistence, save)(world))
    assert loaded.climate_cache is not None
    assert loaded.climate_cache_step == loaded.steps_taken
    assert climate.climate_availability(loaded) == "available"


def test_a_world_without_climate_saves_none_and_loads_pending_once_enabled(world, monkeypatch):
    world.simulate_climate_biomes = False
    step_world(world, 1_000_000.0)
    before = (world.climate_cache, world.climate_cache_step)
    data = persistence.save_world_bytes(world)
    assert (world.climate_cache, world.climate_cache_step) == before, "the save changed the source world"
    _forbid_solves(monkeypatch)
    loaded = persistence.load_world_bytes(data)
    assert loaded.climate_cache is None and loaded.climate_cache_step is None
    loaded.simulate_climate_biomes = True
    assert climate.climate_availability(loaded) == "pending"


def test_a_save_whose_revision_does_not_match_its_step_drops_the_cache(world):
    world.climate_cache_step = world.steps_taken - 1
    loaded = persistence.load_world_bytes(persistence.save_world_bytes(world))
    assert loaded.climate_cache is None
    assert climate.climate_availability(loaded) == "pending"


def _with_manifest_value(data: bytes, key: str, value) -> bytes:
    """`data` with one `world` entry of its manifest replaced."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as source, zipfile.ZipFile(out, "w") as target:
        for item in source.infolist():
            body = source.read(item.filename)
            if item.filename == "manifest.json":
                manifest = json.loads(body)
                manifest["world"][key] = value
                body = json.dumps(manifest).encode()
            target.writestr(item, body)
    return out.getvalue()


@pytest.mark.parametrize("bad", ["two", -1, True, 1.5])
def test_a_malformed_revision_is_a_corrupt_save(world, bad):
    data = _with_manifest_value(persistence.save_world_bytes(world), "climate_cache_step", bad)
    with pytest.raises(persistence.CorruptSaveError):
        persistence.load_world_bytes(data)


def _legacy(world):
    """The world as an earlier build saved it: it had no climate revision."""
    del world.__dict__["climate_cache_step"]
    return world


def test_a_legacy_save_routed_at_its_step_keeps_its_climate(world):
    loaded = persistence.load_world_bytes(persistence.save_world_bytes(_legacy(world)))
    assert loaded.climate_cache is not None
    assert loaded.climate_cache_step == loaded.steps_taken


def test_a_legacy_save_whose_routing_is_behind_its_step_is_discarded(world):
    world.hydrology_cache_step = world.steps_taken - 1
    loaded = persistence.load_world_bytes(persistence.save_world_bytes(_legacy(world)))
    assert loaded.climate_cache is None
    assert climate.climate_availability(loaded) == "pending"


def test_a_legacy_save_with_nothing_to_verify_it_by_is_discarded(world):
    world.hydrology_cache_step = None
    world.climate_cache.moisture_history = None
    loaded = persistence.load_world_bytes(persistence.save_world_bytes(_legacy(world)))
    assert loaded.climate_cache is None
    assert loaded.climate_cache_step is None


def test_a_legacy_save_whose_moisture_history_is_from_another_time_is_discarded(world):
    world.climate_cache.moisture_history = type(world.climate_cache.moisture_history)(
        **{**vars(world.climate_cache.moisture_history), "elapsed_years": world.elapsed_years - 1.0}
    )
    loaded = persistence.load_world_bytes(persistence.save_world_bytes(_legacy(world)))
    assert loaded.climate_cache is None


def _apply_controls(world, **fields):
    """What `POST /controls` (and a queued edit, once applied) does to `world`."""
    from types import SimpleNamespace

    from app import main

    session = SimpleNamespace(set_controls_snapshot=lambda state: None, set_last_controls_error=lambda error: None)
    main._apply_controls_locked(session, world, main.ControlsRequest(**fields), {})


def _count_solves(monkeypatch):
    solves = []
    real = climate.compute_climate

    def counting(*args, **kwargs):
        solves.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(climate, "compute_climate", counting)
    return solves


def test_turning_climate_off_drops_it_and_turning_it_on_solves_nothing(world, monkeypatch):
    solves = _count_solves(monkeypatch)
    _apply_controls(world, simulate_climate_biomes=False)
    assert world.climate_cache is None and world.climate_cache_step is None
    assert climate.climate_availability(world) == "off"
    _apply_controls(world, simulate_climate_biomes=True)
    assert climate.climate_availability(world) == "pending"
    assert solves == []


def test_a_forcing_edit_re_solves_only_a_world_whose_climate_is_current(world, monkeypatch):
    solves = _count_solves(monkeypatch)
    _apply_controls(world, solar_multiplier=1.02)
    assert len(solves) == 1
    assert world.climate_cache_step == world.steps_taken
    climate.discard_climate(world)  # pending
    _apply_controls(world, solar_multiplier=1.05)
    assert len(solves) == 1 and climate.climate_availability(world) == "pending"


def test_lunar_edits_solve_climate_only_when_tilt_or_tidal_mixing_moves(world, monkeypatch):
    solves = _count_solves(monkeypatch)
    _apply_controls(world, moon_wobble_coupling=1)  # zero configured wobble
    _apply_controls(world, moon_distance_km=768800)  # weaker tides: no extra mixing either side
    _apply_controls(world, moon_count=0)
    _apply_controls(world, moon_size_earth_moons=2)  # still no moon
    assert solves == []
    _apply_controls(world, moon_count=1, moon_size_earth_moons=1, moon_distance_km=384400)
    assert solves == []
    _apply_controls(world, moon_distance_km=192200)  # T = 8: ocean mixing turns on (#1288)
    assert len(solves) == 1
    # One radius-2 moon at Earth's distance is the same T = 8 as one radius-1 moon at half of it.
    _apply_controls(world, moon_size_earth_moons=2, moon_distance_km=384400)
    assert len(solves) == 1
    _apply_controls(world, moon_size_earth_moons=1)  # and off again
    assert len(solves) == 2
    _apply_controls(world, obliquity_wobble_deg=6, moon_distance_km=192200)  # tilt and mixing: once
    assert len(solves) == 3


def test_an_edit_that_changes_no_forcing_solves_nothing(world, monkeypatch):
    solves = _count_solves(monkeypatch)
    _apply_controls(world, debug_diagnostics=True, simulate_plate_movement=False)
    assert solves == []
    assert climate.climate_availability(world) == "available"


def test_a_forcing_edit_with_climate_off_solves_nothing(world, monkeypatch):
    solves = _count_solves(monkeypatch)
    _apply_controls(world, simulate_climate_biomes=False, solar_multiplier=1.05)
    assert solves == [] and world.climate_cache is None


def test_a_water_edit_does_not_republish_a_climate_that_was_left_behind(world):
    from app.hydroclimate import eustasy

    world.simulate_climate_biomes = False
    step_world(world, 1_000_000.0)
    world.simulate_climate_biomes = True
    stale_step = world.climate_cache_step
    assert climate.climate_availability(world) == "pending"
    eustasy.set_water_inventory_multiplier(world, 1.01)
    assert climate.climate_availability(world) == "pending"
    assert world.climate_cache is None or world.climate_cache_step == stale_step


def test_the_cached_accessor_never_returns_or_solves_a_climate_that_is_not_current(world, monkeypatch):
    solves = _count_solves(monkeypatch)
    current = world.climate_cache
    assert climate.compute_climate_cached(world) is current
    world.simulate_climate_biomes = False
    with pytest.raises(climate.ClimateUnavailable) as off:
        climate.compute_climate_cached(world)
    assert off.value.availability == "off"
    world.simulate_climate_biomes = True
    world.steps_taken += 1  # the cache is now one step behind
    with pytest.raises(climate.ClimateUnavailable) as stale:
        climate.compute_climate_cached(world)
    assert stale.value.availability == "pending"
    climate.discard_climate(world)
    with pytest.raises(climate.ClimateUnavailable):
        climate.compute_climate_cached(world)
    assert solves == []


def test_a_read_of_a_never_stepped_world_with_no_climate_does_not_keep_what_it_solved(monkeypatch):
    from .conftest import climate_enabled

    with climate_enabled():
        world = generate_world(seed=11, num_plates=6, node_density=0.5, climate_density=0.5)
    climate.discard_climate(world)
    assert world.steps_taken == 0 and climate.climate_availability(world) == "available"
    solves = _count_solves(monkeypatch)
    first = climate.compute_climate_cached(world)
    second = climate.compute_climate_cached(world)
    assert len(solves) == 2 and first is not second
    assert world.climate_cache is None and world.climate_cache_step is None


@pytest.mark.parametrize("save", ["save_world_bytes", "save_compact_bytes"])
def test_every_v5_entry_point_finishes_a_load_the_same_way(world, save):
    import io

    from app import npz_save

    data = getattr(persistence, save)(world)
    via_persistence = persistence.load_world_bytes(data)
    via_bytes = npz_save.load_world_v5(data)
    via_file = npz_save.load_world_v5_file(io.BytesIO(data))
    for loaded in (via_persistence, via_bytes, via_file):
        assert climate.climate_availability(loaded) == "available"
        assert loaded.climate_cache is not None and loaded.climate_cache_step == loaded.steps_taken


@pytest.mark.parametrize("bad", [-1, "two", True])
def test_a_malformed_revision_is_corrupt_even_when_climate_is_off(world, bad):
    world.simulate_climate_biomes = False
    data = _with_manifest_value(persistence.save_world_bytes(world), "climate_cache_step", bad)
    with pytest.raises(persistence.CorruptSaveError):
        persistence.load_world_bytes(data)


def test_repeating_the_forcing_a_world_already_has_solves_nothing(world, monkeypatch):
    solves = _count_solves(monkeypatch)
    _apply_controls(world, solar_multiplier=world.solar_multiplier, debug_diagnostics=True)
    assert solves == []


def test_a_legacy_save_whose_history_time_matches_but_whose_routing_is_unknown_is_discarded(world):
    """A matching time alone proves nothing: steps of zero length leave it unchanged."""
    world.hydrology_cache_step = None
    assert world.climate_cache.moisture_history.elapsed_years == world.elapsed_years
    loaded = persistence.load_world_bytes(persistence.save_world_bytes(_legacy(world)))
    assert loaded.climate_cache is None and loaded.climate_cache_step is None


def test_a_revision_never_stands_without_a_cache(world):
    world.plates = []
    world.hydrology_cache = None
    loaded = persistence.load_world_bytes(persistence.save_compact_bytes(world))
    assert loaded.climate_cache is None and loaded.climate_cache_step is None


def test_a_recording_of_the_climate_stops_when_a_queued_edit_turns_it_off(world):
    from types import SimpleNamespace

    from app import main

    job = SimpleNamespace(stop_event=threading.Event())
    climate_view = main.AnimateRequest(view="biome", step_years=1_000_000, num_frames=2)
    terrain_view = main.AnimateRequest(view="elevation", step_years=1_000_000, num_frames=2)
    main._stop_if_climate_lost(world, climate_view, job)
    assert not job.stop_event.is_set()
    world.simulate_climate_biomes = False
    main._stop_if_climate_lost(world, terrain_view, job)
    assert not job.stop_event.is_set(), "a terrain recording does not need the climate"
    main._stop_if_climate_lost(world, climate_view, job)
    assert job.stop_event.is_set()


def test_a_stats_row_loses_its_climate_metrics_once_the_climate_is_gone(world):
    from app import stats

    row = stats.compute_stats(world)
    assert row["land_fraction"] is not None
    cleared = stats.without_grid_metrics(row)
    assert cleared["land_fraction"] is None and cleared["elapsed_years"] == row["elapsed_years"]
    assert row["land_fraction"] is not None, "the row itself is not changed"
    assert stats.without_grid_metrics(None) is None
