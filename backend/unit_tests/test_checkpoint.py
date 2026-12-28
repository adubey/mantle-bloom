import json
import os

import pytest
from app import checkpoint, persistence
from app.checkpoint import CheckpointStore, RunStatus
from app.world import generate_world


@pytest.fixture(scope="module")
def world():
    return generate_world(seed=5, num_plates=2, node_density=0.5)


def test_world_and_status_round_trip(tmp_path, world):
    store = CheckpointStore(tmp_path)
    store.save_world(world)
    store.save_status(RunStatus(running=True, step_years=250_000.0))

    loaded, status = CheckpointStore(tmp_path).load()

    assert loaded is not world
    assert (loaded.seed, loaded.elapsed_years, len(loaded.plates)) == (world.seed, world.elapsed_years, len(world.plates))
    assert status == RunStatus(running=True, step_years=250_000.0)
    # An ordinary save, so the owner can download it and open it like any other.
    assert persistence.load_world_bytes(store.world_path.read_bytes()).seed == world.seed


def test_no_checkpoint_starts_empty_and_stopped(tmp_path, caplog):
    assert CheckpointStore(tmp_path / "new").load() == (None, RunStatus())
    assert "no saved world" in caplog.text


def test_unreadable_world_is_set_aside_and_a_running_status_stays_stopped(tmp_path, caplog):
    store = CheckpointStore(tmp_path)
    store.world_path.write_bytes(b"not a save")
    store.save_status(RunStatus(running=True, step_years=1_000.0))

    loaded, status = store.load()

    assert loaded is None
    assert status == RunStatus(running=False, step_years=1_000.0)
    assert store.load()[1] == status
    assert not store.world_path.exists()
    assert [p.read_bytes() for p in tmp_path.glob("world.mbworld.invalid-*")] == [b"not a save"]
    assert "can't load" in caplog.text and "staying stopped" in caplog.text


@pytest.mark.parametrize(
    "contents",
    ["{", json.dumps({"version": 1, "running": "yes", "step_years": 1.0}),
     json.dumps({"version": 1, "running": True, "step_years": -5}),
     json.dumps({"version": 99, "running": True, "step_years": 1.0})],
)
def test_unreadable_status_stays_stopped(tmp_path, world, caplog, contents):
    store = CheckpointStore(tmp_path)
    store.save_world(world)
    store.status_path.write_text(contents)

    loaded, status = store.load()

    assert loaded is not None
    assert status == RunStatus()
    assert "can't read" in caplog.text


def test_a_write_cut_off_partway_leaves_the_previous_checkpoint(tmp_path, world, monkeypatch):
    store = CheckpointStore(tmp_path)
    store.save_world(world)
    before = store.world_path.read_bytes()
    world.elapsed_years += 1.0

    def dies(fd):
        raise OSError("disk full")

    monkeypatch.setattr(os, "fsync", dies)
    with pytest.raises(OSError):
        store.save_world(world)
    monkeypatch.undo()
    world.elapsed_years -= 1.0

    assert store.world_path.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["world.mbworld"]


def test_writes_left_by_a_killed_process_are_removed_at_startup(tmp_path, world, caplog):
    store = CheckpointStore(tmp_path)
    store.save_world(world)
    (tmp_path / ".checkpoint-abc123").write_bytes(b"half a world")

    loaded, _ = store.load()

    assert loaded.seed == world.seed
    assert sorted(p.name for p in tmp_path.iterdir()) == ["world.mbworld"]
    assert "cut off" in caplog.text


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write to a read-only directory")
def test_an_unwritable_directory_fails_at_startup(tmp_path):
    # Rather than at the first checkpoint, after the deploy's health check has passed (#376).
    tmp_path.chmod(0o500)
    try:
        with pytest.raises(PermissionError):
            CheckpointStore(tmp_path).load()
    finally:
        tmp_path.chmod(0o700)


def test_registry_index_round_trip_and_per_world_stores(tmp_path, world):
    root = CheckpointStore(tmp_path)
    assert root.load_index() is None  # no index yet: a legacy directory
    records = [
        {"world_id": "a" * 32, "name": "A", "is_public": True, "created_at": 1.0, "updated_at": 2.0},
        {"world_id": "b" * 32, "name": "B", "is_public": False, "created_at": 3.0, "updated_at": 4.0},
    ]
    root.save_index(records)
    assert root.load_index() == records
    # Each world's checkpoint lives in its own subdirectory.
    root.for_world("a" * 32).save_world(world)
    root.for_world("a" * 32).save_status(RunStatus(running=True, step_years=10.0))
    loaded, status = root.for_world("a" * 32).load()
    assert (loaded.seed, status.running) == (world.seed, True)
    assert root.for_world("b" * 32).load() == (None, RunStatus())


def test_unreadable_registry_index_raises(tmp_path):
    (tmp_path / checkpoint.WORLDS_INDEX_FILE).write_text("not json")
    with pytest.raises(checkpoint.RegistryIndexError):
        CheckpointStore(tmp_path).load_index()


def test_suspicious_world_ids_fail_closed(tmp_path):
    # A tampered worlds.json must not turn for_world/rmtree into a path
    # traversal: only uuid4-hex IDs reach per-world directories, and a bad ID in
    # the index fails closed like any other corrupt index.
    root = CheckpointStore(tmp_path)
    with pytest.raises(checkpoint.RegistryIndexError):
        root.for_world("../../escape")
    with pytest.raises(checkpoint.RegistryIndexError):
        root.for_world("A" * 32)
    root.save_index([
        {"world_id": "../tampered", "name": "X", "is_public": False, "created_at": 0.0, "updated_at": 0.0}
    ])
    with pytest.raises(checkpoint.RegistryIndexError):
        root.load_index()


@pytest.mark.parametrize("field,value", [
    ("name", 42),
    ("is_public", "yes"),
    ("created_at", "garbage"),
    ("updated_at", True),
])
def test_garbage_metadata_types_fail_closed(tmp_path, field, value):
    # Timestamps are read with float() at restore outside any try: a garbage one
    # that passed validation would fail startup for every world. Reject it with
    # the index instead, like any other corruption.
    root = CheckpointStore(tmp_path)
    record = {"world_id": "a" * 32, "name": "A", "is_public": True, "created_at": 1.0, "updated_at": 2.0}
    record[field] = value
    root.save_index([record])
    with pytest.raises(checkpoint.RegistryIndexError):
        root.load_index()


def test_nonfinite_viewer_rotation_in_index_fails_closed(tmp_path):
    # Review on #756: Python's json accepts NaN/Infinity, and the PATCH route
    # rejects a non-finite shared rotation -- a crafted index must not smuggle
    # one past restore into the public state JSON.
    root = CheckpointStore(tmp_path)
    record = {
        "world_id": "a" * 32, "name": "A", "is_public": True, "created_at": 1.0, "updated_at": 2.0,
        "viewer_rotation": [float("nan")] * 9,
    }
    root.save_index([record])
    with pytest.raises(checkpoint.RegistryIndexError):
        root.load_index()


def test_directory_comes_from_the_env_or_the_railway_volume(monkeypatch, tmp_path):
    monkeypatch.delenv(checkpoint.CHECKPOINT_DIR_ENV, raising=False)
    monkeypatch.delenv(checkpoint.RAILWAY_VOLUME_ENV, raising=False)
    assert CheckpointStore.from_env() is None
    monkeypatch.setenv(checkpoint.RAILWAY_VOLUME_ENV, str(tmp_path / "volume"))
    assert CheckpointStore.from_env().directory == tmp_path / "volume"
    monkeypatch.setenv(checkpoint.CHECKPOINT_DIR_ENV, str(tmp_path / "explicit"))
    assert CheckpointStore.from_env().directory == tmp_path / "explicit"


def test_viewer_image_round_trip_clear_and_garbage(tmp_path):
    # #755: the default world's ready /view image survives a restart on disk,
    # beside its world checkpoint. Anything unexpected reads as no image.
    store = CheckpointStore(tmp_path)
    entry = {
        "version": 1,
        "key": {"seed": 7, "elapsed_years": 3.0, "view": "combined", "width": 2200, "height": 1222},
        "image_base64": "png",
    }
    assert store.load_viewer_image() is None
    store.save_viewer_image(entry)
    assert CheckpointStore(tmp_path).load_viewer_image() == entry
    (tmp_path / checkpoint.VIEWER_IMAGE_FILE).write_bytes(b"not json{{")
    assert store.load_viewer_image() is None
    store.save_viewer_image(entry)
    store.clear_viewer_image()
    assert store.load_viewer_image() is None
    store.clear_viewer_image()  # a missing file must not raise either


def test_concurrent_viewer_image_writes_leave_one_whole_entry(tmp_path):
    # #755: a single writer lock means racing renders never interleave into a
    # torn file: the reader always gets one writer's complete entry.
    import threading

    store = CheckpointStore(tmp_path)
    entries = [
        {"version": 1, "key": {"seed": n}, "image_base64": f"png{n}"} for n in range(8)
    ]
    threads = [threading.Thread(target=store.save_viewer_image, args=(entry,)) for entry in entries]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    assert store.load_viewer_image() in entries


def test_animation_progress_round_trip_and_clear(tmp_path):
    # #638: an interrupted animation run's recovery record must survive a reload and
    # vanish once cleared (a finished run's video exists, so nothing is recoverable).
    from app.checkpoint import ANIMATION_PROGRESS_FILE

    store = CheckpointStore(tmp_path)
    assert store.load_animation_progress() is None
    payload = {
        "completed_frames": 7, "total_frames": 20, "steps_per_frame": 10,
        "step_years": 100_000, "projection": "eckert4", "view": "elevation",
        "width": 64, "height": 64,
    }
    store.save_animation_progress(payload)
    assert (tmp_path / ANIMATION_PROGRESS_FILE).exists()
    assert CheckpointStore(tmp_path).load_animation_progress() == payload
    store.clear_animation_progress()
    assert store.load_animation_progress() is None


def test_animation_progress_ignores_garbage(tmp_path):
    # Advisory only: anything unexpected reads as "nothing to recover", never raises.
    from app.checkpoint import ANIMATION_PROGRESS_FILE

    store = CheckpointStore(tmp_path)
    (tmp_path / ANIMATION_PROGRESS_FILE).write_bytes(b"not json{{")
    assert store.load_animation_progress() is None
    (tmp_path / ANIMATION_PROGRESS_FILE).write_bytes(b"[1, 2]")
    assert store.load_animation_progress() is None
    store.clear_animation_progress()  # a missing file must not raise either
    assert store.load_animation_progress() is None


@pytest.mark.parametrize("failure", [OSError, MemoryError, persistence.UnsupportedSaveVersionError])
def test_unavailable_checkpoint_is_not_quarantined(monkeypatch, tmp_path, failure):
    store = CheckpointStore(tmp_path)
    store.world_path.write_bytes(b"preserve")

    def unavailable(_file):
        if failure is persistence.UnsupportedSaveVersionError:
            raise failure("new version")
        raise persistence.CorruptSaveError("decode failed") from failure("temporary failure")

    monkeypatch.setattr(persistence, "load_world_file", unavailable)
    with pytest.raises(OSError):
        store.load()
    assert store.world_path.read_bytes() == b"preserve"


def test_zip_footer_io_error_preserves_the_checkpoint(tmp_path, monkeypatch):
    from app.world import World

    store = CheckpointStore(tmp_path)
    store.save_world(World(seed=12))
    original = open

    class UnavailableFooter:
        def __init__(self, file):
            self.file = file

        def __getattr__(self, name):
            return getattr(self.file, name)

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            self.file.close()

        def seek(self, offset, whence=0):
            if offset == -22 and whence == 2:
                raise OSError("volume busy")
            return self.file.seek(offset, whence)

    with monkeypatch.context() as patch:
        patch.setattr(checkpoint, "open", lambda *args: UnavailableFooter(original(*args)), raising=False)
        with pytest.raises(OSError):
            store.load()
    assert store.load()[0].seed == 12


def test_lazy_load_keeps_an_inflight_status_write(tmp_path, monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from app.world import World

    store = CheckpointStore(tmp_path)
    store.save_world(World(seed=9))
    writing, release = threading.Event(), threading.Event()
    replace = os.replace

    def pause(src, dst):
        writing.set()
        assert release.wait(5)
        replace(src, dst)

    monkeypatch.setattr(os, "replace", pause)
    with ThreadPoolExecutor(1) as pool:
        stop = pool.submit(store.save_status, RunStatus(False, 22))
        try:
            assert writing.wait(5)
            assert store.load()[0].seed == 9
        finally:
            release.set()
        stop.result()
    assert store.load_status().step_years == 22


def test_truncated_zip_is_corrupt_not_a_transient_seek_error(tmp_path):
    store = CheckpointStore(tmp_path)
    store.world_path.write_bytes(b"PK\x03\x04")
    assert store.load()[0] is None
    assert not store.world_path.exists()
