"""Whole-`World` save/load to a single opaque file -- the "File > Save/Load" feature.

New saves are v5: a zip of `.npy` arrays plus a JSON manifest (see `npz_save.py`),
loaded with `allow_pickle=False`, so a v5 save carries no code. Every field on `World`
(see world.py) -- plates, mantle centers, the collision-progress dict -- is already a
plain dataclass, scalar, container or numpy array, so the zip round-trips it exactly
with no bespoke per-field (de)serialization code to keep in sync as `World`'s own
fields change. What v5 promises is in docs/save-compatibility.md: which older save
versions load, how fields added since are backfilled, and that a save this build can't
read fails with `CorruptSaveError` or `UnsupportedSaveVersionError` rather than
loading partially.

Security note: unpickling is equivalent to running arbitrary code from the file's
bytes. v5 saves avoid that entirely, but saves from before v5 (versions 1-4) still
load through the old pickle path, so the #555 F1 trust decision -- never load another
user's old save -- stands regardless of this module.
"""

from __future__ import annotations

import contextlib
import contextvars
import dataclasses
import io
import math
import json
import zipfile
from typing import BinaryIO

import numpy as np

from . import npz_save
from .save_errors import (
    CorruptSaveError as CorruptSaveError,
    SaveFormatError as SaveFormatError,
    UnsupportedSaveVersionError as UnsupportedSaveVersionError,
)
from .world import World


# The saved file is a versioned envelope:
#
# - Version 1 is the original bare pickled `World` (no envelope), still loadable.
# - Version 2 added the envelope `{"format", "version", "world"}` so a save can carry, and a
#   loader can check, which surface representations it may contain -- see
#   sparse_quad_patch.py, whose plates also version their own pickled state.
# - Version 3 adds `"surface"`: `"lines"`, `"quad"`, or `"empty"` (no plates), checked
#   against the plates actually unpickled. A world never mixes the two surfaces, and this
#   build only wrote `"quad"` or `"empty"`: a `"lines"` save converts on load.
# - Version 4 moves climate, hydrology, and surface-process modules under
#   `app.hydroclimate`. Pickle records class module paths, so earlier builds cannot read
#   the new paths.
# - Version 5 replaces pickle with a zip of `.npy` arrays plus a JSON manifest (see
#   `npz_save.py`), dropping only the erosion cache and derived scratch: every cache
#   the next step reads stays, so a post-load step lands on identical state (H9).
#   Versions 1-4 still load through the pickle path; only v5 is written.
#
# Bump on any change an older build can't read. docs/save-compatibility.md is the policy for
# line-backed (legacy) saves and how they move to quads (legacy_conversion.py).
SAVE_FORMAT = "mantle-bloom-world"
SAVE_FORMAT_VERSION = npz_save.VERSION
SURFACES = ("lines", "quad", "empty")


def world_surface(world: World) -> str:
    """`"lines"`, `"quad"`, or `"empty"`. Raises `CorruptSaveError` on a world that mixes
    line-backed plates with others, which no code path produces."""
    from .legacy_conversion import is_line_plate

    if not world.plates:
        return "empty"
    lines = [is_line_plate(p) for p in world.plates]
    if all(lines):
        return "lines"
    if not any(lines):
        return "quad"
    raise CorruptSaveError("save mixes line-backed and sparse-quad plates")


def save_world_bytes(world: World, *, name: str | None = None) -> bytes:
    """The default v5 save of `world`: a zip of `.npy` arrays plus a JSON manifest.
    Keeps the caches needed for exact post-load evolution, except hydrology that refers
    to plates retired by a climate-disabled merge (#1150). A loaded world uses no-cache
    fallbacks while climate stays off; the next climate step rebuilds hydrology. Exact
    continuation across that merge is not guaranteed. Also drops the erosion cache and
    derived scratch (see `npz_save.py`). What
    user-facing Save, checkpoints, and diagnostics share; `save_exact_bytes` is the
    bit-identical variant for replay-log records and anywhere exactness is needed,
    and `save_compact_bytes` the smaller approximate one. `name` stamps the record's
    display name into the manifest (see `load_world_name`); checkpoints pass none so
    a rename doesn't churn their bytes. Deflated, to about 30% of the stored size: saving
    is infrequent and a world is 100-400 MB stored. `save_exact_bytes` stays stored."""
    return npz_save.save_world_v5(world, profile="default", name=name, compress=True)


def save_exact_bytes(world: World) -> bytes:
    """The exact v5 save of `world`, keeping the erosion cache for replay debug views.
    It omits hydrology only if a climate-disabled merge retired one of its plate references
    (#1150). A loaded world uses no-cache fallbacks until the next climate step rebuilds it,
    so exact continuation across that boundary is not guaranteed."""
    return npz_save.save_world_v5(world, profile="exact")


def save_compact_bytes(world: World) -> bytes:
    """The compact v5 save of `world`: additionally drops the step-read caches
    (climate, hydrology, CFD, polarity frame) for a smaller file. Loading one
    rebuilds them on the first post-load step, which lands close to but not on the
    uninterrupted state -- check continuation with tolerances, never `state_hash`
    equality (see `test_compact_profile_step_lands_within_tolerance`). Nothing
    user-facing or replay-critical uses this profile; it is for cheap snapshots and
    transfer where approximate continuation is acceptable."""
    return npz_save.save_world_v5(world, profile="compact")


def save_kind(data: bytes) -> str:
    """Which save encoding `data` holds, sniffed from its content (never the file
    extension): `"v5"` for a zip-manifest save, `"pickle"` for a legacy pickled
    (v1-v4) save. Garbage also sniffs as `"pickle"` -- kind is a hint for debug
    scripts choosing how to report a file, not a validity check; `load_world_bytes`
    is what decides whether bytes actually load."""
    return "v5" if npz_save.is_v5(data) else "pickle"


_ENFORCE_SIZE_LIMITS: contextvars.ContextVar[bool] = contextvars.ContextVar("_ENFORCE_SIZE_LIMITS", default=False)


@contextlib.contextmanager
def enforcing_size_limits():
    """Enforce v5 ZIP expansion bounds inside this context (for online upload routes)."""
    token = _ENFORCE_SIZE_LIMITS.set(True)
    try:
        yield
    finally:
        _ENFORCE_SIZE_LIMITS.reset(token)


def load_world_bytes(data: bytes, *, enforce_size_limits: bool | None = None) -> World:
    """The `World` in a save of any supported version. Raises `CorruptSaveError` for bytes
    that aren't a readable save (pickle's own errors are wrapped, never passed through) or a
    save that contradicts itself, and `UnsupportedSaveVersionError` for a save, or a sparse
    quad plate inside one, written in a newer format than this build reads. Nothing falls back
    silently to a partial load.

    A line-backed save is unpickled with inert stand-ins for the retired line classes
    (`legacy_conversion.legacy_unpickler`) and converted to sparse quads one way
    (`legacy_conversion.convert_world_to_quad`); the conversion summary is then on
    `World.surface_conversion`. `enforce_size_limits` applies the v5 ZIP central-directory
    expansion bounds for untrusted upload routes; local callers leave it off."""
    enforced = _ENFORCE_SIZE_LIMITS.get() if enforce_size_limits is None else enforce_size_limits
    if npz_save.is_v5(data):
        return npz_save.load_world_v5(data, enforce_size_limits=enforced)  # finished by the loader
    return _finish_loaded_world(_load_pickled_world(data), is_v5=False)


def load_world_file(file: BinaryIO, *, enforce_size_limits: bool | None = None) -> World:
    """`load_world_bytes` from an already-open seekable binary file: the save streams
    from disk, so a large upload never sits in RAM as bytes alongside the world it
    builds (see main.py's `/worlds/{world_id}/load`). Same errors, same conversions,
    same backfills."""
    enforced = _ENFORCE_SIZE_LIMITS.get() if enforce_size_limits is None else enforce_size_limits
    if npz_save.is_v5_file(file):
        return npz_save.load_world_v5_file(file, enforce_size_limits=enforced)  # finished by the loader
    return _finish_loaded_world(_load_pickled_world_file(file), is_v5=False)


def load_world_name(data: bytes, *, enforce_size_limits: bool | None = None) -> str | None:
    """The display name stamped into a v5 save's manifest at save time (see
    `save_world_bytes`), or `None` when the save carries none -- every pre-v5
    pickle, and any v5 save written without one. Reads only the manifest, never
    the arrays, so it stays cheap on a tens-of-MB save. A present-but-not-a-string
    name is ignored, not an error: the name is advisory record metadata, and a
    tampered or overlong label must not block loading the world itself (#652, #925)."""
    return load_world_name_file(io.BytesIO(data), enforce_size_limits=enforce_size_limits)


def load_world_name_file(file: BinaryIO, *, enforce_size_limits: bool | None = None) -> str | None:
    """`load_world_name` from an already-open binary file: only the manifest is
    read, so a large upload never sits in RAM as bytes just to learn its name."""
    if not npz_save.is_v5_file(file):
        return None
    enforced = _ENFORCE_SIZE_LIMITS.get() if enforce_size_limits is None else enforce_size_limits
    try:
        with zipfile.ZipFile(file) as zf:
            if enforced:
                npz_save._validate_v5_zip_sizes(zf)
            manifest = json.loads(zf.read("manifest.json"))
    except SaveFormatError:
        raise
    except Exception:  # noqa: BLE001 - any unreadable zip just has no name
        return None
    name = manifest.get("name") if isinstance(manifest, dict) else None
    if isinstance(name, str) and len(name) > 100:
        return None
    return name if isinstance(name, str) and name else None


def _migrate_legacy_planet_ranges(world: World, *, is_v5: bool = False) -> None:
    """Clamp pre-RFC-0025 out-of-range scalar controls to the supported range on load.

    For v5 saves, newly added #1286 fields (`atmosphere_mode`, `co2_ppm`,
    `background_pressure_bar`, and the 10 spectral albedos) are validated strictly and raise
    `CorruptSaveError` rather than silently repairing tampered state.
    """
    import logging

    from . import planet

    new_numeric = set(planet.ALBEDO_FIELD_BOUNDS) | set(planet.COMPOSITION_FIELD_BOUNDS)
    mode = getattr(world, "atmosphere_mode", planet.EARTH_ATMOSPHERE_MODE)
    if mode not in planet.ATMOSPHERE_MODES:
        if is_v5:
            raise CorruptSaveError(
                f"v5 save has invalid atmosphere_mode {mode!r}; expected one of {planet.ATMOSPHERE_MODES}"
            )
        logging.getLogger(__name__).warning(
            "legacy save had invalid atmosphere_mode %r; falling back to %r",
            mode, planet.EARTH_ATMOSPHERE_MODE,
        )
        world.atmosphere_mode = planet.EARTH_ATMOSPHERE_MODE
    new_defaults = {
        **dict(planet.ALBEDO_DEFAULT_FIELDS),
        "co2_ppm": planet.EARTH_CO2_PPM,
        "background_pressure_bar": planet.EARTH_BACKGROUND_PRESSURE_BAR,
    }
    for name in planet.FIELD_BOUNDS:
        if not hasattr(world, name):
            continue
        value = getattr(world, name)
        try:
            planet.validate_field(name, value)
        except ValueError as exc:
            if is_v5 and name in new_numeric:
                raise CorruptSaveError(f"v5 save has invalid {name}={value!r}: {exc}") from exc
            if name in new_defaults:
                if isinstance(value, bool):
                    setattr(world, name, new_defaults[name])
                    continue
                try:
                    numeric = float(value)
                except (TypeError, ValueError):
                    setattr(world, name, new_defaults[name])
                    continue
                if not np.isfinite(numeric):
                    setattr(world, name, new_defaults[name])
                    continue
            setattr(world, name, planet.clamp_field(name, value))
    if getattr(world, "atmosphere_mode", planet.EARTH_ATMOSPHERE_MODE) == "composition":
        co2 = float(getattr(world, "co2_ppm", planet.EARTH_CO2_PPM))
        max_bg = planet.COMBINED_PRESSURE_BOUNDS_BAR[1] * (1.0 - co2 * 1e-6)
        bg = float(getattr(world, "background_pressure_bar", planet.EARTH_BACKGROUND_PRESSURE_BAR))
        if bg > max_bg + math.ulp(max_bg):
            if is_v5:
                raise CorruptSaveError(
                    f"v5 save has combined pressure exceeding 10 bar at co2_ppm={co2:g}, "
                    f"background_pressure_bar={bg:g}"
                )
            world.background_pressure_bar = max_bg


_SUPPORTED_FORCING_CONVENTIONS = frozenset({1, 2, 3, 4})


def _validate_forcing_atmosphere(forcing, convention: int) -> None:
    """Convention 4 records the pressure and gravity the solve used (#1287)."""
    from . import planet

    bounds = (
        ("effective_pressure_bar", planet.COMBINED_PRESSURE_BOUNDS_BAR),
        ("surface_gravity_m_s2", planet.FIELD_BOUNDS["surface_gravity_m_s2"]),
    )
    for field_name, (lo, hi) in bounds:
        value = getattr(forcing, field_name, None)
        if value is None and convention < 4:
            continue
        # The slack is only defence against rounding. Comparing before any float conversion
        # also rejects NaN and oversized integers.
        if (
            isinstance(value, bool) or not isinstance(value, (int, float))
            or not (lo * (1.0 - 1e-12) <= value <= hi * (1.0 + 1e-12))
        ):
            raise CorruptSaveError(
                f"malformed climate forcing {field_name}={value!r}: expected a number in [{lo}, {hi}]"
            )


def _validate_forcing_convention(world: World) -> None:
    from .hydroclimate import climate
    cache = getattr(world, "climate_cache", None)
    if cache is None:
        return
    forcing = getattr(cache, "forcing", None)
    if forcing is None:
        return
    if not isinstance(forcing, climate.ClimateForcing):
        raise CorruptSaveError(f"malformed climate forcing object: {type(forcing).__name__}")
    convention = getattr(forcing, "forcing_convention", 1)
    if isinstance(convention, bool) or not isinstance(convention, int) or convention not in _SUPPORTED_FORCING_CONVENTIONS:
        raise CorruptSaveError(
            f"unsupported or malformed climate forcing_convention {convention!r}; "
            f"supported conventions are {sorted(_SUPPORTED_FORCING_CONVENTIONS)}"
        )
    from . import planet

    _validate_forcing_atmosphere(forcing, convention)

    for field_name in (
        "ground_spectral_gain",
        "vegetation_spectral_gain",
        "ocean_spectral_gain",
        "snow_melt_gain",
        "ice_melt_gain",
    ):
        value = getattr(forcing, field_name, None)
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0.0:
            raise CorruptSaveError(f"malformed climate forcing {field_name}={value!r}: expected finite nonnegative number")
        if field_name in ("snow_melt_gain", "ice_melt_gain"):
            lo, hi = planet.MELT_GAIN_RANGE
            if not (lo <= float(value) <= hi):
                raise CorruptSaveError(
                    f"malformed climate forcing {field_name}={value!r}: expected finite number in [{lo}, {hi}]"
                )
    if convention >= 2:
        for field_name in (
            "ground_spectral_gain",
            "vegetation_spectral_gain",
            "ocean_spectral_gain",
            "ocean_radiative_factor",
        ):
            if getattr(forcing, field_name, None) is None:
                raise CorruptSaveError(
                    f"incomplete convention-{convention} climate forcing: missing required {field_name}"
                )
    if convention >= 3:
        for field_name in ("snow_melt_gain", "ice_melt_gain"):
            if getattr(forcing, field_name, None) is None:
                raise CorruptSaveError(
                    f"incomplete convention-{convention} climate forcing: missing required {field_name}"
                )
    tide = getattr(forcing, "tidal_diffusivity_m2_s", 0.0)
    if isinstance(tide, bool) or not isinstance(tide, (int, float)) or not math.isfinite(tide) or tide < 0.0:
        raise CorruptSaveError(f"malformed climate forcing tidal_diffusivity_m2_s={tide!r}: "
                               "expected finite nonnegative number")
    ocean_rf = getattr(forcing, "ocean_radiative_factor", None)
    if ocean_rf is not None:
        if (
            isinstance(ocean_rf, bool)
            or not isinstance(ocean_rf, (int, float))
            or not math.isfinite(ocean_rf)
            or not (planet.RADIATIVE_FACTOR_MIN <= float(ocean_rf) <= planet.RADIATIVE_FACTOR_MAX)
        ):
            raise CorruptSaveError(
                f"malformed climate forcing ocean_radiative_factor={ocean_rf!r}: "
                f"expected finite number in [{planet.RADIATIVE_FACTOR_MIN}, {planet.RADIATIVE_FACTOR_MAX}]"
            )


def _backfill_climate_forcing(world: World) -> None:
    """Backfill `year_length_earth_years` on a retained pre-#1290 ClimateForcing snapshot.

    Old v5 saves omit the field and thaw it with the `None` sentinel so we can distinguish
    them from an explicit 1.0 Earth-year snapshot. When the world's orbital period is not
    1.0, refresh `cache.biome_ids` so stored classes match the corrected per-orbit sea-ice
    balance immediately on load. Preserves #1295 pending/off/pre-RFC cases untouched.
    """
    cache = getattr(world, "climate_cache", None)
    if cache is None:
        return
    forcing = getattr(cache, "forcing", None)
    if forcing is None or forcing.year_length_earth_years is not None:
        return
    year_length = float(getattr(world, "year_length_earth_years", 1.0))
    backfilled = dataclasses.replace(forcing, year_length_earth_years=year_length)
    cache.forcing = backfilled
    if year_length != 1.0:
        from .hydroclimate import climate

        cache.biome_ids = climate.classify_surface_biomes(
            world, cache.lat_deg, cache.elevation_m, cache.is_ocean,
            cache.air_temperature_c, cache.ocean_temperature_c, cache.precipitation_mm,
            forcing=backfilled,
        )


def _thermal_or_melt_changed(world: World, forcing) -> bool:
    """A convention-<3 snapshot whose active thermal (<2) or melt (<3) forcing changed (#1286)."""
    conv = getattr(forcing, "forcing_convention", 1)
    if conv >= 3:
        return False
    from . import planet

    gains = planet.surface_spectral_gains(world)
    saved_sg = float(forcing.spectral_gain)
    saved_ic = float(forcing.ice_contrast)
    thermal_changed = conv < 2 and any(
        gain.raw_gain != saved_sg for gain in (gains.ground, gains.vegetation, gains.ocean)
    )
    melt_changed = (
        gains.snow.melt_gain != (saved_ic if forcing.snow_melt_gain is None else float(forcing.snow_melt_gain))
        or gains.ice.melt_gain != (saved_ic if forcing.ice_melt_gain is None else float(forcing.ice_melt_gain))
    )
    return thermal_changed or melt_changed


def _pre_rfc_cache_changed(world: World) -> bool:
    """A snapshot from before forcing was recorded, under non-default solar or surface gains."""
    from . import planet

    gains = planet.surface_spectral_gains(world)
    return not (
        getattr(world, "solar_multiplier", 1.0) == 1.0
        and gains.ground.raw_gain == 1.0
        and gains.vegetation.raw_gain == 1.0
        and gains.ocean.raw_gain == 1.0
    )


def _tidal_mixing_changed(world: World, forcing) -> bool:
    """Whether the snapshot's ocean used other tidal mixing than this world now has (#1288).

    Saves move between machines, where `size**3` can differ by an ulp, so nonzero values compare
    to 1e-9 relative; zero against nonzero always differs.
    """
    from . import planet

    saved = 0.0 if forcing is None else float(getattr(forcing, "tidal_diffusivity_m2_s", 0.0))
    current = planet.tidal_diffusivity_m2_s(world)
    if saved == 0.0 or current == 0.0:
        return saved != current
    return not math.isclose(saved, current, rel_tol=1e-9)


def _restore_incompatible_planet_climate_cache(world: World) -> None:
    """Rebuild a retained climate cache whose forcing no longer matches, at most once per load.

    Before RFC 0025 `solar_multiplier` scaled the heating index linearly; it now enters
    through the fourth-root radiative factor in Kelvin. Old caches at default solar (the
    common case, and G0's parity path) stay valid. A non-default-solar cache is recomputed
    during load with its old rainfall retained as the lagged recycling input, so the first
    step is deterministic with or without an intervening render and the cache carries a
    consistent forcing snapshot. A genuinely unstepped save keeps its empty cache.
    Changed thermal or melt forcing (#1286), changed tidal mixing (#1288) and, for a snapshot
    older than convention 4, a non-Earth atmosphere (#1287) do the same. Convention 4 records
    the atmosphere it was solved in; one that no longer matches the world belongs to a pending edit,
    which the warm-start gate already handles, so only its tidal mixing is checked.
    """
    cache = getattr(world, "climate_cache", None)
    if cache is None:
        return
    from . import planet

    forcing = getattr(cache, "forcing", None)
    stale = False
    if getattr(forcing, "forcing_convention", 1) < 4:
        stale = not planet.world_atmosphere(world).is_earth or (
            _pre_rfc_cache_changed(world) if forcing is None else _thermal_or_melt_changed(world, forcing)
        )
    if not (stale or _tidal_mixing_changed(world, forcing)):
        return
    from .hydroclimate import climate

    climate.discard_climate(world)
    climate.publish_climate(world, climate.rebuild_climate_cache(world, cache, prefer_current_rain=True))


def _reconstructs(world: World, cache) -> bool:
    """Whether an omitted climate is to be solved again: the save is current and has plates to solve
    for. A world with neither keeps no revision either, so a revision never stands without a cache."""
    if cache is not None:
        return False
    if not world.plates:
        world.climate_cache_step = None
        return False
    return True


def _settle_climate(world: World) -> bool:
    """Keep or discard the loaded climate cache by the save's own evidence of which plate geometry
    it describes (GitHub #1295), and return whether an omitted one is to be reconstructed.

    A world that does not simulate climate keeps none, whatever the save holds, and never has one
    solved. A save that records a revision (`climate_cache_step`) is trusted exactly when it equals
    `steps_taken`; one that does not (it predates the field) is judged by the routing step and the
    moisture-history time it carries, and where they contradict the cache the contradiction wins.
    A matching time alone proves nothing: steps of zero length leave it unchanged. What cannot be
    verified is dropped, leaving an enabled world pending until one step solves it."""
    from .hydroclimate import climate

    cache = world.climate_cache
    steps = int(world.steps_taken)
    has_revision = "climate_cache_step" in vars(world)
    revision = world.climate_cache_step if has_revision else None
    # A malformed revision is corruption whether or not the world simulates climate.
    if revision is not None and (type(revision) is not int or revision < 0):
        raise CorruptSaveError(f"save holds a malformed climate revision {revision!r}")
    if not world.simulate_climate_biomes:
        climate.discard_climate(world)
        return False
    if has_revision:
        if revision != steps:
            climate.discard_climate(world)
            return False
        return _reconstructs(world, cache)
    routed = world.hydrology_cache_step
    history = getattr(cache, "moisture_history", None)
    contradicted = (routed is not None and routed != steps) or (
        history is not None and history.elapsed_years != world.elapsed_years
    )
    if contradicted:
        climate.discard_climate(world)
        return False
    if routed == steps:
        world.climate_cache_step = steps
        return _reconstructs(world, cache)
    if steps == 0 and world.elapsed_years == 0 and cache is not None:
        world.climate_cache_step = 0
        return False
    climate.discard_climate(world)
    return False


def _rebuild_omitted_climate(world: World, *, is_v5: bool) -> None:
    """Solve the climate a save omitted (the compact profile, or a save from before it was kept)
    for the world's current geometry, so the first step after a load starts from a real field. Only
    reached for a world `_settle_climate` found eligible. A v5 save whose arrays do not fit its own
    world is corrupt, not a raw compute error."""
    from .hydroclimate import climate

    try:
        climate.publish_climate(world, climate.compute_climate(world, *climate.grid_dimensions(world.climate_density)))
    except Exception as exc:  # noqa: BLE001 - inconsistent arrays surface as compute errors
        if not is_v5 or isinstance(exc, SaveFormatError):
            raise
        raise CorruptSaveError(f"v5 save has inconsistent arrays: {exc}") from exc


def _finish_loaded_world(world: World, *, is_v5: bool) -> World:
    """Backfills and validation shared by `load_world_bytes` and `load_world_file`,
    which differ only in where the save streams from."""
    _migrate_plate_ages(world)
    _backfill_added_fields(world)
    _drop_derived_caches(world)
    _drop_incompatible_collision_polarity_frame(world)
    _migrate_legacy_collision_fronts(world)
    _drop_retired_state(world)
    _migrate_climate_humidity_units(world)
    _backfill_water_budget(world)
    # Deliberate order: clamp legacy out-of-range solar first, decide from the save's own evidence
    # whether its climate cache may stay (a cache that may not is gone before anything reads or
    # rebuilds it), then whether what stays was built with an incompatible forcing convention.
    _migrate_legacy_planet_ranges(world, is_v5=is_v5)
    _validate_forcing_convention(world)
    rebuild_climate = _settle_climate(world)
    _restore_incompatible_planet_climate_cache(world)
    _backfill_climate_forcing(world)
    if not is_v5 and world.climate_cache is not None:
        # Legacy pickles keep the prior step's climate snapshot. Refresh only the
        # display classes so their saved SST cutoff is replaced by the D6 diagnosis (#1014).
        from .hydroclimate import climate

        fields = world.climate_cache
        fields.biome_ids = climate.classify_surface_biomes(
            world, fields.lat_deg, fields.elevation_m, fields.is_ocean,
            fields.air_temperature_c, fields.ocean_temperature_c, fields.precipitation_mm,
            forcing=climate.forcing_for_fields(world, fields),
        )
    if rebuild_climate:
        _rebuild_omitted_climate(world, is_v5=is_v5)
    if is_v5:
        # v5 freeze writes every field the build knows (dropped caches are set to
        # None by the loader, new fields backfilled above), so an unresolvable one
        # is a tampered manifest -- fail here, not later with AttributeError (#596
        # review). `hasattr`, not `__dict__`: plain-default fields legitimately fall
        # through to their class attribute, same as old pickles. Only v5: old pickles
        # predate fields this check cannot know about.
        missing = [f.name for f in dataclasses.fields(World) if not hasattr(world, f.name)]
        if missing:
            raise CorruptSaveError(f"v5 save is missing world fields: {missing}")
    return world


def _load_pickled_world(data: bytes) -> World:
    """The `World` in a pre-v5 (pickled) save, converted to sparse quads when it is
    line-backed. Carries the envelope and surface checks the pickle format needs; v5
    validates its own manifest inside `npz_save.load_world_v5`."""
    from .legacy_conversion import legacy_unpickler

    try:
        payload = legacy_unpickler(data).load()
    except SaveFormatError:
        raise
    except Exception as exc:  # noqa: BLE001 - pickle raises many types on foreign input
        raise CorruptSaveError(f"not a readable mantle-bloom save ({type(exc).__name__}: {exc})") from exc
    return _world_from_pickled_payload(payload)


def _load_pickled_world_file(file: BinaryIO) -> World:
    """`_load_pickled_world` from an already-open binary file: unpickling streams
    from disk, so the whole save never sits in RAM as bytes alongside the world it
    builds. Same envelope checks, same line-backed conversion."""
    from .legacy_conversion import legacy_file_unpickler

    try:
        payload = legacy_file_unpickler(file).load()
    except SaveFormatError:
        raise
    except Exception as exc:  # noqa: BLE001 - pickle raises many types on foreign input
        raise CorruptSaveError(f"not a readable mantle-bloom save ({type(exc).__name__}: {exc})") from exc
    return _world_from_pickled_payload(payload)


def _world_from_pickled_payload(payload: object) -> World:
    """Validate the unpickled envelope and convert a line-backed world to sparse
    quads -- shared by `_load_pickled_world` and `_load_pickled_world_file`, which
    differ only in where the bytes stream from."""
    from .legacy_conversion import convert_world_to_quad

    declared = None
    if isinstance(payload, dict) and "format" in payload:
        if payload.get("format") != SAVE_FORMAT:
            raise CorruptSaveError(f"not a mantle-bloom save (format {payload.get('format')!r})")
        version = payload.get("version")
        if not isinstance(version, int) or isinstance(version, bool) or not 2 <= version <= SAVE_FORMAT_VERSION:
            raise UnsupportedSaveVersionError(f"unsupported save format version {version!r}; this build reads 1-{SAVE_FORMAT_VERSION}")
        if version >= 3:
            declared = payload.get("surface")
            if declared not in SURFACES:
                raise CorruptSaveError(f"save declares unknown surface {declared!r}")
        world = payload.get("world")
    else:
        world = payload  # version 1: a bare pickled World
    if not isinstance(world, World):
        raise CorruptSaveError(f"expected a World, got {type(world).__name__}")
    surface = world_surface(world)
    if declared is not None and declared != surface:
        raise CorruptSaveError(f"save declares a {declared!r} world but holds a {surface!r} one")
    if surface == "lines":
        # First: the stand-in line plates have no behaviour, and the backfills below read
        # plate fields. Snapshots the water budget against the quad hypsometry itself.
        try:
            convert_world_to_quad(world)
        except ValueError as exc:
            raise CorruptSaveError(f"line-backed save can't be converted: {exc}") from exc
    return world


def _migrate_climate_humidity_units(world: World) -> None:
    """Convert a saved unitless humidity index to g/kg (#522).

    Preserve the cached fields until the next climate solve replaces them.
    """
    from .hydroclimate import climate

    cache = getattr(world, "climate_cache", None)
    if cache is None:
        return
    if not isinstance(cache, climate.ClimateFields):
        raise CorruptSaveError(f"save holds a {type(cache).__name__} climate cache, not climate fields")
    if "humidity" not in vars(cache):
        return
    cache.humidity_g_kg = vars(cache).pop("humidity") * climate.HUMIDITY_INDEX_G_KG


def _migrate_plate_ages(world: World) -> None:
    """A quad plate saved before #358 (surface format version 1) counted its age in steps.
    Convert it to years with the world's own mean step length (see
    `legacy_conversion.legacy_age_years`)."""
    from .legacy_conversion import legacy_age_years

    for plate in world.plates:
        state = plate.__dict__
        if "_age_years" in state:
            continue
        # Without either age the plate would load and then fail on its first `age_years` read.
        if "_age_steps" not in state:
            raise CorruptSaveError(f"plate {plate.plate_id!r}: no age in years or steps")
        age_steps = state.pop("_age_steps")
        if isinstance(age_steps, bool) or not isinstance(age_steps, (int, np.integer)) or age_steps < 0:
            raise CorruptSaveError(f"plate {plate.plate_id!r}: age must be a non-negative step count")
        plate.set_age_years(legacy_age_years(int(age_steps), world))


def _backfill_added_fields(world: World) -> None:
    """Give a `default_factory` field added to `World` after this save was written its empty
    default. Unlike a plain-default field (`steps_taken: int = 0`, a class attribute an old
    pickle falls through to), a `field(default_factory=...)` sets no class attribute, so an
    old save's `__dict__` simply won't have the key and the first access `AttributeError`s.
    Only mutable-default fields need listing here."""
    from . import slabs

    for name, make in (
        ("stranded_basin_tracks", list),
        ("gap_tracks", list),
        ("pending_magma_parcels", list),
        ("mantle_plumes", list),
        ("plume_stream", dict),
        ("rift_line_params", dict),
        ("initial_rock_ages", dict),
        ("overlap_progress", dict),
        ("faults", list),
        ("boundary_faults", list),
        ("fault_systems", list),
        ("earthquakes", list),
        ("removed_points_log", list),
        ("pinned_omegas", dict),
        ("stats_history", list),
        ("phase_budget", dict),
        ("collision_evidence", dict),
        ("collision_polarity_stats", dict),
        ("hm_source_sink_ledger", dict),
        ("hm_suture_budget", dict),
        ("suture_transfer_stats", dict),
        ("contact_fronts", list),
        ("slab_ribbons", slabs.SlabRibbon),
        ("slab_inventory", slabs.SlabInventory),
        ("slab_ledger", slabs.SlabLedger),
        ("warmup_centres", list),
    ):
        if not hasattr(world, name):
            setattr(world, name, make())
    # Stage 2/3 flag backfill (#1277): pickles predating explicit Stage 2 flags inherit slab_memory for pull/couplings
    # while keeping explicit False overrides intact.
    if "slab_pull_enabled" not in world.__dict__:
        world.slab_pull_enabled = bool(getattr(world, "slab_memory", False))
    if "slab_couplings_enabled" not in world.__dict__:
        world.slab_couplings_enabled = bool(getattr(world, "slab_memory", False))
    if "slab_flow_enabled" not in world.__dict__:
        world.slab_flow_enabled = False
    if world.slab_pull_enabled or world.slab_couplings_enabled or world.slab_flow_enabled:
        world.slab_phase = max(int(getattr(world, "slab_phase", 0)), 2)
    for name, default in (
        ("z_pull_m", 212_000.0),
        ("slab_drag_scale", 1.0),
        ("slab_pull_mass_mode", False),
        ("slab_init_l_m", 0.0),
        ("slab_init_r_peak_n_per_m", 0.0),
        ("slab_pull_closing_gate", "jam"),
        ("k_suction_scale", 1.0),
        ("z_att_m", 1_000_000.0),
        ("slab_flow_f0_rad", 0.4),
        ("slab_flow_allow_null_control", False),
        ("slab_flow_saturated_steps", 0),
        ("slab_flow_total_steps", 0),
        ("slab_solve_cache", None),
        ("slab_flow_snapshot", None),
    ):
        world.__dict__.setdefault(name, default)
    # Backfill missing/short Stage 1a SlabRibbon geometry columns before any front migration indexes them (#1271).
    plates_by_id = {p.plate_id: p for p in world.plates}
    slabs.backfill_ribbon_geometry(
        world.slab_ribbons, world.contact_fronts, plates_by_id,
        planet_radius_m=float(getattr(world, "planet_radius_km", 6371.0)) * 1000.0,
    )
    # Buoyant-crust ledger needs more than a missing-key default: backfill must
    # also repair a bare {} or partial dict, so ensure_ledger runs unconditionally.
    from . import terranes

    terranes.ensure_ledger(world)
    ledger_missing = not hasattr(world, "continental_material_ledger")
    if ledger_missing:
        world.continental_material_ledger = {}
        from . import continental_ledger

        # Infer the tracer and opening balance only for saves that predate the ledger.
        continental_ledger.ensure_initialized(world)
    from . import cratons, orogeny
    from .hydroclimate import mobile_cover

    # Accounts only: a save from before cratons existed seeds them on its first step.
    cratons.ensure_ledger(world)
    orogeny.ensure_budget(world)
    # A save from before the mobile cover holds none, so this seeds an empty opening balance.
    mobile_cover.ensure_ledger(world)


def _drop_incompatible_collision_polarity_frame(world: World) -> None:
    """Discard a saved polarity frame whose per-node schema predates stable cell keys.

    Older saves can carry a frame that the next plate-motion solve reads before the
    collision prepass rebuilds it. Such frames cannot be remapped safely after load, so
    start the first step without stale contact masks and let that prepass replace them.
    """
    frame = getattr(world, "collision_polarity_frame", None)
    masks = getattr(frame, "masks", None)
    if frame is None:
        return
    if not isinstance(masks, dict):
        world.collision_polarity_frame = None
        return
    required_arrays = (
        "lower",
        "upper",
        "front_id",
        "continental",
        "retreat_eligible",
        "run_eligible",
        "retreatable",
        "override",
    )
    for mask in masks.values():
        node_keys = getattr(mask, "node_keys", None)
        if node_keys is None:
            world.collision_polarity_frame = None
            return
        try:
            key_count = len(node_keys)
            if any(len(getattr(mask, name)) != key_count for name in required_arrays):
                world.collision_polarity_frame = None
                return
        except (AttributeError, TypeError):
            world.collision_polarity_frame = None
            return


def _legacy_to_polarity(rec):
    """Build a `CollisionPolarity` from a retired `collision_polarity.CollisionFront`."""
    from .contact_fronts import CollisionPolarity

    return CollisionPolarity(
        lower_plate_id=int(rec.lower_plate_id),
        source=str(rec.source),
        ambiguous=bool(rec.ambiguous),
        fallback_basis=rec.fallback_basis,
        votes=dict(rec.votes),
        established_years=float(rec.established_years),
        last_contact_years=float(rec.last_contact_years),
        contact_steps=int(getattr(rec, "contact_steps", 1)),
        parent_id=rec.parent_id,
        scope=str(getattr(rec, "scope", "front")),
    )


def _legacy_matches_front(front, rec, tol_rad: float) -> bool:
    """True if legacy `CollisionFront` lies within `tol_rad` of `front` on either plate side."""
    from scipy.spatial import cKDTree

    a, b = front.plate_ids
    side_points = getattr(rec, "side_points", {}) or {}
    for pid, f_pts in ((a, front.side_a_points), (b, front.side_b_points)):
        r_pts = side_points.get(pid)
        if f_pts is None or r_pts is None or len(f_pts) == 0 or len(r_pts) == 0:
            continue
        dists = cKDTree(np.asarray(r_pts, dtype=np.float64)).query(np.asarray(f_pts, dtype=np.float64))[0]
        if float(np.min(dists)) <= tol_rad:
            return True
    return False


def _front_geometry_from_sides(
    pts_a_local: np.ndarray,
    pts_b_local: np.ndarray,
    plate_a,
    plate_b,
    spacing_rad: float,
    fallback_normal: np.ndarray,
) -> tuple[np.ndarray, float, str]:
    """Compute world normal, arc length, and boundary class for migrated side point clouds."""
    from . import contact_fronts, geometry, lithosphere

    radius_m = float(getattr(plate_a, "planet_radius_m", lithosphere.PLANET_RADIUS_M))
    pts_a_w = geometry.to_world(plate_a.frame, pts_a_local) if len(pts_a_local) else np.zeros((0, 3))
    pts_b_w = geometry.to_world(plate_b.frame, pts_b_local) if len(pts_b_local) else np.zeros((0, 3))
    if len(pts_a_w) and len(pts_b_w) and (len(pts_a_w) + len(pts_b_w)) >= 2:
        combined = np.concatenate([pts_a_w, pts_b_w])
        tangent, normal, _ = contact_fronts.tangent_normal(combined, pts_a_w, pts_b_w)
        centre = combined.mean(axis=0)
        length_m = (float(np.ptp((combined - centre) @ tangent)) + spacing_rad) * radius_m
    else:
        combined = pts_a_w if len(pts_a_w) else pts_b_w
        centre = combined.mean(axis=0) if len(combined) else np.array([1.0, 0.0, 0.0])
        normal = np.asarray(fallback_normal, dtype=np.float64).copy()
        length_m = max(1, len(combined)) * spacing_rad * radius_m
    bclass = contact_fronts._boundary_class(plate_a, plate_b, centre, normal)
    return normal, length_m, bclass


def _split_front_by_legacy_records(
    world: World,
    front,
    recs: list,
    plates_by_id: dict,
    spacing_rad: float,
    old_to_new_ids: dict[int, list[int]],
) -> list:
    """Split a `ContactFront` overlapped by opposing-polarity legacy `CollisionFront` records."""
    from dataclasses import replace
    from scipy.spatial import cKDTree
    from . import slabs

    by_lower: dict[int, list] = {}
    for rec in recs:
        by_lower.setdefault(int(rec.lower_plate_id), []).append(rec)
    reps = [
        min(group, key=lambda r: (r.established_years, r.front_id))
        for _, group in sorted(by_lower.items())
    ]

    a, b = front.plate_ids
    pa, pb = plates_by_id[a], plates_by_id[b]
    owners = []
    for pid, f_pts in ((a, front.side_a_points), (b, front.side_b_points)):
        if len(f_pts) == 0:
            owners.append(np.zeros(0, dtype=np.int64))
            continue
        dist = np.full((len(reps), len(f_pts)), np.inf)
        for k, rep in enumerate(reps):
            r_pts = (getattr(rep, "side_points", {}) or {}).get(pid)
            if r_pts is not None and len(r_pts):
                dist[k] = cKDTree(np.asarray(r_pts, dtype=np.float64)).query(f_pts)[0]
        owners.append(np.argmin(dist, axis=0))

    segments = []
    for k, rep in enumerate(reps):
        pts_a_sub = front.side_a_points[owners[0] == k]
        pts_b_sub = front.side_b_points[owners[1] == k]
        if len(pts_a_sub) or len(pts_b_sub):
            segments.append((rep, pts_a_sub, pts_b_sub))
    if not segments:
        rep = reps[0]
        front.polarity = _legacy_to_polarity(rep)
        for rec in recs:
            old_to_new_ids.setdefault(int(rec.front_id), []).append(int(front.front_id))
        return [front]

    world.slab_ribbons, orig_rows = slabs.ribbon_pop(world.slab_ribbons, front.front_id)
    out = []
    for idx, (rep, pts_a_sub, pts_b_sub) in enumerate(segments):
        normal, length_m, bclass = _front_geometry_from_sides(pts_a_sub, pts_b_sub, pa, pb, spacing_rad, front.normal)
        if idx == 0:
            seg = front
            seg.side_a_points = pts_a_sub
            seg.side_b_points = pts_b_sub
            seg.normal = normal
            seg.length_m = length_m
            seg.boundary_class = bclass
        else:
            fid = int(world.next_contact_front_id)
            world.next_contact_front_id = fid + 1
            seg = replace(
                front,
                front_id=fid,
                side_a_points=pts_a_sub,
                side_b_points=pts_b_sub,
                normal=normal,
                length_m=length_m,
                boundary_class=bclass,
            )
        seg.polarity = _legacy_to_polarity(rep)
        for rec in by_lower[int(rep.lower_plate_id)]:
            targets = old_to_new_ids.setdefault(int(rec.front_id), [])
            if int(seg.front_id) not in targets:
                targets.append(int(seg.front_id))
        out.append(seg)
    if len(orig_rows):
        total_len = sum(max(float(seg.length_m), 1.0) for seg in out)
        for seg in out:
            share = max(float(seg.length_m), 1.0) / total_len
            world.slab_ribbons = slabs.ribbon_append(
                world.slab_ribbons, slabs.ribbon_scaled(orig_rows, share, front_id=seg.front_id)
            )
    return out


def _materialize_legacy_front(world: World, rec, plates_by_id: dict, spacing_rad: float):
    """Create a `ContactFront` for an unmatched legacy `CollisionFront` (e.g. a 3-node fallback)."""
    from . import contact_fronts, geometry

    a, b = sorted(int(pid) for pid in rec.plate_ids)
    pa, pb = plates_by_id.get(a), plates_by_id.get(b)
    if pa is None or pb is None:
        return None
    side_points = getattr(rec, "side_points", {}) or {}
    sa = np.asarray(side_points.get(a, np.zeros((0, 3))), dtype=np.float64).reshape(-1, 3)
    sb = np.asarray(side_points.get(b, np.zeros((0, 3))), dtype=np.float64).reshape(-1, 3)
    if len(sa) == 0 and len(sb) == 0:
        return None
    pts = geometry.to_world(pa.frame, sa) if len(sa) else geometry.to_world(pb.frame, sb)
    centre = pts.mean(axis=0)
    up = centre / max(float(np.linalg.norm(centre)), 1e-30)
    centre_a = pa.all_points_and_elevation()[0].mean(axis=0)
    centre_b = pb.all_points_and_elevation()[0].mean(axis=0)
    toward = centre_b - centre_a
    toward = toward - up * float(toward @ up)
    tnorm = float(np.linalg.norm(toward))
    fallback_normal = toward / tnorm if tnorm > 1e-30 else np.array([1.0, 0.0, 0.0])
    normal, length_m, bclass = _front_geometry_from_sides(sa, sb, pa, pb, spacing_rad, fallback_normal)
    fid = int(world.next_contact_front_id)
    world.next_contact_front_id = fid + 1
    return contact_fronts.ContactFront(
        front_id=fid,
        plate_ids=(a, b),
        side_a_points=sa,
        side_b_points=sb,
        normal=normal,
        length_m=length_m,
        boundary_class=bclass,
        polarity=_legacy_to_polarity(rec),
    )


def _remap_polarity_frame_ids(
    world: World,
    old_to_new_ids: dict[int, list[int]],
    front_by_id: dict[int, object],
    plates_by_id: dict[int, object],
) -> None:
    """Remap legacy `front_id` entries in `collision_polarity_frame.masks` and `frame.polarity`,
    dropping the frame if any active ID is unmappable (#1261)."""
    from scipy.spatial import cKDTree

    frame = getattr(world, "collision_polarity_frame", None)
    masks = getattr(frame, "masks", None)
    if frame is None or not isinstance(masks, dict):
        return
    for mask in masks.values():
        fids = np.asarray(mask.front_id, dtype=np.int64)
        pos = np.unique(fids[fids >= 0])
        if len(pos) and not all(old_to_new_ids.get(int(oid)) for oid in pos):
            world.collision_polarity_frame = None
            return
    frame_polarity = getattr(frame, "polarity", None) or {}
    if not all(old_to_new_ids.get(int(oid)) for oid in frame_polarity):
        world.collision_polarity_frame = None
        return

    for pid, mask in masks.items():
        orig = np.asarray(mask.front_id, dtype=np.int64)
        fids = orig.copy()
        plate = plates_by_id.get(int(pid))
        key_to_local = None
        for oid in np.unique(orig[orig >= 0]):
            targets = old_to_new_ids[int(oid)]
            rows = np.flatnonzero(orig == oid)
            if len(targets) == 1 or plate is None:
                fids[rows] = targets[0]
                continue
            if key_to_local is None:
                local_xyz = plate.surface_nodes().local_xyz
                key_to_local = dict(zip(plate.cell_keys.tolist(), local_xyz))
            pts = []
            valid_rows = []
            for r in rows:
                xyz = key_to_local.get(int(mask.node_keys[r]))
                if xyz is not None:
                    pts.append(xyz)
                    valid_rows.append(r)
                else:
                    fids[r] = targets[0]
            if pts:
                target_pts = []
                target_fids = []
                for tfid in targets:
                    tf = front_by_id.get(tfid)
                    if tf is None:
                        continue
                    spts = tf.side_a_points if int(pid) == tf.plate_ids[0] else tf.side_b_points
                    if len(spts):
                        target_pts.append(spts)
                        target_fids.append(np.full(len(spts), tfid, dtype=np.int64))
                if target_pts:
                    _, nearest = cKDTree(np.concatenate(target_pts)).query(np.asarray(pts))
                    owner_fid = np.concatenate(target_fids)
                    fids[np.asarray(valid_rows, dtype=np.int64)] = owner_fid[nearest]
                else:
                    fids[np.asarray(valid_rows, dtype=np.int64)] = targets[0]
        mask.front_id = fids

    new_polarity: dict[int, tuple[int, int]] = {}
    for oid, (lower_id, upper_id) in frame_polarity.items():
        for new_fid in old_to_new_ids[int(oid)]:
            f = front_by_id.get(new_fid)
            if f is not None and f.polarity is not None:
                plower = int(f.polarity.lower_plate_id)
                a, b = f.plate_ids
                new_polarity[new_fid] = (plower, b if plower == a else a)
            else:
                new_polarity[new_fid] = (int(lower_id), int(upper_id))
    frame.polarity = new_polarity


def _migrate_legacy_collision_fronts(world: World) -> None:
    """Migrate retired `World.collision_fronts` records onto unified `ContactFront.polarity` (#1261)."""
    legacy = world.__dict__.pop("collision_fronts", None)
    world.__dict__.pop("next_collision_front_id", None)
    if not legacy:
        return

    from . import collision_polarity, contact_fronts
    from .elevation_lines import line_spacing_rad

    if not getattr(world, "contact_fronts", None):
        contact_fronts.initialize_fronts(world)
    world.next_contact_front_id = max(
        int(getattr(world, "next_contact_front_id", 1)),
        max((f.front_id for f in world.contact_fronts), default=0) + 1,
    )

    plates_by_id = {p.plate_id: p for p in world.plates if p.node_count() > 0}
    spacing_rad = line_spacing_rad(world.node_density)
    tol_rad = collision_polarity.FRONT_MATCH_SPACINGS * spacing_rad

    legacy_by_pair: dict[tuple[int, int], list] = {}
    for rec in legacy:
        pair = tuple(sorted(int(pid) for pid in rec.plate_ids))
        legacy_by_pair.setdefault(pair, []).append(rec)

    old_to_new_ids: dict[int, list[int]] = {}
    matched_legacy_ids: set[int] = set()
    migrated: list = []

    for front in world.contact_fronts:
        pair = tuple(sorted(front.plate_ids))
        a, b = pair
        candidates = legacy_by_pair.get(pair, [])
        matches = (
            [r for r in candidates if _legacy_matches_front(front, r, tol_rad)]
            if (a in plates_by_id and b in plates_by_id and candidates)
            else []
        )
        if not matches:
            migrated.append(front)
            continue
        for rec in matches:
            matched_legacy_ids.add(int(rec.front_id))
        distinct_lowers = {int(r.lower_plate_id) for r in matches}
        if len(distinct_lowers) == 1:
            oldest = min(matches, key=lambda r: (r.established_years, r.front_id))
            front.polarity = _legacy_to_polarity(oldest)
            for rec in matches:
                targets = old_to_new_ids.setdefault(int(rec.front_id), [])
                if int(front.front_id) not in targets:
                    targets.append(int(front.front_id))
            migrated.append(front)
        else:
            migrated.extend(
                _split_front_by_legacy_records(world, front, matches, plates_by_id, spacing_rad, old_to_new_ids)
            )

    for rec in legacy:
        if int(rec.front_id) in matched_legacy_ids:
            continue
        front = _materialize_legacy_front(world, rec, plates_by_id, spacing_rad)
        if front is not None:
            old_to_new_ids.setdefault(int(rec.front_id), []).append(int(front.front_id))
            migrated.append(front)

    front_by_id = {int(f.front_id): f for f in migrated}
    for front in migrated:
        if front.polarity is not None and front.polarity.parent_id is not None:
            targets = old_to_new_ids.get(int(front.polarity.parent_id))
            front.polarity.parent_id = targets[0] if targets else None

    world.contact_fronts = migrated
    world.next_contact_front_id = max((f.front_id for f in migrated), default=0) + 1
    _remap_polarity_frame_ids(world, old_to_new_ids, front_by_id, plates_by_id)


def _drop_retired_state(world: World) -> None:
    """Discard fields that the current step no longer reads (#251, #991, #1109)."""
    world.atmosphere_cfd_state = None
    world.__dict__.pop("corner_notch_log", None)
    world.__dict__.pop("gap_fill_algorithm", None)
    ice = getattr(getattr(world, "hydrology_cache", None), "ice", None)
    ledger = getattr(ice, "ledger", None)
    if ledger is not None:
        for name in npz_save._RETIRED_ICE_LEDGER_FIELDS:
            vars(ledger).pop(name, None)


def _backfill_water_budget(world: World) -> None:
    """Eustatic sea level (eustasy.py): a save written before this existed has a fixed
    sea_level_m and no water budget -- snapshot the budget from that save's own hypsometry +
    sea level so loading it doesn't jump the shoreline, then let it be conserved onward.
    Saves from before issue #257 kept the budget as a summed water column over nominal-area
    nodes (`ocean_water_column_m`); that can't be converted exactly, so it is dropped and
    re-snapshotted in m^3 the same way. Runs after any conversion, which snapshots the budget
    against the converted hypsometry itself."""
    world.__dict__.pop("ocean_water_column_m", None)
    if getattr(world, "ocean_water_volume_m3", None) is None:
        from .hydroclimate import eustasy

        eustasy.initialize_water_budget(world)
    # An old save's multiplier reference is its load-time budget, so multiplier 1.0 keeps
    # the loaded shoreline; new saves already carry the generation-time snapshot (RFC 0025 §3).
    if getattr(world, "reference_water_volume_m3", None) is None:
        world.reference_water_volume_m3 = world.ocean_water_volume_m3


def _drop_derived_caches(world: World) -> None:
    """Clear every plate's lazily-rebuilt geometry caches (bounding polygon, k-d trees,
    adjacency). These are pure functions of a plate's current cells + frame, so a stale one
    from an older app version would otherwise be trusted as-is on load. Cheap: each rebuilds
    on first use after this."""
    for plate in world.plates:
        plate._reset_caches()
    # The render path's cached node-cloud k-d tree and its positions-only sibling shared with
    # climate.py (see World.node_kdtree_cache/node_position_tree_cache) -- both pure functions
    # of the just-invalidated plate geometry, rebuilt on first use after load.
    world.node_kdtree_cache = None
    world.node_position_tree_cache = None
    # "healpix" node_cloud_resample_mode's own caches -- same rationale, see their own
    # docstrings on World. node_healpix_grid_cache is kept (it's a pure function of node
    # *count*, not the just-invalidated geometry) rather than dropped alongside the others.
    world.node_healpix_index_cache = None
    world.node_kdtree_relief_cache = None
    world.node_hillshade_cache = None
    world.water_inventory_readout_cache = None
    world.slab_step = None
    world.slab_solve_cache = None
    world.slab_flow_snapshot = None
    for front in getattr(world, "contact_fronts", ()):
        front.l_bar_solve_a_m = 0.0
        front.l_bar_solve_b_m = 0.0
