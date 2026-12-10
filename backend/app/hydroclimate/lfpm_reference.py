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
                               recycling, evap_rate_s, saturation_kg_m2, max_iterations=100,
                               evaporation_kg_m2_s=0.0, condensation_rate_s=None,
                               cloud_exchange_rate_s=None):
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
        transport, beta, tau_c_s, tau_f_s, evaporation_kg_m2_s,
        recycling=recycling, evap_rate_s=evap_rate_s, saturation_kg_m2=saturation_kg_m2,
        max_iterations=max_iterations, cloud_transport=cloud_transport,
        condensation_rate_s=condensation_rate_s, cloud_exchange_rate_s=cloud_exchange_rate_s,
    )


def _humidity_pdf_moments(vapor, saturation, width, background):
    """Expected excess, deficit and their vapor derivatives for the uniform humidity PDF."""
    spread = np.minimum(width * saturation, vapor)
    capped = vapor < width * saturation
    lower, upper = vapor - spread, vapor + spread
    excess = np.zeros_like(vapor)
    deficit = np.zeros_like(vapor)
    d_excess = np.zeros_like(vapor)
    d_deficit = np.zeros_like(vapor)
    wet = lower >= saturation
    dry = upper <= saturation
    mixed = ~(wet | dry)
    excess[wet], d_excess[wet] = vapor[wet] - saturation[wet], 1.0
    deficit[dry], d_deficit[dry] = saturation[dry] - vapor[dry], -1.0
    fixed_mixed = mixed & ~capped
    excess[fixed_mixed] = (upper[fixed_mixed] - saturation[fixed_mixed]) ** 2 / (4 * spread[fixed_mixed])
    deficit[fixed_mixed] = (saturation[fixed_mixed] - lower[fixed_mixed]) ** 2 / (4 * spread[fixed_mixed])
    d_excess[fixed_mixed] = (upper[fixed_mixed] - saturation[fixed_mixed]) / (2 * spread[fixed_mixed])
    d_deficit[fixed_mixed] = -(saturation[fixed_mixed] - lower[fixed_mixed]) / (2 * spread[fixed_mixed])
    capped_mixed = mixed & capped
    ratio = saturation[capped_mixed] ** 2 / (4 * vapor[capped_mixed] ** 2)
    excess[capped_mixed] = (2 * vapor[capped_mixed] - saturation[capped_mixed]) ** 2 / (4 * vapor[capped_mixed])
    deficit[capped_mixed] = saturation[capped_mixed] ** 2 / (4 * vapor[capped_mixed])
    d_excess[capped_mixed] = 1.0 - ratio
    d_deficit[capped_mixed] = -ratio
    primary = 1.0 - background
    return (primary * excess + background * vapor,
            primary * deficit + background * saturation,
            primary * d_excess + background, primary * d_deficit)


def solve_lfpm_humidity_graph_reference(n, pairs, rates, beta, tau_c_s, tau_f_s, *,
                                        recycling, evap_rate_s, saturation_kg_m2,
                                        cloud_saturation_kg_m2, humidity_spread_fraction=0.10,
                                        background_exchange_fraction=0.01,
                                        evaporation_kg_m2_s=0.0, tolerance=1e-8,
                                        max_iterations=200):
    """Newton solve of the humidity-PDF closure for the small-grid SciPy oracle."""
    i, j = pairs.T
    vapor_transport = _link_matrix(n, i, j, rates[:, 0], rates[:, 1])
    cloud_transport = _link_matrix(n, i, j, rates[:, 2], rates[:, 3]) if rates.shape[1] == 4 else vapor_transport
    beta = _field(beta, n, 'beta', 0)
    recycling = _field(recycling, n, 'recycling', 0, 0.35)
    evaporation_rate = _field(evap_rate_s, n, 'evaporation rate', 0)
    saturation = _field(saturation_kg_m2, n, 'surface saturation', 0)
    cloud_saturation = _field(cloud_saturation_kg_m2, n, 'cloud saturation', np.finfo(float).tiny)
    source = _field(evaporation_kg_m2_s, n, 'evaporation', 0)
    width = _field(humidity_spread_fraction, n, 'humidity spread', 0, 0.499999999)
    background = _field(background_exchange_fraction, n, 'background exchange', np.finfo(float).tiny, 1)
    fallout = 1 / tau_f_s
    water = np.zeros(2 * n)

    def residual_and_scale(state):
        vapor, cloud = state[:n], state[n:]
        excess, deficit, _, _ = _humidity_pdf_moments(vapor, cloud_saturation, width, background)
        reaction = (excess - beta * cloud * deficit / cloud_saturation) / tau_c_s
        evaporation = source + evaporation_rate * np.maximum(saturation - vapor, 0)
        rain = fallout * cloud
        rv = vapor_transport @ vapor + reaction - evaporation - recycling * rain
        rc = cloud_transport @ cloud - reaction + rain
        scale = max(float(evaporation.mean()), float(((1 - recycling) * rain).mean()), 1e-30)
        return np.concatenate((rv, rc)), max(float(np.abs(rv).max()), float(np.abs(rc).max())) / scale

    for iteration in range(1, max_iterations + 1):
        residual, norm = residual_and_scale(water)
        if norm <= tolerance:
            vapor, cloud = water[:n], water[n:]
            evaporation = source + evaporation_rate * np.maximum(saturation - vapor, 0)
            rain = fallout * cloud
            effective = (1 - recycling) * rain
            total_in, total_out = float(evaporation.sum()), float(effective.sum())
            ledger = abs(total_in - total_out) / max(total_in, total_out, np.finfo(float).tiny)
            return LFPMReferenceResult(vapor, cloud, evaporation, rain, effective, ledger, iteration)
        vapor, cloud = water[:n], water[n:]
        excess, deficit, d_excess, d_deficit = _humidity_pdf_moments(vapor, cloud_saturation, width, background)
        derivative_v = (d_excess - beta * cloud / cloud_saturation * d_deficit) / tau_c_s
        exchange = beta * deficit / cloud_saturation / tau_c_s
        active_evap = evaporation_rate * (vapor < saturation)
        jacobian = bmat([
            [vapor_transport + diags(derivative_v + active_evap), diags(-exchange - recycling * fallout)],
            [diags(-derivative_v), cloud_transport + diags(exchange + fallout)],
        ], format='csr')
        delta = spsolve(jacobian, -residual)
        step = 1.0
        for _ in range(40):
            candidate = water + step * delta
            if np.all(candidate >= 0) and np.isfinite(candidate).all() and residual_and_scale(candidate)[1] < norm:
                water = candidate
                break
            step *= 0.5
        else:
            raise RuntimeError('LFPM humidity closure Newton line search failed')
    raise RuntimeError('LFPM humidity closure Newton solve did not converge')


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
                      max_iterations=100, *, cloud_transport=None,
                      condensation_rate_s=None, cloud_exchange_rate_s=None):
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
    condensation = _field(
        1 / tau_c_s if condensation_rate_s is None else condensation_rate_s,
        n, 'condensation rate', 0,
    )
    cloud_exchange = _field(
        beta / tau_c_s if cloud_exchange_rate_s is None else cloud_exchange_rate_s,
        n, 'cloud exchange rate', 0,
    )
    if cloud_transport is None:
        cloud_transport = transport
    cloud_cloud = cloud_transport + diags(cloud_exchange + 1 / tau_f_s)
    vapor_cloud = diags(-(cloud_exchange + eps / tau_f_s))
    active = rate > 0
    for iteration in range(1, max_iterations + 1):
        k = rate * active
        matrix = bmat([[transport + diags(condensation + k), vapor_cloud],
                       [diags(-condensation), cloud_cloud]], format='csr')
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
