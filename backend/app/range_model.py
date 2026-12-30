"""A zoomed-in, 1000 km square mountain range rising between two colliding continents.

Separate from the planet simulation: its own regular grid (500 m by default), its own state.
Tectonics (range_tectonics.py) and climate (range_climate.py) run on a coarse grid; drainage,
glaciers, river erosion and sediment run at full resolution in Rust (rust/src/range.rs).
Rows run south to north, columns west to east. Anything leaving the map is gone.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from . import compute_threads

import numpy as np
from scipy.ndimage import map_coordinates

from .range_climate import precipitation, snow_and_melt, snowline_elevation_m
from .range_tectonics import Collision, coarse_noise, flexure, gravitational_spreading

from ._native import require_rust

try:
    _rust = require_rust("range_surface_step_rs")
except ImportError:
    # Optional lesson routes report HTTP 503 when the solver cannot load.
    _rust = None

SIZE_M = 1_000_000.0
# Coarse-grid cells for tectonics, flexure and climate (4 km each).
COARSE_N = 250
# The north and south map edges drain to this height; the two continents start as gentle
# slopes rising from it to the line where they will meet.
BASE_ELEVATION_M = 200.0
DIVIDE_ELEVATION_M = 600.0
# Share of rainfall that reaches rivers rather than evaporating.
RUNOFF_COEFFICIENT = 0.65


def available() -> bool:
    return _rust is not None


def glacier_available() -> bool:
    """The glacier lesson also needs the SIA kernel. Surface lessons can run without it."""
    if not available():
        return False
    try:
        require_rust("range_glacier_sia_step_rs")
    except ImportError:
        return False
    return True


@dataclass(frozen=True)
class RangeControls:
    """Settings that can change while the range grows."""

    convergence_mm_per_yr: float = 20.0
    wind_from_deg: float = 200.0
    rainfall_m_per_yr: float = 1.0
    temperature_offset_c: float = 0.0
    latitude_deg: float = 32.0
    surface_gravity_m_s2: float = 9.81


def _upsample(coarse: np.ndarray, n: int) -> np.ndarray:
    """Bilinear, cell-centred."""
    at = (np.arange(n, dtype=np.float32) + 0.5) * (coarse.shape[0] / n) - 0.5
    return map_coordinates(coarse, np.meshgrid(at, at, indexing="ij"), order=1, mode="nearest")


def _block_mean(fine: np.ndarray, m: int) -> np.ndarray:
    k = fine.shape[0] // m
    return fine.reshape(m, k, m, k).mean(axis=(1, 3))


class MountainRange:
    @compute_threads.bounded
    def __init__(self, n: int = 2000, seed: int = 1, controls: RangeControls = RangeControls()):
        if not available():
            raise RuntimeError("the mountain-range model needs the Rust extension (./bin/setup.sh)")
        coarse = min(COARSE_N, n)
        if n % coarse:
            raise ValueError(f"grid size must be a multiple of {coarse}")
        rng = np.random.default_rng(seed)
        self.n = n
        self.dx = SIZE_M / n
        self.coarse_n = coarse
        self.controls = controls
        self.collision = Collision(rng, coarse, SIZE_M)
        self.years = 0.0
        # Rock volume ledger (m^3). The change in volume above any datum is
        # added - sediment out - edge out - flexure - edited.
        self.rock_added_m3 = 0.0
        self.sediment_out_m3 = 0.0
        self.edge_out_m3 = 0.0
        self.flexure_m3 = 0.0
        # Rock removed by `lower_terrain` (m^3, positive): a named sink, so the ledger closes.
        self.edited_m3 = 0.0
        # Low rolling country, with enough small-scale roughness to seed a drainage network.
        suture = _upsample(np.tile(self.collision.suture_y / SIZE_M, (coarse, 1)), n)
        north = ((np.arange(n) + 0.5) / n)[:, None]
        rise = np.where(north < suture, north / suture, (1 - north) / (1 - suture))
        z = BASE_ELEVATION_M + (DIVIDE_ELEVATION_M - BASE_ELEVATION_M) * rise
        for wavelength_m, amplitude in ((200_000, 120), (50_000, 60), (12_000, 25), (3_000, 8)):
            z += amplitude * coarse_noise(rng, n, wavelength_m / self.dx)
        self.z = z + rng.uniform(0.0, 1.0, z.shape)
        self.z[[0, -1]] = BASE_ELEVATION_M
        # Where each cell of the south and north edge rows is held: base level until reshape_ground moves it.
        self.edge_target = np.full((2, n), BASE_ELEVATION_M)
        # Rock strength varies; weak beds and fault zones steer the valleys.
        self.erodibility = np.exp(
            0.35 * coarse_noise(rng, n, 30_000 / self.dx) + 0.25 * coarse_noise(rng, n, 5_000 / self.dx)
        )
        self.discharge = np.zeros((n, n), np.float32)
        self.ice = np.zeros((n, n), np.float32)
        self.lake = np.zeros((n, n), np.float32)
        self.flow_dir = np.full((n, n), 8, np.uint8)
        self.precip = self._precipitation()

    def set_controls(self, **changes: float) -> None:
        self.controls = replace(self.controls, **changes)

    @compute_threads.bounded
    def reshape_ground(self, east_km: float, north_km: float, radius_km: float, change_m: float) -> np.ndarray:
        """Sink (negative `change_m`) or raise the ground inside a circle by up to `change_m` at its centre,
        fading smoothly to nothing at the rim, so the slope is gentle and continuous. The centre may lie on
        or beyond the map edge, where only part of the circle is on the map. The north and south edge
        rows are held at their new height from then on, which is how the model's outlets move. Returns the
        change made to every cell (m); the rock it adds or removes is booked as an edit, so the ledger closes."""
        x = (np.arange(self.n) + 0.5) * self.dx / 1000.0
        d2 = ((x[None, :] - east_km) ** 2 + (x[:, None] - north_km) ** 2) / radius_km**2
        delta = change_m * np.clip(1.0 - d2, 0.0, 1.0) ** 2
        self.z += delta
        self.edge_target += delta[[0, -1]]
        self.edited_m3 -= float(delta.sum()) * self.dx**2
        return delta

    @compute_threads.bounded
    def lower_terrain(self, east_km: float, north_km: float, radius_km: float, depth_m: float) -> float:
        """Lower the ground under a circular brush by up to `depth_m` at its centre, fading
        smoothly to nothing at the rim. Never digs below base level, and leaves the base-level
        edge rows alone. The edit is made on the live elevation, so the next step's flexure,
        drainage and erosion start from it. Returns the rock removed (m^3)."""
        x = (np.arange(self.n) + 0.5) * self.dx / 1000.0
        reach = int(np.ceil(radius_km * 1000.0 / self.dx)) + 1
        col0 = int(east_km * 1000.0 / self.dx)
        row0 = int(north_km * 1000.0 / self.dx)
        rows = slice(max(row0 - reach, 1), min(row0 + reach + 1, self.n - 1))
        cols = slice(max(col0 - reach, 0), min(col0 + reach + 1, self.n))
        if rows.start >= rows.stop or cols.start >= cols.stop:
            return 0.0
        d2 = ((x[cols][None, :] - east_km) ** 2 + (x[rows][:, None] - north_km) ** 2) / radius_km**2
        weight = np.clip(1.0 - d2, 0.0, 1.0) ** 2
        window = self.z[rows, cols]
        lowered = np.maximum(window - depth_m * weight, np.minimum(window, BASE_ELEVATION_M))
        removed = float((window - lowered).sum()) * self.dx**2
        self.z[rows, cols] = lowered
        self.edited_m3 += removed
        return removed

    def _precipitation(self) -> np.ndarray:
        c = self.controls
        height = _block_mean(self.z, self.coarse_n)
        return precipitation(height, SIZE_M / self.coarse_n, c.wind_from_deg, c.rainfall_m_per_yr)

    def snow_and_melt(self) -> tuple[np.ndarray, np.ndarray]:
        """Per-cell (snowfall, melt potential) in metres of water per year for current controls."""
        c = self.controls
        precip = _upsample(self.precip, self.n).astype(np.float64)
        return snow_and_melt(self.z, precip, c.latitude_deg, c.temperature_offset_c)

    def snowline_m(self) -> np.ndarray:
        """Per-cell equilibrium snowline elevation (m) where snowfall equals melt potential."""
        c = self.controls
        precip = _upsample(self.precip, self.n).astype(np.float64)
        return snowline_elevation_m(precip, c.latitude_deg, c.temperature_offset_c)

    def _surface_step(self, dt_yr: float) -> None:
        precip = _upsample(self.precip, self.n).astype(np.float64)
        snow, melt = self.snow_and_melt()
        z, discharge, ice, lake, flow_dir, sediment_out, edge_out = _rust.range_surface_step_rs(
            self.z.ravel(), self.n, precip.ravel(), snow.ravel(), melt.ravel(),
            self.erodibility.ravel(), RUNOFF_COEFFICIENT, BASE_ELEVATION_M, self.dx, dt_yr,
            self.controls.surface_gravity_m_s2,
        )
        shape = (self.n, self.n)
        self.z = z.reshape(shape)
        self.discharge = discharge.reshape(shape)
        self.ice = ice.reshape(shape)
        self.lake = lake.reshape(shape)
        self.flow_dir = flow_dir.reshape(shape)
        self.sediment_out_m3 += sediment_out
        self.edge_out_m3 += edge_out

    @compute_threads.bounded
    def step(self, dt_yr: float = 20_000.0) -> None:
        added = self.collision.thickening(self.controls.convergence_mm_per_yr / 1000.0, dt_yr)
        before = _block_mean(self.z, self.coarse_n)
        self.precip = self._precipitation()
        self.z += _upsample(added, self.n)
        self.rock_added_m3 += float(added.sum()) * (SIZE_M / self.coarse_n) ** 2
        self._surface_step(dt_yr)
        # The plate bends under the net load: new crust, less what rivers and ice carried away,
        # plus what they left behind.
        load = _block_mean(self.z, self.coarse_n) - before
        deflection = flexure(load, SIZE_M / self.coarse_n, self.controls.surface_gravity_m_s2)
        self.z -= _upsample(deflection, self.n)
        self.flexure_m3 += float(deflection.sum()) * (SIZE_M / self.coarse_n) ** 2
        spread = gravitational_spreading(_block_mean(self.z, self.coarse_n), SIZE_M / self.coarse_n, dt_yr)
        self.z += _upsample(spread, self.n)
        self._pin_base_level()
        self.years += dt_yr

    def _pin_base_level(self) -> None:
        """Flexure bends the whole grid; the north and south edges stay at their outlet heights (base level
        unless `reshape_ground` moved them)."""
        edges = self.z[[0, -1]]
        self.edge_out_m3 += float((edges - self.edge_target).sum()) * self.dx**2
        self.z[[0, -1]] = self.edge_target

    @compute_threads.bounded
    def stats(self) -> dict:
        return {
            "n": self.n,
            "dx_m": self.dx,
            "years": self.years,
            "max_elevation_m": float(self.z.max()),
            "mean_elevation_m": float(self.z.mean()),
            "ice_area_km2": float((self.ice > 5.0).sum() * (self.dx / 1000.0) ** 2),
            "max_discharge_m3s": float(self.discharge.max()),
            "wedge_width_km": self.collision.width_m / 1000.0,
            "shortening_km": self.collision.shortening_m / 1000.0,
            "rock_added_km3": self.rock_added_m3 / 1e9,
            "sediment_out_km3": self.sediment_out_m3 / 1e9,
            "edge_out_km3": self.edge_out_m3 / 1e9,
            "flexure_km3": self.flexure_m3 / 1e9,
            "edited_km3": self.edited_m3 / 1e9,
        }
