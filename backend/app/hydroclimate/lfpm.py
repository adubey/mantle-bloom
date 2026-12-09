"""Native steady LFPM and its SciPy oracle for RFC 0022 (#1088)."""
from dataclasses import dataclass
import os

import numpy as np

from ..healpix_faces import HealpixFaces
from ..healpix_grid import PLANET_RADIUS_M
from .lfpm_reference import LFPMReferenceResult, solve_lfpm_reference

try:
    if os.environ.get("MANTLE_BLOOM_DISABLE_RUST") == "1":
        raise ImportError
    from mantle_bloom_rust import solve_lfpm_rs
except ImportError:
    solve_lfpm_rs = None


@dataclass(frozen=True)
class LFPMSolution:
    water: LFPMReferenceResult
    solver_tier: str
    krylov_steps: int = 0
    relaxation_sweeps: int = 0
    relative_linear_residual: float | None = None
    layer_states: tuple[tuple[np.ndarray, np.ndarray], tuple[np.ndarray, np.ndarray]] | None = None


def solve_lfpm(
    faces: HealpixFaces,
    normal_wind_m_s,
    diffusivity_m2_s,
    beta,
    tau_c_s: float,
    tau_f_s: float,
    evaporation_kg_m2_s=0.0,
    recycling=0.0,
    evap_rate_s=0.0,
    saturation_kg_m2=0.0,
    *,
    coarse_start: bool = True,
    max_krylov: int = 300,
    max_active: int = 100,
) -> LFPMSolution:
    """Solve one prepared season. Keep SST, beta forcing and reservoir ownership upstream."""
    if solve_lfpm_rs is None:
        water = solve_lfpm_reference(
            faces, normal_wind_m_s, diffusivity_m2_s, beta, tau_c_s, tau_f_s,
            evaporation_kg_m2_s, recycling, evap_rate_s, saturation_kg_m2, max_active,
        )
        return LFPMSolution(water, "scipy")

    n = 12 * faces.nside**2
    area = 4 * np.pi * PLANET_RADIUS_M**2 / n
    wind = np.broadcast_to(normal_wind_m_s, faces.length_m.shape)
    diffusivity = np.broadcast_to(diffusivity_m2_s, faces.length_m.shape)
    if np.any(diffusivity < 0):
        raise ValueError("LFPM face diffusivity must be nonnegative")
    advection = wind * faces.length_m / area
    diffusion = diffusivity * faces.length_m / (faces.distance_m * area)
    rates = np.column_stack((np.maximum(advection, 0) + diffusion, np.maximum(-advection, 0) + diffusion))
    pairs = np.column_stack((faces.cell_i, faces.cell_j)).astype(np.int64, copy=False)
    return solve_lfpm_rates(
        n, pairs, rates, beta, tau_c_s, tau_f_s, evaporation_kg_m2_s,
        recycling, evap_rate_s, saturation_kg_m2, coarse_start, max_krylov, max_active,
    )


def solve_lfpm_rates(n, pairs, rates, beta, tau_c_s, tau_f_s, evaporation_kg_m2_s=0.0,
                     recycling=0.0, evap_rate_s=0.0, saturation_kg_m2=0.0,
                     coarse_start=True, max_krylov=300, max_active=100, initial=None, signed_trial=False):
    """Solve with transfer rates normalized by cell area.

    Explicit signed trials can undershoot and must be checked for positivity
    before the caller uses their fields. They have no S3 convergence guarantee.
    """
    if solve_lfpm_rs is None:
        raise RuntimeError("Native transfer-graph solve requires mantle_bloom_rust")
    fields = np.column_stack(np.broadcast_arrays(
        beta, recycling, evaporation_kg_m2_s, evap_rate_s, saturation_kg_m2, np.zeros(n),
    )[:-1]).astype(float, copy=False)
    columns, krylov, sweeps, active, residual, ledger = solve_lfpm_rs(
        pairs, rates, fields, tau_c_s, tau_f_s,
        coarse_start=coarse_start, max_krylov=max_krylov, max_active=max_active, initial=initial,
        signed_trial=signed_trial,
    )
    vapor, cloud = columns.T
    evaporation = fields[:, 2] + fields[:, 3] * np.maximum(fields[:, 4] - vapor, 0)
    rain = cloud / tau_f_s
    water = LFPMReferenceResult(vapor, cloud, evaporation, rain, (1 - fields[:, 1]) * rain, ledger, active)
    # Label intermediate signed results separately from accepted S1 solutions.
    tier = "signed_trial" if signed_trial else ("S3" if sweeps else "S1")
    return LFPMSolution(water, tier, krylov, sweeps, residual)


def saturation_column(temp_c, mixing_depth_m=2000.0):
    """Return saturated water vapor in kg/m² at the bulk-layer temperature."""
    e_sat = 610.94 * np.exp(17.625 * temp_c / (temp_c + 243.04))
    return (1.2 * mixing_depth_m) * 0.622 * e_sat / (101325 - 0.378 * e_sat)
