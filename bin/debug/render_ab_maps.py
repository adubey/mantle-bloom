#!/usr/bin/env python3
r"""Render side-by-side Control vs. Experiment maps + changed-pixel mask from saved worlds (#1141).

Loads two saved `.bloom` or `.mbworld` worlds sequentially (one world in memory at a time)
using the current backend tree so old control saves stay loadable alongside experiment saves.
Produces a contact sheet with columns `Control | Experiment | Changed pixels (RGB Δ>N)` for
one or more standard `render_image.VIEWS` (plus `plainCraton`). The third column is a
pixel-change mask rather than a physical node-by-node Δ, because tectonic nodes move.

Usage:
    PYTHONPATH=backend backend/.venv/bin/python bin/debug/render_ab_maps.py \
        --control control.bloom --experiment experiment.bloom --out ab_maps.png \
        --view plates --view precipitation --view wind --width 1200
"""

from __future__ import annotations

import argparse
import io
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

DEBUG_DIR = Path(__file__).resolve().parent
BACKEND_DIR = DEBUG_DIR.parents[1] / "backend"
if str(DEBUG_DIR) not in sys.path:
    sys.path.insert(0, str(DEBUG_DIR))
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import persistence, projections, render_image  # noqa: E402
from image_sheet_lib import compose_contact_sheet  # noqa: E402
import render_craton_map  # noqa: E402

CHANGED_HIGHLIGHT_RGB = np.array([255, 80, 32], dtype=np.uint8)
BADGE_BG_RGB = (16, 18, 24)
BADGE_FG_RGB = (240, 240, 240)
DEFAULT_VIEW = "plates"
EXTRA_VIEWS = ("plainCraton",)


def valid_views() -> tuple[str, ...]:
    """Return every supported map view name (`render_image.VIEWS` plus `plainCraton`)."""
    return (*render_image.VIEWS, *EXTRA_VIEWS)


def validate_views(views: Sequence[str]) -> list[str]:
    """Validate view names against `valid_views()` and return a deduplicated list."""
    allowed = valid_views()
    allowed_set = set(allowed)
    cleaned: list[str] = []
    for view in views:
        if view not in allowed_set:
            raise ValueError(f"Unknown view {view!r}; valid views: {', '.join(allowed)}")
        if view not in cleaned:
            cleaned.append(view)
    if not cleaned:
        raise ValueError("At least one --view is required")
    return cleaned


def load_world(path: Path):
    """Load a `.bloom` or `.mbworld` save using `persistence.load_world_bytes`."""
    return persistence.load_world_bytes(path.read_bytes())


def render_world_view(world, view: str, projection: str, width: int) -> Image.Image:
    """Render one view of `world` to an RGB PIL image (`plainCraton` is always equirectangular)."""
    if view == "plainCraton":
        with tempfile.TemporaryDirectory() as tmp:
            png_path = Path(tmp) / "craton.png"
            render_craton_map.render(world, png_path, width, None, "")
            with Image.open(png_path) as img:
                return img.convert("RGB")
    height = width if projection == projections.GLOBE else max(1, round(width * 0.52))
    png_bytes = render_image.render_png(world, projection, view, width, height)
    with Image.open(io.BytesIO(png_bytes)) as img:
        return img.convert("RGB")


def changed_pixel_mask(
    control_img: Image.Image,
    experiment_img: Image.Image,
    threshold: int = 8,
) -> tuple[Image.Image, float]:
    """Highlight non-background pixels whose RGB channels differ by more than `threshold`."""
    ctrl_rgb = control_img.convert("RGB")
    exp_rgb = experiment_img.convert("RGB")
    if exp_rgb.size != ctrl_rgb.size:
        exp_rgb = exp_rgb.resize(ctrl_rgb.size, Image.BILINEAR)
    ctrl_arr = np.asarray(ctrl_rgb, dtype=np.int16)
    exp_arr = np.asarray(exp_rgb, dtype=np.int16)
    bg_rgb = np.array(render_image.BACKGROUND_RGB, dtype=np.int16)
    active = np.any(ctrl_arr != bg_rgb, axis=-1) | np.any(exp_arr != bg_rgb, axis=-1)
    max_diff = np.max(np.abs(ctrl_arr - exp_arr), axis=-1)
    changed = (max_diff > threshold) & active
    active_count = int(np.count_nonzero(active))
    changed_pct = (
        100.0 * float(np.count_nonzero(changed)) / float(active_count) if active_count else 0.0
    )

    gray = np.asarray(exp_rgb.convert("L"), dtype=np.float32) * 0.45
    bg = np.stack([gray, gray, gray], axis=-1).astype(np.uint8)
    bg[changed] = CHANGED_HIGHLIGHT_RGB
    return Image.fromarray(bg, mode="RGB"), changed_pct


def _stamp_badge(image: Image.Image, text: str) -> Image.Image:
    tagged = image.copy()
    draw = ImageDraw.Draw(tagged)
    font = ImageFont.load_default(size=18)
    bbox = draw.textbbox((0, 0), text, font=font)
    pad = 6
    box_w = (bbox[2] - bbox[0]) + 2 * pad
    box_h = (bbox[3] - bbox[1]) + 2 * pad
    draw.rectangle((8, 8, 8 + box_w, 8 + box_h), fill=BADGE_BG_RGB)
    draw.text((8 + pad, 8 + pad - bbox[1]), text, fill=BADGE_FG_RGB, font=font)
    return tagged


def build_ab_sheet(
    control_images: dict[str, Image.Image],
    experiment_images: dict[str, Image.Image],
    views: Sequence[str],
    *,
    control_label: str = "Control",
    experiment_label: str = "Experiment",
    diff_threshold: int = 8,
) -> tuple[Image.Image, dict[str, float]]:
    """Assemble `[Control | Experiment | Changed pixels]` rows for every requested view."""
    rows: list[list[Image.Image]] = []
    changed_pcts: dict[str, float] = {}
    for view in views:
        ctrl_img = control_images[view]
        exp_img = experiment_images[view]
        mask_img, pct = changed_pixel_mask(ctrl_img, exp_img, threshold=diff_threshold)
        changed_pcts[view] = pct
        rows.append(
            [
                _stamp_badge(ctrl_img, view),
                _stamp_badge(exp_img, view),
                _stamp_badge(mask_img, f"{view}: {pct:.1f}% changed"),
            ]
        )
    labels = [
        control_label,
        experiment_label,
        f"Changed pixels (RGB Δ>{diff_threshold})",
    ]
    return compose_contact_sheet(rows, labels), changed_pcts


def render_ab_maps(
    control_path: Path,
    experiment_path: Path,
    out_path: Path,
    views: Sequence[str],
    *,
    projection: str = "eckert4",
    width: int = 1200,
    control_label: str = "Control",
    experiment_label: str = "Experiment",
    diff_threshold: int = 8,
) -> dict[str, float]:
    """Load Control then Experiment sequentially, render views, and save the comparison PNG."""
    checked_views = validate_views(views)
    if projection not in projections.PROJECTIONS:
        valid = ", ".join(sorted(projections.PROJECTIONS))
        raise ValueError(f"Unknown projection {projection!r}; valid projections: {valid}")
    control_world = load_world(control_path)
    control_images = {
        view: render_world_view(control_world, view, projection, width)
        for view in checked_views
    }
    del control_world

    experiment_world = load_world(experiment_path)
    experiment_images = {
        view: render_world_view(experiment_world, view, projection, width)
        for view in checked_views
    }
    del experiment_world

    sheet, changed_pcts = build_ab_sheet(
        control_images,
        experiment_images,
        checked_views,
        control_label=control_label,
        experiment_label=experiment_label,
        diff_threshold=diff_threshold,
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path, format="PNG")
    return changed_pcts


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--control", type=Path, required=True, help="Path to control .bloom/.mbworld save")
    parser.add_argument("--experiment", type=Path, required=True, help="Path to experiment .bloom/.mbworld save")
    parser.add_argument("--out", type=Path, required=True, help="Output PNG path")
    parser.add_argument(
        "--view",
        action="append",
        dest="views",
        default=None,
        help=f"Map view to render (repeatable; default: {DEFAULT_VIEW}). Valid: {', '.join(valid_views())}",
    )
    parser.add_argument(
        "--projection",
        choices=sorted(projections.PROJECTIONS),
        default="eckert4",
        help="Map projection (default: eckert4; plainCraton always renders equirectangular)",
    )
    parser.add_argument("--width", type=int, default=1200, help="Per-panel image width in px (default: 1200)")
    parser.add_argument("--control-label", default="Control", help="Column header for control")
    parser.add_argument("--experiment-label", default="Experiment", help="Column header for experiment")
    parser.add_argument(
        "--diff-threshold",
        type=int,
        default=8,
        help="Per-channel RGB delta threshold for the changed-pixel mask (default: 8)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    views = args.views or [DEFAULT_VIEW]
    changed_pcts = render_ab_maps(
        args.control,
        args.experiment,
        args.out,
        views,
        projection=args.projection,
        width=args.width,
        control_label=args.control_label,
        experiment_label=args.experiment_label,
        diff_threshold=args.diff_threshold,
    )
    summary = ", ".join(f"{view}={pct:.2f}%" for view, pct in changed_pcts.items())
    print(f"wrote {args.out} ({summary})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
