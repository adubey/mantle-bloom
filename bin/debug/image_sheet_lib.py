"""Shared PIL contact-sheet layout helpers for `bin/debug/` image diagnostics (#933, #1141)."""

from __future__ import annotations

from collections.abc import Sequence

from PIL import Image, ImageDraw, ImageFont

LABEL_HEIGHT_PX = 34
GAP_PX = 10
SHEET_BG_RGB = (24, 24, 28)
LABEL_TEXT_RGB = (240, 240, 240)


def compose_contact_sheet(
    rows: Sequence[Sequence[Image.Image]],
    labels: Sequence[str],
    *,
    gap_px: int = GAP_PX,
    label_height_px: int = LABEL_HEIGHT_PX,
) -> Image.Image:
    """Arrange a 2D grid of PIL images with column header labels into one RGB sheet."""
    if not rows or not rows[0]:
        raise ValueError("compose_contact_sheet requires at least one non-empty row")
    ncols = len(rows[0])
    col_widths = [max(row[c].width for row in rows) for c in range(ncols)]
    row_heights = [max(img.height for img in row) for row in rows]
    sheet_w = sum(col_widths) + (ncols + 1) * gap_px
    sheet_h = label_height_px + sum(row_heights) + (len(rows) + 1) * gap_px
    sheet = Image.new("RGB", (sheet_w, sheet_h), SHEET_BG_RGB)
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default(size=24)

    x_offsets: list[int] = []
    x = gap_px
    for width in col_widths:
        x_offsets.append(x)
        x += width + gap_px
    for col, label in enumerate(labels[:ncols]):
        draw.text((x_offsets[col] + 4, 4), label, fill=LABEL_TEXT_RGB, font=font)

    y = label_height_px + gap_px
    for row, row_h in zip(rows, row_heights):
        for col, tile in enumerate(row):
            sheet.paste(tile.convert("RGB"), (x_offsets[col], y))
        y += row_h + gap_px
    return sheet


def contact_sheet(
    variants: Sequence[Image.Image],
    labels: Sequence[str],
    crops: Sequence[tuple[float, ...]],
    zoom: float,
) -> Image.Image:
    """Crop and zoom each variant image per `(x0, y0, x1, y1)` fraction box and lay out a sheet."""
    rows: list[list[Image.Image]] = []
    for crop in crops:
        tiles: list[Image.Image] = []
        for image in variants:
            w, h = image.size
            box = (round(crop[0] * w), round(crop[1] * h), round(crop[2] * w), round(crop[3] * h))
            tile = image.crop(box)
            tiles.append(
                tile.resize((round(tile.width * zoom), round(tile.height * zoom)), Image.LANCZOS)
            )
        rows.append(tiles)
    return compose_contact_sheet(rows, labels)
