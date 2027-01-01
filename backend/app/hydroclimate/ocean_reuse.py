"""Carry one step's ocean circulation into the next, between full solves (GitHub #1421).

A full solve spins up 180 days from rest. Coastlines move far less than one ocean cell between
steps, so most steps instead start from the previous solution and integrate a short correction.
Cells keep their values by global HEALPix ID and SST travels as its anomaly from the radiative
equilibrium SST. On a schedule the correction is as long as a full spin-up but still starts from
the previous solution, so the currents don't jump. A solve starts from rest again only when there
is nothing to carry or the ocean has changed too much. See analysis/issue1421/README.md for the measurements behind the thresholds.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components

from . import ocean

# A long (full-length) correction once this much time has passed since the last one, however many
# steps that took.
REFRESH_YEARS = 1_000_000.0
# Simulated days integrated on top of a carried state.
CORRECTION_DAYS = 10.0
# Solve from rest when the ocean has changed this much since the last full-length solve. Ordinary 10,000-year steps move up to
# 3% of the wet cells and 0.08 of the wind; the flood measured in #1421 moved 27% and 0.2.
MAX_WET_CHANGE = 0.05
MAX_WIND_CHANGE = 0.12  # RMS vector change over RMS speed, on cells wet both times
MAX_SST_EQ_CHANGE_C = 1.0
# A strait opening or closing counts when it separates or joins bodies of at least this many cells.
MIN_BASIN_CELLS = 8


@dataclass(frozen=True, eq=False)
class OceanMemory:
    """The last ocean solution, and the inputs of the last full-length solve (`full_*`). Saved with
    the climate cache, so a reload continues the same schedule."""

    nside: int
    planet_radius_m: float
    omega_rad_s: float
    tidal_diffusivity_m2_s: float
    # The last solution, on its own wet cells and wet-wet faces.
    wet_indices: np.ndarray
    eta_m: np.ndarray
    u_n: np.ndarray
    u_east: np.ndarray
    u_north: np.ndarray
    sst_c: np.ndarray
    sst_eq_c: np.ndarray
    # The last full-length solve.
    full_elapsed_years: float
    full_wet_indices: np.ndarray
    full_wind_east: np.ndarray
    full_wind_north: np.ndarray
    full_sst_eq_c: np.ndarray


@dataclass
class OceanReuse:
    """One climate solve's use of the memory. `previous` is None for a solve that must be full;
    `memory` is what the solve leaves behind."""

    previous: OceanMemory | None
    elapsed_years: float
    memory: OceanMemory | None = None
    # Why the solve ran full-length (None: a short correction). Only "schedule" still starts from
    # the previous solution.
    refresh: str | None = None


def _wet_mask(n: int, indices: np.ndarray) -> np.ndarray:
    mask = np.zeros(n, bool)
    mask[indices] = True
    return mask


def _faces(mesh: ocean.OceanMesh) -> tuple[np.ndarray, np.ndarray]:
    faces = ocean._cached_faces(mesh.nside, mesh.planet_radius_m)
    return np.asarray(faces.cell_i), np.asarray(faces.cell_j)


def _basins(mesh: ocean.OceanMesh, wet_indices: np.ndarray) -> np.ndarray:
    """A connected-body label for every global cell of this coastline."""
    ci, cj = _faces(mesh)
    wet = _wet_mask(mesh.n_global, wet_indices)
    keep = wet[ci] & wet[cj]
    graph = csr_matrix((np.ones(keep.sum()), (ci[keep], cj[keep])), shape=(mesh.n_global,) * 2)
    return connected_components(graph, directed=False)[1]


def _connectivity_changed(mesh: ocean.OceanMesh, full_wet: np.ndarray) -> bool:
    """Whether a basin split or two joined since the full solve, judged on cells wet both times."""
    common = np.intersect1d(full_wet, mesh.wet_indices)
    before, after = _basins(mesh, full_wet)[common], _basins(mesh, mesh.wet_indices)[common]
    pairs, counts = np.unique(np.stack((before, after), axis=1), axis=0, return_counts=True)
    large = pairs[counts >= MIN_BASIN_CELLS]
    return any(np.unique(large[:, side]).size < large.shape[0] for side in (0, 1))


def refresh_reason(
    mesh: ocean.OceanMesh, reuse: OceanReuse, wind_east: np.ndarray, wind_north: np.ndarray,
    sst_eq_c: np.ndarray, *, omega_rad_s: float, tidal_diffusivity_m2_s: float,
) -> str | None:
    """Why this solve must run full-length, or None when a short correction is enough. "schedule" is
    returned only when nothing else applies, because it alone keeps the previous solution."""
    m = reuse.previous
    if m is None:
        return "no previous solution"
    if (m.nside, m.planet_radius_m, m.omega_rad_s, m.tidal_diffusivity_m2_s) != (
        mesh.nside, mesh.planet_radius_m, omega_rad_s, tidal_diffusivity_m2_s,
    ):
        return "solver setup changed"
    if reuse.elapsed_years < m.full_elapsed_years:
        return "clock went back"
    changed = np.setxor1d(m.full_wet_indices, mesh.wet_indices).size
    if changed > MAX_WET_CHANGE * m.full_wet_indices.size:
        return "coastline changed"
    _, old, new = np.intersect1d(m.full_wet_indices, mesh.wet_indices, return_indices=True)
    if old.size == 0:
        return "coastline changed"
    du = np.hypot(wind_east[new] - m.full_wind_east[old], wind_north[new] - m.full_wind_north[old])
    speed = np.hypot(m.full_wind_east[old], m.full_wind_north[old])
    if np.sqrt(np.mean(du**2)) > MAX_WIND_CHANGE * np.sqrt(np.mean(speed**2)):
        return "wind changed"
    if np.abs(sst_eq_c[new] - m.full_sst_eq_c[old]).max() > MAX_SST_EQ_CHANGE_C:
        return "heating changed"
    if changed and _connectivity_changed(mesh, m.full_wet_indices):
        return "connectivity changed"
    if reuse.elapsed_years - m.full_elapsed_years >= REFRESH_YEARS:
        return "schedule"
    return None


def _fill_new(values: np.ndarray, known: np.ndarray, wet: np.ndarray, ci: np.ndarray, cj: np.ndarray) -> np.ndarray:
    """Give newly wet cells the mean of their known wet neighbours, spreading outwards. A new sea
    with no known neighbour stays at zero."""
    values, known = values.copy(), known.copy()
    a, b = np.concatenate([ci, cj]), np.concatenate([cj, ci])
    while True:
        edge = wet[a] & ~known[a] & known[b]
        if not edge.any():
            return values
        total = np.bincount(a[edge], weights=values[b[edge]], minlength=known.size)
        count = np.bincount(a[edge], minlength=known.size)
        hit = count > 0
        values[hit] = total[hit] / count[hit]
        known |= hit


def carry(memory: OceanMemory, mesh: ocean.OceanMesh, sst_eq_c: np.ndarray) -> dict[str, np.ndarray]:
    """The previous solution on the new mesh, as `solve_ocean_spinup`'s initial state. Faces that
    were already wet keep their velocity; new ones take it from their cells."""
    n = mesh.n_global
    ci, cj = _faces(mesh)
    wet = _wet_mask(n, mesh.wet_indices)
    was_wet = _wet_mask(n, memory.wet_indices)

    def pull(values: np.ndarray) -> np.ndarray:
        full = np.zeros(n)
        full[memory.wet_indices] = values
        return _fill_new(full, wet & was_wet, wet, ci, cj)[mesh.wet_indices]

    u_east, u_north = pull(memory.u_east), pull(memory.u_north)
    velocity = u_east[:, None] * mesh.east_xyz + u_north[:, None] * mesh.north_xyz
    u_n = np.einsum("fk,fk->f", 0.5 * (velocity[mesh.cell_i] + velocity[mesh.cell_j]), mesh.normal_xyz)
    old_faces = was_wet[ci] & was_wet[cj]
    old_keys = ci[old_faces] * n + cj[old_faces]
    order = np.argsort(old_keys)
    keys = mesh.wet_indices[mesh.cell_i] * n + mesh.wet_indices[mesh.cell_j]
    if old_keys.size:
        at = np.minimum(np.searchsorted(old_keys[order], keys), old_keys.size - 1)
        u_n = np.where(old_keys[order][at] == keys, memory.u_n[order][at], u_n)
    return {
        "initial_eta_m": pull(memory.eta_m),
        "initial_u_n": u_n,
        "initial_sst_c": sst_eq_c + pull(memory.sst_c - memory.sst_eq_c),
    }


def solve(
    mesh: ocean.OceanMesh, wind_east: np.ndarray, wind_north: np.ndarray, sst_eq_c: np.ndarray,
    reuse: OceanReuse, *, omega_rad_s: float, params: ocean.OceanParams, deep_temp_c: np.ndarray,
    global_wind_east: np.ndarray | None = None, global_wind_north: np.ndarray | None = None,
) -> ocean.OceanState:
    """Solve the ocean for one climate, carrying the previous solution forward where allowed, and
    leave the new memory on `reuse`."""
    tidal = params.tidal_diffusivity_m2_s
    reason = refresh_reason(
        mesh, reuse, wind_east, wind_north, sst_eq_c, omega_rad_s=omega_rad_s, tidal_diffusivity_m2_s=tidal,
    )
    previous = reuse.previous
    start = carry(previous, mesh, sst_eq_c) if reason in (None, "schedule") else {}
    state = ocean.solve_ocean_spinup(
        mesh, wind_east, wind_north, sst_eq_c,
        days=ocean.CLIMATE_OCEAN_SPINUP_DAYS if reason else CORRECTION_DAYS,
        cfl_safety=ocean.CLIMATE_OCEAN_CFL_SAFETY, params=params, deep_temp_c=deep_temp_c,
        include_surface_velocity=True,
        global_wind_east=global_wind_east, global_wind_north=global_wind_north, omega_rad_s=omega_rad_s,
        **start,
    )
    full = (
        dict(full_elapsed_years=reuse.elapsed_years, full_wet_indices=mesh.wet_indices,
             full_wind_east=wind_east, full_wind_north=wind_north, full_sst_eq_c=sst_eq_c)
        if reason else
        {name: getattr(previous, name) for name in (
            "full_elapsed_years", "full_wet_indices", "full_wind_east", "full_wind_north",
            "full_sst_eq_c",
        )}
    )
    reuse.refresh = reason
    reuse.memory = OceanMemory(
        nside=mesh.nside, planet_radius_m=mesh.planet_radius_m, omega_rad_s=omega_rad_s,
        tidal_diffusivity_m2_s=tidal, wet_indices=mesh.wet_indices, eta_m=state.eta_m, u_n=state.u_n,
        u_east=state.u_east, u_north=state.u_north, sst_c=state.sst_c, sst_eq_c=sst_eq_c, **full,
    )
    return state
