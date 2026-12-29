use std::collections::HashMap;

use rayon::prelude::*;

use crate::climate::{
    clip_min, compensated_dot, floating_water_depth_scalar, is_grounded_scalar, node_rates_scalar,
    NeumaierSum, FLOTATION_RATIO, GLACIER_MAX_DEPTH_M, GLACIER_MAX_GROUNDING_WATER_DEPTH_M,
    ICE_FLOTATION_PASSES, ICE_ROOT_MAX_ITERATIONS, ICE_ROOT_TOLERANCE_M,
};
use crate::distance::IndexedHeap;

pub struct LocalDomain {
    pub nodes: Vec<usize>,
    pub indptr: Vec<u32>,
    pub nbr: Vec<i32>,
    pub length: Vec<f64>,
    pub nbr_bed: Vec<f64>,
    pub nbr_ocean: Vec<bool>,
    pub phi: Vec<f64>,
    pub bed: Vec<f64>,
    pub c: Vec<f64>,
    pub area: Vec<f64>,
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
    pub snow_contrast: f64,
    pub has_wall: bool,
    pub phi_min: f64,
    pub phi_max: f64,
}

pub struct SweepScratch {
    pub surface: Vec<f64>,
    pub done: Vec<bool>,
    pub heap: IndexedHeap,
    pub phi: Vec<f64>,
    pub active: Vec<bool>,
}

impl SweepScratch {
    pub fn new(n: usize) -> Self {
        Self {
            surface: vec![f64::NAN; n],
            done: vec![false; n],
            heap: IndexedHeap::new(n),
            phi: vec![0.0; n],
            active: vec![false; n],
        }
    }
}

#[derive(Clone)]
pub struct IceShape {
    pub d: f64,
    pub active: Vec<bool>,
    pub thickness: Vec<f64>,
    pub depth: Vec<f64>,
    pub cover: Vec<f64>,
    pub volume: f64,
    pub rate_acc: Vec<f64>,
    pub rate_sm: Vec<f64>,
    pub rate_bm: Vec<f64>,
}

impl IceShape {
    fn scaled(&self, factor: f64) -> Self {
        Self {
            d: self.d,
            active: self.active.clone(),
            thickness: self.thickness.iter().map(|&v| v * factor).collect(),
            depth: self.depth.iter().map(|&v| v * factor).collect(),
            cover: self.cover.clone(),
            volume: self.volume * factor,
            rate_acc: self.rate_acc.clone(),
            rate_sm: self.rate_sm.clone(),
            rate_bm: self.rate_bm.clone(),
        }
    }

    pub fn budget_rates(&self, dom: &LocalDomain) -> (f64, f64, f64) {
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
}

#[inline]
fn upwind(s_up: f64, b_up: f64, b_i: f64, c_i: f64, step_m: f64) -> f64 {
    let x = (2.0 * s_up - b_i - b_up).max(0.0);
    let s = 0.5 * ((b_i + b_up) + (x * x + 8.0 * c_i * step_m).sqrt());
    s.max(b_i)
}

/// Effective `(bed_m, flotation_h_m)` at a marine margin (#1451).
///
/// When a wall edge leads into connected ocean deeper than
/// `GLACIER_MAX_GROUNDING_WATER_DEPTH_M`, clamp the interpolated bed to the
/// shelf-depth floor before deriving flotation thickness so an excluded abyssal
/// neighbour cannot seed a ~4.5 km grounded ice wall.
#[inline]
pub(crate) fn bounded_marine_margin(
    raw_b_m: f64,
    sea_level: f64,
    wet: bool,
    deep_ocean_wall: bool,
) -> (f64, f64) {
    let b_m = if deep_ocean_wall {
        raw_b_m.max(sea_level - GLACIER_MAX_GROUNDING_WATER_DEPTH_M)
    } else {
        raw_b_m
    };
    let h_m = if wet {
        FLOTATION_RATIO * (sea_level - b_m).max(0.0)
    } else {
        0.0
    };
    (b_m, h_m)
}

/// Half-edge plastic thickness bound for a member edge facing excluded connected ocean (#1451).
///
/// Steep/high islands can yield a bound of 0 m, calving their positive balance every substep
/// (e.g. bed ≥ ~1,600 m at 100 kPa yield stress and 100 km edge, or ≥ ~1,200 m at 62 km edge;
/// softer beds lower the threshold further).
#[inline]
pub fn coastal_half_edge_max_depth(
    member_bed: f64,
    nbr_bed: f64,
    member_c: f64,
    edge_length_m: f64,
    sea_level: f64,
) -> f64 {
    let raw_b_m = 0.5 * (member_bed + nbr_bed);
    let deep_ocean_wall = sea_level - nbr_bed > GLACIER_MAX_GROUNDING_WATER_DEPTH_M;
    let (b_m, h_m) = bounded_marine_margin(raw_b_m, sea_level, true, deep_ocean_wall);
    let surf = upwind(b_m + h_m, b_m, member_bed, member_c, 0.5 * edge_length_m);
    (surf - member_bed).clamp(0.0, GLACIER_MAX_DEPTH_M)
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
    let wet = dom.nbr_ocean[e] || dom.ocean[i];
    let deep_ocean_wall = j < 0
        && dom.nbr_ocean[e]
        && sea_level - dom.nbr_bed[e] > GLACIER_MAX_GROUNDING_WATER_DEPTH_M;
    // For a deep-ocean wall, evaluate the effective margin bed at the wall midpoint (t = 0.5)
    // rather than interpolating linearly down a steep cliff: keeping (b_m, h_m) constant in t
    // guarantees `upwind` is monotone nondecreasing in t for every bed elevation (#1451).
    let t_bed = if deep_ocean_wall { 0.5 } else { t };
    let raw_b_m = dom.bed[i] + t_bed * (dom.nbr_bed[e] - dom.bed[i]);
    let (b_m, h_m) = bounded_marine_margin(raw_b_m, sea_level, wet, deep_ocean_wall);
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
fn plastic_sweep(
    dom: &LocalDomain,
    sea_level: f64,
    d: f64,
    max_thickness: f64,
    scratch: &mut SweepScratch,
) -> (Vec<f64>, Vec<f64>) {
    let n = dom.nodes.len();
    let phi = &scratch.phi;
    let active = &scratch.active;
    scratch.surface.fill(f64::INFINITY);
    scratch.done.fill(false);
    scratch.heap.reset();

    for i in 0..n {
        if !active[i] {
            continue;
        }
        let mut best = f64::INFINITY;
        let start = dom.indptr[i] as usize;
        let end = dom.indptr[i + 1] as usize;
        for e in start..end {
            let j = dom.nbr[e];
            if j >= 0 && active[j as usize] {
                continue;
            }
            let (t, b_m, h_m) = margin_point(dom, i, e, j, phi, sea_level, d);
            let cand = upwind(b_m + h_m, b_m, dom.bed[i], dom.c[i], t * dom.length[e]);
            if cand < best {
                best = cand;
            }
        }
        if best < f64::INFINITY {
            scratch.surface[i] = best;
            scratch.heap.push_or_decrease(i as u32, &scratch.surface);
        }
    }

    while let Some(i_u32) = scratch.heap.pop(&scratch.surface) {
        let i = i_u32 as usize;
        scratch.done[i] = true;
        let s = scratch.surface[i];
        let start = dom.indptr[i] as usize;
        let end = dom.indptr[i + 1] as usize;
        for e in start..end {
            let j_raw = dom.nbr[e];
            if j_raw < 0 {
                continue;
            }
            let j = j_raw as usize;
            if !active[j] || scratch.done[j] {
                continue;
            }
            let candidate = upwind(s, dom.bed[i], dom.bed[j], dom.c[j], dom.length[e]);
            if candidate < scratch.surface[j] {
                scratch.surface[j] = candidate;
                scratch.heap.push_or_decrease(j as u32, &scratch.surface);
            }
        }
    }

    for i in 0..n {
        if !active[i] {
            scratch.surface[i] = f64::NAN;
        } else if !scratch.done[i] {
            scratch.surface[i] = dom.bed[i];
        } else {
            scratch.surface[i] = scratch.surface[i].min(dom.bed[i] + max_thickness);
        }
    }

    let mut depth = vec![0.0_f64; n];
    let mut cover = vec![0.0_f64; n];
    for i in 0..n {
        if !active[i] {
            continue;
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
            let h_half = (h_i * h_i + (0.5 / t) * (h_m * h_m - h_i * h_i))
                .max(0.0)
                .sqrt();
            depth[i] += segment_mean(h_i, h_half) / degree;
            cover[i] += 1.0 / degree;
            let degree_j = (dom.indptr[ju + 1] - dom.indptr[ju]) as f64;
            depth[ju] += 2.0 * (t - 0.5) * segment_mean(h_half, h_m) / degree_j;
            cover[ju] += 2.0 * (t - 0.5) / degree_j;
        }
    }

    (depth, cover)
}

/// Opt-in approximation knobs for `solve_plastic_body_with_config` (#1263).
/// Defaults reproduce the exact production solver bit-for-bit.
#[derive(Clone, Copy)]
pub struct PlasticSolverConfig {
    pub root_tolerance_m: f64,
    pub trial_flotation_passes: usize,
    pub predictor_tol: Option<f64>,
    pub monotone_flotation: bool,
}

impl Default for PlasticSolverConfig {
    fn default() -> Self {
        Self {
            root_tolerance_m: ICE_ROOT_TOLERANCE_M,
            trial_flotation_passes: ICE_FLOTATION_PASSES,
            predictor_tol: None,
            monotone_flotation: false,
        }
    }
}

/// Previous-substep linearisation state for one plastic body (#1263).
/// Slopes `(dv_dd, db_dd)` are only updated from two evaluations on the same substep's domain.
#[derive(Clone, Copy)]
pub struct BodyPredictor {
    pub d_prev: f64,
    pub v_prev: f64,
    pub b_prev: f64,
    pub dv_dd: f64,
    pub db_dd: f64,
}

#[derive(Clone, Copy, Default)]
pub struct PlasticSolveStats {
    pub builds: usize,
    pub flotation_passes: usize,
    pub pred_hits: usize,
    pub secant_hits: usize,
    pub fallbacks: usize,
}

pub struct PlasticBodyResult {
    pub shape: IceShape,
    pub acc: f64,
    pub sm: f64,
    pub bm: f64,
    pub excess: f64,
    pub saturated: bool,
    pub next_predictor: Option<BodyPredictor>,
    pub stats: PlasticSolveStats,
}

fn build_shape(
    dom: &LocalDomain,
    d: f64,
    sea_level_m: f64,
    max_flotation_passes: usize,
    pre_dropped: Option<&[bool]>,
    scratch: &mut SweepScratch,
) -> (IceShape, bool, usize, Vec<bool>) {
    let n = dom.nodes.len();
    scratch.phi.copy_from_slice(&dom.phi);
    for i in 0..n {
        let act = dom.phi[i] <= d;
        if act && pre_dropped.is_some_and(|pd| pd[i]) {
            scratch.active[i] = false;
            scratch.phi[i] = f64::NEG_INFINITY;
        } else {
            scratch.active[i] = act;
        }
    }

    let mut depth = Vec::new();
    let mut cover = Vec::new();
    let mut converged = false;
    let mut passes = 0_usize;

    for attempt in 0..=max_flotation_passes {
        passes += 1;
        let (mut dep, mut cov) = plastic_sweep(dom, sea_level_m, d, GLACIER_MAX_DEPTH_M, scratch);
        let mut any_floating = false;
        for i in 0..n {
            if dep[i] > 0.0
                && dom.water_depth[i] > 0.0
                && !is_grounded_scalar(dep[i], dom.bed[i], sea_level_m, dom.ocean[i])
            {
                any_floating = true;
                scratch.active[i] = false;
                if attempt < max_flotation_passes {
                    scratch.phi[i] = f64::NEG_INFINITY;
                } else {
                    dep[i] = 0.0;
                    cov[i] = 0.0;
                }
            }
        }
        depth = dep;
        cover = cov;
        if !any_floating {
            converged = true;
            break;
        }
    }

    let active = scratch.active.clone();
    let dropped_floating = if converged {
        (0..n)
            .map(|i| dom.phi[i] <= d && scratch.phi[i] == f64::NEG_INFINITY)
            .collect()
    } else {
        Vec::new()
    };
    let mut thickness = vec![0.0_f64; n];
    let mut rate_acc = Vec::with_capacity(n);
    let mut rate_sm = Vec::with_capacity(n);
    let mut rate_bm = Vec::with_capacity(n);

    for i in 0..n {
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
        if mean_t == 0.0 {
            rate_acc.push(dom.bare_acc[i]);
            rate_sm.push(dom.bare_sm[i]);
            rate_bm.push(0.0);
        } else {
            let fric = dom.frictional.as_ref().map_or(0.0, |v| v[i]);
            let bfs = dom.bed_frozen_snow.as_ref().map(|v| v[i]);
            let (acc, sm, bm) = node_rates_scalar(
                mean_t,
                dom.temp_c[i],
                dom.amp_c[i],
                dom.precip[i],
                fric,
                bfs,
                dom.ice_contrast,
                dom.snow_contrast,
            );
            rate_acc.push(acc);
            rate_sm.push(sm);
            rate_bm.push(bm);
        }
    }
    let volume = compensated_dot(&depth, &dom.area);
    let exact_flotation = converged || max_flotation_passes >= ICE_FLOTATION_PASSES;

    (
        IceShape {
            d,
            active,
            thickness,
            depth,
            cover,
            volume,
            rate_acc,
            rate_sm,
            rate_bm,
        },
        exact_flotation,
        passes,
        dropped_floating,
    )
}

struct ShapeCache<'a> {
    dom: &'a LocalDomain,
    sea_level_m: f64,
    trial_flotation_passes: usize,
    monotone_flotation: bool,
    scratch: SweepScratch,
    map: HashMap<u64, usize>,
    shapes: Vec<IceShape>,
    exact_flotation: Vec<bool>,
    dropped_masks: Vec<Vec<bool>>,
    builds: usize,
    flotation_passes: usize,
}

impl<'a> ShapeCache<'a> {
    fn new(
        dom: &'a LocalDomain,
        sea_level_m: f64,
        trial_flotation_passes: usize,
        monotone_flotation: bool,
    ) -> Self {
        Self {
            dom,
            sea_level_m,
            trial_flotation_passes,
            monotone_flotation,
            scratch: SweepScratch::new(dom.nodes.len()),
            map: HashMap::with_capacity(24),
            shapes: Vec::with_capacity(24),
            exact_flotation: Vec::with_capacity(24),
            dropped_masks: Vec::with_capacity(24),
            builds: 0,
            flotation_passes: 0,
        }
    }

    /// Find the tightest already-converged `d_hi >= d` dropped-floating mask.
    /// Because `plastic_sweep` is monotone in `d`, any node with `dom.phi[i] <= d` that
    /// floated off at `d_hi >= d` is guaranteed to float at `d` (#1263).
    fn pre_dropped_for(&self, d: f64) -> Option<usize> {
        if !self.monotone_flotation {
            return None;
        }
        let mut best_idx: Option<usize> = None;
        let mut best_d = f64::INFINITY;
        for (idx, mask) in self.dropped_masks.iter().enumerate() {
            if mask.is_empty() {
                continue;
            }
            let dh = self.shapes[idx].d;
            if dh >= d && dh < best_d {
                best_d = dh;
                best_idx = Some(idx);
            }
        }
        best_idx
    }

    fn get(&mut self, d: f64) -> &IceShape {
        let key = d.to_bits();
        if let Some(&idx) = self.map.get(&key) {
            return &self.shapes[idx];
        }
        let pd_idx = self.pre_dropped_for(d);
        let pd_slice = pd_idx.map(|i| self.dropped_masks[i].as_slice());
        let (s, exact, passes, dropped) = build_shape(
            self.dom,
            d,
            self.sea_level_m,
            self.trial_flotation_passes,
            pd_slice,
            &mut self.scratch,
        );
        self.builds += 1;
        self.flotation_passes += passes;
        let idx = self.shapes.len();
        self.shapes.push(s);
        self.exact_flotation.push(exact);
        self.dropped_masks.push(dropped);
        self.map.insert(key, idx);
        &self.shapes[idx]
    }

    /// Return a shape guaranteed to have full `ICE_FLOTATION_PASSES` grounding (#1263).
    fn get_exact(&mut self, d: f64) -> &IceShape {
        let key = d.to_bits();
        if let Some(&idx) = self.map.get(&key) {
            if self.exact_flotation[idx] {
                return &self.shapes[idx];
            }
            let pd_idx = self.pre_dropped_for(d);
            let pd_slice = pd_idx.map(|i| self.dropped_masks[i].as_slice());
            let (s, _, passes, dropped) = build_shape(
                self.dom,
                d,
                self.sea_level_m,
                ICE_FLOTATION_PASSES,
                pd_slice,
                &mut self.scratch,
            );
            self.builds += 1;
            self.flotation_passes += passes;
            self.shapes[idx] = s;
            self.exact_flotation[idx] = true;
            self.dropped_masks[idx] = dropped;
            return &self.shapes[idx];
        }
        let pd_idx = self.pre_dropped_for(d);
        let pd_slice = pd_idx.map(|i| self.dropped_masks[i].as_slice());
        let (s, _, passes, dropped) = build_shape(
            self.dom,
            d,
            self.sea_level_m,
            ICE_FLOTATION_PASSES,
            pd_slice,
            &mut self.scratch,
        );
        self.builds += 1;
        self.flotation_passes += passes;
        let idx = self.shapes.len();
        self.shapes.push(s);
        self.exact_flotation.push(true);
        self.dropped_masks.push(dropped);
        self.map.insert(key, idx);
        &self.shapes[idx]
    }

    /// Estimate `(dV/dd, dB/dd)` from two distinct shapes already evaluated on this substep.
    fn extract_slopes(&self, d_center: f64) -> Option<(f64, f64)> {
        if self.shapes.len() < 2 {
            return None;
        }
        let mut order: Vec<usize> = (0..self.shapes.len()).collect();
        order.sort_by(|&a, &b| {
            (self.shapes[a].d - d_center)
                .abs()
                .total_cmp(&(self.shapes[b].d - d_center).abs())
        });
        let i0 = order[0];
        let s0 = &self.shapes[i0];
        // Prefer a partner at least 10 m away (avoiding finite-difference cancellation),
        // falling back to >= 1 m if all probes were tighter.
        let partner = order[1..]
            .iter()
            .copied()
            .find(|&j| (self.shapes[j].d - s0.d).abs() >= 10.0)
            .or_else(|| {
                order[1..]
                    .iter()
                    .copied()
                    .find(|&j| (self.shapes[j].d - s0.d).abs() >= 1.0)
            })?;
        let s1 = &self.shapes[partner];
        let dd = s1.d - s0.d;
        let dv_dd = (s1.volume - s0.volume) / dd;
        if !(dv_dd > 0.0 && dv_dd.is_finite()) {
            return None;
        }
        let (a0, sm0, bm0) = s0.budget_rates(self.dom);
        let (a1, sm1, bm1) = s1.budget_rates(self.dom);
        let db_dd = ((a1 - sm1 - bm1) - (a0 - sm0 - bm0)) / dd;
        if !db_dd.is_finite() {
            return None;
        }
        Some((dv_dd, db_dd))
    }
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
            return true;
        }
        if d >= self.holds_from {
            return false;
        }
        let short = self.cache.get(d).volume < self.volume_m3;
        if short {
            self.short_up_to = d;
        } else {
            self.holds_from = d;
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

fn probe_near(short: &mut VolumeShortfall<'_, '_>, hint: f64, d_min: f64, d_max: f64, tolerance: f64) {
    let clamped_hint = hint.max(d_min).min(d_max);
    let (lo, hi) = bisection_cell(clamped_hint, d_min, d_max, tolerance);
    let mut reach = (hi - lo).max(tolerance);
    if short.is_short(hi) {
        let mut probe = hi;
        while probe < d_max && short.is_short(probe) {
            probe = bisection_cell((probe + reach).min(d_max), d_min, d_max, tolerance).1;
            reach *= 2.0;
        }
        return;
    }
    let mut probe = lo;
    while probe > d_min && !short.is_short(probe) {
        let target = probe - reach;
        reach *= 2.0;
        if target <= d_min {
            return;
        }
        probe = bisection_cell(target, d_min, d_max, tolerance).1;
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
            probe_near(&mut short, h, d_min, d_max, tolerance);
        }
    }
    if short.is_short(d_max) {
        return d_max;
    }
    let mut lo = d_min;
    let mut hi = d_max;
    while hi - lo > tolerance {
        let mid = 0.5 * (lo + hi);
        if short.is_short(mid) {
            lo = mid;
        } else {
            hi = mid;
        }
    }
    hi
}

fn bracketed_root<F: FnMut(f64) -> f64>(
    mut f: F,
    mut lo: f64,
    mut hi: f64,
    mut f_lo: f64,
    mut f_hi: f64,
    tolerance: f64,
) -> (f64, f64) {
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
        let fx = f(x);
        if fx <= 0.0 {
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

fn finalize_plastic_shape(
    dom: &LocalDomain,
    mut final_shape: IceShape,
    opening_m3: f64,
    dt_myr: f64,
    saturated: bool,
    slopes: Option<(f64, f64)>,
    stats: PlasticSolveStats,
) -> PlasticBodyResult {
    let (r_acc, r_sm, r_bm) = final_shape.budget_rates(dom);
    let net_b = r_acc - r_sm - r_bm;
    let unscaled_v = final_shape.volume;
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
        final_shape = final_shape.scaled(factor);
    }
    let next_predictor = if !saturated && unscaled_v > 0.0 {
        slopes.map(|(dv_dd, db_dd)| BodyPredictor {
            d_prev: final_shape.d,
            v_prev: unscaled_v,
            b_prev: net_b,
            dv_dd,
            db_dd,
        })
    } else {
        None
    };
    PlasticBodyResult {
        shape: final_shape,
        acc,
        sm,
        bm,
        excess,
        saturated,
        next_predictor,
        stats,
    }
}

enum PredictorOutcome {
    Accepted {
        shape: IceShape,
        slopes: (f64, f64),
        is_secant: bool,
    },
    Bracketed {
        lo: f64,
        hi: f64,
        f_lo: f64,
        f_hi: f64,
    },
    Fallback,
}

#[allow(clippy::too_many_arguments)]
fn try_predictor_corrector(
    cache: &mut ShapeCache<'_>,
    dom: &LocalDomain,
    opening_m3: f64,
    dt_myr: f64,
    step_m: f64,
    d_min: f64,
    d_max: f64,
    eps: f64,
    margin_tol_m: f64,
    pred: BodyPredictor,
) -> PredictorOutcome {
    let denom = pred.dv_dd - dt_myr * pred.db_dd;
    if !(pred.dv_dd > 0.0 && denom > 0.0 && denom.is_finite()) {
        return PredictorOutcome::Fallback;
    }
    let eval_exact = |cache: &mut ShapeCache<'_>, d: f64| -> (f64, f64, f64, f64) {
        let s = cache.get_exact(d);
        let (a, sm, bm) = s.budget_rates(dom);
        let b = a - sm - bm;
        let t = opening_m3 + dt_myr * b;
        (s.volume, b, s.volume - t, t)
    };
    let accepts = |d: f64, v: f64, t: f64, f: f64, slope: f64| -> bool {
        let rel = f.abs() / v.max(t).max(1.0);
        let est_dd = (f / slope).abs();
        (d - pred.d_prev).abs() < step_m
            && d > d_min
            && d < d_max
            && v > 0.0
            && t > 0.0
            && rel <= eps
            && est_dd <= margin_tol_m
    };

    let delta1 = (opening_m3 + dt_myr * pred.b_prev - pred.v_prev) / denom;
    let clamped1 = !delta1.is_finite() || delta1.abs() >= step_m;
    let d1 = if delta1.is_finite() {
        (pred.d_prev + delta1.clamp(-step_m, step_m)).clamp(d_min, d_max)
    } else {
        pred.d_prev.clamp(d_min, d_max)
    };
    let (v1, b1, f1, t1) = eval_exact(cache, d1);
    let v_lin1 = pred.v_prev + pred.dv_dd * (d1 - pred.d_prev);
    let geom_jump = (v1 - v_lin1).abs() / v1.max(1.0) > 0.05;
    if !clamped1 && !geom_jump && accepts(d1, v1, t1, f1, denom) {
        return PredictorOutcome::Accepted {
            shape: cache.get_exact(d1).clone(),
            slopes: (pred.dv_dd, pred.db_dd),
            is_secant: false,
        };
    }

    let step2 = -f1 / denom;
    if !step2.is_finite() {
        return PredictorOutcome::Fallback;
    }
    let d2 = (d1 + step2)
        .clamp(pred.d_prev - step_m, pred.d_prev + step_m)
        .clamp(d_min, d_max);
    if (d2 - d1).abs() < 1.0 {
        return PredictorOutcome::Fallback;
    }
    let (v2, b2, f2, t2) = eval_exact(cache, d2);
    let dd12 = d2 - d1;
    let raw_dv = (v2 - v1) / dd12;
    let raw_db = (b2 - b1) / dd12;
    let fresh_slopes = if raw_dv > 0.0 && raw_dv.is_finite() && raw_db.is_finite() {
        (raw_dv, raw_db)
    } else {
        (pred.dv_dd, pred.db_dd)
    };
    let slope12 = (f2 - f1) / dd12;
    let eff_slope = if slope12 > 0.0 && slope12.is_finite() {
        slope12
    } else {
        denom
    };
    if accepts(d2, v2, t2, f2, eff_slope) {
        return PredictorOutcome::Accepted {
            shape: cache.get_exact(d2).clone(),
            slopes: fresh_slopes,
            is_secant: true,
        };
    }
    if f1 <= 0.0 && f2 > 0.0 && d1 < d2 {
        return PredictorOutcome::Bracketed { lo: d1, hi: d2, f_lo: f1, f_hi: f2 };
    }
    if f2 <= 0.0 && f1 > 0.0 && d2 < d1 {
        return PredictorOutcome::Bracketed { lo: d2, hi: d1, f_lo: f2, f_hi: f1 };
    }

    // One true same-substep secant step `d3` before giving up to full fallback (#1263).
    if !(slope12 > 0.0 && slope12.is_finite()) {
        return PredictorOutcome::Fallback;
    }
    let d3 = (d2 - f2 / slope12)
        .clamp(pred.d_prev - step_m, pred.d_prev + step_m)
        .clamp(d_min, d_max);
    if (d3 - d2).abs() < 1.0 || (d3 - d1).abs() < 1.0 {
        return PredictorOutcome::Fallback;
    }
    let (v3, b3, f3, t3) = eval_exact(cache, d3);
    let dd23 = d3 - d2;
    let dv23 = (v3 - v2) / dd23;
    let db23 = (b3 - b2) / dd23;
    let slopes23 = if dv23 > 0.0 && dv23.is_finite() && db23.is_finite() {
        (dv23, db23)
    } else {
        fresh_slopes
    };
    let slope23 = (f3 - f2) / dd23;
    let eff23 = if slope23 > 0.0 && slope23.is_finite() { slope23 } else { eff_slope };
    if accepts(d3, v3, t3, f3, eff23) {
        return PredictorOutcome::Accepted {
            shape: cache.get_exact(d3).clone(),
            slopes: slopes23,
            is_secant: true,
        };
    }
    if f2 <= 0.0 && f3 > 0.0 && d2 < d3 {
        return PredictorOutcome::Bracketed { lo: d2, hi: d3, f_lo: f2, f_hi: f3 };
    }
    if f3 <= 0.0 && f2 > 0.0 && d3 < d2 {
        return PredictorOutcome::Bracketed { lo: d3, hi: d2, f_lo: f3, f_hi: f2 };
    }
    PredictorOutcome::Fallback
}

/// Maximum margin distance `d_max` for a plastic body (#1451).
///
/// For ordinary domains with walls, stop at `phi_max`. When a wall edge faces excluded
/// connected ocean deeper than `GLACIER_MAX_GROUNDING_WATER_DEPTH_M`, extend `d_max` up
/// to `phi[i] + 0.5 * length[e]` so `margin_point` can reach its half-edge wall limit
/// (`t = 0.5`) instead of collapsing all-shore islands (e.g. `n_land >= 3`) to `t = 0`.
fn deep_ocean_wall_d_max(dom: &LocalDomain, sea_level_m: f64) -> f64 {
    let mut d_max = (dom.phi_max - if dom.has_wall { 0.0 } else { 1.0 }).max(dom.phi_min - 1.0);
    if !dom.has_wall {
        return d_max;
    }
    for i in 0..dom.nodes.len() {
        let start = dom.indptr[i] as usize;
        let end = dom.indptr[i + 1] as usize;
        for e in start..end {
            if dom.nbr[e] < 0
                && dom.nbr_ocean[e]
                && sea_level_m - dom.nbr_bed[e] > GLACIER_MAX_GROUNDING_WATER_DEPTH_M
            {
                let reach = dom.phi[i] + 0.5 * dom.length[e];
                if reach > d_max {
                    d_max = reach;
                }
            }
        }
    }
    d_max
}

#[allow(clippy::too_many_arguments)]
pub fn solve_plastic_body_with_config(
    dom: &LocalDomain,
    opening_m3: f64,
    dt_myr: f64,
    sea_level_m: f64,
    step_m: f64,
    extent_hint: Option<f64>,
    cfg: PlasticSolverConfig,
    predictor: Option<BodyPredictor>,
) -> PlasticBodyResult {
    let mut cache = ShapeCache::new(
        dom,
        sea_level_m,
        cfg.trial_flotation_passes,
        cfg.monotone_flotation,
    );
    let d_min = dom.phi_min - 1.0;
    let d_max = deep_ocean_wall_d_max(dom, sea_level_m);

    let eval_f = |cache: &mut ShapeCache<'_>, d: f64| -> f64 {
        let s = cache.get(d);
        let (acc, sm, bm) = s.budget_rates(dom);
        s.volume - opening_m3 - dt_myr * (acc - sm - bm)
    };

    let mut stats = PlasticSolveStats::default();
    let mut pre_bracket: Option<(f64, f64, f64, f64)> = None;
    if let (Some(eps), Some(pred)) = (cfg.predictor_tol, predictor) {
        let margin_tol = cfg.root_tolerance_m.max(250.0);
        match try_predictor_corrector(
            &mut cache, dom, opening_m3, dt_myr, step_m, d_min, d_max, eps, margin_tol, pred,
        ) {
            PredictorOutcome::Accepted {
                shape,
                slopes,
                is_secant,
            } => {
                stats.builds = cache.builds;
                stats.flotation_passes = cache.flotation_passes;
                if is_secant {
                    stats.secant_hits = 1;
                } else {
                    stats.pred_hits = 1;
                }
                return finalize_plastic_shape(
                    dom, shape, opening_m3, dt_myr, false, Some(slopes), stats,
                );
            }
            PredictorOutcome::Bracketed { lo, hi, f_lo, f_hi } => {
                stats.secant_hits = 1;
                pre_bracket = Some((lo, hi, f_lo, f_hi));
            }
            PredictorOutcome::Fallback => {
                stats.fallbacks = 1;
            }
        }
    }

    let (saturated, mut lo, mut hi, f_lo, f_hi) = if let Some(b) = pre_bracket {
        (false, b.0, b.1, b.2, b.3)
    } else {
        let d0 = volume_extent(&mut cache, opening_m3, d_min, d_max, step_m, extent_hint);
        let f0 = eval_f(&mut cache, d0);
        let mut sat = false;
        let mut lo_w;
        let mut hi_w;
        let mut flo_w;
        let mut fhi_w;
        if f0 <= 0.0 {
            lo_w = d0;
            flo_w = f0;
            loop {
                hi_w = (lo_w + step_m).min(d_max);
                fhi_w = eval_f(&mut cache, hi_w);
                if fhi_w > 0.0 {
                    break;
                }
                lo_w = hi_w;
                flo_w = fhi_w;
                if hi_w >= d_max {
                    sat = true;
                    break;
                }
            }
        } else {
            hi_w = d0;
            fhi_w = f0;
            loop {
                lo_w = (hi_w - step_m).max(d_min);
                flo_w = eval_f(&mut cache, lo_w);
                if flo_w <= 0.0 {
                    break;
                }
                hi_w = lo_w;
                fhi_w = flo_w;
            }
        }
        (sat, lo_w, hi_w, flo_w, fhi_w)
    };

    let final_shape = if saturated {
        cache.get_exact(d_max).clone()
    } else {
        (lo, hi) = bracketed_root(
            |x| eval_f(&mut cache, x),
            lo,
            hi,
            f_lo,
            f_hi,
            cfg.root_tolerance_m,
        );
        let flo_final = eval_f(&mut cache, lo);
        let fhi_final = eval_f(&mut cache, hi);
        let lo_vol = cache.get(lo).volume;
        let d_win = if lo_vol <= 0.0 || fhi_final.abs() < flo_final.abs() {
            hi
        } else {
            lo
        };
        cache.get_exact(d_win).clone()
    };

    let slopes = if cfg.predictor_tol.is_some() {
        cache.extract_slopes(final_shape.d)
    } else {
        None
    };
    stats.builds = cache.builds;
    stats.flotation_passes = cache.flotation_passes;
    finalize_plastic_shape(dom, final_shape, opening_m3, dt_myr, saturated, slopes, stats)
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
    snow_contrast: f64,
    max_depth_m: f64,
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
            let (a, s, b) = node_rates_scalar(h, temp_c[u], amp_c[u], precip[u], fric, bfs, ice_contrast, snow_contrast);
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
    let h_max = max_depth_m.clamp(0.0, GLACIER_MAX_DEPTH_M);
    let g_max = g(h_max);
    if g_max < 0.0 {
        let (acc, sm, bm) = budget(h_max);
        let excess = opening_m3 + acc - sm - bm - h_max * total_area;
        return (h_max, acc, sm, bm, excess);
    }
    let (_lo, hi) = bracketed_root(g, 0.0, h_max, g0, g_max, 1e-3);
    let (acc, mut sm, mut bm) = budget(hi);
    let target = opening_m3 + acc - sm - bm;
    if target < 0.0 {
        // Depletion discontinuity at h = 0 (ice and basal melt switch off when h == 0):
        // cap total melt proportionally to available ice so closing depth is 0 and the
        // ledger closes identically (#1451).
        let avail = opening_m3 + acc;
        let loss = sm + bm;
        if loss > 0.0 {
            let scale = avail / loss;
            sm *= scale;
            bm *= scale;
        }
        return (0.0, acc, sm, bm, 0.0);
    }
    let h_raw = target / total_area;
    if h_raw > h_max {
        return (h_max, acc, sm, bm, target - h_max * total_area);
    }
    (h_raw, acc, sm, bm, 0.0)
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
    snow_contrast: f64,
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
        snow_contrast,
        dom_nodes.len() >= 4096,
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
    snow_contrast: f64,
    use_parallel: bool,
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
    let mut dom = LocalDomain {
        ice_contrast,
        snow_contrast,
        nodes: dom_nodes.to_vec(),
        indptr: sub_indptr,
        nbr: vec![0; total_edges],
        length: vec![0.0; total_edges],
        nbr_bed: vec![0.0; total_edges],
        nbr_ocean: vec![false; total_edges],
        phi: vec![0.0; m],
        bed: vec![0.0; m],
        c: vec![0.0; m],
        area: vec![0.0; m],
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
    dom
}

/// Nodes per parallel block of a large domain build.
const DOMAIN_BLOCK_NODES: usize = 2048;

/// The global per-node and per-edge inputs a domain build gathers from.
struct DomainSource<'a> {
    global_to_local: &'a [i32],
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
            for e in src.indptr[u] as usize..src.indptr[u + 1] as usize {
                let v = src.indices[e] as usize;
                let lv = src.global_to_local[v];
                self.nbr[k] = lv;
                self.length[k] = src.lengths[e];
                has_wall |= lv < 0;
                self.nbr_bed[k] = src.bed[v];
                self.nbr_ocean[k] = src.is_ocean[v];
                k += 1;
            }
        }
        (has_wall, phi_min, phi_max)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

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
        assert_eq!(dom.frictional.as_deref().map(bits), r.frictional.as_deref().map(bits));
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
                assert_eq!(nbr_phi.to_bits(), r.nbr_phi[e].to_bits(), "nbr_phi at edge {e}");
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
        let lengths = (0..indices.len()).map(|_| 5_000.0 + 20_000.0 * unit()).collect();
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
                    1.0,
                    use_parallel,
                );
                assert_same_bits(&dom, &reference);
            }
        }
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
        let bare: Vec<f64> = (0..n_global).map(|i| 0.05 + 0.001 * (i % 8) as f64).collect();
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
            1.0,
            use_parallel,
        )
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
    }
}

#[cfg(test)]
mod physics_tests {
    use super::*;
    use crate::climate::RHO_ICE;
    use std::f64::consts::PI;

    const C: f64 = 100_000.0 / (RHO_ICE * 9.81);
    const SEA: f64 = -10_000.0;

    // Square and staggered hexagonal meshes with a circular margin. The patch
    // extends beyond the largest test sheet so every margin cuts mesh edges.
    fn dome(spacing: f64, radius: f64, hex: bool, bed_at: impl Fn(f64, f64) -> f64) -> LocalDomain {
        let half = (900_000.0 / spacing).ceil() as i32 + 2;
        let dy = if hex {
            spacing * 3.0_f64.sqrt() / 2.0
        } else {
            spacing
        };
        let mut offsets = vec![0];
        let mut indices = Vec::new();
        let mut lengths = Vec::new();
        let mut phi = Vec::new();
        let mut bed = Vec::new();
        let xy = |i: i32, j: i32| {
            let shift = if hex && j % 2 != 0 { 0.5 } else { 0.0 };
            ((i as f64 + shift) * spacing, j as f64 * dy)
        };
        for j in -half..=half {
            for i in -half..=half {
                let (x, y) = xy(i, j);
                bed.push(bed_at(x, y));
                phi.push(x.hypot(y) - radius);
                for row in (j - 1).max(-half)..=(j + 1).min(half) {
                    for col in (i - 1).max(-half)..=(i + 1).min(half) {
                        let (u, v) = xy(col, row);
                        let length = (x - u).hypot(y - v);
                        if length > 0.0 && (!hex || length < 1.1 * spacing) {
                            indices.push(((row + half) * (2 * half + 1) + col + half) as u32);
                            lengths.push(length);
                        }
                    }
                }
                offsets.push(indices.len() as u32);
            }
        }
        let n = phi.len();
        let zeros = vec![0.0; n];
        build_local_domain(
            &(0..n).collect::<Vec<_>>(),
            &(0..n as i32).collect::<Vec<_>>(),
            &offsets,
            &indices,
            &lengths,
            &phi,
            &bed,
            &vec![C; n],
            &vec![spacing * dy; n],
            SEA,
            &vec![false; n],
            &zeros,
            &vec![-30.0; n],
            &zeros,
            None,
            None,
            &zeros,
            &zeros,
            1.0,
            1.0,
        )
    }

    fn shape(dom: &LocalDomain, d: f64) -> IceShape {
        let mut scratch = SweepScratch::new(dom.nodes.len());
        build_shape(dom, d, SEA, ICE_FLOTATION_PASSES, None, &mut scratch).0
    }

    #[test]
    fn flat_bed_dome_matches_nye_profile() {
        let radius = 600_000.0;
        let height = (2.0 * C * radius).sqrt();
        let volume = 8.0 * PI / 15.0 * height * radius * radius;
        for density in [0.5_f64, 1.0, 2.0, 4.0] {
            for hex in [false, true] {
                let dom = dome(125_000.0 / density.sqrt(), radius, hex, |_, _| 0.0);
                let ice = shape(&dom, 0.0);
                let divide = ice.thickness.iter().copied().fold(0.0, f64::max);
                assert!(
                    (divide / height - 1.0).abs() < 0.05,
                    "{density} {hex} {divide} vs {height}"
                );
                assert!(
                    (ice.volume / volume - 1.0).abs() < 0.05,
                    "{density} {hex} {} vs {volume}",
                    ice.volume
                );
            }
        }
    }

    #[test]
    fn upwind_is_monotone_causal_and_regular_at_margin() {
        let mut prev = upwind(-200.0, 0.0, 100.0, C, 50_000.0);
        for i in 1..400 {
            let step = 3200.0 / 399.0;
            let upstream = -200.0 + i as f64 * step;
            let s = upwind(upstream, 0.0, 100.0, C, 50_000.0);
            assert!(s > upstream && s >= prev && s - prev < step);
            prev = s;
        }
        assert_eq!(
            upwind(0.0, 0.0, 0.0, C, 50_000.0),
            (2.0 * C * 50_000.0).sqrt()
        );
    }

    #[test]
    fn expanding_margin_preserves_surface_and_adds_volume_continuously() {
        let dom = dome(125_000.0, 400_000.0, true, |x, y| {
            100.0 * (x / 43000.0 + y / 27000.0).sin()
        });
        let mut prev = shape(&dom, -450_000.0);
        let mut max_jump = 0.0_f64;
        for d in (-448_000..300_000).step_by(2000) {
            let next = shape(&dom, d as f64);
            for i in 0..dom.nodes.len() {
                if prev.active[i] {
                    assert!(next.active[i] && next.thickness[i] >= prev.thickness[i] - 1e-6);
                }
            }
            assert!(next.volume >= prev.volume * (1.0 - 1e-9));
            max_jump = max_jump.max(next.volume - prev.volume);
            prev = next;
        }
        assert!(max_jump < 0.01 * prev.volume);
    }

    #[test]
    fn isolated_peak_pokes_through_the_sheet() {
        let flat = dome(62_500.0, 600_000.0, false, |_, _| 0.0);
        let peak = dome(62_500.0, 600_000.0, false, |x, y| {
            if x == 187_500.0 && y == 0.0 {
                4000.0
            } else {
                0.0
            }
        });
        let i = peak.bed.iter().position(|&z| z > 0.0).unwrap();
        let ice = shape(&peak, 0.0);
        assert_eq!(ice.thickness[i], 0.0);
        for e in peak.indptr[i]..peak.indptr[i + 1] {
            assert!(ice.thickness[peak.nbr[e as usize] as usize] > 1000.0);
        }
        assert!((ice.volume / shape(&flat, 0.0).volume - 1.0).abs() < 0.05);
    }

    fn single_edge_wall_domain(
        bed_i: f64,
        nbr_bed: f64,
        ocean_i: bool,
        nbr_ocean: bool,
        phi_i: f64,
        edge_len: f64,
        sea_level: f64,
    ) -> LocalDomain {
        LocalDomain {
            nodes: vec![0],
            indptr: vec![0, 1],
            nbr: vec![-1],
            length: vec![edge_len],
            nbr_bed: vec![nbr_bed],
            nbr_ocean: vec![nbr_ocean],
            phi: vec![phi_i],
            bed: vec![bed_i],
            c: vec![C],
            area: vec![edge_len * edge_len],
            water_depth: vec![if ocean_i {
                (sea_level - bed_i).max(0.0)
            } else {
                0.0
            }],
            ocean: vec![ocean_i],
            precip: vec![500.0],
            temp_c: vec![-20.0],
            amp_c: vec![5.0],
            frictional: None,
            bed_frozen_snow: None,
            bare_acc: vec![0.0],
            bare_sm: vec![0.0],
            ice_contrast: 1.0,
            snow_contrast: 1.0,
            has_wall: true,
            phi_min: phi_i,
            phi_max: phi_i,
        }
    }

    #[test]
    fn margin_point_clamps_deep_ocean_walls_and_preserves_shallow_and_dry_edges() {
        let shelf_cap = GLACIER_MAX_GROUNDING_WATER_DEPTH_M;
        let expected_h = FLOTATION_RATIO * shelf_cap;

        // Shelf cell (-150 m) next to deep ocean wall (-4000 m) at half-edge (t = 0.5).
        let dom_shelf = single_edge_wall_domain(-150.0, -4000.0, true, true, -50_000.0, 100_000.0, 0.0);
        let (t, b_m, h_m) = margin_point(&dom_shelf, 0, 0, -1, &dom_shelf.phi, 0.0, 0.0);
        assert!((t - 0.5).abs() < 1e-12);
        assert!((b_m - (-shelf_cap)).abs() < 1e-12);
        assert!((h_m - expected_h).abs() < 1e-9);

        // Coastal land cliff (+100 m) next to -4000 m wall: midpoint-evaluated wall bed stays
        // clamped at -500 m for all t in [0, 0.5] so `upwind` is strictly monotone in t (#1451).
        let dom_cliff = single_edge_wall_domain(100.0, -4000.0, false, true, -50_000.0, 100_000.0, 0.0);
        let (t_small, b_small, h_small) = margin_point(&dom_cliff, 0, 0, -1, &dom_cliff.phi, 0.0, -49_000.0);
        assert!(t_small > 0.0 && (b_small - (-shelf_cap)).abs() < 1e-12);
        assert!((h_small - expected_h).abs() < 1e-9);
        let (t_half, b_half, h_half) = margin_point(&dom_cliff, 0, 0, -1, &dom_cliff.phi, 0.0, 0.0);
        assert!((t_half - 0.5).abs() < 1e-12);
        assert!((b_half - (-shelf_cap)).abs() < 1e-12);
        assert!((h_half - expected_h).abs() < 1e-9);
        // Steep land (+1000 m) next to -4000 m wall: surface at t=0.10 <= surface at t=0.20 <= t=0.50.
        let dom_steep = single_edge_wall_domain(1000.0, -4000.0, false, true, -50_000.0, 100_000.0, 0.0);
        let mut prev_s = 0.0_f64;
        for d in [-40_000.0, -30_000.0, 0.0] {
            let (tt, bb, hh) = margin_point(&dom_steep, 0, 0, -1, &dom_steep.phi, 0.0, d);
            let s = upwind(bb + hh, bb, 1000.0, C, tt * 100_000.0);
            assert!(s >= prev_s - 1e-12, "steep cliff upwind dropped at d={d}: {s} < {prev_s}");
            prev_s = s;
        }

        // Saturated shelf-less coast (phi == d): t = 0, midpoint bed still clamped to -500 m.
        let (t_sat, b_sat, h_sat) = margin_point(&dom_shelf, 0, 0, -1, &dom_shelf.phi, 0.0, -50_000.0);
        assert_eq!(t_sat, 0.0);
        assert!((b_sat - (-shelf_cap)).abs() < 1e-12);
        assert!((h_sat - expected_h).abs() < 1e-9);

        // Shallow eligible ocean wall (-400 m) is untouched; dry wall has h_m = 0.
        let dom_shallow = single_edge_wall_domain(-150.0, -400.0, true, true, -50_000.0, 100_000.0, 0.0);
        let (_, b_sh, h_sh) = margin_point(&dom_shallow, 0, 0, -1, &dom_shallow.phi, 0.0, 0.0);
        assert!((b_sh - (-275.0)).abs() < 1e-12);
        assert!((h_sh - FLOTATION_RATIO * 275.0).abs() < 1e-9);
        let dom_dry = single_edge_wall_domain(100.0, -4000.0, false, false, -50_000.0, 100_000.0, 0.0);
        let (_, b_dw, h_dw) = margin_point(&dom_dry, 0, 0, -1, &dom_dry.phi, 0.0, 0.0);
        assert!((b_dw - (-1950.0)).abs() < 1e-12);
        assert_eq!(h_dw, 0.0);

        // Nonzero sea level translates cleanly.
        let dom_sl = single_edge_wall_domain(-250.0, -4100.0, true, true, -50_000.0, 100_000.0, -100.0);
        let (_, b_sl, h_sl) = margin_point(&dom_sl, 0, 0, -1, &dom_sl.phi, -100.0, 0.0);
        assert!((b_sl - (-600.0)).abs() < 1e-12);
        assert!((h_sl - expected_h).abs() < 1e-9);
    }

    #[test]
    fn expanding_marine_margin_is_monotone_across_shelf_clamp() {
        // Wall-bounded domain containing both land (+100 m) and eligible shallow-shelf cells
        // (-250 m), surrounded by excluded deep-ocean walls (-4000 m). Sweeps d up to the
        // solver's actual `deep_ocean_wall_d_max` and checks both exact monotonicity across
        // the wall clamp and monotone-flotation inheritance from a larger margin.
        let spacing = 125_000.0;
        let half = 300_000.0;
        let m = (half / spacing) as i32;
        let stride = (2 * m + 1) as usize;
        let mut nodes = Vec::new();
        let mut g2l = vec![-1_i32; stride * stride];
        let mut bed = vec![100.0_f64; stride * stride];
        let mut ocean = vec![false; stride * stride];
        for iy in -m..=m {
            for ix in -m..=m {
                let id = ((iy + m) as usize) * stride + (ix + m) as usize;
                let inside = ix.abs() < m && iy.abs() < m;
                if inside {
                    g2l[id] = nodes.len() as i32;
                    nodes.push(id);
                    if ix == m - 1 {
                        bed[id] = -250.0;
                        ocean[id] = true;
                    }
                } else {
                    bed[id] = -4000.0;
                    ocean[id] = true;
                }
            }
        }
        let mut indptr = vec![0_u32];
        let mut indices = Vec::new();
        let mut lengths = Vec::new();
        let mut phi = vec![0.0_f64; stride * stride];
        for iy in -m..=m {
            for ix in -m..=m {
                let id = ((iy + m) as usize) * stride + (ix + m) as usize;
                phi[id] = (ix.abs().max(iy.abs()) as f64 - m as f64) * spacing;
                for (dx, dy) in [(1, 0), (-1, 0), (0, 1), (0, -1)] {
                    let nx = ix + dx;
                    let ny = iy + dy;
                    if nx.abs() <= m && ny.abs() <= m {
                        let nid = ((ny + m) as usize) * stride + (nx + m) as usize;
                        indices.push(nid as u32);
                        lengths.push(spacing);
                    }
                }
                indptr.push(indices.len() as u32);
            }
        }
        let n_all = stride * stride;
        let dom = build_local_domain(
            &nodes,
            &g2l,
            &indptr,
            &indices,
            &lengths,
            &phi,
            &bed,
            &vec![C; n_all],
            &vec![spacing * spacing; n_all],
            0.0,
            &ocean,
            &vec![0.0; n_all],
            &vec![-20.0; n_all],
            &vec![0.0; n_all],
            None,
            None,
            &vec![0.0; n_all],
            &vec![0.0; n_all],
            1.0,
            1.0,
        );
        assert!(dom.has_wall);
        let d_max = deep_ocean_wall_d_max(&dom, 0.0);
        assert!(d_max > dom.phi_max);

        // 1) Ascending exact sweep: previously grounded active cells stay active and volume is
        //    nondecreasing across the wall-clamp transition (`dom.phi_max..=d_max`).
        let mut prev_vol = 0.0_f64;
        let mut prev_active = vec![false; dom.nodes.len()];
        let mut saw_increase = false;
        let mut max_clamp_jump = 0.0_f64;
        let d_start = (dom.phi_max - 2_000.0) as i64;
        let d_end = d_max as i64;
        for d in (d_start..=d_end).step_by(250) {
            let mut scratch = SweepScratch::new(dom.nodes.len());
            let (exact, _, _, _) =
                build_shape(&dom, d as f64, 0.0, ICE_FLOTATION_PASSES, None, &mut scratch);
            if prev_vol > 0.0 {
                for i in 0..dom.nodes.len() {
                    if prev_active[i] {
                        assert!(exact.active[i], "grounded node {i} deactivated at d={d}");
                    }
                }
                assert!(
                    exact.volume >= prev_vol * (1.0 - 1e-9) - 1e-6,
                    "volume dropped at d={d}: {} < {}",
                    exact.volume,
                    prev_vol
                );
                if (d as f64) > dom.phi_max + 250.0 && exact.active == prev_active {
                    max_clamp_jump = max_clamp_jump.max(exact.volume - prev_vol);
                }
            }
            if exact.volume > prev_vol + 1e-3 {
                saw_increase = true;
            }
            prev_vol = exact.volume;
            prev_active = exact.active;
        }
        assert!(saw_increase && prev_vol > 0.0);
        assert!(
            max_clamp_jump < 0.01 * prev_vol,
            "max_clamp_jump={max_clamp_jump} top_vol={prev_vol} ratio={}",
            max_clamp_jump / prev_vol
        );

        // 2) Verify monotone-flotation `ShapeCache` actually builds a fresh cache-miss shape
        //    using an inherited dropped bit: set shelf bed to -490 m before building the domain
        //    so `nbr_bed` matches, prime at `d_hi = phi_max + 250`, then query a fresh smaller
        //    margin `d_lo = phi_max` and confirm inheritance skips the redundant drop pass.
        let mut drop_bed = bed.clone();
        for iy in -m..=m {
            for ix in -m..=m {
                let id = ((iy + m) as usize) * stride + (ix + m) as usize;
                let inside = ix.abs() < m && iy.abs() < m;
                if inside && ix == m - 1 {
                    drop_bed[id] = -490.0;
                }
            }
        }
        let drop_dom = build_local_domain(
            &nodes, &g2l, &indptr, &indices, &lengths, &phi, &drop_bed, &vec![C; n_all],
            &vec![spacing * spacing; n_all], 0.0, &ocean, &vec![0.0; n_all],
            &vec![-20.0; n_all], &vec![0.0; n_all], None, None, &vec![0.0; n_all],
            &vec![0.0; n_all], 1.0, 1.0,
        );
        let d_lo = drop_dom.phi_max;
        let d_hi = d_lo + 250.0;
        let mut exact_scratch = SweepScratch::new(drop_dom.nodes.len());
        let (exact_lo, _, exact_passes, exact_lo_dropped) =
            build_shape(&drop_dom, d_lo, 0.0, ICE_FLOTATION_PASSES, None, &mut exact_scratch);
        let dropped_idx = exact_lo_dropped.iter().position(|&b| b).expect("expected a dropped shelf cell");
        let mut cache_m = ShapeCache::new(&drop_dom, 0.0, ICE_FLOTATION_PASSES, true);
        let _ = cache_m.get(d_hi);
        let inherited_idx = cache_m.pre_dropped_for(d_lo).expect("expected inherited mask");
        assert!(cache_m.dropped_masks[inherited_idx][dropped_idx]);
        let passes_before = cache_m.flotation_passes;
        let cached_shape = cache_m.get(d_lo);
        assert_eq!(cached_shape.active, exact_lo.active);
        assert!(!cached_shape.active[dropped_idx]);
        assert!((cached_shape.volume - exact_lo.volume).abs() <= 1e-6 * exact_lo.volume.max(1.0));
        let cached_passes = cache_m.flotation_passes - passes_before;
        assert!(cached_passes < exact_passes, "expected inheritance to save passes: {cached_passes} vs {exact_passes}");
    }
}
