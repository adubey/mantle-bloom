"""Plot the saved samples from pangaea_motion.py (#1191), with optional local time series.

    PYTHONPATH=backend backend/.venv/bin/python bin/debug/pangaea_figure.py "$DATA" \
        --png docs/data/pangaea.png --gif "$DATA/pangaea.gif"
For the 200 Ma reconstruction, pass --reconstructed and its parent output directory.
"""

import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from app import contact_fronts, pangaea, persistence, real_plates, worldsketch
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


def page(myr):
    canvas = Image.new("RGB", (1560, 1070), BG)
    draw = ImageDraw.Draw(canvas)
    text(draw, 42, 28, "Pangaea   /   Land compared with modern Earth", 39)
    text(draw, 1518, 32, f"{myr} million years elapsed", 31, TEAL, "rt")
    for x, color, label in [(42, TEAL, "Land on both maps"), (355, GOLD, "Simulation only"),
                            (634, SLATE, "Modern Earth only"), (955, OCEAN, "Ocean on both maps")]:
        draw.rectangle((x, 94, x + 25, 119), fill=color)
        text(draw, x + 36, 96, label, 23)
    return canvas, draw


def figure(folder, scores, index, earth):
    canvas, draw = page(scores[0][index]["myr"])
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


def verify(folder, rows, earth):
    if [r["myr"] for r in rows] != list(range(0, 201, 10)):
        raise ValueError("Incomplete trajectory")
    # Check projection and indexing with the cosine-weighted raster in the figure.
    for r in rows:
        with np.load(folder / f"{r['myr']}.npz") as data:
            land = data["land"]
        weights = np.sin(np.pi * (np.arange(len(earth)) + 0.5) / len(earth))
        iou = weights @ (land & earth).sum(axis=1) / (weights @ (land | earth).sum(axis=1))
        if abs(iou - r["iou"]) > 0.01:
            raise ValueError(f"Map and area samples disagree at {folder.name} {r['myr']} Myr")


def plot(draw, x, title, series, step, ticks, suffix, target=None, note="Modern pairs ~6,400 km"):
    text(draw, x, 608, title, 28)
    left = x + 84
    for tick in range(5):
        y = 944 - 59 * tick
        draw.line((left, y, left + 600, y), fill="#DAE4E9", width=2)
        text(draw, left - 12, y, f"{tick*ticks:,}{suffix}", 20, INK, "rm")
    for t in range(0, 201, 50):
        text(draw, left + 3*t, 960, str(t), 21, INK, "mt")
    if target is not None:
        y = 944 - 59 * target / ticks
        for dx in range(0, 600, 18):
            draw.line((left+dx, y, left+dx+10, y), fill=INK, width=2)
        if note:
            text(draw, left + 600, y-8, note, 18, INK, "rb")
    for i, (label, values, color) in enumerate(series):
        value = f"{values[step]:,.1f}{suffix}" if suffix else f"{values[step]:,.0f}"
        text(draw, x + (720 // len(series))*i, 657, f"{label}  {value}", 22, color)
        points = [(left + 30*j, 944 - 59*v/ticks) for j, v in enumerate(values[:step + 1])]
        draw.line(points, fill=color, width=5)
        xp, yp = points[-1]
        draw.ellipse((xp-7, yp-7, xp+7, yp+7), fill=color)


def reconstructed(folder, rows, earth, old, step):
    canvas, draw = page(rows[step]["myr"])
    for x, row, name in [(42, rows[0], "Reconstructed start"), (798, rows[step], "Free simulation")]:
        with np.load(folder / f"{row['myr']}.npz") as data:
            panel(draw, canvas, x, 158, name, data["land"], earth, row)
    plot(draw, 42, "Land overlap with modern Earth",
         [("Reconstructed", [100*r["iou"] for r in rows], TEAL),
          ("Old sketch", [100*r["iou"] for r in old], "#576799")], step, 10, "%")
    plot(draw, 798, "Atlantic marker separation (km)",
         [("North", [r["north_km"] for r in rows], TEAL),
          ("South", [r["south_km"] for r in rows], "#A95515")], step, 2500, "", 6377)
    text(draw, 42, 1018, "Elapsed time in millions of years   /   Seed 6   /   Equirectangular maps   /   Merdith et al. (2021) and Natural Earth", 22)
    return canvas


def initial_map(folder):
    """Compare source lines with attached slab locations in the actual year-zero save."""
    with (folder / "pangaea-reconstructed-0.bloom").open("rb") as stream:
        world = persistence.load_world_file(stream, enforce_size_limits=True)
    by_id = {p.plate_id: p for p in world.plates}
    seeded = set(world.slab_ribbons.front_id)
    points = [contact_fronts.front_world_midpoint_and_upper_normal(f, by_id)[0]
              for f in world.contact_fronts if f.front_id in seeded]
    data = pangaea._data()
    owners = data["owners"]
    boundary = owners != np.roll(owners, 1, axis=1)
    boundary[1:] |= owners[:-1] != owners[1:]
    mask = Image.fromarray(data["land"])
    raster = Image.new("RGB", mask.size, "#DDEDF4")
    raster.paste("#F3D6A3", mask=mask)
    raster.paste("#6586A1", mask=Image.fromarray(boundary))
    canvas = Image.new("RGB", (1520, 928), BG)
    canvas.paste(raster.resize((1440, 720), Image.Resampling.NEAREST), (40, 140))
    draw = ImageDraw.Draw(canvas)
    text(draw, 40, 24, "Pangaea at 200 Ma", 40)
    text(draw, 1480, 30, f"{len(by_id)} plates   /   {len(points)} seeded contacts", 29, TEAL, "rt")
    trench, rift = "#B44222", "#7B2C97"
    for x, label, color in [(40, "Plate boundary", "#6586A1"), (380, "Trench", trench), (640, "Continental rift", rift)]:
        draw.line((x, 100, x+42, 100), width=6, fill=color)
        text(draw, x+56, 88, label, 25)
    draw.ellipse((1030, 92, 1046, 108), fill=INK)
    text(draw, 1060, 88, "Seeded contact midpoint", 25)
    for xyz, radius, color in [(data["trenches"][:, :3], 3, trench), (data["rifts"][:, :3], 3, rift),
                               (np.array(points), 7, INK)]:
        y, x = worldsketch.grid_rowcol(xyz, 720, 1440)
        for i, j in zip(x+40, y+140, strict=True):
            draw.ellipse((i-radius, j-radius, i+radius, j+radius), fill=color,
                         outline=BG if color == INK else color, width=2)
    text(draw, 40, 882, "Merdith et al. (2021), v1.2.4   /   Reconstructed coastlines and boundaries   /   Mantle-Bloom seed 6, density 1", 22)
    return canvas


def publish(args, frames, report):
    frames[-1].save(args.png, optimize=True)
    if args.scores:
        args.scores.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    if args.gif:
        frames[0].save(args.gif, save_all=True, append_images=frames[1:], duration=[750] * (len(frames) - 1) + [3500],
                       loop=0, optimize=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--png", type=Path, required=True)
    parser.add_argument("--gif", type=Path)
    parser.add_argument("--scores", type=Path)
    parser.add_argument("--initial", type=Path, help="Also plot the reconstructed starting contacts")
    parser.add_argument("--reconstructed", action="store_true")
    args = parser.parse_args()
    earth = real_plates.load_real_land_mask()[5::10, 5::10]
    steps = range(21) if args.gif else [20]
    if args.reconstructed:
        folder = args.folder / "reconstructed"
        report = json.loads((folder / "scores.json").read_text())
        verify(folder, report["rows"], earth)
        if args.initial:
            initial_map(folder).save(args.initial, optimize=True)
        baseline = Path(__file__).resolve().parents[2] / "analysis/issue1191/pangaea.json"
        old = next(r["rows"] for r in json.loads(baseline.read_text())["runs"] if r["arm"] == "preset")
        publish(args, [reconstructed(folder, report["rows"], earth, old, i) for i in steps], report)
        return
    runs = [json.loads((args.folder / a / "scores.json").read_text()) for a in ARMS]
    scores = [r["rows"] for r in runs]
    for i, arm in enumerate(ARMS):
        with np.load(args.folder / arm / "0.npz") as start, np.load(args.folder / ARMS[0] / "0.npz") as first:
            np.testing.assert_array_equal(start["land"], first["land"])
        verify(args.folder / arm, scores[i], earth)
    with np.load(args.folder / ARMS[0] / "0.npz") as first:
        report = dict(eurasian_land_recovered=starting_land(earth, first["land"]), runs=runs) if args.scores else None
    publish(args, [figure(args.folder, scores, i, earth) for i in steps], report)


if __name__ == "__main__":
    main()
