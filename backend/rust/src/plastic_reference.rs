// Frozen dense solver from 58340608; this test-only oracle must not follow optimizations (#1303).
use super::{
    LocalDomain, SweepScratch, HashMap, clip_min, compensated_dot, is_grounded_scalar,
    node_rates_scalar, NeumaierSum, FLOTATION_RATIO, GLACIER_MAX_DEPTH_M, ICE_FLOTATION_PASSES,
    ICE_ROOT_MAX_ITERATIONS, ICE_ROOT_TOLERANCE_M,
};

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

    if scratch.capture_passes {
        let surface = &scratch.surface;
        let active = &scratch.active;
        let done = &scratch.done;
        scratch.raw_surface.clear();
        scratch.raw_surface.extend(
            surface
                .iter()
                .zip(active)
                .enumerate()
                .filter_map(|(i, (&value, &is_active))| {
                    is_active.then_some((
                        i,
                        if done[i] { value } else { f64::INFINITY }.to_bits(),
                    ))
                }),
        );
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

pub(super) fn build_shape(
    dom: &LocalDomain,
    d: f64,
    sea_level_m: f64,
    scratch: &mut SweepScratch,
) -> IceShape {
    let n = dom.nodes.len();
    scratch.phi.copy_from_slice(&dom.phi);
    for i in 0..n {
        scratch.active[i] = dom.phi[i] <= d;
    }

    let mut depth = Vec::new();
    let mut cover = Vec::new();

    for attempt in 0..=ICE_FLOTATION_PASSES {
        let (mut dep, mut cov) = plastic_sweep(dom, sea_level_m, d, GLACIER_MAX_DEPTH_M, scratch);
        let mut any_floating = false;
        #[cfg(test)]
        let mut dropped_nodes = Vec::new();
        #[cfg(test)]
        let sweep_active = scratch.capture_passes.then(|| scratch.active.clone());
        for i in 0..n {
            let naturally_floating = dep[i] > 0.0
                && dom.water_depth[i] > 0.0
                && !is_grounded_scalar(dep[i], dom.bed[i], sea_level_m, dom.ocean[i]);
            let forced_final_floating = attempt == ICE_FLOTATION_PASSES
                && scratch.forced_final_flotation_node == Some(i);
            if naturally_floating || forced_final_floating {
                any_floating = true;
                #[cfg(test)]
                if scratch.capture_passes {
                    dropped_nodes.push(i);
                }
                scratch.active[i] = false;
                if attempt < ICE_FLOTATION_PASSES {
                    scratch.phi[i] = f64::NEG_INFINITY;
                } else {
                    dep[i] = 0.0;
                    cov[i] = 0.0;
                }
            }
        }
        depth = dep;
        cover = cov;
        #[cfg(test)]
        if scratch.capture_passes {
            scratch.record_pass_snapshot(
                attempt,
                &depth,
                &cover,
                &dropped_nodes,
                sweep_active.as_deref().expect("snapshot captures sweep membership"),
            );
        }
        if !any_floating {
            break;
        }
    }

    let active = scratch.active.clone();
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
            );
            rate_acc.push(acc);
            rate_sm.push(sm);
            rate_bm.push(bm);
        }
    }
    let volume = compensated_dot(&depth, &dom.area);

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
    }
}

struct ShapeCache<'a> {
    dom: &'a LocalDomain,
    sea_level_m: f64,
    scratch: SweepScratch,
    map: HashMap<u64, usize>,
    shapes: Vec<IceShape>,
}

impl<'a> ShapeCache<'a> {
    fn new(dom: &'a LocalDomain, sea_level_m: f64) -> Self {
        Self {
            dom,
            sea_level_m,
            scratch: SweepScratch::new(dom.nodes.len()),
            map: HashMap::with_capacity(24),
            shapes: Vec::with_capacity(24),
        }
    }

    fn get(&mut self, d: f64) -> &IceShape {
        let key = d.to_bits();
        if let Some(&idx) = self.map.get(&key) {
            return &self.shapes[idx];
        }
        let s = build_shape(self.dom, d, self.sea_level_m, &mut self.scratch);
        let idx = self.shapes.len();
        self.shapes.push(s);
        self.map.insert(key, idx);
        &self.shapes[idx]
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

pub fn solve_plastic_body(
    dom: &LocalDomain,
    opening_m3: f64,
    dt_myr: f64,
    sea_level_m: f64,
    step_m: f64,
    extent_hint: Option<f64>,
) -> (IceShape, f64, f64, f64, f64, bool) {
    let mut cache = ShapeCache::new(dom, sea_level_m);
    let d_min = dom.phi_min - 1.0;
    let d_max = (dom.phi_max - if dom.has_wall { 0.0 } else { 1.0 }).max(d_min);
    let d0 = volume_extent(&mut cache, opening_m3, d_min, d_max, step_m, extent_hint);

    let eval_f = |cache: &mut ShapeCache<'_>, d: f64| -> f64 {
        let s = cache.get(d);
        let (acc, sm, bm) = s.budget_rates(dom);
        s.volume - opening_m3 - dt_myr * (acc - sm - bm)
    };

    let f0 = eval_f(&mut cache, d0);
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
                break;
            }
            lo = hi;
            f_lo = f_hi;
            if hi >= d_max {
                saturated = true;
                break;
            }
        }
    } else {
        hi = d0;
        f_hi = f0;
        loop {
            lo = (hi - step_m).max(d_min);
            f_lo = eval_f(&mut cache, lo);
            if f_lo <= 0.0 {
                break;
            }
            hi = lo;
            f_hi = f_lo;
        }
    }

    let mut final_shape = if saturated {
        cache.get(d_max).clone()
    } else {
        (lo, hi) = bracketed_root(|x| eval_f(&mut cache, x), lo, hi, f_lo, f_hi, ICE_ROOT_TOLERANCE_M);
        let flo_final = eval_f(&mut cache, lo);
        let fhi_final = eval_f(&mut cache, hi);
        let lo_vol = cache.get(lo).volume;
        if lo_vol <= 0.0 || fhi_final.abs() < flo_final.abs() {
            cache.get(hi).clone()
        } else {
            cache.get(lo).clone()
        }
    };

    let (r_acc, r_sm, r_bm) = final_shape.budget_rates(dom);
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

    (final_shape, acc, sm, bm, excess, saturated)
}
