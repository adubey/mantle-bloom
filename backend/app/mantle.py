"""A simple mantle-convection flow model, plus fitting each plate's rigid rotation (Euler
pole + rate) to that flow field.

Convection cell centers are placed via a cubed-sphere mapping (gnomonic projection of a
cube face, normalized to the unit sphere) purely for even coverage with no pole clustering
-- "flow in a cube, projected to the sphere". Each center pushes (upwelling) or pulls
(downwelling) points near it tangentially, with distance falloff; plate velocity is never
set directly, only ever fit to this field.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from . import geometry, healpix_grid

PLANET_RADIUS_KM = 6371.0
PLANET_RADIUS_M = PLANET_RADIUS_KM * 1000.0
KM_PER_CM = 1e-5


def cm_per_yr_to_rad_per_yr(cm_per_yr: float, planet_radius_km: float = PLANET_RADIUS_KM) -> float:
    return (cm_per_yr * KM_PER_CM) / planet_radius_km


def rad_per_yr_to_cm_per_yr(rad_per_yr: float, planet_radius_km: float = PLANET_RADIUS_KM) -> float:
    """Inverse of `cm_per_yr_to_rad_per_yr` -- a plate's `|omega|` as a surface speed at the
    planet's radius, for human-readable diagnostics (the Plate Inspector, /world/plates)."""
    return (rad_per_yr * planet_radius_km) / KM_PER_CM


def rate_for_radius(rate_rad_per_yr: float, planet_radius_km: float = PLANET_RADIUS_KM) -> float:
    """The angular rate for the same physical surface speed (cm/yr) at `planet_radius_km`.

    Module rate constants are kept at Earth's radius for old callers and diagnostics; a
    world/plate converts them through this helper so a 2R world's 15 cm/yr rail stays
    15 cm/yr rather than becoming 30 cm/yr (RFC 0025 §1).
    """
    if planet_radius_km == PLANET_RADIUS_KM:
        return rate_rad_per_yr
    return rate_rad_per_yr * (PLANET_RADIUS_KM / float(planet_radius_km))


MANTLE_FLOW_REFERENCE_RATE = cm_per_yr_to_rad_per_yr(4.0)
MIN_PLATE_RATE = cm_per_yr_to_rad_per_yr(0.5)
MAX_PLATE_RATE = cm_per_yr_to_rad_per_yr(15.0)
VELOCITY_DAMPING = 0.3  # fraction of the way from current omega toward the freshly-fit target

# Phase 1d exogenous warm-up pressure at seeded initial-slab fronts (RFC 0023, #1175): fixed
# mantle-frame downwelling centres offset into the overriding plate, evaluated at unit weight,
# speed-clipped per node, and faded exponentially over `WARMUP_TAU_YEARS`.
WARMUP_TAU_YEARS = 50e6
WARMUP_K_DEFAULT = 1.0
WARMUP_FALLOFF_RAD = 0.25
WARMUP_OFFSET_M = 300_000.0
WARMUP_REF_LENGTH_M = 1_250_000.0
WARMUP_CLIP_SPEED = cm_per_yr_to_rad_per_yr(5.0)

# Stage 2b slab-driven mantle flow constants (RFC 0023, #1277).
# `K_SUCTION_REF` is calibrated once on the 20 development seeds at t=0 (f_seed=0.20, split)
# to match the x1 random flow pooled RMS (3.8736 cm/yr), and frozen in `analysis/rfc0023/k-suction-ref.json`.
K_SUCTION_REF = 1.2847832592769849e-28
SLAB_FLOW_RMS_CAP_RAD_YR = cm_per_yr_to_rad_per_yr(15.4946)
SLAB_FLOW_Z_ATT_DEFAULT_M = 1_000_000.0
SLAB_FLOW_F0_DEFAULT_RAD = 0.4
SLAB_FLOW_Z_CMB_M = 2_890_000.0
SLAB_FLOW_INTERP_SIGMA = 0.055

_SLAB_FLOW_GRID_CACHE: tuple | None = None

_CUBE_FACES = ["+x", "-x", "+y", "-y", "+z", "-z"]


def cube_to_sphere(face: str, u: float, v: float) -> np.ndarray:
    """Gnomonic cubed-sphere mapping: a point on a cube face (u, v in [-1, 1]) -> a unit
    vector on the sphere."""
    if face == "+x":
        p = np.array([1.0, u, v])
    elif face == "-x":
        p = np.array([-1.0, u, v])
    elif face == "+y":
        p = np.array([u, 1.0, v])
    elif face == "-y":
        p = np.array([u, -1.0, v])
    elif face == "+z":
        p = np.array([u, v, 1.0])
    elif face == "-z":
        p = np.array([u, v, -1.0])
    else:
        raise ValueError(f"unknown cube face {face!r}")
    return p / np.linalg.norm(p)


@dataclass
class ConvectionCenter:
    position: np.ndarray  # unit vector, world frame
    strength: float  # signed; positive = upwelling (pushes away), negative = downwelling (pulls in)
    falloff: float  # radians; controls how quickly influence decays with angular distance


def generate_convection_centers(
    rng: np.random.Generator,
    n_centers: int = 8,
    reference_rate: float = MANTLE_FLOW_REFERENCE_RATE,
    planet_radius_km: float = PLANET_RADIUS_KM,
) -> list[ConvectionCenter]:
    reference_rate = rate_for_radius(reference_rate, planet_radius_km)
    centers = []
    for _ in range(n_centers):
        face = _CUBE_FACES[rng.integers(0, len(_CUBE_FACES))]
        u, v = rng.uniform(-1.0, 1.0, size=2)
        position = cube_to_sphere(face, u, v)
        sign = 1.0 if rng.random() < 0.5 else -1.0
        strength = sign * reference_rate * rng.uniform(0.5, 1.5)
        falloff = rng.uniform(0.6, 1.4)  # radians
        centers.append(ConvectionCenter(position=position, strength=strength, falloff=falloff))
    return centers


def flow_at(xyz: np.ndarray, centers: list[ConvectionCenter]) -> np.ndarray:
    """Tangential mantle-flow velocity at each point in `xyz` (..., 3), summed over all
    convection centers. Units are radians/year-equivalent (an angular rate, since these
    points are unit vectors) so they can be fit directly to an Euler pole/rate."""
    xyz = np.asarray(xyz, dtype=float)
    total = np.zeros_like(xyz)
    for c in centers:
        dot = np.clip(np.sum(xyz * c.position, axis=-1, keepdims=True), -1.0, 1.0)
        angular_dist = np.arccos(dot)

        # Tangential direction at each point, pointing away from the center.
        away = dot * xyz - c.position
        away_norm = np.linalg.norm(away, axis=-1, keepdims=True)
        safe_norm = np.where(away_norm < 1e-9, 1.0, away_norm)
        direction = away / safe_norm

        falloff = np.exp(-((angular_dist / c.falloff) ** 2))
        magnitude = c.strength * falloff
        contribution = direction * magnitude
        contribution = np.where(away_norm < 1e-9, 0.0, contribution)
        total = total + contribution
    return total


# Falloff (radians) of every center `fit_center_strengths` places -- picked to comfortably
# span the ~22 degree cluster cell each real ridge/trench candidate represents (see
# real_plates.py), in the same spirit as `generate_convection_centers`' own 0.6-1.4 rad
# random range -- and the cap on a fitted
# strength (a multiple of the reference rate, the spread `generate_convection_centers`' own
# random draw allows): a center with almost no leverage on the sample points can otherwise
# fit to an implausibly large strength, competing with another to cancel at the few points
# that see both.
FIT_CENTER_FALLOFF_RAD = 0.55


def fit_center_strengths(
    points: np.ndarray, targets: np.ndarray, positions: np.ndarray,
    *, planet_radius_km: float = PLANET_RADIUS_KM,
) -> list[ConvectionCenter]:
    """Convection centers at fixed `positions` (k, 3) whose summed `flow_at` best matches
    `targets` (n, 3) at `points` (n, 3). `flow_at` is linear in each center's strength for a
    fixed position and falloff, so this is an ordinary linear least-squares solve;
    `np.linalg.lstsq`'s minimum-norm solution keeps centers too far from every sample point to
    matter near zero. Strengths are clipped to four times the reference rate scaled to
    `planet_radius_km`."""
    a = np.zeros((len(points) * 3, len(positions)))
    for j, position in enumerate(positions):
        a[:, j] = flow_at(points, [ConvectionCenter(position=position, strength=1.0, falloff=FIT_CENTER_FALLOFF_RAD)]).reshape(-1)
    strengths, *_ = np.linalg.lstsq(a, np.asarray(targets, dtype=float).reshape(-1), rcond=None)
    cap = 4.0 * rate_for_radius(MANTLE_FLOW_REFERENCE_RATE, planet_radius_km)
    strengths = np.clip(strengths, -cap, cap)
    return [ConvectionCenter(position=np.asarray(p, dtype=float), strength=float(s), falloff=FIT_CENTER_FALLOFF_RAD) for p, s in zip(positions, strengths)]


def build_warmup_centres(
    midpoints: np.ndarray,
    upper_normals: np.ndarray,
    lengths_m: np.ndarray,
    *,
    k_warm: float = WARMUP_K_DEFAULT,
    falloff_rad: float = WARMUP_FALLOFF_RAD,
    offset_m: float = WARMUP_OFFSET_M,
    ref_length_m: float = WARMUP_REF_LENGTH_M,
    planet_radius_m: float = PLANET_RADIUS_M,
) -> list[ConvectionCenter]:
    """Build Phase 1d's fixed mantle-frame downwelling `ConvectionCenter`s from initial-slab
    front midpoints, unit normals pointing toward the overriding (upper) plate, and front
    lengths in metres (RFC 0023, #1175). Each centre sits `offset_m` along the great circle
    into the upper plate with strength `-k_warm * MANTLE_FLOW_REFERENCE_RATE * (L / ref_length_m)`."""
    if k_warm < 0.0:
        raise ValueError(f"k_warm must be non-negative, got {k_warm!r}")
    if falloff_rad <= 0.0:
        raise ValueError(f"falloff_rad must be positive, got {falloff_rad!r}")
    if ref_length_m <= 0.0:
        raise ValueError(f"ref_length_m must be positive, got {ref_length_m!r}")

    lengths_arr = np.asarray(lengths_m, dtype=float).reshape(-1)
    midpoints_arr = np.asarray(midpoints, dtype=float)
    normals_arr = np.asarray(upper_normals, dtype=float)
    if lengths_arr.size == 0 and midpoints_arr.size == 0 and normals_arr.size == 0:
        return []
    if midpoints_arr.ndim == 1 and midpoints_arr.size == 3:
        midpoints_arr = midpoints_arr.reshape(1, 3)
    if normals_arr.ndim == 1 and normals_arr.size == 3:
        normals_arr = normals_arr.reshape(1, 3)

    n = lengths_arr.shape[0]
    if midpoints_arr.shape != (n, 3) or normals_arr.shape != (n, 3):
        raise ValueError(
            f"midpoints {midpoints_arr.shape}, upper_normals {normals_arr.shape}, and lengths_m {lengths_arr.shape} must align as (n, 3), (n, 3), (n,)"
        )
    if np.any(lengths_arr < 0.0):
        raise ValueError("lengths_m must be non-negative")

    offset_rad = float(offset_m) / float(planet_radius_m)
    centres: list[ConvectionCenter] = []
    for midpoint, upper_normal, length_m in zip(midpoints_arr, normals_arr, lengths_arr):
        mid_norm = float(np.linalg.norm(midpoint))
        if mid_norm < 1e-12:
            raise ValueError("midpoint must be non-zero")
        m_unit = midpoint / mid_norm
        if abs(offset_rad) < 1e-15:
            position = m_unit
        else:
            tangent = upper_normal - float(np.dot(upper_normal, m_unit)) * m_unit
            tangent_norm = float(np.linalg.norm(tangent))
            if tangent_norm < 1e-12:
                raise ValueError("upper_normal must have a non-zero tangential component at midpoint")
            direction = tangent / tangent_norm
            position = np.cos(offset_rad) * m_unit + np.sin(offset_rad) * direction
            position = position / np.linalg.norm(position)
        reference_rate = rate_for_radius(MANTLE_FLOW_REFERENCE_RATE, float(planet_radius_m) / 1000.0)
        raw_strength = -float(k_warm) * reference_rate * (float(length_m) / float(ref_length_m))
        strength = 0.0 if raw_strength == 0.0 else raw_strength
        centres.append(ConvectionCenter(position=position, strength=strength, falloff=float(falloff_rad)))
    return centres


def warmup_weight(
    t0_yr: float,
    dt_yr: float | None = 0.0,
    tau_yr: float = WARMUP_TAU_YEARS,
) -> float:
    """Step-mean decay weight `(tau / dt) * (exp(-t0 / tau) - exp(-(t0 + dt) / tau))` for
    `dt_yr > 0`, or the instantaneous weight `exp(-t0 / tau)` when `dt_yr <= 0` or `None`
    (callers outside a step: renders, cross-sections, generation read-only solves; RFC 0023, #1175)."""
    tau = float(tau_yr)
    if tau <= 0.0:
        raise ValueError(f"tau_yr must be positive, got {tau_yr!r}")
    t0 = float(t0_yr)
    if dt_yr is None or dt_yr <= 0.0:
        return float(np.exp(-t0 / tau))
    x = float(dt_yr) / tau
    # `-expm1(-x) / x` is algebraically identical to `(1 - exp(-x)) / x`, avoiding cancellation
    # when `dt_yr << tau_yr` while matching `(tau / dt) * (exp(-t0/tau) - exp(-(t0+dt)/tau))`.
    return float(np.exp(-t0 / tau) * (-np.expm1(-x) / x))


def warmup_flow_at(
    xyz: np.ndarray,
    warmup_centres: list[ConvectionCenter] | tuple[ConvectionCenter, ...],
    *,
    weight: float = 1.0,
    k_warm: float = WARMUP_K_DEFAULT,
    clip_speed: float = WARMUP_CLIP_SPEED,
) -> np.ndarray:
    """Evaluate `warmup_centres` at unit weight, clip each point's speed magnitude to
    `k_warm * clip_speed` (keeping direction), and multiply by `weight` (RFC 0023, #1175).
    Clipping before the linear decay weight keeps the accumulated impulse independent of step
    length even where overlapping centres bind against the cap."""
    if k_warm < 0.0:
        raise ValueError(f"k_warm must be non-negative, got {k_warm!r}")
    if clip_speed < 0.0:
        raise ValueError(f"clip_speed must be non-negative, got {clip_speed!r}")
    xyz_arr = np.asarray(xyz, dtype=float)
    if not warmup_centres or weight == 0.0 or k_warm == 0.0 or clip_speed == 0.0:
        return np.zeros_like(xyz_arr)
    unit_flow = flow_at(xyz_arr, list(warmup_centres))
    cap = float(k_warm) * float(clip_speed)
    speed = np.linalg.norm(unit_flow, axis=-1, keepdims=True)
    over_cap = speed > cap
    safe_speed = np.where(over_cap, speed, 1.0)
    clipped = np.where(over_cap, unit_flow * (cap / safe_speed), unit_flow)
    return clipped * float(weight)


def _resolve_world_warmup_weight(
    world,
    warmup_step_weight: float | None,
    dt_yr: float | None,
) -> float:
    """Read an explicit or step-stored warm-up mean weight on `world`, falling back outside a
    step to the instantaneous weight at `world.elapsed_years` (or `age_years` on test stubs)."""
    if warmup_step_weight is not None:
        return float(warmup_step_weight)
    stored_weight = getattr(world, "warmup_step_weight", None)
    if stored_weight is not None:
        return float(stored_weight)
    slab_step = getattr(world, "slab_step", None)
    if slab_step is not None:
        step_weight = getattr(slab_step, "warmup_step_weight", None)
        if step_weight is None:
            step_weight = getattr(slab_step, "warmup_weight", None)
        if step_weight is not None:
            return float(step_weight)
    elapsed = getattr(world, "elapsed_years", None)
    t0_yr = float(elapsed) if elapsed is not None else float(getattr(world, "age_years", 0.0))
    tau_yr = float(getattr(world, "warmup_tau_years", WARMUP_TAU_YEARS))
    step_dt = dt_yr if dt_yr is not None else getattr(world, "warmup_step_dt_yr", None)
    return warmup_weight(t0_yr, step_dt, tau_yr)


def effective_warmup_k(world) -> float:
    """Effective Phase 1d warm-up gain: explicit `world.warmup_k`, else `WARMUP_K_DEFAULT` when
    `slab_memory` is on without `slab_flow_enabled` (and `warmup_centres` exist), else 0.0."""
    if not getattr(world, "warmup_centres", ()):
        return 0.0
    explicit = getattr(world, "warmup_k", None)
    if explicit is not None:
        return float(explicit)
    if getattr(world, "slab_memory", False) and not getattr(world, "slab_flow_enabled", False):
        return WARMUP_K_DEFAULT
    return 0.0


def _slab_flow_grid():
    global _SLAB_FLOW_GRID_CACHE
    if _SLAB_FLOW_GRID_CACHE is None:
        grid = healpix_grid.build(16)
        nb_idx = np.column_stack([np.arange(grid.npix, dtype=np.int64), np.maximum(grid.neighbours, 0)])
        nb_valid = np.column_stack([np.ones(grid.npix, dtype=bool), grid.neighbour_valid])
        _SLAB_FLOW_GRID_CACHE = (grid, nb_idx, nb_valid)
    return _SLAB_FLOW_GRID_CACHE


def evaluate_slab_sources_at(
    pts_xyz: np.ndarray,
    src_pos: np.ndarray,
    src_depth_m: np.ndarray,
    src_load_n: np.ndarray,
    *,
    k_suction: float,
    z_att_m: float = SLAB_FLOW_Z_ATT_DEFAULT_M,
    f0_rad: float = SLAB_FLOW_F0_DEFAULT_RAD,
    chunk_size: int = 512,
) -> np.ndarray:
    """Evaluate Stage 2b slab-suction velocity at `pts_xyz` (..., 3) via chunked 2-D GEMM."""
    pts = np.asarray(pts_xyz, dtype=np.float64)
    orig_shape = pts.shape
    pts_2d = pts.reshape(-1, 3)
    n_pts, m_src = len(pts_2d), len(src_load_n)
    if n_pts == 0 or m_src == 0 or k_suction == 0.0:
        return np.zeros(orig_shape, dtype=np.float64)

    f_z = f0_rad + 0.8 * (src_depth_m / SLAB_FLOW_Z_CMB_M)
    inv_f2 = 1.0 / (f_z * f_z)
    strength = -float(k_suction) * src_load_n * np.exp(-src_depth_m / z_att_m) * ((f0_rad / f_z) ** 2)

    total = np.zeros((n_pts, 3), dtype=np.float64)
    for s0 in range(0, m_src, chunk_size):
        s1 = min(s0 + chunk_size, m_src)
        pos_c = src_pos[s0:s1]
        dot = np.clip(pts_2d @ pos_c.T, -1.0, 1.0)
        theta = np.arccos(dot)
        sin_t = np.sqrt(np.maximum(1.0 - dot * dot, 0.0))
        valid = sin_t >= 1e-9
        safe_sin = np.where(valid, sin_t, 1.0)
        coef = np.where(
            valid,
            (strength[None, s0:s1] * np.exp(-(theta * theta) * inv_f2[None, s0:s1])) / safe_sin,
            0.0,
        )
        total += pts_2d * np.sum(coef * dot, axis=1, keepdims=True) - (coef @ pos_c)
    return total.reshape(orig_shape)


def build_slab_flow_snapshot(
    world,
    *,
    count_step: bool = False,
    src_override: tuple[np.ndarray, np.ndarray, np.ndarray] | None = None,
    k_suction_override: float | None = None,
) -> np.ndarray:
    """Evaluate the slab-driven flow vector field on the 3,072-pixel HEALPix grid and apply the slab-only RMS cap."""
    from . import slabs

    grid, _, _ = _slab_flow_grid()
    if src_override is not None:
        src_pos, src_depth_m, src_load_n = src_override
    else:
        src_pos, src_depth_m, src_load_n, _ = slabs.extract_slab_flow_sources(world)
    k_suction = (
        float(k_suction_override)
        if k_suction_override is not None
        else float(getattr(world, "k_suction_scale", 1.0)) * K_SUCTION_REF
    )
    grid_vel = evaluate_slab_sources_at(
        grid.world_xyz,
        src_pos,
        src_depth_m,
        src_load_n,
        k_suction=k_suction,
        z_att_m=float(getattr(world, "z_att_m", SLAB_FLOW_Z_ATT_DEFAULT_M)),
        f0_rad=float(getattr(world, "slab_flow_f0_rad", SLAB_FLOW_F0_DEFAULT_RAD)),
    )
    rms = float(np.sqrt(np.mean(np.sum(grid_vel * grid_vel, axis=1))))
    saturated = rms > SLAB_FLOW_RMS_CAP_RAD_YR
    if saturated:
        grid_vel *= SLAB_FLOW_RMS_CAP_RAD_YR / rms
    if count_step:
        world.slab_flow_total_steps = int(getattr(world, "slab_flow_total_steps", 0)) + 1
        if saturated:
            world.slab_flow_saturated_steps = int(getattr(world, "slab_flow_saturated_steps", 0)) + 1
    return grid_vel


def interpolate_slab_flow(snapshot_vel: np.ndarray, xyz: np.ndarray) -> np.ndarray:
    """Smooth 9-pixel Gaussian chord interpolation from the `nside=16` HEALPix snapshot onto `xyz` (..., 3)."""
    pts = np.asarray(xyz, dtype=np.float64)
    orig_shape = pts.shape
    pts_2d = pts.reshape(-1, 3)
    if len(pts_2d) == 0:
        return np.zeros(orig_shape, dtype=np.float64)
    grid, nb_idx, nb_valid = _slab_flow_grid()
    lat_rad, lon_rad = geometry.xyz_to_latlon(pts_2d)
    pix = grid.ang2pix(lon_rad, lat_rad)
    cand_pix = nb_idx[pix]
    valid = nb_valid[pix]
    cand_xyz = grid.world_xyz[cand_pix]
    chord2 = np.maximum(0.0, 2.0 * (1.0 - np.einsum("nij,nj->ni", cand_xyz, pts_2d)))
    w = np.where(valid, np.exp(-chord2 / (SLAB_FLOW_INTERP_SIGMA ** 2)), 0.0)
    w_sum = np.sum(w, axis=1, keepdims=True)
    w /= np.where(w_sum > 0.0, w_sum, 1.0)
    v = np.einsum("ni,nij->nj", w, snapshot_vel[cand_pix])
    v -= np.sum(v * pts_2d, axis=1, keepdims=True) * pts_2d
    return v.reshape(orig_shape)


def world_flow_at(
    world,
    xyz: np.ndarray,
    *,
    warmup_step_weight: float | None = None,
    dt_yr: float | None = None,
) -> np.ndarray:
    """`flow_at` over the world's centres, times its `mantle_flow_multiplier` (#998), plus
    Stage 2b slab-driven flow (when `slab_flow_enabled` is True) and optional Phase 1d warm-up."""
    base = flow_at(xyz, world.mantle_centers) * getattr(world, "mantle_flow_multiplier", 1.0)
    if getattr(world, "slab_flow_enabled", False):
        snap = getattr(world, "slab_flow_snapshot", None)
        if snap is None:
            snap = build_slab_flow_snapshot(world, count_step=False)
        base = base + interpolate_slab_flow(snap, xyz)
    if getattr(world, "slab_memory", False) and getattr(world, "warmup_centres", ()):
        k_warm = effective_warmup_k(world)
        if k_warm > 0.0:
            weight = _resolve_world_warmup_weight(world, warmup_step_weight, dt_yr)
            clip_speed = rate_for_radius(
                WARMUP_CLIP_SPEED, float(getattr(world, "planet_radius_km", PLANET_RADIUS_KM)),
            )
            base = base + warmup_flow_at(
                xyz, world.warmup_centres, weight=weight, k_warm=k_warm, clip_speed=clip_speed,
            )
    return base


def _skew_batch_neg(points: np.ndarray) -> np.ndarray:
    """For each point p (N, 3), build -skew(p) (N, 3, 3) so that (-skew(p)) @ omega ==
    omega x p -- i.e. the linear operator mapping omega to the rigid-rotation velocity
    it induces at p."""
    n = points.shape[0]
    a = np.zeros((n, 3, 3))
    px, py, pz = points[:, 0], points[:, 1], points[:, 2]
    a[:, 0, 1] = pz
    a[:, 0, 2] = -py
    a[:, 1, 0] = -pz
    a[:, 1, 2] = px
    a[:, 2, 0] = py
    a[:, 2, 1] = -px
    return a


def fit_euler_pole(points: np.ndarray, velocities: np.ndarray) -> np.ndarray:
    """Least-squares best-fit angular velocity omega such that omega x p_i ~= v_i for each
    sample point/velocity pair. Returns the omega vector (axis = pole, magnitude = rate)."""
    points = np.asarray(points, dtype=float)
    velocities = np.asarray(velocities, dtype=float)
    a = _skew_batch_neg(points).reshape(-1, 3)
    b = velocities.reshape(-1)
    omega, *_ = np.linalg.lstsq(a, b, rcond=None)
    return omega


def clamp_rate(
    omega: np.ndarray,
    min_rate: float | None = None,
    max_rate: float | None = None,
    *,
    planet_radius_km: float = PLANET_RADIUS_KM,
) -> np.ndarray:
    if min_rate is None:
        min_rate = rate_for_radius(MIN_PLATE_RATE, planet_radius_km)
    if max_rate is None:
        max_rate = rate_for_radius(MAX_PLATE_RATE, planet_radius_km)
    rate = np.linalg.norm(omega)
    if rate < 1e-15:
        return omega
    clamped_rate = np.clip(rate, min_rate, max_rate)
    return omega * (clamped_rate / rate)
