use std::collections::{HashMap, HashSet};
use std::sync::OnceLock;

use rayon::prelude::*;

use crate::climate::{
    add_sparse_term, clip_min, compensated_dot, compensated_dot_sparse_checked_rhs,
    floating_water_depth_scalar, is_grounded_scalar, node_rates_scalar, NeumaierSum,
    FLOTATION_RATIO, GLACIER_MAX_DEPTH_M, ICE_FLOTATION_PASSES, ICE_ROOT_MAX_ITERATIONS,
    ICE_ROOT_TOLERANCE_M,
};
use crate::distance::IndexedHeap;

pub struct LocalDomain {
    /// Logical `Vec` allocation sites in the domain builder (not allocator bytes).
    pub builder_vec_allocations: usize,
    pub nodes: Vec<usize>,
    pub indptr: Vec<u32>,
    pub nbr: Vec<i32>,
    pub length: Vec<f64>,
    pub nbr_bed: Vec<f64>,
    pub nbr_ocean: Vec<bool>,
    /// Whether the logical edge payloads for this node have been gathered.
    pub materialized_rows: Vec<bool>,
    /// Number of logical edge payloads currently gathered into the working arrays.
    pub materialized_edge_payloads: usize,
    /// Current guaranteed materialization extent in distance units.
    pub materialized_extent: f64,
    pub phi: Vec<f64>,
    pub bed: Vec<f64>,
    pub c: Vec<f64>,
    pub area: Vec<f64>,
    area_is_finite: bool,
    pub water_depth: Vec<f64>,
    pub ocean: Vec<bool>,
    pub precip: Vec<f64>,
    pub temp_c: Vec<f64>,
    pub amp_c: Vec<f64>,
    pub frictional: Option<Vec<f64>>,
    pub bed_frozen_snow: Option<Vec<f64>>,
    pub bare_acc: Vec<f64>,
    pub bare_sm: Vec<f64>,
    pub ice_contrast: f64,
    pub has_wall: bool,
    pub phi_min: f64,
    pub phi_max: f64,
}

impl LocalDomain {
    /// Count persistent domain vectors and their reserved capacity for opt-in diagnostics.
    /// This is a capacity estimate, not an allocator event count (#1303).
    pub fn retained_capacity(&self) -> (usize, usize) {
        let mut vectors = 0usize;
        let mut bytes = 0usize;
        // `size_of_val` over a representative element preserves each vector's element type.
        macro_rules! count_typed {
            ($value:expr, $ty:ty) => {{
                vectors += 1;
                bytes += $value.capacity() * std::mem::size_of::<$ty>();
            }};
        }
        count_typed!(self.nodes, usize);
        count_typed!(self.indptr, u32);
        count_typed!(self.nbr, i32);
        count_typed!(self.length, f64);
        count_typed!(self.nbr_bed, f64);
        count_typed!(self.nbr_ocean, bool);
        count_typed!(self.materialized_rows, bool);
        count_typed!(self.phi, f64);
        count_typed!(self.bed, f64);
        count_typed!(self.c, f64);
        count_typed!(self.area, f64);
        count_typed!(self.water_depth, f64);
        count_typed!(self.ocean, bool);
        count_typed!(self.precip, f64);
        count_typed!(self.temp_c, f64);
        count_typed!(self.amp_c, f64);
        if let Some(values) = &self.frictional {
            count_typed!(values, f64);
        }
        if let Some(values) = &self.bed_frozen_snow {
            count_typed!(values, f64);
        }
        count_typed!(self.bare_acc, f64);
        count_typed!(self.bare_sm, f64);
        (vectors, bytes)
    }
}

pub struct SweepScratch {
    pub surface: Vec<f64>,
    pub done: Vec<bool>,
    pub heap: IndexedHeap,
    pub active: Vec<bool>,
    pub phi: Vec<f64>,
    active_indices: Vec<usize>,
    phi_order: Vec<usize>,
    phi_order_ready: bool,
    phi_order_finite: bool,
    touched: Vec<usize>,
    touched_marks: Vec<bool>,
    repair_parent: Vec<u32>,
    repair_region: Vec<bool>,
    repair_nodes: Vec<usize>,
    repair_frontier: Vec<usize>,
    dropped_nodes: Vec<usize>,
    sparse_geometry: bool,
    sparse_active: bool,
    sparse_density_threshold: f64,
    sparse_reductions: bool,
    local_repair_enabled: bool,
    repair_safe: bool,
    repair_graph_supported: Option<bool>,
    repair_unsafe_cause: Option<UnsafeRepairCause>,
    repair_region_overflowed: bool,
    profile: Option<PlasticProfile>,
    audit_enabled: bool,
    initial_capacity_bytes: usize,
    #[cfg(test)]
    capture_passes: bool,
    #[cfg(test)]
    raw_surface: Vec<(usize, u64)>,
    #[cfg(test)]
    pass_snapshots: Vec<PassSnapshot>,
    #[cfg(test)]
    repair_parent_snapshots: Vec<Vec<u32>>,
}

#[cfg(test)]
#[derive(Clone, Debug, PartialEq, Eq)]
struct PassSnapshot {
    attempt: usize,
    raw_surface_bits: Vec<(usize, u64)>,
    clipped_surface_bits: Vec<u64>,
    reachable: Vec<bool>,
    sweep_active: Vec<bool>,
    sweep_depth_bits: Vec<u64>,
    active: Vec<bool>,
    phi_bits: Vec<u64>,
    depth_bits: Vec<u64>,
    cover_bits: Vec<u64>,
    dropped_nodes: Vec<usize>,
}

/// Per-body diagnostic counters; worker times are summed effort, not elapsed wall time (#1303).
#[derive(Debug, Default)]
pub struct PlasticProfile {
    pub requests: u64,
    pub hits: u64,
    pub profiles: u64,
    pub logical_nodes: u64,
    pub active_nodes: u64,
    pub sparse_active_indices: u64,
    pub dense_active_indices: u64,
    pub sparse_active_nodes: u64,
    pub active_index_build_ns: u128,
    pub zero_volume_terms_skipped: u64,
    pub zero_budget_terms_skipped: u64,
    pub sparse_reduction_fallbacks: u64,
    pub flotation_passes: u64,
    pub floating_nodes: u64,
    pub first_pass_floating_trials: u64,
    pub first_pass_floating_ns: u128,
    pub first_pass_nonfloating_trials: u64,
    pub first_pass_nonfloating_ns: u128,
    pub repair_attempts: u64,
    pub repair_successes: u64,
    pub repair_full_fallbacks: u64,
    pub repair_fallback_unsafe: u64,
    pub repair_fallback_audit_forced: u64,
    pub repair_unsafe_missing_source: u64,
    pub repair_unsafe_nonfinite_margin: u64,
    pub repair_nonpositive_step_observations: u64,
    pub repair_unsafe_nonfinite_candidate: u64,
    pub repair_unsafe_noncausal_candidate: u64,
    pub repair_unsafe_settled_improvement: u64,
    pub repair_unsafe_signed_zero_tie: u64,
    pub repair_unsafe_unclassified: u64,
    pub repair_unsafe_depth_clip: u64,
    pub repair_depth_clipped_nodes: u64,
    pub repair_fallback_unsupported_graph: u64,
    pub repair_fallback_oversized_region: u64,
    pub repair_fallback_mid_sweep: u64,
    pub repair_prepare_ns: u128,
    pub repair_local_sweep_ns: u128,
    pub repair_aborted_sweep_ns: u128,
    pub repair_fallback_sweep_ns: u128,
    pub repair_invalidated_nodes: u64,
    pub repair_invalidated_settled_nodes: u64,
    pub repair_exterior_reopened_nodes: u64,
    pub repair_boundary_checks: u64,
    pub repair_outside_improvements: u64,
    pub repair_alternative_witnesses: u64,
    pub repair_causal_failures: u64,
    pub noncausal_candidates: u64,
    pub nonfinite_candidates: u64,
    pub shadow_noncausal: u64,
    pub shadow_nonfinite: u64,
    pub shadow_edges: u64,
    pub shadow_ns: u128,
    pub equal_pops: u64,
    pub equal_updates: u64,
    pub heap_pops: u64,
    pub seed_ring_nodes: u64,
    pub boundary_receiver_edges: u64,
    pub seed_edge_visits: u64,
    pub propagation_edge_visits: u64,
    pub integration_edge_visits: u64,
    pub integration_receiver_updates: u64,
    pub peak_cached_shapes: u64,
    pub peak_shape_capacity_bytes: u64,
    pub summed_body_peak_shape_capacity_bytes: u64,
    pub peak_scratch_growth_bytes: u64,
    pub peak_working_shape_capacity_bytes: u64,
    pub scalar_geometry_rebuilds: u64,
    pub scalar_geometry_rebuilds_by_phase: [u64; 6],
    pub budget_cache_hits: u64,
    pub budget_reductions: u64,
    pub final_budget_cache_hits: u64,
    pub final_budget_reductions: u64,
    pub covered_rate_calls: u64,
    pub bare_rate_calls: u64,
    pub extent_rate_calls: u64,
    pub unupgraded_profiles: u64,
    pub unupgraded_rate_ns: u128,
    pub d_max_bound_answers: u64,
    pub saturated_roots: u64,
    pub flotation_attempt_histogram: [u64; 7],
    pub first_heap_ns: u128,
    pub later_heap_ns: u128,
    pub seed_ns: u128,
    pub propagation_ns: u128,
    pub clip_ns: u128,
    pub scratch_reset_ns: u128,
    pub flotation_check_ns: u128,
    pub integration_ns: u128,
    pub volume_reduction_ns: u128,
    pub shape_ns: u128,
    pub budget_ns: u128,
    pub budget_evaluations: u64,
    pub repeated_budget_evaluations: u64,
    pub first_budget_ns: u128,
    pub repeated_budget_ns: u128,
    pub allocation_ns: u128,
    pub copy_ns: u128,
    pub cache_setup_ns: u128,
    pub retention_insert_ns: u128,
    pub final_budget_ns: u128,
    pub rate_loop_ns: u128,
    pub requests_by_phase: [u64; 6],
    pub profiles_by_phase: [u64; 6],
    pub phase_ns: [u128; 6],
    pub shape_ns_by_phase: [u128; 6],
    pub rate_ns_by_phase: [u128; 6],
    pub d_max_builds: u64,
    pub speculative_batches: u64,
    pub speculative_predictions: u64,
    pub speculative_consumed: u64,
    pub speculative_wasted: u64,
    pub speculative_cache_suppressed: u64,
    pub speculative_single_worker_suppressed: u64,
    pub speculative_band_suppressed: u64,
    pub speculative_suppressed_batches: u64,
    pub speculative_shape_builds: u64,
    pub speculative_consumed_rebuilt: u64,
    pub speculative_ns: u128,
    pub band_materialization_requests: u64,
    pub band_materialized_rows: u64,
    pub band_materialized_edges: u64,
    pub band_initial_deferred_edges: u64,
    pub band_full_fallbacks: u64,
    pub band_materialization_ns: u128,
    d_max_bits: u64,
    phase: usize,
    later_pass: bool,
}

impl PlasticProfile {
    pub fn add(&mut self, other: &Self) {
        self.requests += other.requests;
        self.hits += other.hits;
        self.profiles += other.profiles;
        self.logical_nodes += other.logical_nodes;
        self.active_nodes += other.active_nodes;
        self.sparse_active_indices += other.sparse_active_indices;
        self.dense_active_indices += other.dense_active_indices;
        self.sparse_active_nodes += other.sparse_active_nodes;
        self.active_index_build_ns += other.active_index_build_ns;
        self.zero_volume_terms_skipped += other.zero_volume_terms_skipped;
        self.zero_budget_terms_skipped += other.zero_budget_terms_skipped;
        self.sparse_reduction_fallbacks += other.sparse_reduction_fallbacks;
        self.flotation_passes += other.flotation_passes;
        self.floating_nodes += other.floating_nodes;
        self.first_pass_floating_trials += other.first_pass_floating_trials;
        self.first_pass_floating_ns += other.first_pass_floating_ns;
        self.first_pass_nonfloating_trials += other.first_pass_nonfloating_trials;
        self.first_pass_nonfloating_ns += other.first_pass_nonfloating_ns;
        self.repair_attempts += other.repair_attempts;
        self.repair_successes += other.repair_successes;
        self.repair_full_fallbacks += other.repair_full_fallbacks;
        self.repair_fallback_unsafe += other.repair_fallback_unsafe;
        self.repair_fallback_audit_forced += other.repair_fallback_audit_forced;
        self.repair_unsafe_missing_source += other.repair_unsafe_missing_source;
        self.repair_unsafe_nonfinite_margin += other.repair_unsafe_nonfinite_margin;
        self.repair_nonpositive_step_observations += other.repair_nonpositive_step_observations;
        self.repair_unsafe_nonfinite_candidate += other.repair_unsafe_nonfinite_candidate;
        self.repair_unsafe_noncausal_candidate += other.repair_unsafe_noncausal_candidate;
        self.repair_unsafe_settled_improvement += other.repair_unsafe_settled_improvement;
        self.repair_unsafe_signed_zero_tie += other.repair_unsafe_signed_zero_tie;
        self.repair_unsafe_unclassified += other.repair_unsafe_unclassified;
        self.repair_unsafe_depth_clip += other.repair_unsafe_depth_clip;
        self.repair_depth_clipped_nodes += other.repair_depth_clipped_nodes;
        self.repair_fallback_unsupported_graph += other.repair_fallback_unsupported_graph;
        self.repair_fallback_oversized_region += other.repair_fallback_oversized_region;
        self.repair_fallback_mid_sweep += other.repair_fallback_mid_sweep;
        self.repair_prepare_ns += other.repair_prepare_ns;
        self.repair_local_sweep_ns += other.repair_local_sweep_ns;
        self.repair_aborted_sweep_ns += other.repair_aborted_sweep_ns;
        self.repair_fallback_sweep_ns += other.repair_fallback_sweep_ns;
        self.repair_invalidated_nodes += other.repair_invalidated_nodes;
        self.repair_invalidated_settled_nodes += other.repair_invalidated_settled_nodes;
        self.repair_exterior_reopened_nodes += other.repair_exterior_reopened_nodes;
        self.repair_boundary_checks += other.repair_boundary_checks;
        self.repair_outside_improvements += other.repair_outside_improvements;
        self.repair_alternative_witnesses += other.repair_alternative_witnesses;
        self.repair_causal_failures += other.repair_causal_failures;
        self.noncausal_candidates += other.noncausal_candidates;
        self.nonfinite_candidates += other.nonfinite_candidates;
        self.shadow_noncausal += other.shadow_noncausal;
        self.shadow_nonfinite += other.shadow_nonfinite;
        self.shadow_edges += other.shadow_edges;
        self.shadow_ns += other.shadow_ns;
        self.equal_pops += other.equal_pops;
        self.equal_updates += other.equal_updates;
        self.heap_pops += other.heap_pops;
        self.seed_ring_nodes += other.seed_ring_nodes;
        self.boundary_receiver_edges += other.boundary_receiver_edges;
        self.seed_edge_visits += other.seed_edge_visits;
        self.propagation_edge_visits += other.propagation_edge_visits;
        self.integration_edge_visits += other.integration_edge_visits;
        self.integration_receiver_updates += other.integration_receiver_updates;
        self.peak_cached_shapes = self.peak_cached_shapes.max(other.peak_cached_shapes);
        self.peak_shape_capacity_bytes = self
            .peak_shape_capacity_bytes
            .max(other.peak_shape_capacity_bytes);
        self.summed_body_peak_shape_capacity_bytes += other.peak_shape_capacity_bytes;
        self.peak_scratch_growth_bytes = self
            .peak_scratch_growth_bytes
            .max(other.peak_scratch_growth_bytes);
        self.peak_working_shape_capacity_bytes = self
            .peak_working_shape_capacity_bytes
            .max(other.peak_working_shape_capacity_bytes);
        self.scalar_geometry_rebuilds += other.scalar_geometry_rebuilds;
        for (total, value) in self
            .scalar_geometry_rebuilds_by_phase
            .iter_mut()
            .zip(other.scalar_geometry_rebuilds_by_phase)
        {
            *total += value;
        }
        self.budget_cache_hits += other.budget_cache_hits;
        self.budget_reductions += other.budget_reductions;
        self.final_budget_cache_hits += other.final_budget_cache_hits;
        self.final_budget_reductions += other.final_budget_reductions;
        self.covered_rate_calls += other.covered_rate_calls;
        self.bare_rate_calls += other.bare_rate_calls;
        self.extent_rate_calls += other.extent_rate_calls;
        self.unupgraded_profiles += other.unupgraded_profiles;
        self.unupgraded_rate_ns += other.unupgraded_rate_ns;
        self.d_max_bound_answers += other.d_max_bound_answers;
        self.saturated_roots += other.saturated_roots;
        self.first_heap_ns += other.first_heap_ns;
        self.later_heap_ns += other.later_heap_ns;
        self.seed_ns += other.seed_ns;
        self.propagation_ns += other.propagation_ns;
        self.clip_ns += other.clip_ns;
        self.scratch_reset_ns += other.scratch_reset_ns;
        self.flotation_check_ns += other.flotation_check_ns;
        self.integration_ns += other.integration_ns;
        self.volume_reduction_ns += other.volume_reduction_ns;
        self.shape_ns += other.shape_ns;
        self.budget_ns += other.budget_ns;
        self.budget_evaluations += other.budget_evaluations;
        self.repeated_budget_evaluations += other.repeated_budget_evaluations;
        self.first_budget_ns += other.first_budget_ns;
        self.repeated_budget_ns += other.repeated_budget_ns;
        self.allocation_ns += other.allocation_ns;
        self.copy_ns += other.copy_ns;
        self.cache_setup_ns += other.cache_setup_ns;
        self.retention_insert_ns += other.retention_insert_ns;
        self.final_budget_ns += other.final_budget_ns;
        self.rate_loop_ns += other.rate_loop_ns;
        self.d_max_builds += other.d_max_builds;
        self.speculative_batches += other.speculative_batches;
        self.speculative_predictions += other.speculative_predictions;
        self.speculative_consumed += other.speculative_consumed;
        self.speculative_wasted += other.speculative_wasted;
        self.speculative_cache_suppressed += other.speculative_cache_suppressed;
        self.speculative_single_worker_suppressed += other.speculative_single_worker_suppressed;
        self.speculative_band_suppressed += other.speculative_band_suppressed;
        self.speculative_suppressed_batches += other.speculative_suppressed_batches;
        self.speculative_shape_builds += other.speculative_shape_builds;
        self.speculative_consumed_rebuilt += other.speculative_consumed_rebuilt;
        self.speculative_ns += other.speculative_ns;
        self.band_materialization_requests += other.band_materialization_requests;
        self.band_materialized_rows += other.band_materialized_rows;
        self.band_materialized_edges += other.band_materialized_edges;
        self.band_initial_deferred_edges += other.band_initial_deferred_edges;
        self.band_full_fallbacks += other.band_full_fallbacks;
        self.band_materialization_ns += other.band_materialization_ns;
        for i in 0..6 {
            self.requests_by_phase[i] += other.requests_by_phase[i];
            self.profiles_by_phase[i] += other.profiles_by_phase[i];
            self.phase_ns[i] += other.phase_ns[i];
            self.shape_ns_by_phase[i] += other.shape_ns_by_phase[i];
            self.rate_ns_by_phase[i] += other.rate_ns_by_phase[i];
        }
        for i in 0..7 {
            self.flotation_attempt_histogram[i] += other.flotation_attempt_histogram[i];
        }
    }
}

impl SweepScratch {
    pub fn new(n: usize) -> Self {
        let mut scratch = Self {
            surface: vec![f64::NAN; n],
            done: vec![false; n],
            heap: IndexedHeap::new(n),
            active: vec![false; n],
            phi: vec![0.0; n],
            active_indices: Vec::with_capacity(n),
            phi_order: Vec::with_capacity(n),
            phi_order_ready: false,
            phi_order_finite: false,
            touched: Vec::with_capacity(n),
            touched_marks: vec![false; n],
            repair_parent: Vec::new(),
            repair_region: Vec::new(),
            repair_nodes: Vec::new(),
            repair_frontier: Vec::new(),
            dropped_nodes: Vec::new(),
            sparse_geometry: true,
            sparse_active: false,
            sparse_density_threshold: 0.75,
            sparse_reductions: true,
            local_repair_enabled: false,
            repair_safe: true,
            repair_graph_supported: None,
            repair_unsafe_cause: None,
            repair_region_overflowed: false,
            profile: None,
            audit_enabled: false,
            initial_capacity_bytes: 0,
            #[cfg(test)]
            capture_passes: false,
            #[cfg(test)]
            raw_surface: Vec::new(),
            #[cfg(test)]
            pass_snapshots: Vec::new(),
            #[cfg(test)]
            repair_parent_snapshots: Vec::new(),
        };
        scratch.initial_capacity_bytes = scratch.capacity_bytes();
        scratch
    }

    #[cfg(test)]
    fn record_pass_snapshot(
        &mut self,
        attempt: usize,
        depth: &[f64],
        cover: &[f64],
        dropped_nodes: &[usize],
        sweep_active: &[bool],
        sweep_depth: &[f64],
    ) {
        if self.capture_passes {
            let clipped_surface_bits = self
                .surface
                .iter()
                .zip(sweep_active)
                .map(|(&value, &active)| {
                    if active {
                        value.to_bits()
                    } else {
                        f64::NAN.to_bits()
                    }
                })
                .collect();
            let reachable = self
                .done
                .iter()
                .zip(sweep_active)
                .map(|(&done, &active)| done && active)
                .collect();
            self.pass_snapshots.push(PassSnapshot {
                attempt,
                raw_surface_bits: self.raw_surface.clone(),
                clipped_surface_bits,
                reachable,
                sweep_active: sweep_active.to_vec(),
                sweep_depth_bits: sweep_depth.iter().map(|value| value.to_bits()).collect(),
                active: self.active.clone(),
                phi_bits: self.phi.iter().map(|value| value.to_bits()).collect(),
                depth_bits: depth.iter().map(|value| value.to_bits()).collect(),
                cover_bits: cover.iter().map(|value| value.to_bits()).collect(),
                dropped_nodes: dropped_nodes.to_vec(),
            });
            self.repair_parent_snapshots
                .push(self.repair_parent.clone());
        }
    }

    fn enable_local_repair(&mut self) {
        if self.local_repair_enabled {
            return;
        }
        let n = self.active.len();
        self.repair_parent.resize(n, u32::MAX);
        self.repair_region.resize(n, false);
        self.repair_nodes.reserve(n);
        self.repair_frontier.reserve(n);
        self.dropped_nodes.reserve(n);
        self.local_repair_enabled = true;
    }

    fn capacity_bytes(&self) -> usize {
        self.surface.capacity() * std::mem::size_of::<f64>()
            + self.done.capacity() * std::mem::size_of::<bool>()
            + self.heap.capacity_bytes()
            + self.active.capacity() * std::mem::size_of::<bool>()
            + self.phi.capacity() * std::mem::size_of::<f64>()
            + self.active_indices.capacity() * std::mem::size_of::<usize>()
            + self.phi_order.capacity() * std::mem::size_of::<usize>()
            + self.touched.capacity() * std::mem::size_of::<usize>()
            + self.touched_marks.capacity() * std::mem::size_of::<bool>()
            + self.repair_parent.capacity() * std::mem::size_of::<u32>()
            + self.repair_region.capacity() * std::mem::size_of::<bool>()
            + self.repair_nodes.capacity() * std::mem::size_of::<usize>()
            + self.repair_frontier.capacity() * std::mem::size_of::<usize>()
            + self.dropped_nodes.capacity() * std::mem::size_of::<usize>()
    }
}

fn mark_repair_unsafe(
    repair_safe: &mut bool,
    unsafe_cause: &mut Option<UnsafeRepairCause>,
    cause: UnsafeRepairCause,
) {
    *repair_safe = false;
    unsafe_cause.get_or_insert(cause);
}

#[derive(Clone)]
pub struct IceShape {
    pub d: f64,
    pub active: Vec<bool>,
    pub thickness: Vec<f64>,
    pub depth: Vec<f64>,
    pub cover: Vec<f64>,
    touched_indices: Vec<usize>,
    pub volume: f64,
    sparse_reductions: bool,
    pub rate_acc: Vec<f64>,
    pub rate_sm: Vec<f64>,
    pub rate_bm: Vec<f64>,
    // CL only needs the melt vectors after the first fused rate/budget pass.
    scatter_rates_ready: bool,
    // Release CL may omit the accumulation vector after storing its scalar budget.
    acc_rates_ready: bool,
}

impl IceShape {
    fn scaled(&self, factor: f64) -> Self {
        Self {
            d: self.d,
            active: self.active.clone(),
            thickness: self.thickness.iter().map(|&v| v * factor).collect(),
            depth: self.depth.iter().map(|&v| v * factor).collect(),
            cover: self.cover.clone(),
            touched_indices: self.touched_indices.clone(),
            volume: self.volume * factor,
            sparse_reductions: self.sparse_reductions,
            rate_acc: self.rate_acc.clone(),
            rate_sm: self.rate_sm.clone(),
            rate_bm: self.rate_bm.clone(),
            scatter_rates_ready: self.scatter_rates_ready,
            acc_rates_ready: self.acc_rates_ready,
        }
    }

    fn compute_rates_only(&mut self, dom: &LocalDomain) -> u64 {
        self.rate_acc.clear();
        self.rate_sm.clear();
        self.rate_bm.clear();
        self.rate_acc.reserve(dom.nodes.len());
        self.rate_sm.reserve(dom.nodes.len());
        self.rate_bm.reserve(dom.nodes.len());
        let mut covered_rate_calls = 0_u64;
        for i in 0..dom.nodes.len() {
            let cov = self.cover[i];
            let mean_t = if cov > 0.0 { self.depth[i] / cov } else { 0.0 };
            let (acc, sm, bm) = if mean_t == 0.0 {
                (dom.bare_acc[i], dom.bare_sm[i], 0.0)
            } else {
                covered_rate_calls += u64::from(cov > 0.0);
                let fric = dom.frictional.as_ref().map_or(0.0, |v| v[i]);
                let bfs = dom.bed_frozen_snow.as_ref().map(|v| v[i]);
                node_rates_scalar(
                    mean_t,
                    dom.temp_c[i],
                    dom.amp_c[i],
                    dom.precip[i],
                    fric,
                    bfs,
                    dom.ice_contrast,
                )
            };
            self.rate_acc.push(acc);
            self.rate_sm.push(sm);
            self.rate_bm.push(bm);
        }
        self.scatter_rates_ready = true;
        self.acc_rates_ready = true;
        covered_rate_calls
    }

    fn upgrade_rates_and_budget(
        &mut self,
        dom: &LocalDomain,
        keep_acc: bool,
    ) -> (f64, f64, f64, u64, u64) {
        if self.scatter_rates_ready && self.acc_rates_ready {
            let (budgets, skipped) = self.budget_rates_sparse(dom);
            return (budgets.0, budgets.1, budgets.2, 0, skipped);
        }

        self.rate_acc.clear();
        self.rate_sm.clear();
        self.rate_bm.clear();
        if keep_acc {
            self.rate_acc.reserve(dom.nodes.len());
        }
        self.rate_sm.reserve(dom.nodes.len());
        self.rate_bm.reserve(dom.nodes.len());

        let mut acc_cov = NeumaierSum::default();
        let mut acc_bare = NeumaierSum::default();
        let mut sm_cov = NeumaierSum::default();
        let mut sm_bare = NeumaierSum::default();
        let mut bm_cov = NeumaierSum::default();
        let mut covered_rate_calls = 0_u64;
        let mut zero_terms_skipped = 0_u64;
        for i in 0..dom.nodes.len() {
            let cov = self.cover[i];
            let area = dom.area[i];
            let mean_t = if cov > 0.0 { self.depth[i] / cov } else { 0.0 };
            let (acc, sm, bm) = if mean_t == 0.0 {
                (dom.bare_acc[i], dom.bare_sm[i], 0.0)
            } else {
                covered_rate_calls += u64::from(cov > 0.0);
                let fric = dom.frictional.as_ref().map_or(0.0, |v| v[i]);
                let bfs = dom.bed_frozen_snow.as_ref().map(|v| v[i]);
                node_rates_scalar(
                    mean_t,
                    dom.temp_c[i],
                    dom.amp_c[i],
                    dom.precip[i],
                    fric,
                    bfs,
                    dom.ice_contrast,
                )
            };
            if keep_acc {
                self.rate_acc.push(acc);
            }
            self.rate_sm.push(sm);
            self.rate_bm.push(bm);

            let covered = cov * area;
            let acc_term = covered * acc;
            let sm_term = covered * sm;
            let bm_term = covered * bm;
            if self.sparse_reductions {
                zero_terms_skipped += u64::from(add_sparse_term(&mut acc_cov, acc_term));
                zero_terms_skipped += u64::from(add_sparse_term(&mut sm_cov, sm_term));
                zero_terms_skipped += u64::from(add_sparse_term(&mut bm_cov, bm_term));
            } else {
                acc_cov.add(acc_term);
                sm_cov.add(sm_term);
                bm_cov.add(bm_term);
            }
            let acc0 = dom.bare_acc[i];
            let sm0 = dom.bare_sm[i];
            if acc0 - sm0 > 0.0 {
                let bare = (1.0 - cov.min(1.0)) * area;
                let acc_term = bare * acc0;
                let sm_term = bare * sm0;
                if self.sparse_reductions {
                    zero_terms_skipped += u64::from(add_sparse_term(&mut acc_bare, acc_term));
                    zero_terms_skipped += u64::from(add_sparse_term(&mut sm_bare, sm_term));
                } else {
                    acc_bare.add(acc_term);
                    sm_bare.add(sm_term);
                }
            }
        }
        self.scatter_rates_ready = true;
        self.acc_rates_ready = keep_acc;
        (
            acc_cov.finish() + acc_bare.finish(),
            sm_cov.finish() + sm_bare.finish(),
            bm_cov.finish(),
            covered_rate_calls,
            zero_terms_skipped,
        )
    }

    #[cfg(test)]
    pub fn budget_rates(&self, dom: &LocalDomain) -> (f64, f64, f64) {
        debug_assert!(self.acc_rates_ready);
        let mut acc_cov = NeumaierSum::default();
        let mut acc_bare = NeumaierSum::default();
        let mut sm_cov = NeumaierSum::default();
        let mut sm_bare = NeumaierSum::default();
        let mut bm_cov = NeumaierSum::default();
        for i in 0..dom.nodes.len() {
            let cov = self.cover[i];
            let area = dom.area[i];
            let covered = cov * area;
            acc_cov.add(covered * self.rate_acc[i]);
            sm_cov.add(covered * self.rate_sm[i]);
            bm_cov.add(covered * self.rate_bm[i]);
            let acc0 = dom.bare_acc[i];
            let sm0 = dom.bare_sm[i];
            if acc0 - sm0 > 0.0 {
                let bare = (1.0 - cov.min(1.0)) * area;
                acc_bare.add(bare * acc0);
                sm_bare.add(bare * sm0);
            }
        }
        (
            acc_cov.finish() + acc_bare.finish(),
            sm_cov.finish() + sm_bare.finish(),
            bm_cov.finish(),
        )
    }

    fn budget_rates_sparse(&self, dom: &LocalDomain) -> ((f64, f64, f64), u64) {
        debug_assert!(self.acc_rates_ready);
        let mut acc_cov = NeumaierSum::default();
        let mut acc_bare = NeumaierSum::default();
        let mut sm_cov = NeumaierSum::default();
        let mut sm_bare = NeumaierSum::default();
        let mut bm_cov = NeumaierSum::default();
        let mut zero_terms_skipped = 0_u64;
        for i in 0..dom.nodes.len() {
            let cov = self.cover[i];
            let area = dom.area[i];
            let covered = cov * area;
            let acc_term = covered * self.rate_acc[i];
            let sm_term = covered * self.rate_sm[i];
            let bm_term = covered * self.rate_bm[i];
            if self.sparse_reductions {
                zero_terms_skipped += u64::from(add_sparse_term(&mut acc_cov, acc_term));
                zero_terms_skipped += u64::from(add_sparse_term(&mut sm_cov, sm_term));
                zero_terms_skipped += u64::from(add_sparse_term(&mut bm_cov, bm_term));
            } else {
                acc_cov.add(acc_term);
                sm_cov.add(sm_term);
                bm_cov.add(bm_term);
            }
            let acc0 = dom.bare_acc[i];
            let sm0 = dom.bare_sm[i];
            if acc0 - sm0 > 0.0 {
                let bare = (1.0 - cov.min(1.0)) * area;
                let acc_term = bare * acc0;
                let sm_term = bare * sm0;
                if self.sparse_reductions {
                    zero_terms_skipped += u64::from(add_sparse_term(&mut acc_bare, acc_term));
                    zero_terms_skipped += u64::from(add_sparse_term(&mut sm_bare, sm_term));
                } else {
                    acc_bare.add(acc_term);
                    sm_bare.add(sm_term);
                }
            }
        }
        (
            (
                acc_cov.finish() + acc_bare.finish(),
                sm_cov.finish() + sm_bare.finish(),
                bm_cov.finish(),
            ),
            zero_terms_skipped,
        )
    }
}

#[inline]
fn upwind(s_up: f64, b_up: f64, b_i: f64, c_i: f64, step_m: f64) -> f64 {
    let x = (2.0 * s_up - b_i - b_up).max(0.0);
    let s = 0.5 * ((b_i + b_up) + (x * x + 8.0 * c_i * step_m).sqrt());
    s.max(b_i)
}

#[inline]
fn is_causal_candidate(candidate: f64, upstream: f64) -> bool {
    candidate.is_finite() && candidate >= upstream
}

#[inline]
fn equal_finite_values_have_different_bits(a: f64, b: f64) -> bool {
    a.is_finite() && b.is_finite() && a == b && a.to_bits() != b.to_bits()
}

fn is_alternative_witness(candidate: f64, retained: f64) -> bool {
    candidate.is_finite() && retained.is_finite() && candidate.to_bits() == retained.to_bits()
}

#[inline]
fn certify_repair_edge(candidate: f64, upstream: f64, repair_safe: &mut bool) -> bool {
    if !is_causal_candidate(candidate, upstream) {
        *repair_safe = false;
        false
    } else {
        true
    }
}

#[inline]
fn margin_point(
    dom: &LocalDomain,
    i: usize,
    e: usize,
    j: i32,
    phi: &[f64],
    sea_level: f64,
    d: f64,
) -> (f64, f64, f64) {
    // The neighbour's own phi, or for a wall edge (j < 0, leading out of the domain) one
    // edge length past this node's; the margin can reach only halfway along a wall edge.
    // Derived here rather than stored per edge, which kept the domain build smaller (#1100).
    let (nbr_phi, cap) = if j >= 0 {
        (dom.phi[j as usize], 1.0)
    } else {
        (dom.phi[i] + dom.length[e], 0.5)
    };
    let mut t = if j >= 0 && phi[j as usize] <= d {
        0.5
    } else if nbr_phi > phi[i] {
        (d - phi[i]) / (nbr_phi - phi[i])
    } else {
        1.0
    };
    if t < 0.0 {
        t = 0.0;
    }
    if t > cap {
        t = cap;
    }
    let b_m = dom.bed[i] + t * (dom.nbr_bed[e] - dom.bed[i]);
    let wet = dom.nbr_ocean[e] || dom.ocean[i];
    let h_m = if wet {
        FLOTATION_RATIO * (sea_level - b_m).max(0.0)
    } else {
        0.0
    };
    (t, b_m, h_m)
}

#[inline]
fn segment_mean(h0: f64, h1: f64) -> f64 {
    let a = h0 * h0;
    let b = h1 * h1;
    if (b - a).abs() <= 1e-9 * (a + b) || a + b == 0.0 {
        0.5 * (h0 + h1)
    } else {
        (2.0 / 3.0) * (b * b.sqrt() - a * a.sqrt()) / (b - a)
    }
}

/// Fills `scratch.surface` in-place and returns `(depth, cover)`.
fn plastic_sweep<const AUDIT: bool>(
    dom: &LocalDomain,
    sea_level: f64,
    d: f64,
    max_thickness: f64,
    scratch: &mut SweepScratch,
    depth: &mut Vec<f64>,
    cover: &mut Vec<f64>,
    local_repair: bool,
) -> bool {
    let n = dom.nodes.len();
    let phi = &scratch.phi;
    let active = &scratch.active;
    macro_rules! for_active_node {
        ($node:ident, $body:block) => {
            if scratch.sparse_active {
                for position in 0..scratch.active_indices.len() {
                    let $node = scratch.active_indices[position];
                    $body
                }
            } else {
                for $node in 0..n {
                    if !active[$node] {
                        continue;
                    }
                    $body
                }
            }
        };
    }
    let reset_start = scratch.profile.as_ref().map(|_| std::time::Instant::now());
    scratch.repair_region_overflowed = false;
    if !local_repair {
        scratch.repair_safe = true;
        scratch.repair_unsafe_cause = None;
    }
    if local_repair {
        for position in 0..scratch.repair_nodes.len() {
            let i = scratch.repair_nodes[position];
            if scratch.done[i] {
                if let Some(profile) = &mut scratch.profile {
                    profile.repair_invalidated_settled_nodes += 1;
                }
            }
            scratch.surface[i] = f64::INFINITY;
            scratch.done[i] = false;
            scratch.repair_parent[i] = u32::MAX;
        }
    } else if scratch.sparse_active {
        for position in 0..scratch.active_indices.len() {
            let i = scratch.active_indices[position];
            scratch.surface[i] = f64::INFINITY;
            scratch.done[i] = false;
            if scratch.local_repair_enabled {
                scratch.repair_parent[i] = u32::MAX;
            }
        }
    } else {
        scratch.surface.fill(f64::INFINITY);
        scratch.done.fill(false);
        if scratch.local_repair_enabled {
            scratch.repair_parent.fill(u32::MAX);
        }
    }
    scratch.heap.reset();
    if let (Some(profile), Some(start)) = (&mut scratch.profile, reset_start) {
        profile.scratch_reset_ns += start.elapsed().as_nanos();
    }
    let heap_start = scratch.profile.as_ref().map(|_| std::time::Instant::now());
    let seed_start = scratch.profile.as_ref().map(|_| std::time::Instant::now());

    macro_rules! for_sweep_node {
        ($node:ident, $body:block) => {
            if local_repair {
                let mut position = 0;
                while position < scratch.repair_nodes.len() {
                    let $node = scratch.repair_nodes[position];
                    $body
                    position += 1;
                }
            } else {
                for_active_node!($node, $body)
            }
        };
    }

    for_sweep_node!(i, {
        let mut best = f64::INFINITY;
        let mut best_parent = u32::MAX;
        let start = dom.indptr[i] as usize;
        let end = dom.indptr[i + 1] as usize;
        for e in start..end {
            if let Some(profile) = &mut scratch.profile {
                profile.seed_edge_visits += 1;
            }
            let j = dom.nbr[e];
            if j >= 0 && active[j as usize] {
                let ju = j as usize;
                if !local_repair || scratch.repair_region[ju] {
                    continue;
                }
                let source = scratch.surface[ju];
                if !scratch.done[ju] || !source.is_finite() {
                    mark_repair_unsafe(
                        &mut scratch.repair_safe,
                        &mut scratch.repair_unsafe_cause,
                        UnsafeRepairCause::MissingSettledSource,
                    );
                    return false;
                }
                let candidate = upwind(source, dom.bed[ju], dom.bed[i], dom.c[i], dom.length[e]);
                if !candidate.is_finite() {
                    mark_repair_unsafe(
                        &mut scratch.repair_safe,
                        &mut scratch.repair_unsafe_cause,
                        UnsafeRepairCause::NonfiniteCandidate,
                    );
                    return false;
                }
                if !is_causal_candidate(candidate, source) {
                    if candidate.is_finite() && candidate < source {
                        if let Some(profile) = &mut scratch.profile {
                            profile.repair_causal_failures += 1;
                        }
                    }
                    mark_repair_unsafe(
                        &mut scratch.repair_safe,
                        &mut scratch.repair_unsafe_cause,
                        UnsafeRepairCause::NoncausalCandidate,
                    );
                    return false;
                }
                if equal_finite_values_have_different_bits(candidate, best) {
                    mark_repair_unsafe(
                        &mut scratch.repair_safe,
                        &mut scratch.repair_unsafe_cause,
                        UnsafeRepairCause::SignedZeroTie,
                    );
                    return false;
                }
                if candidate < best {
                    best = candidate;
                    best_parent = ju as u32;
                }
                continue;
            }
            if let Some(profile) = &mut scratch.profile {
                profile.boundary_receiver_edges += 1;
            }
            let (t, b_m, h_m) = margin_point(dom, i, e, j, phi, sea_level, d);
            let margin_surface = b_m + h_m;
            let step_m = t * dom.length[e];
            let margin_nonfinite = !t.is_finite()
                || !b_m.is_finite()
                || !h_m.is_finite()
                || !margin_surface.is_finite()
                || !step_m.is_finite();
            if local_repair && step_m.is_finite() && step_m <= 0.0 {
                if let Some(profile) = &mut scratch.profile {
                    profile.repair_nonpositive_step_observations += 1;
                }
            }
            if scratch.local_repair_enabled && margin_nonfinite {
                mark_repair_unsafe(
                    &mut scratch.repair_safe,
                    &mut scratch.repair_unsafe_cause,
                    UnsafeRepairCause::NonfiniteMargin,
                );
                if local_repair {
                    return false;
                }
            }
            let cand = upwind(margin_surface, b_m, dom.bed[i], dom.c[i], step_m);
            if !cand.is_finite() {
                mark_repair_unsafe(
                    &mut scratch.repair_safe,
                    &mut scratch.repair_unsafe_cause,
                    UnsafeRepairCause::NonfiniteCandidate,
                );
                if local_repair {
                    return false;
                }
            }
            if scratch.local_repair_enabled && !is_causal_candidate(cand, margin_surface) {
                if cand.is_finite() && cand < margin_surface {
                    if let Some(profile) = &mut scratch.profile {
                        profile.repair_causal_failures += 1;
                    }
                }
                mark_repair_unsafe(
                    &mut scratch.repair_safe,
                    &mut scratch.repair_unsafe_cause,
                    UnsafeRepairCause::NoncausalCandidate,
                );
                if local_repair {
                    return false;
                }
            }
            if local_repair && equal_finite_values_have_different_bits(cand, best) {
                mark_repair_unsafe(
                    &mut scratch.repair_safe,
                    &mut scratch.repair_unsafe_cause,
                    UnsafeRepairCause::SignedZeroTie,
                );
                return false;
            }
            if cand < best {
                best = cand;
                best_parent = u32::MAX;
            }
        }
        if best < f64::INFINITY {
            if let Some(profile) = &mut scratch.profile {
                profile.seed_ring_nodes += 1;
            }
            scratch.surface[i] = best;
            if scratch.local_repair_enabled {
                scratch.repair_parent[i] = best_parent;
            }
            scratch.heap.push_or_decrease(i as u32, &scratch.surface);
        }
    });

    if let (Some(profile), Some(start)) = (&mut scratch.profile, seed_start) {
        profile.seed_ns += start.elapsed().as_nanos();
    }
    let propagation_start = scratch.profile.as_ref().map(|_| std::time::Instant::now());
    let mut prior_popped = None;
    while let Some(i_u32) = scratch.heap.pop(&scratch.surface) {
        let i = i_u32 as usize;
        scratch.done[i] = true;
        let s = scratch.surface[i];
        if AUDIT {
            if let Some(profile) = &mut scratch.profile {
                profile.heap_pops += 1;
                if prior_popped == Some(s) {
                    profile.equal_pops += 1;
                }
                prior_popped = Some(s);
            }
        }
        let start = dom.indptr[i] as usize;
        let end = dom.indptr[i + 1] as usize;
        for e in start..end {
            if let Some(profile) = &mut scratch.profile {
                profile.propagation_edge_visits += 1;
            }
            let j_raw = dom.nbr[e];
            if j_raw < 0 {
                continue;
            }
            let j = j_raw as usize;
            if !active[j] {
                continue;
            }
            if !scratch.local_repair_enabled && scratch.done[j] {
                continue;
            }
            let candidate = upwind(s, dom.bed[i], dom.bed[j], dom.c[j], dom.length[e]);
            if scratch.local_repair_enabled && !candidate.is_finite() {
                mark_repair_unsafe(
                    &mut scratch.repair_safe,
                    &mut scratch.repair_unsafe_cause,
                    UnsafeRepairCause::NonfiniteCandidate,
                );
                if local_repair {
                    return false;
                }
            } else if scratch.local_repair_enabled
                && !certify_repair_edge(candidate, s, &mut scratch.repair_safe)
            {
                mark_repair_unsafe(
                    &mut scratch.repair_safe,
                    &mut scratch.repair_unsafe_cause,
                    UnsafeRepairCause::NoncausalCandidate,
                );
                if candidate.is_finite() && candidate < s {
                    if let Some(profile) = &mut scratch.profile {
                        profile.repair_causal_failures += 1;
                    }
                }
                if local_repair {
                    return false;
                }
            }
            if local_repair && !scratch.repair_region[j] {
                if let Some(profile) = &mut scratch.profile {
                    profile.repair_boundary_checks += 1;
                }
            }
            if local_repair
                && equal_finite_values_have_different_bits(candidate, scratch.surface[j])
            {
                mark_repair_unsafe(
                    &mut scratch.repair_safe,
                    &mut scratch.repair_unsafe_cause,
                    UnsafeRepairCause::SignedZeroTie,
                );
                return false;
            }
            if local_repair && !scratch.repair_region[j] {
                if candidate < scratch.surface[j] {
                    if scratch
                        .repair_nodes
                        .len()
                        .saturating_add(1)
                        .saturating_mul(4)
                        > dom.nodes.len().saturating_mul(3)
                    {
                        scratch.repair_region_overflowed = true;
                        return false;
                    }
                    if let Some(profile) = &mut scratch.profile {
                        profile.repair_outside_improvements += 1;
                        profile.repair_exterior_reopened_nodes += u64::from(scratch.done[j]);
                    }
                    scratch.repair_region[j] = true;
                    scratch.repair_nodes.push(j);
                    scratch.done[j] = false;
                    scratch.surface[j] = candidate;
                    scratch.repair_parent[j] = i as u32;
                    scratch.heap.push_or_decrease(j as u32, &scratch.surface);
                    continue;
                }
                if scratch.done[j] && is_alternative_witness(candidate, scratch.surface[j]) {
                    if let Some(profile) = &mut scratch.profile {
                        profile.repair_alternative_witnesses += 1;
                    }
                    // A zero-valued witness can reorder equal-valued heap pops
                    // whose downstream candidates differ only in the sign of
                    // zero. The local region cannot certify that order.
                    if candidate == 0.0 {
                        mark_repair_unsafe(
                            &mut scratch.repair_safe,
                            &mut scratch.repair_unsafe_cause,
                            UnsafeRepairCause::SignedZeroTie,
                        );
                        return false;
                    }
                }
                continue;
            }
            if scratch.done[j] {
                if scratch.local_repair_enabled && candidate < scratch.surface[j] {
                    mark_repair_unsafe(
                        &mut scratch.repair_safe,
                        &mut scratch.repair_unsafe_cause,
                        UnsafeRepairCause::SettledImprovement,
                    );
                    if local_repair {
                        return false;
                    }
                }
                continue;
            }
            if !candidate.is_finite() {
                mark_repair_unsafe(
                    &mut scratch.repair_safe,
                    &mut scratch.repair_unsafe_cause,
                    UnsafeRepairCause::NonfiniteCandidate,
                );
                if local_repair {
                    return false;
                }
            } else if !is_causal_candidate(candidate, s) {
                mark_repair_unsafe(
                    &mut scratch.repair_safe,
                    &mut scratch.repair_unsafe_cause,
                    UnsafeRepairCause::NoncausalCandidate,
                );
                if local_repair {
                    return false;
                }
            }
            if AUDIT {
                if let Some(profile) = &mut scratch.profile {
                    profile.noncausal_candidates += u64::from(candidate < s);
                    profile.nonfinite_candidates += u64::from(!candidate.is_finite());
                    profile.equal_updates +=
                        u64::from(candidate.is_finite() && candidate == scratch.surface[j]);
                }
            }
            if candidate < scratch.surface[j] {
                scratch.surface[j] = candidate;
                if scratch.local_repair_enabled {
                    scratch.repair_parent[j] = i as u32;
                }
                scratch.heap.push_or_decrease(j as u32, &scratch.surface);
            }
        }
    }

    if let (Some(profile), Some(start)) = (&mut scratch.profile, propagation_start) {
        profile.propagation_ns += start.elapsed().as_nanos();
    }
    let scratch_growth_bytes = scratch.profile.as_ref().map(|_| {
        scratch
            .capacity_bytes()
            .saturating_sub(scratch.initial_capacity_bytes) as u64
    });
    if let (Some(profile), Some(start)) = (&mut scratch.profile, heap_start) {
        profile.peak_scratch_growth_bytes = profile
            .peak_scratch_growth_bytes
            .max(scratch_growth_bytes.unwrap());
        if profile.later_pass {
            profile.later_heap_ns += start.elapsed().as_nanos();
        } else {
            profile.first_heap_ns += start.elapsed().as_nanos();
        }
    }
    // Inspect settled-to-settled edges too: the ordinary heap skips them, but a repair
    // certificate cannot assume that skipped floating-point updates are causal (#1303).
    let shadow_start = if AUDIT {
        scratch.profile.as_ref().map(|_| std::time::Instant::now())
    } else {
        None
    };
    if AUDIT {
        if let Some(profile) = &mut scratch.profile {
            for i in 0..n {
                if !active[i] || !scratch.done[i] {
                    continue;
                }
                for e in dom.indptr[i] as usize..dom.indptr[i + 1] as usize {
                    let j = dom.nbr[e];
                    if j < 0 || !active[j as usize] {
                        continue;
                    }
                    let j = j as usize;
                    let candidate = upwind(
                        scratch.surface[i],
                        dom.bed[i],
                        dom.bed[j],
                        dom.c[j],
                        dom.length[e],
                    );
                    profile.shadow_edges += 1;
                    profile.shadow_noncausal += u64::from(candidate < scratch.surface[i]);
                    profile.shadow_nonfinite += u64::from(!candidate.is_finite());
                }
            }
        }
    }
    if let (Some(profile), Some(start)) = (&mut scratch.profile, shadow_start) {
        profile.shadow_ns += start.elapsed().as_nanos();
    }

    #[cfg(test)]
    if scratch.capture_passes {
        let surface = &scratch.surface;
        let active = &scratch.active;
        let done = &scratch.done;
        scratch.raw_surface.clear();
        scratch
            .raw_surface
            .extend(surface.iter().zip(active).enumerate().filter_map(
                |(i, (&value, &is_active))| {
                    is_active.then_some((i, if done[i] { value } else { f64::INFINITY }.to_bits()))
                },
            ));
    }

    let clip_start = scratch.profile.as_ref().map(|_| std::time::Instant::now());
    for_sweep_node!(i, {
        if !scratch.done[i] {
            scratch.surface[i] = dom.bed[i];
        } else {
            let cap = dom.bed[i] + max_thickness;
            if scratch.surface[i] > cap {
                if scratch.local_repair_enabled {
                    if let Some(profile) = &mut scratch.profile {
                        profile.repair_depth_clipped_nodes += 1;
                    }
                }
                mark_repair_unsafe(
                    &mut scratch.repair_safe,
                    &mut scratch.repair_unsafe_cause,
                    UnsafeRepairCause::DepthClip,
                );
                scratch.surface[i] = cap;
            }
        }
    });
    if let (Some(profile), Some(start)) = (&mut scratch.profile, clip_start) {
        profile.clip_ns += start.elapsed().as_nanos();
    }

    let integration_start = scratch.profile.as_ref().map(|_| std::time::Instant::now());
    depth.resize(n, 0.0);
    cover.resize(n, 0.0);
    if scratch.sparse_active {
        for position in 0..scratch.touched.len() {
            let i = scratch.touched[position];
            depth[i] = 0.0;
            cover[i] = 0.0;
            scratch.touched_marks[i] = false;
        }
    } else {
        for position in 0..scratch.touched.len() {
            scratch.touched_marks[scratch.touched[position]] = false;
        }
        depth.fill(0.0);
        cover.fill(0.0);
    }
    scratch.touched.clear();
    for_active_node!(i, {
        if scratch.sparse_active && !scratch.touched_marks[i] {
            scratch.touched_marks[i] = true;
            scratch.touched.push(i);
        }
        let h_i = (scratch.surface[i] - dom.bed[i]).max(0.0);
        let start = dom.indptr[i] as usize;
        let end = dom.indptr[i + 1] as usize;
        let deg_usize = end - start;
        if deg_usize == 0 {
            depth[i] += h_i;
            cover[i] += 1.0;
            continue;
        }
        let degree = deg_usize as f64;
        for e in start..end {
            if let Some(profile) = &mut scratch.profile {
                profile.integration_edge_visits += 1;
            }
            let j = dom.nbr[e];
            if j >= 0 && active[j as usize] {
                let ju = j as usize;
                let h_j = (scratch.surface[ju] - dom.bed[ju]).max(0.0);
                depth[i] += segment_mean(h_i, (0.5 * (h_i * h_i + h_j * h_j)).sqrt()) / degree;
                cover[i] += 1.0 / degree;
                continue;
            }
            let (t, _, h_m) = margin_point(dom, i, e, j, phi, sea_level, d);
            if t <= 0.5 {
                depth[i] += 2.0 * t * segment_mean(h_i, h_m) / degree;
                cover[i] += 2.0 * t / degree;
                continue;
            }
            let ju = j as usize;
            if scratch.sparse_active && !scratch.touched_marks[ju] {
                scratch.touched_marks[ju] = true;
                scratch.touched.push(ju);
            }
            if let Some(profile) = &mut scratch.profile {
                profile.integration_receiver_updates += 1;
            }
            let h_half = (h_i * h_i + (0.5 / t) * (h_m * h_m - h_i * h_i))
                .max(0.0)
                .sqrt();
            depth[i] += segment_mean(h_i, h_half) / degree;
            cover[i] += 1.0 / degree;
            let degree_j = (dom.indptr[ju + 1] - dom.indptr[ju]) as f64;
            depth[ju] += 2.0 * (t - 0.5) * segment_mean(h_half, h_m) / degree_j;
            cover[ju] += 2.0 * (t - 0.5) / degree_j;
        }
    });
    if scratch.sparse_active {
        scratch.touched.sort_unstable();
    }

    if let (Some(profile), Some(start)) = (&mut scratch.profile, integration_start) {
        profile.integration_ns += start.elapsed().as_nanos();
    }
    true
}

fn repair_graph_supported(dom: &LocalDomain) -> bool {
    for i in 0..dom.nodes.len() {
        if !dom.bed[i].is_finite() || !dom.c[i].is_finite() || !dom.phi[i].is_finite() {
            return false;
        }
        for edge in dom.indptr[i] as usize..dom.indptr[i + 1] as usize {
            let neighbor = dom.nbr[edge];
            let length = dom.length[edge];
            if !length.is_finite() || length <= 0.0 {
                return false;
            }
            if neighbor < 0 {
                continue;
            }
            let j = neighbor as usize;
            let reverse = (dom.indptr[j] as usize..dom.indptr[j + 1] as usize)
                .find(|&candidate| dom.nbr[candidate] == i as i32);
            let Some(reverse) = reverse else {
                return false;
            };
            if dom.length[reverse].to_bits() != length.to_bits() {
                return false;
            }
        }
    }
    true
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum UnsafeRepairCause {
    MissingSettledSource,
    NonfiniteMargin,
    NonfiniteCandidate,
    NoncausalCandidate,
    SettledImprovement,
    SignedZeroTie,
    DepthClip,
    Unclassified,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum RepairFallbackReason {
    UnsafeCertificate(UnsafeRepairCause),
    AuditForced,
    UnsupportedGraph,
    OversizedRegion,
    MidSweepAbort,
}

fn record_repair_fallback(profile: &mut PlasticProfile, reason: RepairFallbackReason) {
    profile.repair_full_fallbacks += 1;
    match reason {
        RepairFallbackReason::UnsafeCertificate(cause) => {
            profile.repair_fallback_unsafe += 1;
            match cause {
                UnsafeRepairCause::MissingSettledSource => {
                    profile.repair_unsafe_missing_source += 1
                }
                UnsafeRepairCause::NonfiniteMargin => profile.repair_unsafe_nonfinite_margin += 1,
                UnsafeRepairCause::NonfiniteCandidate => {
                    profile.repair_unsafe_nonfinite_candidate += 1
                }
                UnsafeRepairCause::NoncausalCandidate => {
                    profile.repair_unsafe_noncausal_candidate += 1
                }
                UnsafeRepairCause::SettledImprovement => {
                    profile.repair_unsafe_settled_improvement += 1
                }
                UnsafeRepairCause::SignedZeroTie => profile.repair_unsafe_signed_zero_tie += 1,
                UnsafeRepairCause::DepthClip => profile.repair_unsafe_depth_clip += 1,
                UnsafeRepairCause::Unclassified => profile.repair_unsafe_unclassified += 1,
            }
        }
        RepairFallbackReason::UnsupportedGraph => profile.repair_fallback_unsupported_graph += 1,
        RepairFallbackReason::AuditForced => profile.repair_fallback_audit_forced += 1,
        RepairFallbackReason::OversizedRegion => profile.repair_fallback_oversized_region += 1,
        RepairFallbackReason::MidSweepAbort => profile.repair_fallback_mid_sweep += 1,
    }
}

fn prepare_repair_region(
    dom: &LocalDomain,
    scratch: &mut SweepScratch,
) -> Result<(), RepairFallbackReason> {
    for &i in &scratch.repair_nodes {
        scratch.repair_region[i] = false;
    }
    scratch.repair_nodes.clear();
    scratch.repair_frontier.clear();

    if scratch.audit_enabled {
        return Err(RepairFallbackReason::AuditForced);
    }
    if !scratch.repair_safe {
        return Err(RepairFallbackReason::UnsafeCertificate(
            scratch
                .repair_unsafe_cause
                .unwrap_or(UnsafeRepairCause::Unclassified),
        ));
    }
    if !scratch.local_repair_enabled || scratch.dropped_nodes.is_empty() {
        return Err(RepairFallbackReason::UnsupportedGraph);
    }
    if scratch.repair_graph_supported.is_none() {
        scratch.repair_graph_supported = Some(repair_graph_supported(dom));
    }
    if scratch.repair_graph_supported == Some(false) {
        return Err(RepairFallbackReason::UnsupportedGraph);
    }

    for &dropped in &scratch.dropped_nodes {
        scratch.repair_frontier.push(dropped);
        for edge in dom.indptr[dropped] as usize..dom.indptr[dropped + 1] as usize {
            let neighbor = dom.nbr[edge];
            if neighbor < 0 {
                continue;
            }
            let j = neighbor as usize;
            if scratch.active[j] && !scratch.repair_region[j] {
                scratch.repair_region[j] = true;
                scratch.repair_nodes.push(j);
                scratch.repair_frontier.push(j);
            }
        }
    }

    let mut cursor = 0;
    while cursor < scratch.repair_frontier.len() {
        let parent = scratch.repair_frontier[cursor];
        cursor += 1;
        for edge in dom.indptr[parent] as usize..dom.indptr[parent + 1] as usize {
            let child = dom.nbr[edge];
            if child < 0 {
                continue;
            }
            let child = child as usize;
            if scratch.active[child]
                && !scratch.repair_region[child]
                && scratch.repair_parent[child] == parent as u32
            {
                scratch.repair_region[child] = true;
                scratch.repair_nodes.push(child);
                scratch.repair_frontier.push(child);
            }
        }
    }

    if scratch.repair_nodes.len().saturating_mul(4) > dom.nodes.len().saturating_mul(3) {
        for &i in &scratch.repair_nodes {
            scratch.repair_region[i] = false;
        }
        scratch.repair_nodes.clear();
        return Err(RepairFallbackReason::OversizedRegion);
    }
    Ok(())
}

fn discard_floating_node(
    node: usize,
    attempt: usize,
    record_drop: bool,
    active: &mut [bool],
    phi: &mut [f64],
    depth: &mut [f64],
    cover: &mut [f64],
    dropped_nodes: &mut Vec<usize>,
) {
    if record_drop {
        dropped_nodes.push(node);
    }
    active[node] = false;
    if attempt < ICE_FLOTATION_PASSES {
        phi[node] = f64::NEG_INFINITY;
    } else {
        depth[node] = 0.0;
        cover[node] = 0.0;
    }
}

fn build_shape(
    dom: &LocalDomain,
    d: f64,
    sea_level_m: f64,
    scratch: &mut SweepScratch,
    reuse: Option<IceShape>,
) -> IceShape {
    let n = dom.nodes.len();
    let mut reuse = reuse.unwrap_or_else(|| IceShape {
        d,
        active: vec![false; n],
        thickness: vec![0.0; n],
        depth: vec![0.0; n],
        cover: vec![0.0; n],
        touched_indices: Vec::new(),
        volume: 0.0,
        sparse_reductions: scratch.sparse_reductions,
        rate_acc: Vec::new(),
        rate_sm: Vec::new(),
        rate_bm: Vec::new(),
        scatter_rates_ready: false,
        acc_rates_ready: false,
    });
    reuse.d = d;
    scratch.phi.copy_from_slice(&dom.phi);
    scratch.sparse_active = prepare_active_indices(dom, d, scratch);
    scratch.sparse_reductions = scratch.sparse_active;
    reuse.sparse_reductions = scratch.sparse_reductions;

    let mut depth = reuse.depth;
    let mut cover = reuse.cover;
    if scratch.sparse_active {
        if reuse.touched_indices.is_empty() {
            depth.fill(0.0);
            cover.fill(0.0);
            reuse.thickness.fill(0.0);
        } else {
            for position in 0..reuse.touched_indices.len() {
                let i = reuse.touched_indices[position];
                depth[i] = 0.0;
                cover[i] = 0.0;
                reuse.thickness[i] = 0.0;
            }
        }
    }
    macro_rules! for_shape_node {
        ($node:ident, $body:block) => {
            if scratch.sparse_active {
                for position in 0..scratch.touched.len() {
                    let $node = scratch.touched[position];
                    $body
                }
            } else {
                for $node in 0..n {
                    $body
                }
            }
        };
    }

    let mut pass_count = 0;
    for attempt in 0..=ICE_FLOTATION_PASSES {
        let first_pass_start = if attempt == 0 && scratch.profile.is_some() {
            Some(std::time::Instant::now())
        } else {
            None
        };
        pass_count += 1;
        if let Some(profile) = &mut scratch.profile {
            profile.later_pass = attempt > 0;
            profile.flotation_passes += 1;
            profile.logical_nodes += n as u64;
            profile.active_nodes += if scratch.sparse_active {
                scratch.active_indices.len() as u64
            } else {
                scratch.active.iter().filter(|&&active| active).count() as u64
            };
        }
        let mut use_local_repair = false;
        let mut initial_repair_region_nodes = 0;
        if attempt > 0 && scratch.local_repair_enabled {
            if let Some(profile) = &mut scratch.profile {
                profile.repair_attempts += 1;
            }
            let prepare_start = scratch.profile.as_ref().map(|_| std::time::Instant::now());
            let prepare_result = prepare_repair_region(dom, scratch);
            if let (Some(profile), Some(start)) = (&mut scratch.profile, prepare_start) {
                profile.repair_prepare_ns += start.elapsed().as_nanos();
            }
            match prepare_result {
                Ok(()) => {
                    use_local_repair = true;
                    initial_repair_region_nodes = scratch.repair_nodes.len();
                }
                Err(reason) => {
                    if let Some(profile) = &mut scratch.profile {
                        record_repair_fallback(profile, reason);
                    }
                }
            }
        }
        let attempt_sweep_start = if attempt > 0 && scratch.local_repair_enabled {
            scratch.profile.as_ref().map(|_| std::time::Instant::now())
        } else {
            None
        };
        let local_sweep_ok = if use_local_repair {
            plastic_sweep::<false>(
                dom,
                sea_level_m,
                d,
                GLACIER_MAX_DEPTH_M,
                scratch,
                &mut depth,
                &mut cover,
                true,
            )
        } else if scratch.profile.is_some() && scratch.audit_enabled {
            plastic_sweep::<true>(
                dom,
                sea_level_m,
                d,
                GLACIER_MAX_DEPTH_M,
                scratch,
                &mut depth,
                &mut cover,
                false,
            )
        } else {
            plastic_sweep::<false>(
                dom,
                sea_level_m,
                d,
                GLACIER_MAX_DEPTH_M,
                scratch,
                &mut depth,
                &mut cover,
                false,
            )
        };
        if let (Some(profile), Some(start)) = (&mut scratch.profile, attempt_sweep_start) {
            let elapsed = start.elapsed().as_nanos();
            if use_local_repair && local_sweep_ok {
                profile.repair_local_sweep_ns += elapsed;
            } else if use_local_repair {
                profile.repair_aborted_sweep_ns += elapsed;
            } else {
                profile.repair_fallback_sweep_ns += elapsed;
            }
        }
        if use_local_repair && !local_sweep_ok {
            if let Some(profile) = &mut scratch.profile {
                let reason = if scratch.repair_region_overflowed {
                    RepairFallbackReason::OversizedRegion
                } else if let Some(cause) = scratch.repair_unsafe_cause {
                    RepairFallbackReason::UnsafeCertificate(cause)
                } else {
                    RepairFallbackReason::MidSweepAbort
                };
                record_repair_fallback(profile, reason);
            }
            let fallback_start = if scratch.profile.is_some() {
                Some(std::time::Instant::now())
            } else {
                None
            };
            if scratch.profile.is_some() && scratch.audit_enabled {
                plastic_sweep::<true>(
                    dom,
                    sea_level_m,
                    d,
                    GLACIER_MAX_DEPTH_M,
                    scratch,
                    &mut depth,
                    &mut cover,
                    false,
                );
            } else {
                plastic_sweep::<false>(
                    dom,
                    sea_level_m,
                    d,
                    GLACIER_MAX_DEPTH_M,
                    scratch,
                    &mut depth,
                    &mut cover,
                    false,
                );
            }
            if let (Some(profile), Some(start)) = (&mut scratch.profile, fallback_start) {
                profile.repair_fallback_sweep_ns += start.elapsed().as_nanos();
            }
        } else if use_local_repair {
            if let Some(profile) = &mut scratch.profile {
                profile.repair_successes += 1;
                profile.repair_invalidated_nodes += initial_repair_region_nodes as u64;
            }
        }
        let flotation_start = scratch.profile.as_ref().map(|_| std::time::Instant::now());
        let mut any_floating = false;
        if scratch.local_repair_enabled {
            scratch.dropped_nodes.clear();
        }
        #[cfg(test)]
        let sweep_active = scratch.capture_passes.then(|| scratch.active.clone());
        #[cfg(test)]
        let sweep_depth = scratch.capture_passes.then(|| depth.clone());
        for_shape_node!(i, {
            if depth[i] > 0.0
                && dom.water_depth[i] > 0.0
                && !is_grounded_scalar(depth[i], dom.bed[i], sea_level_m, dom.ocean[i])
            {
                any_floating = true;
                if let Some(profile) = &mut scratch.profile {
                    profile.floating_nodes += 1;
                }
                discard_floating_node(
                    i,
                    attempt,
                    scratch.local_repair_enabled,
                    &mut scratch.active,
                    &mut scratch.phi,
                    &mut depth,
                    &mut cover,
                    &mut scratch.dropped_nodes,
                );
            }
        });
        if scratch.sparse_active {
            scratch.active_indices.retain(|&i| scratch.active[i]);
        }
        if let (Some(profile), Some(start)) = (&mut scratch.profile, flotation_start) {
            profile.flotation_check_ns += start.elapsed().as_nanos();
        }
        #[cfg(test)]
        if scratch.capture_passes {
            let dropped_nodes = scratch.dropped_nodes.clone();
            scratch.record_pass_snapshot(
                attempt,
                &depth,
                &cover,
                &dropped_nodes,
                sweep_active
                    .as_deref()
                    .expect("snapshot captures sweep membership"),
                sweep_depth
                    .as_deref()
                    .expect("snapshot captures pre-flotation depth"),
            );
        }
        if let (Some(profile), Some(start)) = (&mut scratch.profile, first_pass_start) {
            let elapsed = start.elapsed().as_nanos();
            if any_floating {
                profile.first_pass_floating_trials += 1;
                profile.first_pass_floating_ns += elapsed;
            } else {
                profile.first_pass_nonfloating_trials += 1;
                profile.first_pass_nonfloating_ns += elapsed;
            }
        }
        if !any_floating {
            break;
        }
    }

    if let Some(profile) = &mut scratch.profile {
        profile.flotation_attempt_histogram[pass_count - 1] += 1;
    }

    let copy_start = scratch.profile.as_ref().map(|_| std::time::Instant::now());
    reuse.active.resize(n, false);
    reuse.active.copy_from_slice(&scratch.active);
    let active = reuse.active;
    if let (Some(profile), Some(start)) = (&mut scratch.profile, copy_start) {
        profile.copy_ns += start.elapsed().as_nanos();
    }
    let allocation_start = scratch.profile.as_ref().map(|_| std::time::Instant::now());
    let mut thickness = reuse.thickness;
    thickness.resize(n, 0.0);
    let mut rate_acc = reuse.rate_acc;
    let mut rate_sm = reuse.rate_sm;
    let mut rate_bm = reuse.rate_bm;
    rate_acc.clear();
    rate_sm.clear();
    rate_bm.clear();
    if let (Some(profile), Some(start)) = (&mut scratch.profile, allocation_start) {
        profile.allocation_ns += start.elapsed().as_nanos();
    }

    for_shape_node!(i, {
        let holds = active[i] || (cover[i] > 0.0 && scratch.phi[i] > f64::NEG_INFINITY);
        if !holds {
            depth[i] = 0.0;
            cover[i] = 0.0;
        }
        let cov_i = cover[i];
        let mean_t = if cov_i > 0.0 { depth[i] / cov_i } else { 0.0 };
        thickness[i] = if active[i] {
            clip_min(scratch.surface[i] - dom.bed[i], 0.0)
        } else {
            mean_t
        };
    });
    let volume_start = scratch.profile.as_ref().map(|_| std::time::Instant::now());
    let (volume, zero_volume_terms_skipped, sparse_fallback) = if scratch.sparse_active {
        debug_assert!(
            depth
                .iter()
                .zip(&scratch.touched_marks)
                .all(|(&value, &touched)| touched || value == 0.0),
            "sparse volume indices must cover every nonzero depth entry"
        );
        compensated_dot_sparse_checked_rhs(&scratch.touched, &depth, &dom.area, dom.area_is_finite)
    } else {
        (compensated_dot(&depth, &dom.area), 0, false)
    };
    if let Some(profile) = &mut scratch.profile {
        profile.zero_volume_terms_skipped += zero_volume_terms_skipped;
        profile.sparse_reduction_fallbacks += u64::from(sparse_fallback);
    }
    if let (Some(profile), Some(start)) = (&mut scratch.profile, volume_start) {
        profile.volume_reduction_ns += start.elapsed().as_nanos();
    }

    let mut touched_indices = std::mem::take(&mut reuse.touched_indices);
    touched_indices.clear();
    if scratch.sparse_active {
        touched_indices.extend_from_slice(&scratch.touched);
    }
    IceShape {
        d,
        active,
        thickness,
        depth,
        cover,
        touched_indices,
        volume,
        sparse_reductions: scratch.sparse_reductions,
        rate_acc,
        rate_sm,
        rate_bm,
        scatter_rates_ready: false,
        acc_rates_ready: false,
    }
}

fn prepare_active_indices(dom: &LocalDomain, d: f64, scratch: &mut SweepScratch) -> bool {
    let build_start = scratch.profile.as_ref().map(|_| std::time::Instant::now());
    let n = dom.nodes.len();
    let active_count = if scratch.sparse_geometry {
        if scratch.phi_order_ready {
            if scratch.phi_order_finite {
                scratch.phi_order.partition_point(|&i| dom.phi[i] <= d)
            } else {
                set_dense_active(dom, d, scratch);
                record_active_selection(scratch, build_start, false);
                return false;
            }
        } else {
            scratch.phi_order_finite = dom.phi.iter().all(|phi| phi.is_finite());
            if !scratch.phi_order_finite {
                scratch.phi_order_ready = true;
                set_dense_active(dom, d, scratch);
                record_active_selection(scratch, build_start, false);
                return false;
            }
            let active_count = dom.phi.iter().filter(|&&phi| phi <= d).count();
            if !is_sparse_density(active_count, n, scratch.sparse_density_threshold) {
                set_dense_active(dom, d, scratch);
                record_active_selection(scratch, build_start, false);
                return false;
            }
            scratch.phi_order.extend(0..n);
            scratch
                .phi_order
                .sort_unstable_by(|&left, &right| dom.phi[left].total_cmp(&dom.phi[right]));
            scratch.phi_order_ready = true;
            active_count
        }
    } else {
        set_dense_active(dom, d, scratch);
        record_active_selection(scratch, build_start, false);
        return false;
    };

    let sparse = is_sparse_density(active_count, n, scratch.sparse_density_threshold);
    if !sparse {
        set_dense_active(dom, d, scratch);
        record_active_selection(scratch, build_start, false);
        return false;
    }

    if scratch.sparse_active {
        for position in 0..scratch.active_indices.len() {
            scratch.active[scratch.active_indices[position]] = false;
        }
    } else {
        scratch.active.fill(false);
    }
    scratch.active_indices.clear();
    scratch
        .active_indices
        .extend_from_slice(&scratch.phi_order[..active_count]);
    scratch.active_indices.sort_unstable();
    for position in 0..scratch.active_indices.len() {
        scratch.active[scratch.active_indices[position]] = true;
    }
    scratch.sparse_active = true;
    record_active_selection(scratch, build_start, true);
    true
}

fn is_sparse_density(active_count: usize, node_count: usize, threshold: f64) -> bool {
    (active_count as f64) < node_count as f64 * threshold
}

fn sparse_density_threshold() -> f64 {
    const DEFAULT: f64 = 0.75;
    static THRESHOLD: OnceLock<f64> = OnceLock::new();
    *THRESHOLD.get_or_init(|| {
        std::env::var("MANTLE_BLOOM_ICE_SPARSE_THRESHOLD")
            .ok()
            .and_then(|value| value.parse::<f64>().ok())
            .filter(|value| value.is_finite() && (0.0..=1.0).contains(value))
            .unwrap_or(DEFAULT)
    })
}

fn set_dense_active(dom: &LocalDomain, d: f64, scratch: &mut SweepScratch) {
    scratch.sparse_active = false;
    scratch.active_indices.clear();
    for i in 0..dom.nodes.len() {
        scratch.active[i] = dom.phi[i] <= d;
    }
}

fn record_active_selection(
    scratch: &mut SweepScratch,
    build_start: Option<std::time::Instant>,
    sparse: bool,
) {
    if let (Some(profile), Some(start)) = (&mut scratch.profile, build_start) {
        profile.active_index_build_ns += start.elapsed().as_nanos();
        if sparse {
            profile.sparse_active_indices += 1;
            profile.sparse_active_nodes += scratch.active_indices.len() as u64;
        } else {
            profile.dense_active_indices += 1;
        }
    }
}

enum DomainAccess<'a> {
    Shared(&'a LocalDomain),
    Mutable(&'a mut LocalDomain),
}

impl DomainAccess<'_> {
    fn as_ref(&self) -> &LocalDomain {
        match self {
            Self::Shared(dom) => dom,
            Self::Mutable(dom) => dom,
        }
    }
}

struct ShapeCache<'a> {
    dom: DomainAccess<'a>,
    expansion_source: Option<&'a DomainExpansionSource<'a>>,
    sea_level_m: f64,
    lazy_rates: bool,
    keep_acc: bool,
    speculative_probes: bool,
    speculation_allowed: bool,
    speculative_keys: HashSet<u64>,
    speculative_consumed_keys: HashSet<u64>,
    scratch: SweepScratch,
    // Scalar trial results outlive their geometry; committed endpoint shapes do not.
    scalars: HashMap<u64, TrialScalar>,
    endpoints: [Option<(u64, IceShape)>; 2],
    working: Option<(u64, IceShape)>,
    retained_shape_capacity_bytes: u64,
    // Original phase, rate-loop cost and whether a budget was ever requested (#1303).
    records: Option<HashMap<u64, (usize, u128, bool, u64)>>,
}

#[derive(Clone, Copy, Default)]
struct TrialScalar {
    volume: f64,
    budgets: Option<(f64, f64, f64)>,
    #[cfg(test)]
    repair_successes: u64,
}

impl<'a> ShapeCache<'a> {
    fn domain(&self) -> &LocalDomain {
        self.dom.as_ref()
    }

    #[cfg(test)]
    fn new(
        dom: &'a LocalDomain,
        sea_level_m: f64,
        probe: bool,
        lazy_rates: bool,
        keep_acc: bool,
    ) -> Self {
        Self::new_with_domain(
            DomainAccess::Shared(dom),
            None,
            sea_level_m,
            probe,
            lazy_rates,
            keep_acc,
        )
    }

    fn new_with_domain(
        dom: DomainAccess<'a>,
        expansion_source: Option<&'a DomainExpansionSource<'a>>,
        sea_level_m: f64,
        probe: bool,
        lazy_rates: bool,
        keep_acc: bool,
    ) -> Self {
        let setup_start = probe.then(std::time::Instant::now);
        let mut scratch = SweepScratch::new(dom.as_ref().nodes.len());
        scratch.profile = probe.then(PlasticProfile::default);
        // Keep the expensive settled-edge shadow traversal separately selectable so
        // timing profiles can measure production work without audit overhead (#1303).
        scratch.audit_enabled = probe
            && std::env::var("MANTLE_BLOOM_ICE_AUDIT")
                .map(|value| value != "0")
                .unwrap_or(true);
        let mut cache = Self {
            dom,
            expansion_source,
            sea_level_m,
            lazy_rates,
            keep_acc,
            speculative_probes: false,
            speculation_allowed: false,
            speculative_keys: HashSet::new(),
            speculative_consumed_keys: HashSet::new(),
            scratch,
            scalars: HashMap::with_capacity(48),
            endpoints: [None, None],
            working: None,
            retained_shape_capacity_bytes: 0,
            records: probe.then(HashMap::new),
        };
        if let (Some(profile), Some(start)) = (&mut cache.scratch.profile, setup_start) {
            profile.cache_setup_ns += start.elapsed().as_nanos();
        }
        if let (Some(profile), Some(source)) = (&mut cache.scratch.profile, cache.expansion_source)
        {
            let _ = source;
            profile.band_initial_deferred_edges = cache
                .dom
                .as_ref()
                .nbr
                .len()
                .saturating_sub(cache.dom.as_ref().materialized_edge_payloads)
                as u64;
        }
        cache
    }

    fn ensure_materialized(&mut self, d: f64) {
        let Some(source) = self.expansion_source else {
            return;
        };
        let domain_max = self.domain().phi_max;
        let force_full = !d.is_finite() || d >= domain_max || self.scratch.local_repair_enabled;
        let extent = if force_full { f64::INFINITY } else { d };
        let started = self
            .scratch
            .profile
            .as_ref()
            .map(|_| std::time::Instant::now());
        let (rows, edges) = match &mut self.dom {
            DomainAccess::Mutable(dom) => dom.materialize_through(extent, source),
            DomainAccess::Shared(_) => (0, 0),
        };
        if let Some(profile) = &mut self.scratch.profile {
            profile.band_materialization_requests += 1;
            profile.band_materialized_rows += rows as u64;
            profile.band_materialized_edges += edges as u64;
            profile.band_full_fallbacks += u64::from(force_full && rows > 0);
            if let Some(start) = started {
                profile.band_materialization_ns += start.elapsed().as_nanos();
            }
        }
    }

    fn shape(&mut self, d: f64) -> &IceShape {
        self.shape_mut(d)
    }

    fn shape_mut(&mut self, d: f64) -> &mut IceShape {
        let key = d.to_bits();
        if let Some(slot) = self.endpoints.iter().position(|entry| {
            entry
                .as_ref()
                .is_some_and(|(cached_key, _)| *cached_key == key)
        }) {
            return &mut self.endpoints[slot]
                .as_mut()
                .expect("endpoint key was found")
                .1;
        }
        if self
            .working
            .as_ref()
            .is_some_and(|(cached_key, _)| *cached_key == key)
        {
            return &mut self.working.as_mut().expect("working key was found").1;
        }
        if self.scalars.contains_key(&key) {
            if let Some(profile) = &mut self.scratch.profile {
                profile.scalar_geometry_rebuilds += 1;
                profile.scalar_geometry_rebuilds_by_phase[profile.phase] += 1;
                if self.speculative_consumed_keys.remove(&key) {
                    profile.speculative_consumed_rebuilt += 1;
                }
            }
        }
        let start = self
            .scratch
            .profile
            .as_ref()
            .map(|_| std::time::Instant::now());
        let prior_rate_ns = self
            .scratch
            .profile
            .as_ref()
            .map_or(0, |profile| profile.rate_loop_ns);
        #[cfg(test)]
        let prior_repair_successes = self
            .scratch
            .profile
            .as_ref()
            .map_or(0, |profile| profile.repair_successes);
        // Recycle the last evicted trial's body-sized arrays when the request misses.
        self.ensure_materialized(d);
        let reusable = self.working.take().map(|(_, shape)| shape);
        let mut s = build_shape(
            self.dom.as_ref(),
            d,
            self.sea_level_m,
            &mut self.scratch,
            reusable,
        );
        #[cfg(test)]
        let trial_repair_successes = self.scratch.profile.as_ref().map_or(0, |profile| {
            profile.repair_successes - prior_repair_successes
        });
        let cached_budget = self
            .scalars
            .get(&key)
            .is_some_and(|scalar| scalar.budgets.is_some());
        if !self.lazy_rates || cached_budget {
            let rate_start = self
                .scratch
                .profile
                .as_ref()
                .map(|_| std::time::Instant::now());
            let node_count = self.domain().nodes.len();
            let covered_rate_calls = s.compute_rates_only(self.dom.as_ref());
            if let (Some(profile), Some(start)) = (&mut self.scratch.profile, rate_start) {
                let elapsed = start.elapsed().as_nanos();
                profile.rate_loop_ns += elapsed;
                profile.rate_ns_by_phase[profile.phase] += elapsed;
                profile.covered_rate_calls += covered_rate_calls;
                profile.bare_rate_calls +=
                    node_count.saturating_sub(covered_rate_calls as usize) as u64;
                if profile.phase < 2 {
                    profile.extent_rate_calls += covered_rate_calls;
                }
            }
        }
        if let (Some(profile), Some(start)) = (&mut self.scratch.profile, start) {
            profile.profiles += 1;
            let ns = start.elapsed().as_nanos();
            profile.shape_ns += ns;
            profile.profiles_by_phase[profile.phase] += 1;
            profile.shape_ns_by_phase[profile.phase] += ns;
            profile.d_max_builds += u64::from(key == profile.d_max_bits);
            if let Some(records) = &mut self.records {
                records.entry(key).or_insert((
                    profile.phase,
                    profile.rate_loop_ns - prior_rate_ns,
                    false,
                    0,
                ));
            }
        }
        let shape_capacity_bytes = shape_capacity_bytes(&s);
        let retention_start = self
            .scratch
            .profile
            .as_ref()
            .map(|_| std::time::Instant::now());
        #[cfg(test)]
        {
            let scalar = self.scalars.entry(key).or_insert(TrialScalar {
                volume: s.volume,
                budgets: None,
                repair_successes: 0,
            });
            scalar.repair_successes = trial_repair_successes;
        }
        #[cfg(not(test))]
        {
            self.scalars.entry(key).or_insert(TrialScalar {
                volume: s.volume,
                budgets: None,
            });
        }
        self.working = Some((key, s));
        if let (Some(profile), Some(start)) = (&mut self.scratch.profile, retention_start) {
            profile.retention_insert_ns += start.elapsed().as_nanos();
        }
        if let Some(profile) = &mut self.scratch.profile {
            profile.peak_working_shape_capacity_bytes = profile
                .peak_working_shape_capacity_bytes
                .max(shape_capacity_bytes as u64);
        }
        &mut self
            .working
            .as_mut()
            .expect("new shape stored in working slot")
            .1
    }

    fn retain(&mut self, d: f64, slot: usize) {
        let key = d.to_bits();
        if self.endpoints[slot]
            .as_ref()
            .is_some_and(|(k, _)| *k == key)
        {
            return;
        }
        if let Some(source) = self
            .endpoints
            .iter()
            .position(|entry| entry.as_ref().is_some_and(|(k, _)| *k == key))
        {
            let replacement = self.endpoints[source].take();
            let displaced = self.endpoints[slot].replace(replacement.expect("located endpoint"));
            // Moving an endpoint into an empty slot must leave the in-flight trial
            // available as scratch for the next miss (#1303).
            if displaced.is_some() {
                self.working = displaced;
            }
            self.refresh_shape_capacity();
            return;
        }
        if self.working.as_ref().is_none_or(|(k, _)| *k != key) {
            let _ = self.shape(d);
        }
        let (retained_key, shape) = self
            .working
            .take()
            .expect("requested shape built in working slot");
        self.working = self.endpoints[slot].replace((retained_key, shape));
        self.refresh_shape_capacity();
    }

    fn refresh_shape_capacity(&mut self) {
        self.retained_shape_capacity_bytes = self
            .endpoints
            .iter()
            .flatten()
            .map(|(_, shape)| shape_capacity_bytes(shape) as u64)
            .sum();
        let working_bytes = self
            .working
            .as_ref()
            .map_or(0, |(_, shape)| shape_capacity_bytes(shape) as u64);
        if let Some(profile) = &mut self.scratch.profile {
            profile.peak_cached_shapes = profile
                .peak_cached_shapes
                .max(self.endpoints.iter().flatten().count() as u64);
            profile.peak_shape_capacity_bytes = profile
                .peak_shape_capacity_bytes
                .max(self.retained_shape_capacity_bytes);
            profile.peak_working_shape_capacity_bytes =
                profile.peak_working_shape_capacity_bytes.max(working_bytes);
        }
    }

    fn volume(&mut self, d: f64) -> f64 {
        let key = d.to_bits();
        if let Some(profile) = &mut self.scratch.profile {
            profile.requests += 1;
            profile.requests_by_phase[profile.phase] += 1;
        }
        if let Some(record) = self.scalars.get(&key) {
            let speculative = self.speculative_keys.remove(&key);
            if let Some(profile) = &mut self.scratch.profile {
                profile.hits += 1;
            }
            if speculative {
                self.speculative_consumed_keys.insert(key);
                if let Some(profile) = &mut self.scratch.profile {
                    profile.speculative_consumed += 1;
                }
            }
            return record.volume;
        }
        self.shape(d).volume
    }

    fn note_speculation_suppressed(&mut self) {
        if let Some(profile) = &mut self.scratch.profile {
            profile.speculative_suppressed_batches += 1;
        }
    }

    fn prefetch_extent_children(&mut self, left: f64, right: f64, short_up_to: f64, holds_from: f64) {
        if !self.speculative_probes {
            return;
        }
        if !self.speculation_allowed {
            self.note_speculation_suppressed();
            return;
        }
        let mut candidates = [0.0; 2];
        let mut count = 0;
        for d in [left, right] {
            if d > short_up_to && d < holds_from {
                candidates[count] = d;
                count += 1;
            }
        }
        self.speculate_volumes(&candidates[..count]);
    }

    fn prefetch_probe_walk(
        &mut self,
        probe: f64,
        reach: f64,
        direction: ProbeDirection,
        d_min: f64,
        d_max: f64,
        tolerance: f64,
    ) {
        if !self.speculative_probes {
            return;
        }
        if !self.speculation_allowed {
            self.note_speculation_suppressed();
            return;
        }
        let predictions = probe_walk_predictions(probe, reach, direction, d_min, d_max, tolerance);
        self.speculate_volumes(&predictions);
    }

    fn keep_speculative_only(&mut self, keep: f64) {
        let keep_key = keep.to_bits();
        let discarded: Vec<u64> = self
            .speculative_keys
            .iter()
            .copied()
            .filter(|key| *key != keep_key)
            .collect();
        for key in &discarded {
            self.speculative_keys.remove(key);
            self.scalars.remove(key);
        }
        if let Some(profile) = &mut self.scratch.profile {
            profile.speculative_wasted += discarded.len() as u64;
        }
    }

    fn speculate_volumes(&mut self, coordinates: &[f64]) {
        if coordinates.is_empty() {
            return;
        }
        debug_assert!(self.speculative_probes && self.speculation_allowed);
        let mut unique = HashSet::with_capacity(coordinates.len());
        let mut missing = Vec::with_capacity(coordinates.len());
        for &d in coordinates {
            let key = d.to_bits();
            if !unique.insert(key) {
                continue;
            }
            let outside_band = self.expansion_source.is_some()
                && (!d.is_finite() || d > self.domain().materialized_extent);
            if outside_band {
                if let Some(profile) = &mut self.scratch.profile {
                    profile.speculative_band_suppressed += 1;
                }
                continue;
            }
            if self.scalars.contains_key(&key) {
                if let Some(profile) = &mut self.scratch.profile {
                    profile.speculative_cache_suppressed += 1;
                }
            } else {
                missing.push(d);
            }
        }
        if missing.is_empty() {
            return;
        }
        if rayon::current_num_threads() <= 1 {
            if let Some(profile) = &mut self.scratch.profile {
                profile.speculative_single_worker_suppressed += missing.len() as u64;
            }
            return;
        }
        if let Some(profile) = &mut self.scratch.profile {
            profile.speculative_shape_builds += missing.len() as u64;
        }

        let started = self
            .scratch
            .profile
            .as_ref()
            .map(|_| std::time::Instant::now());
        let node_count = self.domain().nodes.len();
        let sea_level_m = self.sea_level_m;
        let sparse_geometry = self.scratch.sparse_geometry;
        let sparse_density_threshold = self.scratch.sparse_density_threshold;
        let sparse_reductions = self.scratch.sparse_reductions;
        let local_repair = self.scratch.local_repair_enabled;
        let values: Vec<(u64, f64)> = missing
            .par_iter()
            .map(|&d| {
                let mut scratch = SweepScratch::new(node_count);
                scratch.sparse_geometry = sparse_geometry;
                scratch.sparse_density_threshold = sparse_density_threshold;
                scratch.sparse_reductions = sparse_reductions;
                if local_repair {
                    scratch.enable_local_repair();
                }
                let shape = build_shape(self.domain(), d, sea_level_m, &mut scratch, None);
                (d.to_bits(), shape.volume)
            })
            .collect();
        for (key, volume) in values {
            self.scalars.insert(
                key,
                TrialScalar {
                    volume,
                    budgets: None,
                    #[cfg(test)]
                    repair_successes: 0,
                },
            );
            self.speculative_keys.insert(key);
        }
        if let Some(profile) = &mut self.scratch.profile {
            profile.speculative_batches += 1;
            profile.speculative_predictions += missing.len() as u64;
            if let Some(start) = started {
                profile.speculative_ns += start.elapsed().as_nanos();
            }
        }
    }

    fn finish_speculation(&mut self) {
        let pending: Vec<u64> = self.speculative_keys.drain().collect();
        if let Some(profile) = &mut self.scratch.profile {
            profile.speculative_wasted += pending.len() as u64;
        }
        for key in pending {
            self.scalars.remove(&key);
        }
    }

    fn budget_rates(&mut self, d: f64) -> (f64, f64, f64) {
        let key = d.to_bits();
        if let Some(Some(budgets)) = self.scalars.get(&key).map(|record| record.budgets) {
            if let Some(profile) = &mut self.scratch.profile {
                profile.budget_cache_hits += 1;
            }
            return budgets;
        }
        let dom = self.dom.as_ref();
        let node_count = dom.nodes.len();
        if let Some(profile) = &mut self.scratch.profile {
            profile.budget_reductions += 1;
        }
        // Keep a scalar-only trial's geometry construction out of the rate-loop timer.
        let _ = self.shape(d);
        let (budgets, zero_terms_skipped) = if self.lazy_rates {
            let rate_start = self
                .scratch
                .profile
                .as_ref()
                .map(|_| std::time::Instant::now());
            let keep_acc = self.keep_acc;
            let dom = self.dom.as_ref() as *const LocalDomain;
            // `shape_mut` only mutates cache-owned shape fields. Domain expansion
            // has completed, so this immutable view remains stable for the call.
            let shape = self.shape_mut(d);
            let (acc, sm, bm, covered_rate_calls, zero_terms_skipped) =
                shape.upgrade_rates_and_budget(unsafe { &*dom }, keep_acc);
            if let (Some(profile), Some(start)) = (&mut self.scratch.profile, rate_start) {
                let elapsed = start.elapsed().as_nanos();
                profile.rate_loop_ns += elapsed;
                profile.rate_ns_by_phase[profile.phase] += elapsed;
                profile.covered_rate_calls += covered_rate_calls;
                profile.bare_rate_calls +=
                    node_count.saturating_sub(covered_rate_calls as usize) as u64;
                if profile.phase < 2 {
                    profile.extent_rate_calls += covered_rate_calls;
                }
                if let Some(record) = self
                    .records
                    .as_mut()
                    .and_then(|records| records.get_mut(&key))
                {
                    record.1 += elapsed;
                    record.2 = true;
                }
            }
            ((acc, sm, bm), zero_terms_skipped)
        } else {
            let dom = self.dom.as_ref() as *const LocalDomain;
            // `shape` and the immutable domain are separate cache fields.
            self.shape(d).budget_rates_sparse(unsafe { &*dom })
        };
        if let Some(profile) = &mut self.scratch.profile {
            profile.zero_budget_terms_skipped += zero_terms_skipped;
        }
        if let Some(record) = self.scalars.get_mut(&key) {
            record.budgets = Some(budgets);
        }
        budgets
    }

    fn assert_scatter_rates_ready(&mut self, d: f64) {
        // Every selected endpoint came from a budget trial; keep this guard so
        // a future retention change cannot reach scatter with missing melt vectors.
        assert!(
            !self.lazy_rates || self.shape(d).scatter_rates_ready,
            "selected glacier shape is missing scatter melt rates"
        );
    }

    fn final_budget_rates(&mut self, d: f64) -> (f64, f64, f64) {
        let start = self
            .scratch
            .profile
            .as_ref()
            .map(|_| std::time::Instant::now());
        let key = d.to_bits();
        let budgets =
            if let Some(Some(budgets)) = self.scalars.get(&key).map(|record| record.budgets) {
                if let Some(profile) = &mut self.scratch.profile {
                    profile.final_budget_cache_hits += 1;
                }
                budgets
            } else {
                if let Some(profile) = &mut self.scratch.profile {
                    profile.final_budget_reductions += 1;
                }
                self.budget_rates(d)
            };
        if let (Some(profile), Some(start)) = (&mut self.scratch.profile, start) {
            profile.final_budget_ns += start.elapsed().as_nanos();
        }
        budgets
    }
}

fn shape_capacity_bytes(shape: &IceShape) -> usize {
    shape.active.capacity() * std::mem::size_of::<bool>()
        + shape.touched_indices.capacity() * std::mem::size_of::<usize>()
        + shape.thickness.capacity() * std::mem::size_of::<f64>()
        + shape.depth.capacity() * std::mem::size_of::<f64>()
        + shape.cover.capacity() * std::mem::size_of::<f64>()
        + shape.rate_acc.capacity() * std::mem::size_of::<f64>()
        + shape.rate_sm.capacity() * std::mem::size_of::<f64>()
        + shape.rate_bm.capacity() * std::mem::size_of::<f64>()
}

struct VolumeShortfall<'a, 'b> {
    cache: &'a mut ShapeCache<'b>,
    volume_m3: f64,
    short_up_to: f64,
    holds_from: f64,
}

impl<'a, 'b> VolumeShortfall<'a, 'b> {
    fn is_short(&mut self, d: f64) -> bool {
        if d <= self.short_up_to {
            if let Some(profile) = &mut self.cache.scratch.profile {
                profile.d_max_bound_answers += u64::from(d.to_bits() == profile.d_max_bits);
            }
            return true;
        }
        if d >= self.holds_from {
            if let Some(profile) = &mut self.cache.scratch.profile {
                profile.d_max_bound_answers += u64::from(d.to_bits() == profile.d_max_bits);
            }
            return false;
        }
        let short = self.cache.volume(d) < self.volume_m3;
        if short {
            self.short_up_to = d;
        } else {
            self.holds_from = d;
            self.cache.retain(d, 0);
        }
        short
    }
}

fn bisection_cell(target: f64, d_min: f64, d_max: f64, tolerance: f64) -> (f64, f64) {
    let mut lo = d_min;
    let mut hi = d_max;
    while hi - lo > tolerance {
        let mid = 0.5 * (lo + hi);
        if mid < target {
            lo = mid;
        } else {
            hi = mid;
        }
    }
    (lo, hi)
}

#[derive(Clone, Copy)]
enum ProbeDirection {
    Increasing,
    Decreasing,
}

// Keep the chained floating-point recurrence explicit so speculative probes can
// predict the exact coordinates used by the serial shortfall walk (#1303).
fn next_probe_coordinate(
    probe: f64,
    reach: f64,
    direction: ProbeDirection,
    d_min: f64,
    d_max: f64,
    tolerance: f64,
) -> Option<(f64, f64)> {
    let target = match direction {
        ProbeDirection::Increasing if probe < d_max => (probe + reach).min(d_max),
        ProbeDirection::Increasing => return None,
        ProbeDirection::Decreasing => probe - reach,
    };
    if matches!(direction, ProbeDirection::Decreasing) && target <= d_min {
        return None;
    }
    let next = bisection_cell(target, d_min, d_max, tolerance).1;
    Some((next, reach * 2.0))
}

fn probe_walk_predictions(
    mut probe: f64,
    mut reach: f64,
    direction: ProbeDirection,
    d_min: f64,
    d_max: f64,
    tolerance: f64,
) -> Vec<f64> {
    let mut coordinates = Vec::with_capacity(2);
    for _ in 0..2 {
        let Some((next, next_reach)) =
            next_probe_coordinate(probe, reach, direction, d_min, d_max, tolerance)
        else {
            break;
        };
        if next <= d_min || next >= d_max {
            break;
        }
        coordinates.push(next);
        probe = next;
        reach = next_reach;
    }
    coordinates
}

fn probe_near(
    short: &mut VolumeShortfall<'_, '_>,
    hint: f64,
    d_min: f64,
    d_max: f64,
    tolerance: f64,
) {
    let clamped_hint = hint.max(d_min).min(d_max);
    let (lo, hi) = bisection_cell(clamped_hint, d_min, d_max, tolerance);
    let mut reach = (hi - lo).max(tolerance);
    if short.is_short(hi) {
        let mut probe = hi;
        let direction = ProbeDirection::Increasing;
        short
            .cache
            .prefetch_probe_walk(probe, reach, direction, d_min, d_max, tolerance);
        while probe < d_max && short.is_short(probe) {
            let Some((next, next_reach)) =
                next_probe_coordinate(probe, reach, direction, d_min, d_max, tolerance)
            else {
                return;
            };
            probe = next;
            reach = next_reach;
        }
        return;
    }
    let mut probe = lo;
    let direction = ProbeDirection::Decreasing;
    let mut prefetched = false;
    while probe > d_min && !short.is_short(probe) {
        if !prefetched {
            short
                .cache
                .prefetch_probe_walk(probe, reach, direction, d_min, d_max, tolerance);
            prefetched = true;
        }
        let Some((next, next_reach)) =
            next_probe_coordinate(probe, reach, direction, d_min, d_max, tolerance)
        else {
            return;
        };
        probe = next;
        reach = next_reach;
    }
}

fn volume_extent(
    cache: &mut ShapeCache<'_>,
    volume_m3: f64,
    d_min: f64,
    d_max: f64,
    tolerance: f64,
    hint: Option<f64>,
) -> f64 {
    if volume_m3 <= 0.0 {
        return d_min;
    }
    let mut short = VolumeShortfall {
        cache,
        volume_m3,
        short_up_to: d_min,
        holds_from: f64::INFINITY,
    };
    if let Some(h) = hint {
        if h.is_finite() {
            let start = short
                .cache
                .scratch
                .profile
                .as_ref()
                .map(|_| std::time::Instant::now());
            probe_near(&mut short, h, d_min, d_max, tolerance);
            if let (Some(profile), Some(start)) = (&mut short.cache.scratch.profile, start) {
                profile.phase_ns[0] += start.elapsed().as_nanos();
            }
        }
    }
    if let Some(profile) = &mut short.cache.scratch.profile {
        profile.phase = 1;
    }
    let extent_start = short
        .cache
        .scratch
        .profile
        .as_ref()
        .map(|_| std::time::Instant::now());
    if short.is_short(d_max) {
        short.cache.retain(d_max, 0);
        short.cache.finish_speculation();
        if let (Some(profile), Some(start)) = (&mut short.cache.scratch.profile, extent_start) {
            profile.phase_ns[1] += start.elapsed().as_nanos();
        }
        return d_max;
    }
    let mut lo = d_min;
    let mut hi = d_max;
    while hi - lo > tolerance {
        let mid = 0.5 * (lo + hi);
        let left = 0.5 * (lo + mid);
        let right = 0.5 * (mid + hi);
        short.cache.prefetch_extent_children(left, right, short.short_up_to, short.holds_from);
        let is_short = short.is_short(mid);
        if is_short {
            lo = mid;
        } else {
            hi = mid;
        }
        short.cache.keep_speculative_only(0.5 * (lo + hi));
    }
    if let (Some(profile), Some(start)) = (&mut short.cache.scratch.profile, extent_start) {
        profile.phase_ns[1] += start.elapsed().as_nanos();
    }
    short.cache.finish_speculation();
    hi
}

fn bracketed_root<C, F, U>(
    context: &mut C,
    mut f: F,
    mut on_update: U,
    mut lo: f64,
    mut hi: f64,
    mut f_lo: f64,
    mut f_hi: f64,
    tolerance: f64,
) -> (f64, f64)
where
    F: FnMut(&mut C, f64) -> f64,
    U: FnMut(&mut C, f64, bool),
{
    let mut side = 0_i8;
    for _ in 0..ICE_ROOT_MAX_ITERATIONS {
        if hi - lo <= tolerance {
            break;
        }
        let mut x = if f_hi != f_lo {
            hi - f_hi * (hi - lo) / (f_hi - f_lo)
        } else {
            0.5 * (lo + hi)
        };
        if !(lo < x && x < hi) {
            x = 0.5 * (lo + hi);
        }
        let fx = f(context, x);
        let lower_endpoint = fx <= 0.0;
        on_update(context, x, !lower_endpoint);
        if lower_endpoint {
            lo = x;
            f_lo = fx;
            if side == -1 {
                f_hi *= 0.5;
            }
            side = -1;
        } else {
            hi = x;
            f_hi = fx;
            if side == 1 {
                f_lo *= 0.5;
            }
            side = 1;
        }
    }
    (lo, hi)
}

#[cfg(test)]
pub fn solve_plastic_body(
    dom: &LocalDomain,
    opening_m3: f64,
    dt_myr: f64,
    sea_level_m: f64,
    step_m: f64,
    extent_hint: Option<f64>,
    probe: bool,
    lazy_rates: bool,
    keep_acc: bool,
) -> ((IceShape, f64, f64, f64, f64, bool), Option<PlasticProfile>) {
    solve_plastic_body_with_sparse(
        dom,
        opening_m3,
        dt_myr,
        sea_level_m,
        step_m,
        extent_hint,
        probe,
        lazy_rates,
        keep_acc,
        true,
        false,
    )
}

#[cfg(test)]
fn solve_plastic_body_with_sparse(
    dom: &LocalDomain,
    opening_m3: f64,
    dt_myr: f64,
    sea_level_m: f64,
    step_m: f64,
    extent_hint: Option<f64>,
    probe: bool,
    lazy_rates: bool,
    keep_acc: bool,
    sparse_geometry: bool,
    local_repair: bool,
) -> ((IceShape, f64, f64, f64, f64, bool), Option<PlasticProfile>) {
    solve_plastic_body_with_sparse_experiments(
        dom,
        opening_m3,
        dt_myr,
        sea_level_m,
        step_m,
        extent_hint,
        probe,
        lazy_rates,
        keep_acc,
        sparse_geometry,
        local_repair,
        false,
        true,
    )
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn solve_plastic_body_with_sparse_experiments(
    dom: &LocalDomain,
    opening_m3: f64,
    dt_myr: f64,
    sea_level_m: f64,
    step_m: f64,
    extent_hint: Option<f64>,
    probe: bool,
    lazy_rates: bool,
    keep_acc: bool,
    sparse_geometry: bool,
    local_repair: bool,
    speculative_probes: bool,
    speculation_allowed: bool,
) -> ((IceShape, f64, f64, f64, f64, bool), Option<PlasticProfile>) {
    let (result, profile, _) = solve_plastic_body_with_sparse_audit_override(
        DomainAccess::Shared(dom),
        None,
        opening_m3,
        dt_myr,
        sea_level_m,
        step_m,
        extent_hint,
        probe,
        lazy_rates,
        keep_acc,
        sparse_geometry,
        local_repair,
        None,
        speculative_probes,
        speculation_allowed,
    );
    (result, profile)
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn solve_plastic_body_with_band_experiments(
    dom: &mut LocalDomain,
    source: &DomainExpansionSource<'_>,
    opening_m3: f64,
    dt_myr: f64,
    sea_level_m: f64,
    step_m: f64,
    extent_hint: Option<f64>,
    probe: bool,
    lazy_rates: bool,
    keep_acc: bool,
    sparse_geometry: bool,
    local_repair: bool,
    speculative_probes: bool,
    speculation_allowed: bool,
) -> ((IceShape, f64, f64, f64, f64, bool), Option<PlasticProfile>) {
    let (result, profile, _) = solve_plastic_body_with_sparse_audit_override(
        DomainAccess::Mutable(dom),
        Some(source),
        opening_m3,
        dt_myr,
        sea_level_m,
        step_m,
        extent_hint,
        probe,
        lazy_rates,
        keep_acc,
        sparse_geometry,
        local_repair,
        None,
        speculative_probes,
        speculation_allowed,
    );
    (result, profile)
}

fn solve_plastic_body_with_sparse_audit_override(
    domain: DomainAccess<'_>,
    expansion_source: Option<&DomainExpansionSource<'_>>,
    opening_m3: f64,
    dt_myr: f64,
    sea_level_m: f64,
    step_m: f64,
    extent_hint: Option<f64>,
    probe: bool,
    lazy_rates: bool,
    keep_acc: bool,
    sparse_geometry: bool,
    local_repair: bool,
    audit_override: Option<bool>,
    speculative_probes: bool,
    speculation_allowed: bool,
) -> (
    (IceShape, f64, f64, f64, f64, bool),
    Option<PlasticProfile>,
    u64,
) {
    let (d_min, d_max) = {
        let dom = domain.as_ref();
        let d_min = dom.phi_min - 1.0;
        let d_max = (dom.phi_max - if dom.has_wall { 0.0 } else { 1.0 }).max(d_min);
        (d_min, d_max)
    };
    let mut cache = ShapeCache::new_with_domain(
        domain,
        expansion_source,
        sea_level_m,
        probe,
        lazy_rates,
        keep_acc,
    );
    cache.speculative_probes = speculative_probes;
    cache.speculation_allowed = speculation_allowed;
    if let Some(audit_enabled) = audit_override {
        cache.scratch.audit_enabled = probe && audit_enabled;
    }
    cache.scratch.sparse_geometry = sparse_geometry;
    if local_repair {
        cache.scratch.enable_local_repair();
    }
    cache.scratch.sparse_density_threshold = if sparse_geometry {
        sparse_density_threshold()
    } else {
        0.75
    };
    cache.scratch.sparse_reductions = sparse_geometry;
    if let Some(profile) = &mut cache.scratch.profile {
        profile.d_max_bits = d_max.to_bits();
    }
    let d0 = volume_extent(&mut cache, opening_m3, d_min, d_max, step_m, extent_hint);

    let eval_f = |cache: &mut ShapeCache<'_>, d: f64| -> f64 {
        let measured = cache.scratch.profile.is_some();
        let start = measured.then(std::time::Instant::now);
        let volume = cache.volume(d);
        let (acc, sm, bm) = cache.budget_rates(d);
        let result = volume - opening_m3 - dt_myr * (acc - sm - bm);
        if let Some(profile) = &mut cache.scratch.profile {
            profile.budget_evaluations += 1;
        }
        if let Some(records) = &mut cache.records {
            if let Some(record) = records.get_mut(&d.to_bits()) {
                record.2 = true;
                if record.3 > 0 {
                    if let Some(profile) = &mut cache.scratch.profile {
                        profile.repeated_budget_evaluations += 1;
                    }
                }
                record.3 += 1;
            }
        }
        if let (Some(profile), Some(start)) = (&mut cache.scratch.profile, start) {
            let elapsed = start.elapsed().as_nanos();
            profile.budget_ns += elapsed;
            let repeated = cache
                .records
                .as_ref()
                .and_then(|r| r.get(&d.to_bits()))
                .is_some_and(|r| r.3 > 1);
            if repeated {
                profile.repeated_budget_ns += elapsed;
            } else {
                profile.first_budget_ns += elapsed;
            }
        }
        result
    };

    if let Some(profile) = &mut cache.scratch.profile {
        profile.phase = 2;
    }
    let d0_start = cache
        .scratch
        .profile
        .as_ref()
        .map(|_| std::time::Instant::now());
    let f0 = eval_f(&mut cache, d0);
    cache.retain(d0, 0);
    if let (Some(profile), Some(start)) = (&mut cache.scratch.profile, d0_start) {
        profile.phase_ns[2] += start.elapsed().as_nanos();
    }
    if let Some(profile) = &mut cache.scratch.profile {
        profile.phase = 3;
    }
    let bracket_start = cache
        .scratch
        .profile
        .as_ref()
        .map(|_| std::time::Instant::now());
    let mut saturated = false;
    let mut lo;
    let mut hi;
    let mut f_lo;
    let mut f_hi;

    if f0 <= 0.0 {
        lo = d0;
        f_lo = f0;
        loop {
            hi = (lo + step_m).min(d_max);
            f_hi = eval_f(&mut cache, hi);
            if f_hi > 0.0 {
                cache.retain(hi, 1);
                break;
            }
            lo = hi;
            f_lo = f_hi;
            cache.retain(lo, 0);
            if hi >= d_max {
                saturated = true;
                break;
            }
        }
    } else {
        hi = d0;
        f_hi = f0;
        cache.retain(hi, 1);
        loop {
            lo = (hi - step_m).max(d_min);
            f_lo = eval_f(&mut cache, lo);
            if f_lo <= 0.0 {
                cache.retain(lo, 0);
                break;
            }
            hi = lo;
            f_hi = f_lo;
            cache.retain(hi, 1);
        }
    }
    if let (Some(profile), Some(start)) = (&mut cache.scratch.profile, bracket_start) {
        profile.phase_ns[3] += start.elapsed().as_nanos();
    }

    if let Some(profile) = &mut cache.scratch.profile {
        profile.phase = if saturated { 5 } else { 4 };
        profile.saturated_roots += u64::from(saturated);
    }
    let (mut final_shape, final_budgets) = if saturated {
        let budgets = cache.final_budget_rates(d_max);
        cache.assert_scatter_rates_ready(d_max);
        let copy_start = cache
            .scratch
            .profile
            .as_ref()
            .map(|_| std::time::Instant::now());
        let selected = cache.shape(d_max).clone();
        if let (Some(profile), Some(start)) = (&mut cache.scratch.profile, copy_start) {
            profile.copy_ns += start.elapsed().as_nanos();
        }
        (selected, budgets)
    } else {
        let root_start = cache
            .scratch
            .profile
            .as_ref()
            .map(|_| std::time::Instant::now());
        (lo, hi) = bracketed_root(
            &mut cache,
            |cache, x| eval_f(cache, x),
            |cache, x, positive| cache.retain(x, usize::from(positive)),
            lo,
            hi,
            f_lo,
            f_hi,
            ICE_ROOT_TOLERANCE_M,
        );
        if let (Some(profile), Some(start)) = (&mut cache.scratch.profile, root_start) {
            profile.phase_ns[4] += start.elapsed().as_nanos();
        }
        if let Some(profile) = &mut cache.scratch.profile {
            profile.phase = 5;
        }
        let selection_start = cache
            .scratch
            .profile
            .as_ref()
            .map(|_| std::time::Instant::now());
        let flo_final = eval_f(&mut cache, lo);
        let fhi_final = eval_f(&mut cache, hi);
        let lo_vol = cache.volume(lo);
        let selected_d = if lo_vol <= 0.0 || fhi_final.abs() < flo_final.abs() {
            hi
        } else {
            lo
        };
        cache.assert_scatter_rates_ready(selected_d);
        let copy_start = cache
            .scratch
            .profile
            .as_ref()
            .map(|_| std::time::Instant::now());
        let selected = cache.shape(selected_d).clone();
        if let (Some(profile), Some(start)) = (&mut cache.scratch.profile, copy_start) {
            profile.copy_ns += start.elapsed().as_nanos();
        }
        let budgets = cache.final_budget_rates(selected_d);
        if let (Some(profile), Some(start)) = (&mut cache.scratch.profile, selection_start) {
            profile.phase_ns[5] += start.elapsed().as_nanos();
        }
        (selected, budgets)
    };

    let (r_acc, r_sm, r_bm) = final_budgets;
    let acc = dt_myr * r_acc;
    let mut sm = dt_myr * r_sm;
    let mut bm = dt_myr * r_bm;
    let mut target = opening_m3 + acc - sm - bm;
    let mut excess = 0.0_f64;
    if saturated {
        excess = (target - final_shape.volume).max(0.0);
        target -= excess;
    }
    if target < 0.0 {
        let shortfall = -target;
        let sm_share = sm / (sm + bm).max(1e-30);
        sm -= shortfall * sm_share;
        bm -= shortfall * (1.0 - sm_share);
        target = 0.0;
    }
    if final_shape.volume > 0.0 {
        let factor = target / final_shape.volume;
        let copy_start = cache
            .scratch
            .profile
            .as_ref()
            .map(|_| std::time::Instant::now());
        final_shape = final_shape.scaled(factor);
        if let (Some(profile), Some(start)) = (&mut cache.scratch.profile, copy_start) {
            profile.copy_ns += start.elapsed().as_nanos();
        }
    }

    if let (Some(profile), Some(records)) = (&mut cache.scratch.profile, &cache.records) {
        for &(phase, rate_ns, upgraded, _) in records.values() {
            if phase < 2 && !upgraded {
                profile.unupgraded_profiles += 1;
                profile.unupgraded_rate_ns += rate_ns;
            }
        }
    }
    #[cfg(test)]
    let selected_trial_repair_successes = cache
        .scalars
        .get(&final_shape.d.to_bits())
        .map_or(0, |scalar| scalar.repair_successes);
    #[cfg(not(test))]
    let selected_trial_repair_successes = 0;
    (
        (final_shape, acc, sm, bm, excess, saturated),
        cache.scratch.profile,
        selected_trial_repair_successes,
    )
}

#[allow(clippy::too_many_arguments)]
pub fn solve_uniform_body(
    nodes: &[usize],
    opening_m3: f64,
    area: &[f64],
    precip: &[f64],
    temp_c: &[f64],
    amp_c: &[f64],
    frictional: Option<&[f64]>,
    bed_frozen_snow: Option<&[f64]>,
    dt_myr: f64,
    ice_contrast: f64,
) -> (f64, f64, f64, f64, f64) {
    let mut total_area_acc = NeumaierSum::default();
    for &u in nodes {
        total_area_acc.add(area[u]);
    }
    let total_area = total_area_acc.finish();

    let budget = |h: f64| -> (f64, f64, f64) {
        let mut acc_sum = NeumaierSum::default();
        let mut sm_sum = NeumaierSum::default();
        let mut bm_sum = NeumaierSum::default();
        for &u in nodes {
            let fric = frictional.map_or(0.0, |v| v[u]);
            let bfs = bed_frozen_snow.map(|v| v[u]);
            let (a, s, b) =
                node_rates_scalar(h, temp_c[u], amp_c[u], precip[u], fric, bfs, ice_contrast);
            acc_sum.add(area[u] * a);
            sm_sum.add(area[u] * s);
            bm_sum.add(area[u] * b);
        }
        (
            dt_myr * acc_sum.finish(),
            dt_myr * sm_sum.finish(),
            dt_myr * bm_sum.finish(),
        )
    };

    let g = |h: f64| -> f64 {
        let (acc, sm, bm) = budget(h);
        h * total_area - opening_m3 - (acc - sm - bm)
    };

    let g0 = g(0.0);
    if g0 >= 0.0 {
        let (acc, _, _) = budget(0.0);
        return (0.0, acc, opening_m3 + acc, 0.0, 0.0);
    }
    let h_max = GLACIER_MAX_DEPTH_M;
    let g_max = g(h_max);
    if g_max < 0.0 {
        let (acc, sm, bm) = budget(h_max);
        let excess = opening_m3 + acc - sm - bm - h_max * total_area;
        return (h_max, acc, sm, bm, excess);
    }
    let (lo, hi) = bracketed_root(
        &mut (),
        |_, h| g(h),
        |_, _, _| {},
        0.0,
        h_max,
        g0,
        g_max,
        1e-3,
    );
    let (mut acc, mut sm, mut bm) = budget(hi);
    let mut target = opening_m3 + acc - sm - bm;
    if target < 0.0 {
        (acc, sm, bm) = budget(lo);
        target = (opening_m3 + acc - sm - bm).max(0.0);
    }
    (target / total_area, acc, sm, bm, 0.0)
}

pub fn balance_flux(
    order: &[usize],
    indptr: &[u32],
    indices: &[u32],
    lengths: &[f64],
    surface: &[f64],
    is_ice: &[bool],
    source: &[f64],
) -> Vec<f64> {
    let mut flux = vec![0.0_f64; surface.len()];
    for &i in order {
        let q = (flux[i] + source[i]).max(0.0);
        flux[i] = q;
        let start = indptr[i] as usize;
        let end = indptr[i + 1] as usize;
        let mut total = 0.0_f64;
        for e in start..end {
            let j = indices[e] as usize;
            if is_ice[j] && surface[j] < surface[i] {
                total += (surface[i] - surface[j]) / lengths[e];
            }
        }
        if total <= 0.0 || q <= 0.0 {
            continue;
        }
        for e in start..end {
            let j = indices[e] as usize;
            if is_ice[j] && surface[j] < surface[i] {
                flux[j] += q * ((surface[i] - surface[j]) / lengths[e]) / total;
            }
        }
    }
    flux
}

#[allow(clippy::too_many_arguments)]
pub fn build_local_domain(
    dom_nodes: &[usize],
    global_to_local: &[i32],
    owner: &[i32],
    body_label: i32,
    indptr: &[u32],
    indices: &[u32],
    lengths: &[f64],
    phi: &[f64],
    bed: &[f64],
    c: &[f64],
    area: &[f64],
    sea_level_m: f64,
    is_ocean: &[bool],
    precip: &[f64],
    temp_c: &[f64],
    amp_c: &[f64],
    frictional: Option<&[f64]>,
    bed_frozen_snow: Option<&[f64]>,
    bare_acc_global: &[f64],
    bare_sm_global: &[f64],
    ice_contrast: f64,
    materialize_extent: Option<f64>,
) -> LocalDomain {
    build_local_domain_impl(
        dom_nodes,
        global_to_local,
        indptr,
        indices,
        lengths,
        phi,
        bed,
        c,
        area,
        sea_level_m,
        is_ocean,
        precip,
        temp_c,
        amp_c,
        frictional,
        bed_frozen_snow,
        bare_acc_global,
        bare_sm_global,
        ice_contrast,
        dom_nodes.len() >= 4096,
        Some(owner),
        body_label,
        materialize_extent.unwrap_or(f64::INFINITY),
    )
}

fn build_local_domain_impl(
    dom_nodes: &[usize],
    global_to_local: &[i32],
    indptr: &[u32],
    indices: &[u32],
    lengths: &[f64],
    phi: &[f64],
    bed: &[f64],
    c: &[f64],
    area: &[f64],
    sea_level_m: f64,
    is_ocean: &[bool],
    precip: &[f64],
    temp_c: &[f64],
    amp_c: &[f64],
    frictional: Option<&[f64]>,
    bed_frozen_snow: Option<&[f64]>,
    bare_acc_global: &[f64],
    bare_sm_global: &[f64],
    ice_contrast: f64,
    use_parallel: bool,
    owner: Option<&[i32]>,
    body_label: i32,
    materialize_extent: f64,
) -> LocalDomain {
    let m = dom_nodes.len();
    let mut sub_indptr = Vec::with_capacity(m + 1);
    sub_indptr.push(0_u32);
    let mut total_edges = 0usize;
    for &u in dom_nodes {
        total_edges += (indptr[u + 1] - indptr[u]) as usize;
        sub_indptr.push(total_edges as u32);
    }
    let src = DomainSource {
        global_to_local,
        owner,
        body_label,
        materialize_extent,
        indptr,
        indices,
        lengths,
        phi,
        bed,
        c,
        area,
        sea_level_m,
        is_ocean,
        precip,
        temp_c,
        amp_c,
        frictional,
        bed_frozen_snow,
        bare_acc: bare_acc_global,
        bare_sm: bare_sm_global,
    };
    let optional_vectors =
        usize::from(frictional.is_some()) + usize::from(bed_frozen_snow.is_some());
    let mut dom = LocalDomain {
        // 17 persistent Vecs, two offset Vecs, 15 split Vecs, and the block and result Vecs;
        // each optional climate array adds one persistent Vec and one split Vec (#1303).
        builder_vec_allocations: 36 + 2 * optional_vectors,
        ice_contrast,
        nodes: dom_nodes.to_vec(),
        indptr: sub_indptr,
        nbr: vec![0; total_edges],
        length: vec![0.0; total_edges],
        nbr_bed: vec![0.0; total_edges],
        nbr_ocean: vec![false; total_edges],
        materialized_rows: vec![false; m],
        materialized_edge_payloads: 0,
        materialized_extent: materialize_extent,
        phi: vec![0.0; m],
        bed: vec![0.0; m],
        c: vec![0.0; m],
        area: vec![0.0; m],
        area_is_finite: true,
        water_depth: vec![0.0; m],
        ocean: vec![false; m],
        precip: vec![0.0; m],
        temp_c: vec![0.0; m],
        amp_c: vec![0.0; m],
        frictional: frictional.map(|_| vec![0.0; m]),
        bed_frozen_snow: bed_frozen_snow.map(|_| vec![0.0; m]),
        bare_acc: vec![0.0; m],
        bare_sm: vec![0.0; m],
        has_wall: false,
        phi_min: f64::INFINITY,
        phi_max: f64::NEG_INFINITY,
    };

    // The gathers dominate the march's domain build on large bodies (#1041, #1100). Each
    // block of nodes writes its own disjoint slices of the final arrays, so blocks fill in
    // parallel with no per-block buffers to concatenate afterwards, and the result is the
    // serial build exactly. Small domains are one block, filled serially.
    let block = if use_parallel {
        DOMAIN_BLOCK_NODES
    } else {
        m.max(1)
    };
    let node_ends: Vec<usize> = (1..=m.div_ceil(block).max(1))
        .map(|b| (b * block).min(m))
        .collect();
    let edge_ends: Vec<usize> = node_ends
        .iter()
        .map(|&end| dom.indptr[end] as usize)
        .collect();
    let mut blocks = dom.blocks(&node_ends, &edge_ends);
    let parts: Vec<(bool, f64, f64)> = if use_parallel {
        blocks.par_iter_mut().map(|blk| blk.fill(&src)).collect()
    } else {
        blocks.iter_mut().map(|blk| blk.fill(&src)).collect()
    };
    drop(blocks);
    // Combined in block order with the serial build's strict comparisons, so phi_min and
    // phi_max are the serial scan's own values (the first of equal extremes wins).
    for (wall, lo, hi) in parts {
        dom.has_wall |= wall;
        if lo < dom.phi_min {
            dom.phi_min = lo;
        }
        if hi > dom.phi_max {
            dom.phi_max = hi;
        }
    }
    dom.area_is_finite = dom.area.iter().all(|area| area.is_finite());
    for i in 0..m {
        let materialize = !materialize_extent.is_finite() || dom.phi[i] <= materialize_extent;
        if materialize {
            dom.materialized_rows[i] = true;
            dom.materialized_edge_payloads += (dom.indptr[i + 1] - dom.indptr[i]) as usize;
        }
    }
    dom
}

/// Nodes per parallel block of a large domain build.
const DOMAIN_BLOCK_NODES: usize = 2048;

/// The global per-node and per-edge inputs a domain build gathers from.
struct DomainSource<'a> {
    global_to_local: &'a [i32],
    owner: Option<&'a [i32]>,
    body_label: i32,
    materialize_extent: f64,
    indptr: &'a [u32],
    indices: &'a [u32],
    lengths: &'a [f64],
    phi: &'a [f64],
    bed: &'a [f64],
    c: &'a [f64],
    area: &'a [f64],
    sea_level_m: f64,
    is_ocean: &'a [bool],
    precip: &'a [f64],
    temp_c: &'a [f64],
    amp_c: &'a [f64],
    frictional: Option<&'a [f64]>,
    bed_frozen_snow: Option<&'a [f64]>,
    bare_acc: &'a [f64],
    bare_sm: &'a [f64],
}

/// Global graph data retained read-only so a body can materialize edge payloads as its
/// committed distance extent grows (#1303).
pub(crate) struct DomainExpansionSource<'a> {
    pub owner: &'a [i32],
    pub global_to_local: &'a [i32],
    pub body_label: i32,
    pub indptr: &'a [u32],
    pub indices: &'a [u32],
    pub lengths: &'a [f64],
    pub bed: &'a [f64],
    pub is_ocean: &'a [bool],
}

impl LocalDomain {
    /// Materialize each row whose current exact activation predicate is within `extent`.
    /// Receiver node inputs and the logical CSR offsets are already complete.
    pub(crate) fn materialize_through(
        &mut self,
        extent: f64,
        source: &DomainExpansionSource<'_>,
    ) -> (usize, usize) {
        if extent.is_finite() && extent <= self.materialized_extent {
            return (0, 0);
        }
        let mut rows_added = 0;
        let mut edges_added = 0;
        for i in 0..self.nodes.len() {
            let should_materialize = !extent.is_finite() || self.phi[i] <= extent;
            if !should_materialize || self.materialized_rows[i] {
                continue;
            }
            let global = self.nodes[i];
            let global_start = source.indptr[global] as usize;
            let global_end = source.indptr[global + 1] as usize;
            let local_start = self.indptr[i] as usize;
            for (offset, edge) in (global_start..global_end).enumerate() {
                let neighbor = source.indices[edge] as usize;
                let local_neighbor = if source.owner[neighbor] == source.body_label {
                    source.global_to_local[neighbor]
                } else {
                    -1
                };
                let local_edge = local_start + offset;
                self.nbr[local_edge] = local_neighbor;
                self.length[local_edge] = source.lengths[edge];
                self.nbr_bed[local_edge] = source.bed[neighbor];
                self.nbr_ocean[local_edge] = source.is_ocean[neighbor];
            }
            self.materialized_rows[i] = true;
            rows_added += 1;
            edges_added += global_end - global_start;
        }
        self.materialized_edge_payloads += edges_added;
        if extent > self.materialized_extent || !extent.is_finite() {
            self.materialized_extent = extent;
        }
        (rows_added, edges_added)
    }
}

/// One block of a domain's nodes, with the disjoint slices of the domain's node and edge
/// arrays that the block fills.
struct DomainBlock<'a> {
    nodes: &'a [usize],
    nbr: &'a mut [i32],
    length: &'a mut [f64],
    nbr_bed: &'a mut [f64],
    nbr_ocean: &'a mut [bool],
    phi: &'a mut [f64],
    bed: &'a mut [f64],
    c: &'a mut [f64],
    area: &'a mut [f64],
    water_depth: &'a mut [f64],
    ocean: &'a mut [bool],
    precip: &'a mut [f64],
    temp_c: &'a mut [f64],
    amp_c: &'a mut [f64],
    frictional: Option<&'a mut [f64]>,
    bed_frozen_snow: Option<&'a mut [f64]>,
    bare_acc: &'a mut [f64],
    bare_sm: &'a mut [f64],
}

/// Splits `rest` at the cumulative `ends` into consecutive disjoint slices.
fn split_at_ends<'a, T>(mut rest: &'a mut [T], ends: &[usize]) -> Vec<&'a mut [T]> {
    let mut out = Vec::with_capacity(ends.len());
    let mut start = 0;
    for &end in ends {
        let (head, tail) = std::mem::take(&mut rest).split_at_mut(end - start);
        out.push(head);
        rest = tail;
        start = end;
    }
    out
}

impl LocalDomain {
    /// The domain's arrays cut into blocks ending at `node_ends` (nodes) and `edge_ends`
    /// (the matching `indptr` offsets).
    fn blocks(&mut self, node_ends: &[usize], edge_ends: &[usize]) -> Vec<DomainBlock<'_>> {
        let mut nbr = split_at_ends(&mut self.nbr, edge_ends).into_iter();
        let mut length = split_at_ends(&mut self.length, edge_ends).into_iter();
        let mut nbr_bed = split_at_ends(&mut self.nbr_bed, edge_ends).into_iter();
        let mut nbr_ocean = split_at_ends(&mut self.nbr_ocean, edge_ends).into_iter();
        let mut phi = split_at_ends(&mut self.phi, node_ends).into_iter();
        let mut bed = split_at_ends(&mut self.bed, node_ends).into_iter();
        let mut c = split_at_ends(&mut self.c, node_ends).into_iter();
        let mut area = split_at_ends(&mut self.area, node_ends).into_iter();
        let mut water_depth = split_at_ends(&mut self.water_depth, node_ends).into_iter();
        let mut ocean = split_at_ends(&mut self.ocean, node_ends).into_iter();
        let mut precip = split_at_ends(&mut self.precip, node_ends).into_iter();
        let mut temp_c = split_at_ends(&mut self.temp_c, node_ends).into_iter();
        let mut amp_c = split_at_ends(&mut self.amp_c, node_ends).into_iter();
        let mut frictional = self
            .frictional
            .as_mut()
            .map(|v| split_at_ends(v, node_ends).into_iter());
        let mut bed_frozen_snow = self
            .bed_frozen_snow
            .as_mut()
            .map(|v| split_at_ends(v, node_ends).into_iter());
        let mut bare_acc = split_at_ends(&mut self.bare_acc, node_ends).into_iter();
        let mut bare_sm = split_at_ends(&mut self.bare_sm, node_ends).into_iter();
        let nodes = &self.nodes;
        let mut start = 0;
        let mut out = Vec::with_capacity(node_ends.len());
        for &end in node_ends {
            out.push(DomainBlock {
                nodes: &nodes[start..end],
                nbr: nbr.next().unwrap(),
                length: length.next().unwrap(),
                nbr_bed: nbr_bed.next().unwrap(),
                nbr_ocean: nbr_ocean.next().unwrap(),
                phi: phi.next().unwrap(),
                bed: bed.next().unwrap(),
                c: c.next().unwrap(),
                area: area.next().unwrap(),
                water_depth: water_depth.next().unwrap(),
                ocean: ocean.next().unwrap(),
                precip: precip.next().unwrap(),
                temp_c: temp_c.next().unwrap(),
                amp_c: amp_c.next().unwrap(),
                frictional: frictional.as_mut().map(|it| it.next().unwrap()),
                bed_frozen_snow: bed_frozen_snow.as_mut().map(|it| it.next().unwrap()),
                bare_acc: bare_acc.next().unwrap(),
                bare_sm: bare_sm.next().unwrap(),
            });
            start = end;
        }
        out
    }
}

impl DomainBlock<'_> {
    /// Gathers the block's nodes and their edges from `src`. Returns whether any edge leaves
    /// the domain (a wall) and the block's phi extremes, scanned as the serial build does.
    fn fill(&mut self, src: &DomainSource) -> (bool, f64, f64) {
        let mut has_wall = false;
        let mut phi_min = f64::INFINITY;
        let mut phi_max = f64::NEG_INFINITY;
        let mut k = 0usize;
        for (i, &u) in self.nodes.iter().enumerate() {
            let phi_u = src.phi[u];
            if phi_u < phi_min {
                phi_min = phi_u;
            }
            if phi_u > phi_max {
                phi_max = phi_u;
            }
            self.phi[i] = phi_u;
            self.bed[i] = src.bed[u];
            self.c[i] = src.c[u];
            self.area[i] = src.area[u];
            self.water_depth[i] =
                floating_water_depth_scalar(src.bed[u], src.sea_level_m, src.is_ocean[u]);
            self.ocean[i] = src.is_ocean[u];
            self.precip[i] = src.precip[u];
            self.temp_c[i] = src.temp_c[u];
            self.amp_c[i] = src.amp_c[u];
            if let (Some(out), Some(f)) = (self.frictional.as_deref_mut(), src.frictional) {
                out[i] = f[u];
            }
            if let (Some(out), Some(b)) = (self.bed_frozen_snow.as_deref_mut(), src.bed_frozen_snow)
            {
                out[i] = b[u];
            }
            self.bare_acc[i] = src.bare_acc[u];
            self.bare_sm[i] = src.bare_sm[u];
            let edge_start = src.indptr[u] as usize;
            let edge_end = src.indptr[u + 1] as usize;
            let degree = edge_end - edge_start;
            let materialize =
                !src.materialize_extent.is_finite() || phi_u <= src.materialize_extent;
            for (offset, e) in (edge_start..edge_end).enumerate() {
                let v = src.indices[e] as usize;
                let owner_matches = src.owner.is_none_or(|owners| owners[v] == src.body_label);
                let lv = if owner_matches {
                    src.global_to_local[v]
                } else {
                    -1
                };
                has_wall |= lv < 0;
                if materialize {
                    self.nbr[k + offset] = lv;
                    self.length[k + offset] = src.lengths[e];
                    self.nbr_bed[k + offset] = src.bed[v];
                    self.nbr_ocean[k + offset] = src.is_ocean[v];
                }
            }
            k += degree;
        }
        (has_wall, phi_min, phi_max)
    }
}

#[cfg(test)]
#[path = "plastic_reference.rs"]
mod reference;

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn probe_walk_uses_chained_coordinates_and_stops_at_bounds() {
        let d_min = -2.0;
        let d_max = 3.0;
        let tolerance = 0.07;
        let (lo, hi) = bisection_cell(0.31, d_min, d_max, tolerance);
        let mut probe = hi;
        let mut reach = (hi - lo).max(tolerance);
        let mut chained = Vec::new();
        for _ in 0..4 {
            let Some((next, next_reach)) = next_probe_coordinate(
                probe,
                reach,
                ProbeDirection::Increasing,
                d_min,
                d_max,
                tolerance,
            ) else {
                break;
            };
            chained.push(next);
            probe = next;
            reach = next_reach;
        }
        assert_eq!(chained.len(), 4);
        assert_eq!(
            probe_walk_predictions(
                hi,
                (hi - lo).max(tolerance),
                ProbeDirection::Increasing,
                d_min,
                d_max,
                tolerance,
            )
            .iter()
            .map(|value| value.to_bits())
            .collect::<Vec<_>>(),
            chained[..2]
                .iter()
                .map(|value| value.to_bits())
                .collect::<Vec<_>>()
        );

        let mut decreasing_probe = lo;
        let mut decreasing_reach = (hi - lo).max(tolerance);
        let Some((first_down, _)) = next_probe_coordinate(
            decreasing_probe,
            decreasing_reach,
            ProbeDirection::Decreasing,
            d_min,
            d_max,
            tolerance,
        ) else {
            panic!("initial decreasing walk should have room");
        };
        decreasing_probe = first_down;
        decreasing_reach *= 2.0;
        let (second_down, second_reach) = next_probe_coordinate(
            decreasing_probe,
            decreasing_reach,
            ProbeDirection::Decreasing,
            d_min,
            d_max,
            tolerance,
        )
        .expect("decreasing walk has a second interior point");
        let (third_down, _) = next_probe_coordinate(
            second_down,
            second_reach,
            ProbeDirection::Decreasing,
            d_min,
            d_max,
            tolerance,
        )
        .expect("decreasing walk has a third interior point");
        assert_eq!(
            probe_walk_predictions(
                decreasing_probe,
                decreasing_reach,
                ProbeDirection::Decreasing,
                d_min,
                d_max,
                tolerance,
            )
            .iter()
            .map(|value| value.to_bits())
            .collect::<Vec<_>>(),
            vec![second_down.to_bits(), third_down.to_bits()]
        );
        assert!(next_probe_coordinate(
            d_max,
            0.25,
            ProbeDirection::Increasing,
            d_min,
            d_max,
            tolerance,
        )
        .is_none());
        assert!(next_probe_coordinate(
            d_min + 0.01,
            0.25,
            ProbeDirection::Decreasing,
            d_min,
            d_max,
            tolerance,
        )
        .is_none());
        assert!(probe_walk_predictions(
            d_max - 0.01,
            0.25,
            ProbeDirection::Increasing,
            d_min,
            d_max,
            tolerance,
        )
        .is_empty());

        // A closed-form shortcut loses the rounding history of repeated reach doubling.
        let closed_form_target = (hi + (hi - lo).max(tolerance) * 7.0).min(d_max);
        let closed_form = bisection_cell(closed_form_target, d_min, d_max, tolerance).1;
        assert_ne!(chained[3].to_bits(), closed_form.to_bits());
    }

    #[test]
    fn speculative_probe_results_preserve_serial_solver_output_and_respect_worker_count() {
        let dom = build_line_domain(42, false);
        let mut opening_cache = ShapeCache::new(&dom, 0.0, false, true, false);
        let d_min = dom.phi_min - 1.0;
        let d_max = (dom.phi_max - if dom.has_wall { 0.0 } else { 1.0 }).max(d_min);
        let (down_lo, down_hi) = bisection_cell(10.0, d_min, d_max, 1.0);
        let down_reach = (down_hi - down_lo).max(1.0);
        let (first_down, _) = next_probe_coordinate(
            down_lo,
            down_reach,
            ProbeDirection::Decreasing,
            d_min,
            d_max,
            1.0,
        )
        .unwrap();
        let down_lo_volume = opening_cache.volume(down_lo);
        let first_down_volume = opening_cache.volume(first_down);
        assert!(down_lo_volume > first_down_volume);
        let down_walk_opening = 0.5 * (down_lo_volume + first_down_volume);
        let cases = [
            (1.0e12, Some(0.0), false),
            (down_walk_opening, Some(10.0), true),
            (opening_cache.volume(10.0), None, true),
        ];
        let serial_pool = rayon::ThreadPoolBuilder::new()
            .num_threads(1)
            .build()
            .unwrap();
        let parallel_pool = rayon::ThreadPoolBuilder::new()
            .num_threads(2)
            .build()
            .unwrap();
        for (opening, hint, expect_wasted) in cases {
            let run = |speculative_probes, speculation_allowed| {
                solve_plastic_body_with_sparse_experiments(
                    &dom,
                    opening,
                    0.001,
                    0.0,
                    1.0,
                    hint,
                    true,
                    true,
                    false,
                    false,
                    false,
                    speculative_probes,
                    speculation_allowed,
                )
            };
            let (serial, serial_profile, _) = serial_pool.install(|| {
                solve_plastic_body_with_sparse_audit_override(
                    DomainAccess::Shared(&dom),
                    None,
                    opening,
                    0.001,
                    0.0,
                    1.0,
                    hint,
                    true,
                    true,
                    false,
                    false,
                    false,
                    None,
                    true,
                    true,
                )
            });
            let serial_profile = serial_profile.unwrap();
            assert_eq!(serial_profile.speculative_predictions, 0);
            assert!(serial_profile.speculative_single_worker_suppressed > 0);

            let (speculative, speculative_profile) = parallel_pool.install(|| run(true, true));
            let (reference, _) = parallel_pool.install(|| run(false, false));
            let (_, suppressed_profile) = parallel_pool.install(|| run(true, false));
            let speculative_profile = speculative_profile.unwrap();
            let suppressed_profile = suppressed_profile.unwrap();
            assert_eq!(suppressed_profile.speculative_predictions, 0);
            assert!(suppressed_profile.speculative_suppressed_batches > 0);
            assert!(speculative_profile.speculative_predictions > 0);
            assert!(speculative_profile.speculative_consumed > 0);
            assert_eq!(
                speculative_profile.speculative_shape_builds,
                speculative_profile.speculative_predictions
            );
            if expect_wasted {
                assert!(speculative_profile.speculative_wasted > 0);
            }
            assert_eq!(
                speculative_profile.speculative_predictions,
                speculative_profile.speculative_consumed + speculative_profile.speculative_wasted
            );
            assert_eq!(speculative.0.d.to_bits(), reference.0.d.to_bits());
            assert_eq!(speculative.0.volume.to_bits(), reference.0.volume.to_bits());
            assert_eq!(speculative.0.active, reference.0.active);
            for (actual, expected) in [
                (&speculative.0.depth, &reference.0.depth),
                (&speculative.0.cover, &reference.0.cover),
                (&speculative.0.thickness, &reference.0.thickness),
            ] {
                assert_eq!(bits(actual), bits(expected));
            }
            assert_eq!(
                (
                    speculative.1.to_bits(),
                    speculative.2.to_bits(),
                    speculative.3.to_bits()
                ),
                (
                    reference.1.to_bits(),
                    reference.2.to_bits(),
                    reference.3.to_bits()
                )
            );
            assert_eq!(serial.0.d.to_bits(), reference.0.d.to_bits());
            assert_eq!(serial.0.volume.to_bits(), reference.0.volume.to_bits());
        }

        let mut cached = ShapeCache::new(&dom, 0.0, true, true, false);
        cached.speculative_probes = true;
        cached.speculation_allowed = true;
        let cached_d = 0.5;
        let _ = cached.volume(cached_d);
        cached.speculate_volumes(&[cached_d]);
        assert_eq!(
            cached
                .scratch
                .profile
                .as_ref()
                .unwrap()
                .speculative_cache_suppressed,
            1
        );
        assert_eq!(
            cached
                .scratch
                .profile
                .as_ref()
                .unwrap()
                .speculative_predictions,
            0
        );

        for hint in [
            None,
            Some(f64::NAN),
            Some(f64::INFINITY),
            Some(f64::NEG_INFINITY),
        ] {
            let mut cache = ShapeCache::new(&dom, 0.0, true, true, false);
            cache.speculative_probes = true;
            cache.speculation_allowed = true;
            let extent = volume_extent(&mut cache, 1.0e12, d_min, d_max, 1.0, hint);
            assert_eq!(extent.to_bits(), d_max.to_bits());
            assert_eq!(
                cache
                    .scratch
                    .profile
                    .as_ref()
                    .unwrap()
                    .speculative_predictions,
                0
            );
        }
    }

    /// The domain build as it was before #1100 (its serial path, verbatim): one pass per node
    /// pushing every field, with the per-edge `nbr_phi` and `nbr_cap` that `margin_point`
    /// now derives. The block build must reproduce it bit for bit.
    struct ReferenceDomain {
        nodes: Vec<usize>,
        indptr: Vec<u32>,
        nbr: Vec<i32>,
        length: Vec<f64>,
        nbr_phi: Vec<f64>,
        nbr_bed: Vec<f64>,
        nbr_cap: Vec<f64>,
        nbr_ocean: Vec<bool>,
        phi: Vec<f64>,
        bed: Vec<f64>,
        c: Vec<f64>,
        area: Vec<f64>,
        water_depth: Vec<f64>,
        ocean: Vec<bool>,
        precip: Vec<f64>,
        temp_c: Vec<f64>,
        amp_c: Vec<f64>,
        frictional: Option<Vec<f64>>,
        bed_frozen_snow: Option<Vec<f64>>,
        bare_acc: Vec<f64>,
        bare_sm: Vec<f64>,
        has_wall: bool,
        phi_min: f64,
        phi_max: f64,
    }

    /// Global inputs of a domain build, owned by a test fixture.
    struct Globals {
        indptr: Vec<u32>,
        indices: Vec<u32>,
        lengths: Vec<f64>,
        phi: Vec<f64>,
        bed: Vec<f64>,
        c: Vec<f64>,
        area: Vec<f64>,
        ocean: Vec<bool>,
        precip: Vec<f64>,
        temp: Vec<f64>,
        amp: Vec<f64>,
        fric: Vec<f64>,
        bfs: Vec<f64>,
        bare_acc: Vec<f64>,
        bare_sm: Vec<f64>,
    }

    #[test]
    fn bracketed_root_retains_the_endpoint_selected_by_nan_branch() {
        let mut endpoint_keys = [0.0, 400.0];
        let mut retained = Vec::new();
        let mut evaluations = 0;
        bracketed_root(
            &mut endpoint_keys,
            |_, _| {
                evaluations += 1;
                if evaluations == 1 {
                    f64::NAN
                } else {
                    -1.0
                }
            },
            |keys, x, upper| {
                keys[usize::from(upper)] = x;
                retained.push(*keys);
            },
            0.0,
            400.0,
            -1.0,
            1.0,
            0.001,
        );

        assert_eq!(retained[0], [0.0, 200.0]);
        assert_eq!(retained[1], [100.0, 200.0]);
    }

    fn reference_build(
        g: &Globals,
        dom_nodes: &[usize],
        global_to_local: &[i32],
        sea_level_m: f64,
        with_optional: bool,
    ) -> ReferenceDomain {
        let frictional = with_optional.then_some(&g.fric[..]);
        let bed_frozen_snow = with_optional.then_some(&g.bfs[..]);
        let mut sub_indptr = vec![0_u32];
        let mut total_edges = 0usize;
        for &u in dom_nodes {
            total_edges += (g.indptr[u + 1] - g.indptr[u]) as usize;
            sub_indptr.push(total_edges as u32);
        }
        let mut nbr = Vec::new();
        let mut length = Vec::new();
        let mut nbr_phi = Vec::new();
        let mut nbr_bed = Vec::new();
        let mut nbr_cap = Vec::new();
        let mut nbr_ocean = Vec::new();
        let mut has_wall = false;
        for &u in dom_nodes {
            let phi_u = g.phi[u];
            for e in g.indptr[u] as usize..g.indptr[u + 1] as usize {
                let v = g.indices[e] as usize;
                let lv = global_to_local[v];
                let len_e = g.lengths[e];
                nbr.push(lv);
                length.push(len_e);
                if lv < 0 {
                    has_wall = true;
                    nbr_phi.push(phi_u + len_e);
                    nbr_cap.push(0.5);
                } else {
                    nbr_phi.push(g.phi[v]);
                    nbr_cap.push(1.0);
                }
                nbr_bed.push(g.bed[v]);
                nbr_ocean.push(g.ocean[v]);
            }
        }
        let mut phi_min = f64::INFINITY;
        let mut phi_max = f64::NEG_INFINITY;
        for &u in dom_nodes {
            if g.phi[u] < phi_min {
                phi_min = g.phi[u];
            }
            if g.phi[u] > phi_max {
                phi_max = g.phi[u];
            }
        }
        let gather = |a: &[f64]| dom_nodes.iter().map(|&u| a[u]).collect::<Vec<f64>>();
        ReferenceDomain {
            nodes: dom_nodes.to_vec(),
            indptr: sub_indptr,
            nbr,
            length,
            nbr_phi,
            nbr_bed,
            nbr_cap,
            nbr_ocean,
            phi: gather(&g.phi),
            bed: gather(&g.bed),
            c: gather(&g.c),
            area: gather(&g.area),
            water_depth: dom_nodes
                .iter()
                .map(|&u| floating_water_depth_scalar(g.bed[u], sea_level_m, g.ocean[u]))
                .collect(),
            ocean: dom_nodes.iter().map(|&u| g.ocean[u]).collect(),
            precip: gather(&g.precip),
            temp_c: gather(&g.temp),
            amp_c: gather(&g.amp),
            frictional: frictional.map(gather),
            bed_frozen_snow: bed_frozen_snow.map(gather),
            bare_acc: gather(&g.bare_acc),
            bare_sm: gather(&g.bare_sm),
            has_wall,
            phi_min,
            phi_max,
        }
    }

    fn bits(v: &[f64]) -> Vec<u64> {
        v.iter().map(|x| x.to_bits()).collect()
    }

    fn higher_cost_reparent_count(
        dom: &LocalDomain,
        snapshots: &[PassSnapshot],
        parent_snapshots: &[Vec<u32>],
    ) -> u64 {
        let mut count = 0;
        for pass in 0..snapshots.len().saturating_sub(1) {
            let drops = &snapshots[pass].dropped_nodes;
            if drops.is_empty() {
                continue;
            }
            let old_parents = &parent_snapshots[pass];
            let new_parents = &parent_snapshots[pass + 1];
            let mut affected = vec![false; dom.nodes.len()];
            let mut frontier = Vec::new();
            for &dropped in drops {
                affected[dropped] = true;
                for edge in dom.indptr[dropped] as usize..dom.indptr[dropped + 1] as usize {
                    let neighbor = dom.nbr[edge];
                    if neighbor >= 0 {
                        let neighbor = neighbor as usize;
                        if snapshots[pass].active[neighbor] && !affected[neighbor] {
                            affected[neighbor] = true;
                            frontier.push(neighbor);
                        }
                    }
                }
            }
            let mut cursor = 0;
            while cursor < frontier.len() {
                let parent = frontier[cursor];
                cursor += 1;
                for child in 0..dom.nodes.len() {
                    if snapshots[pass].active[child]
                        && old_parents[child] == parent as u32
                        && !affected[child]
                    {
                        affected[child] = true;
                        frontier.push(child);
                    }
                }
            }
            for child in 0..dom.nodes.len() {
                let old_parent = old_parents[child];
                let new_parent = new_parents[child];
                if !snapshots[pass].active[child]
                    || old_parent == u32::MAX
                    || !affected[old_parent as usize]
                    || new_parent == old_parent
                    || new_parent == u32::MAX
                {
                    continue;
                }
                let old_surface = snapshots[pass]
                    .raw_surface_bits
                    .iter()
                    .find_map(|&(node, bits)| (node == child).then_some(f64::from_bits(bits)));
                let new_surface = snapshots[pass + 1]
                    .raw_surface_bits
                    .iter()
                    .find_map(|&(node, bits)| (node == child).then_some(f64::from_bits(bits)));
                if matches!((old_surface, new_surface), (Some(old), Some(new)) if new > old) {
                    count += 1;
                }
            }
        }
        count
    }

    fn parent_forest_terminates_at_reachable_root(parents: &[u32], reachable: &[bool]) -> bool {
        for start in 0..parents.len() {
            if !reachable[start] {
                continue;
            }
            let mut seen = vec![false; parents.len()];
            let mut node = start;
            loop {
                if seen[node] {
                    return false;
                }
                seen[node] = true;
                let parent = parents[node];
                if parent == u32::MAX {
                    break;
                }
                let parent = parent as usize;
                if parent >= parents.len() || !reachable[parent] {
                    return false;
                }
                node = parent;
            }
        }
        true
    }

    fn assert_same_bits(dom: &LocalDomain, r: &ReferenceDomain) {
        assert_eq!(dom.nodes, r.nodes);
        assert_eq!(dom.indptr, r.indptr);
        assert_eq!(dom.nbr, r.nbr);
        assert_eq!(bits(&dom.length), bits(&r.length));
        assert_eq!(bits(&dom.nbr_bed), bits(&r.nbr_bed));
        assert_eq!(dom.nbr_ocean, r.nbr_ocean);
        for (name, a, b) in [
            ("phi", &dom.phi, &r.phi),
            ("bed", &dom.bed, &r.bed),
            ("c", &dom.c, &r.c),
            ("area", &dom.area, &r.area),
            ("water_depth", &dom.water_depth, &r.water_depth),
            ("precip", &dom.precip, &r.precip),
            ("temp_c", &dom.temp_c, &r.temp_c),
            ("amp_c", &dom.amp_c, &r.amp_c),
            ("bare_acc", &dom.bare_acc, &r.bare_acc),
            ("bare_sm", &dom.bare_sm, &r.bare_sm),
        ] {
            assert_eq!(bits(a), bits(b), "{name}");
        }
        assert_eq!(dom.ocean, r.ocean);
        assert_eq!(
            dom.frictional.as_deref().map(bits),
            r.frictional.as_deref().map(bits)
        );
        assert_eq!(
            dom.bed_frozen_snow.as_deref().map(bits),
            r.bed_frozen_snow.as_deref().map(bits)
        );
        assert_eq!(dom.has_wall, r.has_wall);
        assert_eq!(dom.phi_min.to_bits(), r.phi_min.to_bits());
        assert_eq!(dom.phi_max.to_bits(), r.phi_max.to_bits());
        // What `margin_point` derives must be what the old build stored per edge.
        for i in 0..dom.nodes.len() {
            for e in dom.indptr[i] as usize..dom.indptr[i + 1] as usize {
                let j = dom.nbr[e];
                let (nbr_phi, cap) = if j >= 0 {
                    (dom.phi[j as usize], 1.0)
                } else {
                    (dom.phi[i] + dom.length[e], 0.5)
                };
                assert_eq!(
                    nbr_phi.to_bits(),
                    r.nbr_phi[e].to_bits(),
                    "nbr_phi at edge {e}"
                );
                assert_eq!(cap, r.nbr_cap[e], "nbr_cap at edge {e}");
            }
        }
    }

    /// A random graph over 9,000 nodes with a random two-thirds of them as the domain, so
    /// many edges are walls. Phi holds a NaN and ties of signed zeros at its minimum, which
    /// the block build must resolve as the serial scan does (first seen wins).
    fn random_globals(n: usize, seed: u64) -> (Globals, Vec<usize>) {
        let mut state = seed;
        let mut next = move || {
            state ^= state << 13;
            state ^= state >> 7;
            state ^= state << 17;
            state
        };
        let mut indptr = vec![0_u32];
        let mut indices = Vec::new();
        for _ in 0..n {
            for _ in 0..(2 + next() % 11) {
                indices.push((next() % n as u64) as u32);
            }
            indptr.push(indices.len() as u32);
        }
        let mut unit = move || (next() % 1_000_000) as f64 / 1_000_000.0;
        let lengths = (0..indices.len())
            .map(|_| 5_000.0 + 20_000.0 * unit())
            .collect();
        let phi: Vec<f64> = (0..n).map(|_| 1.0 + 4.0e5 * unit()).collect();
        let field = |lo: f64, span: f64, unit: &mut dyn FnMut() -> f64| -> Vec<f64> {
            (0..n).map(|_| lo + span * unit()).collect()
        };
        let mut globals = Globals {
            indptr,
            indices,
            lengths,
            phi,
            bed: field(-800.0, 3_000.0, &mut unit),
            c: field(0.0, 50.0, &mut unit),
            area: field(1.0e9, 2.0e9, &mut unit),
            ocean: (0..n).map(|_| unit() < 0.3).collect(),
            precip: field(0.0, 1_500.0, &mut unit),
            temp: field(-30.0, 40.0, &mut unit),
            amp: field(0.0, 20.0, &mut unit),
            fric: field(0.0, 0.1, &mut unit),
            bfs: field(0.0, 50.0, &mut unit),
            bare_acc: field(-0.5, 1.0, &mut unit),
            bare_sm: field(0.0, 1.0, &mut unit),
        };
        let dom_nodes: Vec<usize> = (0..n).filter(|_| unit() < 0.67).collect();
        // +0 in the first block and -0 in the last: equal minima, so the first must win.
        globals.phi[dom_nodes[100]] = 0.0;
        globals.phi[dom_nodes[dom_nodes.len() - 50]] = -0.0;
        globals.phi[dom_nodes[3_000]] = f64::NAN;
        (globals, dom_nodes)
    }

    #[test]
    fn block_build_matches_the_pre_1100_serial_build_bit_for_bit() {
        let (g, dom_nodes) = random_globals(9_000, 0x9E37_79B9_7F4A_7C15);
        assert!(dom_nodes.len() > 2 * DOMAIN_BLOCK_NODES);
        let mut global_to_local = vec![-1_i32; g.phi.len()];
        for (i, &u) in dom_nodes.iter().enumerate() {
            global_to_local[u] = i as i32;
        }
        for with_optional in [true, false] {
            let reference = reference_build(&g, &dom_nodes, &global_to_local, -40.0, with_optional);
            assert!(reference.has_wall);
            assert_eq!(reference.phi_min.to_bits(), 0.0_f64.to_bits());
            for use_parallel in [false, true] {
                let dom = build_local_domain_impl(
                    &dom_nodes,
                    &global_to_local,
                    &g.indptr,
                    &g.indices,
                    &g.lengths,
                    &g.phi,
                    &g.bed,
                    &g.c,
                    &g.area,
                    -40.0,
                    &g.ocean,
                    &g.precip,
                    &g.temp,
                    &g.amp,
                    with_optional.then_some(&g.fric[..]),
                    with_optional.then_some(&g.bfs[..]),
                    &g.bare_acc,
                    &g.bare_sm,
                    1.0,
                    use_parallel,
                    None,
                    -1,
                    f64::INFINITY,
                );
                assert_same_bits(&dom, &reference);
            }
        }
    }

    #[test]
    fn durable_domain_lookup_keeps_cross_owner_edges_as_walls() {
        let indptr = [0, 1, 3, 5, 6];
        let indices = [1, 0, 2, 1, 3, 2];
        let lengths = [1.0; 6];
        let values = [0.0, 1.0, 2.0, 3.0];
        let ocean = [false; 4];
        let owners = [0, 0, 1, 1];
        // Each body's local indices restart at zero. The durable global lookup is
        // safe only when the neighbor's owner also matches the body being filled.
        let global_to_local = [0, 1, 0, 1];
        let build = |nodes: &[usize], body_label| {
            build_local_domain(
                nodes,
                &global_to_local,
                &owners,
                body_label,
                &indptr,
                &indices,
                &lengths,
                &values,
                &values,
                &values,
                &values,
                0.0,
                &ocean,
                &values,
                &values,
                &values,
                None,
                None,
                &values,
                &values,
                1.0,
                None,
            )
        };
        let left = build(&[0, 1], 0);
        assert_eq!(left.nbr, [1, 0, -1]);
        assert!(left.has_wall);
        let right = build(&[2, 3], 1);
        assert_eq!(right.nbr, [-1, 1, 0]);
        assert!(right.has_wall);
    }

    #[test]
    fn adaptive_band_materializes_rows_monotonically_and_matches_full_edges() {
        let (g, dom_nodes) = random_globals(9_000, 0xA11C_E55);
        let mut global_to_local = vec![-1_i32; g.phi.len()];
        let owners = vec![0_i32; g.phi.len()];
        for (i, &u) in dom_nodes.iter().enumerate() {
            global_to_local[u] = i as i32;
        }
        let build = |extent| {
            build_local_domain_impl(
                &dom_nodes,
                &global_to_local,
                &g.indptr,
                &g.indices,
                &g.lengths,
                &g.phi,
                &g.bed,
                &g.c,
                &g.area,
                -40.0,
                &g.ocean,
                &g.precip,
                &g.temp,
                &g.amp,
                Some(&g.fric),
                Some(&g.bfs),
                &g.bare_acc,
                &g.bare_sm,
                1.0,
                false,
                Some(&owners),
                0,
                extent,
            )
        };
        let full = build(f64::INFINITY);
        let mut adaptive = build(100_000.0);
        assert!(adaptive.materialized_edge_payloads < full.nbr.len());
        assert_eq!(adaptive.indptr, full.indptr);
        assert_eq!(adaptive.has_wall, full.has_wall);
        assert_eq!(adaptive.phi_min.to_bits(), full.phi_min.to_bits());
        assert_eq!(adaptive.phi_max.to_bits(), full.phi_max.to_bits());
        for (actual, expected) in [
            (&adaptive.phi, &full.phi),
            (&adaptive.bed, &full.bed),
            (&adaptive.c, &full.c),
            (&adaptive.area, &full.area),
            (&adaptive.water_depth, &full.water_depth),
            (&adaptive.precip, &full.precip),
            (&adaptive.temp_c, &full.temp_c),
            (&adaptive.amp_c, &full.amp_c),
            (&adaptive.bare_acc, &full.bare_acc),
            (&adaptive.bare_sm, &full.bare_sm),
        ] {
            assert_eq!(bits(actual), bits(expected));
        }
        assert_eq!(adaptive.ocean, full.ocean);
        assert_eq!(
            adaptive.frictional.as_deref().map(bits),
            full.frictional.as_deref().map(bits)
        );
        assert_eq!(
            adaptive.bed_frozen_snow.as_deref().map(bits),
            full.bed_frozen_snow.as_deref().map(bits)
        );
        assert!(adaptive.has_wall, "deferred logical edges still count as walls");
        for i in 0..adaptive.nodes.len() {
            assert_eq!(
                (adaptive.indptr[i + 1] - adaptive.indptr[i]) as usize,
                (full.indptr[i + 1] - full.indptr[i]) as usize,
                "logical receiver degree at row {i}"
            );
        }
        let source = DomainExpansionSource {
            owner: &owners,
            global_to_local: &global_to_local,
            body_label: 0,
            indptr: &g.indptr,
            indices: &g.indices,
            lengths: &g.lengths,
            bed: &g.bed,
            is_ocean: &g.ocean,
        };
        let boundary_index = adaptive
            .phi
            .iter()
            .position(|&value| value > 100_000.0)
            .expect("fixture includes rows beyond the initial extent");
        let boundary = adaptive.phi[boundary_index];
        adaptive.materialize_through(boundary, &source);
        assert!(adaptive.materialized_rows[boundary_index]);
        let initial_count = adaptive.materialized_edge_payloads;
        let (added_rows, added_edges) = adaptive.materialize_through(250_000.0, &source);
        assert!(added_rows > 0);
        assert_eq!(
            added_edges,
            adaptive.materialized_edge_payloads - initial_count
        );
        assert!(adaptive.materialized_edge_payloads < full.nbr.len());
        let first_count = adaptive.materialized_edge_payloads;
        assert_eq!(adaptive.materialize_through(250_000.0, &source), (0, 0));
        assert_eq!(adaptive.materialized_edge_payloads, first_count);
        adaptive.materialize_through(f64::INFINITY, &source);
        assert_eq!(adaptive.materialized_rows, vec![true; dom_nodes.len()]);
        let full_count = adaptive.materialized_edge_payloads;
        assert_eq!(adaptive.materialize_through(boundary, &source), (0, 0));
        assert_eq!(adaptive.materialized_edge_payloads, full_count);
        assert_eq!(adaptive.nbr, full.nbr);
        assert_eq!(bits(&adaptive.length), bits(&full.length));
        assert_eq!(bits(&adaptive.nbr_bed), bits(&full.nbr_bed));
        assert_eq!(adaptive.nbr_ocean, full.nbr_ocean);
    }

    #[test]
    fn adaptive_band_solver_expansion_matches_fully_materialized_solver() {
        let (mut g, _) = random_globals(9_000, 0xBADD_1303);
        g.phi = (0..g.phi.len()).map(|index| index as f64 * 10.0).collect();
        let dom_nodes: Vec<usize> = (0..g.phi.len()).collect();
        let global_to_local: Vec<i32> = (0..g.phi.len()).map(|index| index as i32).collect();
        let owner = vec![0_i32; g.phi.len()];
        let build = |extent| {
            build_local_domain_impl(
                &dom_nodes,
                &global_to_local,
                &g.indptr,
                &g.indices,
                &g.lengths,
                &g.phi,
                &g.bed,
                &g.c,
                &g.area,
                -40.0,
                &g.ocean,
                &g.precip,
                &g.temp,
                &g.amp,
                Some(&g.fric),
                Some(&g.bfs),
                &g.bare_acc,
                &g.bare_sm,
                1.0,
                false,
                Some(&owner),
                0,
                extent,
            )
        };
        let full = build(f64::INFINITY);
        let source = DomainExpansionSource {
            owner: &owner,
            global_to_local: &global_to_local,
            body_label: 0,
            indptr: &g.indptr,
            indices: &g.indices,
            lengths: &g.lengths,
            bed: &g.bed,
            is_ocean: &g.ocean,
        };
        let target = build_shape(
            &full,
            1_250.0,
            -40.0,
            &mut SweepScratch::new(dom_nodes.len()),
            None,
        );
        let opening = target.volume;
        let common = (
            opening,
            0.001,
            -40.0,
            10.0,
            Some(250.0),
            true,
            true,
            false,
            false,
            false,
        );
        let (expected, expected_profile) = solve_plastic_body_with_sparse_experiments(
            &full, common.0, common.1, common.2, common.3, common.4, common.5, common.6, common.7,
            common.8, common.9, false,
            true,
        );
        let mut adaptive = build(250.0);
        assert!(adaptive.materialized_edge_payloads < adaptive.nbr.len());
        let (actual, actual_profile) = solve_plastic_body_with_band_experiments(
            &mut adaptive,
            &source,
            common.0,
            common.1,
            common.2,
            common.3,
            common.4,
            common.5,
            common.6,
            common.7,
            common.8,
            common.9,
            false,
            true,
        );
        assert_eq!(actual.0.d.to_bits(), expected.0.d.to_bits());
        assert_eq!(actual.0.active, expected.0.active);
        assert_eq!(bits(&actual.0.thickness), bits(&expected.0.thickness));
        assert_eq!(bits(&actual.0.depth), bits(&expected.0.depth));
        assert_eq!(bits(&actual.0.cover), bits(&expected.0.cover));
        assert_eq!(actual.0.volume.to_bits(), expected.0.volume.to_bits());
        for (actual_rate, expected_rate) in [
            (actual.1, expected.1),
            (actual.2, expected.2),
            (actual.3, expected.3),
            (actual.4, expected.4),
        ] {
            assert_eq!(actual_rate.to_bits(), expected_rate.to_bits());
        }
        let profile = actual_profile.unwrap();
        assert!(profile.band_materialization_requests > 0);
        assert!(profile.band_materialized_rows > 0);
        assert!(profile.band_initial_deferred_edges > 0);
        assert!(profile.band_materialized_edges > 0);
        assert!(expected_profile.is_some());

        let mut repair_domain = build(250.0);
        let (repair_result, repair_profile) = solve_plastic_body_with_band_experiments(
            &mut repair_domain,
            &source,
            opening,
            0.001,
            -40.0,
            10.0,
            Some(250.0),
            true,
            true,
            false,
            false,
            true,
            false,
            true,
        );
        let repair_profile = repair_profile.unwrap();
        assert!(repair_profile.band_full_fallbacks > 0);
        assert_eq!(repair_domain.materialized_rows, vec![true; dom_nodes.len()]);
        assert_eq!(repair_result.0.d.to_bits(), expected.0.d.to_bits());
        assert_eq!(repair_result.0.active, expected.0.active);
        assert_eq!(bits(&repair_result.0.depth), bits(&expected.0.depth));

        let mut saturated_domain = build(250.0);
        let (saturated_result, saturated_profile) = solve_plastic_body_with_band_experiments(
            &mut saturated_domain,
            &source,
            f64::MAX,
            0.001,
            -40.0,
            10.0,
            Some(250.0),
            true,
            true,
            false,
            false,
            false,
            false,
            true,
        );
        assert!(saturated_result.5);
        assert_eq!(saturated_profile.unwrap().band_full_fallbacks, 0);
        assert!(saturated_domain.materialized_edge_payloads < saturated_domain.nbr.len());

        let mut d_max_domain = build(250.0);
        let d_max = d_max_domain.phi_max;
        {
            let mut cache = ShapeCache::new_with_domain(
                DomainAccess::Mutable(&mut d_max_domain),
                Some(&source),
                -40.0,
                true,
                true,
                false,
            );
            cache.ensure_materialized(d_max);
        }
        assert_eq!(d_max_domain.materialized_rows, vec![true; dom_nodes.len()]);

        let mut interaction_domain = build(250.0);
        let mut interaction_cache = ShapeCache::new_with_domain(
            DomainAccess::Mutable(&mut interaction_domain),
            Some(&source),
            -40.0,
            true,
            true,
            false,
        );
        interaction_cache.speculative_probes = true;
        interaction_cache.speculation_allowed = true;
        let pool = rayon::ThreadPoolBuilder::new().num_threads(2).build().unwrap();
        pool.install(|| interaction_cache.speculate_volumes(&[200.0, 500.0]));
        interaction_cache.finish_speculation();
        let committed_volume = interaction_cache.volume(500.0);
        assert!(committed_volume.is_finite());
        assert_eq!(
            interaction_cache
                .domain()
                .materialized_rows
                .iter()
                .filter(|&&row| row)
                .count(),
            interaction_cache
                .domain()
                .phi
                .iter()
                .filter(|&&phi| phi <= 500.0)
                .count()
        );
        let interaction_profile = interaction_cache.scratch.profile.as_ref().unwrap();
        assert_eq!(interaction_profile.speculative_band_suppressed, 1);
        assert_eq!(interaction_profile.speculative_wasted, 1);
        assert!(interaction_profile.band_materialized_rows > 0);
    }

    // Line graph over `n_global` nodes; the domain is every interior node, so
    // the first and last domain nodes have wall edges to the excluded ends.
    fn build_line_domain(n_global: usize, use_parallel: bool) -> LocalDomain {
        let dom_nodes: Vec<usize> = (1..n_global - 1).collect();
        let mut global_to_local = vec![-1_i32; n_global];
        for (i, &u) in dom_nodes.iter().enumerate() {
            global_to_local[u] = i as i32;
        }
        let mut indptr: Vec<u32> = vec![0];
        let mut indices: Vec<u32> = Vec::new();
        for u in 0..n_global {
            if u > 0 {
                indices.push((u - 1) as u32);
            }
            if u + 1 < n_global {
                indices.push((u + 1) as u32);
            }
            indptr.push(indices.len() as u32);
        }
        let lengths: Vec<f64> = (0..indices.len()).map(|e| 10.0 + (e % 5) as f64).collect();
        let phi: Vec<f64> = (0..n_global).map(|i| -100.0 + 3.0 * i as f64).collect();
        let bed: Vec<f64> = (0..n_global).map(|i| 50.0 + (i % 7) as f64).collect();
        let c: Vec<f64> = (0..n_global).map(|i| 0.1 + 0.01 * (i % 9) as f64).collect();
        let area: Vec<f64> = (0..n_global).map(|i| 1.0e6 + 100.0 * i as f64).collect();
        let ocean: Vec<bool> = (0..n_global).map(|i| i % 7 == 0).collect();
        let precip: Vec<f64> = (0..n_global).map(|i| 700.0 + (i % 11) as f64).collect();
        let temp: Vec<f64> = (0..n_global).map(|i| -8.0 + 0.001 * i as f64).collect();
        let amp: Vec<f64> = (0..n_global).map(|i| 9.0 + (i % 4) as f64).collect();
        let fric: Vec<f64> = (0..n_global).map(|i| 0.01 * (i % 3) as f64).collect();
        let bfs: Vec<f64> = (0..n_global).map(|i| 5.0 + (i % 6) as f64).collect();
        let bare: Vec<f64> = (0..n_global)
            .map(|i| 0.05 + 0.001 * (i % 8) as f64)
            .collect();
        build_local_domain_impl(
            &dom_nodes,
            &global_to_local,
            &indptr,
            &indices,
            &lengths,
            &phi,
            &bed,
            &c,
            &area,
            0.0,
            &ocean,
            &precip,
            &temp,
            &amp,
            Some(&fric),
            Some(&bfs),
            &bare,
            &bare,
            1.0,
            use_parallel,
            None,
            -1,
            f64::INFINITY,
        )
    }

    fn make_symmetric_irregular_domain() -> LocalDomain {
        let count = 100;
        let mut dom = build_line_domain(count + 2, false);
        let mut adjacency = vec![Vec::new(); count];
        for i in 0..count - 1 {
            adjacency[i].push(i + 1);
            adjacency[i + 1].push(i);
        }
        for i in (0..count - 2).step_by(3) {
            adjacency[i].push(i + 2);
            adjacency[i + 2].push(i);
        }
        dom.indptr.clear();
        dom.nbr.clear();
        dom.length.clear();
        dom.nbr_bed.clear();
        dom.nbr_ocean.clear();
        dom.nodes = (0..adjacency.len()).collect();
        dom.indptr.push(0);
        for (i, neighbors) in adjacency.iter().enumerate() {
            if i == 0 || i + 1 == count {
                dom.nbr.push(-1);
                dom.length.push(10.0);
                dom.nbr_bed.push(dom.bed[i]);
                dom.nbr_ocean.push(dom.ocean[i]);
            }
            for &j in neighbors {
                dom.nbr.push(j as i32);
                let weight = if (i % 3 == 0 && j == i + 2) || (j % 3 == 0 && i == j + 2) {
                    1.0
                } else if (i == 1 && j == 3) || (i == 3 && j == 1) {
                    1.7
                } else {
                    2.3 + ((i + j as usize) % 3) as f64
                };
                dom.length.push(weight);
                dom.nbr_bed.push(dom.bed[j]);
                dom.nbr_ocean.push(dom.ocean[j]);
            }
            dom.indptr.push(dom.nbr.len() as u32);
        }
        dom.has_wall = true;
        dom
    }

    #[test]
    fn dense_solver_matches_frozen_reference() {
        let dom = build_line_domain(20, false);
        for sparse_geometry in [false, true] {
            for lazy_rates in [false, true] {
                for keep_acc in [false, true] {
                    if !lazy_rates && keep_acc {
                        continue;
                    }
                    for opening in [0.0, 1.0e8, 1.0e12] {
                        for hint in [None, Some(-80.0)] {
                            let (actual, profile) = solve_plastic_body_with_sparse(
                                &dom,
                                opening,
                                0.001,
                                0.0,
                                10.0,
                                hint,
                                true,
                                lazy_rates,
                                keep_acc,
                                sparse_geometry,
                                false,
                            );
                            let (unprofiled, none) = solve_plastic_body_with_sparse(
                                &dom,
                                opening,
                                0.001,
                                0.0,
                                10.0,
                                hint,
                                false,
                                lazy_rates,
                                keep_acc,
                                sparse_geometry,
                                false,
                            );
                            assert!(none.is_none());
                            let profile = profile.unwrap();
                            assert!(
                                profile.sparse_active_indices + profile.dense_active_indices > 0
                            );
                            if !sparse_geometry {
                                assert_eq!(profile.sparse_active_indices, 0);
                            }
                            assert!(profile.profiles > 0);
                            assert_eq!(
                                profile.requests_by_phase.iter().sum::<u64>(),
                                profile.requests
                            );
                            assert_eq!(
                                profile.profiles_by_phase.iter().sum::<u64>(),
                                profile.profiles
                            );
                            assert!(profile.phase_ns.iter().any(|&ns| ns > 0));
                            assert!(profile.budget_evaluations > 0 && profile.first_budget_ns > 0);
                            assert!(profile.budget_reductions > 0);
                            assert!(
                                profile.repeated_budget_evaluations <= profile.budget_evaluations
                            );
                            assert_eq!(
                                profile.budget_ns,
                                profile.first_budget_ns + profile.repeated_budget_ns
                            );
                            assert!(profile.allocation_ns + profile.copy_ns > 0);
                            assert!(profile.cache_setup_ns + profile.retention_insert_ns > 0);
                            assert_eq!(profile.final_budget_cache_hits, 1);
                            assert_eq!(profile.final_budget_reductions, 0);
                            assert!(profile.flotation_passes > 0 && profile.heap_pops > 0);
                            assert!(
                                profile.seed_ring_nodes > 0 && profile.boundary_receiver_edges > 0
                            );
                            assert!(
                                profile.seed_edge_visits > 0 && profile.propagation_edge_visits > 0
                            );
                            assert!(profile.integration_edge_visits > 0);
                            assert!(
                                profile.peak_cached_shapes > 0
                                    && profile.peak_shape_capacity_bytes > 0
                            );
                            assert!(profile.peak_cached_shapes <= 2);
                            assert!(profile.peak_working_shape_capacity_bytes > 0);
                            assert_eq!(profile.scalar_geometry_rebuilds, 0);
                            let mut aggregate = PlasticProfile::default();
                            aggregate.add(&profile);
                            assert_eq!(
                                aggregate.summed_body_peak_shape_capacity_bytes,
                                profile.peak_shape_capacity_bytes
                            );
                            if lazy_rates {
                                assert_eq!(
                                    profile.covered_rate_calls + profile.bare_rate_calls,
                                    profile.budget_reductions * dom.nodes.len() as u64
                                );
                                assert_eq!(profile.extent_rate_calls, 0);
                            } else {
                                assert_eq!(
                                    profile.covered_rate_calls + profile.bare_rate_calls,
                                    profile.profiles * dom.nodes.len() as u64
                                );
                                assert!(profile.extent_rate_calls <= profile.covered_rate_calls);
                            }
                            assert!(profile.d_max_bound_answers <= profile.requests);
                            assert!(profile.saturated_roots <= 1);
                            assert_eq!(bits(&actual.0.depth), bits(&unprofiled.0.depth));
                            let expected = reference::solve_plastic_body(
                                &dom, opening, 0.001, 0.0, 10.0, hint,
                            );
                            assert_eq!(
                                actual.0.d.to_bits(),
                                expected.0.d.to_bits(),
                                "sparse={sparse_geometry} lazy={lazy_rates} keep={keep_acc} opening={opening} hint={hint:?}"
                            );
                            assert_eq!(actual.0.active, expected.0.active);
                            assert_eq!(actual.0.acc_rates_ready, !lazy_rates || keep_acc);
                            for (a, b) in [
                                (&actual.0.thickness, &expected.0.thickness),
                                (&actual.0.depth, &expected.0.depth),
                                (&actual.0.cover, &expected.0.cover),
                                (&actual.0.rate_sm, &expected.0.rate_sm),
                                (&actual.0.rate_bm, &expected.0.rate_bm),
                            ] {
                                assert_eq!(bits(a), bits(b));
                            }
                            if actual.0.acc_rates_ready {
                                assert_eq!(bits(&actual.0.rate_acc), bits(&expected.0.rate_acc));
                            } else {
                                assert!(actual.0.rate_acc.is_empty());
                            }
                            assert_eq!(actual.0.volume.to_bits(), expected.0.volume.to_bits());
                            assert_eq!(
                                (
                                    actual.1.to_bits(),
                                    actual.2.to_bits(),
                                    actual.3.to_bits(),
                                    actual.4.to_bits(),
                                    actual.5
                                ),
                                (
                                    expected.1.to_bits(),
                                    expected.2.to_bits(),
                                    expected.3.to_bits(),
                                    expected.4.to_bits(),
                                    expected.5
                                )
                            );
                        }
                    }
                }
            }
        }
    }

    #[test]
    fn sorted_active_indices_match_dense_phi_predicate_across_thresholds() {
        let mut dom = build_line_domain(20, false);
        for i in 0..dom.phi.len() {
            dom.phi[i] = (i / 2 + 1) as f64;
        }
        dom.phi[0] = -0.0;
        dom.phi[1] = 0.0;
        dom.phi[8] = 1.0;
        let mut scratch = SweepScratch::new(dom.nodes.len());
        scratch.sparse_geometry = true;

        for d in [0.0, 1.0, -0.0, 5.0, f64::INFINITY, f64::NAN] {
            let sparse = prepare_active_indices(&dom, d, &mut scratch);
            let expected: Vec<_> = dom
                .phi
                .iter()
                .enumerate()
                .filter_map(|(i, &phi)| (phi <= d).then_some(i))
                .collect();
            if sparse {
                assert_eq!(scratch.active_indices, expected);
            } else {
                assert!(scratch.active_indices.is_empty());
            }
            assert_eq!(scratch.sparse_active, sparse);
            assert_eq!(
                scratch.active,
                (0..dom.nodes.len())
                    .map(|i| dom.phi[i] <= d)
                    .collect::<Vec<_>>()
            );
            assert_eq!(
                sparse,
                expected.len().saturating_mul(4) < dom.nodes.len().saturating_mul(3)
            );
        }
    }

    #[test]
    fn sparse_geometry_switches_dense_sparse_dense_on_one_scratch() {
        let mut dom = build_line_domain(20, false);
        for (i, phi) in dom.phi.iter_mut().enumerate() {
            *phi = i as f64;
        }
        let mut scratch = SweepScratch::new(dom.nodes.len());
        scratch.sparse_geometry = true;

        for (d, expected_sparse) in [(4.0, true), (14.0, false), (9.0, true)] {
            let sparse = prepare_active_indices(&dom, d, &mut scratch);
            assert_eq!(sparse, expected_sparse);
            assert_eq!(scratch.sparse_active, expected_sparse);
            assert_eq!(
                scratch.active,
                dom.phi.iter().map(|&phi| phi <= d).collect::<Vec<_>>()
            );
            if expected_sparse {
                assert_eq!(
                    scratch.active_indices.len(),
                    dom.phi.iter().filter(|&&phi| phi <= d).count()
                );
            } else {
                assert!(scratch.active_indices.is_empty());
            }
        }
    }

    #[test]
    fn sparse_geometry_mode_switch_reuses_shape_buffers_against_reference() {
        for floating_nodes in [false, true] {
            let mut dom = build_line_domain(20, false);
            for (i, phi) in dom.phi.iter_mut().enumerate() {
                *phi = i as f64;
            }
            if floating_nodes {
                for i in 0..dom.nodes.len() {
                    dom.ocean[i] = i % 3 == 0;
                    dom.water_depth[i] = if dom.ocean[i] { 1_000.0 } else { 0.0 };
                    if dom.ocean[i] {
                        dom.bed[i] = -1_000.0;
                    }
                }
                dom.nbr_bed.fill(-1_000.0);
            }

            let mut scratch = SweepScratch::new(dom.nodes.len());
            scratch.sparse_geometry = true;
            scratch.profile = Some(PlasticProfile::default());
            let mut reuse = None;
            for d in [2.0, 14.0, 6.0, 17.0, 1.0] {
                let actual = build_shape(&dom, d, 0.0, &mut scratch, reuse.take());
                let expected =
                    reference::build_shape(&dom, d, 0.0, &mut SweepScratch::new(dom.nodes.len()));
                assert_eq!(
                    actual.active, expected.active,
                    "floating={floating_nodes} d={d}"
                );
                for (actual, expected) in [
                    (&actual.depth, &expected.depth),
                    (&actual.cover, &expected.cover),
                    (&actual.thickness, &expected.thickness),
                ] {
                    assert_eq!(
                        bits(actual),
                        bits(expected),
                        "floating={floating_nodes} d={d}"
                    );
                }
                assert_eq!(actual.volume.to_bits(), expected.volume.to_bits());
                reuse = Some(actual);
            }
            let profile = scratch.profile.unwrap();
            assert!(profile.sparse_active_indices > 0);
            assert!(profile.dense_active_indices > 0);
            if floating_nodes {
                assert!(profile.floating_nodes > 0);
            }
        }
    }

    #[test]
    fn local_flotation_repair_matches_reference_and_uses_a_small_region() {
        let mut dom = build_line_domain(100, false);
        dom.phi.fill(-1.0);
        dom.phi[1] = 0.0;
        dom.phi[2] = 1.0;
        dom.bed.fill(0.0);
        dom.c.fill(0.1);
        dom.area.fill(1.0e6);
        dom.length.fill(10.0);
        dom.ocean.fill(false);
        dom.water_depth.fill(0.0);
        dom.ocean[0] = true;
        dom.bed[0] = -1_000.0;
        dom.water_depth[0] = 100_000.0;
        for i in 0..dom.nodes.len() {
            for edge in dom.indptr[i] as usize..dom.indptr[i + 1] as usize {
                let neighbor = dom.nbr[edge];
                if neighbor >= 0 {
                    let neighbor = neighbor as usize;
                    dom.nbr_bed[edge] = dom.bed[neighbor];
                    dom.nbr_ocean[edge] = dom.ocean[neighbor];
                }
            }
        }

        for sparse_geometry in [false, true] {
            let mut scratch = SweepScratch::new(dom.nodes.len());
            scratch.sparse_geometry = sparse_geometry;
            scratch.sparse_density_threshold = 1.0;
            scratch.enable_local_repair();
            scratch.profile = Some(PlasticProfile::default());
            scratch.capture_passes = true;
            let actual = build_shape(&dom, 0.0, 0.0, &mut scratch, None);
            let mut expected_scratch = SweepScratch::new(dom.nodes.len());
            expected_scratch.capture_passes = true;
            let expected = reference::build_shape(&dom, 0.0, 0.0, &mut expected_scratch);

            assert_eq!(actual.active, expected.active, "sparse={sparse_geometry}");
            assert_eq!(
                bits(&actual.depth),
                bits(&expected.depth),
                "sparse={sparse_geometry}"
            );
            assert_eq!(
                bits(&actual.cover),
                bits(&expected.cover),
                "sparse={sparse_geometry}"
            );
            assert_eq!(
                bits(&actual.thickness),
                bits(&expected.thickness),
                "sparse={sparse_geometry}"
            );
            assert_eq!(
                actual.volume.to_bits(),
                expected.volume.to_bits(),
                "sparse={sparse_geometry}"
            );
            assert_eq!(
                scratch.pass_snapshots, expected_scratch.pass_snapshots,
                "sparse={sparse_geometry}"
            );
            let dropped_pass = scratch
                .pass_snapshots
                .iter()
                .find(|pass| pass.dropped_nodes.contains(&0))
                .expect("floating node has a captured pass");
            assert!(
                dropped_pass.sweep_active[0],
                "node 0 was active during the sweep"
            );
            assert!(
                !dropped_pass.active[0],
                "node 0 floated out after the sweep"
            );
            assert!(f64::from_bits(dropped_pass.clipped_surface_bits[0]).is_finite());
            assert!(
                dropped_pass.reachable[0],
                "node 0 was reachable before flotation"
            );
            let profile = scratch.profile.unwrap();
            assert!(profile.floating_nodes > 0, "sparse={sparse_geometry}");
            assert!(profile.repair_attempts > 0, "sparse={sparse_geometry}");
            assert!(profile.repair_successes > 0, "sparse={sparse_geometry}");
            assert_eq!(profile.repair_full_fallbacks, 0, "sparse={sparse_geometry}");
            assert!(
                profile.repair_invalidated_nodes < dom.nodes.len() as u64,
                "sparse={sparse_geometry}"
            );
            assert!(profile.repair_prepare_ns > 0, "sparse={sparse_geometry}");
            assert!(
                profile.repair_local_sweep_ns > 0,
                "sparse={sparse_geometry}"
            );
            assert!(
                profile.repair_nonpositive_step_observations > 0,
                "sparse={sparse_geometry}"
            );
            if sparse_geometry {
                assert!(
                    scratch.sparse_active,
                    "sparse mode did not use sparse active traversal"
                );
                assert!(profile.sparse_active_indices > 0);
            } else {
                assert!(
                    !scratch.sparse_active,
                    "dense mode unexpectedly used sparse traversal"
                );
            }
        }

        let mut asymmetric = build_line_domain(100, false);
        asymmetric.phi.fill(-1.0);
        asymmetric.bed.fill(0.0);
        asymmetric.c.fill(0.1);
        asymmetric.area.fill(1.0e6);
        asymmetric.length.fill(10.0);
        asymmetric.ocean.fill(false);
        asymmetric.water_depth.fill(0.0);
        asymmetric.ocean[0] = true;
        asymmetric.bed[0] = -1_000.0;
        asymmetric.water_depth[0] = 100_000.0;
        for i in 0..asymmetric.nodes.len() {
            for edge in asymmetric.indptr[i] as usize..asymmetric.indptr[i + 1] as usize {
                let neighbor = asymmetric.nbr[edge];
                if neighbor >= 0 {
                    let neighbor = neighbor as usize;
                    asymmetric.nbr_bed[edge] = asymmetric.bed[neighbor];
                    asymmetric.nbr_ocean[edge] = asymmetric.ocean[neighbor];
                }
            }
        }
        let asymmetric_edge = asymmetric
            .nbr
            .iter()
            .position(|&neighbor| neighbor >= 0)
            .unwrap();
        asymmetric.length[asymmetric_edge] += 1.0;
        let mut fallback_scratch = SweepScratch::new(asymmetric.nodes.len());
        fallback_scratch.sparse_geometry = false;
        fallback_scratch.sparse_reductions = false;
        fallback_scratch.enable_local_repair();
        fallback_scratch.profile = Some(PlasticProfile::default());
        let fallback_shape = build_shape(&asymmetric, 0.0, 0.0, &mut fallback_scratch, None);
        let fallback_expected = reference::build_shape(
            &asymmetric,
            0.0,
            0.0,
            &mut SweepScratch::new(asymmetric.nodes.len()),
        );
        assert_eq!(bits(&fallback_shape.depth), bits(&fallback_expected.depth));
        let fallback_profile = fallback_scratch.profile.unwrap();
        assert!(fallback_profile.repair_attempts > 0);
        assert_eq!(fallback_profile.repair_successes, 0);
        assert!(fallback_profile.repair_full_fallbacks > 0);
    }

    #[test]
    fn local_flotation_repair_falls_back_after_depth_clipping() {
        let mut dom = build_line_domain(102, false);
        dom.phi.fill(-1.0);
        dom.bed.fill(0.0);
        dom.c.fill(1.0e6);
        dom.length.fill(10.0);
        dom.ocean.fill(false);
        dom.water_depth.fill(0.0);
        dom.ocean[0] = true;
        dom.bed[0] = -10_000.0;
        dom.water_depth[0] = 100_000.0;
        for i in 0..dom.nodes.len() {
            for edge in dom.indptr[i] as usize..dom.indptr[i + 1] as usize {
                let neighbor = dom.nbr[edge];
                if neighbor >= 0 {
                    let neighbor = neighbor as usize;
                    dom.nbr_bed[edge] = dom.bed[neighbor];
                    dom.nbr_ocean[edge] = dom.ocean[neighbor];
                }
            }
        }

        let mut scratch = SweepScratch::new(dom.nodes.len());
        scratch.enable_local_repair();
        scratch.profile = Some(PlasticProfile::default());
        scratch.capture_passes = true;
        let actual = build_shape(&dom, 0.0, 0.0, &mut scratch, None);
        let mut expected_scratch = SweepScratch::new(dom.nodes.len());
        expected_scratch.capture_passes = true;
        let expected = reference::build_shape(&dom, 0.0, 0.0, &mut expected_scratch);

        assert_eq!(actual.active, expected.active);
        assert_eq!(bits(&actual.depth), bits(&expected.depth));
        assert_eq!(bits(&actual.cover), bits(&expected.cover));
        assert_eq!(bits(&actual.thickness), bits(&expected.thickness));
        assert_eq!(actual.volume.to_bits(), expected.volume.to_bits());
        assert_eq!(
            scratch.pass_snapshots.len(),
            expected_scratch.pass_snapshots.len()
        );
        for (actual_pass, expected_pass) in scratch
            .pass_snapshots
            .iter()
            .zip(&expected_scratch.pass_snapshots)
        {
            assert_eq!(actual_pass.attempt, expected_pass.attempt);
            assert_eq!(
                actual_pass.raw_surface_bits, expected_pass.raw_surface_bits,
                "attempt={}",
                actual_pass.attempt
            );
            assert_eq!(
                actual_pass.clipped_surface_bits, expected_pass.clipped_surface_bits,
                "attempt={}",
                actual_pass.attempt
            );
            assert_eq!(
                actual_pass.reachable, expected_pass.reachable,
                "attempt={}",
                actual_pass.attempt
            );
            assert_eq!(
                actual_pass.active, expected_pass.active,
                "attempt={}",
                actual_pass.attempt
            );
            assert_eq!(
                actual_pass.phi_bits, expected_pass.phi_bits,
                "attempt={}",
                actual_pass.attempt
            );
            assert_eq!(
                actual_pass.depth_bits, expected_pass.depth_bits,
                "attempt={}",
                actual_pass.attempt
            );
            assert_eq!(
                actual_pass.cover_bits, expected_pass.cover_bits,
                "attempt={}",
                actual_pass.attempt
            );
            assert_eq!(
                actual_pass.dropped_nodes, expected_pass.dropped_nodes,
                "attempt={}",
                actual_pass.attempt
            );
        }
        let profile = scratch.profile.unwrap();
        assert!(profile.repair_depth_clipped_nodes > 0);
        assert!(profile.repair_attempts > 0);
        assert!(profile.repair_full_fallbacks > 0);
        assert!(profile.repair_unsafe_depth_clip > 0);
    }

    #[test]
    fn local_flotation_repair_matches_reference_on_deterministic_weighted_lines() {
        let mut state = 0x1303_5eed_u64;
        let mut next = || {
            state = state
                .wrapping_mul(6_364_136_223_846_793_005)
                .wrapping_add(1);
            ((state >> 32) as u32) as f64 / u32::MAX as f64
        };
        let mut total_successes = 0_u64;
        for case in 0..24 {
            let mut dom = make_symmetric_irregular_domain();
            for i in 0..dom.nodes.len() {
                dom.phi[i] = -20.0 + 40.0 * next();
                dom.bed[i] = -600.0 + 1_200.0 * next();
                dom.c[i] = 0.01 + 0.2 * next();
                dom.area[i] = 1.0e6 + 2.0e6 * next();
                dom.ocean[i] = i % 13 == 0;
                dom.water_depth[i] = if dom.ocean[i] {
                    40_000.0 + 40_000.0 * next()
                } else {
                    0.0
                };
            }
            dom.phi[0] = -1.0;
            dom.ocean[0] = true;
            dom.bed[0] = -1_000.0;
            dom.water_depth[0] = 100_000.0;
            for i in 0..dom.nodes.len() {
                for edge in dom.indptr[i] as usize..dom.indptr[i + 1] as usize {
                    let neighbor = dom.nbr[edge];
                    if neighbor >= 0 {
                        let neighbor = neighbor as usize;
                        dom.length[edge] = 5.0 + ((i + neighbor) % 7) as f64 * 0.7;
                        dom.nbr_bed[edge] = dom.bed[neighbor];
                        dom.nbr_ocean[edge] = dom.ocean[neighbor];
                    }
                }
            }
            let mut scratch = SweepScratch::new(dom.nodes.len());
            scratch.enable_local_repair();
            scratch.profile = Some(PlasticProfile::default());
            scratch.capture_passes = true;
            for d in [0.0, 10.0] {
                scratch.pass_snapshots.clear();
                let actual = build_shape(&dom, d, 0.0, &mut scratch, None);
                let mut expected_scratch = SweepScratch::new(dom.nodes.len());
                expected_scratch.capture_passes = true;
                let expected = reference::build_shape(&dom, d, 0.0, &mut expected_scratch);
                assert_eq!(actual.active, expected.active, "case={case} d={d}");
                assert_eq!(
                    bits(&actual.depth),
                    bits(&expected.depth),
                    "case={case} d={d}"
                );
                assert_eq!(
                    bits(&actual.cover),
                    bits(&expected.cover),
                    "case={case} d={d}"
                );
                assert_eq!(
                    bits(&actual.thickness),
                    bits(&expected.thickness),
                    "case={case} d={d}"
                );
                assert_eq!(
                    actual.volume.to_bits(),
                    expected.volume.to_bits(),
                    "case={case} d={d}"
                );
                assert_eq!(
                    scratch.pass_snapshots, expected_scratch.pass_snapshots,
                    "case={case} d={d}"
                );
            }
            total_successes += scratch.profile.as_ref().unwrap().repair_successes;
        }
        assert!(total_successes > 0, "weighted cases never accepted repair");
    }

    #[test]
    fn local_flotation_repair_matches_reference_on_seeded_random_graphs() {
        // Exercise graph shapes and edge weights beyond the fixed irregular fixture. Keep
        // each seed reproducible so a failure can be reduced to a durable regression.
        let mut exterior_reopens = 0;
        let mut higher_cost_reparents = 0;
        for seed in 1..=12_u64 {
            let mut state = seed;
            let mut next = || {
                state = state
                    .wrapping_mul(6_364_136_223_846_793_005)
                    .wrapping_add(1);
                state
            };
            let mut dom = build_line_domain(42, false);
            let n = dom.nodes.len();
            let mut adjacency = vec![Vec::<usize>::new(); n];
            for i in 0..n {
                let j = (i + 1) % n;
                adjacency[i].push(j);
                adjacency[j].push(i);
            }
            for i in 0..n {
                for j in i + 2..n {
                    if j == (i + n - 1) % n || next() % 7 != 0 {
                        continue;
                    }
                    adjacency[i].push(j);
                    adjacency[j].push(i);
                }
            }
            dom.indptr.clear();
            dom.nbr.clear();
            dom.length.clear();
            dom.nbr_bed.clear();
            dom.nbr_ocean.clear();
            dom.indptr.push(0);
            for (i, neighbors) in adjacency.iter_mut().enumerate() {
                neighbors.sort_unstable();
                if i == 0 || i + 1 == n {
                    dom.nbr.push(-1);
                    dom.length.push(10.0);
                    dom.nbr_bed.push(0.0);
                    dom.nbr_ocean.push(false);
                }
                for &j in neighbors.iter() {
                    dom.nbr.push(j as i32);
                    let edge_key = seed
                        .wrapping_mul(0x9E37_79B9_7F4A_7C15)
                        .wrapping_add((i.min(j) * n + i.max(j)) as u64);
                    dom.length.push(1.0 + (edge_key % 10_000) as f64 / 1_000.0);
                    dom.nbr_bed.push(0.0);
                    dom.nbr_ocean.push(false);
                }
                dom.indptr.push(dom.nbr.len() as u32);
            }
            dom.has_wall = true;
            for i in 0..n {
                dom.phi[i] = -4.0 + (next() % 800) as f64 / 100.0;
                dom.bed[i] = -900.0 + (next() % 1_800) as f64;
                dom.c[i] = 0.01 + (next() % 30) as f64 / 100.0;
                dom.area[i] = 1.0e6 + (next() % 2_000_000) as f64;
                dom.ocean[i] = i == 0 || next() % 9 == 0;
                dom.water_depth[i] = if dom.ocean[i] {
                    20_000.0 + (next() % 80_000) as f64
                } else {
                    0.0
                };
            }
            for i in 0..n {
                for edge in dom.indptr[i] as usize..dom.indptr[i + 1] as usize {
                    let j = dom.nbr[edge];
                    if j >= 0 {
                        dom.nbr_bed[edge] = dom.bed[j as usize];
                        dom.nbr_ocean[edge] = dom.ocean[j as usize];
                    } else {
                        dom.nbr_bed[edge] = dom.bed[i];
                        dom.nbr_ocean[edge] = dom.ocean[i];
                    }
                }
            }

            for sparse_geometry in [false, true] {
                let mut scratch = SweepScratch::new(n);
                scratch.sparse_geometry = sparse_geometry;
                scratch.enable_local_repair();
                scratch.profile = Some(PlasticProfile::default());
                scratch.capture_passes = true;
                for d in [0.0, 10.0] {
                    scratch.pass_snapshots.clear();
                    scratch.repair_parent_snapshots.clear();
                    let mut actual = build_shape(&dom, d, 0.0, &mut scratch, None);
                    let mut expected_scratch = SweepScratch::new(n);
                    expected_scratch.capture_passes = true;
                    let expected = reference::build_shape(&dom, d, 0.0, &mut expected_scratch);
                    actual.compute_rates_only(&dom);
                    assert_eq!(
                        actual.active, expected.active,
                        "seed={seed} d={d} sparse={sparse_geometry}"
                    );
                    assert_eq!(
                        bits(&actual.depth),
                        bits(&expected.depth),
                        "seed={seed} d={d} sparse={sparse_geometry}"
                    );
                    assert_eq!(
                        bits(&actual.cover),
                        bits(&expected.cover),
                        "seed={seed} d={d} sparse={sparse_geometry}"
                    );
                    assert_eq!(
                        bits(&actual.thickness),
                        bits(&expected.thickness),
                        "seed={seed} d={d} sparse={sparse_geometry}"
                    );
                    assert_eq!(
                        actual.volume.to_bits(),
                        expected.volume.to_bits(),
                        "seed={seed} d={d} sparse={sparse_geometry}"
                    );
                    assert_eq!(
                        bits(&actual.rate_acc),
                        bits(&expected.rate_acc),
                        "acc rates seed={seed} d={d} sparse={sparse_geometry}"
                    );
                    assert_eq!(
                        bits(&actual.rate_sm),
                        bits(&expected.rate_sm),
                        "surface-melt rates seed={seed} d={d} sparse={sparse_geometry}"
                    );
                    assert_eq!(
                        bits(&actual.rate_bm),
                        bits(&expected.rate_bm),
                        "basal-melt rates seed={seed} d={d} sparse={sparse_geometry}"
                    );
                    let actual_budgets = actual.budget_rates(&dom);
                    let expected_budgets = expected.budget_rates(&dom);
                    for (actual_budget, expected_budget) in [
                        (actual_budgets.0, expected_budgets.0),
                        (actual_budgets.1, expected_budgets.1),
                        (actual_budgets.2, expected_budgets.2),
                    ] {
                        assert_eq!(
                            actual_budget.to_bits(),
                            expected_budget.to_bits(),
                            "budget seed={seed} d={d} sparse={sparse_geometry}"
                        );
                    }
                    assert_eq!(
                        scratch.pass_snapshots, expected_scratch.pass_snapshots,
                        "seed={seed} d={d} sparse={sparse_geometry}"
                    );
                    assert_eq!(
                        scratch.repair_parent_snapshots.len(),
                        scratch.pass_snapshots.len(),
                        "seed={seed} d={d} sparse={sparse_geometry}"
                    );
                    for (attempt, (snapshot, parents)) in scratch
                        .pass_snapshots
                        .iter()
                        .zip(&scratch.repair_parent_snapshots)
                        .enumerate()
                    {
                        assert!(
                            parent_forest_terminates_at_reachable_root(parents, &snapshot.reachable),
                            "winning-parent cycle or stale/unreachable parent at attempt={attempt} seed={seed} d={d} sparse={sparse_geometry}"
                        );
                    }
                    higher_cost_reparents += higher_cost_reparent_count(
                        &dom,
                        &scratch.pass_snapshots,
                        &scratch.repair_parent_snapshots,
                    );
                    exterior_reopens += scratch
                        .profile
                        .as_ref()
                        .unwrap()
                        .repair_exterior_reopened_nodes;
                }
            }
        }
        assert!(
            exterior_reopens > 0,
            "seeded graphs never reopened an exterior node"
        );
        assert!(
            higher_cost_reparents > 0,
            "seeded graphs never replaced a lost winning parent with a higher-cost path"
        );
    }

    #[test]
    fn repair_storage_is_not_allocated_or_written_when_disabled() {
        let dom = build_line_domain(22, false);
        let mut scratch = SweepScratch::new(dom.nodes.len());
        assert!(scratch.repair_parent.is_empty());
        assert_eq!(scratch.repair_parent.capacity(), 0);
        assert!(scratch.repair_region.is_empty());
        assert_eq!(scratch.repair_region.capacity(), 0);
        assert!(scratch.repair_nodes.is_empty());
        assert_eq!(scratch.repair_nodes.capacity(), 0);
        assert!(scratch.repair_frontier.is_empty());
        assert_eq!(scratch.repair_frontier.capacity(), 0);
        assert!(scratch.dropped_nodes.is_empty());
        assert_eq!(scratch.dropped_nodes.capacity(), 0);

        let shape = build_shape(&dom, 0.0, 0.0, &mut scratch, None);
        assert!(!shape.active.is_empty());
        assert!(scratch.repair_parent.is_empty());
        assert_eq!(scratch.repair_parent.capacity(), 0);
        assert!(scratch.repair_region.is_empty());
        assert_eq!(scratch.repair_region.capacity(), 0);
        assert!(scratch.repair_nodes.is_empty());
        assert_eq!(scratch.repair_nodes.capacity(), 0);
        assert!(scratch.repair_frontier.is_empty());
        assert_eq!(scratch.repair_frontier.capacity(), 0);
        assert!(scratch.dropped_nodes.is_empty());
        assert_eq!(scratch.dropped_nodes.capacity(), 0);
    }

    #[test]
    fn repair_rejects_zero_and_tiny_coefficient_noncausal_candidates() {
        let upstream = 1.536_788_790_750_116e-280;
        let bed_upstream = -1.056_721_212_169_289_3e-280;
        let bed_target = -1.920_144_634_908_027e-280;
        for coefficient in [0.0, 1e-320, 1e-300] {
            let candidate = upwind(upstream, bed_upstream, bed_target, coefficient, 1e-25);
            assert!(candidate < upstream, "coefficient={coefficient}");
            assert!(
                !is_causal_candidate(candidate, upstream),
                "coefficient={coefficient}"
            );
        }
    }

    #[test]
    fn settled_edge_certification_rejects_noncausal_candidate_before_skip() {
        let upstream = 1.536_788_790_750_116e-280;
        let candidate = upwind(
            upstream,
            -1.056_721_212_169_289_3e-280,
            -1.920_144_634_908_027e-280,
            0.0,
            1e-25,
        );
        let mut repair_safe = true;
        assert!(!certify_repair_edge(candidate, upstream, &mut repair_safe));
        assert!(!repair_safe);

        let mut causal_repair_safe = true;
        assert!(certify_repair_edge(
            upstream,
            upstream,
            &mut causal_repair_safe
        ));
        assert!(causal_repair_safe);
    }

    #[test]
    fn alternative_witness_requires_an_exact_finite_match() {
        assert!(is_alternative_witness(3.0, 3.0));
        assert!(!is_alternative_witness(3.0_f64.next_up(), 3.0));
        assert!(!is_alternative_witness(f64::INFINITY, f64::INFINITY));
        assert!(!is_alternative_witness(0.0, -0.0));
        assert!(equal_finite_values_have_different_bits(0.0, -0.0));
        assert!(!equal_finite_values_have_different_bits(3.0, 3.0));
        assert!(!equal_finite_values_have_different_bits(
            f64::INFINITY,
            f64::INFINITY
        ));
    }

    #[test]
    fn simultaneous_drops_deduplicate_overlapping_repair_regions() {
        let mut dom = build_line_domain(5, false);
        dom.length.fill(10.0);
        let mut scratch = SweepScratch::new(dom.nodes.len());
        scratch.enable_local_repair();
        scratch.active[1] = true;
        scratch.dropped_nodes.extend([0, 2]);

        prepare_repair_region(&dom, &mut scratch).unwrap();

        assert_eq!(scratch.repair_nodes, vec![1]);
        assert!(scratch.repair_region[1]);
        assert_eq!(
            scratch
                .repair_region
                .iter()
                .filter(|&&in_region| in_region)
                .count(),
            1
        );
    }

    #[test]
    fn local_flotation_repair_accepts_two_cascading_repairs_in_one_shape() {
        for sparse_geometry in [false, true] {
            let mut dom = make_symmetric_irregular_domain();
            for i in 0..dom.nodes.len() {
                dom.phi[i] = if i < 8 { -1.0 } else { 1.0 };
                dom.bed[i] = 0.0;
                dom.c[i] = 0.1;
                dom.area[i] = 1.0e6;
                dom.ocean[i] = false;
                dom.water_depth[i] = 0.0;
            }
            dom.phi[8] = 0.5;
            for (node, bed) in [(0, 1.0), (6, 800.0), (7, 300.0), (8, 2_000.0)] {
                dom.ocean[node] = true;
                dom.bed[node] = -bed;
                dom.water_depth[node] = bed;
            }
            for i in 0..dom.nodes.len() {
                for edge in dom.indptr[i] as usize..dom.indptr[i + 1] as usize {
                    let j = dom.nbr[edge];
                    if j >= 0 {
                        dom.nbr_bed[edge] = dom.bed[j as usize];
                        dom.nbr_ocean[edge] = dom.ocean[j as usize];
                    } else {
                        dom.nbr_bed[edge] = dom.bed[i];
                        dom.nbr_ocean[edge] = dom.ocean[i];
                    }
                }
            }

            let mut scratch = SweepScratch::new(dom.nodes.len());
            scratch.sparse_geometry = sparse_geometry;
            scratch.enable_local_repair();
            scratch.profile = Some(PlasticProfile::default());
            scratch.capture_passes = true;
            let actual = build_shape(&dom, 0.0, 0.0, &mut scratch, None);
            let mut expected_scratch = SweepScratch::new(dom.nodes.len());
            expected_scratch.capture_passes = true;
            let expected = reference::build_shape(&dom, 0.0, 0.0, &mut expected_scratch);

            assert_eq!(actual.active, expected.active, "sparse={sparse_geometry}");
            assert_eq!(
                bits(&actual.depth),
                bits(&expected.depth),
                "sparse={sparse_geometry}"
            );
            assert_eq!(
                bits(&actual.cover),
                bits(&expected.cover),
                "sparse={sparse_geometry}"
            );
            assert_eq!(
                bits(&actual.thickness),
                bits(&expected.thickness),
                "sparse={sparse_geometry}"
            );
            assert_eq!(
                actual.volume.to_bits(),
                expected.volume.to_bits(),
                "sparse={sparse_geometry}"
            );
            for i in 0..dom.nodes.len() {
                if scratch.active[i] {
                    assert_eq!(
                        scratch.surface[i].to_bits(),
                        expected_scratch.surface[i].to_bits(),
                        "surface node={i} sparse={sparse_geometry}"
                    );
                    assert_eq!(
                        scratch.done[i], expected_scratch.done[i],
                        "reachability node={i} sparse={sparse_geometry}"
                    );
                }
            }
            assert_eq!(
                scratch.active, expected_scratch.active,
                "sparse={sparse_geometry}"
            );
            assert_eq!(
                bits(&scratch.phi),
                bits(&expected_scratch.phi),
                "sparse={sparse_geometry}"
            );
            assert_eq!(
                scratch.pass_snapshots, expected_scratch.pass_snapshots,
                "sparse={sparse_geometry}"
            );
            assert_eq!(
                scratch.repair_parent_snapshots.len(),
                scratch.pass_snapshots.len(),
                "repair winner parents are captured for every pass; sparse={sparse_geometry}"
            );
            assert_eq!(scratch.pass_snapshots.len(), 3, "sparse={sparse_geometry}");
            assert_eq!(
                scratch.pass_snapshots[0].dropped_nodes,
                vec![0, 8],
                "sparse={sparse_geometry}"
            );
            let first_drops = &scratch.pass_snapshots[0].dropped_nodes;
            let old_parents = &scratch.repair_parent_snapshots[0];
            let repaired_parents = &scratch.repair_parent_snapshots[1];
            assert!(first_drops.contains(&0), "expected predecessor 0 to drop");
            assert_eq!(
                old_parents[1], 0,
                "node 1 initially depends on dropped node 0"
            );
            assert_eq!(
                old_parents[2], 0,
                "node 2 initially depends on dropped node 0"
            );
            assert_eq!(
                repaired_parents[1],
                u32::MAX,
                "node 1 becomes a newly exposed margin seed"
            );
            assert_eq!(
                repaired_parents[2],
                u32::MAX,
                "node 2 becomes a newly exposed margin seed"
            );
            assert_eq!(
                scratch.pass_snapshots[1].dropped_nodes,
                vec![6],
                "sparse={sparse_geometry}"
            );
            assert_eq!(
                scratch.pass_snapshots[2].dropped_nodes,
                Vec::<usize>::new(),
                "sparse={sparse_geometry}"
            );
            let second_pass = &scratch.pass_snapshots[1];
            assert!(second_pass.sweep_active[6], "repair pass sweeps node 6");
            assert!(
                !second_pass.active[6],
                "node 6 floats out after repair pass"
            );
            assert!(
                second_pass.reachable[6],
                "node 6 was reachable before flotation"
            );
            assert!(f64::from_bits(second_pass.clipped_surface_bits[6]).is_finite());
            let profile = scratch.profile.unwrap();
            assert_eq!(profile.repair_attempts, 2, "sparse={sparse_geometry}");
            assert_eq!(profile.repair_successes, 2, "sparse={sparse_geometry}");
            assert_eq!(profile.repair_full_fallbacks, 0, "sparse={sparse_geometry}");
            assert!(
                profile.repair_invalidated_settled_nodes > 0,
                "sparse={sparse_geometry}"
            );
            assert!(
                profile.repair_alternative_witnesses > 0,
                "sparse={sparse_geometry}"
            );
            assert_eq!(
                profile.repair_causal_failures, 0,
                "sparse={sparse_geometry}"
            );
        }
    }

    fn make_natural_attempt_six_cascade_domain() -> LocalDomain {
        // Each private inactive leaf supplies a t=0.489 margin. Dropped endpoints
        // become phi=-infinity, t=0.5 margins that thin the next inward nodes.
        let node_count = 26;
        let chain_count = 13;
        let mut dom = build_line_domain(node_count + 2, false);
        let mut adjacency = vec![Vec::new(); node_count];
        for node in 0..chain_count {
            if node > 0 {
                adjacency[node].push(node - 1);
            }
            if node + 1 < chain_count {
                adjacency[node].push(node + 1);
            }
            adjacency[node].push(chain_count + node);
            adjacency[chain_count + node].push(node);
        }
        dom.nodes = (0..node_count).collect();
        dom.indptr.clear();
        dom.indptr.push(0);
        dom.nbr.clear();
        dom.length.clear();
        dom.nbr_bed.clear();
        dom.nbr_ocean.clear();
        for neighbors in &adjacency {
            for &neighbor in neighbors {
                dom.nbr.push(neighbor as i32);
                dom.length.push(2_000.0);
                dom.nbr_bed.push(-917.0);
                dom.nbr_ocean.push(true);
            }
            dom.indptr.push(dom.nbr.len() as u32);
        }
        dom.phi[..chain_count].fill(-978.0);
        dom.phi[chain_count..].fill(1_022.0);
        dom.bed.fill(-917.0);
        dom.c.fill(10.0);
        dom.ocean.fill(true);
        dom.water_depth.fill(917.0);
        dom.has_wall = false;
        dom.phi_min = -978.0;
        dom.phi_max = 1_022.0;
        dom
    }

    #[test]
    fn local_flotation_repair_matches_reference_through_attempt_six() {
        for sparse_geometry in [false, true] {
            let dom = make_natural_attempt_six_cascade_domain();
            let mut scratch = SweepScratch::new(dom.nodes.len());
            scratch.sparse_geometry = sparse_geometry;
            scratch.enable_local_repair();
            scratch.profile = Some(PlasticProfile::default());
            scratch.capture_passes = true;
            let mut actual = build_shape(&dom, 0.0, 0.0, &mut scratch, None);
            actual.compute_rates_only(&dom);

            let mut reference_scratch = SweepScratch::new(dom.nodes.len());
            reference_scratch.capture_passes = true;
            let expected = reference::build_shape(&dom, 0.0, 0.0, &mut reference_scratch);
            assert_eq!(scratch.pass_snapshots, reference_scratch.pass_snapshots);
            assert_eq!(scratch.pass_snapshots.len(), ICE_FLOTATION_PASSES + 1);
            let expected_drops = [
                vec![0, 12],
                vec![1, 11],
                vec![2, 10],
                vec![3, 9],
                vec![4, 8],
                vec![5, 7],
                vec![6],
            ];
            for attempt in 0..=ICE_FLOTATION_PASSES {
                assert_eq!(
                    scratch.pass_snapshots[attempt].dropped_nodes,
                    expected_drops[attempt]
                );
            }
            let final_pass = &scratch.pass_snapshots[ICE_FLOTATION_PASSES];
            assert!(
                final_pass.sweep_active[6],
                "center is swept on the final attempt"
            );
            assert!(
                f64::from_bits(final_pass.sweep_depth_bits[6]) > 0.0,
                "center has ice before final-attempt clearing"
            );
            assert_eq!(final_pass.depth_bits[6], 0.0_f64.to_bits());
            assert_eq!(final_pass.cover_bits[6], 0.0_f64.to_bits());
            assert_eq!(bits(&actual.depth), bits(&expected.depth));
            assert_eq!(bits(&actual.cover), bits(&expected.cover));
            assert_eq!(bits(&actual.thickness), bits(&expected.thickness));
            assert_eq!(actual.volume.to_bits(), expected.volume.to_bits());
            assert_eq!(bits(&actual.rate_acc), bits(&expected.rate_acc));
            assert_eq!(bits(&actual.rate_sm), bits(&expected.rate_sm));
            assert_eq!(bits(&actual.rate_bm), bits(&expected.rate_bm));
            assert_eq!(
                expected.volume, 0.0,
                "the final flotation clears all active chain ice; inactive leaves carry no volume"
            );
            let actual_budgets = actual.budget_rates(&dom);
            let expected_budgets = expected.budget_rates(&dom);
            for (actual_budget, expected_budget) in [
                (actual_budgets.0, expected_budgets.0),
                (actual_budgets.1, expected_budgets.1),
                (actual_budgets.2, expected_budgets.2),
            ] {
                assert_eq!(actual_budget.to_bits(), expected_budget.to_bits());
            }
            if sparse_geometry {
                assert!(
                    scratch.sparse_active,
                    "the default sparse threshold should select sparse traversal"
                );
            }
            let profile = scratch.profile.unwrap();
            assert_eq!(profile.repair_attempts, ICE_FLOTATION_PASSES as u64);
            assert_eq!(profile.repair_successes, ICE_FLOTATION_PASSES as u64);
            assert_eq!(profile.repair_full_fallbacks, 0);
            assert_eq!(
                profile.repair_attempts,
                profile.repair_successes + profile.repair_full_fallbacks
            );
        }
    }

    #[test]
    fn floating_node_transition_clears_only_on_the_final_attempt() {
        let dom = build_line_domain(8, false);
        let node = 2;
        let original_phi = -3.0;
        for attempt in 0..=ICE_FLOTATION_PASSES {
            let mut active = vec![true; dom.nodes.len()];
            let mut phi = vec![original_phi; dom.nodes.len()];
            let mut depth = vec![25.0; dom.nodes.len()];
            let mut cover = vec![0.75; dom.nodes.len()];
            let mut dropped_nodes = Vec::new();

            discard_floating_node(
                node,
                attempt,
                true,
                &mut active,
                &mut phi,
                &mut depth,
                &mut cover,
                &mut dropped_nodes,
            );

            assert_eq!(dropped_nodes, vec![node], "attempt {attempt}");
            assert!(!active[node], "attempt {attempt}");
            if attempt < ICE_FLOTATION_PASSES {
                assert_eq!(phi[node], f64::NEG_INFINITY, "attempt {attempt}");
                assert_eq!(depth[node], 25.0, "attempt {attempt}");
                assert_eq!(cover[node], 0.75, "attempt {attempt}");
            } else {
                assert_eq!(phi[node], original_phi, "attempt {attempt}");
                assert!(phi[node].is_finite(), "attempt {attempt}");
                assert_eq!(depth[node], 0.0, "attempt {attempt}");
                assert_eq!(cover[node], 0.0, "attempt {attempt}");
            }
        }
    }

    #[test]
    fn irregular_graph_flotation_matches_reference_dense_and_sparse() {
        let mut dom = make_symmetric_irregular_domain();
        for i in 0..dom.nodes.len() {
            dom.phi[i] = if i < 8 { -1.0 } else { 1.0 };
            dom.bed[i] = 0.0;
            dom.c[i] = 0.1;
            dom.area[i] = 1.0e6;
            dom.ocean[i] = false;
            dom.water_depth[i] = 0.0;
        }
        dom.phi[8] = 0.5;
        // Create an enclosed active component with no margin seed. Its unreachable
        // raw surface is infinity in the oracle; its clipped output is the bed.
        let component = 50..60;
        let old_indptr = dom.indptr.clone();
        let old_nbr = dom.nbr.clone();
        let old_length = dom.length.clone();
        let old_nbr_bed = dom.nbr_bed.clone();
        let old_nbr_ocean = dom.nbr_ocean.clone();
        dom.indptr.clear();
        dom.nbr.clear();
        dom.length.clear();
        dom.nbr_bed.clear();
        dom.nbr_ocean.clear();
        dom.indptr.push(0);
        for i in 0..dom.nodes.len() {
            for edge in old_indptr[i] as usize..old_indptr[i + 1] as usize {
                let neighbor = old_nbr[edge];
                if neighbor >= 0
                    && component.contains(&i) != component.contains(&(neighbor as usize))
                {
                    continue;
                }
                dom.nbr.push(neighbor);
                dom.length.push(old_length[edge]);
                dom.nbr_bed.push(old_nbr_bed[edge]);
                dom.nbr_ocean.push(old_nbr_ocean[edge]);
            }
            dom.indptr.push(dom.nbr.len() as u32);
        }
        for i in component.clone() {
            dom.phi[i] = -1.0;
        }
        dom.ocean[0] = true;
        dom.bed[0] = -1_000.0;
        dom.water_depth[0] = 100_000.0;
        // Node 8 starts outside the active extent but receives spill from node 7.
        // Its deep marine column must be removed by the flotation predicate even
        // though its active flag was already false (#1303).
        dom.ocean[8] = true;
        dom.bed[8] = -2_000.0;
        dom.water_depth[8] = 2_000.0;
        for i in 0..dom.nodes.len() {
            for e in dom.indptr[i] as usize..dom.indptr[i + 1] as usize {
                let j = dom.nbr[e];
                if j >= 0 {
                    dom.nbr_bed[e] = dom.bed[j as usize];
                    dom.nbr_ocean[e] = dom.ocean[j as usize];
                } else {
                    dom.nbr_bed[e] = dom.bed[i];
                    dom.nbr_ocean[e] = dom.ocean[i];
                }
            }
        }

        for sparse_geometry in [false, true] {
            let mut scratch = SweepScratch::new(dom.nodes.len());
            scratch.sparse_geometry = sparse_geometry;
            scratch.enable_local_repair();
            scratch.profile = Some(PlasticProfile::default());
            scratch.capture_passes = true;
            let actual = build_shape(&dom, 0.0, 0.0, &mut scratch, None);
            let mut expected_scratch = SweepScratch::new(dom.nodes.len());
            expected_scratch.capture_passes = true;
            let expected = reference::build_shape(&dom, 0.0, 0.0, &mut expected_scratch);
            assert_eq!(actual.active, expected.active, "sparse={sparse_geometry}");
            assert_eq!(
                bits(&actual.depth),
                bits(&expected.depth),
                "sparse={sparse_geometry}"
            );
            assert_eq!(
                bits(&actual.cover),
                bits(&expected.cover),
                "sparse={sparse_geometry}"
            );
            assert_eq!(
                bits(&actual.thickness),
                bits(&expected.thickness),
                "sparse={sparse_geometry}"
            );
            assert_eq!(
                actual.volume.to_bits(),
                expected.volume.to_bits(),
                "sparse={sparse_geometry}"
            );
            for i in 0..dom.nodes.len() {
                if scratch.active[i] {
                    assert_eq!(
                        scratch.surface[i].to_bits(),
                        expected_scratch.surface[i].to_bits(),
                        "raw surface node={i} sparse={sparse_geometry}"
                    );
                    assert_eq!(
                        scratch.done[i], expected_scratch.done[i],
                        "reachability node={i} sparse={sparse_geometry}"
                    );
                }
            }
            assert_eq!(
                scratch.active, expected_scratch.active,
                "active mask sparse={sparse_geometry}"
            );
            assert_eq!(
                bits(&scratch.phi),
                bits(&expected_scratch.phi),
                "mutable phi sparse={sparse_geometry}"
            );
            assert_eq!(
                scratch.pass_snapshots, expected_scratch.pass_snapshots,
                "pass snapshots sparse={sparse_geometry}"
            );
            assert!(
                scratch.pass_snapshots[0].dropped_nodes.contains(&8),
                "inactive marine spill receiver was not recorded as floating; sparse={sparse_geometry}"
            );
            assert!(!scratch.pass_snapshots[0].active[8]);
            assert_eq!(
                scratch.pass_snapshots[0].phi_bits[8],
                f64::NEG_INFINITY.to_bits(),
                "floating inactive receiver did not alter phi; sparse={sparse_geometry}"
            );
            assert!(
                scratch.pass_snapshots.len() > 1,
                "flotation did not trigger a subsequent pass; sparse={sparse_geometry}"
            );
            for snapshot in &scratch.pass_snapshots {
                assert!(
                    snapshot.active[55],
                    "unseeded component lost active membership"
                );
                assert!(
                    !snapshot.reachable[55],
                    "unseeded component unexpectedly reached"
                );
                let raw = snapshot
                    .raw_surface_bits
                    .iter()
                    .find_map(|&(node, bits)| (node == 55).then_some(bits))
                    .expect("active unseeded component missing from raw surface snapshot");
                assert_eq!(raw, f64::INFINITY.to_bits());
            }
            assert_eq!(scratch.surface[55], dom.bed[55]);
            let profile = scratch.profile.unwrap();
            assert!(profile.seed_ring_nodes > 0, "sparse={sparse_geometry}");
            assert!(profile.floating_nodes > 0, "sparse={sparse_geometry}");
            assert!(profile.repair_attempts > 0, "sparse={sparse_geometry}");
            assert!(profile.repair_successes > 0, "sparse={sparse_geometry}");
        }

        dom.phi[99] = -1.0;
        let wall = (dom.indptr[99] as usize..dom.indptr[100] as usize)
            .find(|&edge| dom.nbr[edge] < 0)
            .expect("irregular fixture has an outer wall edge");
        dom.length[wall] = f64::NAN;
        assert!(!repair_graph_supported(&dom));
        for sparse_geometry in [false, true] {
            let mut scratch = SweepScratch::new(dom.nodes.len());
            scratch.sparse_geometry = sparse_geometry;
            scratch.enable_local_repair();
            scratch.profile = Some(PlasticProfile::default());
            scratch.capture_passes = true;
            let actual = build_shape(&dom, 0.0, 0.0, &mut scratch, None);
            let mut expected_scratch = SweepScratch::new(dom.nodes.len());
            expected_scratch.capture_passes = true;
            let expected = reference::build_shape(&dom, 0.0, 0.0, &mut expected_scratch);
            assert_eq!(
                actual.active, expected.active,
                "NaN wall sparse={sparse_geometry}"
            );
            assert_eq!(
                bits(&actual.depth),
                bits(&expected.depth),
                "NaN wall sparse={sparse_geometry}"
            );
            assert_eq!(
                bits(&actual.cover),
                bits(&expected.cover),
                "NaN wall sparse={sparse_geometry}"
            );
            assert_eq!(
                bits(&actual.thickness),
                bits(&expected.thickness),
                "NaN wall sparse={sparse_geometry}"
            );
            assert_eq!(
                actual.volume.to_bits(),
                expected.volume.to_bits(),
                "NaN wall sparse={sparse_geometry}"
            );
            assert_eq!(
                scratch.pass_snapshots, expected_scratch.pass_snapshots,
                "NaN wall fallback must preserve every flotation pass; sparse={sparse_geometry}"
            );
            assert!(
                scratch.pass_snapshots.len() > 1,
                "NaN wall fixture must exercise a later pass"
            );
            let profile = scratch.profile.unwrap();
            assert!(
                profile.repair_attempts > 0,
                "NaN wall sparse={sparse_geometry}"
            );
            assert_eq!(
                profile.repair_successes, 0,
                "NaN wall sparse={sparse_geometry}"
            );
            assert_eq!(
                profile.repair_full_fallbacks, profile.repair_attempts,
                "NaN wall sparse={sparse_geometry}"
            );
            assert!(
                profile.repair_fallback_unsafe + profile.repair_fallback_unsupported_graph > 0,
                "NaN wall was not rejected as unsafe or unsupported"
            );
            assert_eq!(
                profile.repair_fallback_unsafe
                    + profile.repair_fallback_audit_forced
                    + profile.repair_fallback_unsupported_graph
                    + profile.repair_fallback_oversized_region
                    + profile.repair_fallback_mid_sweep,
                profile.repair_full_fallbacks,
            );
        }
    }

    #[test]
    fn irregular_graph_outside_improvement_on_settled_edge_forces_full_sweep_fallback() {
        for sparse_geometry in [false, true] {
            let mut dom = make_symmetric_irregular_domain();
            for i in 0..dom.nodes.len() {
                dom.phi[i] = if i < 8 { -1.0 } else { 1.0 };
                dom.bed[i] = 0.0;
                dom.c[i] = 0.1;
                dom.area[i] = 1.0e6;
                dom.ocean[i] = false;
                dom.water_depth[i] = 0.0;
            }
            dom.ocean[0] = true;
            dom.bed[0] = -1_000.0;
            dom.water_depth[0] = 100_000.0;
            dom.phi[21] = -1.0;
            dom.phi[22] = -1.0;
            dom.bed[21] = -0.5;
            dom.c[21] = 0.0;
            dom.c[22] = 0.25;
            for i in 0..dom.nodes.len() {
                for edge in dom.indptr[i] as usize..dom.indptr[i + 1] as usize {
                    let j = dom.nbr[edge];
                    if j >= 0 {
                        dom.nbr_bed[edge] = dom.bed[j as usize];
                        dom.nbr_ocean[edge] = dom.ocean[j as usize];
                    } else {
                        dom.nbr_bed[edge] = dom.bed[i];
                        dom.nbr_ocean[edge] = dom.ocean[i];
                    }
                }
            }

            let mut scratch = SweepScratch::new(dom.nodes.len());
            scratch.sparse_geometry = sparse_geometry;
            scratch.enable_local_repair();
            scratch.profile = Some(PlasticProfile::default());
            scratch.capture_passes = true;
            let actual = build_shape(&dom, 0.0, 0.0, &mut scratch, None);
            let mut expected_scratch = SweepScratch::new(dom.nodes.len());
            expected_scratch.capture_passes = true;
            let expected = reference::build_shape(&dom, 0.0, 0.0, &mut expected_scratch);
            assert_eq!(actual.active, expected.active, "sparse={sparse_geometry}");
            assert_eq!(
                bits(&actual.depth),
                bits(&expected.depth),
                "sparse={sparse_geometry}"
            );
            assert_eq!(
                bits(&actual.cover),
                bits(&expected.cover),
                "sparse={sparse_geometry}"
            );
            assert_eq!(
                bits(&actual.thickness),
                bits(&expected.thickness),
                "sparse={sparse_geometry}"
            );
            assert_eq!(
                actual.volume.to_bits(),
                expected.volume.to_bits(),
                "sparse={sparse_geometry}"
            );
            assert_eq!(
                scratch.pass_snapshots,
                expected_scratch.pass_snapshots,
                "unsafe repair fallback must preserve every flotation pass; sparse={sparse_geometry}"
            );
            assert!(
                scratch.pass_snapshots.len() > 1,
                "fixture must exercise a later flotation pass"
            );
            let profile = scratch.profile.unwrap();
            assert!(profile.repair_attempts > 0, "sparse={sparse_geometry}");
            assert!(
                profile.repair_fallback_unsafe > 0,
                "sparse={sparse_geometry}"
            );
            assert!(
                profile.repair_causal_failures > 0,
                "sparse={sparse_geometry}"
            );
            assert_eq!(profile.repair_successes, 0, "sparse={sparse_geometry}");
            assert!(
                profile.repair_fallback_sweep_ns > 0,
                "sparse={sparse_geometry}"
            );
            assert_eq!(
                profile.repair_attempts,
                profile.repair_successes + profile.repair_full_fallbacks,
                "sparse={sparse_geometry}"
            );
            assert_eq!(
                profile.repair_full_fallbacks,
                profile.repair_fallback_unsafe
                    + profile.repair_fallback_audit_forced
                    + profile.repair_fallback_unsupported_graph
                    + profile.repair_fallback_oversized_region
                    + profile.repair_fallback_mid_sweep,
                "sparse={sparse_geometry}"
            );
        }
    }

    #[test]
    fn local_flotation_repair_falls_back_on_opposite_signed_zero_tie() {
        let mut dom = build_line_domain(5, false);
        dom.length.fill(10.0);
        dom.phi.copy_from_slice(&[-3.0, -3.0, 1.0]);
        dom.bed.copy_from_slice(&[0.0, -f64::from_bits(1), -1000.0]);
        dom.c.fill(0.0);
        dom.ocean.copy_from_slice(&[false, false, true]);
        dom.water_depth.copy_from_slice(&[0.0, 0.0, 958.5]);
        for i in 0..dom.nodes.len() {
            for edge in dom.indptr[i] as usize..dom.indptr[i + 1] as usize {
                let neighbor = dom.nbr[edge];
                if neighbor >= 0 {
                    dom.nbr_bed[edge] = dom.bed[neighbor as usize];
                    dom.nbr_ocean[edge] = dom.ocean[neighbor as usize];
                } else {
                    dom.nbr_bed[edge] = if i == 0 { 0.0 } else { dom.bed[i] };
                    dom.nbr_ocean[edge] = false;
                }
            }
        }

        for sparse_geometry in [false, true] {
            let mut actual_scratch = SweepScratch::new(dom.nodes.len());
            actual_scratch.sparse_geometry = sparse_geometry;
            actual_scratch.enable_local_repair();
            actual_scratch.profile = Some(PlasticProfile::default());
            actual_scratch.capture_passes = true;
            let actual = build_shape(&dom, 0.0, -41.5, &mut actual_scratch, None);

            let mut expected_scratch = SweepScratch::new(dom.nodes.len());
            expected_scratch.capture_passes = true;
            let expected = reference::build_shape(&dom, 0.0, -41.5, &mut expected_scratch);
            assert_eq!(
                actual_scratch.pass_snapshots,
                expected_scratch.pass_snapshots
            );
            assert_eq!(actual.active, expected.active);
            assert_eq!(bits(&actual.depth), bits(&expected.depth));
            assert_eq!(bits(&actual.cover), bits(&expected.cover));
            assert_eq!(bits(&actual.thickness), bits(&expected.thickness));
            assert_eq!(actual.volume.to_bits(), expected.volume.to_bits());
            let profile = actual_scratch.profile.unwrap();
            assert!(profile.repair_attempts > 0);
            assert_eq!(profile.repair_successes, 0);
            assert!(profile.repair_unsafe_signed_zero_tie > 0);
            assert_eq!(
                profile.repair_full_fallbacks,
                profile.repair_unsafe_signed_zero_tie
            );
        }
    }

    #[test]
    fn local_flotation_repair_falls_back_on_zero_cost_exterior_tie() {
        let mut dom = build_line_domain(102, false);
        dom.nodes = (0..100).collect();
        dom.indptr = vec![0, 2, 4, 6, 8, 9, 10];
        dom.nbr = vec![5, 1, 0, 2, 1, 3, 2, 4, 3, 0];
        dom.indptr.extend(std::iter::repeat_n(10, 94));
        dom.length = vec![10.0; dom.nbr.len()];
        dom.bed.fill(0.0);
        dom.bed[..6].copy_from_slice(&[0.0, 0.0, 0.0, -f64::from_bits(1), -100.0, -1000.0]);
        dom.phi.fill(100.0);
        dom.phi[..6].copy_from_slice(&[-3.0, -3.0, -3.0, -3.0, -5.0, 1.0]);
        dom.c.fill(0.0);
        dom.area.fill(1.0);
        dom.ocean.fill(false);
        dom.ocean[5] = true;
        dom.water_depth.fill(0.0);
        dom.water_depth[5] = 958.5;
        dom.nbr_bed = dom
            .nbr
            .iter()
            .map(|&j| if j < 0 { 0.0 } else { dom.bed[j as usize] })
            .collect();
        dom.nbr_ocean = dom
            .nbr
            .iter()
            .map(|&j| j >= 0 && dom.ocean[j as usize])
            .collect();
        dom.has_wall = true;

        for sparse_geometry in [false, true] {
            let mut actual_scratch = SweepScratch::new(dom.nodes.len());
            actual_scratch.sparse_geometry = sparse_geometry;
            actual_scratch.enable_local_repair();
            actual_scratch.profile = Some(PlasticProfile::default());
            actual_scratch.capture_passes = true;
            let actual = build_shape(&dom, 0.0, -41.5, &mut actual_scratch, None);
            let mut expected_scratch = SweepScratch::new(dom.nodes.len());
            expected_scratch.capture_passes = true;
            let expected = reference::build_shape(&dom, 0.0, -41.5, &mut expected_scratch);

            assert_eq!(
                actual_scratch.pass_snapshots,
                expected_scratch.pass_snapshots
            );
            assert_eq!(actual.active, expected.active);
            assert_eq!(bits(&actual.depth), bits(&expected.depth));
            assert_eq!(bits(&actual.cover), bits(&expected.cover));
            let profile = actual_scratch.profile.unwrap();
            assert!(
                profile.repair_unsafe_signed_zero_tie > 0,
                "sparse={sparse_geometry}"
            );
            assert_eq!(
                profile.repair_full_fallbacks,
                profile.repair_fallback_unsafe
            );
        }

        dom.c[3] = f64::MAX;
        let mut scratch = SweepScratch::new(dom.nodes.len());
        scratch.enable_local_repair();
        scratch.profile = Some(PlasticProfile::default());
        let actual = build_shape(&dom, 0.0, -41.5, &mut scratch, None);
        let mut expected_scratch = SweepScratch::new(dom.nodes.len());
        let expected = reference::build_shape(&dom, 0.0, -41.5, &mut expected_scratch);
        assert_eq!(actual.active, expected.active);
        assert_eq!(bits(&actual.depth), bits(&expected.depth));
        assert_eq!(bits(&actual.cover), bits(&expected.cover));
        let profile = scratch.profile.unwrap();
        assert!(profile.repair_unsafe_nonfinite_candidate > 0, "{profile:?}");
        assert_eq!(profile.repair_unsafe_noncausal_candidate, 0, "{profile:?}");
    }

    #[test]
    fn local_flotation_repair_falls_back_before_crossing_region_crossover() {
        let mut dom = build_line_domain(7, false);
        dom.length.fill(10.0);
        dom.phi.copy_from_slice(&[-3.0, -3.0, -3.0, -3.0, 1.0]);
        dom.bed.copy_from_slice(&[0.0, 0.0, 0.0, 0.0, -1000.0]);
        dom.c.fill(0.1);
        dom.ocean.fill(false);
        dom.ocean[4] = true;
        dom.water_depth.fill(0.0);
        dom.water_depth[4] = 958.5;
        for i in 0..dom.nodes.len() {
            for edge in dom.indptr[i] as usize..dom.indptr[i + 1] as usize {
                let neighbor = dom.nbr[edge];
                if neighbor >= 0 {
                    dom.nbr_bed[edge] = dom.bed[neighbor as usize];
                    dom.nbr_ocean[edge] = dom.ocean[neighbor as usize];
                } else {
                    dom.nbr_bed[edge] = if i == 0 { 20.0 } else { dom.bed[i] };
                    dom.nbr_ocean[edge] = false;
                }
            }
        }

        let mut actual_scratch = SweepScratch::new(dom.nodes.len());
        actual_scratch.enable_local_repair();
        actual_scratch.profile = Some(PlasticProfile::default());
        actual_scratch.capture_passes = true;
        let actual = build_shape(&dom, 0.0, -41.5, &mut actual_scratch, None);
        let mut expected_scratch = SweepScratch::new(dom.nodes.len());
        expected_scratch.capture_passes = true;
        let expected = reference::build_shape(&dom, 0.0, -41.5, &mut expected_scratch);

        assert_eq!(
            actual_scratch.pass_snapshots,
            expected_scratch.pass_snapshots
        );
        assert_eq!(actual.active, expected.active);
        assert_eq!(bits(&actual.depth), bits(&expected.depth));
        assert_eq!(bits(&actual.cover), bits(&expected.cover));
        assert_eq!(bits(&actual.thickness), bits(&expected.thickness));
        assert_eq!(actual.volume.to_bits(), expected.volume.to_bits());
        let profile = actual_scratch.profile.unwrap();
        assert!(profile.repair_attempts > 0);
        assert_eq!(profile.repair_successes, 0);
        assert!(profile.repair_fallback_oversized_region > 0);
        assert_eq!(profile.repair_fallback_unsafe, 0);
        assert_eq!(profile.repair_exterior_reopened_nodes, 2);
    }

    #[test]
    fn local_flotation_repair_falls_back_when_region_exceeds_crossover() {
        let mut dom = build_line_domain(100, false);
        dom.length.fill(10.0);
        dom.phi.fill(-1.0);
        let mut scratch = SweepScratch::new(dom.nodes.len());
        scratch.enable_local_repair();
        scratch.repair_safe = true;
        scratch.active.fill(true);
        scratch.active[0] = false;
        scratch.dropped_nodes.push(0);
        for i in 1..dom.nodes.len() {
            scratch.repair_parent[i] = (i - 1) as u32;
        }

        assert_eq!(
            prepare_repair_region(&dom, &mut scratch),
            Err(RepairFallbackReason::OversizedRegion)
        );
        assert!(scratch.repair_nodes.is_empty());
        assert!(scratch.repair_region.iter().all(|&in_region| !in_region));
    }

    #[test]
    fn audit_mode_records_its_forced_full_sweep_fallback_separately() {
        let dom = build_line_domain(8, false);
        let mut scratch = SweepScratch::new(dom.nodes.len());
        scratch.enable_local_repair();
        scratch.audit_enabled = true;
        scratch.repair_safe = false;
        scratch.repair_unsafe_cause = Some(UnsafeRepairCause::DepthClip);
        scratch.dropped_nodes.push(0);
        let reason = prepare_repair_region(&dom, &mut scratch).unwrap_err();
        assert_eq!(reason, RepairFallbackReason::AuditForced);
        let mut profile = PlasticProfile::default();
        record_repair_fallback(&mut profile, reason);
        assert_eq!(profile.repair_full_fallbacks, 1);
        assert_eq!(profile.repair_fallback_audit_forced, 1);
        assert_eq!(profile.repair_fallback_unsafe, 0);
        assert_eq!(profile.repair_fallback_unsupported_graph, 0);
    }

    #[test]
    fn local_flotation_repair_reopens_exterior_improvements_and_propagates() {
        let mut dom = build_line_domain(100, false);
        dom.phi.fill(-1.0);
        dom.bed.fill(0.0);
        dom.c.fill(0.1);
        dom.length.fill(10.0);
        for i in 0..dom.nodes.len() {
            for edge in dom.indptr[i] as usize..dom.indptr[i + 1] as usize {
                let neighbor = dom.nbr[edge];
                if neighbor >= 0 {
                    dom.nbr_bed[edge] = dom.bed[neighbor as usize];
                }
            }
        }
        let mut scratch = SweepScratch::new(dom.nodes.len());
        scratch.active.fill(true);
        scratch.phi.copy_from_slice(&dom.phi);
        scratch.profile = Some(PlasticProfile::default());
        scratch.enable_local_repair();
        let mut depth = Vec::new();
        let mut cover = Vec::new();
        assert!(plastic_sweep::<false>(
            &dom,
            0.0,
            0.0,
            GLACIER_MAX_DEPTH_M,
            &mut scratch,
            &mut depth,
            &mut cover,
            false,
        ));

        let affected = dom.nodes.len() / 2;
        dom.bed[affected] = -1.0e6;
        for i in 0..dom.nodes.len() {
            for edge in dom.indptr[i] as usize..dom.indptr[i + 1] as usize {
                let neighbor = dom.nbr[edge];
                if neighbor >= 0 {
                    dom.nbr_bed[edge] = dom.bed[neighbor as usize];
                }
            }
        }
        scratch.repair_nodes.push(affected);
        scratch.repair_region[affected] = true;
        assert!(plastic_sweep::<false>(
            &dom,
            0.0,
            0.0,
            GLACIER_MAX_DEPTH_M,
            &mut scratch,
            &mut depth,
            &mut cover,
            true,
        ));

        let mut expected_scratch = SweepScratch::new(dom.nodes.len());
        let expected = reference::build_shape(&dom, 0.0, 0.0, &mut expected_scratch);
        for i in 0..dom.nodes.len() {
            if scratch.active[i] {
                assert_eq!(
                    scratch.surface[i].to_bits(),
                    expected_scratch.surface[i].to_bits(),
                    "raw surface node={i}"
                );
            }
        }
        assert_eq!(bits(&depth), bits(&expected.depth));
        assert_eq!(bits(&cover), bits(&expected.cover));
        let profile = scratch.profile.unwrap();
        assert!(profile.repair_outside_improvements > 0);
        assert!(profile.repair_exterior_reopened_nodes > 0);
    }

    #[test]
    fn nonfinite_phi_uses_dense_active_selection() {
        let mut dom = build_line_domain(20, false);
        dom.phi[0] = f64::NEG_INFINITY;
        dom.phi[1] = f64::INFINITY;
        dom.phi[2] = f64::from_bits(0x7ff8_0000_0000_1303);
        dom.phi[3] = f64::from_bits(0xfff8_0000_0000_1303);
        let mut scratch = SweepScratch::new(dom.nodes.len());

        for d in [0.0, f64::INFINITY, f64::NEG_INFINITY, f64::NAN] {
            assert!(!prepare_active_indices(&dom, d, &mut scratch));
            assert!(scratch.active_indices.is_empty());
            assert_eq!(
                scratch.active,
                (0..dom.nodes.len())
                    .map(|i| dom.phi[i] <= d)
                    .collect::<Vec<_>>()
            );
        }
    }

    #[test]
    fn sparse_volume_matches_dense_dot_and_keeps_touched_order() {
        let dom = build_line_domain(20, false);
        let mut scratch = SweepScratch::new(dom.nodes.len());
        scratch.profile = Some(PlasticProfile::default());
        let shape = build_shape(&dom, dom.phi_min + 12.0, 0.0, &mut scratch, None);
        let dense_volume = compensated_dot(&shape.depth, &dom.area);
        assert_eq!(shape.volume.to_bits(), dense_volume.to_bits());
        assert!(shape
            .touched_indices
            .windows(2)
            .all(|pair| pair[0] < pair[1]));
        assert_eq!(
            scratch.profile.as_ref().unwrap().sparse_reduction_fallbacks,
            0
        );
        assert!(scratch.profile.as_ref().unwrap().sparse_active_indices > 0);
    }

    #[test]
    fn nonfinite_area_uses_dense_volume_reduction() {
        let mut dom = build_line_domain(20, false);
        dom.area[0] = f64::INFINITY;
        dom.area_is_finite = false;
        let mut scratch = SweepScratch::new(dom.nodes.len());
        scratch.profile = Some(PlasticProfile::default());
        let actual = build_shape(&dom, dom.phi_min + 12.0, 0.0, &mut scratch, None);
        let expected = reference::build_shape(
            &dom,
            dom.phi_min + 12.0,
            0.0,
            &mut SweepScratch::new(dom.nodes.len()),
        );
        assert_eq!(actual.volume.to_bits(), expected.volume.to_bits());
        assert_eq!(
            scratch.profile.as_ref().unwrap().sparse_reduction_fallbacks,
            1
        );
    }

    #[test]
    fn zero_degree_domain_matches_frozen_reference() {
        let mut dom = build_line_domain(20, false);
        dom.indptr.fill(0);
        dom.nbr.clear();
        dom.length.clear();
        dom.nbr_bed.clear();
        dom.nbr_ocean.clear();
        let mut scratch = SweepScratch::new(dom.nodes.len());
        let actual = build_shape(&dom, dom.phi_min + 12.0, 0.0, &mut scratch, None);
        let expected = reference::build_shape(
            &dom,
            dom.phi_min + 12.0,
            0.0,
            &mut SweepScratch::new(dom.nodes.len()),
        );
        assert_eq!(actual.active, expected.active);
        assert_eq!(bits(&actual.depth), bits(&expected.depth));
        assert_eq!(bits(&actual.cover), bits(&expected.cover));
        assert_eq!(bits(&actual.thickness), bits(&expected.thickness));
        assert_eq!(actual.volume.to_bits(), expected.volume.to_bits());
    }

    #[test]
    fn scalar_trials_keep_bit_keys_and_upgrade_budgets_once() {
        let dom = build_line_domain(20, false);
        let mut cache = ShapeCache::new(&dom, 0.0, true, true, true);
        let positive = cache.volume(0.0);
        let original = cache.shape(0.0).clone();
        assert!(!original.scatter_rates_ready);
        assert!(original.rate_sm.is_empty() && original.rate_bm.is_empty());
        let negative = cache.volume(-0.0);
        assert_eq!(positive.to_bits(), negative.to_bits());
        assert_eq!(cache.scalars.len(), 2);
        assert_ne!(0.0_f64.to_bits(), (-0.0_f64).to_bits());

        let rebuilds_before_upgrade = cache
            .scratch
            .profile
            .as_ref()
            .unwrap()
            .scalar_geometry_rebuilds;
        let first = cache.budget_rates(0.0);
        let rebuilds_after_upgrade = cache
            .scratch
            .profile
            .as_ref()
            .unwrap()
            .scalar_geometry_rebuilds;
        let second = cache.budget_rates(0.0);
        assert_eq!(first.0.to_bits(), second.0.to_bits());
        assert_eq!(first.1.to_bits(), second.1.to_bits());
        assert_eq!(first.2.to_bits(), second.2.to_bits());
        assert_eq!(cache.scratch.profile.as_ref().unwrap().budget_cache_hits, 1);
        assert_eq!(rebuilds_after_upgrade, rebuilds_before_upgrade + 1);
        assert!(cache.scalars[&0.0_f64.to_bits()].budgets.is_some());
        let rebuilt = cache.shape(0.0);
        assert_eq!(rebuilt.d.to_bits(), original.d.to_bits());
        assert_eq!(rebuilt.active, original.active);
        assert_eq!(bits(&rebuilt.thickness), bits(&original.thickness));
        assert_eq!(bits(&rebuilt.depth), bits(&original.depth));
        assert_eq!(bits(&rebuilt.cover), bits(&original.cover));
        assert!(rebuilt.scatter_rates_ready);
        assert!(rebuilt.acc_rates_ready);
        assert_eq!(rebuilt.rate_acc.len(), dom.nodes.len());
        assert_eq!(rebuilt.rate_sm.len(), dom.nodes.len());
        assert_eq!(rebuilt.rate_bm.len(), dom.nodes.len());
        let hits = cache.scratch.profile.as_ref().unwrap().hits;
        assert_eq!(cache.volume(0.0).to_bits(), positive.to_bits());
        assert_eq!(cache.scratch.profile.as_ref().unwrap().hits, hits + 1);
    }

    #[test]
    fn volume_only_trials_defer_node_rates_until_one_budget_upgrade() {
        let dom = build_line_domain(20, true);
        let mut cache = ShapeCache::new(&dom, 0.0, true, true, true);
        let d_min = dom.phi_min - 1.0;
        let d0 = d_min + 20.0;
        let d1 = d_min + 40.0;

        let volume0 = cache.volume(d0);
        let volume1 = cache.volume(d1);
        assert!(volume0 >= 0.0 && volume1 >= 0.0);
        assert_eq!(cache.scratch.profile.as_ref().unwrap().rate_loop_ns, 0);
        assert_eq!(
            cache.scratch.profile.as_ref().unwrap().covered_rate_calls,
            0
        );
        assert_eq!(cache.scratch.profile.as_ref().unwrap().bare_rate_calls, 0);
        assert_eq!(cache.scratch.profile.as_ref().unwrap().extent_rate_calls, 0);
        assert!(!cache.shape(d1).scatter_rates_ready);

        let first = cache.budget_rates(d1);
        let rate_ns = cache.scratch.profile.as_ref().unwrap().rate_loop_ns;
        assert!(rate_ns > 0);
        assert_eq!(cache.scratch.profile.as_ref().unwrap().budget_reductions, 1);
        assert_eq!(
            cache.scratch.profile.as_ref().unwrap().covered_rate_calls
                + cache.scratch.profile.as_ref().unwrap().bare_rate_calls,
            dom.nodes.len() as u64
        );
        assert_eq!(cache.shape(d1).rate_acc.len(), dom.nodes.len());
        assert_eq!(cache.shape(d1).rate_sm.len(), dom.nodes.len());
        assert_eq!(cache.shape(d1).rate_bm.len(), dom.nodes.len());

        let second = cache.budget_rates(d1);
        assert_eq!(first.0.to_bits(), second.0.to_bits());
        assert_eq!(first.1.to_bits(), second.1.to_bits());
        assert_eq!(first.2.to_bits(), second.2.to_bits());
        assert_eq!(
            cache.scratch.profile.as_ref().unwrap().rate_loop_ns,
            rate_ns
        );
        assert_eq!(cache.scratch.profile.as_ref().unwrap().budget_cache_hits, 1);
    }

    #[test]
    fn lazy_rate_buffers_reuse_capacity_after_geometry_rebuild() {
        let dom = build_line_domain(20, true);
        let mut cache = ShapeCache::new(&dom, 0.0, false, true, true);
        let d0 = dom.phi_min - 1.0;
        let _ = cache.volume(d0);
        let _ = cache.budget_rates(d0);
        let rate_ptrs = {
            let shape = cache.shape(d0);
            (shape.rate_sm.as_ptr(), shape.rate_bm.as_ptr())
        };

        let d1 = d0 + 20.0;
        let _ = cache.volume(d1);
        assert!(!cache.shape(d1).scatter_rates_ready);
        assert_eq!(
            (
                cache.shape(d1).rate_sm.as_ptr(),
                cache.shape(d1).rate_bm.as_ptr()
            ),
            rate_ptrs
        );
        let _ = cache.budget_rates(d1);
        assert!(cache.shape(d1).scatter_rates_ready);
        assert_eq!(
            (
                cache.shape(d1).rate_sm.as_ptr(),
                cache.shape(d1).rate_bm.as_ptr()
            ),
            rate_ptrs
        );
    }

    #[test]
    fn cached_budget_geometry_rebuild_materializes_scatter_rates() {
        let dom = build_line_domain(20, true);
        let mut cache = ShapeCache::new(&dom, 0.0, false, true, true);
        let d0 = dom.phi_min - 1.0;
        let expected = cache.budget_rates(d0);
        let d1 = d0 + 20.0;
        let _ = cache.volume(d1);

        let rebuilt = cache.shape(d0);
        assert!(rebuilt.scatter_rates_ready);
        assert_eq!(rebuilt.rate_sm.len(), dom.nodes.len());
        assert_eq!(rebuilt.rate_bm.len(), dom.nodes.len());
        let actual = cache.budget_rates(d0);
        assert_eq!(actual.0.to_bits(), expected.0.to_bits());
        assert_eq!(actual.1.to_bits(), expected.1.to_bits());
        assert_eq!(actual.2.to_bits(), expected.2.to_bits());
    }

    #[test]
    fn lazy_budget_without_accumulation_vector_matches_eager_and_can_recover() {
        let dom = build_line_domain(20, true);
        let d = dom.phi_min + 19.0;
        let mut eager = build_shape(&dom, d, 0.0, &mut SweepScratch::new(dom.nodes.len()), None);
        eager.compute_rates_only(&dom);
        let expected = eager.budget_rates(&dom);

        let mut lazy = build_shape(&dom, d, 0.0, &mut SweepScratch::new(dom.nodes.len()), None);
        let first = lazy.upgrade_rates_and_budget(&dom, false);
        assert!(lazy.rate_acc.is_empty());
        assert!(!lazy.acc_rates_ready);
        assert_eq!(bits(&lazy.rate_sm), bits(&eager.rate_sm));
        assert_eq!(bits(&lazy.rate_bm), bits(&eager.rate_bm));
        assert_eq!(first.0.to_bits(), expected.0.to_bits());
        assert_eq!(first.1.to_bits(), expected.1.to_bits());
        assert_eq!(first.2.to_bits(), expected.2.to_bits());
        assert!(lazy.scatter_rates_ready);

        let recovered = lazy.upgrade_rates_and_budget(&dom, true);
        assert_eq!(recovered.0.to_bits(), expected.0.to_bits());
        assert_eq!(recovered.1.to_bits(), expected.1.to_bits());
        assert_eq!(recovered.2.to_bits(), expected.2.to_bits());
        assert_eq!(lazy.rate_acc.len(), dom.nodes.len());
    }

    #[test]
    fn uncached_trials_reuse_working_and_displaced_endpoint_buffers() {
        let dom = build_line_domain(20, false);
        let mut cache = ShapeCache::new(&dom, 0.0, false, false, true);
        let d0 = dom.phi_min - 1.0;
        let _ = cache.volume(d0);
        let working_ptrs = {
            let shape = cache.shape(d0);
            (
                shape.active.as_ptr(),
                shape.thickness.as_ptr(),
                shape.depth.as_ptr(),
                shape.cover.as_ptr(),
            )
        };

        let d1 = d0 + 20.0;
        let _ = cache.volume(d1);
        let reused_ptrs = {
            let shape = cache.shape(d1);
            (
                shape.active.as_ptr(),
                shape.thickness.as_ptr(),
                shape.depth.as_ptr(),
                shape.cover.as_ptr(),
            )
        };
        assert_eq!(reused_ptrs, working_ptrs);
        cache.retain(d1, 0);

        let d2 = d1 + 20.0;
        let _ = cache.volume(d2);
        let displaced_ptrs = {
            let shape = cache.shape(d2);
            (
                shape.active.as_ptr(),
                shape.thickness.as_ptr(),
                shape.depth.as_ptr(),
                shape.cover.as_ptr(),
            )
        };
        cache.retain(d2, 1);

        let d3 = d2 + 20.0;
        let _ = cache.volume(d3);
        cache.retain(d3, 1);
        let d4 = d3 + 20.0;
        let _ = cache.volume(d4);
        let recycled_ptrs = {
            let shape = cache.shape(d4);
            (
                shape.active.as_ptr(),
                shape.thickness.as_ptr(),
                shape.depth.as_ptr(),
                shape.cover.as_ptr(),
            )
        };
        assert_eq!(recycled_ptrs, displaced_ptrs);
    }

    #[test]
    fn moving_endpoint_into_empty_slot_preserves_working_trial_buffers() {
        let dom = build_line_domain(20, false);
        let mut cache = ShapeCache::new(&dom, 0.0, false, false, true);
        let d0 = dom.phi_min - 1.0;
        let _ = cache.volume(d0);
        cache.retain(d0, 0);

        let short_trial = d0 + 10.0;
        let _ = cache.volume(short_trial);
        let working_ptrs = {
            let shape = cache.shape(short_trial);
            (
                shape.active.as_ptr(),
                shape.thickness.as_ptr(),
                shape.depth.as_ptr(),
                shape.cover.as_ptr(),
            )
        };

        // This is the downward bracket handoff: d0 moves from lower slot 0
        // to upper slot 1 while the short trial remains useful scratch.
        cache.retain(d0, 1);
        assert_eq!(
            cache.working.as_ref().map(|(key, _)| *key),
            Some(short_trial.to_bits())
        );

        let next_trial = short_trial + 10.0;
        let _ = cache.volume(next_trial);
        let reused_ptrs = {
            let shape = cache.shape(next_trial);
            (
                shape.active.as_ptr(),
                shape.thickness.as_ptr(),
                shape.depth.as_ptr(),
                shape.cover.as_ptr(),
            )
        };
        assert_eq!(reused_ptrs, working_ptrs);
    }

    #[test]
    fn holds_from_geometry_survives_intervening_scalar_probes() {
        let dom = build_line_domain(20, false);
        let mut cache = ShapeCache::new(&dom, 0.0, false, false, true);
        let d_min = dom.phi_min - 1.0;
        let hold = d_min + 40.0;
        let hold_volume = cache.volume(hold);
        let mut short = VolumeShortfall {
            cache: &mut cache,
            volume_m3: hold_volume,
            short_up_to: d_min,
            holds_from: f64::INFINITY,
        };
        assert!(!short.is_short(hold));
        let held_bits = hold.to_bits();
        let _ = short.cache.volume(hold + 20.0);
        let _ = short.cache.volume(hold + 40.0);
        assert!(!short.is_short(hold));
        assert_eq!(short.cache.endpoints[0].as_ref().unwrap().0, held_bits);
        assert_eq!(
            short.cache.shape(hold).volume.to_bits(),
            hold_volume.to_bits()
        );
    }

    #[test]
    fn shortfall_bound_comparisons_keep_numeric_signed_zero_semantics() {
        let dom = build_line_domain(20, false);
        let mut cache = ShapeCache::new(&dom, 0.0, false, false, true);
        let mut short = VolumeShortfall {
            cache: &mut cache,
            volume_m3: 1.0,
            short_up_to: 0.0,
            holds_from: f64::INFINITY,
        };
        assert!(short.is_short(-0.0));
        short.short_up_to = -1.0;
        short.holds_from = 0.0;
        assert!(!short.is_short(-0.0));
        assert_eq!(short.cache.scalars.len(), 0);
    }

    #[test]
    fn short_d_max_and_saturated_root_retain_the_real_endpoint() {
        let dom = build_line_domain(20, false);
        let d_min = dom.phi_min - 1.0;
        let d_max = (dom.phi_max - 0.0).max(d_min);
        let mut cache = ShapeCache::new(&dom, 0.0, false, false, true);
        assert_eq!(
            volume_extent(&mut cache, f64::MAX, d_min, d_max, 10.0, None).to_bits(),
            d_max.to_bits()
        );
        assert_eq!(cache.endpoints[0].as_ref().unwrap().0, d_max.to_bits());

        let expected = reference::solve_plastic_body(&dom, 1.0e30, 0.001, 0.0, 10.0, None);
        for lazy_rates in [false, true] {
            for keep_acc in [false, true] {
                if !lazy_rates && keep_acc {
                    continue;
                }
                let (actual, profile) = solve_plastic_body(
                    &dom, 1.0e30, 0.001, 0.0, 10.0, None, true, lazy_rates, keep_acc,
                );
                let profile = profile.unwrap();
                assert!(actual.5);
                assert_eq!(profile.saturated_roots, 1);
                assert_eq!(profile.final_budget_cache_hits, 1);
                assert_eq!(profile.final_budget_reductions, 0);
                assert!(profile.budget_reductions > 0);
                assert_eq!(profile.peak_cached_shapes, 1);
                assert!(actual.0.scatter_rates_ready);
                assert_eq!(actual.0.acc_rates_ready, !lazy_rates || keep_acc);
                assert_eq!(actual.0.d.to_bits(), expected.0.d.to_bits());
                for (actual_values, expected_values) in [
                    (&actual.0.depth, &expected.0.depth),
                    (&actual.0.cover, &expected.0.cover),
                    (&actual.0.rate_sm, &expected.0.rate_sm),
                    (&actual.0.rate_bm, &expected.0.rate_bm),
                ] {
                    assert_eq!(bits(actual_values), bits(expected_values));
                }
                if actual.0.acc_rates_ready {
                    assert_eq!(bits(&actual.0.rate_acc), bits(&expected.0.rate_acc));
                } else {
                    assert!(actual.0.rate_acc.is_empty());
                }
                assert_eq!(
                    (actual.1.to_bits(), actual.2.to_bits(), actual.3.to_bits()),
                    (
                        expected.1.to_bits(),
                        expected.2.to_bits(),
                        expected.3.to_bits()
                    )
                );
            }
        }
    }

    #[test]
    fn covered_zero_thickness_keeps_bare_rate_contribution() {
        let dom = build_line_domain(8, false);
        let n = dom.nodes.len();
        let shape = IceShape {
            d: 0.0,
            active: vec![false; n],
            thickness: vec![0.0; n],
            depth: vec![0.0; n],
            cover: vec![1.0; n],
            touched_indices: (0..n).collect(),
            volume: 0.0,
            sparse_reductions: false,
            rate_acc: dom.bare_acc.clone(),
            rate_sm: dom.bare_sm.clone(),
            rate_bm: vec![0.0; n],
            scatter_rates_ready: true,
            acc_rates_ready: true,
        };
        let (acc, sm, bm) = shape.budget_rates(&dom);
        let mut expected_acc = NeumaierSum::default();
        let mut expected_sm = NeumaierSum::default();
        for i in 0..n {
            expected_acc.add(dom.area[i] * dom.bare_acc[i]);
            expected_sm.add(dom.area[i] * dom.bare_sm[i]);
        }
        assert_eq!(acc.to_bits(), expected_acc.finish().to_bits());
        assert_eq!(sm.to_bits(), expected_sm.finish().to_bits());
        assert_eq!(bm.to_bits(), 0.0_f64.to_bits());
    }

    #[test]
    fn sparse_budget_reduction_skips_exact_zeros_without_reordering() {
        let mut dom = build_line_domain(20, false);
        let n = dom.nodes.len();
        dom.bare_acc.fill(0.0);
        dom.bare_sm.fill(0.0);
        dom.bare_acc[2] = 2.0;
        dom.bare_sm[2] = 1.0;
        dom.bare_acc[11] = 3.0;
        dom.bare_sm[11] = 1.0;
        let mut shape = IceShape {
            d: 0.0,
            active: vec![false; n],
            thickness: vec![0.0; n],
            depth: vec![0.0; n],
            cover: vec![0.0; n],
            touched_indices: (0..n).collect(),
            volume: 0.0,
            sparse_reductions: false,
            rate_acc: vec![0.0; n],
            rate_sm: vec![0.0; n],
            rate_bm: vec![0.0; n],
            scatter_rates_ready: true,
            acc_rates_ready: true,
        };
        shape.cover[3] = 1.0;
        shape.cover[7] = 0.5;
        shape.cover[10] = 1.0;
        shape.rate_acc[3] = 4.0;
        shape.rate_sm[7] = 2.0;
        shape.rate_bm[10] = 3.0;
        let dense = shape.budget_rates(&dom);
        shape.sparse_reductions = true;
        let (sparse, skipped) = shape.budget_rates_sparse(&dom);
        assert_eq!(sparse.0.to_bits(), dense.0.to_bits());
        assert_eq!(sparse.1.to_bits(), dense.1.to_bits());
        assert_eq!(sparse.2.to_bits(), dense.2.to_bits());
        assert!(skipped > 0);

        shape.cover[0] = 0.0;
        shape.rate_acc[0] = f64::INFINITY;
        let dense_nonfinite = shape.budget_rates(&dom);
        let (sparse_nonfinite, _) = shape.budget_rates_sparse(&dom);
        assert_eq!(sparse_nonfinite.0.is_nan(), dense_nonfinite.0.is_nan());
    }

    #[test]
    fn audit_off_sweep_matches_audited_sweep() {
        let dom = build_line_domain(20, false);
        let mut without_audit = SweepScratch::new(dom.nodes.len());
        without_audit.active.fill(true);
        without_audit.active_indices = (0..dom.nodes.len()).collect();
        without_audit.profile = Some(PlasticProfile::default());
        let mut depth_plain = Vec::new();
        let mut cover_plain = Vec::new();
        plastic_sweep::<false>(
            &dom,
            0.0,
            0.0,
            GLACIER_MAX_DEPTH_M,
            &mut without_audit,
            &mut depth_plain,
            &mut cover_plain,
            false,
        );

        let mut with_audit = SweepScratch::new(dom.nodes.len());
        with_audit.active.fill(true);
        with_audit.active_indices = (0..dom.nodes.len()).collect();
        with_audit.profile = Some(PlasticProfile::default());
        let mut depth_audit = Vec::new();
        let mut cover_audit = Vec::new();
        plastic_sweep::<true>(
            &dom,
            0.0,
            0.0,
            GLACIER_MAX_DEPTH_M,
            &mut with_audit,
            &mut depth_audit,
            &mut cover_audit,
            false,
        );
        assert_eq!(bits(&depth_plain), bits(&depth_audit));
        assert_eq!(bits(&cover_plain), bits(&cover_audit));
        assert_eq!(without_audit.profile.unwrap().shadow_edges, 0);
        assert!(with_audit.profile.unwrap().shadow_edges > 0);
    }

    #[test]
    fn audit_shadow_ignores_inactive_stale_done_entries() {
        let dom = build_line_domain(20, false);
        let active_indices: Vec<_> = (0..dom.nodes.len()).step_by(2).collect();
        let mut fresh = SweepScratch::new(dom.nodes.len());
        let mut stale = SweepScratch::new(dom.nodes.len());
        for scratch in [&mut fresh, &mut stale] {
            scratch.phi.copy_from_slice(&dom.phi);
            scratch.active_indices.clone_from(&active_indices);
            for &i in &active_indices {
                scratch.active[i] = true;
            }
            scratch.profile = Some(PlasticProfile::default());
        }
        for i in 0..dom.nodes.len() {
            if !stale.active[i] {
                stale.done[i] = true;
                stale.surface[i] = dom.bed[i] + 1.0;
            }
        }

        let (mut fresh_depth, mut fresh_cover) = (Vec::new(), Vec::new());
        let (mut stale_depth, mut stale_cover) = (Vec::new(), Vec::new());
        plastic_sweep::<true>(
            &dom,
            0.0,
            0.0,
            GLACIER_MAX_DEPTH_M,
            &mut fresh,
            &mut fresh_depth,
            &mut fresh_cover,
            false,
        );
        plastic_sweep::<true>(
            &dom,
            0.0,
            0.0,
            GLACIER_MAX_DEPTH_M,
            &mut stale,
            &mut stale_depth,
            &mut stale_cover,
            false,
        );

        assert_eq!(bits(&fresh_depth), bits(&stale_depth));
        assert_eq!(bits(&fresh_cover), bits(&stale_cover));
        let fresh_profile = fresh.profile.unwrap();
        let stale_profile = stale.profile.unwrap();
        assert_eq!(fresh_profile.shadow_edges, stale_profile.shadow_edges);
        assert_eq!(
            fresh_profile.shadow_noncausal,
            stale_profile.shadow_noncausal
        );
        assert_eq!(
            fresh_profile.shadow_nonfinite,
            stale_profile.shadow_nonfinite
        );
    }

    #[test]
    fn frozen_reference_covers_flotation_repasses() {
        let mut dom = build_line_domain(20, false);
        dom.bed.fill(-1000.0);
        dom.water_depth.fill(1000.0);
        dom.ocean.fill(true);
        let opening = 1.0e12;
        let expected = reference::solve_plastic_body(&dom, opening, 0.001, 0.0, 10.0, None);
        for sparse_geometry in [false, true] {
            for lazy_rates in [false, true] {
                for keep_acc in [false, true] {
                    if !lazy_rates && keep_acc {
                        continue;
                    }
                    let (actual, profile) = solve_plastic_body_with_sparse(
                        &dom,
                        opening,
                        0.001,
                        0.0,
                        10.0,
                        None,
                        true,
                        lazy_rates,
                        keep_acc,
                        sparse_geometry,
                        true,
                    );
                    let profile = profile.unwrap();
                    assert!(profile.flotation_attempt_histogram[1..].iter().sum::<u64>() > 0);
                    assert!(actual.0.scatter_rates_ready);
                    assert_eq!(actual.0.acc_rates_ready, !lazy_rates || keep_acc);
                    assert_eq!(actual.0.d.to_bits(), expected.0.d.to_bits());
                    assert_eq!(actual.0.active, expected.0.active);
                    assert_eq!(actual.0.volume.to_bits(), expected.0.volume.to_bits());
                    for (a, b) in [
                        (&actual.0.depth, &expected.0.depth),
                        (&actual.0.cover, &expected.0.cover),
                        (&actual.0.thickness, &expected.0.thickness),
                        (&actual.0.rate_sm, &expected.0.rate_sm),
                        (&actual.0.rate_bm, &expected.0.rate_bm),
                    ] {
                        assert_eq!(bits(a), bits(b));
                    }
                    if actual.0.acc_rates_ready {
                        assert_eq!(bits(&actual.0.rate_acc), bits(&expected.0.rate_acc));
                    } else {
                        assert!(actual.0.rate_acc.is_empty());
                    }
                    assert!(profile.repair_attempts > 0);
                    assert_eq!(
                        profile.repair_attempts,
                        profile.repair_successes + profile.repair_full_fallbacks
                    );
                    for (actual_budget, expected_budget) in [
                        (actual.1, expected.1),
                        (actual.2, expected.2),
                        (actual.3, expected.3),
                        (actual.4, expected.4),
                    ] {
                        assert_eq!(actual_budget.to_bits(), expected_budget.to_bits());
                    }
                    assert_eq!(actual.5, expected.5);
                }
            }
        }
    }

    #[test]
    fn frozen_whole_solver_oracle_accepts_local_repair() {
        let mut dom = make_symmetric_irregular_domain();
        dom.phi.fill(-1.0);
        dom.phi[1] = 0.0;
        dom.phi[2] = 1.0;
        dom.bed.fill(0.0);
        dom.c.fill(0.1);
        dom.area.fill(1.0e6);
        dom.length.fill(10.0);
        dom.ocean.fill(false);
        dom.water_depth.fill(0.0);
        dom.ocean[0] = true;
        dom.bed[0] = -1_000.0;
        dom.water_depth[0] = 100_000.0;
        for i in 0..dom.nodes.len() {
            for edge in dom.indptr[i] as usize..dom.indptr[i + 1] as usize {
                let neighbor = dom.nbr[edge];
                if neighbor >= 0 {
                    let neighbor = neighbor as usize;
                    dom.nbr_bed[edge] = dom.bed[neighbor];
                    dom.nbr_ocean[edge] = dom.ocean[neighbor];
                } else {
                    dom.nbr_bed[edge] = dom.bed[i];
                    dom.nbr_ocean[edge] = dom.ocean[i];
                }
            }
        }
        let dt_myr = 0.001;
        let shape_at_zero =
            reference::build_shape(&dom, 0.0, 0.0, &mut SweepScratch::new(dom.nodes.len()));
        let (acc_rate, sm_rate, bm_rate) = shape_at_zero.budget_rates(&dom);
        let opening = shape_at_zero.volume - dt_myr * (acc_rate - sm_rate - bm_rate);
        for sparse_geometry in [false, true] {
            for (lazy_rates, keep_acc) in [(false, false), (true, false), (true, true)] {
                let (actual, profile, selected_trial_repairs) =
                    solve_plastic_body_with_sparse_audit_override(
                        DomainAccess::Shared(&dom),
                        None,
                        opening,
                        dt_myr,
                        0.0,
                        10.0,
                        Some(0.0),
                        true,
                        lazy_rates,
                        keep_acc,
                        sparse_geometry,
                        true,
                        Some(false),
                        false,
                        true,
                    );
                let (
                    expected,
                    expected_acc,
                    expected_sm,
                    expected_bm,
                    expected_excess,
                    expected_sat,
                ) = reference::solve_plastic_body(&dom, opening, dt_myr, 0.0, 10.0, Some(0.0));
                let profile = profile.unwrap();

                assert!(selected_trial_repairs > 0, "selected trial was not repaired: sparse={sparse_geometry} lazy={lazy_rates} keep={keep_acc}");
                assert!(profile.repair_successes >= selected_trial_repairs);
                assert_eq!(actual.0.d.to_bits(), expected.d.to_bits());
                assert_eq!(actual.0.active, expected.active);
                assert_eq!(actual.0.volume.to_bits(), expected.volume.to_bits());
                for (actual_values, expected_values) in [
                    (&actual.0.depth, &expected.depth),
                    (&actual.0.cover, &expected.cover),
                    (&actual.0.thickness, &expected.thickness),
                    (&actual.0.rate_sm, &expected.rate_sm),
                    (&actual.0.rate_bm, &expected.rate_bm),
                ] {
                    assert_eq!(bits(actual_values), bits(expected_values));
                }
                if !lazy_rates || keep_acc {
                    assert_eq!(bits(&actual.0.rate_acc), bits(&expected.rate_acc));
                } else {
                    assert!(actual.0.rate_acc.is_empty());
                }
                for (actual_budget, expected_budget) in [
                    (actual.1, expected_acc),
                    (actual.2, expected_sm),
                    (actual.3, expected_bm),
                    (actual.4, expected_excess),
                ] {
                    assert_eq!(actual_budget.to_bits(), expected_budget.to_bits());
                }
                assert!(expected_acc > 0.0 || expected_sm > 0.0 || expected_bm > 0.0);
                assert_eq!(actual.5, expected_sat);
            }
        }
    }

    #[test]
    fn profile_separates_nonfloating_first_pass_cost() {
        let mut dom = build_line_domain(20, false);
        dom.ocean.fill(false);
        dom.water_depth.fill(0.0);
        let mut scratch = SweepScratch::new(dom.nodes.len());
        scratch.profile = Some(PlasticProfile::default());
        let _ = build_shape(&dom, 0.0, 0.0, &mut scratch, None);
        let profile = scratch.profile.unwrap();
        assert_eq!(profile.first_pass_nonfloating_trials, 1);
        assert!(profile.first_pass_nonfloating_ns > 0);
        assert_eq!(profile.first_pass_floating_trials, 0);
        assert_eq!(profile.first_pass_floating_ns, 0);
    }

    #[test]
    fn parallel_domain_build_matches_serial_above_threshold() {
        // 5,002 domain nodes: above the 4,096 threshold, with a partial last
        // 2,048-node block (5,002 = 2 * 2,048 + 906).
        let serial = build_line_domain(5004, false);
        let parallel = build_line_domain(5004, true);
        assert!(serial.has_wall);
        assert_eq!(serial.nodes, parallel.nodes);
        assert_eq!(serial.indptr, parallel.indptr);
        assert_eq!(serial.nbr, parallel.nbr);
        assert_eq!(serial.length, parallel.length);
        assert_eq!(serial.nbr_bed, parallel.nbr_bed);
        assert_eq!(serial.nbr_ocean, parallel.nbr_ocean);
        assert_eq!(serial.phi, parallel.phi);
        assert_eq!(serial.bed, parallel.bed);
        assert_eq!(serial.c, parallel.c);
        assert_eq!(serial.area, parallel.area);
        assert_eq!(serial.water_depth, parallel.water_depth);
        assert_eq!(serial.ocean, parallel.ocean);
        assert_eq!(serial.precip, parallel.precip);
        assert_eq!(serial.temp_c, parallel.temp_c);
        assert_eq!(serial.amp_c, parallel.amp_c);
        assert_eq!(serial.frictional, parallel.frictional);
        assert_eq!(serial.bed_frozen_snow, parallel.bed_frozen_snow);
        assert_eq!(serial.bare_acc, parallel.bare_acc);
        assert_eq!(serial.bare_sm, parallel.bare_sm);
        assert_eq!(serial.has_wall, parallel.has_wall);
        assert_eq!(serial.phi_min, parallel.phi_min);
        assert_eq!(serial.phi_max, parallel.phi_max);
        assert_eq!(serial.builder_vec_allocations, 40);
        assert_eq!(
            serial.builder_vec_allocations,
            parallel.builder_vec_allocations
        );
    }
}
