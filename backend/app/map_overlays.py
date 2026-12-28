"""Transparent overlay layers drawn over the Elevation, Biome and Elevation & Biome maps (#1132).

Temperature, moisture (humidity), precipitation, wind, ocean currents and plate boundaries used
to be standalone map views (or, for plate boundaries, debug views only), each replacing the
terrain or biome map with its own backdrop. Each is now an RGBA layer: transparent wherever it
draws nothing, rendered for the same projection, rotation and size as the base map so the client
can composite any combination of them over it. The layers are separate images rather than
options of the base render so that a cache holds one image per layer, not one per combination
(the /view route caches each per world revision, see public_view.RenderCache).

Scalar layers (temperature, humidity, precipitation) are a translucent colour wash plus haloed
isolines, so the relief and biome colours underneath stay readable; the client shows at most one
at a time because two washes mix into mud. Line layers (wind, ocean currents, plate boundaries)
are opaque strokes over a dark halo, so they read over ocean, forest, desert and ice alike, and
stack freely. The globe projection reaches this module through render_image._render_globe, which
renders the Behrmann layer and resamples it, as for every other view.

The standalone climate views (render_image.CLIMATE_VIEWS) still render, for the API, recordings
and debugging; the map UI no longer offers them.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from . import compute_threads

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from . import flow_arrows, render_image
from .hydroclimate import climate
from .world import World

TEMPERATURE_LAYER = "temperatureLayer"
HUMIDITY_LAYER = "humidityLayer"
PRECIPITATION_LAYER = "precipitationLayer"
WIND_LAYER = "windLayer"
OCEAN_CURRENTS_LAYER = "oceanCurrentsLayer"
PLATE_BOUNDARIES_LAYER = "plateBoundariesLayer"
SCALAR_OVERLAY_LAYERS = (TEMPERATURE_LAYER, HUMIDITY_LAYER, PRECIPITATION_LAYER)
LINE_OVERLAY_LAYERS = (WIND_LAYER, OCEAN_CURRENTS_LAYER, PLATE_BOUNDARIES_LAYER)
OVERLAY_LAYERS = SCALAR_OVERLAY_LAYERS + LINE_OVERLAY_LAYERS
# The layers drawn from the world's climate; plate boundaries are plate state and need none.
CLIMATE_OVERLAY_LAYERS = SCALAR_OVERLAY_LAYERS + (WIND_LAYER, OCEAN_CURRENTS_LAYER)


def require_climate_for(world: World, layers) -> None:
    """Raise `climate.ClimateUnavailable` when any of `layers` is drawn from the climate and the
    world has none. Called with a whole request before anything is produced (#1295)."""
    if any(layer in CLIMATE_OVERLAY_LAYERS for layer in layers):
        climate.require_climate_available(world)

# The scalar fields are bilinear upsamples of climate.py's coarse grid, so they are smooth at
# any resolution; this fixed ~50 km grid (400 x 800 cells, under 3 px a cell at the app's
# 2200 px render) is fine enough for the wash and its isolines at every Detail setting without
# paying for the Biome grid's 1.28 M cells.
OVERLAY_GRID_SPACING_KM = 50.0
_OVERLAY_GRID_SPACING_RAD = OVERLAY_GRID_SPACING_KM / render_image.PLANET_RADIUS_KM
OVERLAY_GRID_HEIGHT = round(np.pi / _OVERLAY_GRID_SPACING_RAD)
OVERLAY_GRID_WIDTH = round(2 * np.pi / _OVERLAY_GRID_SPACING_RAD)

# How opaque the colour wash is. Enough to read the ramp's hue at a glance, little enough that
# relief shading and biome boundaries still show through it.
SCALAR_WASH_ALPHA = 0.42
# Gaussian blur (px at REFERENCE_WIDTH_PX) over the projected cells, so neither the wash nor the
# isolines show the grid's staircase.
SCALAR_BLUR_PX = 1.5
ISOLINE_RGB = (246, 246, 246)
ISOLINE_ALPHA = 0.8
# Line and halo widths at REFERENCE_WIDTH_PX; a "major" isoline (0 °C) is drawn wider.
ISOLINE_WIDTH_PX = 0.8
ISOLINE_MAJOR_WIDTH_PX = 1.6
ISOLINE_HALO_PX = 0.9
LINE_HALO_RGB = (8, 12, 26)
LINE_HALO_ALPHA = 0.6

# Plate boundaries: a hot pink no biome, elevation tint or scalar ramp uses, over a dark halo.
PLATE_BOUNDARY_RGB = (255, 92, 196)
PLATE_BOUNDARY_WIDTH_PX = 1.3
PLATE_BOUNDARY_HALO_PX = 1.0
PLATE_BOUNDARY_HALO_ALPHA = 0.75
# Strokes are drawn at this multiple of the output size and shrunk, since PIL lines have no
# anti-aliasing (the same reason render_image.FLOW_ARROW_SUPERSAMPLE exists).
LINE_SUPERSAMPLE = 2

SWELL_HALO_RGBA = (8, 12, 26, 200)


@dataclass(frozen=True)
class ScalarOverlay:
    """How one scalar layer samples, colours and contours its field. `encode` maps the field
    monotonically into [0, 1] for the isoline raster (precision is 1/254 of that range, so a
    skewed field like precipitation is encoded on a square-root scale)."""

    colors: Callable[[np.ndarray], np.ndarray]
    encode: Callable[[np.ndarray], np.ndarray]
    levels: tuple[float, ...]
    major_levels: tuple[float, ...] = ()
    # `(low, high)` wash opacity, linear in the encoded value; None keeps SCALAR_WASH_ALPHA
    # everywhere. A ramp lets a single-hue field read as density (dry = clear).
    alpha: tuple[float, float] | None = None


# Humidity and precipitation get their own single-hue ramps, not render_image's standalone-view
# palettes: those run tan -> green -> blue like the biome and elevation tints underneath, so a
# translucent wash of them vanished into the map. Each hue here is one no Köppen class, ocean
# province or elevation tint uses at this saturation (and differs from the plate boundaries'
# pink); its opacity rises with the value, so arid land stays clear and wet land is tinted
# hard. Hand-synced with legendData.ts's HUMIDITY_GRADIENT / PRECIPITATION_GRADIENT.
HUMIDITY_STOP_G_KG = np.array([0.0, 2.0, 6.0, 12.0, 20.0])
HUMIDITY_STOP_RGB = np.array([(255, 210, 220), (255, 150, 180), (250, 80, 130), (225, 35, 95), (175, 15, 70)])
HUMIDITY_ALPHA = (0.05, 0.8)
PRECIPITATION_STOP_MM = np.array([0.0, 1000.0, 3000.0, 6000.0])
PRECIPITATION_STOP_RGB = np.array([(215, 180, 255), (170, 110, 255), (125, 60, 245), (90, 30, 200)])
PRECIPITATION_ALPHA = (0.04, 0.72)


def humidity_overlay_colors(humidity_g_kg: np.ndarray) -> np.ndarray:
    return render_image._interp_colors(humidity_g_kg, HUMIDITY_STOP_G_KG, HUMIDITY_STOP_RGB)


def precipitation_overlay_colors(precipitation_mm: np.ndarray) -> np.ndarray:
    return render_image._interp_colors(precipitation_mm, PRECIPITATION_STOP_MM, PRECIPITATION_STOP_RGB)


SCALAR_OVERLAYS = {
    # Isotherms every 10 °C; the freezing line is the major one.
    TEMPERATURE_LAYER: ScalarOverlay(
        render_image.temperature_colors, lambda v: (v + 60.0) / 100.0, (-50.0, -40.0, -30.0, -20.0, -10.0, 0.0, 10.0, 20.0, 30.0), (0.0,),
    ),
    HUMIDITY_LAYER: ScalarOverlay(
        humidity_overlay_colors,
        lambda v: np.sqrt(np.maximum(v, 0.0) / 20.0),
        (1.0, 2.0, 4.0, 8.0, 12.0, 16.0),
        alpha=HUMIDITY_ALPHA,
    ),
    # The arid (250 mm), semi-arid (500 mm) and wet (2000 mm) thresholds; finer steps crowd
    # into triple lines along every rainy coast.
    PRECIPITATION_LAYER: ScalarOverlay(
        precipitation_overlay_colors,
        lambda v: np.sqrt(np.maximum(v, 0.0) / 6000.0),
        (250.0, 500.0, 2000.0),
        alpha=PRECIPITATION_ALPHA,
    ),
}


@compute_threads.bounded
def render_overlay_layer(
    world: World, layer: str, projection: str, width: int, height: int, view_rotation: np.ndarray,
) -> bytes:
    """One of OVERLAY_LAYERS as transparent RGBA PNG bytes, placed exactly as the base maps are
    (render_image._fit_and_project_sphere), so it composites over any of them unshifted."""
    require_climate_for(world, (layer,))
    if layer in SCALAR_OVERLAYS:
        image = _scalar_layer(world, SCALAR_OVERLAYS[layer], layer, projection, width, height, view_rotation)
    elif layer in (WIND_LAYER, OCEAN_CURRENTS_LAYER):
        image = _flow_layer(world, layer, projection, width, height, view_rotation)
    elif layer == PLATE_BOUNDARIES_LAYER:
        image = _plate_boundary_layer(world, projection, width, height, view_rotation)
    else:
        raise ValueError(f"unknown overlay layer {layer!r}")
    return render_image._encode_image(image)


def _sphere_transform(projection: str, width: int, height: int) -> tuple[float, float, float]:
    padding_px = render_image.PADDING_PX * width / render_image.REFERENCE_WIDTH_PX
    return render_image._fit_view(render_image._sphere_extent(projection), width, height, padding_px)


def scalar_field(world: World, layer: str) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """`(lat_deg, lon_deg, world_xyz, values)` of a scalar layer on the overlay grid, `values`
    flattened to one per cell. Temperature is the displayed surface temperature the Temperature
    view and the point inspector show (ice-surface temperature over glaciers and perennial sea
    ice, RFC 0015 D7); humidity and precipitation are the annual climate fields."""
    fields = climate.require_climate(world)
    lat_deg, lon_deg, world_xyz = render_image._biome_grid(OVERLAY_GRID_HEIGHT, OVERLAY_GRID_WIDTH)

    def upsample(field: np.ndarray) -> np.ndarray:
        return render_image._bilinear_resample(field, fields.lat_deg, fields.lon_deg, lat_deg, lon_deg).reshape(-1)

    if layer == HUMIDITY_LAYER:
        return lat_deg, lon_deg, world_xyz, upsample(fields.humidity_g_kg)
    if layer == PRECIPITATION_LAYER:
        return lat_deg, lon_deg, world_xyz, upsample(fields.precipitation_mm)
    flat_xyz = world_xyz.reshape(-1, 3)
    is_ocean = upsample(fields.is_ocean.astype(float)) >= 0.5
    _, ice, _, point_is_ocean = render_image._point_surface_ice(
        world, fields, flat_xyz, upsample(fields.elevation_m), is_ocean,
    )
    values = ice.temperature(upsample(fields.air_temperature_c), upsample(fields.ocean_temperature_c), point_is_ocean)
    return lat_deg, lon_deg, world_xyz, values


def _scalar_layer(
    world: World, spec: ScalarOverlay, layer: str, projection: str, width: int, height: int, view_rotation: np.ndarray,
) -> Image.Image:
    lat_deg, lon_deg, world_xyz, values = scalar_field(world, layer)
    padding_px = render_image.PADDING_PX * width / render_image.REFERENCE_WIDTH_PX
    centers, half_w, half_h, *_ = render_image._project_climate_grid(
        lat_deg, lon_deg, world_xyz, projection, view_rotation, width, height, padding_px,
    )
    # One fill paints colour and the encoded value together; code 0 marks "no cell here".
    code = np.round(1.0 + 254.0 * np.clip(spec.encode(values), 0.0, 1.0)).astype(np.uint8)
    cells = np.concatenate([spec.colors(values).astype(np.uint8), code[:, None]], axis=1)
    raster = np.zeros((height, width, 4), dtype=np.uint8)
    sphere = render_image._fill_sphere(
        raster, centers, half_w, half_h, cells, projection, view_rotation, world_xyz.shape[:2],
    )

    blur = ImageFilter.GaussianBlur(radius=SCALAR_BLUR_PX * width / render_image.REFERENCE_WIDTH_PX)
    painted = (raster[:, :, 3] > 0).astype(np.uint8) * 255
    coverage = np.asarray(Image.fromarray(painted, mode="L").filter(blur), dtype=np.float32)
    # Normalized convolution: blur colour and value premultiplied by coverage, then divide, so
    # the limb of the sphere doesn't fade toward the empty background's black and zero.
    safe = np.maximum(coverage, 1.0)[:, :, None]
    rgb = np.asarray(Image.fromarray(raster[:, :, :3], mode="RGB").filter(blur), dtype=np.float32) * 255.0 / safe
    value = np.asarray(Image.fromarray(raster[:, :, 3], mode="L").filter(blur), dtype=np.float32) * 255.0 / safe[:, :, 0]
    # The blur can push a painted corner below half strength (#502).
    inside = sphere | (coverage >= 127.5)

    pixel_scale = render_image._stroke_scale(width)
    minor, major = _isoline_masks(value, inside, spec)
    if spec.alpha is None:
        opacity: np.ndarray | float = SCALAR_WASH_ALPHA
    else:
        low, high = spec.alpha
        opacity = low + (high - low) * np.clip((value - 1.0) / 254.0, 0.0, 1.0)
    alpha = np.where(inside, opacity * coverage / 255.0, 0.0)
    out_rgb, out_alpha = rgb * alpha[:, :, None], alpha  # premultiplied
    for mask, line_px in ((minor, ISOLINE_WIDTH_PX), (major, ISOLINE_MAJOR_WIDTH_PX)):
        if not mask.any():
            continue
        line = _stroke_mask(mask, line_px * pixel_scale)
        halo = _stroke_mask(mask, (line_px + 2 * ISOLINE_HALO_PX) * pixel_scale)
        out_rgb, out_alpha = _over(out_rgb, out_alpha, LINE_HALO_RGB, halo * LINE_HALO_ALPHA)
        out_rgb, out_alpha = _over(out_rgb, out_alpha, ISOLINE_RGB, line * ISOLINE_ALPHA)
    return _unpremultiply(out_rgb, out_alpha)


def _isoline_masks(value: np.ndarray, inside: np.ndarray, spec: ScalarOverlay) -> tuple[np.ndarray, np.ndarray]:
    """Pixels where the smoothed encoded field crosses one of `spec.levels`, split into minor
    and major (`spec.major_levels`) isolines. A crossing counts only between two pixels inside
    the sphere, so the map's outline isn't traced as a contour."""
    minor = np.zeros(value.shape, dtype=bool)
    major = np.zeros(value.shape, dtype=bool)
    both_x = inside[:, 1:] & inside[:, :-1]
    both_y = inside[1:, :] & inside[:-1, :]
    for level in spec.levels:
        threshold = 1.0 + 254.0 * float(np.clip(spec.encode(np.array(level)), 0.0, 1.0))
        above = value >= threshold
        target = major if level in spec.major_levels else minor
        target[:, :-1] |= (above[:, 1:] != above[:, :-1]) & both_x
        target[:-1, :] |= (above[1:, :] != above[:-1, :]) & both_y
    return minor, major


def _stroke_mask(mask: np.ndarray, width_px: float) -> np.ndarray:
    """A one-pixel line mask widened to about `width_px` and softened at its edges, as a [0, 1]
    coverage array."""
    size = max(1, int(round(width_px)))
    size += 1 - size % 2  # MaxFilter takes an odd size
    image = Image.fromarray(mask.astype(np.uint8) * 255, mode="L")
    if size > 1:
        image = image.filter(ImageFilter.MaxFilter(size))
    image = image.filter(ImageFilter.GaussianBlur(radius=0.6))
    return np.asarray(image, dtype=np.float32) / 255.0


def _over(dst_rgb: np.ndarray, dst_alpha: np.ndarray, color: tuple[int, int, int], src_alpha: np.ndarray):
    """Composite a flat `color` at per-pixel `src_alpha` over premultiplied `dst`."""
    keep = 1.0 - src_alpha
    rgb = dst_rgb * keep[:, :, None] + np.asarray(color, dtype=np.float32) * src_alpha[:, :, None]
    return rgb, dst_alpha * keep + src_alpha


def _unpremultiply(rgb: np.ndarray, alpha: np.ndarray) -> Image.Image:
    color = np.where(alpha[:, :, None] > 0, rgb / np.maximum(alpha, 1e-6)[:, :, None], 0.0)
    out = np.concatenate([color, (alpha * 255.0)[:, :, None]], axis=2)
    return Image.fromarray(np.clip(np.round(out), 0, 255).astype(np.uint8), mode="RGBA")


def flow_arrow_set(world: World, layer: str) -> tuple[list[flow_arrows.FlowArrow], list[tuple[int, int, int]], np.ndarray]:
    """`(arrows, colors, swell_xyz)` for the wind or ocean-currents layer: the #805 super arrows
    (prevailing wind, or warm/cold-coloured currents) and the swell positions (currents only).
    Shared by the PNG layer here and the tessellated views' data (map_layer_data.py)."""
    fields = climate.require_climate(world)
    if layer == WIND_LAYER:
        arrows = flow_arrows.trace_flow_arrows(fields.wind_u, fields.wind_v, np.ones_like(fields.is_ocean), flow_arrows.WIND_PARAMS)
        return arrows, [render_image.WIND_ARROW_COLOR] * len(arrows), np.zeros((0, 3))
    arrows = flow_arrows.trace_flow_arrows(fields.current_u, fields.current_v, fields.is_ocean, flow_arrows.CURRENT_PARAMS)
    return arrows, render_image._current_arrow_colors(arrows, fields.ocean_temperature_c), fields.world_xyz[fields.swell_rows, fields.swell_cols]


def _flow_layer(world: World, layer: str, projection: str, width: int, height: int, view_rotation: np.ndarray) -> Image.Image:
    """The flow arrows (and swell rings) on a transparent layer, with the same halos the
    standalone views draw."""
    arrows, colors, swell_xyz = flow_arrow_set(world, layer)
    scale, offset_x, offset_y = _sphere_transform(projection, width, height)
    pixel_scale = render_image._stroke_scale(width)
    image = render_image.flow_arrow_layer(
        (width, height), arrows, colors, projection, scale, offset_x, offset_y, pixel_scale, view_rotation,
    )
    _draw_swell_rings(image, swell_xyz, projection, scale, offset_x, offset_y, pixel_scale, view_rotation)
    return image


def _draw_swell_rings(
    image: Image.Image, swell_xyz: np.ndarray, projection: str, scale: float, offset_x: float, offset_y: float,
    pixel_scale: float, view_rotation: np.ndarray,
) -> None:
    """The standalone view's white swell rings, each over a dark ring so it reads on ice."""
    if len(swell_xyz) == 0:
        return
    draw = ImageDraw.Draw(image)
    centers = render_image._to_pixels(
        scale, offset_x, offset_y, render_image._project_points(projection, render_image._rotate(swell_xyz, view_rotation)),
    )
    r = render_image.SWELL_MARKER_RADIUS_PX * pixel_scale
    line_px = max(int(round(pixel_scale)), 1)
    halo_px = line_px + 2 * max(int(round(pixel_scale)), 1)
    for px, py in centers:
        draw.ellipse([px - r, py - r, px + r, py + r], outline=SWELL_HALO_RGBA, width=halo_px)
    for px, py in centers:
        draw.ellipse([px - r, py - r, px + r, py + r], outline=(255, 255, 255, 255), width=line_px)


def _plate_boundary_layer(world: World, projection: str, width: int, height: int, view_rotation: np.ndarray) -> Image.Image:
    """Every live plate's outline (Plate.get_bounding_polygon, the same loop the debug Plates
    views stroke) as one colour over a dark halo. Neighbouring plates share an edge, so each
    boundary is the two plates' outlines drawn on top of each other."""
    ss = LINE_SUPERSAMPLE
    scale, offset_x, offset_y = _sphere_transform(projection, width, height)
    pixel_scale = render_image._stroke_scale(width) * ss
    loops = []
    for plate in world.plates:
        outline = plate.get_bounding_polygon()
        if len(outline) < 2:
            continue
        xy = render_image._project_points(projection, render_image._rotate(outline, view_rotation))
        loops.append(render_image._to_pixels(scale * ss, offset_x * ss, offset_y * ss, xy))
    layer = Image.new("RGBA", (width * ss, height * ss), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    halo_rgba = (*LINE_HALO_RGB, int(round(255 * PLATE_BOUNDARY_HALO_ALPHA)))
    halo_px = (PLATE_BOUNDARY_WIDTH_PX + 2 * PLATE_BOUNDARY_HALO_PX) * pixel_scale
    for loop in loops:
        _stroke_runs(draw, loop, halo_rgba, halo_px)
    for loop in loops:
        _stroke_runs(draw, loop, (*PLATE_BOUNDARY_RGB, 255), PLATE_BOUNDARY_WIDTH_PX * pixel_scale)
    return layer.resize((width, height), Image.Resampling.LANCZOS)


def _stroke_runs(draw: ImageDraw.ImageDraw, loop_px: np.ndarray, color: tuple[int, ...], width_px: float) -> None:
    """Stroke a closed pixel loop as joined polylines, broken wherever one hop is far longer
    than the loop's typical hop -- where it crosses the projection's seam -- the same rule
    render_image._stroke_robust_loop applies, but drawing each unbroken run as one polyline
    so wide strokes have no gaps at their joints."""
    closed = np.concatenate([loop_px, loop_px[:1]])
    hops = np.hypot(*np.diff(closed, axis=0).T)
    threshold = max(float(np.median(hops)) * 6, 20.0 * LINE_SUPERSAMPLE)
    cuts = np.flatnonzero(hops > threshold) + 1
    line_width = max(int(round(width_px)), 1)
    for run in np.split(closed, cuts):
        if len(run) >= 2:
            draw.line([tuple(p) for p in run], fill=color, width=line_width, joint="curve")
