import copy
import io
import json
import math
import pickle
import zipfile

import numpy as np
import pytest
from app import legacy_conversion, persistence, planet, sparse_quad_patch
from app.collision_polarity import PlateCollisionMasks, PolarityFrame
from app.hydroclimate import atmosphere_cfd, atmosphere_cfd_solver, biomes, climate, hydrology, ice_sheet
from app.elevation_lines import line_spacing_rad
from app.world import World, generate_world, step_world

from .conftest import climate_enabled
from .legacy_lines import LegacyRowLookup, line_world_like, retired_class_names


@pytest.fixture(scope="module")
def make_save_world():
    # Migrations delete fields and mutate plates. Share generation, never the input to a save (#1337).
    with climate_enabled(False):
        template = generate_world(seed=3, num_plates=4)

    def fresh_world():
        return copy.deepcopy(template)

    return fresh_world


def _slab_world_factory(**slab_options):
    # Migrations remove fields and advance the simulation. Only share the initial build (#1364).
    with climate_enabled(False):
        template = generate_world(
            seed=42, num_plates=4, node_density=0.5, climate_density=0.5, fluid_density=0.5,
            slab_f_seed=0.0, **slab_options,
        )

    def fresh_world():
        return copy.deepcopy(template)

    return fresh_world


@pytest.fixture(scope="module")
def make_slab_world():
    return _slab_world_factory()


@pytest.fixture(scope="module")
def make_legacy_slab_world():
    return _slab_world_factory(slab_memory=False, slab_flow_enabled=False)


def _line_world(world):
    """A line-backed world, as a save from before #251 holds."""
    return line_world_like(world, line_spacing_rad(1.0))


def _line_pickle(payload) -> bytes:
    """`payload` pickled the way a build that still had the line classes pickled it."""
    with retired_class_names():
        return pickle.dumps(payload)


def test_manifest_name_round_trips_and_defaults_to_none():
    # #652: File > Save stamps the record name into the v5 manifest; a save
    # written without one (checkpoints, old saves) reports None.
    world = generate_world(
        seed=42, num_plates=4, node_density=0.5, climate_density=0.5, fluid_density=0.5, slab_f_seed=0.0,
    )
    assert persistence.load_world_name(persistence.save_world_bytes(world, name="Epsilon Andretti b")) == "Epsilon Andretti b"
    assert persistence.load_world_name(persistence.save_world_bytes(world)) is None
    assert persistence.load_world_name(b"definitely not a saved world") is None


def test_round_trip_preserves_a_freshly_generated_world():
    world = generate_world(seed=42, num_plates=6)
    data = persistence.save_world_bytes(world)
    loaded = persistence.load_world_bytes(data)

    assert loaded is not world
    assert loaded.seed == world.seed
    assert loaded.elapsed_years == world.elapsed_years
    assert len(loaded.plates) == len(world.plates)
    for original_plate, loaded_plate in zip(world.plates, loaded.plates):
        assert loaded_plate.plate_id == original_plate.plate_id
        assert loaded_plate.crust_type == original_plate.crust_type
        assert np.allclose(loaded_plate.frame, original_plate.frame)
        assert np.array_equal(loaded_plate.cell_keys, original_plate.cell_keys)
        assert np.array_equal(loaded_plate.collect("elevation"), original_plate.collect("elevation"))


def test_ocean_nside_round_trips_and_old_saves_default_to_16():
    world = World(seed=1, plates=[], ocean_nside=32)
    loaded = persistence.load_world_bytes(persistence.save_world_bytes(world))
    assert loaded.ocean_nside == 32

    old = World(seed=1, plates=[])
    old.__dict__.pop("ocean_nside")
    assert persistence.load_world_bytes(persistence.save_world_bytes(old)).ocean_nside == 16


def test_load_world_file_matches_load_world_bytes(tmp_path):
    # The upload route spools large saves to disk instead of holding the whole body in RAM
    # (#648): loading from a file object must give the same world as loading from bytes.
    world = generate_world(seed=3, num_plates=4, node_density=0.5, climate_density=0.5, fluid_density=0.5)
    path = tmp_path / "world.mbworld"
    data = persistence.save_world_bytes(world)
    path.write_bytes(data)
    with open(path, "rb") as handle:
        loaded = persistence.load_world_file(handle)
    assert loaded.seed == world.seed
    assert loaded.elapsed_years == world.elapsed_years
    assert len(loaded.plates) == len(world.plates)
    assert np.array_equal(loaded.plates[0].collect("elevation"), world.plates[0].collect("elevation"))
    # Compare the serialized members, not the whole ZIP archive: ZIP headers carry
    # modification times at two-second resolution, so equivalent saves can differ if
    # they straddle a timestamp tick. A save/load round trip is not byte-stable in
    # general -- backfills normalize older state on the way in -- so compare the two
    # load paths against each other, not against the pre-save world.
    file_archive = zipfile.ZipFile(io.BytesIO(persistence.save_world_bytes(loaded)))
    bytes_archive = zipfile.ZipFile(
        io.BytesIO(persistence.save_world_bytes(persistence.load_world_bytes(data)))
    )
    with file_archive, bytes_archive:
        assert file_archive.namelist() == bytes_archive.namelist()
        assert [file_archive.read(name) for name in file_archive.namelist()] == [
            bytes_archive.read(name) for name in bytes_archive.namelist()
        ]


@pytest.mark.usefixtures("climate_on")
def test_round_trip_keeps_step_read_caches():
    # v5 saves (#596) keep every cache the next step reads before refreshing it -- the
    # H9 gate requires a post-load step to land on identical authoritative state. Only
    # the erosion cache (overwritten whole by every erosion call) and derived scratch
    # are dropped.
    world = generate_world(seed=7, num_plates=6)
    step_world(world, 5_000_000)
    step_world(world, 5_000_000)
    assert world.climate_cache is not None and world.hydrology_cache is not None

    loaded = persistence.load_world_bytes(persistence.save_world_bytes(world))

    assert loaded.elapsed_years == world.elapsed_years
    assert loaded.steps_taken == world.steps_taken == 2
    assert loaded.collision_progress == world.collision_progress
    assert loaded.events == world.events
    assert loaded.hydrology_cache_step == world.hydrology_cache_step == 2
    assert loaded.hydrology_cache is not None
    np.testing.assert_array_equal(loaded.hydrology_cache.elevation, world.hydrology_cache.elevation)
    assert loaded.climate_cache is not None
    np.testing.assert_array_equal(loaded.climate_cache.precipitation_mm, world.climate_cache.precipitation_mm)
    assert loaded.atmosphere_cfd_state is None
    assert loaded.erosion_cache is None
    assert loaded.land_kdtree_cache is None


@pytest.mark.usefixtures("climate_on")
def test_pickled_climate_reclassifies_saved_polar_ocean_without_changing_forcing():
    world = World(seed=0)
    fields = climate.compute_climate(world, height=12, width=24)
    climate.publish_climate(world, fields)
    expected_biomes = fields.biome_ids.copy()
    fields.biome_ids[fields.biome_ids == biomes.POLAR_SEA_ICE] = biomes.pelagic_index("Polar Ocean")
    assert np.any(expected_biomes != fields.biome_ids)
    payload = {"format": persistence.SAVE_FORMAT, "version": 4, "surface": "empty", "world": world}

    loaded = persistence.load_world_bytes(pickle.dumps(payload)).climate_cache

    np.testing.assert_array_equal(loaded.biome_ids, expected_biomes)
    np.testing.assert_array_equal(loaded.ocean_temperature_c, fields.ocean_temperature_c)
    np.testing.assert_array_equal(loaded.precipitation_mm, fields.precipitation_mm)


@pytest.mark.parametrize("version", [4, 5], ids=["pickle", "npz"])
def test_saved_ice_ledgers_drop_retired_frozen_water_fields(version):
    world = World(seed=0, plates=[])
    empty = np.zeros(0)
    cache = hydrology.compute_hydrology(world, empty, empty, years=0.0)
    ledger = ice_sheet.IceLedger(opening_m3=5.0, accumulation_m3=2.0, closing_m3=7.0)
    cache.ice = ice_sheet.IceStep(empty, empty, empty.astype(bool), empty, empty, empty, ledger)
    world.hydrology_cache = cache
    retired = {"frozen_lake_m3": 0.0, "frozen_river_ice_m3": 0.0, "frozen_river_capped_m3": 0.0}

    if version == 4:
        vars(ledger).update(retired)
        del cache.ice.ice_release_depth_m, cache.ice.bare_snowmelt_depth_m, cache.ice.surface_melt_depth_m
        del cache.glacier_meltwater_ledger, cache.bare_snowmelt_ledger, cache.warm_thick_surface_melt_m3
        del cache.glacier_drainage
        data = pickle.dumps({"format": persistence.SAVE_FORMAT, "version": 4, "surface": "empty", "world": world})
    else:
        output = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(persistence.save_world_bytes(world))) as original, zipfile.ZipFile(output, "w") as save:
            manifest = json.loads(original.read("manifest.json"))
            ice_fields = manifest["world"]["hydrology_cache"]["fields"]["ice"]["fields"]
            ice_fields["ledger"]["fields"].update(retired)
            del ice_fields["ice_release_depth_m"], ice_fields["bare_snowmelt_depth_m"]
            del ice_fields["surface_melt_depth_m"]
            cache_fields = manifest["world"]["hydrology_cache"]["fields"]
            del cache_fields["glacier_meltwater_ledger"], cache_fields["bare_snowmelt_ledger"]
            del cache_fields["warm_thick_surface_melt_m3"]
            del cache_fields["glacier_drainage"]
            save.writestr("manifest.json", json.dumps(manifest))
            for name in original.namelist():
                if name != "manifest.json":
                    save.writestr(name, original.read(name))
        data = output.getvalue()

    loaded = persistence.load_world_bytes(data)
    restored = loaded.hydrology_cache.ice.ledger
    assert restored.closing_m3 == 7.0
    assert restored.residual_m3 == 0.0
    assert retired.keys().isdisjoint(vars(restored))
    assert loaded.hydrology_cache.ice.ice_release_depth_m is None
    assert loaded.hydrology_cache.ice.bare_snowmelt_depth_m is None
    assert loaded.hydrology_cache.ice.surface_melt_depth_m is None
    assert loaded.hydrology_cache.glacier_meltwater_ledger is None
    assert loaded.hydrology_cache.bare_snowmelt_ledger is None
    assert loaded.hydrology_cache.warm_thick_surface_melt_m3 is None
    assert loaded.hydrology_cache.glacier_drainage is None


def test_d8_diagnostics_survive_saved_hydrology_cache():
    world = World(seed=0, plates=[])
    empty = np.zeros(0)
    cache = hydrology.compute_hydrology(world, empty, empty, years=0.0)
    cache.glacier_meltwater_ledger = hydrology.MeltwaterSourceLedger(
        input_m3=10.0, lake_supply_m3=2.0, land_settlement_m3=1.0,
        ocean_export_m3=3.0, transit_loss_m3=1.0, river_storage_m3=3.0,
    )
    cache.glacier_drainage = hydrology.GlacierDrainageDiagnostics(2, 1, 5.0, 0.0)
    cache.bare_snowmelt_ledger = cache.glacier_meltwater_ledger
    cache.warm_thick_surface_melt_m3 = 4.0
    world.hydrology_cache = cache

    restored = persistence.load_world_bytes(persistence.save_world_bytes(world)).hydrology_cache

    assert restored.glacier_meltwater_ledger.residual_m3 == 0.0
    assert restored.bare_snowmelt_ledger.residual_m3 == 0.0
    assert restored.glacier_drainage.filled_pit_count == 2
    assert restored.glacier_drainage.filled_region_count == 1
    assert restored.warm_thick_surface_melt_m3 == 4.0


def test_loading_a_save_drops_pre_node_key_collision_polarity_frame():
    # Older saves can contain a polarity frame that torque reads before rebuilding the
    # collision prepass. Without stable per-node keys, those masks cannot be aligned safely.
    world = generate_world(seed=7, num_plates=4)
    mask = PlateCollisionMasks(
        lower=np.zeros(1, dtype=bool),
        upper=np.zeros(1, dtype=bool),
        front_id=np.full(1, -1, dtype=np.int32),
        node_keys=np.zeros(1, dtype=np.int64),
        continental=np.zeros(1, dtype=bool),
        retreat_eligible=np.zeros(1, dtype=bool),
        run_eligible=np.zeros(1, dtype=bool),
        retreatable=np.zeros(1, dtype=bool),
        override=np.zeros(1, dtype=bool),
    )
    del mask.node_keys  # reproduce a frame saved before #633 added stable cell keys
    world.collision_polarity_frame = PolarityFrame(0.0, {0: mask}, {})

    # Old pickle saves restore dataclass __dict__ directly and do not recreate new fields.
    data = pickle.dumps({"format": persistence.SAVE_FORMAT, "version": 2, "world": world})
    loaded = persistence.load_world_bytes(data)

    assert loaded.collision_polarity_frame is None


def test_loading_a_world_pickled_before_steps_taken_existed_defaults_to_zero(make_save_world):
    # World.steps_taken is a new field; a pickle from before it existed carries no such key.
    # A plain-int dataclass default is a class attribute, so the load still succeeds and
    # reads 0 -- see World.steps_taken's own comment.
    world = make_save_world()
    del world.__dict__["steps_taken"]

    loaded = persistence.load_world_bytes(persistence.save_world_bytes(world))
    assert loaded.steps_taken == 0


def test_loading_a_world_pickled_before_plumes_existed_defaults_plume_fields(make_save_world):
    # A save from before RFC 0007 carries no plume schedule, stream, or LIP counter.
    # The stream/schedule backfill to empty and the plain-int counter falls through
    # to the class attribute, so the world loads plume-free with zero events.
    world = make_save_world()
    del world.__dict__["mantle_plumes"]
    del world.__dict__["plume_stream"]
    del world.__dict__["plume_heads_emplaced"]
    # A genuine pre-plume plate carries no heat key at all, so pop it to exercise
    # the lazy-materialization path, not just a present-but-zero array.
    for plate in world.plates:
        plate._fields.pop("plume_heat_myr", None)

    loaded = persistence.load_world_bytes(persistence.save_world_bytes(world))
    assert loaded.mantle_plumes == []
    assert loaded.plume_stream == {}
    assert loaded.plume_heads_emplaced == 0
    assert np.all(loaded.plates[0].collect("plume_heat_myr") == 0.0)


def test_loading_a_world_pickled_before_removed_points_log_existed_defaults_to_empty(make_save_world):
    # World.removed_points_log is a `default_factory=list` field -- unlike a plain-default
    # field (steps_taken), pickle restores __dict__ directly and never calls __init__, so an
    # old save's __dict__ has no such key at all until persistence backfills it.
    world = make_save_world()
    del world.__dict__["removed_points_log"]

    loaded = persistence.load_world_bytes(persistence.save_world_bytes(world))
    assert loaded.removed_points_log == []


def test_round_trip_preserves_stats_history():
    # World.stats_history is what makes a save/load round trip keep the Stats panel's history
    # charts (see World.record_stats/GET /world/stats_history) -- generation records one
    # baseline entry, each step should add (at most) one more.
    world = generate_world(seed=11, num_plates=6)
    assert len(world.stats_history) == 1
    step_world(world, 5_000_000)
    step_world(world, 5_000_000)
    assert len(world.stats_history) == 3
    assert [s["elapsed_years"] for s in world.stats_history] == [0.0, 5_000_000.0, 10_000_000.0]

    loaded = persistence.load_world_bytes(persistence.save_world_bytes(world))
    assert loaded.stats_history == world.stats_history


def test_loading_a_world_pickled_before_stats_history_existed_defaults_to_empty(make_save_world):
    world = make_save_world()
    del world.__dict__["stats_history"]

    loaded = persistence.load_world_bytes(persistence.save_world_bytes(world))
    assert loaded.stats_history == []


def test_loading_a_world_pickled_before_gap_tracks_existed_defaults_to_empty(make_save_world):
    world = make_save_world()
    del world.__dict__["gap_tracks"]

    loaded = persistence.load_world_bytes(persistence.save_world_bytes(world))
    assert loaded.gap_tracks == []


def test_loading_a_world_pickled_before_pending_magma_parcels_existed_defaults_to_empty(make_save_world):
    world = make_save_world()
    del world.__dict__["pending_magma_parcels"]

    loaded = persistence.load_world_bytes(persistence.save_world_bytes(world))
    assert loaded.pending_magma_parcels == []


def test_loading_a_save_drops_the_retired_line_engine_state(make_save_world):
    # #251: saves from before the line surface was retired pickled the line engine's
    # corner-notch log and gap-fill choice; a loaded world, and so its next save, carries no
    # line state.
    world = make_save_world()
    world.__dict__["corner_notch_log"] = [{"plate_id": 0, "outcome": "claimed"}]
    world.__dict__["gap_fill_algorithm"] = "frontier"

    loaded = persistence.load_world_bytes(persistence.save_world_bytes(world))
    assert "corner_notch_log" not in loaded.__dict__
    assert "gap_fill_algorithm" not in loaded.__dict__


@pytest.mark.usefixtures("climate_on")
def test_legacy_pickle_discards_cfd_and_migrates_cached_humidity():
    world = generate_world(
        seed=3, num_plates=4, node_density=0.5, climate_density=0.5, fluid_density=0.5,
        cratons_first=False,
    )
    cache = climate.compute_climate(world, *climate.grid_dimensions(world.climate_density))
    climate.publish_climate(world, cache)
    precipitation = cache.precipitation_mm.copy()
    world.wind_model = "cfd"
    world.atmosphere_cfd_state = atmosphere_cfd_solver.init_atmosphere_cfd(world, cache)
    cache.__dict__["humidity"] = np.full_like(cache.__dict__.pop("humidity_g_kg"), 0.5)

    data = pickle.dumps({"format": persistence.SAVE_FORMAT, "version": 2, "world": world})
    loaded = persistence.load_world_bytes(data)
    assert loaded.wind_model == "cfd"
    assert loaded.atmosphere_cfd_state is None
    assert "humidity" not in vars(loaded.climate_cache)
    np.testing.assert_allclose(loaded.climate_cache.humidity_g_kg, 0.5 * climate.HUMIDITY_INDEX_G_KG)
    np.testing.assert_array_equal(loaded.climate_cache.precipitation_mm, precipitation)
    # The loaded world's climate views: test_render_image_legacy_cfd.py (#1184, #1342).

    step_world(loaded, 500_000)
    assert loaded.elapsed_years == 500_000
    assert loaded.atmosphere_cfd_state is None
    assert loaded.climate_cache.moisture_history is not None


def test_loading_a_save_with_the_old_water_column_budget_rebuilds_it_in_m3():
    # Issue #257: saves before the budget was area-weighted carry `ocean_water_column_m`
    # (summed metres over nominal-area nodes). Loading drops it and re-snapshots the budget
    # as a volume from the save's own hypsometry, so sea level stays put.
    world = generate_world(seed=3, num_plates=4, cratons_first=False)
    budget = world.ocean_water_volume_m3
    del world.__dict__["ocean_water_volume_m3"]
    world.__dict__["ocean_water_column_m"] = 1.0e7

    loaded = persistence.load_world_bytes(persistence.save_world_bytes(world))
    assert "ocean_water_column_m" not in loaded.__dict__
    assert loaded.ocean_water_volume_m3 == pytest.approx(budget, rel=1e-9)


def test_planet_reference_water_backfills_old_saves_and_preserves_existing_reference():
    world = World(seed=1)
    world.ocean_water_volume_m3 = 1.25e18
    world.sea_level_m = 12.0
    world.reference_water_volume_m3 = None
    loaded = persistence.load_world_bytes(persistence.save_world_bytes(world))
    assert loaded.reference_water_volume_m3 == pytest.approx(1.25e18)
    assert loaded.ocean_water_volume_m3 == pytest.approx(1.25e18)
    assert loaded.sea_level_m == 12.0
    assert loaded.water_inventory_multiplier == 1.0

    world.reference_water_volume_m3 = 2.5e18
    kept = persistence.load_world_bytes(persistence.save_world_bytes(world))
    assert kept.reference_water_volume_m3 == pytest.approx(2.5e18)

    world.reference_water_volume_m3 = 0.0
    world.ocean_water_volume_m3 = 0.0
    dry = persistence.load_world_bytes(persistence.save_world_bytes(world))
    assert dry.reference_water_volume_m3 == 0.0

    legacy = World(seed=1)
    legacy.ocean_water_volume_m3 = 3.0e18
    legacy.sea_level_m = 4.0
    legacy.__dict__.pop("reference_water_volume_m3", None)
    pickle_data = pickle.dumps({"format": persistence.SAVE_FORMAT, "version": 2, "world": legacy})
    legacy_loaded = persistence.load_world_bytes(pickle_data)
    assert legacy_loaded.reference_water_volume_m3 == pytest.approx(3.0e18)
    assert legacy_loaded.ocean_water_volume_m3 == pytest.approx(3.0e18)
    assert legacy_loaded.sea_level_m == 4.0


def test_legacy_pickle_keeps_non_earth_moons_and_independent_wobble():
    world = World(seed=5, moon_count=3, moon_size_earth_moons=1.2,
                  obliquity_wobble_deg=4, elapsed_years=10250)
    del world.moon_distance_km, world.moon_wobble_coupling
    payload = pickle.dumps({
        "format": persistence.SAVE_FORMAT, "version": 4, "surface": persistence.world_surface(world), "world": world,
    })
    loaded = persistence.load_world_bytes(payload)
    assert loaded.moon_distance_km == 384400
    assert loaded.moon_wobble_coupling == 0
    assert planet.tidal_index(loaded) == 3 * 1.2**3
    assert planet.effective_axial_tilt_deg(loaded) == loaded.axial_tilt_deg + 4


def test_old_v5_manifest_without_planet_fields_loads_with_defaults_and_water_backfill():
    world = World(seed=1, moon_size_earth_moons=1.5, obliquity_wobble_deg=4, elapsed_years=10250)
    world.ocean_water_volume_m3 = 4.0e18
    world.sea_level_m = 7.0
    world.reference_water_volume_m3 = None
    output = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(persistence.save_world_bytes(world))) as zin, zipfile.ZipFile(output, "w") as zout:
        manifest = json.loads(zin.read("manifest.json"))
        for key in ("reference_water_volume_m3", "greenhouse_optical_depth", "day_length_hours", "moon_count",
                    "moon_distance_km", "moon_wobble_coupling"):
            manifest["world"].pop(key, None)
        zout.writestr("manifest.json", json.dumps(manifest))
        for item in zin.infolist():
            if item.filename != "manifest.json":
                zout.writestr(item, zin.read(item.filename))
    loaded = persistence.load_world_bytes(output.getvalue())
    assert loaded.reference_water_volume_m3 == pytest.approx(4.0e18)
    assert loaded.greenhouse_optical_depth == 0.62
    assert loaded.day_length_hours == 23.9345
    assert loaded.moon_count == 1
    assert loaded.moon_distance_km == 384400
    assert loaded.moon_wobble_coupling == 0
    assert planet.tidal_index(loaded) == 1.5**3
    assert planet.effective_axial_tilt_deg(loaded) == loaded.axial_tilt_deg + 4


@pytest.mark.parametrize(
    ("field", "raw", "expected"),
    [
        ("eccentricity", float("nan"), 0.0),
        ("eccentricity", -0.2, 0.0),
        ("eccentricity", 0.5, 0.2),
        ("eccentricity", 10**400, 0.2),
        ("eccentricity", -10**400, 0.0),
        ("perihelion_longitude_deg", float("nan"), 0.0),
        ("perihelion_longitude_deg", -15.0, 0.0),
        ("perihelion_longitude_deg", 420.0, 360.0),
        ("perihelion_longitude_deg", 10**400, 360.0),
        ("perihelion_longitude_deg", -10**400, 0.0),
        ("moon_count", 2.6, 3),
    ],
)
def test_v5_load_clamps_out_of_range_and_overflowing_orbit_fields(field, raw, expected):
    world = World(seed=1)
    setattr(world, field, raw)
    loaded = persistence.load_world_bytes(persistence.save_world_bytes(world))
    assert getattr(loaded, field) == expected
    if field == "moon_count":
        assert isinstance(loaded.moon_count, int)


def test_loading_a_line_save_whose_lines_predate_elev_change_reason_still_steps():
    # A line pickled before the elev_change_reason field existed has no _elev_change_reason
    # backing attr (pickle restores __dict__, never calls __init__). Conversion reads it as
    # its registry default, so load + step still work.
    world = _line_world(generate_world(seed=4, num_plates=6, node_density=1.0))
    for plate in world.plates:
        for line in plate.lines:
            line.__dict__.pop("_elev_change_reason", None)

    loaded = persistence.load_world_bytes(_line_pickle(world))
    for plate in loaded.plates:
        assert np.all(plate.collect("elev_change_reason") == 0.0)
    step_world(loaded, years=1_000_000)  # must not raise


def test_loading_garbage_bytes_raises_a_corrupt_save_error():
    with pytest.raises(persistence.CorruptSaveError, match="not a readable mantle-bloom save"):
        persistence.load_world_bytes(b"not a pickle at all")


def test_loading_a_truncated_save_raises_a_corrupt_save_error(make_save_world):
    data = persistence.save_world_bytes(make_save_world())
    with pytest.raises(persistence.CorruptSaveError):
        persistence.load_world_bytes(data[: len(data) // 2])


def test_loading_a_pickle_of_the_wrong_type_raises():
    with pytest.raises(persistence.CorruptSaveError, match="expected a World"):
        persistence.load_world_bytes(pickle.dumps(42))


def test_loading_another_programs_envelope_raises():
    with pytest.raises(persistence.CorruptSaveError, match="not a mantle-bloom save"):
        persistence.load_world_bytes(pickle.dumps({"format": "something-else", "version": 1, "world": None}))


def test_saves_carry_a_format_version_envelope(make_save_world):
    world = make_save_world()
    manifest = json.loads(zipfile.ZipFile(io.BytesIO(persistence.save_world_bytes(world))).read("manifest.json"))

    assert manifest["format"] == persistence.SAVE_FORMAT
    assert manifest["version"] == persistence.SAVE_FORMAT_VERSION


def test_old_hydroclimate_pickle_module_paths_resolve_to_moved_classes():
    from app import legacy_conversion
    from app.hydroclimate.climate import ClimateFields

    unpickler = legacy_conversion.legacy_unpickler(b"")
    assert unpickler.find_class("app.climate", "ClimateFields") is ClimateFields
    assert unpickler.find_class("app.atmosphere_cfd", "AtmosphereCFDState") is atmosphere_cfd.AtmosphereCFDState
    assert unpickler.find_class("app.hydroclimate.atmosphere_cfd", "AtmosphereCFDState") is atmosphere_cfd.AtmosphereCFDState
    assert atmosphere_cfd.AtmosphereCFDState.__module__ == "app.hydroclimate.atmosphere_cfd"


def test_loading_a_version_1_bare_world_pickle_still_works(make_save_world):
    world = make_save_world()

    loaded = persistence.load_world_bytes(pickle.dumps(world))
    assert loaded.seed == world.seed
    assert len(loaded.plates) == len(world.plates)


def test_loading_a_save_from_a_newer_format_version_raises():
    # The version gate must reject the envelope before inspecting its payload (#1337).
    data = pickle.dumps({"format": persistence.SAVE_FORMAT, "version": persistence.SAVE_FORMAT_VERSION + 1, "world": None})

    with pytest.raises(ValueError, match="format version"):
        persistence.load_world_bytes(data)


def test_loading_a_version_2_envelope_without_a_surface_still_works(make_save_world):
    world = make_save_world()
    loaded = persistence.load_world_bytes(pickle.dumps({"format": persistence.SAVE_FORMAT, "version": 2, "world": world}))
    assert len(loaded.plates) == len(world.plates)


@pytest.mark.parametrize("version", [0, 1, True, "3", None, 3.0])
def test_loading_an_envelope_with_an_invalid_version_raises(version):
    data = pickle.dumps({"format": persistence.SAVE_FORMAT, "version": version, "surface": "lines", "world": None})
    with pytest.raises(persistence.UnsupportedSaveVersionError):
        persistence.load_world_bytes(data)


def test_saves_declare_their_surface_and_the_loader_checks_it(make_save_world):
    lines = _line_world(make_save_world())
    quad = make_save_world()
    manifest = json.loads(zipfile.ZipFile(io.BytesIO(persistence.save_world_bytes(quad))).read("manifest.json"))
    assert manifest["surface"] == "quad"

    lying = _line_pickle({"format": persistence.SAVE_FORMAT, "version": 3, "surface": "quad", "world": lines})
    with pytest.raises(persistence.CorruptSaveError, match="declares a 'quad' world"):
        persistence.load_world_bytes(lying)
    unknown = _line_pickle({"format": persistence.SAVE_FORMAT, "version": 3, "surface": "hexes", "world": lines})
    with pytest.raises(persistence.CorruptSaveError, match="unknown surface"):
        persistence.load_world_bytes(unknown)


def test_a_world_mixing_line_and_quad_plates_is_refused(make_save_world):
    lines = _line_world(make_save_world())
    quad = make_save_world()
    lines.plates.append(quad.plates[0])
    with pytest.raises(persistence.CorruptSaveError, match="mixes"):
        persistence.save_world_bytes(lines)
    with pytest.raises(persistence.CorruptSaveError, match="mixes"):
        persistence.load_world_bytes(_line_pickle({"format": persistence.SAVE_FORMAT, "version": 2, "world": lines}))


def test_a_quad_plate_from_a_newer_build_makes_the_save_unsupported(monkeypatch, make_save_world):
    from app import sparse_quad_patch

    world = make_save_world()
    monkeypatch.setattr(sparse_quad_patch, "QUAD_SURFACE_FORMAT_VERSION", sparse_quad_patch.QUAD_SURFACE_FORMAT_VERSION + 1)
    data = persistence.save_world_bytes(world)
    monkeypatch.undo()
    with pytest.raises(persistence.UnsupportedSaveVersionError, match="sparse quad surface format version"):
        persistence.load_world_bytes(data)


def test_a_line_save_converts_to_quads_on_load(make_save_world):
    world = _line_world(make_save_world())
    data = _line_pickle(world)  # a version 1 save, like every save written before #228

    converted = persistence.load_world_bytes(data)
    assert persistence.world_surface(converted) == "quad"
    assert converted.surface_conversion["from"] == "lines"
    assert converted.ocean_water_volume_m3 is not None
    assert converted.sea_level_m == world.sea_level_m
    # The conversion summary rides along through later saves; a quad save never converts.
    again = persistence.load_world_bytes(persistence.save_world_bytes(converted))
    assert again.surface_conversion == converted.surface_conversion
    assert persistence.load_world_bytes(persistence.save_world_bytes(make_save_world())).surface_conversion is None


def test_a_line_save_holding_a_cached_row_lookup_converts_on_load(make_save_world):
    # A line plate whose containment fast path had run pickled its `_RowLookup` cache, a
    # class #251 deleted; 20 of the 51 real saves #248 inventoried hold one.
    world = _line_world(make_save_world())
    for plate in world.plates:
        plate._row_lookup_cache = LegacyRowLookup([line.phi for line in plate.lines])

    converted = persistence.load_world_bytes(_line_pickle(world))
    assert persistence.world_surface(converted) == "quad"
    assert len(converted.plates) == len(world.plates)


def test_a_line_save_the_converter_refuses_is_a_corrupt_save(make_save_world):
    world = _line_world(make_save_world())
    world.plates[0].lines[0].__dict__["_future_field"] = np.zeros(len(world.plates[0].lines[0]))
    with pytest.raises(persistence.CorruptSaveError, match="_future_field"):
        persistence.load_world_bytes(_line_pickle(world))


def _quad_v1_save(world, age_steps, monkeypatch) -> bytes:
    """`world` saved by a build from before #358, whose quad plates counted age in steps."""
    for plate in world.plates:
        del plate.__dict__["_age_years"]
        plate.__dict__["_age_steps"] = age_steps
    monkeypatch.setattr(sparse_quad_patch, "QUAD_SURFACE_FORMAT_VERSION", 1)
    data = persistence.save_world_bytes(world)
    monkeypatch.undo()
    return data


def test_a_quad_plate_age_in_steps_loads_as_years_at_the_worlds_step_length(monkeypatch, make_save_world):
    world = make_save_world()
    world.elapsed_years, world.steps_taken = 3_000_000.0, 10

    loaded = persistence.load_world_bytes(_quad_v1_save(world, 4, monkeypatch))
    assert [p.age_years for p in loaded.plates] == [1_200_000.0] * len(world.plates)
    assert all("_age_steps" not in p.__dict__ for p in loaded.plates)
    resaved = persistence.load_world_bytes(persistence.save_world_bytes(loaded))
    assert [p.age_years for p in resaved.plates] == [1_200_000.0] * len(world.plates)


def test_a_step_age_without_a_step_count_assumes_the_fallback_step_capped_at_world_age(monkeypatch, make_save_world):
    """A save from before `steps_taken` existed reads 0 steps, so its step length is unknown."""
    world = make_save_world()
    world.elapsed_years, world.steps_taken = 1_000_000.0, 0
    loaded = persistence.load_world_bytes(_quad_v1_save(world, 4, monkeypatch))
    assert loaded.plates[0].age_years == 4 * legacy_conversion.FALLBACK_YEARS_PER_STEP

    world = make_save_world()
    world.elapsed_years, world.steps_taken = 1_000_000.0, 0
    loaded = persistence.load_world_bytes(_quad_v1_save(world, 500, monkeypatch))
    assert loaded.plates[0].age_years == 1_000_000.0


@pytest.mark.parametrize("age_steps", [-1, 2.5, None])
def test_an_invalid_step_age_in_an_old_quad_save_is_refused(age_steps, monkeypatch, make_save_world):
    world = make_save_world()
    with pytest.raises(persistence.CorruptSaveError, match="age"):
        persistence.load_world_bytes(_quad_v1_save(world, age_steps, monkeypatch))


def test_an_old_quad_plate_with_no_age_is_refused(monkeypatch, make_save_world):
    world = make_save_world()
    for plate in world.plates:
        del plate.__dict__["_age_years"]
    monkeypatch.setattr(sparse_quad_patch, "QUAD_SURFACE_FORMAT_VERSION", 1)
    data = persistence.save_world_bytes(world)
    monkeypatch.undo()
    with pytest.raises(persistence.CorruptSaveError, match="no age"):
        persistence.load_world_bytes(data)


def test_a_line_save_converts_plate_age_from_steps_to_years(make_save_world):
    world = _line_world(make_save_world())
    world.elapsed_years, world.steps_taken = 2_000_000.0, 20
    for plate in world.plates:
        plate.__dict__["_age_steps"] = 7

    loaded = persistence.load_world_bytes(_line_pickle(world))
    assert [p.age_years for p in loaded.plates] == [700_000.0] * len(loaded.plates)


def test_a_save_from_before_belt_marks_loads_with_no_belts_and_unchanged_cratons():
    """RFC 0009: a save without the `belt_formed_years` array loads with the "never" default
    everywhere and its cratons as they were; belts come only from later collisions and rifts."""
    from app.surface_fields import BELT_UNMARKED_YEARS

    world = generate_world(5, node_density=0.25)
    assert any(np.any(p.collect("craton_crust_m") > 0.0) for p in world.plates)
    for plate in world.plates:
        plate._fields.pop("belt_formed_years", None)

    loaded = persistence.load_world_bytes(persistence.save_world_bytes(world))

    for old, new in zip(world.plates, loaded.plates):
        assert np.all(new.collect("belt_formed_years") == BELT_UNMARKED_YEARS)
        np.testing.assert_array_equal(new.collect("craton_crust_m"), old.collect("craton_crust_m"))
        np.testing.assert_array_equal(new.collect("craton_formed_years"), old.collect("craton_formed_years"))


def test_volcano_marker_round_trips_and_absent_field_v5_defaults_false():
    """Issue #1316: v5 saves persist `volcano_marker`, and pre-marker saves missing the
    field on every plate load with False defaults and unchanged `is_volcano`."""
    world = generate_world(5, node_density=0.25)
    for plate in world.plates:
        plate._fields.pop("volcano_marker", None)
    raw_absent = persistence.save_world_bytes(world)
    import io
    import json
    import zipfile
    with zipfile.ZipFile(io.BytesIO(raw_absent)) as zf:
        manifest = json.loads(zf.read("manifest.json"))
    for p_meta in manifest["plates"]:
        assert "volcano_marker" not in dict(p_meta["_fields"]["__dict__"])
    absent = persistence.load_world_bytes(raw_absent)
    for old, new in zip(world.plates, absent.plates):
        assert not np.any(new.collect("volcano_marker"))
        np.testing.assert_array_equal(new.collect("is_volcano"), old.collect("is_volcano"))

    plate0 = world.plates[0]
    marker = np.zeros(plate0.node_count(), dtype=bool)
    marker[0] = True
    plate0.set_fields_on_plate(volcano_marker=marker)
    loaded = persistence.load_world_bytes(persistence.save_world_bytes(world))
    np.testing.assert_array_equal(loaded.plates[0].collect("volcano_marker"), marker)


def test_save_kind_sniffs_v5_and_pickle():
    world = generate_world(seed=42, num_plates=2, node_density=0.5)

    assert persistence.save_kind(persistence.save_world_bytes(world)) == "v5"
    assert persistence.save_kind(persistence.save_exact_bytes(world)) == "v5"
    assert persistence.save_kind(persistence.save_compact_bytes(world)) == "v5"
    assert persistence.save_kind(pickle.dumps({"format": persistence.SAVE_FORMAT, "version": 2, "world": world})) == "pickle"
    assert persistence.save_kind(pickle.dumps(world)) == "pickle"
    # Kind is a content sniff, not a validity check: garbage sniffs as pickle and
    # only `load_world_bytes` decides whether bytes actually load.
    assert persistence.save_kind(b"not a save at all") == "pickle"
    with pytest.raises(persistence.CorruptSaveError):
        persistence.load_world_bytes(b"not a save at all")


def test_save_without_glacier_water_account_loads_unopened_and_new_saves_round_trip(make_slab_world):
    # RFC 0016 / #732: an old save simply lacks the scalar, and the first interval opens it.
    world = make_slab_world()
    world.__dict__.pop("glacier_water_account_m3", None)
    old = persistence.load_world_bytes(pickle.dumps(world))
    assert old.glacier_water_account_m3 is None
    world.glacier_water_account_m3 = 1.5e20
    assert persistence.load_world_bytes(persistence.save_world_bytes(world)).glacier_water_account_m3 == 1.5e20


def test_legacy_save_without_slab_memory_loads_with_defaults(make_legacy_slab_world):
    from app import slabs

    world = make_legacy_slab_world()
    for attr in (
        "contact_fronts", "slab_ribbons", "slab_inventory", "slab_ledger",
        "warmup_centres", "slab_memory", "slab_diagnostics", "slab_phase",
        "slab_pull_enabled", "slab_couplings_enabled", "slab_flow_enabled",
        "slab_attached_flow", "next_contact_front_id", "slab_step",
    ):
        world.__dict__.pop(attr, None)
    loaded = persistence.load_world_bytes(pickle.dumps(world))
    assert loaded.slab_memory is False
    assert loaded.slab_pull_enabled is False
    assert loaded.slab_couplings_enabled is False
    assert loaded.slab_flow_enabled is False
    assert loaded.slab_phase == 0
    assert loaded.slab_attached_flow == "split"
    assert loaded.next_contact_front_id == 0
    assert loaded.contact_fronts == []
    assert isinstance(loaded.slab_ribbons, slabs.SlabRibbon) and len(loaded.slab_ribbons) == 0
    assert isinstance(loaded.slab_inventory, slabs.SlabInventory) and len(loaded.slab_inventory) == 0
    assert isinstance(loaded.slab_ledger, slabs.SlabLedger)
    assert loaded.warmup_centres == []


def test_populated_legacy_v5_save_backfills_ribbon_and_front_columns(make_legacy_slab_world):
    from app import slabs

    world = make_legacy_slab_world()
    world.slab_diagnostics = True
    world.slab_phase = 0  # Simulate Stage 0 slab_diagnostics save written at phase 0.
    world.simulate_climate_biomes = False
    step_world(world, 1_000_000.0)
    step_world(world, 1_000_000.0)
    assert len(world.slab_ribbons) > 0
    assert len(world.contact_fronts) > 0

    raw = persistence.save_world_bytes(world)
    buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw), "r") as zin, zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zout:
        manifest = json.loads(zin.read("manifest.json"))
        rib_fields = manifest["world"]["slab_ribbons"]["fields"]
        for col in ("down_dip_length_m", "dip_shallow_rad", "dip_deep_rad"):
            rib_fields.pop(col, None)
        cf_cols = manifest["world"]["contact_fronts"]["cols"]
        for col in ("jam_break_age_years", "last_jam_years"):
            cf_cols.pop(col, None)
        zout.writestr("manifest.json", json.dumps(manifest))
        for item in zin.infolist():
            if item.filename == "manifest.json":
                continue
            if any(item.filename.endswith(f".{c}.npy") for c in ("down_dip_length_m", "dip_shallow_rad", "dip_deep_rad")):
                continue
            zout.writestr(item.filename, zin.read(item.filename))

    loaded = persistence.load_world_bytes(buf.getvalue())
    n_rib = len(loaded.slab_ribbons)
    assert n_rib == len(world.slab_ribbons)
    assert len(loaded.slab_ribbons.down_dip_length_m) == n_rib
    assert len(loaded.slab_ribbons.dip_shallow_rad) == n_rib
    assert len(loaded.slab_ribbons.dip_deep_rad) == n_rib
    assert np.all(np.isfinite(loaded.slab_ribbons.down_dip_length_m))
    assert np.all(np.isfinite(loaded.slab_ribbons.dip_shallow_rad))
    assert all(math.isnan(f.jam_break_age_years) and math.isnan(f.last_jam_years) for f in loaded.contact_fronts)
    assert loaded.slab_phase == 0
    assert loaded.slab_ledger.opening_balance_m3 == 0.0
    assert slabs.ledger_closes(loaded.slab_ribbons, loaded.slab_inventory, loaded.slab_ledger)
    step_world(loaded, 1_000_000.0)
    assert slabs.ledger_closes(loaded.slab_ribbons, loaded.slab_inventory, loaded.slab_ledger)
    resaved = persistence.load_world_bytes(persistence.save_world_bytes(loaded))
    assert slabs.ledger_closes(resaved.slab_ribbons, resaved.slab_inventory, resaved.slab_ledger)


def test_stage2_flag_resolution_backfill_and_stage1_to_stage2_continuation():
    from app import slabs

    # 1. Explicit generation overrides resolve independently of slab_memory / SLAB_FLOW_FOR_NEW_WORLDS.
    w_mixed = generate_world(
        seed=42, num_plates=4, node_density=0.5, climate_density=0.5, fluid_density=0.5,
        slab_memory=True, slab_pull_enabled=False, slab_flow_enabled=False, slab_f_seed=0.2,
    )
    assert w_mixed.slab_memory is True
    assert w_mixed.slab_pull_enabled is False
    assert w_mixed.slab_couplings_enabled is True
    assert w_mixed.slab_flow_enabled is False
    assert w_mixed.slab_phase == 2

    # 2. Legacy pickle backfill: absent Stage 2 flags inherit slab_memory, explicit False stays False.
    w_legacy_mem = generate_world(
        seed=42, num_plates=4, node_density=0.5, climate_density=0.5, fluid_density=0.5,
        slab_memory=True, slab_flow_enabled=False, slab_f_seed=0.0,
    )
    for attr in ("slab_pull_enabled", "slab_couplings_enabled", "slab_flow_enabled", "z_pull_m", "k_suction_scale"):
        w_legacy_mem.__dict__.pop(attr, None)
    loaded_mem = persistence.load_world_bytes(pickle.dumps(w_legacy_mem))
    assert loaded_mem.slab_pull_enabled is True
    assert loaded_mem.slab_couplings_enabled is True
    assert loaded_mem.slab_flow_enabled is False
    assert loaded_mem.z_pull_m == 212_000.0
    assert loaded_mem.k_suction_scale == 1.0

    w_explicit_off = generate_world(
        seed=42, num_plates=4, node_density=0.5, climate_density=0.5, fluid_density=0.5,
        slab_memory=True, slab_pull_enabled=False, slab_f_seed=0.0,
    )
    loaded_off = persistence.load_world_bytes(pickle.dumps(w_explicit_off))
    assert loaded_off.slab_pull_enabled is False
    assert loaded_off.slab_couplings_enabled is True

    # 3. Stage 1 save (slab_phase=1, flags off) continues into Stage 2 and Stage 3 with clean scratch & ledger closure.
    w_s1 = generate_world(
        seed=42, num_plates=4, node_density=0.5, climate_density=0.5, fluid_density=0.5,
        slab_memory=False, slab_flow_enabled=False, slab_f_seed=0.2,
    )
    w_s1.simulate_climate_biomes = False
    assert w_s1.slab_phase == 1 and w_s1.slab_pull_enabled is False
    step_world(w_s1, 1_000_000.0)
    w_s2 = persistence.load_world_bytes(persistence.save_world_bytes(w_s1))
    w_s2.slab_pull_enabled = True
    w_s2.slab_couplings_enabled = True
    w_s2.slab_phase = 2
    step_world(w_s2, 1_000_000.0)
    assert w_s2.slab_solve_cache is None
    assert w_s2.slab_flow_snapshot is None
    assert all(f.l_bar_solve_a_m == 0.0 and f.l_bar_solve_b_m == 0.0 for f in w_s2.contact_fronts)
    assert slabs.ledger_closes(w_s2.slab_ribbons, w_s2.slab_inventory, w_s2.slab_ledger)

    # 4. Stage 2 -> Stage 3 continuation and default newly generated Stage 3 Candidate 2 defaults (#1277).
    w_s3 = persistence.load_world_bytes(persistence.save_world_bytes(w_s2))
    w_s3.slab_flow_enabled = True
    w_s3.slab_phase = 3
    step_world(w_s3, 1_000_000.0)
    assert slabs.ledger_closes(w_s3.slab_ribbons, w_s3.slab_inventory, w_s3.slab_ledger)

    w_new = generate_world(seed=42, num_plates=4, node_density=0.5, climate_density=0.5, fluid_density=0.5)
    assert w_new.slab_phase == 3
    assert w_new.slab_pull_enabled is True
    assert w_new.slab_couplings_enabled is True
    assert w_new.slab_flow_enabled is True
    assert w_new.slab_pull_closing_gate == "threshold"
    assert w_new.slab_pull_fraction == 0.72
    assert w_new.slab_drag_scale == 1.40
    assert w_new.z_pull_m == 400_000.0
    assert w_new.slab_init_l_m == 150_000.0
    assert w_new.slab_init_r_peak_n_per_m == 2.5e12
    assert w_new.z_att_m == 2_000_000.0
    assert w_new.mantle_flow_multiplier == 0.0


@pytest.mark.parametrize("populated", [False, True])
def test_pickled_legacy_slab_ribbon_missing_geometry_attrs_loads_and_resaves_v5(populated, make_slab_world):
    from app import slabs

    world = make_slab_world()
    world.simulate_climate_biomes = False
    if populated:
        step_world(world, 1_000_000.0)
        assert len(world.slab_ribbons) > 0
    for attr in ("down_dip_length_m", "dip_shallow_rad", "dip_deep_rad"):
        world.slab_ribbons.__dict__.pop(attr, None)

    loaded = persistence.load_world_bytes(pickle.dumps(world))
    n = len(loaded.slab_ribbons)
    assert len(loaded.slab_ribbons.down_dip_length_m) == n
    assert len(loaded.slab_ribbons.dip_shallow_rad) == n
    assert len(loaded.slab_ribbons.dip_deep_rad) == n
    assert slabs.ledger_closes(loaded.slab_ribbons, loaded.slab_inventory, loaded.slab_ledger)

    resaved = persistence.load_world_bytes(persistence.save_world_bytes(loaded))
    assert len(resaved.slab_ribbons.down_dip_length_m) == n
    assert len(resaved.slab_ribbons.dip_shallow_rad) == n
    assert len(resaved.slab_ribbons.dip_deep_rad) == n
    assert slabs.ledger_closes(resaved.slab_ribbons, resaved.slab_inventory, resaved.slab_ledger)


def test_populated_slab_world_round_trips_through_v5(make_legacy_slab_world):
    from app import slabs

    world = make_legacy_slab_world()
    world.slab_diagnostics = True
    world.simulate_climate_biomes = False
    step_world(world, 1_000_000.0)
    step_world(world, 1_000_000.0)
    assert len(world.contact_fronts) > 0

    loaded = persistence.load_world_bytes(persistence.save_world_bytes(world))
    assert len(loaded.contact_fronts) == len(world.contact_fronts)
    assert loaded.contact_fronts[0].plate_ids == world.contact_fronts[0].plate_ids
    np.testing.assert_array_equal(loaded.contact_fronts[0].side_a_points, world.contact_fronts[0].side_a_points)
    np.testing.assert_array_equal(loaded.slab_ribbons.volume_m3, world.slab_ribbons.volume_m3)
    np.testing.assert_array_equal(loaded.slab_inventory.volume_m3, world.slab_inventory.volume_m3)
    assert loaded.slab_ledger == world.slab_ledger
    assert loaded.slab_step is None
    assert slabs.ledger_closes(loaded.slab_ribbons, loaded.slab_inventory, loaded.slab_ledger)


@pytest.mark.parametrize("name", [
    "RiverWaterLedger", "MeltwaterSourceLedger", "RiverRoutingResult", "DownstreamRoutingResult",
])
def test_extracted_routing_records_keep_old_pickle_and_manifest_paths(name):
    from app import legacy_conversion, npz_save
    from app.hydroclimate import hydrology, hydrology_routing

    cls = getattr(hydrology_routing, name)
    assert getattr(hydrology, name) is cls
    for module in ("app.hydrology", "app.hydroclimate.hydrology"):
        assert legacy_conversion.legacy_unpickler(b"").find_class(module, name) is cls
    # Protocol 0 GLOBAL uses the class path carried by pickles written before extraction.
    old_global = f"capp.hydroclimate.hydrology\n{name}\n.".encode()
    assert pickle.loads(old_global) is cls
    assert npz_save._resolve(f"app.hydroclimate.hydrology.{name}") is cls
    assert npz_save._resolve(f"{cls.__module__}.{name}") is cls


def test_legacy_collision_fronts_pickle_migrates_onto_contact_fronts(make_slab_world):
    from app import collision_polarity as cp

    world = make_slab_world()
    world.simulate_climate_biomes = False
    step_world(world, 500_000)
    assert len(world.contact_fronts) >= 1

    # Take one real front's pair/points and construct two opposing legacy CollisionFronts overlapping it,
    # plus a child referencing the first by parent_id and an unmatched fallback record.
    f0 = world.contact_fronts[0]
    a, b = f0.plate_ids
    mid_a = max(1, len(f0.side_a_points) // 2)
    mid_b = max(1, len(f0.side_b_points) // 2)
    leg1 = cp.CollisionFront(
        front_id=101,
        plate_ids=(a, b),
        lower_plate_id=a,
        source="consumption",
        ambiguous=False,
        fallback_basis=None,
        votes={"consumption": 4.0},
        established_years=100_000.0,
        last_contact_years=500_000.0,
        side_points={a: f0.side_a_points[:mid_a].copy(), b: f0.side_b_points[:mid_b].copy()},
    )
    leg2 = cp.CollisionFront(
        front_id=102,
        plate_ids=(a, b),
        lower_plate_id=b,
        source="slab",
        ambiguous=False,
        fallback_basis=None,
        votes={"slab": 3.0},
        established_years=200_000.0,
        last_contact_years=500_000.0,
        parent_id=101,
        side_points={a: f0.side_a_points[mid_a:].copy(), b: f0.side_b_points[mid_b:].copy()},
    )
    far_pt = -f0.side_a_points[:1]
    far_pt /= np.linalg.norm(far_pt)
    leg3 = cp.CollisionFront(
        front_id=103,
        plate_ids=(a, b),
        lower_plate_id=a,
        source="fallback",
        ambiguous=False,
        fallback_basis="plate_id",
        votes={},
        established_years=300_000.0,
        last_contact_years=500_000.0,
        parent_id=101,
        side_points={a: far_pt, b: np.zeros((0, 3))},
    )

    f0.polarity = None
    world.contact_fronts = [f0]
    world.collision_fronts = [leg1, leg2, leg3]
    world.next_collision_front_id = 104
    if world.collision_polarity_frame is not None and a in world.collision_polarity_frame.masks:
        m = world.collision_polarity_frame.masks[a]
        m.front_id[:] = -1
        m.front_id[0] = 101
        world.collision_polarity_frame.polarity = {101: (a, b)}

    from app import slabs
    world.slab_ribbons = slabs.ribbon_add(
        slabs.SlabRibbon(),
        f0.front_id,
        0.0,
        1_000_000.0,
        2.0e15,
        1.0e10,
        1_000_000.0,
        1.0e19,
        0.0,
        0.0,
    )

    loaded = persistence.load_world_bytes(pickle.dumps(world))
    assert not hasattr(loaded, "collision_fronts")
    assert not hasattr(loaded, "next_collision_front_id")
    polarized = [f for f in loaded.contact_fronts if f.plate_ids == (a, b) and f.polarity is not None]
    assert {f.polarity.lower_plate_id for f in polarized} == {a, b}
    # Second split piece and unmatched leg3 kept parent_id remapped to surviving first piece's new front_id.
    first_id = next(f.front_id for f in polarized if f.polarity.established_years == 100_000.0)
    second_id = next(f.front_id for f in polarized if f.polarity.established_years == 200_000.0)
    assert any(f.polarity.parent_id == first_id for f in polarized if f.polarity.established_years == 200_000.0)
    unmatched = next(f for f in polarized if f.polarity.established_years == 300_000.0)
    assert unmatched.polarity.parent_id == first_id
    # Split legacy front divides existing slab_ribbons across both child fronts proportionally, conserving total volume.
    split_vols = {
        fid: float(loaded.slab_ribbons.volume_m3[loaded.slab_ribbons.front_id == fid].sum())
        for fid in (first_id, second_id)
    }
    assert sum(split_vols.values()) == pytest.approx(2.0e15)
    assert split_vols[first_id] > 0.0 and split_vols[second_id] > 0.0
    if loaded.collision_polarity_frame is not None and a in world.collision_polarity_frame.masks:
        assert int(loaded.collision_polarity_frame.masks[a].front_id[0]) == first_id
        assert int(first_id) in loaded.collision_polarity_frame.polarity
        assert 101 not in loaded.collision_polarity_frame.polarity
    assert loaded.next_contact_front_id > max(f.front_id for f in loaded.contact_fronts)
    step_world(loaded, 100_000)


def test_legacy_migration_preserves_blocked_contact_response_on_first_solve(make_slab_world):
    from app import collision_polarity as cp, torque
    from app.elevation_lines import line_spacing_rad

    world = make_slab_world()
    world.simulate_climate_biomes = False
    step_world(world, 500_000)
    f0 = next(f for f in world.contact_fronts if len(f.side_a_points) and len(f.side_b_points))
    a, b = f0.plate_ids
    pa = next(p for p in world.plates if p.plate_id == a)
    pb = next(p for p in world.plates if p.plate_id == b)
    sp = line_spacing_rad(world.node_density)
    reach = torque.boundary_force_reach_rad(sp)
    inpa = torque.gather_boundary_force_inputs(pa, [pb], sp, reach, world=world)
    inpb = torque.gather_boundary_force_inputs(pb, [pa], sp, reach, world=world)
    band_a = np.flatnonzero(inpa.dist_to_neighbor <= reach)
    band_b = np.flatnonzero(inpb.dist_to_neighbor <= reach)
    assert len(band_a) and len(band_b)
    pa.set_fields_on_plate(craton_crust_m=np.full(pa.node_count(), 10_000.0))
    pb.set_fields_on_plate(craton_crust_m=np.full(pb.node_count(), 10_000.0))

    leg_id = 101
    leg = cp.CollisionFront(
        front_id=leg_id,
        plate_ids=(a, b),
        lower_plate_id=a,
        source="consumption",
        ambiguous=False,
        fallback_basis=None,
        votes={"consumption": 4.0},
        established_years=100_000.0,
        last_contact_years=500_000.0,
        side_points={a: f0.side_a_points.copy(), b: f0.side_b_points.copy()},
    )
    ma = cp.PlateCollisionMasks(
        lower=np.ones(pa.node_count(), dtype=bool),
        upper=np.zeros(pa.node_count(), dtype=bool),
        front_id=np.where(np.isin(np.arange(pa.node_count()), band_a), leg_id, -1).astype(np.int64),
        node_keys=pa.cell_keys.copy(),
        continental=np.ones(pa.node_count(), dtype=bool),
        retreat_eligible=np.ones(pa.node_count(), dtype=bool),
        run_eligible=np.zeros(pa.node_count(), dtype=bool),
        retreatable=np.zeros(pa.node_count(), dtype=bool),
        override=np.zeros(pa.node_count(), dtype=bool),
    )
    mb = cp.PlateCollisionMasks(
        lower=np.zeros(pb.node_count(), dtype=bool),
        upper=np.ones(pb.node_count(), dtype=bool),
        front_id=np.where(np.isin(np.arange(pb.node_count()), band_b), leg_id, -1).astype(np.int64),
        node_keys=pb.cell_keys.copy(),
        continental=np.ones(pb.node_count(), dtype=bool),
        retreat_eligible=np.zeros(pb.node_count(), dtype=bool),
        run_eligible=np.zeros(pb.node_count(), dtype=bool),
        retreatable=np.zeros(pb.node_count(), dtype=bool),
        override=np.zeros(pb.node_count(), dtype=bool),
    )
    world.collision_fronts = [leg]
    world.next_collision_front_id = 102
    world.contact_fronts = [f0]
    world.collision_polarity_frame = cp.PolarityFrame(
        elapsed_years=world.elapsed_years,
        masks={a: ma, b: mb},
        polarity={leg_id: (a, b)},
    )

    loaded = persistence.load_world_bytes(pickle.dumps(world))
    assert loaded.collision_polarity_frame is not None
    assert leg_id not in loaded.collision_polarity_frame.polarity
    plates = sorted((p for p in loaded.plates if p.node_count() > 0), key=lambda p: p.plate_id)
    idx_by_id = {p.plate_id: i for i, p in enumerate(plates)}
    inputs_by_id = {}
    for p in plates:
        nb = [q for q in plates if q is not p]
        inputs_by_id[p.plate_id] = torque.gather_boundary_force_inputs(p, nb, sp, reach, world=loaded)
    _, _, cap, pairs = torque._blocked_contact_response(loaded, plates, inputs_by_id, idx_by_id, sp)
    assert len(cap) >= 1 and (a, b) in pairs


def test_interrupted_jam_round_trips_v5_save_bit_identically(make_slab_world):
    from app import contact_fronts, slabs

    world = make_slab_world()
    world.simulate_climate_biomes = False
    step_world(world, 500_000.0)
    f = next(cf for cf in world.contact_fronts if len(cf.side_a_points) and len(cf.side_b_points))
    a, b = f.plate_ids
    ds, dd = slabs.compute_dips_rad(False)
    f.attached_side = a
    f.c_a_m = 200_000.0
    f.onset_a_years = 0.0
    f.last_consumption_a_years = 0.0
    f.jam_clock_years = 6_000_000.0
    f.jam_break_age_years = 40_000_000.0
    f.last_jam_years = 6_000_000.0
    world.elapsed_years = 8_000_000.0  # paused 2 Myr
    world.slab_ribbons = slabs.ribbon_add(
        slabs.SlabRibbon(), f.front_id, 0.0, 1_000_000.0, 2.0e15, 2.0e10, 40_000_000.0, 2.0e19,
        down_dip_length_m=300_000.0, dip_shallow_rad=ds, dip_deep_rad=dd,
    )
    world.slab_inventory = slabs.SlabInventory()

    def advance_jam(w, n_steps):
        target = next(cf for cf in w.contact_fronts if cf.front_id == f.front_id)
        for _ in range(n_steps):
            t1 = w.elapsed_years + 1_000_000.0
            contact_fronts._advance_jam_and_detach(
                w, target, True, np.array([1.0, 0.0, 0.0]), np.array([0.0, 0.0, 1.0]),
                t1, 1_000_000.0, None,
            )
            w.elapsed_years = t1

    loaded = persistence.load_world_bytes(persistence.save_world_bytes(world))
    f_orig = next(cf for cf in world.contact_fronts if cf.front_id == f.front_id)
    f_load = next(cf for cf in loaded.contact_fronts if cf.front_id == f.front_id)
    assert f_load.jam_clock_years == f_orig.jam_clock_years == 6_000_000.0
    assert f_load.jam_break_age_years == f_orig.jam_break_age_years == 40_000_000.0
    assert f_load.last_jam_years == f_orig.last_jam_years == 6_000_000.0

    # Resume both for 9 Myr -> detach at T_break(40 Myr) = 15 Myr total jam clock.
    advance_jam(world, 9)
    advance_jam(loaded, 9)
    assert f_orig.attached_side == -1 and f_load.attached_side == -1
    assert len(world.slab_ribbons) == 0 and len(loaded.slab_ribbons) == 0
    np.testing.assert_array_equal(loaded.slab_inventory.depth_m, world.slab_inventory.depth_m)
    np.testing.assert_array_equal(loaded.slab_inventory.position, world.slab_inventory.position)
    np.testing.assert_array_equal(loaded.slab_inventory.volume_m3, world.slab_inventory.volume_m3)


@pytest.mark.usefixtures("climate_on")
def test_pre_rfc_nondefault_solar_climate_cache_is_rebuilt_on_load():
    from app.hydroclimate import climate

    world = generate_world(seed=3, num_plates=4, node_density=0.3, climate_density=0.3, cratons_first=False)
    world.solar_multiplier = 1.5
    fields = climate.compute_climate(world, *climate.grid_dimensions(world.climate_density))
    old_rain = fields.moisture_history.rain_mm
    fields.forcing = None
    climate.publish_climate(world, fields)
    data = persistence.save_world_bytes(world)
    loaded = persistence.load_world_bytes(data)
    assert loaded.climate_cache is not None
    assert loaded.climate_cache.forcing is not None
    np.testing.assert_array_equal(loaded.climate_cache.moisture_history.lagged_rain_mm, old_rain)
    pickle_data = pickle.dumps({"format": persistence.SAVE_FORMAT, "version": 2, "world": world})
    pickle_loaded = persistence.load_world_bytes(pickle_data)
    assert pickle_loaded.climate_cache is not None
    assert pickle_loaded.climate_cache.forcing is not None
    # First step is deterministic with or without an intervening display request.
    plain = persistence.load_world_bytes(data)
    rendered = persistence.load_world_bytes(data)
    climate.compute_climate_cached(rendered)
    step_world(plain, 1_000.0)
    step_world(rendered, 1_000.0)
    np.testing.assert_array_equal(
        plain.climate_cache.precipitation_mm, rendered.climate_cache.precipitation_mm
    )
    np.testing.assert_array_equal(
        plain.climate_cache.air_temperature_c, rendered.climate_cache.air_temperature_c
    )
    # A pre-RFC cache at default solar stays valid (Earth parity).
    world.solar_multiplier = 1.0
    world.climate_cache = fields
    kept = persistence.load_world_bytes(persistence.save_world_bytes(world))
    assert kept.climate_cache is not None
    assert kept.climate_cache.forcing is None


def test_legacy_planet_migration_clamps_invalid_atmosphere_mode_and_combined_pressure():
    world = World(seed=7)
    world.atmosphere_mode = "bogus"
    persistence._migrate_legacy_planet_ranges(world, is_v5=False)
    assert world.atmosphere_mode == "manual"

    world.atmosphere_mode = "composition"
    world.co2_ppm = 10000.0
    world.background_pressure_bar = 9.95
    persistence._migrate_legacy_planet_ranges(world, is_v5=False)
    assert world.background_pressure_bar <= 10.0 * (1.0 - 10000.0 * 1e-6)

    # Legacy non-finite / malformed new fields fall back to Earth defaults, not range minima.
    legacy_bad = World(seed=7)
    legacy_bad.co2_ppm = False
    legacy_bad.background_pressure_bar = float("nan")
    legacy_bad.snow_albedo_short = True
    persistence._migrate_legacy_planet_ranges(legacy_bad, is_v5=False)
    assert legacy_bad.co2_ppm == 400.0
    assert legacy_bad.background_pressure_bar == 1.0128447
    assert legacy_bad.snow_albedo_short == 0.85

    # v5 rejects invalid new fields and excessive combined pressure with CorruptSaveError.
    v5_bad_mode = World(seed=7)
    v5_bad_mode.atmosphere_mode = "Composition"
    with pytest.raises(persistence.CorruptSaveError, match="atmosphere_mode"):
        persistence._migrate_legacy_planet_ranges(v5_bad_mode, is_v5=True)

    v5_bad_albedo = World(seed=7)
    v5_bad_albedo.ground_albedo_short = 2.0
    with pytest.raises(persistence.CorruptSaveError, match="ground_albedo_short"):
        persistence._migrate_legacy_planet_ranges(v5_bad_albedo, is_v5=True)

    v5_bad_p = World(seed=7)
    v5_bad_p.atmosphere_mode = "composition"
    v5_bad_p.co2_ppm = 10000.0
    v5_bad_p.background_pressure_bar = 9.95
    with pytest.raises(persistence.CorruptSaveError, match="combined pressure"):
        persistence._migrate_legacy_planet_ranges(v5_bad_p, is_v5=True)

    # Unsupported / malformed forcing_convention values are rejected on load.
    from types import SimpleNamespace
    from app.hydroclimate import climate

    for bad_conv in (99, True, "invalid"):
        w = World(seed=7)
        bad_forcing = climate.ClimateForcing(
            effective_axial_tilt_deg=23.5, pressure_factor=1.0,
            year_factor_land=1.0, year_factor_ocean=1.0,
            radiative_factor=1.0, spectral_gain=1.0, ice_contrast=1.0,
            forcing_convention=bad_conv,
        )
        w.climate_cache = SimpleNamespace(forcing=bad_forcing)
        with pytest.raises(persistence.CorruptSaveError, match="forcing_convention"):
            persistence._validate_forcing_convention(w)
    w_dict = World(seed=7)
    w_dict.climate_cache = SimpleNamespace(forcing={"forcing_convention": 99})
    with pytest.raises(persistence.CorruptSaveError, match="malformed climate forcing"):
        persistence._validate_forcing_convention(w_dict)


@pytest.mark.parametrize("convention", [2, 3])
@pytest.mark.parametrize("missing_field", [
    "ground_spectral_gain",
    "vegetation_spectral_gain",
    "ocean_spectral_gain",
    "ocean_radiative_factor",
])
def test_validate_forcing_convention_rejects_incomplete_thermal_fields(convention, missing_field):
    from types import SimpleNamespace
    from app.hydroclimate import climate

    kwargs = dict(
        ground_spectral_gain=1.0,
        vegetation_spectral_gain=1.0,
        ocean_spectral_gain=1.0,
        ocean_radiative_factor=1.0,
        snow_melt_gain=1.0,
        ice_melt_gain=1.0,
    )
    kwargs[missing_field] = None
    w = World(seed=7)
    w.climate_cache = SimpleNamespace(
        forcing=climate.ClimateForcing(
            effective_axial_tilt_deg=23.5, pressure_factor=1.0,
            year_factor_land=1.0, year_factor_ocean=1.0,
            radiative_factor=1.0, spectral_gain=1.0, ice_contrast=1.0,
            forcing_convention=convention,
            **kwargs,
        ),
    )
    with pytest.raises(persistence.CorruptSaveError, match=missing_field):
        persistence._validate_forcing_convention(w)


@pytest.mark.parametrize("missing_field", ["snow_melt_gain", "ice_melt_gain"])
def test_validate_forcing_convention_rejects_incomplete_convention_3(missing_field):
    from types import SimpleNamespace
    from app.hydroclimate import climate

    kwargs = dict(
        ground_spectral_gain=1.0,
        vegetation_spectral_gain=1.0,
        ocean_spectral_gain=1.0,
        ocean_radiative_factor=1.0,
        snow_melt_gain=1.0,
        ice_melt_gain=1.0,
    )
    kwargs[missing_field] = None
    w = World(seed=7)
    w.climate_cache = SimpleNamespace(
        forcing=climate.ClimateForcing(
            effective_axial_tilt_deg=23.5, pressure_factor=1.0,
            year_factor_land=1.0, year_factor_ocean=1.0,
            radiative_factor=1.0, spectral_gain=1.0, ice_contrast=1.0,
            forcing_convention=3,
            **kwargs,
        ),
    )
    with pytest.raises(persistence.CorruptSaveError, match=missing_field):
        persistence._validate_forcing_convention(w)


def test_validate_forcing_convention_rejects_out_of_range_melt_gain():
    from types import SimpleNamespace
    from app.hydroclimate import climate

    w = World(seed=7)
    w.climate_cache = SimpleNamespace(
        forcing=climate.ClimateForcing(
            effective_axial_tilt_deg=23.5, pressure_factor=1.0,
            year_factor_land=1.0, year_factor_ocean=1.0,
            radiative_factor=1.0, spectral_gain=1.0, ice_contrast=1.0,
            forcing_convention=3,
            ground_spectral_gain=1.0, vegetation_spectral_gain=1.0,
            ocean_spectral_gain=1.0, ocean_radiative_factor=1.0,
            snow_melt_gain=1.0, ice_melt_gain=1e308,
        ),
    )
    with pytest.raises(persistence.CorruptSaveError, match="ice_melt_gain"):
        persistence._validate_forcing_convention(w)


def test_convention_2_to_3_migration_rebuilds_only_melt_changes(monkeypatch):
    from types import SimpleNamespace
    from app.hydroclimate import climate

    rebuilds = []
    monkeypatch.setattr(climate, "discard_climate", lambda _w: None)
    monkeypatch.setattr(
        climate,
        "rebuild_climate_cache",
        lambda _w, _c, **kw: rebuilds.append(kw) or SimpleNamespace(
            forcing=climate.ClimateForcing(
                effective_axial_tilt_deg=23.5, pressure_factor=1.0,
                year_factor_land=1.0, year_factor_ocean=1.0,
                radiative_factor=1.0, spectral_gain=1.0, ice_contrast=1.0,
                forcing_convention=3, snow_melt_gain=1.0, ice_melt_gain=1.0,
            ),
        ),
    )
    monkeypatch.setattr(climate, "publish_climate", lambda _w, c: setattr(_w, "climate_cache", c))

    def _conv2_world(**overrides):
        w = World(seed=1, **overrides)
        w.climate_cache = SimpleNamespace(
            forcing=climate.ClimateForcing(
                effective_axial_tilt_deg=23.5, pressure_factor=1.0,
                year_factor_land=1.0, year_factor_ocean=1.0,
                radiative_factor=1.0, spectral_gain=1.0, ice_contrast=1.0,
                forcing_convention=2,
                ground_spectral_gain=1.0,
                vegetation_spectral_gain=1.0,
                ocean_spectral_gain=1.0,
                ocean_radiative_factor=1.0,
            ),
        )
        persistence._validate_forcing_convention(w)
        return w

    persistence._restore_incompatible_planet_climate_cache(_conv2_world())
    assert rebuilds == []
    persistence._restore_incompatible_planet_climate_cache(_conv2_world(snow_albedo_short=0.5))
    assert len(rebuilds) == 1
    assert rebuilds[0].get("prefer_current_rain") is True
    persistence._restore_incompatible_planet_climate_cache(_conv2_world(ice_albedo_long=0.6))
    assert len(rebuilds) == 2
    assert rebuilds[1].get("prefer_current_rain") is True


def test_convention_1_to_2_migration_rebuilds_only_thermal_changes(monkeypatch):
    from types import SimpleNamespace
    from app.hydroclimate import climate

    rebuilds = []
    monkeypatch.setattr(climate, "discard_climate", lambda _w: None)

    def _fake_rebuild(_w, c, **kw):
        rebuilds.append(kw)
        return SimpleNamespace(
            forcing=climate.ClimateForcing(
                effective_axial_tilt_deg=23.5, pressure_factor=1.0,
                year_factor_land=1.0, year_factor_ocean=1.0,
                radiative_factor=1.0, spectral_gain=1.0, ice_contrast=1.0,
                forcing_convention=2, ocean_radiative_factor=1.02,
            ),
        )

    monkeypatch.setattr(climate, "rebuild_climate_cache", _fake_rebuild)
    monkeypatch.setattr(climate, "publish_climate", lambda _w, c: setattr(_w, "climate_cache", c))

    def _conv1_world(**overrides):
        w = World(seed=1, **overrides)
        w.climate_cache = SimpleNamespace(
            forcing=climate.ClimateForcing(
                effective_axial_tilt_deg=23.5, pressure_factor=1.0,
                year_factor_land=1.0, year_factor_ocean=1.0,
                radiative_factor=1.0, spectral_gain=1.0, ice_contrast=1.0,
                forcing_convention=1,
            ),
        )
        return w

    # Unrelated non-Earth field (moon_count=0) at 5772 K default albedos -> NO rebuild.
    persistence._restore_incompatible_planet_climate_cache(_conv1_world(moon_count=0))
    assert rebuilds == []
    # 5772 K with edited albedo -> REBUILD with prefer_current_rain=True, then 0 on reload.
    w_edited = _conv1_world(ocean_albedo_short=0.4)
    persistence._restore_incompatible_planet_climate_cache(w_edited)
    assert len(rebuilds) == 1
    assert rebuilds[0].get("prefer_current_rain") is True
    persistence._restore_incompatible_planet_climate_cache(w_edited)
    assert len(rebuilds) == 1
    # Non-solar star -> REBUILD with prefer_current_rain=True.
    persistence._restore_incompatible_planet_climate_cache(_conv1_world(star_temperature_k=3000.0))
    assert len(rebuilds) == 2
    assert rebuilds[1].get("prefer_current_rain") is True


@pytest.mark.parametrize(
    "field_name,bad_value",
    [
        ("ocean_radiative_factor", "invalid"),
        ("ocean_radiative_factor", True),
        ("ocean_radiative_factor", 0.0),
        ("ocean_radiative_factor", 2.5),
        ("ground_spectral_gain", -0.1),
        ("vegetation_spectral_gain", float("nan")),
        ("ocean_spectral_gain", "bad"),
        ("snow_melt_gain", False),
        ("ice_melt_gain", -1.0),
    ],
)
def test_validate_forcing_convention_rejects_malformed_material_gains(field_name, bad_value):
    from types import SimpleNamespace
    from app.hydroclimate import climate

    w = World(seed=7)
    kwargs = dict(
        ground_spectral_gain=1.0,
        vegetation_spectral_gain=1.0,
        ocean_spectral_gain=1.0,
        ocean_radiative_factor=1.0,
    )
    kwargs[field_name] = bad_value
    bad = climate.ClimateForcing(
        effective_axial_tilt_deg=23.5, pressure_factor=1.0,
        year_factor_land=1.0, year_factor_ocean=1.0,
        radiative_factor=1.0, spectral_gain=1.0, ice_contrast=1.0,
        forcing_convention=2,
        **kwargs,
    )
    w.climate_cache = SimpleNamespace(forcing=bad)
    with pytest.raises(persistence.CorruptSaveError, match=field_name):
        persistence._validate_forcing_convention(w)


def test_validate_forcing_convention_allows_zero_material_absorption():
    from types import SimpleNamespace
    from app.hydroclimate import climate

    w = World(seed=7)
    good = climate.ClimateForcing(
        effective_axial_tilt_deg=23.5, pressure_factor=1.0,
        year_factor_land=1.0, year_factor_ocean=1.0,
        radiative_factor=1.0, spectral_gain=1.0, ice_contrast=1.0,
        forcing_convention=2,
        ground_spectral_gain=0.0,
        vegetation_spectral_gain=0.0,
        ocean_spectral_gain=0.0,
        ocean_radiative_factor=0.35,
    )
    w.climate_cache = SimpleNamespace(forcing=good)
    persistence._validate_forcing_convention(w)


def test_save_errors_identity_and_isolated_import():
    import subprocess
    import sys
    from pathlib import Path

    from app import save_errors

    assert persistence.SaveFormatError is save_errors.SaveFormatError
    assert persistence.CorruptSaveError is save_errors.CorruptSaveError
    assert persistence.UnsupportedSaveVersionError is save_errors.UnsupportedSaveVersionError
    assert issubclass(save_errors.SaveFormatError, ValueError)
    assert issubclass(save_errors.CorruptSaveError, save_errors.SaveFormatError)
    assert issubclass(save_errors.UnsupportedSaveVersionError, save_errors.SaveFormatError)

    backend_dir = Path(__file__).resolve().parents[1]
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; import app.save_errors; "
                "loaded = [m for m in sys.modules if m.startswith('app.') and m != 'app.save_errors']; "
                "assert not loaded, loaded"
            ),
        ],
        cwd=backend_dir,
        check=False,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr


def test_corrupt_pickle_raises_corrupt_across_bytes_and_file():
    payload = b"not a valid pickle or zip"
    with pytest.raises(persistence.CorruptSaveError, match="not a readable mantle-bloom save"):
        persistence.load_world_bytes(payload)
    with pytest.raises(persistence.CorruptSaveError, match="not a readable mantle-bloom save"):
        persistence.load_world_file(io.BytesIO(payload))


@pytest.mark.parametrize("name", ["StrandedBasin", "StrandedBasinTrack"])
def test_extracted_stranded_basin_records_keep_old_pickle_and_manifest_paths(name):
    from app import npz_save
    from app.hydroclimate import stranded_basin_tracking, stranded_basins

    cls = getattr(stranded_basin_tracking, name)
    assert getattr(stranded_basins, name) is cls
    assert cls.__module__ == "app.hydroclimate.stranded_basin_tracking"
    for module in ("app.stranded_basins", "app.hydroclimate.stranded_basins"):
        assert legacy_conversion.legacy_unpickler(b"").find_class(module, name) is cls
    old_global = f"capp.hydroclimate.stranded_basins\n{name}\n.".encode()
    assert pickle.loads(old_global) is cls
    assert npz_save._resolve(f"app.hydroclimate.stranded_basins.{name}") is cls
    assert npz_save._resolve(f"{cls.__module__}.{name}") is cls


def test_v5_stranded_basin_tracks_round_trip_with_natural_and_historical_paths(make_save_world):
    from app import npz_save
    from app.hydroclimate import stranded_basin_tracking

    world = make_save_world()
    track = stranded_basin_tracking.StrandedBasinTrack(
        centroid_xyz=np.array([1.0, 0.0, 0.0]),
        first_seen_years=1_000_000.0,
        last_seen_years=2_000_000.0,
        steps_seen=5,
    )
    world.stranded_basin_tracks = [track]
    data = persistence.save_world_bytes(world)
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        manifest = json.loads(zf.read("manifest.json"))
    assert manifest["world"]["stranded_basin_tracks"]["__dclist__"] == (
        "app.hydroclimate.stranded_basin_tracking.StrandedBasinTrack"
    )
    loaded = persistence.load_world_bytes(data)
    assert len(loaded.stranded_basin_tracks) == 1
    got = loaded.stranded_basin_tracks[0]
    np.testing.assert_array_equal(got.centroid_xyz, track.centroid_xyz)
    assert (got.first_seen_years, got.last_seen_years, got.steps_seen) == (1_000_000.0, 2_000_000.0, 5)

    # Historical v5 manifests naming the old CLI module still load via the re-export.
    manifest["world"]["stranded_basin_tracks"]["__dclist__"] = "app.hydroclimate.stranded_basins.StrandedBasinTrack"
    buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as dst:
        dst.writestr("manifest.json", json.dumps(manifest))
        for item in src.namelist():
            if item != "manifest.json":
                dst.writestr(item, src.read(item))
    old_loaded = persistence.load_world_bytes(buf.getvalue())
    assert len(old_loaded.stranded_basin_tracks) == 1
    old_got = old_loaded.stranded_basin_tracks[0]
    assert type(old_got) is stranded_basin_tracking.StrandedBasinTrack
    np.testing.assert_array_equal(old_got.centroid_xyz, track.centroid_xyz)
    assert (old_got.first_seen_years, old_got.last_seen_years, old_got.steps_seen) == (1_000_000.0, 2_000_000.0, 5)
    assert npz_save._resolve("app.hydroclimate.stranded_basins.StrandedBasinTrack") is (
        stranded_basin_tracking.StrandedBasinTrack
    )


def test_pickled_future_quad_version_raises_unsupported_through_bytes_and_file(make_save_world, monkeypatch):
    world = make_save_world()
    assert world.plates
    future = sparse_quad_patch.QUAD_SURFACE_FORMAT_VERSION + 1
    monkeypatch.setattr(sparse_quad_patch, "QUAD_SURFACE_FORMAT_VERSION", future)
    payload = pickle.dumps({"format": persistence.SAVE_FORMAT, "version": 4, "surface": "quad", "world": world})
    monkeypatch.undo()

    with pytest.raises(persistence.UnsupportedSaveVersionError, match="sparse quad surface format version"):
        persistence.load_world_bytes(payload)
    with pytest.raises(persistence.UnsupportedSaveVersionError, match="sparse quad surface format version"):
        persistence.load_world_file(io.BytesIO(payload))


# --- Issue #1287: forcing convention 4 records the atmosphere ---


def _forcing_1287(**overrides):
    from app.hydroclimate import climate

    fields = dict(
        effective_axial_tilt_deg=23.5, pressure_factor=1.0, year_factor_land=1.0,
        year_factor_ocean=1.0, radiative_factor=1.0, spectral_gain=1.0, ice_contrast=1.0,
        forcing_convention=4, ground_spectral_gain=1.0, vegetation_spectral_gain=1.0,
        ocean_spectral_gain=1.0, ocean_radiative_factor=1.0, snow_melt_gain=1.0,
        ice_melt_gain=1.0, effective_pressure_bar=1.01325, surface_gravity_m_s2=9.81,
    )
    fields.update(overrides)
    return climate.ClimateForcing(**fields)


@pytest.mark.parametrize("field_name", ["effective_pressure_bar", "surface_gravity_m_s2"])
@pytest.mark.parametrize("bad", [None, 0.0, -1.0, float("nan"), True])
def test_convention_4_requires_a_recorded_atmosphere(field_name, bad):
    from types import SimpleNamespace

    w = World(seed=7)
    w.climate_cache = SimpleNamespace(forcing=_forcing_1287(**{field_name: bad}))
    with pytest.raises(persistence.CorruptSaveError, match=field_name):
        persistence._validate_forcing_convention(w)


@pytest.mark.parametrize("world_kwargs, forcing, rebuilds", [
    ({}, {"forcing_convention": 3, "effective_pressure_bar": None, "surface_gravity_m_s2": None}, 0),
    ({"atmosphere_pressure_bar": 2.0}, {"forcing_convention": 3, "effective_pressure_bar": None}, 1),
    ({"surface_gravity_m_s2": 3.0}, {"forcing_convention": 1}, 1),
    ({"atmosphere_pressure_bar": 2.0}, {"effective_pressure_bar": 2.0}, 0),
    ({}, None, 0),
    ({"atmosphere_pressure_bar": 2.0}, None, 1),
])
def test_retained_climate_rebuilds_when_its_atmosphere_physics_changed(
    monkeypatch, world_kwargs, forcing, rebuilds,
):
    from types import SimpleNamespace
    from app.hydroclimate import climate

    calls = []
    monkeypatch.setattr(climate, "discard_climate", lambda _w: None)
    monkeypatch.setattr(climate, "publish_climate", lambda _w, cache: setattr(_w, "climate_cache", cache))
    monkeypatch.setattr(
        climate, "rebuild_climate_cache",
        lambda _w, _c, **kw: calls.append(kw) or SimpleNamespace(forcing=_forcing_1287()),
    )
    w = World(seed=1, **world_kwargs)
    w.climate_cache = SimpleNamespace(forcing=None if forcing is None else _forcing_1287(**forcing))
    persistence._restore_incompatible_planet_climate_cache(w)
    assert calls == [{"prefer_current_rain": True}] * rebuilds


@pytest.mark.parametrize("convention", [3, 4])
@pytest.mark.parametrize("field_name, bad", [
    ("effective_pressure_bar", 0.049), ("effective_pressure_bar", 11.0),
    ("effective_pressure_bar", float("inf")), ("effective_pressure_bar", "bad"),
    ("surface_gravity_m_s2", 0.1), ("surface_gravity_m_s2", 100.0),
    ("surface_gravity_m_s2", 10**400),
])
def test_recorded_atmosphere_must_be_in_the_supported_range(convention, field_name, bad):
    from types import SimpleNamespace

    w = World(seed=7)
    w.climate_cache = SimpleNamespace(
        forcing=_forcing_1287(forcing_convention=convention, **{field_name: bad}),
    )
    with pytest.raises(persistence.CorruptSaveError, match=field_name):
        persistence._validate_forcing_convention(w)


@pytest.mark.parametrize("pressure_bar, gravity", [(0.05, 1.962), (10.0, 29.43)])
def test_recorded_atmosphere_accepts_the_range_endpoints(pressure_bar, gravity):
    from types import SimpleNamespace

    w = World(seed=7)
    w.climate_cache = SimpleNamespace(forcing=_forcing_1287(
        effective_pressure_bar=pressure_bar, surface_gravity_m_s2=gravity,
    ))
    persistence._validate_forcing_convention(w)


def _tidal_forcing(tide: float, convention: int = 3):
    from app.hydroclimate import climate

    return climate.ClimateForcing(
        effective_axial_tilt_deg=23.5, pressure_factor=1.0, year_factor_land=1.0, year_factor_ocean=1.0,
        radiative_factor=1.0, spectral_gain=1.0, ice_contrast=1.0, forcing_convention=convention,
        ground_spectral_gain=1.0, vegetation_spectral_gain=1.0, ocean_spectral_gain=1.0,
        ocean_radiative_factor=1.0, snow_melt_gain=1.0, ice_melt_gain=1.0, tidal_diffusivity_m2_s=tide,
        effective_pressure_bar=1.01325 if convention >= 4 else None,
        surface_gravity_m_s2=9.81 if convention >= 4 else None,
    )


_TIDE_T8 = 2.1 * 60.0**2 / (720.0 * 86_400.0)


@pytest.mark.parametrize(("forcing", "moon_distance_km", "rebuilds"), [
    ((0.0, 3), 384_400.0, 0),       # Earth snapshot, Earth moon
    ((0.0, 3), 192_200.0, 1),       # pre-#1288 snapshot, strong tides
    ((0.0, 1), 192_200.0, 1),       # convention 1/2 with unchanged gains must not return early
    ((0.0, 2), 192_200.0, 1),
    ((_TIDE_T8, 3), 192_200.0, 0),  # matching
    ((_TIDE_T8 * (1 + 2e-16), 3), 192_200.0, 0),  # one ulp of math-library drift
    ((_TIDE_T8 * 0.9, 3), 192_200.0, 1),          # an older calibration
    ((_TIDE_T8, 3), 384_400.0, 1),  # tides turned off
    ((0.0, 4), 192_200.0, 1),       # convention 4 records the atmosphere, not the tides (#1287)
    ((_TIDE_T8, 4), 384_400.0, 1),
    ((_TIDE_T8, 4), 192_200.0, 0),
    (None, 192_200.0, 1),           # pre-RFC snapshot with no forcing record
    (None, 384_400.0, 0),
])
def test_tidal_mixing_migration_rebuilds_exactly_when_the_ocean_would_differ(
        monkeypatch, forcing, moon_distance_km, rebuilds):
    from types import SimpleNamespace
    from app.hydroclimate import climate

    seen = []
    monkeypatch.setattr(climate, "discard_climate", lambda _w: None)
    monkeypatch.setattr(climate, "rebuild_climate_cache", lambda _w, c, **kw: seen.append(kw) or c)
    monkeypatch.setattr(climate, "publish_climate", lambda _w, c: None)
    world = World(seed=1, moon_distance_km=moon_distance_km)
    world.climate_cache = SimpleNamespace(forcing=None if forcing is None else _tidal_forcing(*forcing))
    persistence._restore_incompatible_planet_climate_cache(world)
    assert len(seen) == rebuilds
    assert all(kw == {"prefer_current_rain": True} for kw in seen)


@pytest.mark.parametrize("bad", [True, -1.0e-5, float("nan"), float("inf"), "1e-5", None])
def test_malformed_saved_tidal_mixing_is_rejected(bad):
    from types import SimpleNamespace

    world = World(seed=1)
    world.climate_cache = SimpleNamespace(forcing=_tidal_forcing(bad))
    with pytest.raises(persistence.CorruptSaveError, match="tidal_diffusivity"):
        persistence._validate_forcing_convention(world)


def test_zero_tidal_mixing_leaves_saves_and_replay_fingerprints_unchanged():
    """The field is omitted at its default, so Earth manifests and fingerprints keep their bytes."""
    import hashlib
    from app import npz_save, replay_log

    def digest(value):
        h = hashlib.sha256()
        replay_log._feed(h, value, set())
        return h.hexdigest()

    zero, active = _tidal_forcing(0.0), _tidal_forcing(_TIDE_T8)
    frozen = npz_save.freeze(zero, "x", {})["fields"]
    assert "tidal_diffusivity_m2_s" not in frozen
    omitted = {"tidal_diffusivity_m2_s", "effective_pressure_bar", "surface_gravity_m_s2", "ice_age_depression_c"}
    assert list(frozen) == [f for f in type(zero).__dataclass_fields__ if f not in omitted]
    assert npz_save.freeze(active, "x", {})["fields"]["tidal_diffusivity_m2_s"] == _TIDE_T8
    # Digest of this same snapshot computed by origin/main e15d7537, before the field existed.
    # Re-pin only when an unrelated change adds a persisted ClimateForcing field.
    assert digest(zero) == "e5564db91182a05b2eea8ec7685fde8a9f93a1e6dabbd484e459dc0044110662"
    assert digest(active) != digest(zero)
    assert type(zero)(**frozen).tidal_diffusivity_m2_s == 0.0  # a missing field thaws to zero


def test_a_retained_pre_tidal_climate_is_solved_once_on_load_and_not_again(monkeypatch):
    import dataclasses
    from app.hydroclimate import climate

    from .conftest import climate_enabled

    with climate_enabled():
        world = generate_world(seed=11, num_plates=6, node_density=0.5, climate_density=0.5)
        world.moon_distance_km = 192_200.0  # T = 8, but the retained snapshot predates tidal mixing
        cache = world.climate_cache
        cache.forcing = dataclasses.replace(cache.forcing, tidal_diffusivity_m2_s=0.0)
        old_save = persistence.save_world_bytes(world)

        rebuilds = []
        original = climate.rebuild_climate_cache
        monkeypatch.setattr(climate, "rebuild_climate_cache",
                            lambda *a, **kw: rebuilds.append(1) or original(*a, **kw))
        loaded = persistence.load_world_bytes(old_save)
        assert len(rebuilds) == 1
        assert loaded.climate_cache.forcing.tidal_diffusivity_m2_s == planet.tidal_diffusivity_m2_s(loaded) > 0
        again = persistence.load_world_bytes(persistence.save_world_bytes(loaded))
        assert len(rebuilds) == 1
        assert again.climate_cache.forcing.tidal_diffusivity_m2_s == loaded.climate_cache.forcing.tidal_diffusivity_m2_s


def test_combined_melt_and_tidal_changes_rebuild_once(monkeypatch):
    from types import SimpleNamespace
    from app.hydroclimate import climate

    seen = []
    monkeypatch.setattr(climate, "discard_climate", lambda _w: None)
    monkeypatch.setattr(climate, "rebuild_climate_cache", lambda _w, c, **kw: seen.append(kw) or c)
    monkeypatch.setattr(climate, "publish_climate", lambda _w, c: None)
    world = World(seed=1, moon_distance_km=192_200.0, snow_albedo_short=0.5)
    world.climate_cache = SimpleNamespace(forcing=_tidal_forcing(0.0, convention=2))
    persistence._restore_incompatible_planet_climate_cache(world)
    assert len(seen) == 1


def test_volcano_source_profiles_and_unclassified_legacy_flags():
    from app import plates
    from .quad_fixtures import quad_plate

    plate = quad_plate(1, columns=range(2), is_volcano=True, volcano_marker=True)
    world = World(seed=2, plates=[plate])
    for raw in (pickle.dumps(world), persistence.save_world_bytes(world)):
        loaded = persistence.load_world_bytes(raw)
        assert plates.volcano_provenance(loaded.plates, 0) == {"marker": ["unknown"], "vent": ["unknown"]}

    plate.set_fields_on_plate(volcano_sources=np.array([3 | 64, 2 | 8 | 16]))
    for save in (persistence.save_world_bytes, persistence.save_exact_bytes, persistence.save_compact_bytes):
        loaded = persistence.load_world_bytes(save(world))
        assert plates.volcano_provenance(loaded.plates, 0) == {
            "marker": ["continental_arc", "hotspot_tail"], "vent": ["unknown"],
        }
        assert plates.volcano_provenance(loaded.plates, 1) == {
            "marker": ["hotspot_tail"], "vent": ["decompression_melting", "early_rift"],
        }


@pytest.mark.parametrize("value", [True, -1., np.nan, np.inf, "4"])
def test_invalid_snapshot_cooling_is_rejected(value):
    from types import SimpleNamespace

    world = World(seed=7)
    world.climate_cache = SimpleNamespace(forcing=_forcing_1287(ice_age_depression_c=value))
    with pytest.raises(persistence.CorruptSaveError, match="ice_age_depression_c"):
        persistence._validate_forcing_convention(world)


def test_legacy_and_explicit_snapshot_cooling_round_trip():
    from dataclasses import replace
    from .conftest import climate_enabled

    with climate_enabled():
        world = generate_world(seed=11, num_plates=6, node_density=.5, climate_density=.5)
        world.ice_age_period_years = 100.
        world.elapsed_years = 50.
        for value in (None, 0., 3.):
            cache = world.climate_cache
            cache.forcing = replace(cache.forcing, ice_age_depression_c=value)
            loaded = persistence.load_world_bytes(persistence.save_world_bytes(world))
            saved = loaded.climate_cache.forcing
            assert saved.ice_age_depression_c == value
            assert saved.cooling_c(loaded) == (8. if value is None else value)


@pytest.mark.usefixtures("climate_on")
def test_v5_reclassifies_legacy_ocean_without_resolving_climate():
    from dataclasses import replace

    world = World(seed=0)
    fields = climate.compute_climate(world, height=12, width=24)
    climate.publish_climate(world, fields)
    expected = fields.biome_ids.copy()
    fields.forcing = replace(fields.forcing, ice_age_depression_c=None)
    fields.biome_ids[fields.is_ocean] = biomes.POLAR_SEA_ICE
    assert np.any(expected != fields.biome_ids)
    restored = persistence.load_world_bytes(persistence.save_world_bytes(world)).climate_cache
    np.testing.assert_array_equal(restored.biome_ids, expected)
    np.testing.assert_array_equal(restored.ocean_temperature_c, fields.ocean_temperature_c)
    np.testing.assert_array_equal(restored.precipitation_mm, fields.precipitation_mm)


def test_cached_polar_sea_ice_and_stats_exclude_grounded_marine_cells_on_both_load_paths(monkeypatch):
    from dataclasses import replace
    from types import SimpleNamespace
    from app.hydroclimate import coupled_climate
    from app import stats
    from scipy.spatial import cKDTree
    from .quad_fixtures import globe_plate, node_points

    # A shallow ocean everywhere. Grounded ice covers the eastern half,
    # while thin floating columns on the west still permit seasonal ice.
    plate = globe_plate("oceanic", density=.25)
    east = node_points(plate)[:, 1] > 0.

    def set_ice(thickness):
        # Wet Airy response on a fixed -100 m unloaded shelf (#1485).
        depression = np.where(east, -(917. * thickness - 100_000.) / 2250., 0.)
        plate.set_fields_on_plate(elevation=-100. + depression, ice_load_deflection_m=depression,
                                  glacier_depth=np.where(east, thickness, 5.))

    set_ice(500.)
    world = World(seed=0, plates=[plate], node_density=.25, simulate_climate_biomes=True)
    # Stationary water and zero wind isolate classification from circulation.
    wind = SimpleNamespace(annual_wind_u=np.zeros((12, 24)), annual_wind_v=np.zeros((12, 24)))
    monkeypatch.setattr(coupled_climate, "SeasonalSurface", lambda *args: SimpleNamespace(wind=wind))
    monkeypatch.setattr(climate, "solve_ocean_climate", lambda *args, **kwargs: None)
    fields = climate.compute_climate(world, height=12, width=24, skip_moisture=True)
    climate.publish_climate(world, fields)
    sea_id = biomes.POLAR_SEA_ICE
    expected = fields.biome_ids.copy()
    assert fields.is_ocean.all()
    ground = plate.collect("glacier_depth")[cKDTree(node_points(plate)).query(fields.world_xyz)[1]] > 100.
    assert np.any(ground[0]) and np.any(~ground[0])
    np.testing.assert_array_equal(expected[0] == sea_id, ~ground[0])
    area = stats._spherical_area_weights(fields.lat_deg, 24)
    share = area[expected == sea_id].sum() / area.sum()

    def check(snapshot):
        np.testing.assert_array_equal(snapshot.climate_cache.biome_ids, expected)
        assert snapshot.climate_cache.is_ocean.all()
        for name in ("elevation_m", "ocean_temperature_c", "precipitation_mm"):
            np.testing.assert_array_equal(getattr(snapshot.climate_cache, name), getattr(fields, name))
        fractions = stats._grid_stats(snapshot)["biome_ocean_fraction"]
        assert fractions[biomes.BIOME_NAMES[sea_id]] == pytest.approx(share)

    check(world)
    check(persistence.load_world_bytes(persistence.save_world_bytes(world)))
    # The plate rebounded after climate was cached. Both columns are
    # grounded, but mixing the old bed with the new deflection floats it.
    set_ice(150.)
    fields.forcing = replace(fields.forcing, ice_age_depression_c=None)
    fields.biome_ids[0] = sea_id
    check(persistence.load_world_bytes(persistence.save_world_bytes(world)))
