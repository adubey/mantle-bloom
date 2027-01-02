"""Render the 21 map comparisons and regional history for #1191.

    PYTHONPATH=backend backend/.venv/bin/python bin/debug/pangaea_atlas.py \
        "$OUT" "$CONTROL" "$ATLANTIC" docs/data/pangaea-ages \
        --scores analysis/issue1191/ages.json --gif "$OUT/ages.gif"
"""

import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from pangaea_figure import BG, GOLD, INK, OCEAN, SLATE, TEAL, text
from pangaea_history import ARMS, REGIONS, TIMES, maps, overlap

TITLES = ("Control", "Tuned Atlantic")
ORANGE = "#AF4D18"
MUTED = "#455F73"


def swatch(draw, x, y, color, label):
    draw.rectangle((x, y, x + 23, y + 23), fill=color)
    text(draw, x + 34, y + 1, label, 22)


def frame(time, land):
    canvas = Image.new("RGB", (1560, 1070), BG)
    draw = ImageDraw.Draw(canvas)
    title = f"Earth {200 - time} million years ago" if time < 200 else "Earth today"
    text(draw, 42, 28, title, 42)
    text(draw, 1518, 34, f"{time} Myr elapsed", 32, TEAL, "rt")
    colors = np.array([list(bytes.fromhex(c[1:])) for c in (OCEAN, GOLD, SLATE, TEAL)], dtype=np.uint8)
    for x, key, label in [(42, "merdith", "GPlates   /   Merdith et al. coastlines"),
                          (798, "paleodem", "PaleoDEM   /   Scotese and Wright land above sea level")]:
        text(draw, x, 110, label, 25)
        canvas.paste(Image.fromarray(colors[3 * land[key].astype(int)]), (x, 150))
    text(draw, 42, 554, "Simulations vs GPlates", 28)
    swatch(draw, 430, 554, TEAL, "Land on both")
    swatch(draw, 655, 554, GOLD, "Simulation only")
    swatch(draw, 918, 554, SLATE, "GPlates only")
    swatch(draw, 1158, 554, OCEAN, "Water on both")
    for x, arm, label in zip((42, 798), ARMS, TITLES, strict=True):
        text(draw, x, 620, label, 27)
        score = overlap(land[arm], land["merdith"])
        text(draw, x + 720, 620, f"{score:.1%} land overlap", 25, TEAL, "rt")
        pixels = land[arm].astype(int) + 2 * land["merdith"].astype(int)
        canvas.paste(Image.fromarray(colors[pixels]), (x, 662))
    return canvas.quantize(colors=64, dither=Image.Dither.NONE)


def atlas(root, folders, out, gif):
    out.mkdir(parents=True, exist_ok=True)
    frames = []
    for time, land in maps(root, folders):
        page = frame(time, land)
        page.save(out / f"{200 - time:03d}.png", optimize=True)
        if gif:
            frames.append(page)
    if gif:
        frames[0].save(gif, save_all=True, append_images=frames[1:], loop=0,
                       duration=[1400] + [850] * (len(frames) - 2) + [2500], optimize=False)


def curve(draw, x, title, key, rows):
    text(draw, x, 112, title, 27)
    for pct in range(0, 101, 25):
        y = 418 - 2.5 * pct
        draw.line((x, y, x + 620, y), fill="#D5DFE6", width=2)
        text(draw, x - 12, y, f"{pct}%", 20, MUTED, "rm")
    for t in TIMES[::5]:
        text(draw, x + t * 3.1, 444, str(t), 20, MUTED, "mm")
    for arm, color in zip(ARMS, (TEAL, ORANGE), strict=True):
        pts = [(x + r["elapsed_myr"] * 3.1, 418 - 250 * r[arm][key]) for r in rows]
        draw.line(pts, fill=color, width=5)
        for a, b in pts:
            draw.ellipse((a - 4, b - 4, a + 4, b + 4), fill=color)


def heatmap(draw, top, arm, title, regions):
    text(draw, 42, top, title, 28)
    for col, time in enumerate(TIMES):
        text(draw, 249 + col * 62, top + 10, str(time), 21, MUTED, "mm")
    for i, name in enumerate(REGIONS):
        y = top + 40 + 37 * i
        text(draw, 42, y + 17, name, 22, INK, "lm")
        data = regions[name][arm]
        for j, km in enumerate(data["median_km"]):
            x = 218 + j * 62
            fill = SHADES[np.searchsorted(BINS, km, side="right")]
            draw.rectangle((x, y, x + 59, y + 34), fill=fill)
            if TIMES[j] == data["first_myr"]["1000"]:
                draw.rectangle((x, y, x + 59, y + 34), outline=INK, width=4)


BINS = (500, 1000, 2000, 4000, 8000)
SHADES = ("#E9F0F4", "#98D1CA", "#F6D591", "#ED995D", "#C15139", "#752B4C")


def history(data):
    canvas = Image.new("RGB", (1560, 1430), BG)
    draw = ImageDraw.Draw(canvas)
    text(draw, 42, 28, "Land overlap at the same age", 40)
    swatch(draw, 1000, 39, TEAL, TITLES[0])
    swatch(draw, 1200, 39, ORANGE, TITLES[1])
    curve(draw, 113, "GPlates coastlines", "merdith_iou", data["rows"])
    curve(draw, 880, "PaleoDEM dry land", "paleodem_iou", data["rows"])
    text(draw, 780, 478, "Millions of years since the 200 Ma start", 25, MUTED, "mt")
    text(draw, 42, 553, "Median distance from reconstructed sites", 36)
    text(draw, 1518, 561, "Box marks first of two samples at or above 1,000 km", 23, MUTED, "rt")
    for i, label in enumerate(("<500 km", "500-999", "1,000-1,999", "2,000-3,999", "4,000-7,999", "8,000+")):
        swatch(draw, 218 + 222 * i, 623, SHADES[i], label)
    heatmap(draw, 695, ARMS[0], "Control", data["regions"])
    heatmap(draw, 1055, ARMS[1], "Tuned Atlantic", data["regions"])
    return canvas.quantize(colors=96, dither=Image.Dither.NONE)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("root", "control", "tuned", "out"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--scores", type=Path)
    parser.add_argument("--gif", type=Path)
    args = parser.parse_args()
    atlas(args.root, (args.control, args.tuned), args.out, args.gif)
    if args.scores:
        history(json.loads(args.scores.read_text())).save(args.out / "history.png", optimize=True)
