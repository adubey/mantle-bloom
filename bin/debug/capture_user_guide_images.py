"""Capture the simulation-model user-guide screenshots into docs/img/user-guide/.

World maps are rendered with render_image.render_png (Behrmann, 1400x770) from the
imported Earth world ~/Documents/Mantle-Bloom Saves/earth-etopo2022.bloom, with no
generation or stepping, so the run stays light. Range frames (glaciers, rivers and
lakes) come from the /range MountainRange model at 2 km (n=500), hillshaded from the
frame arrays; the glacier GIF steps the same seed at +2, -3 and -8 C.

Usage: backend/.venv/bin/python bin/debug/capture_user_guide_images.py
"""

from __future__ import annotations

import base64
import os
import sys
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

OUT = Path(__file__).resolve().parents[1] / "docs/img/user-guide"
WORLD_VIEWS = [
    ("plates", "plates.png"),
    ("elevation", "lakes-rivers-world.png"),
    ("precipitation", "rain.png"),
    ("wind", "wind.png"),
    ("oceanCurrents", "ocean-currents.png"),
    ("temperature", "temperature.png"),
    ("combined", "combined.png"),
    ("hc", "lithosphere-hc.png"),
    ("hm", "lithosphere-hm.png"),
    ("plumes", "plumes.png"),
    ("craton", "craton.png"),
    ("geomorph", "geomorph.png"),
    ("platesDetail", "elevation-points.png"),
    ("biome", "biome.png"),
]


def _hillshade(z: np.ndarray, dx: float) -> np.ndarray:
    gy, gx = np.gradient(z, dx)
    slope = np.arctan(np.hypot(gx, gy))
    aspect = np.arctan2(-gy, gx)
    az, alt = np.radians(315), np.radians(45)
    hs = np.sin(alt) * np.cos(slope) + np.cos(alt) * np.sin(slope) * np.cos(az - aspect)
    return np.clip(hs, 0, 1)


def _render_range(model, path: Path) -> None:
    z, ice, lake, q = (model.z.astype(float), model.ice, model.lake,
                       model.discharge.astype(float))
    t = np.clip((z - 200) / 4500, 0, 1)
    base = np.stack([0.35 + 0.4 * t, 0.42 + 0.3 * t, 0.28 + 0.15 * t], -1)
    base[z < 400] = [0.55, 0.6, 0.4]
    img = base * (0.45 + 0.65 * _hillshade(z, model.dx)[..., None])
    img[lake > 0.5] = [0.25, 0.45, 0.75]
    if (q > 0).any():
        img[q > max(300.0, np.percentile(q[q > 0], 92))] = [0.35, 0.65, 0.95]
    img[ice > 5] = [0.92, 0.96, 1.0]
    Image.fromarray((np.clip(img, 0, 1) * 255).astype(np.uint8)[::-1]).save(path)
    print(f"{path}: {model.stats()}")


def main() -> None:
    from app import range_model, render_image
    from app.persistence import load_world_bytes

    OUT.mkdir(parents=True, exist_ok=True)
    bloom = Path(os.environ.get("MANTLE_BLOOM_EARTH_BLOOM", Path.home() / "Documents/Mantle-Bloom Saves/earth-etopo2022.bloom"))
    world = load_world_bytes(bloom.read_bytes())
    print(f"world: {len(world.plates)} plates, sea level {world.sea_level_m:.0f} m")
    for view, fname in WORLD_VIEWS:
        png = render_image.render_png(world, "behrmann", view, 1400, 770)
        (OUT / fname).write_bytes(png)
        print(f"{view} -> {fname} ({len(png) // 1024} KB)")

    from app import cross_section

    b64, _meta = cross_section.render_png_base64(
        world, 20.0, 400, 1400, 700, show_boundaries=True, show_plumes=True)
    (OUT / "lithosphere-side.png").write_bytes(base64.b64decode(b64))
    print("cross-section -> lithosphere-side.png")

    initial = range_model.MountainRange(n=500, seed=1)
    _render_range(initial, OUT / "range-initial.png")

    frames = []
    for temp, label in [(2.0, "warm"), (-3.0, "cool"), (-8.0, "cold")]:
        model = range_model.MountainRange(
            n=500, seed=1,
            controls=range_model.RangeControls(temperature_offset_c=temp))
        for _ in range(60):
            model.step(20_000.0)
        path = OUT / f"glacier-{label}.png"
        _render_range(model, path)
        frames.append(Image.open(path).convert("RGB"))
    points = Image.open(OUT / "elevation-points.png")
    w, h = points.size
    zoom = points.crop((int(w * 0.28), int(h * 0.30), int(w * 0.52), int(h * 0.72)))
    zoom.resize((zoom.width * 3, zoom.height * 3), Image.NEAREST).save(
        OUT / "elevation-points-zoom.png")
    print("points zoom -> elevation-points-zoom.png")

    frames[0].save(OUT / "glacier-march.gif", save_all=True,
                   append_images=frames[1:], duration=900, loop=0)

    wet = range_model.MountainRange(
        n=500, seed=1,
        controls=range_model.RangeControls(temperature_offset_c=4.0,
                                           rainfall_m_per_yr=2.0))
    for _ in range(80):
        wet.step(20_000.0)
    _render_range(wet, OUT / "range-rivers-lakes.png")


if __name__ == "__main__":
    main()
