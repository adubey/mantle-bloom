"""Audit and plot the winning 200 to 150 Ma beam (#1191).

    PYTHONPATH=backend backend/.venv/bin/python bin/debug/pangaea_beam_report.py \
        "$CONTROL" "$ATLANTIC" "$REFERENCES" "$OUT" \
        --scores analysis/issue1191/beam.json --png docs/data/pangaea-beam.png
"""

import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from pangaea_beam import select
from pangaea_figure import BG, GOLD, INK, OCEAN, SLATE, TEAL, panel, text
from pangaea_history import ARMS, REGIONS, maps, overlap
from pangaea_motion import distance
from pangaea_score import measure, read_world, sample_maps

SERIES = (("free", "Matched control"), ("atlantic", "Fixed Atlantic flow"), ("guided", "Guided search"))


def read_steps(out):
    steps = []
    parents = [""]
    totals = {"": 0.0}
    for i in range(1, 6):
        step = json.loads((out / f"step-{i}.json").read_text())
        rows = step["candidates"]
        expected = [p + action for p in parents for action in "ABC"]
        if expected != [r["path"] for r in rows]:
            raise ValueError("Missing or extra branches")
        for row in rows:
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
    for i, (_, masks) in zip(range(6), maps(root, (control, atlantic)), strict=False):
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
            previous[key] = markers
            errors = distance(markers, target)
            row[key] = dict(**scores, paleo_iou=overlap(land, masks["paleodem"]),
                            median_km={g: round(float(np.median(errors[groups == g])), 1) for g in REGIONS})
        result.append(row)
        images.append(frame(row, masks))
    if len(result) != 5:
        raise ValueError("Incomplete history")
    return result, images


def frame(row, masks):
    canvas = Image.new("RGB", (1560, 1080), BG)
    draw = ImageDraw.Draw(canvas)
    text(draw, 42, 30, f"Pangaea at {row['age_ma']} Ma", 41)
    text(draw, 1518, 35, f"{200 - row['age_ma']} million years elapsed", 30, TEAL, "rt")
    for x, color, label in [(42, TEAL, "Land on both maps"), (392, GOLD, "Simulation only"),
                            (710, SLATE, "GPlates only"), (990, OCEAN, "Water on both maps")]:
        draw.rectangle((x, 99, x + 24, 123), fill=color)
        text(draw, x + 36, 100, label, 23)
    text(draw, 42, 165, "GPlates reference", 28)
    colors = np.array([list(bytes.fromhex(c[1:])) for c in (OCEAN, TEAL)], dtype=np.uint8)
    canvas.paste(Image.fromarray(colors[masks["merdith"].astype(int)]), (42, 207))
    for (key, label), x, y in zip(SERIES, [42, 798, 798], [610, 610, 165], strict=True):
        panel(draw, canvas, x, y, label, masks[key], masks["merdith"], row[key])
        text(draw, x, y + 416, f"Mean site error   {row[key]['mean_km']:,.0f} km", 21, INK)
    text(draw, 42, 581, "Merdith et al. (2021)   /   rotated coastlines", 21)
    return canvas.quantize(colors=96, dither=Image.Dither.NONE)


def report(control, atlantic, root, out, scores, png):
    steps, winner = read_steps(out)
    rows, images = score_series(control, atlantic, root, out, steps, winner)
    totals = {key: sum(row[key]["loss"] for row in rows) for key in (*ARMS, "free", "guided")}
    np.testing.assert_allclose(totals["guided"], select(steps[-1]["candidates"])[0]["total"])
    data = dict(winner=winner, totals=totals, rows=rows,
                config=json.loads((out / "config.json").read_text()), steps=steps)
    scores.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")
    images[-1].save(png, optimize=True)
    images[0].save(out / "beam.gif", save_all=True, append_images=images[1:],
                   duration=[1300] * 4 + [2400], loop=0, optimize=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("control", "atlantic", "root", "out"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--scores", type=Path, required=True)
    parser.add_argument("--png", type=Path, required=True)
    args = parser.parse_args()
    report(args.control, args.atlantic, args.root, args.out, args.scores, args.png)
