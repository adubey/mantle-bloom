import copy
import io
import json
import struct
import zipfile

import numpy as np
import pytest
from app import npz_save, persistence
from app.hydroclimate import atmosphere_cfd, climate
from app.replay_log import fingerprint
from app.surface_parity import state_hash
from app.world import generate_world, step_world


@pytest.fixture(scope="module")
def stepped_world():
    """A small stepped world: caches populated, cheap enough to save once per test."""
    world = generate_world(seed=11, num_plates=2, node_density=0.5)
    world.simulate_climate_biomes = True  # the compact-profile test rebuilds climate on load
    step_world(world, 1_000_000)
    return world


@pytest.fixture(scope="module")
def stepped_bytes(stepped_world):
    return persistence.save_world_bytes(stepped_world)


def _manifest(data: bytes) -> tuple[dict, zipfile.ZipFile]:
    zf = zipfile.ZipFile(io.BytesIO(data))
    return json.loads(zf.read("manifest.json")), zf


def test_format_constants_match():
    assert npz_save.FORMAT == persistence.SAVE_FORMAT
    assert npz_save.VERSION == persistence.SAVE_FORMAT_VERSION == 5


def test_v5_save_is_a_zip_with_a_manifest(stepped_bytes):
    assert stepped_bytes[:4] == b"PK\x03\x04"
    manifest, _ = _manifest(stepped_bytes)
    assert manifest["format"] == persistence.SAVE_FORMAT
    assert manifest["version"] == 5
    assert manifest["surface"] == "quad"


def test_round_trip_keeps_authoritative_state(stepped_world, stepped_bytes):
    loaded = persistence.load_world_bytes(stepped_bytes)

    assert loaded is not stepped_world
    assert state_hash(loaded) == state_hash(stepped_world)
    assert loaded.seed == stepped_world.seed
    assert loaded.elapsed_years == stepped_world.elapsed_years
    assert loaded.steps_taken == stepped_world.steps_taken
    assert loaded.stats_history == stepped_world.stats_history
    assert loaded.events == stepped_world.events
    assert loaded.collision_progress == stepped_world.collision_progress
    assert loaded.initial_rock_ages == stepped_world.initial_rock_ages


def test_save_keeps_step_read_caches_and_drops_erosion_and_scratch(stepped_world, stepped_bytes):
    assert stepped_world.climate_cache is not None and stepped_world.hydrology_cache is not None

    loaded = persistence.load_world_bytes(stepped_bytes)

    # A current hydrology cache serves the river/lake inspectors until the next step.
    assert loaded.hydrology_cache_step == stepped_world.hydrology_cache_step
    np.testing.assert_array_equal(loaded.climate_cache.precipitation_mm, stepped_world.climate_cache.precipitation_mm)
    np.testing.assert_array_equal(loaded.hydrology_cache.is_ocean, stepped_world.hydrology_cache.is_ocean)
    assert loaded.atmosphere_cfd_state is None
    assert loaded.erosion_cache is None
    assert loaded.collision_polarity_frame is not None
    assert loaded.land_kdtree_cache is None
    assert loaded.node_position_tree_cache is None


def test_post_load_step_lands_on_identical_state():
    # The H9 gate at unit scale: stepping the loaded copy matches stepping the world.
    world = generate_world(seed=11, num_plates=2, node_density=0.5)
    step_world(world, 1_000_000)
    loaded = persistence.load_world_bytes(persistence.save_world_bytes(world))
    step_world(world, 100_000)
    step_world(loaded, 100_000)

    assert state_hash(loaded) == state_hash(world)


def test_fresh_world_keeps_the_empty_cache_signal():
    world = generate_world(seed=3, num_plates=2, node_density=0.5, cratons_first=False)

    loaded = persistence.load_world_bytes(persistence.save_world_bytes(world))

    assert loaded.climate_cache is None
    assert loaded.hydrology_cache is None
    assert state_hash(loaded) == state_hash(world)


def test_exact_profile_keeps_all_data_caches(stepped_world):
    data = persistence.save_exact_bytes(stepped_world)
    loaded = persistence.load_world_bytes(data)

    assert loaded.climate_cache is not None
    assert loaded.hydrology_cache is not None
    assert loaded.atmosphere_cfd_state is None
    np.testing.assert_array_equal(loaded.climate_cache.precipitation_mm, stepped_world.climate_cache.precipitation_mm)
    np.testing.assert_array_equal(loaded.hydrology_cache.is_ocean, stepped_world.hydrology_cache.is_ocean)
    # Plate references re-link to the loaded world's own plates by id (#596).
    assert [p.plate_id for p in loaded.hydrology_cache.plates_in_order] == [p.plate_id for p in stepped_world.hydrology_cache.plates_in_order]
    assert all(any(p is q for q in loaded.plates) for p in loaded.hydrology_cache.plates_in_order)
    # Derived plate caches are populated in memory but reset on load (as pickles do
    # via `__getstate__`); their content is not authoritative state, so plates compare
    # by `state_hash` while every other kept attribute compares by fingerprint.
    assert state_hash(loaded) == state_hash(stepped_world)
    skip = set(npz_save._DERIVED_SCRATCH) | {"hydrology_cache", "plates"}
    kept = {k: v for k, v in fingerprint(stepped_world).items() if k not in skip}
    got = {k: v for k, v in fingerprint(loaded).items() if k not in skip}
    assert got == kept


@pytest.mark.parametrize(
    "save_bytes",
    [persistence.save_world_bytes, persistence.save_exact_bytes],
    ids=["default", "exact"],
)
def test_save_drops_hydrology_cache_with_retired_plate_reference(save_bytes):
    world = generate_world(seed=11, num_plates=2, node_density=0.5)
    step_world(world, 1_000_000)
    world.simulate_climate_biomes = False
    world.steps_taken += 1  # A plates-only step leaves the prior hydrology cache untouched.
    retired_plate = world.plates.pop()  # Stands in for merge_split retiring this plate.

    assert world.hydrology_cache is not None
    assert any(plate is retired_plate for plate in world.hydrology_cache.plates_in_order)

    loaded = persistence.load_world_bytes(save_bytes(world))

    assert loaded.hydrology_cache is None
    assert loaded.hydrology_cache_step == world.hydrology_cache_step
    assert all(plate.plate_id != retired_plate.plate_id for plate in loaded.plates)


@pytest.mark.parametrize(
    "save_bytes",
    [persistence.save_world_bytes, persistence.save_exact_bytes],
    ids=["default", "exact"],
)
def test_save_keeps_stale_hydrology_when_all_plate_references_remain_live(save_bytes):
    world = generate_world(seed=11, num_plates=2, node_density=0.5)
    step_world(world, 1_000_000)
    world.simulate_climate_biomes = False
    world.steps_taken += 1

    loaded = persistence.load_world_bytes(save_bytes(world))

    assert loaded.hydrology_cache_step == world.hydrology_cache_step
    assert loaded.hydrology_cache is not None


def test_entry_count_stays_batched(stepped_bytes):
    _, zf = _manifest(stepped_bytes)
    # One entry per plate field plus one packed entry per dataclass-list column --
    # not one entry per array (see #594: ~9,000 entries unbatched).
    assert len(zf.namelist()) < 700


def test_v5_save_is_smaller_than_the_pickle_it_replaces(stepped_world):
    import pickle as _pickle

    legacy = _pickle.dumps(
        {
            "format": persistence.SAVE_FORMAT,
            "version": 4,
            "surface": persistence.world_surface(stepped_world),
            "world": stepped_world,
        }
    )
    assert len(persistence.save_world_bytes(stepped_world)) < len(legacy)


def test_unencodable_attribute_fails_closed():
    world = generate_world(seed=3, num_plates=2, node_density=0.5)
    world.__dict__["_probe_weird"] = object()

    with pytest.raises(TypeError):
        persistence.save_world_bytes(world)


def test_loading_a_truncated_v5_save_raises(stepped_bytes):
    with pytest.raises(persistence.CorruptSaveError):
        persistence.load_world_bytes(stepped_bytes[: len(stepped_bytes) // 2])


def _remanifested(stepped_bytes, mutate):
    manifest, zf = _manifest(stepped_bytes)
    mutate(manifest)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as out:
        out.writestr("manifest.json", json.dumps(manifest))
        for name in zf.namelist():
            if name != "manifest.json":
                out.writestr(name, zf.read(name))
    return buf.getvalue()


def test_loading_a_save_missing_its_climate_cache_rebuilds_it(stepped_world, stepped_bytes):
    # Safety net for saves that predate the kept cache: the loader recomputes a missing
    # climate cache for a stepped world instead of leaving the zeros-transpiration path.
    def drop_climate(manifest):
        manifest["world"].pop("climate_cache")

    data = _remanifested(stepped_bytes, drop_climate)
    loaded = persistence.load_world_bytes(data)

    assert loaded.climate_cache is not None
    assert np.any(loaded.climate_cache.precipitation_mm > 0)


def test_loading_a_newer_v5_raises():
    world = generate_world(seed=3, num_plates=2, node_density=0.5)
    data = persistence.save_world_bytes(world)

    def bump(manifest):
        manifest["version"] = 99

    with pytest.raises(persistence.UnsupportedSaveVersionError, match="format version"):
        persistence.load_world_bytes(_remanifested(data, bump))


def test_loading_a_v5_with_a_missing_array_raises(stepped_bytes):
    manifest, zf = _manifest(stepped_bytes)
    victim = next(n for n in zf.namelist() if n.endswith(".npy"))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as out:
        out.writestr("manifest.json", json.dumps(manifest))
        for name in zf.namelist():
            if name not in ("manifest.json", victim):
                out.writestr(name, zf.read(name))

    with pytest.raises(persistence.CorruptSaveError, match="missing array"):
        persistence.load_world_bytes(buf.getvalue())


def test_loading_a_v5_claiming_an_unknown_surface_raises(stepped_bytes):
    def lie(manifest):
        manifest["surface"] = "hexes"

    with pytest.raises(persistence.CorruptSaveError, match="unknown surface"):
        persistence.load_world_bytes(_remanifested(stepped_bytes, lie))


def test_a_quad_plate_from_a_newer_build_makes_the_save_unsupported(monkeypatch):
    from app import sparse_quad_patch

    world = generate_world(seed=3, num_plates=2, node_density=0.5)
    monkeypatch.setattr(sparse_quad_patch, "QUAD_SURFACE_FORMAT_VERSION", sparse_quad_patch.QUAD_SURFACE_FORMAT_VERSION + 1)
    data = persistence.save_world_bytes(world)
    monkeypatch.undo()
    with pytest.raises(persistence.UnsupportedSaveVersionError, match="sparse quad surface format version"):
        persistence.load_world_bytes(data)


def _packed_column_bytes():
    """A packed (empty, missing, present) column plus zip bytes holding its entry."""
    arrays = {}
    node = npz_save._pack_arrays("f", "p", [np.zeros((0, 3)), None, np.zeros((2, 2))], arrays)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as out:
        for name, arr in arrays.items():
            entry = io.BytesIO()
            np.save(entry, arr, allow_pickle=False)
            out.writestr(f"a/{name}.npy", entry.getvalue())
    return node, buf.getvalue()


def _thaw_packed(node, data):
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        return npz_save._thaw_packed(node, zf)


def test_packed_column_keeps_empty_arrays_distinct_from_missing():
    # An empty array and a missing one both have length 0: only the null bitmap
    # tells them apart (#596 review).
    node, data = _packed_column_bytes()

    back = _thaw_packed(node, data)

    assert isinstance(back[0], np.ndarray) and back[0].shape == (0, 3)
    assert back[1] is None
    assert back[2].shape == (2, 2)


def test_thaw_packed_rejects_a_retagged_dtype():
    node, data = _packed_column_bytes()
    node = dict(node, dtype="int32")

    with pytest.raises(persistence.CorruptSaveError, match="changed dtype"):
        _thaw_packed(node, data)


def test_thaw_packed_rejects_inconsistent_offsets():
    # The last item is shrunk with its shape, so every reshape fits but the cursor
    # stops short of the entry.
    node, data = _packed_column_bytes()
    node = dict(node, lengths=[0, 0, 2], shapes=[[0, 3], [], [1, 2]])

    with pytest.raises(persistence.CorruptSaveError, match="inconsistent offsets"):
        _thaw_packed(node, data)


def test_thaw_packed_rejects_an_item_that_does_not_fit_its_shape():
    node, data = _packed_column_bytes()
    node = dict(node, lengths=[1, 0, 4])

    with pytest.raises(persistence.CorruptSaveError, match="does not fit shape"):
        _thaw_packed(node, data)


def _first_with_key(node, key):
    if isinstance(node, dict):
        if key in node:
            return node
        for v in node.values():
            hit = _first_with_key(v, key)
            if hit is not None:
                return hit
    elif isinstance(node, list):
        for v in node:
            hit = _first_with_key(v, key)
            if hit is not None:
                return hit
    return None


def test_loading_a_v5_with_an_unknown_tag_raises(stepped_bytes):
    def retag(manifest):
        node = _first_with_key(manifest, "__npy__")
        node["__unwritten_future_tag__"] = node.pop("__npy__")

    with pytest.raises(persistence.CorruptSaveError, match="unknown tag"):
        persistence.load_world_bytes(_remanifested(stepped_bytes, retag))


def _dataclass_node(node, dotted):
    """The first manifest node encoding a `dotted` dataclass."""
    if isinstance(node, dict):
        if node.get("__dc__") == dotted:
            return node
        node = list(node.values())
    if isinstance(node, list):
        for v in node:
            hit = _dataclass_node(v, dotted)
            if hit is not None:
                return hit
    return None


@pytest.mark.parametrize(
    ("field", "loads"), [("lake_ice_trace", True), ("not_a_hydrology_field", False)],
    ids=["retired", "unknown"],
)
def test_a_retired_dataclass_field_is_dropped_but_an_unknown_one_still_fails(stepped_bytes, field, loads):
    # Saves before #757 carry `HydrologyFields.lake_ice_trace`, which this build no longer
    # declares. Their hydrology cache must still load, because the next step reads it (H9).
    def add_field(manifest):
        _dataclass_node(manifest, "app.hydroclimate.hydrology.HydrologyFields")["fields"][field] = None

    data = _remanifested(stepped_bytes, add_field)
    if loads:
        assert persistence.load_world_bytes(data).hydrology_cache is not None
    else:
        with pytest.raises(persistence.CorruptSaveError, match="changed shape"):
            persistence.load_world_bytes(data)


def test_loading_a_v5_with_a_bad_healpix_nside_raises(stepped_bytes):
    def spoil(manifest):
        # Current worlds have no CFD grid. Inject the legacy grid tag to
        # exercise its decoder through the full save-load path.
        manifest["world"]["atmosphere_cfd_state"] = {"__healpix_grid__": -4}

    with pytest.raises(persistence.CorruptSaveError, match="bad HEALPix nside"):
        persistence.load_world_bytes(_remanifested(stepped_bytes, spoil))


def test_loading_a_v5_with_an_oversized_healpix_nside_does_not_build_a_grid(monkeypatch):
    def unexpected_build(_nside):
        raise AssertionError("unbounded HEALPix grid allocation was reached")

    monkeypatch.setattr(npz_save.healpix_grid, "build", unexpected_build)
    with pytest.raises(persistence.CorruptSaveError, match="bad HEALPix nside"):
        npz_save.thaw({"__healpix_grid__": npz_save.MAX_V5_HEALPIX_NSIDE * 2}, None)


def test_oversized_v5_manifest_is_rejected_before_reading_it(monkeypatch):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:
        zf.writestr("manifest.json", b" " * (npz_save.MAX_V5_MANIFEST_BYTES + 1))
    data = buf.getvalue()

    read_manifest = False
    real_read = zipfile.ZipFile.read

    def track_read(zf, name, *args, **kwargs):
        nonlocal read_manifest
        read_manifest |= name == "manifest.json"
        return real_read(zf, name, *args, **kwargs)

    monkeypatch.setattr(zipfile.ZipFile, "read", track_read)
    with pytest.raises(persistence.CorruptSaveError, match="manifest exceeds"):
        persistence.load_world_bytes(data, enforce_size_limits=True)
    assert not read_manifest


def test_v5_total_uncompressed_limit_is_checked_before_reading_members(monkeypatch):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:
        zf.writestr("manifest.json", b"{}")
        zf.writestr("a/array.npy", b"x")
    data = bytearray(buf.getvalue())
    central = data.find(b"PK\x01\x02")
    assert central >= 0
    # The central directory is the declared uncompressed length source. The loader
    # must reject it without attempting to read the mismatched entry.
    struct.pack_into("<I", data, central + 24, npz_save.MAX_V5_UNCOMPRESSED_BYTES + 1)

    read_called = False
    real_read = zipfile.ZipFile.read

    def track_read(zf, name, *args, **kwargs):
        nonlocal read_called
        read_called = True
        return real_read(zf, name, *args, **kwargs)

    monkeypatch.setattr(zipfile.ZipFile, "read", track_read)
    with pytest.raises(persistence.CorruptSaveError, match="expands beyond"):
        persistence.load_world_bytes(bytes(data), enforce_size_limits=True)
    assert not read_called


def test_manifest_over_16_mib_loads_even_with_size_limits_enforced(stepped_bytes):
    # Regression test for #936: mature worlds had >16 MiB manifests and must load
    # both locally and on upload routes (`enforce_size_limits=True`).
    padding = "x" * (17 * 1024 * 1024)
    padded = _remanifested(stepped_bytes, lambda m: m.update({"_pad": padding}))
    with zipfile.ZipFile(io.BytesIO(padded)) as zf:
        assert zf.getinfo("manifest.json").file_size > 16 * 1024 * 1024
    loaded = persistence.load_world_bytes(padded, enforce_size_limits=True)
    assert loaded.steps_taken > 0


def test_local_load_allows_manifest_over_online_limit(stepped_bytes, monkeypatch):
    monkeypatch.setattr(npz_save, "MAX_V5_MANIFEST_BYTES", 1024)
    with pytest.raises(persistence.CorruptSaveError, match="manifest exceeds"):
        persistence.load_world_bytes(stepped_bytes, enforce_size_limits=True)
    loaded = persistence.load_world_bytes(stepped_bytes)
    assert loaded.steps_taken > 0


def test_stats_history_is_packed_in_arrays_and_round_trips(stepped_world):
    stepped_world.stats_history = [
        {"elapsed_years": 0.0, "plate_count": 4, "nullable": None, "nested": {"a": 1.5, "b": 2}},
        {"elapsed_years": 1e6, "plate_count": 5, "nullable": 3.5, "nested": {"a": 2.5}, "extra": "ok"},
        {"elapsed_years": 2e6, "plate_count": 5, "nullable": None, "nested": None},
        # A climate-off row: null scalar and an empty biome map (#1295).
        {"elapsed_years": 3e6, "plate_count": 5, "nullable": None, "nested": {}},
    ]
    data = persistence.save_world_bytes(stepped_world)
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        manifest = json.loads(zf.read("manifest.json"))
        assert "__stats_history__" in manifest["world"]["stats_history"]
        assert "a/world/stats_history.float64.npy" in zf.namelist()
        assert "a/world/stats_history.int64.npy" in zf.namelist()
    loaded = persistence.load_world_bytes(data)
    assert loaded.stats_history == stepped_world.stats_history


def test_loading_a_v5_with_duplicate_plate_ids_raises(stepped_bytes):
    def duplicate(manifest):
        manifest["plates"].append(manifest["plates"][0])

    with pytest.raises(persistence.CorruptSaveError, match="two plates with one id"):
        persistence.load_world_bytes(_remanifested(stepped_bytes, duplicate))


def test_bytes_attributes_fail_with_a_path(stepped_world):
    stepped_world.__dict__["_bytes_probe"] = b"nope"
    try:
        with pytest.raises(TypeError, match="_bytes_probe"):
            persistence.save_world_bytes(stepped_world)
    finally:
        del stepped_world.__dict__["_bytes_probe"]


def test_numpy_bytes_scalars_fail_with_a_path(stepped_world):
    stepped_world.__dict__["_bytes_probe"] = np.bytes_(b"nope")
    try:
        with pytest.raises(TypeError, match="_bytes_probe"):
            persistence.save_world_bytes(stepped_world)
    finally:
        del stepped_world.__dict__["_bytes_probe"]


def test_exact_profile_step_lands_on_identical_state():
    # The H9 gate at unit scale for the exact profile: stepping the loaded copy
    # matches stepping the world (the approximate profile has its own pin above).
    world = generate_world(seed=11, num_plates=2, node_density=0.5)
    step_world(world, 1_000_000)
    loaded = persistence.load_world_bytes(persistence.save_exact_bytes(world))
    step_world(world, 100_000)
    step_world(loaded, 100_000)

    assert state_hash(loaded) == state_hash(world)


def test_v5_load_backfills_a_field_added_after_the_save(stepped_bytes):
    manifest, _ = _manifest(stepped_bytes)
    assert "faults" in manifest["world"]

    data = _remanifested(stepped_bytes, lambda m: m["world"].pop("faults"))

    assert persistence.load_world_bytes(data).faults == []


def test_v5_load_backfills_initial_rock_age_records_for_an_older_save(stepped_bytes):
    data = _remanifested(stepped_bytes, lambda m: m["world"].pop("initial_rock_ages"))

    assert persistence.load_world_bytes(data).initial_rock_ages == {}


def test_compact_profile_drops_step_caches_and_rebuilds_the_current_climate_on_load(stepped_world):
    assert stepped_world.collision_polarity_frame is not None

    data = persistence.save_compact_bytes(stepped_world)
    loaded = persistence.load_world_bytes(data)

    assert loaded.erosion_cache is None
    assert loaded.hydrology_cache is None
    assert loaded.hydrology_cache_step == stepped_world.steps_taken
    assert loaded.atmosphere_cfd_state is None
    assert loaded.collision_polarity_frame is None
    # The compact save keeps the revision of the climate it omitted, so the loader solves it again
    # for that geometry; the other step caches rebuild on the first post-load step.
    assert loaded.climate_cache is not None
    assert loaded.climate_cache_step == loaded.steps_taken
    assert np.any(loaded.climate_cache.precipitation_mm > 0)


def test_compact_profile_never_solves_a_climate_for_a_world_without_one(stepped_world, monkeypatch):
    world = copy.deepcopy(stepped_world)
    world.simulate_climate_biomes = False
    world.steps_taken += 1
    data = persistence.save_compact_bytes(world)
    assert world.climate_cache is not None, "the save changed the source world"

    def fail(*_args, **_kwargs):
        pytest.fail("a climate was solved for a world with climate off")

    monkeypatch.setattr(climate, "compute_climate", fail)
    loaded = persistence.load_world_bytes(data)
    assert loaded.climate_cache is None and loaded.climate_cache_step is None
    loaded.simulate_climate_biomes = True
    assert climate.climate_availability(loaded) == "pending"


def _summarize(world):
    hydro = world.hydrology_cache
    return {
        "land_frac": 1.0 - float(hydro.is_ocean.mean()),
        "sea_level_m": float(world.sea_level_m),
    }


@pytest.mark.usefixtures("climate_on")
def test_compact_profile_step_lands_within_tolerance():
    # The approximate continuation gate: a compact load rebuilds its step-read caches
    # as it goes, landing close to but not on the uninterrupted state. Tolerances are
    # ~5x the land-fraction and ~4x the sea-level divergence measured on the reference
    # world (seed 42, density 1.0, 1 Myr + 100 kyr: 2.1e-4, 0.26 m) -- a tripwire for
    # the envelope, not an exactness proof (that is H9, on the default/exact profiles).
    world = generate_world(seed=42, node_density=1.0, cratons_first=False)
    step_world(world, 1_000_000)
    loaded = persistence.load_world_bytes(persistence.save_compact_bytes(world))
    step_world(world, 100_000)
    step_world(loaded, 100_000)

    assert state_hash(loaded) != state_hash(world)
    ref, got = _summarize(world), _summarize(loaded)
    assert abs(got["land_frac"] - ref["land_frac"]) <= 1e-3
    assert abs(got["sea_level_m"] - ref["sea_level_m"]) <= 1.0


def test_compact_save_is_smaller_than_default(stepped_world, stepped_bytes):
    assert len(persistence.save_compact_bytes(stepped_world)) < len(stepped_bytes)


@pytest.mark.usefixtures("climate_on")
def test_old_v5_atmosphere_state_is_dropped_on_load():
    world = generate_world(seed=3, num_plates=2, node_density=0.5, climate_density=0.5)
    world.wind_model = "cfd"
    fields = climate.compute_climate_cached(world)
    world.atmosphere_cfd_state = atmosphere_cfd.init_atmosphere_cfd(world, fields)

    data = persistence.save_world_bytes(world)
    manifest, archive = _manifest(data)
    with archive:
        assert manifest["world"]["atmosphere_cfd_state"] is not None
    loaded = persistence.load_world_bytes(data)

    assert loaded.wind_model == "cfd"
    assert loaded.atmosphere_cfd_state is None
    step_world(loaded, 100_000)
    assert loaded.atmosphere_cfd_state is None
    assert np.isfinite(loaded.sea_level_m)


def test_resolve_rejects_non_dataclass():
    with pytest.raises(persistence.CorruptSaveError, match="outside app"):
        npz_save._resolve("builtins.dict")
    with pytest.raises(persistence.CorruptSaveError, match="outside app"):
        npz_save._resolve("os.makedirs")


def test_resolve_rejects_external_module_before_importing_it(monkeypatch):
    imported = []
    monkeypatch.setattr(npz_save.importlib, "import_module", lambda name: imported.append(name))

    with pytest.raises(persistence.CorruptSaveError, match="outside app"):
        npz_save._resolve("untrusted_payload.Exploit")
    assert imported == []


@pytest.mark.parametrize("dotted", ["app.world.NoSuchClass", "app.no_such_module.SomeClass"])
def test_resolve_rejects_missing_app_class_as_corrupt(dotted):
    with pytest.raises(persistence.CorruptSaveError, match="unresolved class"):
        npz_save._resolve(dotted)


def test_loading_a_v5_naming_a_non_dataclass_raises(stepped_bytes):
    def retag(manifest):
        _first_with_key(manifest, "__dc__")["__dc__"] = "builtins.dict"

    with pytest.raises(persistence.CorruptSaveError, match="outside app"):
        persistence.load_world_bytes(_remanifested(stepped_bytes, retag))


def test_loading_a_v5_with_inconsistent_arrays_raises(stepped_bytes, monkeypatch):
    from app.hydroclimate import climate

    def drop_climate(manifest):
        manifest["world"]["climate_cache"] = None

    def boom(*args, **kwargs):
        raise ValueError("inconsistent test grid")

    monkeypatch.setattr(climate, "compute_climate", boom)

    with pytest.raises(persistence.CorruptSaveError, match="inconsistent arrays"):
        persistence.load_world_bytes(_remanifested(stepped_bytes, drop_climate))


def test_loading_a_v5_with_a_wrong_typed_climate_cache_raises(stepped_bytes):
    def spoil(manifest):
        manifest["world"]["climate_cache"] = [1, 2]

    with pytest.raises(persistence.CorruptSaveError, match="not climate fields"):
        persistence.load_world_bytes(_remanifested(stepped_bytes, spoil))


def test_loading_a_v5_plate_missing_its_surface_version_raises(stepped_bytes):
    def strip(manifest):
        del manifest["plates"][0]["_plate_surface_version"]

    with pytest.raises(persistence.CorruptSaveError, match="surface version"):
        persistence.load_world_bytes(_remanifested(stepped_bytes, strip))


def test_loading_a_v5_plate_with_a_junk_surface_version_raises(stepped_bytes):
    # The writer only ever emits ints; a string or bool version is tampering, not a
    # newer format, so it is corrupt rather than unsupported (#596 review).
    def spoil(manifest):
        manifest["plates"][0]["_plate_surface_version"] = "999"

    with pytest.raises(persistence.CorruptSaveError, match="surface version"):
        persistence.load_world_bytes(_remanifested(stepped_bytes, spoil))

    def spoil_bool(manifest):
        manifest["plates"][0]["_plate_surface_version"] = True

    with pytest.raises(persistence.CorruptSaveError, match="surface version"):
        persistence.load_world_bytes(_remanifested(stepped_bytes, spoil_bool))


def test_loading_a_v5_with_an_unresolvable_class_raises(stepped_bytes):
    def retag(manifest):
        _first_with_key(manifest, "__dc__")["__dc__"] = "no.such.module.Class"

    with pytest.raises(persistence.CorruptSaveError, match="outside app"):
        persistence.load_world_bytes(_remanifested(stepped_bytes, retag))


def test_loading_a_v5_missing_world_scalars_raises(stepped_bytes):
    def strip(manifest):
        manifest["world"].pop("seed")

    with pytest.raises(persistence.CorruptSaveError, match="missing world fields"):
        persistence.load_world_bytes(_remanifested(stepped_bytes, strip))


def _methods(data: bytes) -> set[int]:
    return {info.compress_type for info in zipfile.ZipFile(io.BytesIO(data)).infolist()}


def test_default_save_is_deflated_and_smaller_than_the_exact_save(stepped_world, stepped_bytes):
    assert _methods(stepped_bytes) == {zipfile.ZIP_DEFLATED}
    assert len(stepped_bytes) < 0.8 * len(persistence.save_exact_bytes(stepped_world))


def test_replay_and_compact_saves_stay_stored(stepped_world):
    assert _methods(persistence.save_exact_bytes(stepped_world)) == {zipfile.ZIP_STORED}
    assert _methods(persistence.save_compact_bytes(stepped_world)) == {zipfile.ZIP_STORED}


def test_a_stored_and_a_deflated_save_load_to_the_same_state(stepped_world):
    stored = npz_save.save_world_v5(stepped_world, profile="default")
    deflated = npz_save.save_world_v5(stepped_world, profile="default", compress=True)
    assert _methods(stored) == {zipfile.ZIP_STORED}
    assert state_hash(persistence.load_world_bytes(stored)) == state_hash(persistence.load_world_bytes(deflated))


def test_v5_load_backfills_missing_polarity_column_on_contact_fronts(stepped_bytes):
    manifest, _ = _manifest(stepped_bytes)
    assert manifest["world"]["contact_fronts"]["__dclist__"] == "app.contact_fronts.ContactFront"
    assert "polarity" in manifest["world"]["contact_fronts"]["cols"]

    def drop_polarity(m):
        m["world"]["contact_fronts"]["cols"].pop("polarity")

    loaded = persistence.load_world_bytes(_remanifested(stepped_bytes, drop_polarity))
    assert len(loaded.contact_fronts) > 0
    assert all(front.polarity is None for front in loaded.contact_fronts)


def test_v5_load_rejects_missing_required_or_unknown_contact_front_columns(stepped_bytes):
    def drop_length(m):
        m["world"]["contact_fronts"]["cols"].pop("length_m")

    def add_extra(m):
        cols = m["world"]["contact_fronts"]["cols"]
        cols["rogue_col"] = [0] * len(cols["front_id"])

    for mutator in (drop_length, add_extra):
        with pytest.raises(persistence.CorruptSaveError, match="changed fields"):
            persistence.load_world_bytes(_remanifested(stepped_bytes, mutator))


def test_populated_polarity_v5_round_trips_and_continues_exact():
    world = generate_world(seed=42, num_plates=4, node_density=0.5, climate_density=0.5, fluid_density=0.5)
    world.simulate_climate_biomes = False
    for _ in range(3):
        step_world(world, 1_000_000)
    if not any(f.polarity is not None for f in world.contact_fronts):
        # Ensure at least one ContactFront holds a populated CollisionPolarity for H9 check.
        from app.contact_fronts import CollisionPolarity

        f = world.contact_fronts[0]
        f.polarity = CollisionPolarity(
            lower_plate_id=f.plate_ids[0],
            source="fallback",
            ambiguous=False,
            fallback_basis="plate_id",
            votes={"consumption": 0.0, "slab": 0.0, "arc": 0.0},
            established_years=world.elapsed_years,
            last_contact_years=world.elapsed_years,
        )
    saved = persistence.save_exact_bytes(world)
    loaded = persistence.load_world_bytes(saved)
    step_world(world, 100_000)
    step_world(loaded, 100_000)
    assert state_hash(loaded) == state_hash(world)


@pytest.mark.parametrize("year_length", [1.0, 4.0])
def test_v5_load_backfills_missing_forcing_year_length(year_length):
    from dataclasses import replace

    from app import planet
    from app.hydroclimate import sea_ice

    world = generate_world(seed=11, num_plates=2, node_density=0.5)
    world.simulate_climate_biomes = True
    world.year_length_earth_years = year_length
    step_world(world, 1_000_000)

    cache = world.climate_cache
    assert cache is not None and cache.forcing is not None
    # Adjust SST on ocean cells so diagnosed air temperature crosses the P=1 vs P=4 threshold.
    heating = climate.compute_heating_index(cache.lat_deg, cache.forcing.effective_axial_tilt_deg, 1.0)
    ocean_base = planet.scale_radiative_temperature_c(
        climate.WATER_TEMP_MIN_C + climate.WATER_TEMP_RANGE_C * heating[:, None],
        cache.forcing.radiative_factor,
    )
    land_base = planet.scale_radiative_temperature_c(
        climate.LAND_TEMP_MIN_C + climate.LAND_TEMP_RANGE_C * heating[:, None],
        cache.forcing.radiative_factor,
    )
    cache.ocean_temperature_c = np.where(
        cache.is_ocean,
        -1.5 - (land_base - ocean_base),
        cache.ocean_temperature_c,
    )
    expected_forcing = replace(cache.forcing, year_length_earth_years=year_length)
    expected_biomes = climate.classify_surface_biomes(
        world, cache.lat_deg, cache.elevation_m, cache.is_ocean,
        cache.air_temperature_c, cache.ocean_temperature_c, cache.precipitation_mm,
        forcing=expected_forcing,
    )
    # Write pre-#1290 stale classes (computed with forcing year_length=1.0) before saving.
    stale_forcing = replace(cache.forcing, year_length_earth_years=1.0)
    stale_biomes = climate.classify_surface_biomes(
        world, cache.lat_deg, cache.elevation_m, cache.is_ocean,
        cache.air_temperature_c, cache.ocean_temperature_c, cache.precipitation_mm,
        forcing=stale_forcing,
    )
    if year_length == 4.0:
        assert not np.array_equal(stale_biomes, expected_biomes)
    cache.biome_ids = stale_biomes.copy()
    raw = persistence.save_world_bytes(world)

    def drop_year_length(m):
        m["world"]["climate_cache"]["fields"]["forcing"]["fields"].pop("year_length_earth_years")

    loaded = persistence.load_world_bytes(_remanifested(raw, drop_year_length))
    assert loaded.climate_cache is not None
    assert loaded.climate_cache.forcing is not None
    assert loaded.climate_cache.forcing.year_length_earth_years == pytest.approx(year_length)
    np.testing.assert_array_equal(loaded.climate_cache.biome_ids, expected_biomes)
    if year_length == 1.0:
        np.testing.assert_array_equal(loaded.climate_cache.biome_ids, stale_biomes)

    # Grid and point sea ice match fresh ClimateForcing.from_world immediately on load.
    fresh_forcing = climate.ClimateForcing.from_world(loaded)
    lc = loaded.climate_cache
    loaded_grid = sea_ice.climate_grid_balance(
        loaded, lc.lat_deg, lc.ocean_temperature_c, lc.is_ocean, forcing=lc.forcing,
    )
    fresh_grid = sea_ice.climate_grid_balance(
        loaded, lc.lat_deg, lc.ocean_temperature_c, lc.is_ocean, forcing=fresh_forcing,
    )
    np.testing.assert_array_equal(loaded_grid.perennial, fresh_grid.perennial)
    np.testing.assert_array_equal(loaded_grid.fraction, fresh_grid.fraction)

    # Point sea-ice path (sample_smooth -> balance_at) at ocean cell centers agrees with grid.
    lats_2d, lons_2d = np.broadcast_arrays(lc.lat_deg[:, None], lc.lon_deg[None, :])
    ocean_mask = lc.is_ocean
    loaded_point = sea_ice.sample_smooth(loaded, lc, lats_2d[ocean_mask], lons_2d[ocean_mask], np.ones(int(ocean_mask.sum()), dtype=bool))
    np.testing.assert_array_equal(loaded_point.perennial, fresh_grid.perennial[ocean_mask])
    np.testing.assert_allclose(loaded_point.fraction, fresh_grid.fraction[ocean_mask], atol=1e-12)
    if year_length == 4.0:
        stale_grid = sea_ice.climate_grid_balance(
            loaded, lc.lat_deg, lc.ocean_temperature_c, lc.is_ocean,
            forcing=replace(lc.forcing, year_length_earth_years=1.0),
        )
        assert not np.array_equal(loaded_point.perennial, stale_grid.perennial[ocean_mask])

    # Resave and reload keeps the backfilled forcing, classes, and point sea ice unchanged.
    reloaded = persistence.load_world_bytes(persistence.save_world_bytes(loaded))
    assert reloaded.climate_cache.forcing.year_length_earth_years == pytest.approx(year_length)
    np.testing.assert_array_equal(reloaded.climate_cache.biome_ids, loaded.climate_cache.biome_ids)
    rc = reloaded.climate_cache
    reloaded_point = sea_ice.sample_smooth(reloaded, rc, lats_2d[ocean_mask], lons_2d[ocean_mask], np.ones(int(ocean_mask.sum()), dtype=bool))
    np.testing.assert_array_equal(reloaded_point.perennial, fresh_grid.perennial[ocean_mask])
    np.testing.assert_allclose(reloaded_point.fraction, fresh_grid.fraction[ocean_mask], atol=1e-12)
