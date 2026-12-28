"""Time-step sizing and Coriolis forcing for the Rust atmospheric CFD solver."""

from __future__ import annotations

import numpy as np

EARTH_ANGULAR_VELOCITY_RAD_S = 7.292e-5


def coriolis_parameter(lat_deg: np.ndarray, omega_rad_s: float | None = None) -> np.ndarray:
    """Real f = 2*Omega*sin(lat), (H,) broadcastable against an (H, W) field via `[:, None]`."""
    omega = EARTH_ANGULAR_VELOCITY_RAD_S if omega_rad_s is None else float(omega_rad_s)
    return 2.0 * omega * np.sin(np.radians(lat_deg))


def cfl_substeps(seconds: float, min_spacing_m: float, wave_speed_m_s: float, max_advect_speed_m_s: float, max_substeps: int) -> tuple[int, float]:
    """(n_substeps, dt_s) -- as many CFL-stable substeps as `min_spacing_m` (the grid's
    smallest neighbour spacing, `fluid_dynamics_healpix.min_spacing_m`) and gravity-wave
    speed (plus whatever advection speed is already present) demand to cover `seconds` of real time, capped at `max_substeps` (a hard
    safety ceiling on worst-case request time -- mirrors main.py's own MAX_ANIMATION_FRAMES
    precedent) rather than left unbounded. `dt_s` always evenly divides `seconds` (n_substeps
    computed first, dt derived from it) so repeated substepping lands on exactly `seconds`
    elapsed, not slightly over."""
    fastest = max(wave_speed_m_s, max_advect_speed_m_s, 1e-6)
    cfl_safety = 0.4
    dt_stable = cfl_safety * min_spacing_m / fastest
    n_substeps = max(1, int(np.ceil(seconds / dt_stable)))
    n_substeps = min(n_substeps, max_substeps)
    return n_substeps, seconds / n_substeps


def diffusion_stable_dt(min_spacing_m: float, max_diffusivity_m2_s: float, safety: float = 1.0) -> float:
    """Bound the outer diffusion step independently of the faster gravity waves."""
    return safety * min_spacing_m * min_spacing_m / (4.0 * max(max_diffusivity_m2_s, 1e-9))
