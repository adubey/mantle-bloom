"""Map first-step glacier depth and its signed difference from #852 raw files.

Usage: PYTHONPATH=backend backend/.venv/bin/python bin/debug/map_852_ice.py <capture-dir>
The #1141 map views omit glacier depth. Match the two ice fields on their
original nodes before projecting and read just the required v5 save arrays.
"""
import io
import sys
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from scipy.spatial import cKDTree

WIDTH, HEIGHT = 520, 260
BLUE = np.array([[39, 96, 154], [67, 182, 219], [179, 232, 248], [250, 255, 255]])
DIFF = np.array([[176, 55, 28], [244, 138, 74], [255, 208, 147], [235, 238, 235],
                 [159, 218, 210], [44, 159, 155], [0, 86, 103]])
INK = "#172b3c"


def read_arrays(root, label):
    with zipfile.ZipFile(root / (label + ".bloom")) as z:
        def fetch(name):
            return np.load(io.BytesIO(z.read("a/world/hydrology_cache." + name + ".npy")))
        points, ocean = fetch("points"), fetch("is_ocean")
    with np.load(root / (label + ".npz")) as a:
        return points, ocean, a["depth"], a["areas"]


def interpolate(v, knots, palette):
    return np.stack([np.interp(v, knots, channel) for channel in palette.T], axis=-1).astype("uint8")


def projection(points):
    lat, lon = np.mgrid[0:HEIGHT, 0:WIDTH] + .5
    lat = np.pi * (.5 - lat / HEIGHT)
    lon = np.pi * (2 * lon / WIDTH - 1.)
    query = np.stack([np.cos(lat)*np.cos(lon), np.cos(lat)*np.sin(lon), np.sin(lat)], axis=-1)
    return cKDTree(points).query(query)[1]


def draw_row(sheet, text, root, y):
    points, ocean, a, areas = read_arrays(root, "d2")
    other_points, other_ocean, b, other_areas = read_arrays(root, "production")
    np.testing.assert_array_equal(points, other_points)
    np.testing.assert_array_equal(areas, other_areas)
    pixels = projection(points)
    delta = b - a
    weight = abs(delta) * areas
    share = weight[ocean].sum() / weight.sum()
    print(root.name, "D2 ocean, shared ocean, north, max |delta| (m)", share,
          weight[ocean & other_ocean].sum()/weight.sum(), weight[points[:, 2] > 0].sum()/weight.sum(),
          abs(delta).max())
    for x, depth, mask, title in ((40, a, ocean, "d2"), (576, b, other_ocean, "Production")):
        rgb = interpolate(depth, [0, 500, 2500, 5000], BLUE)
        rgb[depth == 0] = np.where(mask[depth == 0, None], [27, 50, 70], [101, 120, 127])
        sheet.paste(Image.fromarray(rgb[pixels]), (x, y))
        text(x, y - 29, f"{title}    {depth @ areas / 1e15:,.1f} million km³", 18)
    signed = interpolate(delta, [-5000, -1500, -100, 0, 100, 1500, 5000], DIFF)
    sheet.paste(Image.fromarray(signed[pixels]), (1112, y))
    text(1112, y - 29, f"Production − d2    ·    {share:.1%} of absolute difference over d2 ocean", 16)


def main(root):
    sheet = Image.new("RGB", (1672, 950), "#f7f8f6")
    draw = ImageDraw.Draw(sheet)

    def text(x, y, label, size, bold=False):
        fallback = ImageFont.load_default(size)
        try:
            font = ImageFont.truetype("Arial Bold.ttf" if bold else "Arial.ttf", size)
        except OSError:
            font = fallback
        draw.text((x, y), label, font=font, fill=INK, anchor="lt")

    text(40, 24, "Glacier depth after one 100,000-year step", 34, True)
    text(40, 76, "Same warmed opening within each row. The maps show ice on land and over the ocean. Differences use matched nodes and their represented areas.", 19)
    for seed, label, y in [("997", "997271774", 200), ("910", "910211954", 565)]:
        text(40, y - 68, "Seed " + label, 24, True)
        draw_row(sheet, text, root / seed, y)
    text(40, 860, "Ice-free", 17, True)
    for x, color, name in [(40, "#1b3246", "Ocean"), (156, "#65787f", "Land")]:
        draw.rectangle((x, 893, x+24, 915), fill=color)
        text(x+34, 896, name, 16)
    for x, name, colors, labels in [(360, "Ice depth (m)", BLUE, ["0+", "500", "2,500", "5,000"]),
                                      (1112, "Change in depth (m)", DIFF,
                                       ["−5,000", "−1,500", "−100", "0", "+100", "+1,500", "+5,000"])]:
        text(x, 860, name, 17, True)
        ramp = interpolate(np.linspace(0, 1, 500), np.linspace(0, 1, len(colors)), colors)
        sheet.paste(Image.fromarray(np.tile(ramp, (16, 1, 1))), (x, 886))
        for pos, label in zip(np.linspace(x, x+500, len(labels)), labels, strict=True):
            text(int(pos)-len(label)*4, 910, label, 15)
    sheet.save(root / "ice-depth.png")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
