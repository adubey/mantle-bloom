"""Layout of the climate's latitude-longitude grid.

A leaf module, apart from `geometry`, so wind and other kernels that take this grid as an
input don't import `climate` and, through it, the world-stepping import cycle (#1184).
`climate` re-exports every name here.
"""

from __future__ import annotations

import numpy as np

from .. import geometry

# Starting resolution -- tunable/benchmarked the same way GRID_SPACING_KM was tuned for the
# render grid. 2 degrees per cell in each direction. Reference value for the default
# World.climate_density == 1.0 -- see grid_dimensions below for how a world's own chosen
# density (set once at generation, like plates.py's own node_density) scales it at runtime.
GRID_HEIGHT = 90
GRID_WIDTH = 180

# UI-facing choices for World.climate_density (the "climate & biome resolution" generation
# choice) -- a discrete set, not a free-form slider, same reasoning plates.py's own
# NODE_DENSITY_CHOICES gives for node_density: there's no natural continuous unit for "how
# many grid cells," only "how many times as many per dimension." 0.5 (half the default
# multiplier) is a lower-resolution option -- a coarser grid, so climate-and-biomes-only
# stepping (or any step where climate.py's own grid computation dominates the cost) runs
# faster. 4.0 (the default, the UI's "Standard") is the finest option most worlds pay for --
# quadruple the reference resolution in each dimension (16x the reference cell count), for
# sharp Temperature/Wind/Currents/Humidity/Precipitation/Biome/Combined/Resources/
# Soil-Quality maps at a real per-step cost. 8.0 (the UI's "High," paired there with
# node_density=6.0 -- see frontend App.tsx's DETAIL_CHOICES) doubles that again: 8x the
# reference resolution per dimension, 64x the reference cell count, for the rare case where
# even 4.0's maps read as blocky.
CLIMATE_DENSITY_CHOICES = (0.5, 1.0, 2.0, 4.0, 8.0)
DEFAULT_CLIMATE_DENSITY = 4.0


def grid_dimensions(climate_density: float) -> tuple[int, int]:
    """(height, width) for a world generated at `climate_density` -- GRID_HEIGHT/GRID_WIDTH
    each scaled directly by the density multiplier (not sqrt, unlike plates.py's own
    node_density -> line_spacing_rad relationship): the UI's own framing is "double the
    density in each dimension," so density=2.0 means literally double the rows *and* double
    the columns (4x the total cells), not double the total cell count. Every caller that
    computes climate against a specific World should pass this rather than the bare
    GRID_HEIGHT/GRID_WIDTH constants, so a world generated at a non-default density stays
    self-consistent for its entire life (every step, not just the moment it's generated) --
    the same "thread the world's own chosen density through, don't read the bare module
    constant" precedent elevation_lines.line_spacing_rad already sets."""
    return round(GRID_HEIGHT * climate_density), round(GRID_WIDTH * climate_density)


def build_grid(height: int, width: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Row 0 = north pole, row increases southward; column increases eastward, wraps.
    Returns (lat_deg (H,), lon_deg (W,), world_xyz (H,W,3))."""
    lat_deg = 90.0 - (np.arange(height) + 0.5) * (180.0 / height)
    lon_deg = -180.0 + (np.arange(width) + 0.5) * (360.0 / width)
    lat_grid = np.repeat(lat_deg[:, None], width, axis=1)
    lon_grid = np.repeat(lon_deg[None, :], height, axis=0)
    world_xyz = geometry.latlon_to_xyz(np.radians(lat_grid), np.radians(lon_grid))
    return lat_deg, lon_deg, world_xyz


def grid_cell_indices(
    lat_deg: np.ndarray, lon_deg: np.ndarray, shape: tuple[int, int],
) -> tuple[np.ndarray, np.ndarray]:
    """Nearest cell centers in the unrotated climate grid. Longitude wraps at the seam."""
    height, width = shape
    row = np.clip(np.floor((90.0 - lat_deg) / (180.0 / height)).astype(np.intp), 0, height - 1)
    col = np.floor((lon_deg + 180.0) / (360.0 / width)).astype(np.intp) % width
    return row, col
