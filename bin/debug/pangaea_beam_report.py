"""Audit and plot a winning Pangaea trajectory (#1191).

    PYTHONPATH=backend backend/.venv/bin/python bin/debug/pangaea_beam_report.py \
        "$CONTROL" "$ATLANTIC" "$REFERENCES" "$OUT" \
        --scores analysis/issue1191/beam.json --png docs/data/pangaea-beam.png

For the full history use --through 200 and separate output paths.
"""

import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from app.worldsketch import grid_rowcol
from atlantic_sections import inspect_markers
from pangaea_beam import select
from pangaea_figure import BG, GOLD, INK, OCEAN, SLATE, TEAL, panel, text
from pangaea_history import ARMS, REGIONS, maps, overlap
from pangaea_motion import distance
from pangaea_score import measure, read_world, sample_maps

SERIES = (("free", "Matched control"), ("atlantic", "Fixed Atlantic flow"), ("guided", "Guided search"))


def read_steps(out, count):
    steps = []
    parents = [""]
    totals = {"": 0.0}
    for i in range(1, count + 1):
        step = json.loads((out / f"step-{i}.json").read_text())
        rows = step["candidates"]
        expected = [p + action for p in parents for action in "ABC"]
        if expected != [r["path"] for r in rows]:
            raise ValueError("Missing or extra branches")
        if any(r["age_ma"] != 200 - 10 * i for r in rows + [step["free"]]):
            raise ValueError("Wrong age in saved round")
        for row in rows:
            if "failure" in row:
                if "loss" in row or "total" in row:
                    raise ValueError("Failed attempt has a score")
                continue
            path = row["path"]
            totals[path] = totals[path[:-1]] + row["loss"]
            np.testing.assert_allclose(totals[path], row["total"], rtol=1e-12)
        parents = [r["path"] for r in select(rows)]
        if parents != step["kept"]:
            raise ValueError("Wrong survivors")
        steps.append(step)
    return steps, parents[0]


def score_series(control, atlantic, root, out, steps, winner):
    with np.load(root / "sites.npz") as sites:
        reference = sites["tracks"]
        groups = sites["groups"]
    archives = dict(zip(ARMS, (control, atlantic), strict=True))
    tracks = {key: np.load(root / f"{key}.npz")["tracks"] for key in archives}
    previous = dict.fromkeys([*archives, "guided", "free"], reference[0])
    result = []
    images = []
    for i, (_, masks) in zip(range(len(steps) + 1), maps(root, (control, atlantic)), strict=False):
        if not i:
            stationary = masks["merdith"]
            continue
        age = 200 - i * 10
        owners = np.load(out / f"owners-{age}.npz")["ids"]
        target = reference[i]
        row = dict(age_ma=age, stationary_iou=overlap(stationary, masks["merdith"]),
                   stationary_mean_km=float(distance(reference[0], target).mean()),
                   target_plates=len(np.unique(owners[owners >= 0])),
                   north_km=float(distance(*target[:2])), south_km=float(distance(*target[2:4])))
        for key in previous:
            if key in archives:
                path = archives[key] / f"pangaea-{key}-{i * 10}.bloom"
                markers = tracks[key][i]
            else:
                name = winner[:i] if key == "guided" else "F" * i
                path = out / f"{name}.bloom"
                markers = np.load(out / f"{name}.npy")
            world = read_world(path)
            scores = measure(world, previous[key], markers, reference, i, root, out)
            land, _ = sample_maps(world)
            if key in archives:
                np.testing.assert_array_equal(land, masks[key])
            else:
                masks[key] = land
                recorded = steps[i-1]["free"] if key == "free" else next(
                    r for r in steps[i-1]["candidates"] if r["path"] == name)
                for metric, value in scores.items():
                    np.testing.assert_allclose(value, recorded[metric], rtol=1e-12)
            if key == "guided":
                row["sites"] = inspect_markers(world, markers)
                row["sites"]["error_km"] = np.round(distance(markers, target), 1).tolist()
            previous[key] = markers
            errors = distance(markers, target)
            row[key] = dict(**scores, paleo_iou=overlap(land, masks["paleodem"]),
                            median_km={g: round(float(np.median(errors[groups == g])), 1) for g in REGIONS})
        result.append(row)
        positions = dict(previous, merdith=target) if len(steps) == 20 else None
        images.append(frame(row, masks, positions))
    if len(result) != len(steps):
        raise ValueError("Incomplete history")
    return result, images


def mark_pair(draw, x, y, markers, separation):
    rows, cols = grid_rowcol(markers[2:4], 360, 720)
    for cx, cy in zip(x + cols, y + rows, strict=True):
        draw.ellipse((cx-5, cy-5, cx+5, cy+5), fill="#FDED54", outline=INK, width=2)
    text(draw, x + 720, y + 374, f"South pair   {separation:,.0f} km", 21, INK, "rt")


def frame(row, masks, positions=None):
    canvas = Image.new("RGB", (1560, 1080), BG)
    draw = ImageDraw.Draw(canvas)
    title = f"Pangaea at {row['age_ma']} Ma" if row["age_ma"] else "Pangaea advanced to today"
    text(draw, 42, 30, title, 41)
    text(draw, 1518, 35, f"{200 - row['age_ma']} million years elapsed", 30, TEAL, "rt")
    for x, color, label in [(42, TEAL, "Land on both maps"), (392, GOLD, "Simulation only"),
                            (710, SLATE, "GPlates only"), (990, OCEAN, "Water on both maps")]:
        draw.rectangle((x, 99, x + 24, 123), fill=color)
        text(draw, x + 36, 100, label, 23)
    text(draw, 42, 165, "GPlates reference", 28)
    colors = np.array([list(bytes.fromhex(c[1:])) for c in (OCEAN, TEAL)], dtype=np.uint8)
    canvas.paste(Image.fromarray(colors[masks["merdith"].astype(int)]), (42, 207))
    if positions:
        draw.ellipse((1287, 101, 1307, 121), fill="#FDED54", outline=INK, width=3)
        text(draw, 1318, 100, "South Atlantic pair", 22)
        mark_pair(draw, 42, 207, positions["merdith"], row["south_km"])
    for (key, label), x, y in zip(SERIES, [42, 798, 798], [610, 610, 165], strict=True):
        panel(draw, canvas, x, y, label, masks[key], masks["merdith"], row[key])
        if positions:
            mark_pair(draw, x, y + 42, positions[key], row[key]["south_km"])
        text(draw, x, y + 416, f"Mean site error   {row[key]['mean_km']:,.0f} km", 21, INK)
    text(draw, 42, 581, "Merdith et al. (2021)   /   rotated coastlines", 21)
    return canvas.quantize(colors=96, dither=Image.Dither.NONE)


def history_plot(draw, x, y, title, rows, metric, tick, suffix=""):
    text(draw, x, y, title, 27)
    x += 78
    y += 268
    for i in range(5):
        level = y - i * 54
        draw.line((x, level, x + 608, level), fill="#D5DFE6", width=2)
        text(draw, x - 12, level, f"{i * tick:,}{suffix}", 20, INK, "rm")
    for time in (10, 50, 100, 150, 200):
        text(draw, x + (time - 10) * 3.2, y + 26, str(time), 20, INK, "mm")
    colors = {"free": "#566789", "atlantic": "#B45120", "guided": TEAL}
    if metric in ("north_km", "south_km"):
        colors["reference"] = INK
    for name, color in colors.items():
        values = [(row if name == "reference" else row[name])[metric] for row in rows]
        pts = [(x + 32 * j, y - 54 * v * (100 if suffix else 1) / tick) for j, v in enumerate(values)]
        draw.line(pts, fill=color, width=5)
        for a, b in pts:
            if name == "reference":
                draw.rectangle((a - 5, b - 5, a + 5, b + 5), fill=color)
            else:
                draw.ellipse((a - 4, b - 4, a + 4, b + 4), fill=color)


def history(rows):
    from pangaea_atlas import SHADES, heatmap, swatch
    from pangaea_history import first_crossing

    canvas = Image.new("RGB", (1560, 1460), BG)
    draw = ImageDraw.Draw(canvas)
    text(draw, 42, 29, "Pangaea to the present", 39)
    text(draw, 1518, 37, "Millions of years since the 200 Ma start", 26, INK, "rt")
    swatch(draw, 42, 100, "#566789", "Matched control")
    swatch(draw, 345, 100, "#B45120", "Fixed Atlantic flow")
    swatch(draw, 698, 100, TEAL, "Guided search")
    swatch(draw, 1000, 100, INK, "GPlates separation")
    high = max(row[key]["mean_km"] for row in rows for key, _ in SERIES)
    history_plot(draw, 42, 178, "Land overlap with GPlates", rows, "iou", 25, "%")
    history_plot(draw, 798, 178, "Mean site error (km)", rows, "mean_km", int(np.ceil(high / 2000)) * 500)
    high = max(row[key][metric] for row in rows for key, _ in SERIES for metric in ("north_km", "south_km"))
    tick = int(np.ceil(high / 4000)) * 1000
    history_plot(draw, 42, 540, "North America to Iberia (km)", rows, "north_km", tick)
    history_plot(draw, 798, 540, "South America to Africa (km)", rows, "south_km", tick)
    text(draw, 42, 918, "Regional median error over elapsed time (Myr)", 31)
    text(draw, 1518, 924, "Box marks first of two samples at or above 1,000 km", 22, INK, "rt")
    for i, label in enumerate(("<500 km", "500-999", "1,000-1,999", "2,000-3,999", "4,000-7,999", "8,000+")):
        swatch(draw, 218 + i * 222, 977, SHADES[i], label)
    regions = {}
    for region in REGIONS:
        values = [0] + [r["guided"]["median_km"][region] for r in rows]
        regions[region] = dict(guided=dict(median_km=values, first_myr={"1000": first_crossing(values, 1000)}))
    heatmap(draw, 1040, "guided", "Guided", regions)
    text(draw, 42, 1404, "Seed 6   /   1 Myr steps   /   52 sites   /   Merdith et al. (2021)", 22)
    return canvas.quantize(colors=96, dither=Image.Dither.NONE)


def report(control, atlantic, root, out, scores, png, through=50):
    steps, winner = read_steps(out, through // 10)
    rows, images = score_series(control, atlantic, root, out, steps, winner)
    totals = {key: sum(row[key]["loss"] for row in rows) for key in (*ARMS, "free", "guided")}
    np.testing.assert_allclose(totals["guided"], select(steps[-1]["candidates"])[0]["total"])
    data = dict(winner=winner, totals=totals, rows=rows,
                config=json.loads((out / "config.json").read_text()), steps=steps)
    scores.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")
    images[-1].save(png, optimize=True)
    if through == 200:
        history(rows).save(png.with_name(f"{png.stem}-history.png"), optimize=True)
    images[0].save(out / "beam.gif", save_all=True, append_images=images[1:],
                   duration=[1300] * (len(images) - 1) + [2400], loop=0, optimize=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("control", "atlantic", "root", "out"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--through", type=int, choices=range(10, 201, 10), default=50, help="Elapsed Myr")
    parser.add_argument("--scores", type=Path, required=True)
    parser.add_argument("--png", type=Path, required=True)
    args = parser.parse_args()
    report(args.control, args.atlantic, args.root, args.out, args.scores, args.png, args.through)
