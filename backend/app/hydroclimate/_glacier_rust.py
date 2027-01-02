"""Thin Python bridge to the `mantle_bloom_rust` PyO3 acceleration extension (#1036)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from .._native import require_rust

if TYPE_CHECKING:
    from scipy.sparse import csr_matrix

_rust = require_rust(
    "MarchGraph", "apply_march_abrasion", "below_sea_components", "connected_ocean_mask",
    "flood_adjacency", "march_substep_prep", "seeded_connected_mask", "seeded_flood_levels",
    "solve_sea_level_connected", "step_ice",
)


def _f64(arr) -> np.ndarray:
    return np.ascontiguousarray(arr, dtype=np.float64)


def _bool(arr) -> np.ndarray:
    return np.ascontiguousarray(arr, dtype=np.bool_)


def _i32(arr) -> np.ndarray:
    return np.ascontiguousarray(arr, dtype=np.int32)


def _i64(arr) -> np.ndarray:
    return np.ascontiguousarray(arr, dtype=np.int64)


def build_march_graph(graph: "csr_matrix", step_m: float, neighbor_idx: np.ndarray | None = None):
    """Build a persistent Rust `MarchGraph` from a symmetric CSR graph and optional neighbor table."""
    if not graph.has_canonical_format:
        graph = graph.copy()
        graph.sum_duplicates()
    nb = None if neighbor_idx is None else _i64(neighbor_idx)
    return _rust.MarchGraph(
        _i64(graph.indptr),
        _i64(graph.indices),
        _f64(graph.data),
        float(step_m),
        nb,
    )


def build_march_graph_from_points(
    points: np.ndarray,
    neighbor_idx: np.ndarray,
    planet_radius_m: float,
    *,
    include_flood: bool = False,
):
    """Build a persistent Rust `MarchGraph` directly from `(points, neighbor_idx)`."""
    return _rust.MarchGraph.from_points(
        _f64(points),
        _i64(neighbor_idx),
        float(planet_radius_m),
        bool(include_flood),
    )


def step_ice(
    rust_graph,
    area_m2: np.ndarray,
    elevation: np.ndarray,
    prior_deflection_m: np.ndarray,
    sea_level_m: float,
    prev_depth: np.ndarray,
    climate,
    mobile_cover_m: np.ndarray,
    is_ocean: np.ndarray,
    years: float,
    margin_hint_m: np.ndarray | None,
    dijkstra_limit_m: float | None,
    *,
    body_cls,
    ledger_cls,
    frozen_cls,
    ice_step_cls,
    gravity_m_s2: float = 9.81,
    root_tolerance_m: float | None = None,
    trial_flotation_passes: int | None = None,
    plastic_predictor_tol: float | None = None,
    monotone_flotation: bool = False,
    predictor_state: dict | None = None,
):
    """Run `mantle_bloom_rust.step_ice` and wrap outputs into Python `IceStep` dataclasses."""
    prev_pred = None if predictor_state is None else predictor_state.get("rust_prev")
    pred_args = (
        (
            _i32(prev_pred[0]),
            _i64(prev_pred[1]),
            _f64(prev_pred[2]),
            _f64(prev_pred[3]),
            _f64(prev_pred[4]),
            _f64(prev_pred[5]),
            _f64(prev_pred[6]),
            _bool(prev_pred[7]),
        )
        if prev_pred is not None
        else (None, None, None, None, None, None, None, None)
    )
    snow_c = getattr(climate, "resolved_snow_contrast", None)
    if snow_c is None:
        snow_c = getattr(climate, "snow_contrast", None)
    extra_kwargs: dict = {} if snow_c is None else {"snow_contrast": float(snow_c)}
    (
        depth,
        melt_m,
        ice_release_m,
        surface_melt_by_node_m,
        bare_snowmelt_m,
        thickness,
        covered,
        is_warm,
        flux,
        sliding,
        calved,
        ledger_tuple,
        frozen_tuple,
        body_tuples,
        next_pred,
    ) = _rust.step_ice(
        rust_graph,
        _f64(area_m2),
        _f64(elevation),
        _f64(prior_deflection_m),
        float(sea_level_m),
        _f64(prev_depth),
        _f64(climate.precipitation_mm),
        _f64(climate.temperature_c),
        _f64(climate.seasonal_amplitude_c),
        _f64(mobile_cover_m),
        _bool(is_ocean),
        float(years),
        None if climate.frictional_heat_w_m2 is None else _f64(climate.frictional_heat_w_m2),
        None if climate.dry_snow_mm is None else _f64(climate.dry_snow_mm),
        None if climate.bed_frozen_snow_mm is None else _f64(climate.bed_frozen_snow_mm),
        None if margin_hint_m is None else _f64(margin_hint_m),
        None if dijkstra_limit_m is None else float(dijkstra_limit_m),
        float(getattr(climate, "ice_contrast", 1.0)),
        float(gravity_m_s2),
        None if root_tolerance_m is None else float(root_tolerance_m),
        None if trial_flotation_passes is None else int(trial_flotation_passes),
        None if plastic_predictor_tol is None else float(plastic_predictor_tol),
        bool(monotone_flotation),
        *pred_args,
        **extra_kwargs,
    )
    if predictor_state is not None:
        predictor_state["rust_prev"] = next_pred

    bodies = [
        body_cls(
            nodes=nodes,
            opening_m3=opening_m3,
            accumulation_m3=acc_m3,
            surface_melt_m3=sm_m3,
            basal_melt_m3=bm_m3,
            calved_m3=calved_m3,
            overflow_m3=overflow_m3,
            closing_m3=closing_m3,
            capped_m3=capped_m3,
            margin_m=margin_m,
            saturated=saturated,
            domain_nodes=domain_nodes,
        )
        for (
            nodes,
            domain_nodes,
            opening_m3,
            acc_m3,
            sm_m3,
            bm_m3,
            calved_m3,
            overflow_m3,
            closing_m3,
            capped_m3,
            margin_m,
            saturated,
        ) in body_tuples
    ]
    ledger = ledger_cls(
        opening_m3=ledger_tuple[0],
        accumulation_m3=ledger_tuple[1],
        surface_melt_m3=ledger_tuple[2],
        basal_melt_m3=ledger_tuple[3],
        calved_m3=ledger_tuple[4],
        overflow_m3=ledger_tuple[5],
        closing_m3=ledger_tuple[6],
        snow_melted_m3=ledger_tuple[7],
        capped_m3=ledger_tuple[8],
        capped_nodes=ledger_tuple[9],
    )
    frozen_precipitation = frozen_cls(
        land_m3=frozen_tuple[0],
        ocean_retained_m3=frozen_tuple[1],
        retained_m3=frozen_tuple[2],
        bare_melted_m3=frozen_tuple[3],
    )
    return depth, melt_m, ice_step_cls(
        thickness=thickness,
        covered=covered,
        warm_based=is_warm,
        balance_flux_m3_per_yr=flux,
        sliding_speed_m_per_yr=sliding,
        calved_m3=calved,
        ledger=ledger,
        bodies=bodies,
        frozen_precipitation=frozen_precipitation,
        ice_release_depth_m=np.asarray(ice_release_m, dtype=np.float64),
        surface_melt_depth_m=np.asarray(surface_melt_by_node_m, dtype=np.float64),
        bare_snowmelt_depth_m=np.asarray(bare_snowmelt_m, dtype=np.float64),
    )


def seeded_flood_levels(
    elevations: np.ndarray,
    neighbor_idx: np.ndarray,
    seed: np.ndarray,
    adjacency: tuple[np.ndarray, np.ndarray] | None = None,
    rust_graph=None,
) -> np.ndarray:
    """Compute seeded flood levels via Rust."""
    if rust_graph is not None:
        return _rust.seeded_flood_levels(_f64(elevations), _bool(seed), rust_graph=rust_graph)
    if adjacency is not None:
        return _rust.seeded_flood_levels(
            _f64(elevations),
            _bool(seed),
            indptr=_i64(adjacency[0]),
            adjacency=_i64(adjacency[1]),
        )
    return _rust.seeded_flood_levels(_f64(elevations), _bool(seed), neighbor_idx=_i64(neighbor_idx))


def solve_sea_level_connected(
    elevations: np.ndarray,
    areas_m2: np.ndarray,
    water_volume_m3: float,
    seed_is_ocean: np.ndarray,
    seed_neighbor_idx: np.ndarray,
    *,
    bracket: tuple[float, float] | None = None,
    seed_adjacency: tuple[np.ndarray, np.ndarray] | None = None,
    ice_water_m: np.ndarray | None = None,
    rust_graph=None,
) -> float:
    """Solve connected-ocean sea level via Rust fused priority-flood and bisection."""
    iw = None if ice_water_m is None else _f64(ice_water_m)
    br = None if bracket is None else (float(bracket[0]), float(bracket[1]))
    if rust_graph is not None:
        return float(
            _rust.solve_sea_level_connected(
                _f64(elevations),
                _f64(areas_m2),
                float(water_volume_m3),
                _bool(seed_is_ocean),
                ice_water_m=iw,
                bracket=br,
                rust_graph=rust_graph,
            )
        )
    if seed_adjacency is not None:
        return float(
            _rust.solve_sea_level_connected(
                _f64(elevations),
                _f64(areas_m2),
                float(water_volume_m3),
                _bool(seed_is_ocean),
                ice_water_m=iw,
                bracket=br,
                indptr=_i64(seed_adjacency[0]),
                adjacency=_i64(seed_adjacency[1]),
            )
        )
    return float(
        _rust.solve_sea_level_connected(
            _f64(elevations),
            _f64(areas_m2),
            float(water_volume_m3),
            _bool(seed_is_ocean),
            ice_water_m=iw,
            bracket=br,
            neighbor_idx=_i64(seed_neighbor_idx),
        )
    )


def below_sea_components(below: np.ndarray, neighbor_idx: np.ndarray, rust_graph=None) -> np.ndarray:
    """Label connected components of below-sea-level nodes via Rust union-find."""
    if rust_graph is not None:
        return _rust.below_sea_components(_bool(below), rust_graph=rust_graph)
    return _rust.below_sea_components(_bool(below), neighbor_idx=_i64(neighbor_idx))


def seeded_connected_mask(
    neighbor_idx: np.ndarray, below: np.ndarray, seed_below: np.ndarray
) -> np.ndarray:
    """Seeded below-sea-level connectivity mask via Rust union-find (#1043)."""
    return _rust.seeded_connected_mask(_i64(neighbor_idx), _bool(below), _bool(seed_below))


def flood_adjacency(neighbor_idx: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Undirected CSR edge lists for `_seeded_flood_levels` via Rust (#1043)."""
    return _rust.flood_adjacency(_i64(neighbor_idx))


def connected_ocean_mask(
    elevation: np.ndarray,
    sea_level_m: float,
    neighbor_idx: np.ndarray,
    *,
    areas_m2: np.ndarray | None = None,
    prior_ocean: np.ndarray | None = None,
    enclosed_min_area_km2: float,
    enclosed_keep_area_km2: float,
    planet_radius_km: float,
    rust_graph=None,
) -> np.ndarray:
    """Classify connected ocean + qualifying enclosed oceans via Rust union-find.

    With `rust_graph` (the march's), the graph keeps its last mask and reuses it, or just its
    below-sea-level bodies, while every input they depend on is bit-identical: the march's
    sea-level re-solves rarely move a node across sea level (#1100)."""
    areas = None if areas_m2 is None else _f64(areas_m2)
    prior = None if prior_ocean is None else _bool(prior_ocean)
    if rust_graph is not None:
        return _rust.connected_ocean_mask(
            _f64(elevation),
            float(sea_level_m),
            float(enclosed_min_area_km2),
            float(enclosed_keep_area_km2),
            float(planet_radius_km),
            areas_m2=areas,
            prior_ocean=prior,
            rust_graph=rust_graph,
        )
    return _rust.connected_ocean_mask(
        _f64(elevation),
        float(sea_level_m),
        float(enclosed_min_area_km2),
        float(enclosed_keep_area_km2),
        float(planet_radius_km),
        neighbor_idx=_i64(neighbor_idx),
        areas_m2=areas,
        prior_ocean=prior,
    )


def march_substep_prep(
    working_elevation: np.ndarray,
    deflection_m: np.ndarray,
    ref_depth: np.ndarray,
    sea_level: float,
    ocean_mask: np.ndarray,
    crust_h_m: np.ndarray,
    mantle_h_m: np.ndarray,
    rho_crust: np.ndarray,
    temperature_at_nodes: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute lapse-adjusted air temperature and frozen mask for a march substep in Rust."""
    return _rust.march_substep_prep(
        _f64(working_elevation),
        _f64(deflection_m),
        _f64(ref_depth),
        float(sea_level),
        _bool(ocean_mask),
        _f64(crust_h_m),
        _f64(mantle_h_m),
        _f64(rho_crust),
        _f64(temperature_at_nodes),
    )


def apply_march_abrasion(
    sliding_speed_m_per_yr: np.ndarray,
    dt: float,
    multiplier: float,
    ocean_mask: np.ndarray,
    cover_remaining: np.ndarray,
    substrate_headroom: np.ndarray,
    craton_keep: np.ndarray,
    raw_abrasion_depth: np.ndarray,
    abrasion_depth: np.ndarray,
    working_elevation: np.ndarray,
) -> float:
    """Book one interval's glacial abrasion in place in Rust; returns max bed cut (m)."""
    return float(
        _rust.apply_march_abrasion(
            _f64(sliding_speed_m_per_yr),
            float(dt),
            float(multiplier),
            _bool(ocean_mask),
            cover_remaining,
            substrate_headroom,
            _f64(craton_keep),
            raw_abrasion_depth,
            abrasion_depth,
            working_elevation,
        )
    )
