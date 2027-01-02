"""Check and plot the two Atlantic trajectories and the imposed field (#1191).

    PYTHONPATH=backend backend/.venv/bin/python bin/debug/atlantic_figure.py \
        "$DATA/reconstructed" "$OUT" --scores analysis/issue1191/atlantic.json \
        --png docs/data/atlantic.png --gif "$OUT/atlantic.gif"
"""

import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from app import geometry, mantle, real_plates, worldsketch
from atlantic_flow import SCALE, basis, scaled
from pangaea_figure import BG, INK, TEAL, page, panel, plot, publish, text, verify

CONTROL = "#576799"
RIFT = "#A42F5B"


def compare(folders, index, earth):
    tuned = folders[1]
    labels = ["Control", "Weak margin and full flow", "Weak margin and half flow"][:len(folders)]
    time = tuned[1]["rows"][index]["myr"]
    canvas, draw = page(time)
    for x, (folder, run), label in zip((42, 798), folders[-2:], labels[-2:], strict=True):
        with np.load(folder / f"{time}.npz") as d:
            panel(draw, canvas, x, 158, label, d["land"], earth, run["rows"][index])
            y, col = worldsketch.grid_rowcol(d["markers"][:4], 360, 720)
            for j, (cx, cy) in enumerate(zip(x + col, 200 + y, strict=True)):
                draw.ellipse((cx-6, cy-6, cx+6, cy+6), fill=INK if j < 2 else RIFT, outline=BG, width=2)
    # Keep both separation charts on the same scale for direct comparison.
    high = max(max(r["north_km"], r["south_km"]) for _, run in folders for r in run["rows"])
    ticks = int(np.ceil(max(7000, high) / 4000)) * 1000
    for x, region in [(42, "North"), (798, "South")]:
        key = region.lower()
        target = tuned[1][f"{key}_target_km"]
        curves = [(name, [r[f"{key}_km"] for r in run["rows"]], color)
                  for name, (_, run), color in zip(("Control", "Full", "Half"), folders, (CONTROL, TEAL, "#AC4F11"), strict=False)]
        plot(draw, x, f"{region} Atlantic landmark separation (km)", curves, index, ticks, "",
             target, "")
        text(draw, x + 687, 611, f"Today  {target:,} km", 21, INK, "rt")
    text(draw, 42, 1018, "Elapsed time in millions of years   /   Seed 6   /   Merdith et al. (2021) and Natural Earth", 22)
    for x, label, color in [(1120, "North pair", INK), (1330, "South pair", RIFT)]:
        draw.ellipse((x, 1020, x+16, 1036), fill=color)
        text(draw, x+26, 1018, label, 22)
    return canvas


def field_map(folder, margin, fit):
    """Use the fitted static field, excluding endogenous slab flow."""
    centers = scaled(basis(), fit["weights"])
    with np.load(folder / "0.npz") as data:
        land = data["land"]
        sites = data["markers"][:4]
    canvas = Image.new("RGB", (1280, 994), BG)
    draw = ImageDraw.Draw(canvas)
    text(draw, 40, 25, "Atlantic starting conditions", 38)
    text(draw, 1240, 32, "200 million years ago", 27, TEAL, "rt")
    text(draw, 40, 94, "Inherited weakness", 23, RIFT)
    text(draw, 370, 94, "Static mantle flow", 23, TEAL)
    text(draw, 735, 94, "Atlantic landmarks", 23, INK)
    # 100 W to 100 E, 70 N to 65 S at 6 pixels/degree.
    raster = Image.new("RGB", (720, 360), "#E4EFF5")
    raster.paste("#F5E1B8", mask=Image.fromarray(land))
    canvas.paste(raster.crop((160, 40, 560, 310)).resize((1200, 810), Image.Resampling.NEAREST), (40, 140))
    for sample, color, size in [(margin, RIFT, 4), (sites, INK, 9)]:
        lat, lon = np.degrees(geometry.xyz_to_latlon(sample))
        for x, y in zip(640 + lon*6, 560 - lat*6, strict=True):
            draw.ellipse((x-size, y-size, x+size, y+size), fill=color, outline=BG if size == 9 else color, width=2)
    lon, lat = np.meshgrid(np.arange(-92, 93, 8), np.arange(-59, 66, 8))
    xy = np.column_stack([640 + lon.ravel()*6, 560 - lat.ravel()*6])
    lat, lon = np.radians(lat.ravel()), np.radians(lon.ravel())
    xyz = geometry.latlon_to_xyz(lat, lon)
    east = geometry.latlon_to_xyz(np.zeros_like(lat), lon + np.pi/2)
    north = np.cross(xyz, east)
    velocity = mantle.flow_at(xyz, centers) * SCALE
    arrows = np.column_stack([(east*velocity).sum(axis=1), -(north*velocity).sum(axis=1)])
    for pos, v in zip(xy, arrows, strict=True):
        if np.linalg.norm(v) >= 0.75:
            arrow(draw, pos, v)
    arrow(draw, np.array([1050, 106]), np.array([10, 0]))
    text(draw, 1080, 94, "10 cm/year", 22, TEAL)
    text(draw, 40, 961, "Land at the start of the simulation   /   Arrows show the imposed flow, excluding the effect of slabs.", 20)
    return canvas


def arrow(draw, pos, v):
    # Orthogonal local east/north components, length proportional to speed.
    start, tip = pos - 1.25*v, pos + 1.25*v
    u = v / np.linalg.norm(v)
    side = np.array([-u[1], u[0]])
    neck = tip - u * min(7, np.linalg.norm(v) * 1.4)
    draw.line((tuple(start), tuple(tip)), fill=TEAL, width=2)
    draw.polygon([tuple(tip), tuple(neck+3*side), tuple(neck-3*side)], fill=TEAL)


def outcome(rows, key, target):
    values = np.array([r[key] for r in rows])
    return dict(deficit_closed=float((values[-1] - values[0]) / (target - values[0])),
                last_50_km=int(values[-1] - values[-6]),
                reversals_myr=[r["myr"] for r, delta in zip(rows[1:], np.diff(values), strict=True) if delta < 0],
                closer=bool(abs(values[-1] - target) < abs(values[0] - target)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--png", type=Path, required=True)
    parser.add_argument("--gif", type=Path)
    parser.add_argument("--scores", type=Path, required=True)
    parser.add_argument("--with-half", action="store_true")
    args = parser.parse_args()
    earth = real_plates.load_real_land_mask()[5::10, 5::10]
    arms = []
    folders = [args.control, args.out / "atlantic"]
    if args.with_half:
        folders.append(args.out / "half")
    for folder in folders:
        report = json.loads((folder / "scores.json").read_text())
        verify(folder, report["rows"], earth)
        arms.append((folder, report))
    report = {"fit": arms[1][1]["fit"], "runs": []}
    for folder, run in arms[1:]:
        with np.load(arms[0][0] / "0.npz") as first, np.load(folder / "0.npz") as second:
            for name in ("land", "markers"):
                np.testing.assert_array_equal(first[name], second[name])
        if run.pop("fit") != report["fit"]:
            raise ValueError("The two intervention runs must share the same fit")
        run.setdefault("amplitude", 1.0)
        run["initial"]["control_strained_nodes"] = run["initial"].pop("strained_nodes")
        for region in ("north", "south"):
            run[region] = outcome(run["rows"], f"{region}_km", run[f"{region}_target_km"])
        report["runs"].append(run)
    field_map(arms[1][0], np.load(args.out / "margin.npy"), report["fit"]).save(args.png.with_stem(args.png.stem+"-flow"))
    steps = range(21) if args.gif else [20]
    publish(args, [compare(arms, i, earth) for i in steps], report)


if __name__ == "__main__":
    main()
