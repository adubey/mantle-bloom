"""Legacy atmospheric CFD state and standalone solver retained for old saves and diagnostics."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np

from . import climate, fluid_dynamics
from . import fluid_dynamics_healpix as fdh
from .. import healpix_grid, planet, trace
from ..healpix_grid import ang2pix_nest_scalar

if TYPE_CHECKING:
    from ..world import World

REDUCED_GRAVITY_M_S2 = 0.5
EFFECTIVE_TROPOSPHERE_DEPTH_M = 8000.0
ETA_TEMPERATURE_COUPLING_M_PER_C = 8.0
ETA_THERMAL_RELAXATION_PER_S = 3.0e-5

SURFACE_DRAG_BASE_PER_S = 1.0e-5
SURFACE_DRAG_OROGRAPHIC_PER_S = 8.0e-6
VISCOSITY_M2_S = 6.0e4

# Relaxation of (u, v) toward the latitude-banded target wind (see module docstring). Well
# above SURFACE_DRAG_BASE_PER_S so the forcing keeps a planetary circulation going against
# drag/viscosity/orographic damping -- though the steady state is only 0.42-0.66x of the
# target's 10 m speeds (climate.OCEAN_WIND_SPEED_M_S), not near them (#530) -- while still
# leaving Coriolis, the pressure-gradient/thermal term, and orographic deflection free to
# reshape the flow away from a pure zonal band -- tuned against a 60-step run (see
# docs/simulation-model/wind-and-rain.md).
WIND_FORCING_RELAXATION_PER_S = 1.0e-4

MOUNTAIN_OBSTACLE_ELEVATION_M = 2000.0
MOUNTAIN_OBSTACLE_RAMP_M = 800.0
MOUNTAIN_DEFLECTION_RATE_PER_S = 3.0e-4

TEMPERATURE_DIFFUSIVITY_M2_S = 3.0e4
RADIATIVE_RELAXATION_PER_S = 3.0e-6

MAX_SUBSTEPS_PER_STEP = 2000
SECONDS_PER_TECTONIC_STEP = 86400.0  # one simulated day, same as v1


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


def _equilibrium_temperature(world: "World", grid: healpix_grid.HealpixGrid, is_ocean: np.ndarray, elevation_m: np.ndarray) -> np.ndarray:
    """`climate.compute_land_temperature`/`compute_ocean_temperature_baseline` both assume
    the classic "(H,) insolation broadcasting against (H, W) cells" shape -- called here with
    `height=npix, width=1` (one pixel per "row", each its own independent insolation value)
    rather than trying to force HEALPix's genuinely 1D `(npix,)` layout into a `(1, npix)`
    single shared-insolation row, which would silently broadcast wrong (every pixel getting
    every *other* pixel's insolation too, an (npix, npix) result). Squeezed back to `(npix,)`
    after."""
    lat_deg = np.degrees(grid.lat_rad)
    forcing = climate.ClimateForcing.from_world(world)
    insolation = climate.compute_heating_index(lat_deg, forcing.effective_axial_tilt_deg, 1.0)
    land = climate.compute_land_temperature(
        insolation, elevation_m[:, None], world=world, spectral_gain=forcing.resolved_ground_gain,
    )[:, 0]
    ocean = climate.compute_ocean_temperature_baseline(
        insolation, grid.npix, 1, world=world, spectral_gain=forcing.resolved_ocean_gain,
    )[:, 0]
    return np.where(is_ocean, ocean, land)


TRADE_WIND_MAX_LAT = 30.0
WESTERLIES_MAX_LAT = 60.0
# Climatological mean 10 m wind speed (m/s) over open ocean, by |latitude| band centre: the
# ERA5 1990-2019 zonal means of the instantaneous speed, the two hemispheres averaged since
# this model has no hemispheric asymmetry (the Southern Ocean's 9.7-10.6 m/s and the northern
# storm tracks' 8.1-8.2 straddle the 45-55 deg values). See analysis/issue526/README.md and
# bin/debug/era5_surface_wind_climatology.py (#526). It is the *mean speed*, not the length
# of the mean vector -- mid-latitude transients make the two differ several-fold -- because
# every speed-linear consumer (weathering, evaporation) wants the former.
OCEAN_WIND_SPEED_LAT_DEG = np.array([5.0, 15.0, 25.0, 35.0, 45.0, 55.0, 65.0, 75.0, 85.0])
OCEAN_WIND_SPEED_M_S = np.array([5.5, 6.7, 6.6, 7.3, 8.9, 9.4, 8.0, 6.6, 5.9])
# Dimensionless: the tangent of the angle between the surface wind and the meridian is
# CORIOLIS_DEFLECTION_GAIN * sin(lat). A friction-Coriolis balance in the boundary layer gives
# tan = f / r = (2 * Omega / r) * sin(lat), so 1.8 corresponds to an effective drag rate r of
# 8.1e-5 s^-1. That is about five times Earth's: ERA5's trades (u/v ~ 2.4 at 10-20 deg) imply a
# gain of ~9, i.e. surface winds here are more meridional than Earth's. Kept at 1.8 because the
# original CFD forcing was calibrated at this value (#526).
CORIOLIS_DEFLECTION_GAIN = 1.8


def coriolis_parameter(lat_deg: np.ndarray, omega_rad_s: float | None = None) -> np.ndarray:
    if omega_rad_s is None or omega_rad_s == fluid_dynamics.EARTH_ANGULAR_VELOCITY_RAD_S:
        return np.sin(np.radians(lat_deg))
    return (omega_rad_s / fluid_dynamics.EARTH_ANGULAR_VELOCITY_RAD_S) * np.sin(np.radians(lat_deg))


def meridional_direction_for_lat(lat_deg: np.ndarray) -> np.ndarray:
    """+1 (northward) or -1 (southward): equatorward in the trade-wind and polar-easterly
    bands, poleward in the westerlies -- the near-surface branch of the real 3-cell
    circulation, kept as an empirical pattern (see module docstring)."""
    abs_lat = np.abs(lat_deg)
    hemisphere = np.where(lat_deg >= 0, 1.0, -1.0)
    toward_equator = -hemisphere
    toward_pole = hemisphere
    return np.where(abs_lat < TRADE_WIND_MAX_LAT, toward_equator, np.where(abs_lat < WESTERLIES_MAX_LAT, toward_pole, toward_equator))


def _planetary_wind(lat_deg: np.ndarray, omega_rad_s: float | None = None) -> tuple[np.ndarray, np.ndarray]:
    """(u, v), eastward/northward 10 m wind in m/s over flat open ocean: the near-surface
    branch of the three-cell circulation, meridional_direction_for_lat's band direction
    deflected by CORIOLIS_DEFLECTION_GAIN, at the ERA5 mean speed OCEAN_WIND_SPEED_M_S.
    The legacy solver relaxes toward this field."""
    speed = np.interp(np.abs(lat_deg), OCEAN_WIND_SPEED_LAT_DEG, OCEAN_WIND_SPEED_M_S)
    deflection = CORIOLIS_DEFLECTION_GAIN * coriolis_parameter(lat_deg, omega_rad_s)
    v = meridional_direction_for_lat(lat_deg) * speed / np.sqrt(1.0 + deflection ** 2)
    return deflection * v, v


def _target_wind(grid: healpix_grid.HealpixGrid, omega_rad_s: float | None = None) -> tuple[np.ndarray, np.ndarray]:
    """Latitude-banded ten-metre wind target for the legacy solver."""
    u_target, v_target = _planetary_wind(np.degrees(grid.lat_rad), omega_rad_s)
    return u_target.astype(np.float32), v_target.astype(np.float32)


def init_atmosphere_cfd(world: "World", terrain: climate.ClimateFields) -> AtmosphereCFDState:
    """Build standalone legacy CFD state from `terrain` (a
    `climate.compute_climate` diagnostic snapshot, whose seasonal annual-mean wind vector
    seeds the CFD state, on the equirectangular render/erosion grid) resampled onto a fresh
    HEALPix grid -- the HEALPix analogue of v1's own
    `init_atmosphere_cfd`, which bootstraps from the same diagnostic pipeline."""
    grid = healpix_grid.build(
        healpix_grid.nside_for_density(world.fluid_density), planet_radius_m=planet.radius_m(world),
    )
    lat_rows = terrain.lat_deg
    is_ocean = healpix_grid.resample_from_equirect(grid, terrain.is_ocean.astype(np.float64), lat_rows) > 0.5
    elevation_m = healpix_grid.resample_from_equirect(grid, terrain.elevation_m, lat_rows)
    u0 = healpix_grid.resample_from_equirect(grid, terrain.wind_u, lat_rows)
    v0 = healpix_grid.resample_from_equirect(grid, terrain.wind_v, lat_rows)
    temperature0 = healpix_grid.resample_from_equirect(grid, np.where(terrain.is_ocean, terrain.ocean_temperature_c, terrain.air_temperature_c), lat_rows)
    equilibrium_temperature_c = _equilibrium_temperature(world, grid, is_ocean, elevation_m)

    return AtmosphereCFDState(
        grid=grid,
        is_ocean=is_ocean,
        elevation_m=elevation_m.astype(np.float32),
        u=u0.astype(np.float32),
        v=v0.astype(np.float32),
        eta=np.zeros(grid.npix, dtype=np.float32),
        temperature_c=temperature0.astype(np.float32),
        equilibrium_temperature_c=equilibrium_temperature_c.astype(np.float32),
    )


def _mountain_deflection_geometry(elevation_m: np.ndarray, grid: healpix_grid.HealpixGrid):
    gx, gy = fdh.gradient(elevation_m, grid)
    magnitude = np.hypot(gx, gy)
    uphill_x = np.divide(gx, magnitude, out=np.zeros_like(gx), where=magnitude > 1e-12)
    uphill_y = np.divide(gy, magnitude, out=np.zeros_like(gy), where=magnitude > 1e-12)
    normal_x, normal_y = -uphill_x, -uphill_y
    tangent_x, tangent_y = -normal_y, normal_x
    ramp = np.clip((elevation_m - (MOUNTAIN_OBSTACLE_ELEVATION_M - MOUNTAIN_OBSTACLE_RAMP_M)) / (2.0 * MOUNTAIN_OBSTACLE_RAMP_M), 0.0, 1.0)
    return normal_x, normal_y, tangent_x, tangent_y, ramp


def _mountain_deflection_tendency(u: np.ndarray, v: np.ndarray, geom) -> tuple[np.ndarray, np.ndarray]:
    normal_x, normal_y, tangent_x, tangent_y, ramp = geom
    into_slope = np.clip(-(u * normal_x + v * normal_y), 0.0, None)
    rate = MOUNTAIN_DEFLECTION_RATE_PER_S * ramp * into_slope
    ax = rate * (normal_x + tangent_x)
    ay = rate * (normal_y + tangent_y)
    return ax, ay


def _atmosphere_substep_loop_kernel(  # noqa: C901
    u,
    v,
    eta,
    temperature_c,
    equilibrium_temperature_c,
    u_target,
    v_target,
    orographic_drag,
    normal_x,
    normal_y,
    tangent_x,
    tangent_y,
    ramp,
    f,
    neighbours,
    neighbour_valid,
    neighbour_dx_m,
    neighbour_dy_m,
    gradient_inv,
    world_xyz,
    east,
    north,
    radius_m,
    nside,
    order,
    dt_s,
    n_substeps,
    fast_substeps_per_block,
    reduced_gravity,
    trop_depth,
    eta_temp_coupling,
    eta_thermal_relaxation,
    viscosity,
    mountain_deflection_rate,
    wind_forcing_relaxation,
    temp_diffusivity,
    radiative_relaxation,
):
    """Subcycled fast/slow split of `step_atmosphere_cfd`'s substep loop -- the atmosphere
    twin of `ocean_cfd._ocean_substep_loop_kernel`; see that function's own docstring for
    the fast/slow rationale (unchanged here: the gravity-wave system alone needs `dt_s`,
    viscosity and temperature/humidity advection-diffusion are stable at the much larger
    `dt_outer`) and `step_atmosphere_cfd` for how `fast_substeps_per_block` is sized.
    Structural differences from the ocean kernel, carried over from the pre-split version:
    no `is_ocean` masking on `u`/`v`/`eta` (wind exists over land too), a per-pixel
    `orographic_drag` array instead of ocean's scalar bottom drag, the mountain-deflection
    tendency and the latitude-banded wind-forcing relaxation (`wind_forcing_relaxation *
    (u_target - u)`, see module docstring) both riding along in the fast momentum pass
    (purely local), and only temperature advection/diffusion/radiative-relaxation in the slow
    block (humidity/precipitation are diagnostic in climate.py now, not solved here) in place
    of ocean's sediment pickup/settling. One further consequence of the split: `eta_target`
    depends only on `temperature_c` (frozen for the whole block, since temperature only
    updates in the slow step now) via `temp_mean`, so both are computed once per block
    instead of once per fast substep."""
    npix = u.shape[0]
    n_neighbours = neighbours.shape[1]

    u_raw = np.empty(npix, dtype=np.float32)
    v_raw = np.empty(npix, dtype=np.float32)
    filt_u = np.empty(npix, dtype=np.float32)
    filt_v = np.empty(npix, dtype=np.float32)
    flux_u = np.empty(npix, dtype=np.float32)
    flux_v = np.empty(npix, dtype=np.float32)
    eta_raw = np.empty(npix, dtype=np.float32)
    eta_target = np.empty(npix, dtype=np.float32)
    gx_u = np.empty(npix, dtype=np.float32)
    gy_u = np.empty(npix, dtype=np.float32)
    gx_v = np.empty(npix, dtype=np.float32)
    gy_v = np.empty(npix, dtype=np.float32)
    advected_temp = np.empty(npix, dtype=np.float32)
    gx_temp = np.empty(npix, dtype=np.float32)
    gy_temp = np.empty(npix, dtype=np.float32)

    substeps_done = 0
    while substeps_done < n_substeps:
        block_count = n_substeps - substeps_done
        if block_count > fast_substeps_per_block:
            block_count = fast_substeps_per_block
        dt_outer = dt_s * block_count

        # Block setup: temperature_c is frozen until this block's slow update, so
        # eta_target (and the temp_mean it's built from) is constant across every fast
        # substep in this block -- computed once here instead of every fast substep.
        temp_sum = 0.0
        for i in range(npix):
            temp_sum += temperature_c[i]
        temp_mean = temp_sum / npix
        for i in range(npix):
            eta_target[i] = eta_temp_coupling * (temperature_c[i] - temp_mean)

        for _fast in range(block_count):
            # Fast Pass 1: gradient of eta only, fused with the local momentum update
            # (Coriolis + pressure-gradient + mountain-deflection + latitude-banded wind
            # forcing + orographic drag, all purely local given gx_eta/gy_eta) -- viscosity is
            # not here any more, it moved to the slow block below.
            for i in range(npix):
                ei = eta[i]
                atb_x = 0.0
                atb_y = 0.0
                for k in range(n_neighbours):
                    if neighbour_valid[i, k]:
                        nb = neighbours[i, k]
                        dx = neighbour_dx_m[i, k]
                        dy = neighbour_dy_m[i, k]
                        de = eta[nb] - ei
                        atb_x += dx * de
                        atb_y += dy * de
                g00 = gradient_inv[i, 0, 0]
                g01 = gradient_inv[i, 0, 1]
                g10 = gradient_inv[i, 1, 0]
                g11 = gradient_inv[i, 1, 1]
                gxe_i = g00 * atb_x + g01 * atb_y
                gye_i = g10 * atb_x + g11 * atb_y

                ui = u[i]
                vi = v[i]
                into_slope = -(ui * normal_x[i] + vi * normal_y[i])
                if into_slope < 0.0:
                    into_slope = 0.0
                rate = mountain_deflection_rate * ramp[i] * into_slope
                deflect_ax = rate * (normal_x[i] + tangent_x[i])
                deflect_ay = rate * (normal_y[i] + tangent_y[i])

                du_dt = f[i] * vi - reduced_gravity * gxe_i + deflect_ax + wind_forcing_relaxation * (u_target[i] - ui)
                dv_dt = -f[i] * ui - reduced_gravity * gye_i + deflect_ay + wind_forcing_relaxation * (v_target[i] - vi)

                u_raw[i] = (ui + dt_s * du_dt) / (1.0 + dt_s * orographic_drag[i])
                v_raw[i] = (vi + dt_s * dv_dt) / (1.0 + dt_s * orographic_drag[i])

            # Fast Pass 2: grid_noise_filter of u_raw/v_raw, fused with the tropospheric
            # mass-flux prep.
            for i in range(npix):
                total_u = 0.0
                total_v = 0.0
                count = 0
                for k in range(n_neighbours):
                    if neighbour_valid[i, k]:
                        nb = neighbours[i, k]
                        total_u += u_raw[nb]
                        total_v += v_raw[nb]
                        count += 1
                if count == 0:
                    count = 1
                avg_u = total_u / count
                avg_v = total_v / count
                fu = u_raw[i] + 0.05 * (avg_u - u_raw[i])
                fv = v_raw[i] + 0.05 * (avg_v - v_raw[i])
                filt_u[i] = fu
                filt_v[i] = fv
                flux_u[i] = trop_depth * fu
                flux_v[i] = trop_depth * fv

            # Fast Pass 3: divergence of the tropospheric mass flux, fused with the
            # continuity/eta update (using this block's frozen eta_target) and writing this
            # substep's final u/v.
            for i in range(npix):
                fui = flux_u[i]
                fvi = flux_v[i]
                atbx_fu = 0.0
                atby_fu = 0.0
                atbx_fv = 0.0
                atby_fv = 0.0
                for k in range(n_neighbours):
                    if neighbour_valid[i, k]:
                        nb = neighbours[i, k]
                        dx = neighbour_dx_m[i, k]
                        dy = neighbour_dy_m[i, k]
                        dfu = flux_u[nb] - fui
                        dfv = flux_v[nb] - fvi
                        atbx_fu += dx * dfu
                        atby_fu += dy * dfu
                        atbx_fv += dx * dfv
                        atby_fv += dy * dfv
                g00 = gradient_inv[i, 0, 0]
                g01 = gradient_inv[i, 0, 1]
                g10 = gradient_inv[i, 1, 0]
                g11 = gradient_inv[i, 1, 1]
                du_dx = g00 * atbx_fu + g01 * atby_fu
                dv_dy = g10 * atbx_fv + g11 * atby_fv
                flux_divergence = du_dx + dv_dy
                eta_raw[i] = eta[i] - dt_s * flux_divergence + dt_s * eta_thermal_relaxation * (eta_target[i] - eta[i])
                u[i] = filt_u[i]
                v[i] = filt_v[i]

            # Fast Pass 4: grid_noise_filter(eta_raw) -> this substep's final eta.
            for i in range(npix):
                total = 0.0
                count = 0
                for k in range(n_neighbours):
                    if neighbour_valid[i, k]:
                        total += eta_raw[neighbours[i, k]]
                        count += 1
                if count == 0:
                    count = 1
                avg = total / count
                eta[i] = eta_raw[i] + 0.05 * (avg - eta_raw[i])

        # Slow Pass 1: first-derivative gather of u, v (post fast-sub-cycle).
        for i in range(npix):
            ui = u[i]
            vi = v[i]
            atb_x_u = 0.0
            atb_y_u = 0.0
            atb_x_v = 0.0
            atb_y_v = 0.0
            for k in range(n_neighbours):
                if neighbour_valid[i, k]:
                    nb = neighbours[i, k]
                    dx = neighbour_dx_m[i, k]
                    dy = neighbour_dy_m[i, k]
                    du = u[nb] - ui
                    dv = v[nb] - vi
                    atb_x_u += dx * du
                    atb_y_u += dy * du
                    atb_x_v += dx * dv
                    atb_y_v += dy * dv
            g00 = gradient_inv[i, 0, 0]
            g01 = gradient_inv[i, 0, 1]
            g10 = gradient_inv[i, 1, 0]
            g11 = gradient_inv[i, 1, 1]
            gx_u[i] = g00 * atb_x_u + g01 * atb_y_u
            gy_u[i] = g10 * atb_x_u + g11 * atb_y_u
            gx_v[i] = g00 * atb_x_v + g01 * atb_y_v
            gy_v[i] = g10 * atb_x_v + g11 * atb_y_v

        # Slow Pass 2: second derivative (laplacian) of u/v -> explicit viscosity increment
        # over dt_outer.
        for i in range(npix):
            gxu_i = gx_u[i]
            gyu_i = gy_u[i]
            gxv_i = gx_v[i]
            gyv_i = gy_v[i]
            a_u = 0.0
            b_u = 0.0
            c_u = 0.0
            d_u = 0.0
            a_v = 0.0
            b_v = 0.0
            c_v = 0.0
            d_v = 0.0
            for k in range(n_neighbours):
                if neighbour_valid[i, k]:
                    nb = neighbours[i, k]
                    dx = neighbour_dx_m[i, k]
                    dy = neighbour_dy_m[i, k]
                    dgxu = gx_u[nb] - gxu_i
                    dgyu = gy_u[nb] - gyu_i
                    dgxv = gx_v[nb] - gxv_i
                    dgyv = gy_v[nb] - gyv_i
                    a_u += dx * dgxu
                    b_u += dy * dgxu
                    c_u += dx * dgyu
                    d_u += dy * dgyu
                    a_v += dx * dgxv
                    b_v += dy * dgxv
                    c_v += dx * dgyv
                    d_v += dy * dgyv
            g00 = gradient_inv[i, 0, 0]
            g01 = gradient_inv[i, 0, 1]
            g10 = gradient_inv[i, 1, 0]
            g11 = gradient_inv[i, 1, 1]
            lap_u_i = (g00 * a_u + g01 * b_u) + (g10 * c_u + g11 * d_u)
            lap_v_i = (g00 * a_v + g01 * b_v) + (g10 * c_v + g11 * d_v)
            u[i] = u[i] + dt_outer * viscosity * lap_u_i
            v[i] = v[i] + dt_outer * viscosity * lap_v_i

        # Slow Pass 3: semi_lagrangian_advect of temperature_c over dt_outer, using this
        # block's final u/v (unconditionally stable regardless of dt).
        for i in range(npix):
            ox = -u[i] * dt_outer
            oy = -v[i] * dt_outer
            sx = world_xyz[i, 0] + (ox * east[i, 0] + oy * north[i, 0]) / radius_m
            sy = world_xyz[i, 1] + (ox * east[i, 1] + oy * north[i, 1]) / radius_m
            sz = world_xyz[i, 2] + (ox * east[i, 2] + oy * north[i, 2]) / radius_m
            norm = math.sqrt(sx * sx + sy * sy + sz * sz)
            sx /= norm
            sy /= norm
            sz /= norm
            if sz > 1.0:
                sz = 1.0
            elif sz < -1.0:
                sz = -1.0
            src_lon = math.atan2(sy, sx)
            src_lat = math.asin(sz)
            src_pix = ang2pix_nest_scalar(nside, order, src_lon, src_lat)
            advected_temp[i] = temperature_c[src_pix]

        # Slow Pass 4: first-derivative gather of advected_temp.
        for i in range(npix):
            ti = advected_temp[i]
            atbx_t = 0.0
            atby_t = 0.0
            for k in range(n_neighbours):
                if neighbour_valid[i, k]:
                    nb = neighbours[i, k]
                    dx = neighbour_dx_m[i, k]
                    dy = neighbour_dy_m[i, k]
                    dt_ = advected_temp[nb] - ti
                    atbx_t += dx * dt_
                    atby_t += dy * dt_
            g00 = gradient_inv[i, 0, 0]
            g01 = gradient_inv[i, 0, 1]
            g10 = gradient_inv[i, 1, 0]
            g11 = gradient_inv[i, 1, 1]
            gx_temp[i] = g00 * atbx_t + g01 * atby_t
            gy_temp[i] = g10 * atbx_t + g11 * atby_t

        # Slow Pass 5: second derivative (laplacian) of advected_temp, fused with radiative
        # relaxation -- this block's final temperature write, all over dt_outer.
        for i in range(npix):
            gxt_i = gx_temp[i]
            gyt_i = gy_temp[i]
            a_t = 0.0
            b_t = 0.0
            c_t = 0.0
            d_t = 0.0
            for k in range(n_neighbours):
                if neighbour_valid[i, k]:
                    nb = neighbours[i, k]
                    dx = neighbour_dx_m[i, k]
                    dy = neighbour_dy_m[i, k]
                    dgxt = gx_temp[nb] - gxt_i
                    dgyt = gy_temp[nb] - gyt_i
                    a_t += dx * dgxt
                    b_t += dy * dgxt
                    c_t += dx * dgyt
                    d_t += dy * dgyt
            g00 = gradient_inv[i, 0, 0]
            g01 = gradient_inv[i, 0, 1]
            g10 = gradient_inv[i, 1, 0]
            g11 = gradient_inv[i, 1, 1]
            lap_t = (g00 * a_t + g01 * b_t) + (g10 * c_t + g11 * d_t)

            diffused_temp = advected_temp[i] + dt_outer * temp_diffusivity * lap_t
            final_temp = diffused_temp + dt_outer * radiative_relaxation * (equilibrium_temperature_c[i] - diffused_temp)
            temperature_c[i] = final_temp

        substeps_done += block_count

    return u, v, eta, temperature_c


def _atmosphere_backend(state: AtmosphereCFDState) -> str:
    """Native or fallback backend selected for this legacy state."""
    fields = (state.u, state.v, state.eta, state.temperature_c)
    if (fdh._rust_cfd is not None and hasattr(fdh._rust_cfd, "AtmosphereContext")
            and all(a.dtype == np.float32 for a in fields) and fdh._native_stencil_grid(state.grid)):
        return "rust"
    return "python"


def _rust_atmosphere_context(grid, equilibrium, target_u, target_v, drag, normals, coriolis, dt_s, block_size):
    """Snapshot invariant forcing and grid once per step, shared across chunks (#1043)."""
    normal_x, normal_y, tangent_x, tangent_y, ramp = normals
    forcing = np.ascontiguousarray(np.stack((equilibrium, target_u, target_v, drag, normal_x, normal_y, tangent_x, tangent_y, ramp, coriolis)), dtype=np.float64)
    geometry = np.ascontiguousarray(np.stack((grid.world_xyz, grid.east, grid.north)), dtype=np.float64)
    constants = np.asarray((
        grid.planet_radius_m, dt_s, REDUCED_GRAVITY_M_S2, EFFECTIVE_TROPOSPHERE_DEPTH_M,
        ETA_TEMPERATURE_COUPLING_M_PER_C, ETA_THERMAL_RELAXATION_PER_S, VISCOSITY_M2_S,
        MOUNTAIN_DEFLECTION_RATE_PER_S, WIND_FORCING_RELAXATION_PER_S,
        TEMPERATURE_DIFFUSIVITY_M2_S, RADIATIVE_RELAXATION_PER_S,
    ), dtype=np.float64)
    return fdh._rust_cfd.AtmosphereContext(
        forcing, np.ascontiguousarray(grid.neighbours, dtype=np.int64), np.ascontiguousarray(grid.neighbour_valid),
        np.ascontiguousarray(grid.neighbour_dx_m), np.ascontiguousarray(grid.neighbour_dy_m),
        np.ascontiguousarray(grid.gradient_inv), geometry, constants, grid.nside, grid.order, block_size,
    )


def step_atmosphere_cfd(world: "World", state: AtmosphereCFDState, seconds: float) -> None:
    grid = state.grid
    wave_speed = float(np.sqrt(REDUCED_GRAVITY_M_S2 * EFFECTIVE_TROPOSPHERE_DEPTH_M))
    current_speed = float(np.hypot(state.u, state.v).max(initial=0.0))
    n_substeps, dt_s = fluid_dynamics.cfl_substeps(seconds, fdh.min_spacing_m(grid), wave_speed, current_speed, MAX_SUBSTEPS_PER_STEP)

    max_diffusivity = max(VISCOSITY_M2_S, TEMPERATURE_DIFFUSIVITY_M2_S)
    dt_outer_limit = fluid_dynamics.diffusion_stable_dt(fdh.min_spacing_m(grid), max_diffusivity)
    fast_substeps_per_block = max(1, int(dt_outer_limit // dt_s))

    orographic_drag = SURFACE_DRAG_BASE_PER_S + SURFACE_DRAG_OROGRAPHIC_PER_S * np.clip(state.elevation_m / MOUNTAIN_OBSTACLE_ELEVATION_M, 0.0, 1.0)
    normal_x, normal_y, tangent_x, tangent_y, ramp = _mountain_deflection_geometry(state.elevation_m, grid)
    omega = planet.angular_velocity_rad_s(world, "fluid")
    f = fluid_dynamics.coriolis_parameter(np.degrees(grid.lat_rad), omega)
    u_target, v_target = _target_wind(grid, omega)

    u = state.u.copy()
    v = state.v.copy()
    eta = state.eta.copy()
    temperature_c = state.temperature_c.copy()
    orographic_drag_f32 = orographic_drag.astype(np.float32)

    # Chunk at fast_substeps_per_block boundaries so cancellation is checked promptly
    # without altering the fast/slow subcycling sequence.
    blocks_per_chunk = max(1, 64 // fast_substeps_per_block)
    chunk_limit = blocks_per_chunk * fast_substeps_per_block
    rust_context = None
    if _atmosphere_backend(state) == "rust":
        rust_context = _rust_atmosphere_context(
            grid, state.equilibrium_temperature_c, u_target, v_target, orographic_drag_f32,
            (normal_x, normal_y, tangent_x, tangent_y, ramp), f, dt_s, fast_substeps_per_block,
        )
    remaining = n_substeps
    while remaining > 0:
        trace.check_cancelled()
        batch = min(remaining, chunk_limit)
        args = (
            u,
            v,
            eta,
            temperature_c,
            state.equilibrium_temperature_c,
            u_target,
            v_target,
            orographic_drag_f32,
            normal_x,
            normal_y,
            tangent_x,
            tangent_y,
            ramp,
            f,
            grid.neighbours,
            grid.neighbour_valid,
            grid.neighbour_dx_m,
            grid.neighbour_dy_m,
            grid.gradient_inv,
            grid.world_xyz,
            grid.east,
            grid.north,
            grid.planet_radius_m,
            grid.nside,
            grid.order,
            dt_s,
            batch,
            fast_substeps_per_block,
            REDUCED_GRAVITY_M_S2,
            EFFECTIVE_TROPOSPHERE_DEPTH_M,
            ETA_TEMPERATURE_COUPLING_M_PER_C,
            ETA_THERMAL_RELAXATION_PER_S,
            VISCOSITY_M2_S,
            MOUNTAIN_DEFLECTION_RATE_PER_S,
            WIND_FORCING_RELAXATION_PER_S,
            TEMPERATURE_DIFFUSIVITY_M2_S,
            RADIATIVE_RELAXATION_PER_S,
        )
        if rust_context is not None:
            u, v, eta, temperature_c = rust_context.step(u, v, eta, temperature_c, batch)
        else:
            u, v, eta, temperature_c = _atmosphere_substep_loop_kernel(*args)
        remaining -= batch
    state.u, state.v, state.eta = u, v, eta
    state.temperature_c = temperature_c
    state.elapsed_seconds += dt_s * n_substeps
