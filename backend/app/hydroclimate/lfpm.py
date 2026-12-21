"""Native steady LFPM and its SciPy oracle for RFC 0022 (#1088)."""
from dataclasses import dataclass
import os

import numpy as np

from ..healpix_faces import HealpixFaces
from .lfpm_reference import (
    LFPMReferenceResult, solve_lfpm_humidity_graph_reference, solve_lfpm_reference,
)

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
    closure_iterations: int = 0
    seed_failures: int = 0
    strict_retry: bool = False
    warm_start_accepted: bool = False
    warm_start_rejected: bool = False
    coarse_start_used: bool = False
    preconditioner_seconds: float = 0.0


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
    area = 4 * np.pi * faces.planet_radius_m**2 / n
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
                     coarse_start=True, max_krylov=300, max_active=100, initial=None, signed_trial=False,
                     condensation_rate_s=None, cloud_exchange_rate_s=None):
    """Solve with transfer rates normalized by cell area.

    Explicit signed trials can undershoot and must be checked for positivity
    before the caller uses their fields. They have no S3 convergence guarantee.
    With the native solver, a malformed optional ``initial`` array raises
    ``ValueError("invalid LFPM warm start")``.
    """
    if solve_lfpm_rs is None:
        raise RuntimeError("Native transfer-graph solve requires mantle_bloom_rust")
    fields = np.column_stack(np.broadcast_arrays(
        beta, recycling, evaporation_kg_m2_s, evap_rate_s, saturation_kg_m2, np.zeros(n),
    )[:-1]).astype(float, copy=False)
    if condensation_rate_s is not None or cloud_exchange_rate_s is not None:
        if condensation_rate_s is None or cloud_exchange_rate_s is None:
            raise ValueError("both local condensation and cloud exchange rates are required")
        fields = np.column_stack((
            fields,
            np.broadcast_to(condensation_rate_s, (n,)),
            np.broadcast_to(cloud_exchange_rate_s, (n,)),
        ))
    (columns, krylov, sweeps, active, residual, ledger, seed_failures, strict_retry,
     warm_start_accepted, warm_start_rejected, coarse_start_used, preconditioner_seconds) = solve_lfpm_rs(
        pairs, rates, fields, tau_c_s, tau_f_s,
        coarse_start=coarse_start, max_krylov=max_krylov, max_active=max_active, initial=initial,
        signed_trial=signed_trial, paired_layer_size=None, coarse_layer_size=None,
    )
    vapor, cloud = columns.T
    evaporation = fields[:, 2] + fields[:, 3] * np.maximum(fields[:, 4] - vapor, 0)
    rain = cloud / tau_f_s
    water = LFPMReferenceResult(vapor, cloud, evaporation, rain, (1 - fields[:, 1]) * rain, ledger, active)
    # Label intermediate signed results separately from accepted S1 solutions.
    tier = "signed_trial" if signed_trial else ("S3" if sweeps else "S1")
    return LFPMSolution(
        water, tier, krylov, sweeps, residual,
        seed_failures=seed_failures,
        strict_retry=strict_retry,
        warm_start_accepted=warm_start_accepted,
        warm_start_rejected=warm_start_rejected,
        coarse_start_used=coarse_start_used,
        preconditioner_seconds=preconditioner_seconds,
    )


def solve_lfpm_humidity_rates(n, pairs, rates, beta, tau_c_s, tau_f_s, *,
                              recycling, evap_rate_s, saturation_kg_m2,
                              cloud_saturation_kg_m2, evaporation_kg_m2_s=0.0,
                              humidity_spread_fraction=0.10,
                              background_exchange_fraction=0.01,
                              max_nonlinear=200, humidity_tolerance=1e-8,
                              initial=None, paired_layer_size=None, coarse_layer_size=None,
                              coarse_start=False):
    """Solve the humidity-PDF closure; invalid ndarray warm states are treated as absent."""
    if solve_lfpm_rs is None:
        water = solve_lfpm_humidity_graph_reference(
            n, np.asarray(pairs), np.asarray(rates), beta, tau_c_s, tau_f_s,
            recycling=recycling, evap_rate_s=evap_rate_s, saturation_kg_m2=saturation_kg_m2,
            cloud_saturation_kg_m2=cloud_saturation_kg_m2,
            humidity_spread_fraction=humidity_spread_fraction,
            background_exchange_fraction=background_exchange_fraction,
            evaporation_kg_m2_s=evaporation_kg_m2_s, tolerance=humidity_tolerance,
            max_iterations=max_nonlinear,
        )
        return LFPMSolution(water, "scipy", relative_linear_residual=None,
                            closure_iterations=water.iterations)
    fields = np.column_stack(np.broadcast_arrays(
        beta, recycling, evaporation_kg_m2_s, evap_rate_s, saturation_kg_m2,
        cloud_saturation_kg_m2, humidity_spread_fraction, background_exchange_fraction, np.zeros(n),
    )[:-1]).astype(float, copy=False)
    if (fields.shape != (n, 8) or fields[:, 0].min() <= 0.0 or fields[:, 1].min() < 0.0
            or fields[:, 1].max() > 0.35 or fields[:, 2:5].min() < 0.0
            or fields[:, 5].min() <= 0.0 or fields[:, 6].min() < 0.0
            or fields[:, 6].max() >= 0.5 or fields[:, 7].min() <= 0.0
            or fields[:, 7].max() > 1.0):
        raise ValueError("invalid humidity LFPM forcing")
    if initial is not None:
        initial = np.asarray(initial, dtype=float)
        if initial.shape != (n, 2) or not np.isfinite(initial).all() or np.any(initial < 0.0):
            initial = None
    pairs = np.asarray(pairs, dtype=np.int64)
    rates = np.asarray(rates, dtype=float)
    (columns, krylov, sweeps, iterations, residual, ledger, seed_failures, strict_retry,
     warm_start_accepted, warm_start_rejected, coarse_start_used, preconditioner_seconds) = solve_lfpm_rs(
        pairs, rates, fields, tau_c_s, tau_f_s, coarse_start=coarse_start, initial=initial,
        max_krylov=1200,
        max_nonlinear=max_nonlinear, humidity_tolerance=humidity_tolerance,
        paired_layer_size=paired_layer_size, coarse_layer_size=coarse_layer_size,
    )
    vapor, cloud = columns.T
    evaporation = fields[:, 2] + fields[:, 3] * np.maximum(fields[:, 4] - vapor, 0.0)
    rain = cloud / tau_f_s
    water = LFPMReferenceResult(vapor, cloud, evaporation, rain,
                               (1.0 - fields[:, 1]) * rain, ledger, iterations)
    tier = "S3" if sweeps else "S1"
    return LFPMSolution(water, tier, krylov, sweeps, residual,
                        closure_iterations=iterations, seed_failures=seed_failures,
                        strict_retry=strict_retry,
                        warm_start_accepted=warm_start_accepted,
                        warm_start_rejected=warm_start_rejected,
                        coarse_start_used=coarse_start_used,
                        preconditioner_seconds=preconditioner_seconds)


def saturation_column(temp_c, mixing_depth_m=2000.0, surface_pressure_pa=None):
    """Return saturated water vapor in kg/m² at the bulk-layer temperature.

    The Earth-calibrated column is capped at `0.9 × min(surface pressure, 1 atm)`, which
    removes the dry-air-pressure pole near 128 °C without changing Earth-default arithmetic
    or making the column jump at the default pressure or at ~97 °C where the cap first binds
    (RFC 0025 §2's "documented ceiling" guard; PR #1284 review). The Magnus fit is masked below -200 °C,
    where its denominator crosses zero; that region is far below any supported climate. The
    `101325.0` dry-air denominator is the Earth-1-atm reference rather than the live surface
    pressure: MVS-1 does not rescale the vapour column with pressure, so the cap is what limits
    high-pressure worlds (PR #1284 review).
    """
    temp_c = np.asarray(temp_c, dtype=float)
    pressure = 101325.0 if surface_pressure_pa is None else max(float(surface_pressure_pa), 1e-6)
    safe_temp = np.maximum(temp_c, -200.0)
    e_sat = np.where(
        temp_c < -200.0,
        0.0,
        610.94 * np.exp(17.625 * safe_temp / (safe_temp + 243.04)),
    )
    capped = np.minimum(e_sat, 0.9 * min(pressure, 101325.0))
    column = (1.2 * mixing_depth_m) * 0.622 * capped / (101325.0 - 0.378 * capped)
    return float(column) if column.ndim == 0 else column
