"""Plot the saved samples from pangaea_motion.py (#1191), with optional local time series.

    PYTHONPATH=backend backend/.venv/bin/python bin/debug/pangaea_figure.py "$DATA" \
        --png docs/data/pangaea.png --gif "$DATA/pangaea.gif"
"""

import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from app import real_plates
from pangaea_motion import preset_sketch

ARMS = ("preset", "stored", "fitted")
LABELS = ("Starting map", "Preset, background flow off", "Slabs + built-in flow", "Slabs + fitted flow")
INK = "#173348"
TEAL = "#00766A"
GOLD = "#D3833C"
SLATE = "#8E9CBD"
OCEAN = "#E9F0F4"
BG = "#FFFFFF"


def text(draw, x, y, label, size, color=INK, anchor="lt"):
    draw.text((x, y), label, font=ImageFont.load_default(size=size), fill=color, anchor=anchor)


def panel(draw, canvas, x, y, label, land, earth, row):
    text(draw, x, y, label, 28)
    text(draw, x + 720, y, f"{row['iou']:.1%} overlap", 26, TEAL, "rt")
    y += 42
    # The maps show the half-degree samples. Scores use the equal-area grid instead.
    colors = np.array([list(bytes.fromhex(c[1:])) for c in (OCEAN, GOLD, SLATE, TEAL)], dtype=np.uint8)
    canvas.paste(Image.fromarray(colors[land.astype(int) + 2 * earth.astype(int)]), (x, y))
    draw.line([(x, y + 180), (x + 719, y + 180)], fill="#F7FAFC", width=1)


def figure(folder, scores, index, earth):
    canvas = Image.new("RGB", (1560, 1070), BG)
    draw = ImageDraw.Draw(canvas)
    myr = scores[0][index]["myr"]
    text(draw, 42, 28, "Pangaea   /   Land compared with modern Earth", 39)
    text(draw, 1518, 32, f"{myr} million years elapsed", 31, TEAL, "rt")
    for x, color, label in [(42, TEAL, "Land on both maps"), (355, GOLD, "Simulation only"),
                            (634, SLATE, "Modern Earth only"), (955, OCEAN, "Ocean on both maps")]:
        draw.rectangle((x, 94, x + 25, 119), fill=color)
        text(draw, x + 36, 96, label, 23)
    panels = [(ARMS[0], scores[0][0])] + [(arm, rows[index]) for arm, rows in zip(ARMS, scores, strict=True)]
    for i, (arm, row) in enumerate(panels):
        with np.load(folder / arm / f"{row['myr']}.npz") as data:
            land = data["land"]
        panel(draw, canvas, 42 + 756 * (i % 2), 158 + 438 * (i // 2), LABELS[i], land, earth, row)
    text(draw, 42, 1024, "Seed 6   /   Equirectangular maps   /   Overlap measures shared land as a fraction of land on either map", 23)
    return canvas


def starting_land(earth, land):
    """Check whether the Eurasian interior was already missing from the parsed sketch."""
    grid, codes = real_plates.load_plate_owner_grid()
    mask = earth & (grid[1::2, 1::2] == codes.index("eu"))
    area = mask * np.sin(np.pi * (np.arange(len(mask)) + 0.5) / len(mask))[:, None]
    return dict(sketch=float((area * preset_sketch().land).sum() / area.sum()),
                generated=float((area * land).sum() / area.sum()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--png", type=Path, required=True)
    parser.add_argument("--gif", type=Path)
    parser.add_argument("--scores", type=Path)
    args = parser.parse_args()
    runs = [json.loads((args.folder / a / "scores.json").read_text()) for a in ARMS]
    scores = [r["rows"] for r in runs]
    earth = real_plates.load_real_land_mask()[5::10, 5::10]
    for i, arm in enumerate(ARMS):
        assert [r["myr"] for r in scores[i]] == list(range(0, 201, 10))
        with np.load(args.folder / arm / "0.npz") as start, np.load(args.folder / ARMS[0] / "0.npz") as first:
            np.testing.assert_array_equal(start["land"], first["land"])
        # Check projection and indexing with the cosine-weighted raster in the figure.
        for r in scores[i]:
            with np.load(args.folder / arm / f"{r['myr']}.npz") as data:
                land = data["land"]
            weights = np.sin(np.pi * (np.arange(len(earth)) + 0.5) / len(earth))
            iou = weights @ (land & earth).sum(axis=1) / (weights @ (land | earth).sum(axis=1))
            if abs(iou - r["iou"]) > 0.01:
                raise ValueError(f"Map and area samples disagree at {arm} {r['myr']} Myr")
    figure(args.folder, scores, -1, earth).save(args.png, optimize=True)
    if args.scores:
        with np.load(args.folder / ARMS[0] / "0.npz") as first:
            report = dict(eurasian_land_recovered=starting_land(earth, first["land"]), runs=runs)
        args.scores.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    if args.gif:
        frames = [figure(args.folder, scores, i, earth) for i in range(len(scores[0]))]
        frames[0].save(args.gif, save_all=True, append_images=frames[1:], duration=[750] * (len(frames) - 1) + [3500],
                       loop=0, optimize=True)


if __name__ == "__main__":
    main()
