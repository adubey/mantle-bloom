"""1D transient flowline glacier solver for the mountain-range model (#1247).

Uses the same Glen's flow law constants and seasonal snow/melt physics as `/range`
(`backend/rust/src/range.rs` and `range_climate.py`), but integrates persistent ice
thickness $H(x, t)$ forward in time along a single valley flowline on a frozen bed.
This captures decadal-to-centennial glacier advance, retreat, and climate lag without
altering the geological balance-flux glaciers in `range.rs`.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from . import range_model
from .range_climate import (
    LAPSE_K_PER_M,
    _seasonal_snow_melt_table,
    sea_level_temperature,
    snow_and_melt,
    snowline_elevation_m,
)
from .range_model import MountainRange

# Physical constants matching backend/rust/src/range.rs.
ICE_PER_WATER = 1000.0 / 917.0
# Glen's A (Pa^-3 yr^-1) times four, standing in for basal sliding.
ICE_FLOW_A = 3.0e-16
# Shallow Ice Approximation prefactor 2 / (n + 2) * A * (rho_i * g)^n for n = 3.
def _glen_prefactor(gravity_m_s2: float) -> float:
    rho_g = 917.0 * float(gravity_m_s2)
    return 0.4 * ICE_FLOW_A * rho_g * rho_g * rho_g
MIN_GLACIER_ICE_M = 1.0
MAX_SUBSTEP_YR = 5.0
# 1D glacier solver substep cap (the 2D SIA solver in rust/src/range_glacier.rs uses 40_000).
MAX_SUBSTEPS = 20_000

# Flow directions as the Rust model numbers them: (row, column) offset to the receiver.
_OFFSETS = ((0, 1), (1, 1), (1, 0), (1, -1), (0, -1), (-1, -1), (-1, 0), (-1, 1))


@dataclass(frozen=True)
class GlacierFlowline:
    """1D valley geometry and climate inputs ordered from headwall (0) to outlet (N - 1)."""

    bed_m: np.ndarray
    width_m: np.ndarray
    precip_m_per_yr: np.ndarray
    dx_m: float
    latitude_deg: float = 32.0
    temperature_offset_c: float = 0.0
    surface_gravity_m_s2: float = 9.81

    def __post_init__(self) -> None:
        bed = np.asarray(self.bed_m, dtype=np.float64)
        width = np.asarray(self.width_m, dtype=np.float64)
        precip = np.asarray(self.precip_m_per_yr, dtype=np.float64)
        if bed.ndim != 1 or bed.size < 2:
            raise ValueError("bed_m must be a 1D array with at least 2 cells")
        if width.shape != bed.shape or precip.shape != bed.shape:
            raise ValueError("bed_m, width_m, and precip_m_per_yr must have the same shape")
        if np.any(width <= 0.0):
            raise ValueError("width_m must be positive everywhere")
        if self.dx_m <= 0.0:
            raise ValueError("dx_m must be positive")
        object.__setattr__(self, "bed_m", bed)
        object.__setattr__(self, "width_m", width)
        object.__setattr__(self, "precip_m_per_yr", precip)


@dataclass
class FlowlineGlacier:
    """Persistent 1D glacier state stepped forward with the Shallow Ice Approximation."""

    flowline: GlacierFlowline
    ice_m: np.ndarray = field(default=None)  # type: ignore[assignment]
    years: float = 0.0
    snow_added_m3: float = 0.0
    melted_m3: float = 0.0
    ice_out_m3: float = 0.0

    def __post_init__(self) -> None:
        n = self.flowline.bed_m.size
        if self.ice_m is None:
            self.ice_m = np.zeros(n, dtype=np.float64)
        else:
            ice = np.asarray(self.ice_m, dtype=np.float64).copy()
            if ice.shape != (n,):
                raise ValueError(f"ice_m must have shape ({n},)")
            self.ice_m = np.maximum(ice, 0.0)

    def set_temperature_offset(self, temperature_offset_c: float) -> None:
        f = self.flowline
        self.flowline = GlacierFlowline(
            bed_m=f.bed_m,
            width_m=f.width_m,
            precip_m_per_yr=f.precip_m_per_yr,
            dx_m=f.dx_m,
            latitude_deg=f.latitude_deg,
            temperature_offset_c=float(temperature_offset_c),
            surface_gravity_m_s2=f.surface_gravity_m_s2,
        )

    def snowline_m(self) -> np.ndarray:
        """Equilibrium snowline elevation (m) along the flowline for current climate."""
        f = self.flowline
        return snowline_elevation_m(f.precip_m_per_yr, f.latitude_deg, f.temperature_offset_c)

    def terminus_index(self, min_ice_m: float = MIN_GLACIER_ICE_M) -> int | None:
        """Index of the farthest downstream cell holding at least `min_ice_m` of ice."""
        indices = np.flatnonzero(self.ice_m >= min_ice_m)
        return int(indices[-1]) if indices.size else None

    def glacier_length_km(self, min_ice_m: float = MIN_GLACIER_ICE_M) -> float:
        """Distance (km) from the highest glacier cell to the terminus."""
        indices = np.flatnonzero(self.ice_m >= min_ice_m)
        if indices.size == 0:
            return 0.0
        return float((indices[-1] - indices[0] + 1) * self.flowline.dx_m / 1000.0)

    def step(self, dt_yr: float, temperature_offset_c: float | None = None) -> None:
        """Advance the 1D glacier by `dt_yr` model years using adaptive CFL substeps."""
        if dt_yr < 0.0:
            raise ValueError("dt_yr must be non-negative")
        if temperature_offset_c is not None:
            self.set_temperature_offset(temperature_offset_c)
        if dt_yr == 0.0:
            return

        f = self.flowline
        glen_prefactor = _glen_prefactor(f.surface_gravity_m_s2)
        dx = f.dx_m
        w = f.width_m
        w_face = 0.5 * (w[:-1] + w[1:])
        remaining = float(dt_yr)
        ice = self.ice_m.copy()
        years = self.years
        snow_added = self.snow_added_m3
        melted = self.melted_m3
        ice_out = self.ice_out_m3
        substeps = 0

        while remaining > 0.0:
            substeps += 1
            if substeps > MAX_SUBSTEPS:
                raise RuntimeError(f"1D glacier solver exceeded {MAX_SUBSTEPS} substeps")

            s = f.bed_m + ice
            grad_s = (s[1:] - s[:-1]) / dx
            # Centred face thickness with an upwind dry-donor guard so empty cells never donate ice.
            donor_has_ice = np.where(grad_s < 0.0, ice[:-1] > 0.0, ice[1:] > 0.0)
            h_face = np.where(donor_has_ice, 0.5 * (ice[:-1] + ice[1:]), 0.0)
            d_face = glen_prefactor * (h_face ** 5) * (grad_s ** 2)
            vol_flux = w_face * (-d_face * grad_s)

            # Free downstream outflow when ice reaches the outlet cell.
            out_slope = max(-(s[-1] - s[-2]) / dx, 0.0)
            d_out = glen_prefactor * (ice[-1] ** 5) * (out_slope ** 2)
            out_flux = w[-1] * d_out * out_slope if ice[-1] > 0.0 else 0.0

            d_max = max(float(d_face.max()), float(d_out))
            dt_cfl = 0.2 * (dx ** 2) / d_max if d_max > 1e-12 else MAX_SUBSTEP_YR
            dt_sub = min(remaining, MAX_SUBSTEP_YR, dt_cfl)

            # Scale each cell's outgoing face fluxes if they would drain more ice than it holds,
            # keeping volume exact without collapsing dt_sub on thin-donor/thick-neighbour faces.
            vol = w * ice * dx
            out_rate = np.zeros_like(vol)
            out_rate[:-1] += np.maximum(vol_flux, 0.0)
            out_rate[1:] += np.maximum(-vol_flux, 0.0)
            out_rate[-1] += out_flux
            needed = out_rate * dt_sub
            scale = np.where(needed > vol, np.divide(vol, needed, out=np.ones_like(vol), where=needed > 0.0), 1.0)
            face_scale = np.where(vol_flux >= 0.0, scale[:-1], scale[1:])
            vol_flux = vol_flux * face_scale
            out_flux = out_flux * float(scale[-1])

            flux_net = np.zeros_like(vol)
            flux_net[1:] += vol_flux
            flux_net[:-1] -= vol_flux
            flux_net[-1] -= out_flux

            snow_w, melt_w = snow_and_melt(
                s, f.precip_m_per_yr, f.latitude_deg, f.temperature_offset_c,
            )
            snow_vol = w * (snow_w * ICE_PER_WATER) * dx * dt_sub
            melt_pot_vol = w * (melt_w * ICE_PER_WATER) * dx * dt_sub

            available = np.maximum(vol + flux_net * dt_sub + snow_vol, 0.0)
            melted_vol = np.minimum(available, melt_pot_vol)
            ice = (available - melted_vol) / (w * dx)
            snow_added += float(snow_vol.sum())
            melted += float(melted_vol.sum())
            ice_out += float(out_flux * dt_sub)
            years += dt_sub
            remaining -= dt_sub

        self.ice_m = ice
        self.years = years
        self.snow_added_m3 = snow_added
        self.melted_m3 = melted
        self.ice_out_m3 = ice_out


def trace_flowline_from_range(
    model: MountainRange,
    start: tuple[int, int] | None = None,
    width_m: float | None = None,
) -> GlacierFlowline:
    """Extract a 1D downstream valley flowline from `model` following `model.flow_dir`.

    If `start` is omitted, starts from the highest cell that holds glacier ice (or the
    highest cell on the range if no ice is present). Uses the mean step length along the
    path as a uniform `dx_m` and a constant `model.dx` valley width unless `width_m` is
    given.
    """
    n = model.n
    if start is None:
        glacier_cells = model.ice > 0.0
        target = np.where(glacier_cells, model.z, -np.inf) if glacier_cells.any() else model.z
        r0, c0 = np.unravel_index(int(np.argmax(target)), model.z.shape)
        start = (int(r0), int(c0))

    path = [start]
    seen = {start}
    while True:
        r, c = path[-1]
        d = int(model.flow_dir[r, c])
        if d >= 8:
            break
        dr, dc = _OFFSETS[d]
        nr, nc = r + dr, c + dc
        if not (0 <= nr < n and 0 <= nc < n) or (nr, nc) in seen:
            break
        path.append((nr, nc))
        seen.add((nr, nc))

    if len(path) < 2:
        raise ValueError("flowline path must contain at least 2 cells")

    rows = np.array([p[0] for p in path])
    cols = np.array([p[1] for p in path])
    total_m = float(np.hypot(np.diff(rows), np.diff(cols)).sum() * model.dx)
    dx_m = total_m / (len(path) - 1)
    valley_width = float(width_m) if width_m is not None else float(model.dx)
    precip = range_model._upsample(model.precip, n)[rows, cols].astype(np.float64)
    return GlacierFlowline(
        bed_m=model.z[rows, cols].copy(),
        width_m=np.full(len(path), valley_width, dtype=np.float64),
        precip_m_per_yr=precip,
        dx_m=dx_m,
        latitude_deg=model.controls.latitude_deg,
        temperature_offset_c=model.controls.temperature_offset_c,
        surface_gravity_m_s2=model.controls.surface_gravity_m_s2,
    )


@dataclass
class GlacierCrop2D:
    """Persistent 2D glacier state on a frozen `/range` crop stepped via Rust SIA (#1256)."""

    bed_m: np.ndarray
    precip_m_per_yr: np.ndarray
    dx_m: float
    latitude_deg: float = 32.0
    temperature_offset_c: float = 0.0
    surface_gravity_m_s2: float = 9.81
    ice_m: np.ndarray = field(default=None)  # type: ignore[assignment]
    years: float = 0.0
    snow_added_m3: float = 0.0
    melted_m3: float = 0.0
    edge_out_m3: float = 0.0

    def __post_init__(self) -> None:
        bed = np.asarray(self.bed_m, dtype=np.float64)
        precip = np.asarray(self.precip_m_per_yr, dtype=np.float64)
        if bed.ndim != 2 or bed.shape[0] < 3 or bed.shape[1] < 3:
            raise ValueError("bed_m must be a 2D array of at least 3 x 3")
        if precip.shape != bed.shape:
            raise ValueError("precip_m_per_yr must match bed_m shape")
        if self.dx_m <= 0.0:
            raise ValueError("dx_m must be positive")
        self.bed_m = bed
        self.precip_m_per_yr = precip
        if self.ice_m is None:
            self.ice_m = np.zeros_like(bed)
        else:
            ice = np.asarray(self.ice_m, dtype=np.float64).copy()
            if ice.shape != bed.shape:
                raise ValueError("ice_m must match bed_m shape")
            self.ice_m = np.maximum(ice, 0.0)

    @classmethod
    def from_range_window(
        cls, model: MountainRange, r0: int, r1: int, c0: int, c1: int,
    ) -> GlacierCrop2D:
        """Build a 2D glacier crop from `[r0:r1, c0:c1]` of `model`."""
        precip = range_model._upsample(model.precip, model.n)[r0:r1, c0:c1].astype(np.float64)
        return cls(
            bed_m=model.z[r0:r1, c0:c1].copy(),
            precip_m_per_yr=precip,
            dx_m=float(model.dx),
            latitude_deg=model.controls.latitude_deg,
            temperature_offset_c=model.controls.temperature_offset_c,
            surface_gravity_m_s2=model.controls.surface_gravity_m_s2,
        )

    def snowline_m(self) -> np.ndarray:
        """Per-cell equilibrium snowline elevation (m) for current climate."""
        return snowline_elevation_m(self.precip_m_per_yr, self.latitude_deg, self.temperature_offset_c)

    def ice_area_km2(self, min_ice_m: float = MIN_GLACIER_ICE_M) -> float:
        """Total area (km^2) in the crop covered by at least `min_ice_m` of ice."""
        return float((self.ice_m >= min_ice_m).sum() * (self.dx_m / 1000.0) ** 2)

    def step(self, dt_yr: float, temperature_offset_c: float | None = None) -> None:
        """Advance the 2D glacier field by `dt_yr` model years using Rust SIA."""
        if dt_yr < 0.0:
            raise ValueError("dt_yr must be non-negative")
        if temperature_offset_c is not None:
            self.temperature_offset_c = float(temperature_offset_c)
        if dt_yr == 0.0:
            return
        if not range_model.glacier_available():
            raise RuntimeError("the 2D glacier solver needs the Rust extension (./bin/setup.sh)")
        table_t, snow_frac, melt = _seasonal_snow_melt_table(self.latitude_deg)
        table_dt = float(table_t[1] - table_t[0])
        sea_t = sea_level_temperature(self.latitude_deg) + self.temperature_offset_c
        nx = self.bed_m.shape[1]
        ice_out, snow_m3, melted_m3, edge_m3 = range_model._rust.range_glacier_sia_step_rs(
            self.bed_m.ravel(),
            self.ice_m.ravel(),
            nx,
            self.dx_m,
            float(dt_yr),
            self.precip_m_per_yr.ravel(),
            sea_t,
            LAPSE_K_PER_M,
            float(table_t[0]),
            table_dt,
            snow_frac,
            melt,
            self.surface_gravity_m_s2,
        )
        self.ice_m = ice_out.reshape(self.bed_m.shape)
        self.snow_added_m3 += snow_m3
        self.melted_m3 += melted_m3
        self.edge_out_m3 += edge_m3
        self.years += dt_yr
