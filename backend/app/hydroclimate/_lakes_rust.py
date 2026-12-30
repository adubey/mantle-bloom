"""Thin Python bridge to `mantle_bloom_rust` lake and component kernels (#1046)."""

from __future__ import annotations

import numpy as np

from .._native import require_rust

_rust = require_rust(
    "catchment_roots_rs", "integrate_body_volume_rs", "lake_components_rs", "lake_hierarchy_events_rs",
    "project_lake_body_rs", "LakeSettler",
)


def _f64(arr) -> np.ndarray:
    return np.ascontiguousarray(arr, dtype=np.float64)


def _i64(arr) -> np.ndarray:
    return np.ascontiguousarray(arr, dtype=np.int64)


def _bool(arr) -> np.ndarray:
    return np.ascontiguousarray(arr, dtype=np.bool_)


def lake_components(is_lake: np.ndarray, neighbor_idx: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Connected lake-node groups as CSR `(indptr, members)` via Rust."""
    return _rust.lake_components_rs(_bool(is_lake), _i64(neighbor_idx))


def catchment_roots(
    elevation: np.ndarray,
    is_ocean: np.ndarray,
    neighbor_idx: np.ndarray,
    ocean_catchment: int,
    downhill_target: np.ndarray | None = None,
) -> np.ndarray:
    """Catchment roots via Rust, following `downhill_target` when supplied (#1265)."""
    dt_arr = None if downhill_target is None else _i64(downhill_target)
    return _rust.catchment_roots_rs(
        _f64(elevation), _bool(is_ocean), _i64(neighbor_idx), int(ocean_catchment), dt_arr,
    )


def lake_hierarchy_events(
    elevation: np.ndarray,
    is_ocean: np.ndarray,
    neighbor_idx: np.ndarray,
    interface_pass_elevation: np.ndarray | None = None,
    ocean_catchment: int = -2,
    downhill_target: np.ndarray | None = None,
):
    """Catchment roots and ordered Kruskal merge events via Rust."""
    pass_arr = None if interface_pass_elevation is None else _f64(interface_pass_elevation)
    dt_arr = None if downhill_target is None else _i64(downhill_target)
    return _rust.lake_hierarchy_events_rs(
        _f64(elevation),
        _bool(is_ocean),
        _i64(neighbor_idx),
        pass_arr,
        int(ocean_catchment),
        dt_arr,
    )


def integrate_body_volume(
    available: float,
    members: np.ndarray,
    cap_level: float,
    dry_level: float,
    dt_step: float,
    elevation: np.ndarray,
    relief_m: np.ndarray,
    area_m2: np.ndarray,
    evaporation: np.ndarray,
    sublimation: np.ndarray | None,
    shallow_evaporation_boost: float,
    max_iterations: int,
    newton_iterations: int,
    storage_tolerance: float,
) -> tuple[float, float, float, float]:
    """Multi-member implicit lake volume integration via Rust."""
    sub_arr = None if sublimation is None else _f64(sublimation)
    return _rust.integrate_body_volume_rs(
        float(available),
        _i64(members),
        float(cap_level),
        float(dry_level),
        float(dt_step),
        _f64(elevation),
        _f64(relief_m),
        _f64(area_m2),
        _f64(evaporation),
        sub_arr,
        float(shallow_evaporation_boost),
        int(max_iterations),
        int(newton_iterations),
        float(storage_tolerance),
    )


def project_lake_body(members, level, dt, boost, hypsometry, evaporation, sublimation):
    """Cell depths and unscaled losses at one body's solved level (#1422)."""
    mask = hypsometry.glacier_mask
    return _rust.project_lake_body_rs(
        _i64(members), level, dt, boost,
        _f64(hypsometry.elevation), _f64(hypsometry.relief_m), _f64(hypsometry.area_m2),
        _f64(evaporation), None if sublimation is None else _f64(sublimation),
        None if mask is None else _bool(mask),
    )


class LakeForest:
    """Solve-local translation between Lake objects and dense native indices (#1474)."""

    def __init__(self, roots, bodies, hypsometry, opening, leaf_of, tiers):
        self.bodies = bodies
        self.index = {id(b): i for i, b in enumerate(bodies)}
        self.hypsometry = hypsometry
        self.thresholds = {}
        specs = [
            (b.lake_id, b.floor_elevation, b.min_depth, b.max_depth, b.drains_at_floor,
             b.sink_node_idx, b.outlet_target_idx, [self.index[id(c)] for c in b.children], _i64(b.members))
            for b in bodies
        ]
        mask = hypsometry.glacier_mask
        self.native = _rust.LakeSettler(
            specs, [self.index[id(b)] for b in roots], _f64(hypsometry.elevation),
            _f64(hypsometry.relief_m), _f64(opening), leaf_of, tiers,
            None if mask is None else _bool(mask),
        )

    def supported(self, index, depths):
        # Keep the two reductions at this decision boundary in NumPy (#768).
        if index not in self.thresholds:
            body = self.bodies[index]
            volume = self.hypsometry.volume(body.min_depth, body.members)
            self.thresholds[index] = (
                volume - 1e-10 * max(volume, 1.), self.hypsometry.area_m2[body.members],
            )
        threshold, area = self.thresholds[index]
        return float(np.dot(depths, area)) >= threshold

    def active(self, depth):
        return [self.bodies[i] for i in self.native.active(depth, self.supported)]

    def ordered(self, bodies):
        indices = [self.index[id(b)] for b in bodies]
        return [self.bodies[i] for i in self.native.ordered(indices)]
