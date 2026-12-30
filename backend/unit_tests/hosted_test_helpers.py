"""Shared checkpoint fixtures for hosted app and simulator integration tests."""

import base64

from app import checkpoint, public_view

WORLD_ID = "a" * 32
REVISION = "aabbccdd-5"
PATH = f"/public/worlds/{WORLD_ID}"
PNG = b"\x89PNG\r\n\x1a\npreview"


def checkpoint_fixture(tmp_path, monkeypatch):
    monkeypatch.setenv(checkpoint.CHECKPOINT_DIR_ENV, str(tmp_path))
    root = checkpoint.CheckpointStore(tmp_path)
    record = {
        "world_id": WORLD_ID,
        "name": "Sleep test",
        "is_public": True,
        "is_default": True,
        "created_at": 1.0,
        "updated_at": 1.0,
    }
    root.save_index([record])
    store = root.for_world(WORLD_ID)
    store.directory.mkdir(parents=True)
    store.world_path.write_bytes(b"checkpoint")
    world = {"revision": REVISION, "seed": 7, "elapsed_years": 100_000.0, "climate_availability": "available"}
    store.save_hosted_summary(world)
    store.save_viewer_image(
        {
            "version": checkpoint.VIEWER_IMAGE_VERSION,
            "generation": store.world_generation(),
            "key": {
                "seed": 7,
                "elapsed_years": 100_000.0,
                "view": public_view.GUEST_DEFAULT_VIEW,
                "width": public_view.GUEST_DEFAULT_WIDTH,
                "height": public_view.GUEST_DEFAULT_HEIGHT,
                "rotation": list(public_view.GUEST_IDENTITY_ROTATION),
                "climate_availability": "available",
            },
            "image_base64": base64.b64encode(PNG).decode(),
        }
    )
    return root, record, store
