"""Paired #1485 Lambert equal-area polar maps from probe_polar_ice checkpoints.

    python bin/debug/polar_maps.py <data-dir> <output-dir>

Requires numpy, scipy and matplotlib. The two .npz files in each checkpoint
are point samples of the diagnostic fields, not imagery from the renderer.
"""
import argparse
from pathlib import Path

import matplotlib as mpl
mpl.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
import numpy as np
from scipy.ndimage import gaussian_filter
from scipy.spatial import cKDTree


EDGE = 45
N = 540
RADIUS = 2 * np.sin(np.radians(90 - EDGE) / 2)
COLORS = ["#ded5bb", "#153650", "#417c9a", "#74c6d6", "#e3f8fc", "#a493da"]
CHANGE = ["#c04c32", "#e8edef", "#1d8080"]


def project(lat, lon, sign):
    radius = 2 * np.sin(np.radians(90 - sign * lat) / 2) / RADIUS
    angle = np.radians(lon)
    return np.column_stack((radius * np.sin(angle), -sign * radius * np.cos(angle)))


def polar_grid(sign):
    axis = np.linspace(-1, 1, N)
    x, y = np.meshgrid(axis, axis)
    r = np.hypot(x, y)
    lat = sign * (90 - np.degrees(2 * np.arcsin(r * RADIUS / 2)))
    lon = np.degrees(np.arctan2(x, -sign * y))
    return lat, lon, r <= 1


def nearest(grid, lat, lon, name):
    row = np.rint((lat - grid["lat"][0]) / np.diff(grid["lat"])[0]).astype(int)
    col = np.rint((lon - grid["lon"][0]) / np.diff(grid["lon"])[0]).astype(int)
    field = grid[name]
    return field[row.clip(0, len(field) - 1), col % field.shape[1]]


def reference(data, sign, grid):
    lat, lon, _ = grid
    with np.load(data / "sea.npz") as sea:
        perennial = nearest(sea, lat, lon, "fraction") == 1
    with np.load(data / ("greenland.npz" if sign > 0 else "antarctica.npz")) as obs:
        ice = obs["grounded"]
        xy = project(obs["lat"][ice], obs["lon"][ice], sign)
        area = np.histogram2d(*xy.T, bins=N, range=[(-1, 1)] * 2, weights=obs["area"][ice])[0]
    cell_km2 = (2 * RADIUS * 6371 / N) ** 2
    return gaussian_filter(perennial.astype(float), 1.4), gaussian_filter(area.T / cell_km2, 1.1)


def classify(path, label, sign, grid):
    lat, lon, _ = grid
    with np.load(path / f"{label}-sea.npz") as sea:
        wet, f, perennial = (nearest(sea, lat, lon, k) for k in ("ocean", "fraction", "perennial"))
    with np.load(path / f"{label}-land.npz") as land:
        select = sign * land["lat"] > EDGE - 3
        tree = cKDTree(project(land["lat"][select], land["lon"][select], sign))
        idx = tree.query(project(lat.ravel(), lon.ravel(), sign))[1]
        sheet = land["covered"][select][idx].reshape(lat.shape) > 0
    return np.select([sheet, perennial, f >= .5, f > 0, wet], [5, 4, 3, 2, 1], default=0)


def panel(ax, grid, field, colors, outlines):
    valid = grid[-1]
    ax.imshow(np.ma.masked_where(~valid, field), origin="lower", cmap=mpl.colors.ListedColormap(colors),
              vmin=0, vmax=len(colors) - 1, interpolation="nearest")
    for ref, color in zip(outlines, ("#ffb544", "#61255a")):
        ax.contour(np.ma.masked_where(~valid, ref), [.5], colors=[color], linewidths=1.1)
    ax.set_axis_off()


def compare(data, out, interval, label):
    fig, axes = plt.subplots(2, 3, figsize=(12.6, 10.2), facecolor="white")
    fig.subplots_adjust(left=.053, right=.985, bottom=.114, top=.88, hspace=.04, wspace=.04)
    when = {"start": "Initialization", "settled": "Settlement", "later": "1,000 years after settlement"}[label]
    fig.text(.055, .95, f"Polar ice   /   {when}", fontsize=20, weight="bold", color="#153650")
    fig.text(.055, .921, f"ETOPO 2022    •    {interval}-year intervals    •    Pole to 45°    •    Equal-area projection",
             fontsize=11, color="#426070")
    for ax, title in zip(axes[0], ("Control", "With corrections", "Change in ice class")):
        ax.set_title(title, color="#153650", weight="bold")
    for row, sign in enumerate((1, -1)):
        grid = polar_grid(sign)
        outlines = reference(data, sign, grid)
        pair = [classify(out / arm / str(interval), label, sign, grid) for arm in ("control", "fix")]
        for ax, field in zip(axes[row], pair):
            panel(ax, grid, field, COLORS, outlines)
        delta = np.sign(pair[1].clip(min=1) - pair[0].clip(min=1)) + 1
        panel(axes[row, 2], grid, delta, CHANGE, [])
        axes[row, 0].text(-.06, .5, ("Arctic", "Antarctic")[row], rotation=90, va="center",
                          transform=axes[row, 0].transAxes, fontsize=13, color="#153650", weight="bold")
    labels = ("Land", "Ocean", "Seasonal < ½ yr", "Seasonal ≥ ½ yr", "Perennial", "Grounded")
    fig.legend(handles=[Patch(color=c, label=l) for c, l in zip(COLORS, labels)], loc="lower center",
               bbox_to_anchor=(.5, .06), ncol=6, frameon=False)
    refs = [Line2D([], [], color=c, label=l, lw=2.5) for c, l in
            (("#ffb544", "ERA5 perennial (filled)"), ("#61255a", "BedMachine grounded"))]
    diff = [Patch(color=c, label=l) for c, l in zip(CHANGE, ("Lower class", "Same", "Higher class"))]
    fig.legend(handles=refs + diff, loc="lower center", bbox_to_anchor=(.5, .023), ncol=5, frameon=False)
    fig.savefig(out / f"polar-{interval}-{label}.png", dpi=145)
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    for dt in (100, 250):
        for checkpoint in ("start", "settled", "later"):
            compare(args.data, args.out, dt, checkpoint)
