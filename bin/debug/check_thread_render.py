"""Compare source and decoded RGB for #1409, one fresh process per setting.

    PYTHONPATH=backend MANTLE_BLOOM_THREADS=1 backend/.venv/bin/python \
        bin/debug/check_thread_render.py <settled-save>

Repeat with auto and 4 using the same save and codec build. Check the compute
budget before each run. Compare each hash across modes, since H.264 is lossy.
"""
import argparse
import hashlib
import io
import json
import math
from pathlib import Path

from app import compute_threads

import av
import numpy as np
from PIL import Image

from app import mp4_encoder, persistence, render_image


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("save", type=Path)
    args = parser.parse_args()
    with args.save.open("rb") as f:
        world = persistence.load_world_file(f)
    source = hashlib.sha256()
    decoded = hashlib.sha256()
    encoder = mp4_encoder.Mp4FrameEncoder(640, 360)
    angles = (0, 0.03, 0.06, 0.09, 0.12)
    try:
        for angle in angles:
            c, s = math.cos(angle), math.sin(angle)
            rotation = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])
            png = render_image.render_png(world, "eckert4", "elevation", 640, 360, rotation)
            rgb = np.asarray(Image.open(io.BytesIO(png)).convert("RGB"))
            source.update(rgb.tobytes())
            encoder.add_rgb(rgb)
        encoder.flush()
    finally:
        encoder.close()
    count = 0
    with av.open(io.BytesIO(encoder.getvalue())) as video:
        for frame in video.decode(video=0):
            decoded.update(frame.to_ndarray(format="rgb24").tobytes())
            count += 1
    if count != len(angles):
        raise RuntimeError(f"Decoded {count} of {len(angles)} frames")
    print(json.dumps(dict(threads=compute_threads.LIMIT or "auto", frames=count,
                          source=source.hexdigest(), decoded=decoded.hexdigest())))


if __name__ == "__main__":
    main()
