"""Live world control schemas, validation, transactional application, and derived diagnostics."""

from __future__ import annotations

import logging

import numpy as np
from fastapi import HTTPException
from pydantic import BaseModel, StrictFloat, StrictInt

from . import compute_threads, faults, healpix_grid, planet, planet_transition, rift_damage, torque
from .hydroclimate import climate, eustasy
from .world import TUNING_MULTIPLIER_FIELDS, World
from .world_registry import WorldSession

_logger = logging.getLogger(__name__)


class _PlanetSpectralAtmosphereMixin(BaseModel):
    """Shared optional #1286 atmosphere and per-surface spectral albedo fields."""

    atmosphere_pressure_bar: StrictFloat | StrictInt | None = None
    greenhouse_optical_depth: StrictFloat | StrictInt | None = None
    atmosphere_mode: str | None = None
    co2_ppm: StrictFloat | StrictInt | None = None
    background_pressure_bar: StrictFloat | StrictInt | None = None
    ground_albedo_short: StrictFloat | StrictInt | None = None
    ground_albedo_long: StrictFloat | StrictInt | None = None
    vegetation_albedo_short: StrictFloat | StrictInt | None = None
    vegetation_albedo_long: StrictFloat | StrictInt | None = None
    ocean_albedo_short: StrictFloat | StrictInt | None = None
    ocean_albedo_long: StrictFloat | StrictInt | None = None
    snow_albedo_short: StrictFloat | StrictInt | None = None
    snow_albedo_long: StrictFloat | StrictInt | None = None
    ice_albedo_short: StrictFloat | StrictInt | None = None
    ice_albedo_long: StrictFloat | StrictInt | None = None


class _PlanetControlFields(_PlanetSpectralAtmosphereMixin):
    """Shared RFC 0025 planetary control fields for generate and live controls requests."""

    planet_radius_km: float | None = None
    surface_gravity_m_s2: float | None = None
    water_inventory_multiplier: float | None = None
    star_temperature_k: float | None = None
    obliquity_wobble_deg: float | None = None
    obliquity_wobble_period_years: float | None = None
    moon_count: int | None = None
    moon_size_earth_moons: float | None = None
    moon_distance_km: float | None = None
    moon_wobble_coupling: float | None = None
    day_length_hours: float | None = None
    year_length_earth_years: float | None = None
    eccentricity: float | None = None
    perihelion_longitude_deg: float | None = None


class ControlsRequest(_PlanetControlFields):
    # All optional and independently settable -- the UI's "Controls" window (see
    # StatsModal.tsx's "Controls" button) sends only whichever control the user actually
    # touched. Omitted fields leave that World attribute untouched. See World.sea_level_m/
    # World.solar_multiplier/World.simulate_plate_movement/World.simulate_climate_biomes/
    # World.ice_age_period_years for the climate controls.
    sea_level_m: float | None = None
    solar_multiplier: float | None = None
    # Full period (years) of the glacial<->interglacial cycle; 0 disables it. See
    # World.ice_age_period_years / climate.ice_age_cooling_c.
    ice_age_period_years: float | None = None
    simulate_plate_movement: bool | None = None
    simulate_climate_biomes: bool | None = None
    simulate_glacier_march: bool | None = None
    lake_step_years: float | None = None
    lake_stop_mode: str | None = None
    # Groundwater bypass and lake sediment capture (#1285).
    groundwater_share: float | None = None
    groundwater_reach_km: float | None = None
    lake_sediment_capture: bool | None = None
    lake_max_substeps: int | None = None
    glacier_step_years: float | None = None
    glacier_stop_mode: str | None = None
    glacier_max_substeps: int | None = None
    wind_model: str | None = None  # Legacy field; both accepted values use seasonal climate.
    fault_deformation_mode: str | None = None
    split_method: str | None = None
    # RFC 0021's force forms (#971): B.1 ridge push, B.2 sunk-slab drag, B.3 the age force column. Experimental until G2.
    ridge_push_form: str | None = None
    slab_drag_form: str | None = None
    age_force_column: bool | None = None
    # Issue #133 phase-1 proving-out flag -- see World.node_cloud_resample_mode. "kdtree"
    # (default) or "healpix". Backend/API-only for now, no Controls-panel entry.
    node_cloud_resample_mode: str | None = None
    # Geomorphic-budget tuning knobs -- dimensionless multipliers, 1.0 == untuned (see
    # world.TUNING_MULTIPLIER_FIELDS and World's field group). Same "only the touched one is
    # sent" convention as the fields above; each is rejected below if negative.
    rain_erosion_multiplier: float | None = None
    river_erosion_multiplier: float | None = None
    wind_erosion_multiplier: float | None = None
    ocean_erosion_multiplier: float | None = None
    coastal_leveling_multiplier: float | None = None
    glacier_erosion_multiplier: float | None = None
    seismic_erosion_multiplier: float | None = None
    river_deposition_multiplier: float | None = None
    ocean_deposition_multiplier: float | None = None
    collision_uplift_multiplier: float | None = None
    collision_uplift_reach_multiplier: float | None = None
    contact_drag_multiplier: float | None = None
    craton_drag_multiplier: float | None = None
    mantle_flow_multiplier: float | None = None
    volcanism_multiplier: float | None = None
    fault_relief_multiplier: float | None = None
    plume_multiplier: float | None = None
    craton_formation_multiplier: float | None = None
    craton_decratonization_multiplier: float | None = None
    # Gate for the debug-only diagnostics (see World.debug_diagnostics) -- on by default for a
    # "Debugging Worlds" tab world, off/toggleable here for any other loaded save.
    debug_diagnostics: bool | None = None
    # RFC 0025 live planetary forcing controls inherited from _PlanetControlFields
    # (radius/gravity are creation-only and rejected if they would change the world).
    reset_atmosphere_to_earth: bool | None = None


WIND_MODEL_CHOICES = ("cfd", "diagnostic")
FAULT_DEFORMATION_MODE_CHOICES = faults.FAULT_DEFORMATION_MODES
SPLIT_METHOD_CHOICES = rift_damage.SPLIT_METHODS
NODE_CLOUD_RESAMPLE_MODE_CHOICES = healpix_grid.NODE_CLOUD_RESAMPLE_MODE_CHOICES
STOP_MODE_CHOICES = ("exhaust", "resolve", "max")
LAKE_STEP_YEARS_RANGE = (50.0, 1000.0)
GLACIER_STEP_YEARS_RANGE = (100.0, 1000.0)


PLANET_CONTROL_FIELDS = (
    "planet_radius_km", "surface_gravity_m_s2", "atmosphere_pressure_bar",
    "greenhouse_optical_depth", "co2_ppm", "background_pressure_bar",
    "ground_albedo_short", "ground_albedo_long", "vegetation_albedo_short", "vegetation_albedo_long",
    "ocean_albedo_short", "ocean_albedo_long", "snow_albedo_short", "snow_albedo_long",
    "ice_albedo_short", "ice_albedo_long",
    "water_inventory_multiplier", "solar_multiplier",
    "star_temperature_k", "obliquity_wobble_deg", "obliquity_wobble_period_years",
    "moon_count", "moon_size_earth_moons", "moon_distance_km", "moon_wobble_coupling",
    "day_length_hours", "year_length_earth_years", "eccentricity", "perihelion_longitude_deg",
)
_DERIVED_DIAGNOSTIC_KEYS = (
    "spectral_gain", "ice_contrast", "star_rgb", "tidal_index", "tidal_erosion_factor",
    "radiative_factor", "ocean_radiative_factor", "pressure_factor",
    "year_factor_land", "year_factor_ocean", "effective_axial_tilt_deg",
    "boiling_point_c", "year_length_days",
    "ocean_water_volume_m3", "liquid_ocean_water_volume_m3",
    "trapped_water_volume_m3", "water_inventory_residual_m3", "earth_ocean_equivalent",
    "effective_atmosphere_pressure_bar",
    "effective_greenhouse_optical_depth", "co2_partial_pressure_bar",
    "par_fraction", "surface_spectral_gains", "vegetation_light_factor",
    "vegetation_co2_factor", "vegetation_productivity_factor", "validity_warnings",
)


def _pending_controls_response(base: dict, pending: dict, error: str | None) -> dict:
    """Return proposed controls while suppressing stale derived diagnostics (#1286)."""
    response = {**base, **pending, "pending": True, "diagnostics_pending": True}
    for key in _DERIVED_DIAGNOSTIC_KEYS:
        if key in response:
            response[key] = None
    if error:
        response["controls_error"] = error
    return response


def _validate_planet_request_fields(req, fields=PLANET_CONTROL_FIELDS) -> None:
    if getattr(req, "atmosphere_mode", None) is not None and req.atmosphere_mode not in planet.ATMOSPHERE_MODES:
        raise HTTPException(
            status_code=400,
            detail=f"atmosphere_mode must be one of {planet.ATMOSPHERE_MODES}, got {req.atmosphere_mode!r}",
        )
    for name in fields:
        value = getattr(req, name, None)
        if value is None:
            continue
        try:
            planet.validate_field(name, value)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc



def _validate_controls_request(req: ControlsRequest) -> dict[str, float]:
    """Validate choice fields, time-step bounds, and tuning multipliers on a ControlsRequest."""
    choice_fields = (
        ("wind_model", req.wind_model, WIND_MODEL_CHOICES),
        ("fault_deformation_mode", req.fault_deformation_mode, FAULT_DEFORMATION_MODE_CHOICES),
        ("split_method", req.split_method, SPLIT_METHOD_CHOICES),
        ("ridge_push_form", req.ridge_push_form, torque.RIDGE_PUSH_FORMS),
        ("slab_drag_form", req.slab_drag_form, torque.SLAB_DRAG_FORMS),
        ("node_cloud_resample_mode", req.node_cloud_resample_mode, NODE_CLOUD_RESAMPLE_MODE_CHOICES),
        ("lake_stop_mode", req.lake_stop_mode, STOP_MODE_CHOICES),
        ("glacier_stop_mode", req.glacier_stop_mode, STOP_MODE_CHOICES),
    )
    for name, value, choices in choice_fields:
        if value is not None and value not in choices:
            raise HTTPException(status_code=400, detail=f"unknown {name} {value!r}; choices are {choices}")
    for name, value, (lo, hi) in (
        ("lake_step_years", req.lake_step_years, LAKE_STEP_YEARS_RANGE),
        ("glacier_step_years", req.glacier_step_years, GLACIER_STEP_YEARS_RANGE),
    ):
        if value is not None and (not np.isfinite(value) or value < lo or value > hi):
            raise HTTPException(status_code=400, detail=f"{name} must be in [{lo:g}, {hi:g}] (got {value})")
    if req.groundwater_share is not None and not (np.isfinite(req.groundwater_share) and 0.0 <= req.groundwater_share <= 1.0):
        raise HTTPException(status_code=400, detail=f"groundwater_share must be in [0, 1] (got {req.groundwater_share})")
    if req.groundwater_reach_km is not None and not (np.isfinite(req.groundwater_reach_km) and req.groundwater_reach_km >= 0.0):
        raise HTTPException(status_code=400, detail=f"groundwater_reach_km must be >= 0, 0 meaning unlimited (got {req.groundwater_reach_km})")
    for name, value in (
        ("lake_max_substeps", req.lake_max_substeps),
        ("glacier_max_substeps", req.glacier_max_substeps),
    ):
        if value is not None and value < 1:
            raise HTTPException(status_code=400, detail=f"{name} must be >= 1 (got {value})")
    _validate_planet_request_fields(req)
    tuning_updates = {name: getattr(req, name) for name in TUNING_MULTIPLIER_FIELDS if getattr(req, name) is not None}
    for name, value in tuning_updates.items():
        if not np.isfinite(value) or value < 0.0:
            raise HTTPException(status_code=400, detail=f"{name} must be finite and >= 0 (got {value})")
    return tuning_updates


def _apply_time_controls(world: World, req: ControlsRequest) -> None:
    """Apply optional lake/glacier substep and stop-mode updates (#999)."""
    if req.simulate_glacier_march is not None:
        world.simulate_glacier_march = req.simulate_glacier_march
    if req.lake_step_years is not None:
        world.lake_step_years = float(req.lake_step_years)
    if req.lake_stop_mode is not None:
        world.lake_stop_mode = req.lake_stop_mode
    if req.groundwater_share is not None:
        world.groundwater_share = float(req.groundwater_share)
    if req.groundwater_reach_km is not None:
        # 0 clears the cap: an omitted field and a JSON null both mean "leave unchanged"
        # (the animation queue drops nulls), so unlimited needs its own value.
        world.groundwater_reach_km = float(req.groundwater_reach_km) or None
    if req.lake_sediment_capture is not None:
        world.lake_sediment_capture = bool(req.lake_sediment_capture)
    if req.lake_max_substeps is not None:
        world.lake_max_substeps = int(req.lake_max_substeps)
    if req.glacier_step_years is not None:
        world.glacier_step_years = float(req.glacier_step_years)
    if req.glacier_stop_mode is not None:
        world.glacier_stop_mode = req.glacier_stop_mode
    if req.glacier_max_substeps is not None:
        world.glacier_max_substeps = int(req.glacier_max_substeps)


def _validate_controls_apply(
    world: World, req: ControlsRequest, *, allow_reset_followup: bool = False,
) -> None:
    """Reject every world-dependent control failure before mutating anything."""
    if req.planet_radius_km is not None or req.surface_gravity_m_s2 is not None:
        try:
            planet_transition.validate_geometry_transition(
                world,
                planet_radius_km=req.planet_radius_km,
                surface_gravity_m_s2=req.surface_gravity_m_s2,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    trapped = eustasy.trapped_water_volume_m3(world) if world.plates else 0.0
    reference = eustasy.reference_budget_m3(world)
    if req.sea_level_m is not None:
        # The sea-level view is authoritative when both water fields are sent together:
        # validate it against the unmodified world and its original connectivity seed.
        new_budget = eustasy.water_volume_for_sea_level(
            world, float(req.sea_level_m), include_partial_fill=False,
        ) + trapped
        if reference > 0.0:
            ratio = new_budget / reference
            if ratio > 5.0:
                raise HTTPException(
                    status_code=400,
                    detail=f"requested sea level needs {ratio:.3g}× the reference water budget; "
                    "the supported water multiplier range is 0–5",
                )
    elif req.water_inventory_multiplier is not None:
        if getattr(world, "ocean_water_volume_m3", None) is None and getattr(world, "reference_water_volume_m3", None) is None:
            reference = max(
                reference,
                eustasy.water_volume_for_sea_level(world, world.sea_level_m, include_partial_fill=False) + trapped,
            )
        requested_budget = float(req.water_inventory_multiplier) * max(reference, 0.0)
        if requested_budget < trapped:
            raise HTTPException(
                status_code=400,
                detail=f"requested water budget {requested_budget:.6g} m^3 is below the current trapped water {trapped:.6g} m^3",
            )
        try:
            eustasy.validate_water_budget_representable(world, requested_budget, trapped_m3=trapped)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    if getattr(req, "reset_atmosphere_to_earth", False):
        # An internal drained batch may combine a queued reset with a subsequent valid edit
        # (`WorldSession.try_queue_pending_controls`). Validate against Earth defaults (#1286).
        atmo_in = {k: getattr(req, k) for k in planet.ALL_ATMOSPHERE_FIELDS if getattr(req, k, None) is not None}
        if atmo_in:
            if not allow_reset_followup:
                raise HTTPException(
                    status_code=400,
                    detail="reset_atmosphere_to_earth cannot be combined with explicit atmosphere fields",
                )
            try:
                planet.normalize_atmosphere_update(planet.EARTH_ATMOSPHERE_RESET, atmo_in)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
    else:
        atmo_in = {k: getattr(req, k) for k in planet.ALL_ATMOSPHERE_FIELDS if getattr(req, k, None) is not None}
        if atmo_in:
            current_atmo = {k: getattr(world, k) for k in planet.ALL_ATMOSPHERE_FIELDS}
            try:
                planet.normalize_atmosphere_update(current_atmo, atmo_in)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
    if req.split_method == "rift_lines":
        try:
            rift_damage.RiftLineParams.with_overrides(world.rift_line_params)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


def _apply_planet_controls(world: World, req: ControlsRequest) -> None:
    """Apply RFC 0025 live planet forcing controls, including live radius/gravity (#1291)."""
    if req.planet_radius_km is not None or req.surface_gravity_m_s2 is not None:
        try:
            planet_transition.apply_geometry_transition(
                world,
                planet_radius_km=req.planet_radius_km,
                surface_gravity_m_s2=req.surface_gravity_m_s2,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    if req.water_inventory_multiplier is not None and req.sea_level_m is None:
        try:
            eustasy.set_water_inventory_multiplier(
                world, req.water_inventory_multiplier, rebuild_climate=False,
                invalidate_view_caches=world.clear_view_caches,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    if getattr(req, "reset_atmosphere_to_earth", False):
        for name, default in planet.EARTH_ATMOSPHERE_RESET.items():
            setattr(world, name, default)
    if req.atmosphere_mode is not None:
        world.atmosphere_mode = str(req.atmosphere_mode)
    for name in ("atmosphere_pressure_bar", "greenhouse_optical_depth", "co2_ppm", "background_pressure_bar"):
        value = getattr(req, name)
        if value is not None:
            setattr(world, name, float(value))
    for name in (
        "star_temperature_k",
        "obliquity_wobble_deg", "obliquity_wobble_period_years", "moon_size_earth_moons",
        "day_length_hours", "year_length_earth_years",
        "moon_distance_km", "moon_wobble_coupling",
        "eccentricity", "perihelion_longitude_deg",
        *(k for k, _ in planet.ALBEDO_DEFAULT_FIELDS),
    ):
        value = getattr(req, name)
        if value is not None:
            setattr(world, name, float(value))
    if req.moon_count is not None:
        world.moon_count = int(req.moon_count)


# The controls that change what a climate solve produces: an edit that moves one of these on a world
# that has a current climate re-solves it at once, so the maps follow the slider. No other edit
# solves one, and neither does a request that repeats the values the world already has.
# Active climate forcing controls under convention 3 (#1286 M3/M4).
_CLIMATE_FORCING_CONTROLS = (
    "sea_level_m", "solar_multiplier", "ice_age_period_years", "wind_model", "water_inventory_multiplier",
    "atmosphere_pressure_bar", "greenhouse_optical_depth", "atmosphere_mode", "co2_ppm",
    "background_pressure_bar",
    "ground_albedo_short", "ground_albedo_long",
    "vegetation_albedo_short", "vegetation_albedo_long",
    "ocean_albedo_short", "ocean_albedo_long",
    "snow_albedo_short", "snow_albedo_long",
    "ice_albedo_short", "ice_albedo_long",
    "star_temperature_k", "obliquity_wobble_deg",
    "obliquity_wobble_period_years", "day_length_hours", "year_length_earth_years", "eccentricity",
    "planet_radius_km", "surface_gravity_m_s2",
)


def _climate_forcing_key(world: World) -> tuple:
    # Active forcing equivalence: effective atmosphere (#1286) + effective lunar tilt
    # (#1289) and tidal ocean mixing (#1288),
    # and perihelion longitude has no physical effect on a circular orbit (e == 0, #1290).
    atmo = planet.effective_atmosphere(world)
    atmo_keys = set(planet.ALL_ATMOSPHERE_FIELDS)
    controls = tuple(
        getattr(world, name) for name in _CLIMATE_FORCING_CONTROLS if name not in atmo_keys
    )
    peri = world.perihelion_longitude_deg if world.eccentricity > 0.0 else 0.0
    return (
        *controls,
        atmo.pressure_bar,
        atmo.greenhouse_optical_depth,
        planet.effective_axial_tilt_deg(world),
        planet.tidal_diffusivity_m2_s(world),  # lunar ocean mixing (#1288); 0 at and below Earth
        peri,
    )


def _capture_controls_rollback(world: World, forcing_keys: tuple[str, ...]) -> dict:
    hydro = getattr(world, "hydrology_cache", None)
    instance_dict = vars(world)
    scalar_world = {
        name: val
        for name, val in instance_dict.items()
        if isinstance(val, (bool, int, float, str, type(None)))
    }
    return {
        "instance_keys": set(instance_dict.keys()),
        "scalars": {
            **scalar_world,
            **{name: getattr(world, name) for name in forcing_keys},
            **{k: getattr(world, k) for k, _ in planet.ALBEDO_DEFAULT_FIELDS},
            "ocean_water_volume_m3": world.ocean_water_volume_m3,
            "reference_water_volume_m3": world.reference_water_volume_m3,
            "sea_level_m": world.sea_level_m,
            "water_inventory_multiplier": world.water_inventory_multiplier,
            # Restore the routing used to ground the cached ice surface (#1374).
            "hydrology_cache": hydro,
            "node_hillshade_cache": world.node_hillshade_cache,
            "land_kdtree_cache": world.land_kdtree_cache,
            "climate_cache": world.climate_cache,
            "climate_cache_step": world.climate_cache_step,
            # The level setters clear a partially filled basin (#1321).
            "partial_ocean_fill": getattr(world, "partial_ocean_fill", None),
        },
        "is_ocean": None if hydro is None or getattr(hydro, "is_ocean", None) is None else hydro.is_ocean.copy(),
        "is_sea": None if hydro is None or getattr(hydro, "is_sea", None) is None else hydro.is_sea.copy(),
    }


def _restore_controls_rollback(world: World, saved: dict) -> None:
    # Remove any class-default attribute materialized during the failed batch so older saves
    # return to inheriting their class defaults cleanly (#1286 M4 round-4 review).
    for name in list(vars(world).keys()):
        if name not in saved["instance_keys"] and name not in saved["scalars"]:
            delattr(world, name)
    for name, old_val in saved["scalars"].items():
        if name in saved["instance_keys"]:
            setattr(world, name, old_val)
        elif name in vars(world):
            delattr(world, name)
    hydro = saved["scalars"]["hydrology_cache"]
    if hydro is not None:
        if saved["is_ocean"] is not None:
            hydro.is_ocean = saved["is_ocean"]
        if saved["is_sea"] is not None:
            hydro.is_sea = saved["is_sea"]


@compute_threads.bounded
def _mutate_controls(world: World, req: ControlsRequest, tuning_updates: dict[str, float]) -> None:
    """Write each requested control to `world`; the caller rolls back if any of them raises."""
    # Water is applied before sea level; if both are supplied, the level view wins last.
    _apply_planet_controls(world, req)
    if req.sea_level_m is not None:
        # Sea level is eustatic now (see eustasy.py) -- the slider sets the conserved
        # ocean water volume to whatever floats the current hypsometry at this level,
        # rather than pinning sea_level_m directly (which the next step would re-solve away).
        try:
            eustasy.set_sea_level_via_water_budget(world, req.sea_level_m)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        world.node_hillshade_cache = None  # The new water level can float grounded ice.
    if req.solar_multiplier is not None:
        world.solar_multiplier = req.solar_multiplier
    if req.ice_age_period_years is not None:
        world.ice_age_period_years = max(0.0, float(req.ice_age_period_years))
    if req.simulate_plate_movement is not None:
        world.simulate_plate_movement = req.simulate_plate_movement
    if req.simulate_climate_biomes is not None:
        world.simulate_climate_biomes = req.simulate_climate_biomes
        if not req.simulate_climate_biomes:
            # Turning climate off drops the climate it had: it stops being solved, so keeping it
            # would let it be shown, or enabled again, as if it were current. Turning it back on
            # solves nothing; the climate is pending until a step solves it.
            climate.discard_climate(world)
    _apply_time_controls(world, req)
    if req.wind_model is not None:
        world.wind_model = req.wind_model
    if req.fault_deformation_mode is not None:
        world.fault_deformation_mode = req.fault_deformation_mode
    if req.split_method is not None:
        world.split_method = req.split_method
    if req.ridge_push_form is not None:
        world.ridge_push_form = req.ridge_push_form
    if req.slab_drag_form is not None:
        world.slab_drag_form = req.slab_drag_form
    if req.age_force_column is not None:
        world.age_force_column = req.age_force_column
    if req.node_cloud_resample_mode is not None:
        world.node_cloud_resample_mode = req.node_cloud_resample_mode
    if req.debug_diagnostics is not None:
        world.debug_diagnostics = req.debug_diagnostics
    for name, value in tuning_updates.items():
        setattr(world, name, float(value))


def _apply_controls_locked(
    session: WorldSession,
    world: World,
    req: ControlsRequest,
    tuning_updates: dict[str, float],
    *,
    allow_reset_followup: bool = False,
) -> dict:
    """Apply validated control updates to `world` and `session`; caller holds session.lock."""
    _validate_controls_apply(world, req, allow_reset_followup=allow_reset_followup)
    # Whether the world's climate is current before this edit: only such a world is re-solved
    # after a forcing edit, and a direct and a queued edit follow the same rule (#1295).
    had_current_climate = climate.climate_availability(world) == "available"
    forcing_before = _climate_forcing_key(world) if had_current_climate else None
    rollback = _capture_controls_rollback(world, _CLIMATE_FORCING_CONTROLS)
    # A radius or gravity edit also rewrites plates, ledgers and caches (#1291), which the
    # scalar rollback above does not cover.
    geometry = (
        None if req.planet_radius_km is None and req.surface_gravity_m_s2 is None
        else planet_transition.capture_snapshot(world)
    )
    try:
        _mutate_controls(world, req, tuning_updates)
        if had_current_climate and world.simulate_climate_biomes and _climate_forcing_key(world) != forcing_before:
            climate.publish_climate(
                world, climate.compute_climate(world, *climate.grid_dimensions(world.climate_density)),
            )
    except Exception:
        # Roll back mutated forcing, albedo, water budget, masks, and cache so neither a
        # rejected setter nor a failed solve leaves a half-applied world (#1286, #1287).
        if geometry is not None:
            planet_transition.restore_snapshot(world, geometry)
        _restore_controls_rollback(world, rollback)
        raise
    state = _controls_state(world)
    session.set_controls_snapshot(state)
    session.set_last_controls_error(None)
    return state


def _apply_pending_controls_locked(
    session: WorldSession, world: World, *, close_queue: bool = False,
) -> bool:
    """Drain and apply any controls queued while an animation frame was running (#1033)."""
    pending = session.drain_pending_controls(close_queue=close_queue)
    if not pending:
        return False
    try:
        req = ControlsRequest(**pending)
        tuning_updates = _validate_controls_request(req)
        _apply_controls_locked(
            session, world, req, tuning_updates,
            allow_reset_followup=bool(pending.get("reset_atmosphere_to_earth")),
        )
        return True
    except Exception as exc:  # noqa: BLE001 -- queued control error must not crash an active animation
        detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
        session.set_last_controls_error(f"{type(exc).__name__}: {detail}")
        _logger.exception("failed to apply queued animation controls")
        return False


def planet_controls_state(world: World) -> dict:
    """Planet scalar controls plus derived diagnostics and validity warnings (RFC 0025 G1, #1286)."""
    water = eustasy.water_inventory_readout(world)
    star = planet.star_spectrum(world.star_temperature_k)
    atmo = planet.effective_atmosphere(world)
    gains = planet.surface_spectral_gains(world)
    prod = planet.vegetation_productivity_factor(world, atmosphere=atmo)
    tidal = planet.tidal_index(world)
    ocean_rf = planet.radiative_factor(
        world, spectral_gain=gains.ocean.raw_gain, greenhouse_optical_depth=atmo.greenhouse_optical_depth
    )
    amplitude, period = planet.effective_wobble(world)
    peri_flux, aph_flux = planet.perihelion_aphelion_flux_ratios(world)
    return {
        "planet_radius_km": world.planet_radius_km,
        "surface_gravity_m_s2": world.surface_gravity_m_s2,
        "atmosphere_pressure_bar": world.atmosphere_pressure_bar,
        "greenhouse_optical_depth": world.greenhouse_optical_depth,
        "atmosphere_mode": atmo.mode,
        "co2_ppm": atmo.co2_ppm,
        "background_pressure_bar": atmo.background_pressure_bar,
        **{k: float(getattr(world, k)) for k, _ in planet.ALBEDO_DEFAULT_FIELDS},
        "water_inventory_multiplier": world.water_inventory_multiplier,
        "reference_water_volume_m3": water["reference_water_volume_m3"],
        "solar_multiplier": world.solar_multiplier,
        "star_temperature_k": world.star_temperature_k,
        "obliquity_wobble_deg": world.obliquity_wobble_deg,
        "obliquity_wobble_period_years": world.obliquity_wobble_period_years,
        "moon_count": world.moon_count,
        "moon_size_earth_moons": world.moon_size_earth_moons,
        "moon_distance_km": world.moon_distance_km,
        "moon_wobble_coupling": world.moon_wobble_coupling,
        "day_length_hours": world.day_length_hours,
        "year_length_earth_years": world.year_length_earth_years,
        "eccentricity": world.eccentricity,
        "perihelion_longitude_deg": world.perihelion_longitude_deg,
        "axial_tilt_deg": world.axial_tilt_deg,
        "last_step_years": world.last_step_years,
        "planet_mass_earth": planet.mass_earth(world),
        "bulk_density_earth": planet.bulk_density_earth(world),
        "spectral_gain": star.spectral_gain,
        "ice_contrast": star.ice_contrast,
        "par_fraction": gains.par_fraction,
        "surface_spectral_gains": {
            s: {
                "short_albedo": gains.by_surface(s).short_albedo,
                "long_albedo": gains.by_surface(s).long_albedo,
                "absorbed": gains.by_surface(s).absorbed,
                "raw_gain": gains.by_surface(s).raw_gain,
                "melt_gain": gains.by_surface(s).melt_gain,
            }
            for s in planet.SURFACE_CLASSES
        },
        "vegetation_light_factor": prod.light_factor,
        "vegetation_co2_factor": prod.co2_factor,
        "vegetation_productivity_factor": prod.multiplier,
        "effective_atmosphere_pressure_bar": atmo.pressure_bar,
        "effective_greenhouse_optical_depth": atmo.greenhouse_optical_depth,
        "co2_partial_pressure_bar": atmo.co2_partial_pressure_bar,
        "star_rgb": list(star.rgb),
        "tidal_index": tidal,
        "tidal_range_m": planet.tidal_range_m(world),
        "effective_obliquity_wobble_deg": amplitude,
        "effective_obliquity_wobble_period_years": period,
        "tidal_erosion_factor": planet.tidal_erosion_factor(tidal),
        "radiative_factor": planet.radiative_factor(world),
        "ocean_radiative_factor": ocean_rf,
        "pressure_factor": planet.pressure_factor(world),
        "year_factor_land": planet.year_factor_land(world),
        "year_factor_ocean": planet.year_factor_ocean(world),
        "effective_axial_tilt_deg": planet.effective_axial_tilt_deg(world),
        "boiling_point_c": planet.boiling_point_c(atmo.pressure_bar),
        "year_length_days": world.year_length_earth_years * planet.EARTH_YEAR_DAYS,
        "orbit_mean_flux_factor": planet.orbit_mean_flux_factor(world),
        "perihelion_flux_ratio": peri_flux,
        "aphelion_flux_ratio": aph_flux,
        "earth_ocean_volume_m3": planet.EARTH_OCEAN_VOLUME_M3,
        "ocean_water_volume_m3": water["ocean_water_volume_m3"],
        "liquid_ocean_water_volume_m3": water["liquid_ocean_water_volume_m3"],
        "trapped_water_volume_m3": water["trapped_water_volume_m3"],
        "water_inventory_residual_m3": water["water_inventory_residual_m3"],
        "earth_ocean_equivalent": water["earth_ocean_equivalent"],
        "validity_warnings": planet.validity_warnings(world),
    }


def _controls_state(world: World) -> dict:
    return {
        "sea_level_m": world.sea_level_m,
        "solar_multiplier": world.solar_multiplier,
        "ice_age_period_years": world.ice_age_period_years,
        "simulate_plate_movement": world.simulate_plate_movement,
        "simulate_climate_biomes": world.simulate_climate_biomes,
        "simulate_glacier_march": world.simulate_glacier_march,
        "lake_step_years": world.lake_step_years,
        "lake_stop_mode": world.lake_stop_mode,
        "groundwater_share": world.groundwater_share,
        "groundwater_reach_km": world.groundwater_reach_km,
        "lake_sediment_capture": world.lake_sediment_capture,
        "lake_max_substeps": world.lake_max_substeps,
        "glacier_step_years": world.glacier_step_years,
        "glacier_stop_mode": world.glacier_stop_mode,
        "glacier_max_substeps": world.glacier_max_substeps,
        "wind_model": world.wind_model,
        "fault_deformation_mode": world.fault_deformation_mode,
        "split_method": world.split_method,
        "ridge_push_form": world.ridge_push_form,
        "slab_drag_form": world.slab_drag_form,
        "age_force_column": world.age_force_column,
        "node_cloud_resample_mode": world.node_cloud_resample_mode,
        "debug_diagnostics": world.debug_diagnostics,
        **{name: getattr(world, name) for name in TUNING_MULTIPLIER_FIELDS},
        **planet_controls_state(world),
    }
