"""Time-step sizing and the Coriolis parameter shared by the shallow-water solver
(`atmosphere_cfd.py`, on the HEALPix grid of `fluid_dynamics_healpix.py`).

The equirectangular-grid stencils, advection and polar filters this module once held, with
their Numba kernels and a Rust port, had no production caller after the solver moved to
HEALPix; they were removed under #1043.
"""

from __future__ import annotations

import numpy as np

# Real Earth rotation rate (rad/s) -- unlike climate.py's own `coriolis_parameter` (a bare
# `sin(lat)` proxy, fine for that module's stylized, unitless deflection heuristics), a real
# momentum equation needs a dimensionally real Coriolis parameter `f = 2*OMEGA*sin(lat)`.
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
    """The explicit-diffusion stability bound (`dx^2 / (4 * diffusivity)`, the standard 2D
    FTCS limit) for the *slowest*-changing terms a solver's substep loop advances --
    viscosity and tracer diffusion, never the gravity-wave term `cfl_substeps` itself bounds.
    `safety` defaults to 1.0 (the bound itself, no extra margin) rather than `cfl_substeps`'
    own 0.4 `cfl_safety` -- unlike that constant (tuned empirically against the co-located
    grid's computational noise mode), this is a hard mathematical stability criterion with
    nothing else to tune around; stress-testing the v2 ocean solver at `safety` up to 20x this
    value over 80 real tectonic steps never produced instability at production settings, so
    1.0 is not cutting it close. Callers pass the max of every diffusivity constant their
    kernel uses (viscosity, temperature diffusivity, sediment/humidity diffusivity, ...):
    whichever is largest sets the tightest bound, so every other term is automatically
    satisfied too. Used to size the "slow" outer-block cadence in the ocean/atmosphere v2
    solvers' subcycled fast/slow split -- see those modules' own docstrings -- never to
    replace `cfl_substeps`' own fast-dt computation, which stays exactly as it was."""
    return safety * min_spacing_m * min_spacing_m / (4.0 * max(max_diffusivity_m2_s, 1e-9))
