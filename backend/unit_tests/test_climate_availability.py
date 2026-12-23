"""What a world with no current climate answers, below the HTTP routes (GitHub #1295)."""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import _render_rust, climate_status, hosted, public_routes
from app.hosted_worker import HostedWorker
from app.hydroclimate import climate, hydrology
from unit_tests.hosted_test_helpers import PATH, REVISION, checkpoint_fixture


def _world(*, simulate=True, steps=5, hydro_step=5, hydro=object(), climate_step=5):
    return SimpleNamespace(
        simulate_climate_biomes=simulate, steps_taken=steps, hydrology_cache=hydro, hydrology_cache_step=hydro_step,
        climate_cache=object(), climate_cache_step=climate_step,
    )


def test_availability_follows_the_toggle():
    assert climate.climate_availability(_world(simulate=False)) == "off"
    assert climate.climate_availability(_world(simulate=True)) == "available"
    # Enabled, but its cache was solved for an earlier geometry, or it has stepped with none.
    assert climate.climate_availability(_world(steps=6, climate_step=5)) == "pending"
    assert climate.climate_availability(_world(climate_step=None)) == "available"
    no_cache = _world()
    no_cache.climate_cache = None
    assert climate.climate_availability(no_cache) == "pending"
    no_cache.steps_taken = 0
    assert climate.climate_availability(no_cache) == "available"
    # A stand-in world with no flag is taken as simulating climate.
    assert climate.climate_availability(SimpleNamespace()) == "available"


def test_require_climate_names_why_it_refuses(monkeypatch):
    world = _world(simulate=False)
    monkeypatch.setattr(climate, "compute_climate_cached", lambda w: pytest.fail("solved a climate that is off"))
    assert climate.optional_climate(world) is None
    with pytest.raises(climate.ClimateUnavailable) as refused:
        climate.require_climate(world)
    assert refused.value.availability == "off"
    assert refused.value.message == climate_status.MESSAGES["off"]


def test_a_preflight_checks_availability_without_solving_a_climate(monkeypatch):
    """A never-stepped world with no cache is `available` because a reader may solve one; a
    preflight that goes on to read it must not solve one itself and throw it away."""
    monkeypatch.setattr(climate, "compute_climate", lambda *a, **k: pytest.fail("a preflight solved a climate"))
    unstepped = _world(steps=0)
    unstepped.climate_cache = None
    climate.require_climate_available(unstepped)
    for world, availability in ((_world(simulate=False), "off"), (_world(steps=6, climate_step=5), "pending")):
        with pytest.raises(climate.ClimateUnavailable) as refused:
            climate.require_climate_available(world)
        assert refused.value.availability == availability


def test_optional_climate_returns_the_cached_fields_when_available(monkeypatch):
    fields = object()
    monkeypatch.setattr(climate, "compute_climate_cached", lambda w: fields)
    assert climate.optional_climate(_world()) is fields
    assert climate.require_climate(_world()) is fields


@pytest.mark.parametrize(
    ("steps", "hydro_step", "stale"),
    [(5, 5, False), (6, 5, True), (5, None, False), (0, 0, False)],
)
def test_a_routing_is_shown_only_for_the_geometry_it_was_solved_for(steps, hydro_step, stale):
    world = _world(steps=steps, hydro_step=hydro_step)
    assert hydrology.display_is_stale(world) is stale
    assert (hydrology.display_cache(world) is None) is stale


def test_the_solver_may_start_from_the_previous_step_but_not_older():
    assert hydrology.solver_cache(_world(steps=6, hydro_step=5)) is not None
    assert hydrology.solver_cache(_world(steps=6, hydro_step=6)) is not None
    assert hydrology.solver_cache(_world(steps=7, hydro_step=5)) is None
    assert hydrology.solver_cache(_world(steps=7, hydro_step=None)) is not None
    assert hydrology.solver_cache(_world(hydro=None)) is None


def test_a_snapshot_is_only_taken_of_a_world_with_a_current_climate_and_routing():
    assert _render_rust.snapshot_eligible(_world())
    assert not _render_rust.snapshot_eligible(_world(simulate=False))
    assert not _render_rust.snapshot_eligible(_world(steps=6, hydro_step=5, climate_step=6))
    assert not _render_rust.snapshot_eligible(_world(steps=6, hydro_step=6, climate_step=5))
    assert _render_rust.snapshot_eligible(_world(hydro=None))


def test_shared_view_falls_back_to_elevation_without_a_climate():
    assert climate_status.effective_view("combined", "off") == "elevation"
    assert climate_status.effective_view("biome", "pending") == "elevation"
    assert climate_status.effective_view("biome", None) == "elevation"
    assert climate_status.effective_view("biome", "available") == "biome"
    assert climate_status.effective_view("elevation", "off") == "elevation"
    assert climate_status.unavailable_detail("pending")["availability"] == "pending"
    # An unknown value never reaches the wire: the contract stays closed.
    assert climate_status.unavailable_detail("nonsense")["availability"] == "off"
    assert climate_status.unavailable_detail("nonsense")["message"] == climate_status.MESSAGES["off"]


def _services(availability):
    return SimpleNamespace(climate_availability=lambda session: availability)


@pytest.mark.parametrize("availability", ["off", "pending"])
def test_public_overlay_refuses_a_climate_layer_without_a_climate(availability):
    routes = public_routes.PublicRoutes.__new__(public_routes.PublicRoutes)
    routes.services = _services(availability)
    with pytest.raises(HTTPException) as refused:
        routes.require_climate_for_layer(object(), "windLayer")
    assert refused.value.status_code == 409
    assert refused.value.detail["code"] == "climate_unavailable"
    routes.require_climate_for_layer(object(), "plateBoundariesLayer")


@pytest.mark.parametrize("availability", ["available", None])
def test_public_overlay_waits_for_the_world_when_it_is_available_or_unknown(availability):
    routes = public_routes.PublicRoutes.__new__(public_routes.PublicRoutes)
    routes.services = _services(availability)
    routes.require_climate_for_layer(object(), "windLayer")


def _publish(tmp_path, monkeypatch, availability):
    _root, record, store = checkpoint_fixture(tmp_path, monkeypatch)
    summary = {"revision": REVISION, "seed": 7, "elapsed_years": 100_000.0}
    if availability is not None:
        summary["climate_availability"] = availability
    store.save_hosted_summary(summary)
    return record, store


def test_a_saved_summary_from_before_availability_was_recorded_is_not_trusted(tmp_path, monkeypatch):
    _record, store = _publish(tmp_path, monkeypatch, None)
    assert store.load_hosted_summary() is None
    store.save_hosted_summary({"revision": REVISION, "seed": 7, "elapsed_years": 100_000.0, "climate_availability": "off"})
    assert store.load_hosted_summary()["climate_availability"] == "off"


def test_a_sleeping_world_without_climate_refuses_climate_overlays_without_waking(tmp_path, monkeypatch):
    _publish(tmp_path, monkeypatch, "off")
    forwarded = []

    async def forward(self, request, activity=True):
        forwarded.append(request.url.path)
        from fastapi import Response

        return Response(b"{}", media_type="application/json")

    monkeypatch.setattr(HostedWorker, "forward", forward)
    with TestClient(hosted.create_app()) as client:
        refused = client.get(f"{PATH}/overlay", params={"layer": "windLayer"})
        assert refused.status_code == 409
        assert refused.json()["detail"]["code"] == "climate_unavailable"
        assert forwarded == []
        assert client.get(f"{PATH}/overlay", params={"layer": "plateBoundariesLayer"}).status_code == 200
        assert forwarded == [f"{PATH}/overlay"]


def test_hosted_presentation_falls_back_to_elevation_without_climate():
    record = {"viewer_view": "combined"}
    assert hosted._presentation(record, {"climate_availability": "off"})[0] == "elevation"
    assert hosted._presentation(record, {"climate_availability": "available"})[0] == "combined"
    assert hosted._presentation(record, None)[0] == "combined"
