"""Small-grid steady HEALPix LFPM oracle for RFC 0022 G2 (#1088).

Inputs and outputs use kg, m, s. This direct sparse solve is a diagnostic,
not a production implementation. Diffusion uses the provisional two-point face
approximation, whose spherical consistency must be evaluated separately.
"""
from dataclasses import dataclass

import numpy as np
from scipy.sparse import bmat, coo_matrix, diags
from scipy.sparse.linalg import spsolve

from ..healpix_faces import HealpixFaces
from ..healpix_grid import PLANET_RADIUS_M


@dataclass(frozen=True)
class LFPMReferenceResult:
    vapor_kg_m2: np.ndarray
    cloud_kg_m2: np.ndarray
    evaporation_kg_m2_s: np.ndarray
    precipitation_kg_m2_s: np.ndarray
    effective_precipitation_kg_m2_s: np.ndarray
    relative_ledger_residual: float
    iterations: int


def _field(value, size, name, lower=None, upper=None):
    value = np.broadcast_to(np.asarray(value, dtype=float), (size,))
    if not np.isfinite(value).all() or (lower is not None and np.any(value < lower)) or (upper is not None and np.any(value > upper)):
        raise ValueError(f'invalid {name}')
    return value


def transport_matrix(faces: HealpixFaces, normal_wind_m_s, diffusivity_m2_s):
    """Area-integrated upwind advection and symmetric two-point diffusion operator."""
    n = 12 * faces.nside**2
    m = len(faces.cell_i)
    wind = _field(normal_wind_m_s, m, 'face wind')
    diff = _field(diffusivity_m2_s, m, 'face diffusivity', 0)
    i, j = faces.cell_i, faces.cell_j
    adv = faces.length_m * wind
    conductance = faces.length_m * diff / faces.distance_m
    outgoing_i = np.maximum(adv, 0) + conductance
    outgoing_j = np.maximum(-adv, 0) + conductance
    return _link_matrix(n, i, j, outgoing_i, outgoing_j)


def _link_matrix(n, i, j, outgoing_i, outgoing_j):
    return coo_matrix((np.concatenate((outgoing_i, -outgoing_j, -outgoing_i, outgoing_j)),
                       (np.concatenate((i, i, j, j)), np.concatenate((i, j, i, j)))), shape=(n, n)).tocsr()


def solve_lfpm_graph_reference(n, pairs, rates, beta, tau_c_s, tau_f_s, *,
                               recycling, evap_rate_s, saturation_kg_m2, max_iterations=100):
    """Apply the SciPy oracle to the same positive dual graph as the seasonal solve."""
    i, j = pairs.T
    if rates.shape[1] == 2:
        transport = _link_matrix(n, i, j, rates[:, 0], rates[:, 1])
        cloud_transport = None
    elif rates.shape[1] == 4:
        transport = _link_matrix(n, i, j, rates[:, 0], rates[:, 1])
        cloud_transport = _link_matrix(n, i, j, rates[:, 2], rates[:, 3])
    else:
        raise ValueError("graph rates must have two or four directed components")
    return solve_lfpm_matrix(
        transport, beta, tau_c_s, tau_f_s,
        recycling=recycling, evap_rate_s=evap_rate_s, saturation_kg_m2=saturation_kg_m2,
        max_iterations=max_iterations, cloud_transport=cloud_transport,
    )


def solve_lfpm_reference(faces: HealpixFaces, normal_wind_m_s, diffusivity_m2_s,
                         beta, tau_c_s, tau_f_s, evaporation_kg_m2_s=0.0,
                         recycling=0.0, evap_rate_s=0.0, saturation_kg_m2=0.0,
                         max_iterations=100):
    """Solve steady budgets with prescribed plus saturation-limited bulk evaporation.

    Bulk evaporation is k * max(W_sat - W_v, 0); the active set is iterated to
    stability. Failure to stabilize is an error rather than a silently accepted result.
    """
    n = 12 * faces.nside**2
    area = 4 * np.pi * PLANET_RADIUS_M**2 / n
    transport = transport_matrix(faces, normal_wind_m_s, diffusivity_m2_s) / area
    return solve_lfpm_matrix(transport, beta, tau_c_s, tau_f_s, evaporation_kg_m2_s,
                             recycling, evap_rate_s, saturation_kg_m2, max_iterations)


def solve_lfpm_matrix(transport, beta, tau_c_s, tau_f_s, evaporation_kg_m2_s=0.0,
                      recycling=0.0, evap_rate_s=0.0, saturation_kg_m2=0.0,
                      max_iterations=100, *, cloud_transport=None):
    """Solve the reference reactions with transport matrices in inverse seconds."""
    n = transport.shape[0]
    beta = _field(beta, n, 'beta', 0)
    if np.any(beta == 0) or not np.isfinite([tau_c_s, tau_f_s]).all() or min(tau_c_s, tau_f_s) <= 0:
        raise ValueError('beta and timescales must be positive')
    source = _field(evaporation_kg_m2_s, n, 'evaporation', 0)
    eps = _field(recycling, n, 'recycling', 0, 0.35)
    rate = _field(evap_rate_s, n, 'evaporation rate', 0)
    saturation = _field(saturation_kg_m2, n, 'saturation', 0)
    if max_iterations < 1:
        raise ValueError('max_iterations must be positive')
    cloud_vapor = diags(-np.full(n, 1 / tau_c_s))
    if cloud_transport is None:
        cloud_transport = transport
    cloud_cloud = cloud_transport + diags(beta / tau_c_s + 1 / tau_f_s)
    vapor_cloud = diags(-(beta / tau_c_s + eps / tau_f_s))
    active = rate > 0
    for iteration in range(1, max_iterations + 1):
        k = rate * active
        matrix = bmat([[transport + diags(1 / tau_c_s + k), vapor_cloud],
                       [cloud_vapor, cloud_cloud]], format='csr')
        rhs = np.concatenate((source + k * saturation, np.zeros(n)))
        water = spsolve(matrix, rhs)
        if not np.isfinite(water).all():
            raise ValueError('nonfinite LFPM solution')
        vapor, cloud = water[:n], water[n:]
        next_active = (rate > 0) & (vapor < saturation)
        if np.array_equal(active, next_active):
            evap = source + rate * np.maximum(saturation - vapor, 0)
            rain = cloud / tau_f_s
            effective = (1 - eps) * rain
            total_in, total_out = np.sum(evap), np.sum(effective)
            residual = abs(total_in - total_out) / max(total_in, total_out, np.finfo(float).tiny)
            return LFPMReferenceResult(vapor, cloud, evap, rain, effective, residual, iteration)
        active = next_active
    raise RuntimeError('LFPM evaporation active set did not stabilize')
