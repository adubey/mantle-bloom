"""Continental collision for the regional mountain-range view (range_model.py).

Two continental plates meet along a suture running west-east. The southern plate underthrusts
(Himalaya-style). Convergence adds crust to a deforming wedge that widens as it grows, and the
elevation change is that added load minus the plate's flexural response, so volume is conserved
and foreland basins and erosional rebound follow without being drawn in.
"""

from __future__ import annotations

import numpy as np
from scipy.ndimage import zoom

CRUST_THICKNESS_M = 35_000.0
CRUST_DENSITY = 2700.0
MANTLE_DENSITY = 3300.0
GRAVITY = 9.81
# Thin-plate rigidity for an effective elastic thickness of 25 km.
FLEXURAL_RIGIDITY = 9.7e22

# Wedge width W = sqrt(W0^2 + GROWTH * shortening): critical-taper self-similar growth, reaching
# ~300 km after 400 km of convergence.
INITIAL_WIDTH_M = 110_000.0
WIDTH_GROWTH_M = 216_000.0
MAX_WIDTH_M = 450_000.0
# Share of the wedge on the underthrusting (pro) side.
PRO_SHARE = 0.65
# Share of converging crust that thickens this section; the rest is subducted or squeezed out
# along strike.
THICKENING_SHARE = 0.5
# Hot, thick crust cannot hold more than about this above the lowlands: beyond it the lower
# crust flows and the range widens into a plateau instead of rising.
CEILING_M = 5000.0
# Spreading rate, m^2/yr per metre of height above the ceiling.
SPREAD_DIFFUSIVITY = 0.4
# Share of the thickening taken up by the active frontal thrust, which builds the foothills.
FRONT_SHARE = 0.2
# 1/e half-width of the frontal thrust's Gaussian uplift band.
FRONT_HALF_WIDTH_M = 15_000.0


def coarse_noise(rng: np.random.Generator, n: int, wavelength_cells: float) -> np.ndarray:
    """Smooth zero-mean, unit-variance noise with features about `wavelength_cells` across."""
    knots = max(int(round(n / wavelength_cells)) + 3, 4)
    field = zoom(rng.standard_normal((knots, knots)), (n + 2) / knots, order=3)[:n, :n]
    return (field - field.mean()) / field.std()


class Collision:
    """Where crust is being added, on the coarse grid that tectonics and climate run on."""

    def __init__(self, rng: np.random.Generator, n: int, size_m: float):
        self.n = n
        self.dx = size_m / n
        x = (np.arange(n) + 0.5) * self.dx
        along = coarse_noise(rng, n, n / 4)[0]
        self.suture_y = size_m * 0.55 + 55_000.0 * np.sin(2 * np.pi * x / size_m * 0.8 + rng.uniform(0, 6)) \
            + 18_000.0 * along
        # Some strips thicken more and others less (lateral escape); the total is fixed.
        strength = np.clip(1.0 + 0.25 * coarse_noise(rng, n, n / 6)[1], 0.5, 1.6)
        self.strength = strength / strength.mean()
        self.front_wiggle = 12_000.0 * coarse_noise(rng, n, n / 10)[2]
        self.thrusts = np.exp(0.3 * coarse_noise(rng, n, n / 20))
        self.shortening_m = 0.0

    @property
    def width_m(self) -> float:
        return min(float(np.sqrt(INITIAL_WIDTH_M**2 + WIDTH_GROWTH_M * self.shortening_m)), MAX_WIDTH_M)

    def front_y(self) -> np.ndarray:
        """Where the active frontal thrust sits, metres north of the south edge, per column."""
        return self.suture_y - 0.85 * self.width_m * PRO_SHARE + self.front_wiggle

    def set_suture_segment(
        self, east0_km: float, north0_km: float, east1_km: float, north1_km: float
    ) -> None:
        """Move the plate suture along the straight segment from (east0, north0) to (east1, north1) km."""
        size_m = self.n * self.dx

        def col_of(east_km: float) -> int:
            return int(np.clip(np.floor(east_km * 1000.0 / self.dx), 0, self.n - 1))

        def y_of(north_km: float) -> float:
            return float(np.clip(north_km * 1000.0, 0.0, size_m))

        c0, y0 = col_of(east0_km), y_of(north0_km)
        c1, y1 = col_of(east1_km), y_of(north1_km)
        if c0 > c1:
            c0, c1 = c1, c0
            y0, y1 = y1, y0
        if c0 == c1:
            self.suture_y[c0] = y1
        else:
            self.suture_y[c0:c1 + 1] = np.linspace(y0, y1, c1 - c0 + 1)

    def thickening(self, convergence_m_per_yr: float, dt_yr: float) -> np.ndarray:
        """Crust (m) added to each coarse cell over `dt_yr`, and advance the wedge."""
        width = self.width_m
        y = (np.arange(self.n) + 0.5) * self.dx
        # Distance north of the suture.
        d = y[:, None] - self.suture_y[None, :]
        half = np.where(d < 0, width * PRO_SHARE, width * (1 - PRO_SHARE))
        wedge = np.where(np.abs(d) < half, 0.5 * (1 + np.cos(np.pi * np.clip(d / half, -1, 1))), 0.0)
        front_at = (self.front_y() - self.suture_y)[None, :]
        front = np.exp(-(((d - front_at) / FRONT_HALF_WIDTH_M) ** 2))
        wedge /= np.maximum(wedge.sum(axis=0, keepdims=True) * self.dx, 1.0)
        front /= np.maximum(front.sum(axis=0, keepdims=True) * self.dx, 1.0)
        # Individual thrust sheets take uneven shares, without changing a strip's total.
        profile = ((1 - FRONT_SHARE) * wedge + FRONT_SHARE * front) * self.thrusts
        profile /= np.maximum(profile.sum(axis=0, keepdims=True) * self.dx, 1e-12)
        # `strength` averages 1, so the whole map gains exactly what converged.
        converged = THICKENING_SHARE * CRUST_THICKNESS_M * convergence_m_per_yr * dt_yr
        added = converged * profile * self.strength[None, :]
        self.shortening_m += convergence_m_per_yr * dt_yr
        return added


def gravitational_spreading(height: np.ndarray, dx: float, dt_yr: float) -> np.ndarray:
    """Elevation change (m) as crust standing above the ceiling flows outward. Conserves volume."""
    h = height.copy()
    remaining = dt_yr
    while remaining > 0:
        excess = np.maximum(h - CEILING_M, 0.0)
        top = excess.max()
        if top == 0.0:
            break
        # Largest stable explicit step for the thickest cell.
        sub = min(remaining, 0.2 * dx**2 / (SPREAD_DIFFUSIVITY * top))
        for axis in (0, 1):
            a = [slice(None), slice(None)]
            b = [slice(None), slice(None)]
            a[axis], b[axis] = slice(None, -1), slice(1, None)
            lo, hi = tuple(a), tuple(b)
            mobility = SPREAD_DIFFUSIVITY * np.maximum(excess[lo], excess[hi])
            flux = mobility * (h[lo] - h[hi]) * sub / dx**2
            h[lo] -= flux
            h[hi] += flux
        remaining -= sub
    return h - height


def flexure(load_m: np.ndarray, dx: float, gravity_m_s2: float = GRAVITY) -> np.ndarray:
    """Downward deflection (m) under `load_m` metres of added (or, if negative, removed) crust."""
    n = load_m.shape[0]
    padded = np.pad(load_m, n // 2, mode="reflect")
    k = 2 * np.pi * np.fft.fftfreq(padded.shape[0], dx)
    k4 = (k[None, :] ** 2 + k[:, None] ** 2) ** 2
    response = CRUST_DENSITY * gravity_m_s2 / (FLEXURAL_RIGIDITY * k4 + MANTLE_DENSITY * gravity_m_s2)
    deflection = np.fft.ifft2(np.fft.fft2(padded) * response).real
    start = n // 2
    return deflection[start:start + n, start:start + n]
