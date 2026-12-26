"""Legacy atmospheric CFD state retained for old saves and deserialization (#1109, #1342)."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .. import healpix_grid


@dataclass
class AtmosphereCFDState:
    grid: healpix_grid.HealpixGrid
    is_ocean: np.ndarray  # (npix,) bool -- refreshed once per tectonics step
    elevation_m: np.ndarray  # (npix,) -- refreshed once per tectonics step
    u: np.ndarray  # (npix,) eastward wind, m/s
    v: np.ndarray  # (npix,) northward wind, m/s
    eta: np.ndarray  # (npix,) geopotential-height anomaly, m
    temperature_c: np.ndarray
    equilibrium_temperature_c: np.ndarray  # refreshed once per tectonics step
    elapsed_seconds: float = 0.0

    def resample_scalar_to_equirect(self, field: np.ndarray, height: int, width: int) -> np.ndarray:
        """Sample a legacy CFD scalar field on a latitude–longitude grid."""
        return healpix_grid.resample_to_equirect(self.grid, field, height, width)

    def resample_uv_to_equirect(self, height: int, width: int) -> tuple[np.ndarray, np.ndarray]:
        """Sample both legacy wind components on a latitude–longitude grid."""
        u = self.resample_scalar_to_equirect(self.u, height, width)
        v = self.resample_scalar_to_equirect(self.v, height, width)
        return u, v
