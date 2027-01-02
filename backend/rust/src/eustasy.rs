use std::cmp::Ordering;
use std::collections::{BinaryHeap, HashMap, VecDeque};

use numpy::{PyArray1, PyReadonlyArray1, PyReadonlyArray2, PyUntypedArrayMethods};
use pyo3::prelude::*;

use crate::climate::{clip_min, max_nan, min_nan, NeumaierSum, RHO_ICE, RHO_WATER};
use crate::graph::{build_flood_adjacency_from_neighbor_idx, MarchGraph};

const SOLVE_TOLERANCE_M: f64 = 1.0;
const SOLVE_MAX_ITERS: usize = 80;
const ENCLOSED_OCEAN_KEEP_OVERLAP_FRACTION: f64 = 0.5;

#[derive(Copy, Clone, Debug)]
struct FloodEntry {
    level: f64,
    node: u32,
}

impl PartialEq for FloodEntry {
    fn eq(&self, other: &Self) -> bool {
        self.level == other.level && self.node == other.node
    }
}

impl Eq for FloodEntry {}

impl Ord for FloodEntry {
    fn cmp(&self, other: &Self) -> Ordering {
        other
            .level
            .total_cmp(&self.level)
            .then_with(|| other.node.cmp(&self.node))
    }
}

impl PartialOrd for FloodEntry {
    fn partial_cmp(&self, other: &Self) -> Option<Ordering> {
        Some(self.cmp(other))
    }
}

/// Priority-flood sea-level thresholds per node from `seed` over CSR undirected `adjacency`,
/// optionally pruned at `max_level` (nodes needing a higher threshold stay `INFINITY`).
pub fn seeded_flood_levels_bounded(
    indptr: &[u32],
    adjacency: &[u32],
    elevations: &[f64],
    seed: &[bool],
    max_level: Option<f64>,
) -> Vec<f64> {
    let n = elevations.len();
    let mut level = vec![f64::INFINITY; n];
    let mut heap = BinaryHeap::new();
    let mut plain_queue = VecDeque::new();

    for i in 0..n {
        if seed[i] && !elevations[i].is_nan() {
            let z = elevations[i];
            if max_level.map_or(true, |lim| z <= lim) {
                level[i] = z;
            }
        }
    }

    for i in 0..n {
        if !seed[i] || level[i].is_infinite() {
            continue;
        }
        let reached = level[i];
        let start = indptr[i] as usize;
        let end = indptr[i + 1] as usize;
        for &nb in &adjacency[start..end] {
            let nbu = nb as usize;
            if seed[nbu] {
                continue;
            }
            let z = elevations[nbu];
            if z.is_nan() {
                continue;
            }
            let cand = if reached > z { reached } else { z };
            if max_level.map_or(true, |lim| cand <= lim) && cand < level[nbu] {
                level[nbu] = cand;
                heap.push(FloodEntry {
                    level: cand,
                    node: nb,
                });
            }
        }
    }

    while let Some(FloodEntry {
        level: reached,
        node: start_node,
    }) = heap.pop()
    {
        if reached > level[start_node as usize] {
            continue;
        }
        plain_queue.push_back(start_node);
        while let Some(iu) = plain_queue.pop_front() {
            let i = iu as usize;
            let start = indptr[i] as usize;
            let end = indptr[i + 1] as usize;
            for &nb in &adjacency[start..end] {
                let nbu = nb as usize;
                let z = elevations[nbu];
                if z.is_nan() {
                    continue;
                }
                let cand = if reached > z { reached } else { z };
                if max_level.map_or(true, |lim| cand <= lim) && cand < level[nbu] {
                    level[nbu] = cand;
                    if z <= reached {
                        plain_queue.push_back(nb);
                    } else {
                        heap.push(FloodEntry {
                            level: cand,
                            node: nb,
                        });
                    }
                }
            }
        }
    }

    level
}

pub fn seeded_flood_levels_core(
    indptr: &[u32],
    adjacency: &[u32],
    elevations: &[f64],
    seed: &[bool],
) -> Vec<f64> {
    seeded_flood_levels_bounded(indptr, adjacency, elevations, seed, None)
}

#[inline]
fn volume_at_level(levels: &[f64], floor: &[f64], areas: &[f64], h: f64) -> f64 {
    let mut total = NeumaierSum::default();
    for i in 0..levels.len() {
        if levels[i] <= h {
            let d = h - floor[i];
            if d > 0.0 {
                total.add(areas[i] * d);
            }
        }
    }
    total.finish()
}

#[inline]
fn volume_at_bracketed(
    v_blo_always: f64,
    area_always: f64,
    blo: f64,
    coastal: &[(f64, f64, f64)],
    h: f64,
) -> f64 {
    let mut coastal_sum = NeumaierSum::default();
    for &(lvl, flr, area) in coastal {
        if lvl <= h {
            let d = h - flr;
            if d > 0.0 {
                coastal_sum.add(area * d);
            }
        }
    }
    (v_blo_always + area_always * (h - blo)) + coastal_sum.finish()
}

/// Cached bounded flood levels reused across glacier-march sea-level re-solves
/// whenever the seed and every elevation <= `bhi` are bit-identical.
pub struct FloodLevelsMemo {
    bhi: f64,
    seed: Vec<bool>,
    elevations: Vec<f64>,
    levels: Vec<f64>,
}

const FLOOD_MEMO_HEADROOM_M: f64 = 25.0;

fn flood_memo_valid(memo: &FloodLevelsMemo, elevations: &[f64], seed: &[bool], bhi: f64) -> bool {
    if !(memo.bhi >= bhi) || memo.seed != seed || memo.elevations.len() != elevations.len() {
        return false;
    }
    memo.elevations.iter().zip(elevations).all(|(&old_z, &new_z)| {
        old_z.to_bits() == new_z.to_bits() || (old_z > bhi && new_z > bhi)
    })
}

fn solve_bracketed_with_levels(
    bounded: &[f64],
    floor: &[f64],
    areas: &[f64],
    water_volume_m3: f64,
    blo: f64,
    bhi: f64,
    tolerance_m3: f64,
) -> Option<f64> {
    let mut v_blo_acc = NeumaierSum::default();
    let mut area_acc = NeumaierSum::default();
    let mut coastal: Vec<(f64, f64, f64)> = Vec::new();
    for i in 0..bounded.len() {
        let lvl = bounded[i];
        if lvl <= bhi {
            let flr = floor[i];
            let a = areas[i];
            if lvl <= blo && flr <= blo {
                v_blo_acc.add(a * (blo - flr));
                area_acc.add(a);
            } else {
                coastal.push((lvl, flr, a));
            }
        }
    }
    let v_blo_always = v_blo_acc.finish();
    let area_always = area_acc.finish();
    let v_blo = volume_at_bracketed(v_blo_always, area_always, blo, &coastal, blo);
    let v_bhi = volume_at_bracketed(v_blo_always, area_always, blo, &coastal, bhi);
    if v_blo <= water_volume_m3 && water_volume_m3 <= v_bhi {
        let mut lo = blo;
        let mut hi = bhi;
        for _ in 0..SOLVE_MAX_ITERS {
            let mid = 0.5 * (lo + hi);
            let v = volume_at_bracketed(v_blo_always, area_always, blo, &coastal, mid);
            if (v - water_volume_m3).abs() < tolerance_m3 {
                return Some(mid);
            }
            if v < water_volume_m3 {
                lo = mid;
            } else {
                hi = mid;
            }
        }
        return Some(0.5 * (lo + hi));
    }
    None
}

#[allow(clippy::too_many_arguments)]
pub fn solve_sea_level_connected_core(
    indptr: &[u32],
    adjacency: &[u32],
    elevations: &[f64],
    areas: &[f64],
    ice_water_m: Option<&[f64]>,
    water_volume_m3: f64,
    seed: &[bool],
    bracket: Option<(f64, f64)>,
) -> f64 {
    solve_sea_level_connected_memo(
        None,
        indptr,
        adjacency,
        elevations,
        areas,
        ice_water_m,
        water_volume_m3,
        seed,
        bracket,
    )
}

#[allow(clippy::too_many_arguments)]
pub fn solve_sea_level_connected_memo(
    mut flood_memo: Option<&mut Option<FloodLevelsMemo>>,
    indptr: &[u32],
    adjacency: &[u32],
    elevations: &[f64],
    areas: &[f64],
    ice_water_m: Option<&[f64]>,
    water_volume_m3: f64,
    seed: &[bool],
    bracket: Option<(f64, f64)>,
) -> f64 {
    let n = elevations.len();
    if n == 0 {
        return 0.0;
    }
    let mut min_z = f64::INFINITY;
    let mut max_z = f64::NEG_INFINITY;
    let mut total_area_acc = NeumaierSum::default();
    for i in 0..n {
        let z = elevations[i];
        min_z = min_nan(min_z, z);
        max_z = max_nan(max_z, z);
        total_area_acc.add(areas[i]);
    }
    let total_area = total_area_acc.finish();
    if water_volume_m3 <= 0.0 || total_area <= 0.0 {
        return min_z;
    }

    let floor: Vec<f64> = match ice_water_m {
        Some(iw) => elevations
            .iter()
            .zip(iw.iter())
            .map(|(&z, &w)| z + clip_min(w, 0.0))
            .collect(),
        None => elevations.to_vec(),
    };
    let tolerance_m3 = SOLVE_TOLERANCE_M * total_area / (n as f64);

    if let Some((blo, bhi)) = bracket {
        if blo < bhi {
            let solved = if let Some(memo_slot) = flood_memo.as_deref_mut() {
                let hit = memo_slot
                    .as_ref()
                    .is_some_and(|m| flood_memo_valid(m, elevations, seed, bhi));
                if !hit {
                    let bhi_cache = bhi + FLOOD_MEMO_HEADROOM_M;
                    let levels =
                        seeded_flood_levels_bounded(indptr, adjacency, elevations, seed, Some(bhi_cache));
                    *memo_slot = Some(FloodLevelsMemo {
                        bhi: bhi_cache,
                        seed: seed.to_vec(),
                        elevations: elevations.to_vec(),
                        levels,
                    });
                }
                let bounded = &memo_slot.as_ref().unwrap().levels;
                solve_bracketed_with_levels(
                    bounded, &floor, areas, water_volume_m3, blo, bhi, tolerance_m3,
                )
            } else {
                let bounded =
                    seeded_flood_levels_bounded(indptr, adjacency, elevations, seed, Some(bhi));
                solve_bracketed_with_levels(
                    &bounded, &floor, areas, water_volume_m3, blo, bhi, tolerance_m3,
                )
            };
            if let Some(level) = solved {
                return level;
            }
        }
    }

    let levels = seeded_flood_levels_core(indptr, adjacency, elevations, seed);
    let mut lo = min_z;
    let mut hi = max_z + water_volume_m3 / total_area + 1.0;
    // An ice column can raise the liquid floor above the highest bed. Keep the historical
    // bracket whenever it still covers the budget so Earth defaults stay bit-identical.
    if volume_at_level(&levels, &floor, areas, hi) < water_volume_m3 {
        let floor_max = floor.iter().copied().fold(f64::NEG_INFINITY, f64::max);
        hi = max_z.max(floor_max) + water_volume_m3 / total_area + 1.0;
    }

    for _ in 0..SOLVE_MAX_ITERS {
        let mid = 0.5 * (lo + hi);
        let v = volume_at_level(&levels, &floor, areas, mid);
        if (v - water_volume_m3).abs() < tolerance_m3 {
            return mid;
        }
        if v < water_volume_m3 {
            lo = mid;
        } else {
            hi = mid;
        }
    }
    0.5 * (lo + hi)
}

#[inline]
fn uf_find(parent: &mut [u32], mut x: u32) -> u32 {
    while parent[x as usize] != x {
        let p = parent[x as usize];
        parent[x as usize] = parent[p as usize];
        x = parent[x as usize];
    }
    x
}

pub fn below_sea_components_core(below: &[bool], neighbor_idx: &[i32], n: usize, k: usize) -> Vec<i32> {
    let mut parent: Vec<u32> = (0..n as u32).collect();
    for i in 0..n {
        if !below[i] {
            continue;
        }
        let mut ri = uf_find(&mut parent, i as u32);
        let row = &neighbor_idx[i * k..(i + 1) * k];
        for &nb in row {
            if nb < 0 {
                continue;
            }
            let u = nb as usize;
            if !below[u] {
                continue;
            }
            let rj = uf_find(&mut parent, u as u32);
            if ri != rj {
                parent[ri as usize] = rj;
                ri = rj;
            }
        }
    }
    let mut labels = vec![0_i32; n];
    let mut root_label = vec![-1_i32; n];
    let mut count = 0_i32;
    for i in 0..n {
        let r = uf_find(&mut parent, i as u32) as usize;
        if root_label[r] < 0 {
            root_label[r] = count;
            count += 1;
        }
        labels[i] = root_label[r];
    }
    labels
}

#[allow(clippy::too_many_arguments)]
pub fn connected_ocean_mask_core(
    elevation: &[f64],
    sea_level_m: f64,
    neighbor_idx: &[i32],
    k: usize,
    areas_m2: Option<&[f64]>,
    prior_ocean: Option<&[bool]>,
    enclosed_min_area_km2: f64,
    enclosed_keep_area_km2: f64,
    planet_radius_km: f64,
) -> Vec<bool> {
    let below = below_sea_level(elevation, sea_level_m);
    let components = ocean_components(&below, neighbor_idx, k, areas_m2, planet_radius_km);
    classify_ocean(
        &below,
        components.as_ref(),
        areas_m2,
        planet_radius_km,
        prior_ocean,
        enclosed_min_area_km2,
        enclosed_keep_area_km2,
    )
}

fn below_sea_level(elevation: &[f64], sea_level_m: f64) -> Vec<bool> {
    elevation.iter().map(|&z| z <= sea_level_m).collect()
}

fn default_node_area_m2(n: usize, planet_radius_km: f64) -> f64 {
    4.0 * std::f64::consts::PI * (planet_radius_km * 1000.0).powi(2) / (n as f64)
}

/// The below-sea-level bodies: `node_comp[i]` is node i's body (-1 above sea level),
/// numbered by each body's lowest node, `comp_area` each body's area summed in node order,
/// and `largest` the first body of largest area. Finding them is all of the mask's cost.
pub struct OceanComponents {
    node_comp: Vec<i32>,
    comp_area: Vec<f64>,
    largest: usize,
}

/// The bodies, or `None` when every node is below sea level (the mask is then `below`
/// whatever the graph, so no search runs).
fn ocean_components(
    below: &[bool],
    neighbor_idx: &[i32],
    k: usize,
    areas_m2: Option<&[f64]>,
    planet_radius_km: f64,
) -> Option<OceanComponents> {
    if below.iter().all(|&b| b) {
        return None;
    }
    let raw = union_find_labels(below, neighbor_idx, k);
    Some(canonical_components(below, &raw, below.len(), areas_m2, planet_radius_km))
}

/// Each below-sea-level node's union-find root over the k-NN rows (-1 above sea level).
fn union_find_labels(below: &[bool], neighbor_idx: &[i32], k: usize) -> Vec<i32> {
    let n = below.len();
    let mut parent: Vec<u32> = (0..n as u32).collect();
    for i in 0..n {
        if !below[i] {
            continue;
        }
        let mut ri = uf_find(&mut parent, i as u32);
        let row = &neighbor_idx[i * k..(i + 1) * k];
        for &nb in row {
            if nb < 0 {
                continue;
            }
            let u = nb as usize;
            if !below[u] {
                continue;
            }
            let rj = uf_find(&mut parent, u as u32);
            if ri != rj {
                parent[ri as usize] = rj;
                ri = rj;
            }
        }
    }
    (0..n)
        .map(|i| if below[i] { uf_find(&mut parent, i as u32) as i32 } else { -1 })
        .collect()
}

/// Bodies from any labelling of the below-sea-level nodes by body (`raw[i]` in
/// `0..n_ids`, -1 above sea level): renumbered by lowest node and summed in node order, so
/// two labellings of the same bodies give bit-identical results.
fn canonical_components(
    below: &[bool],
    raw: &[i32],
    n_ids: usize,
    areas_m2: Option<&[f64]>,
    planet_radius_km: f64,
) -> OceanComponents {
    let n = below.len();
    let default_area = default_node_area_m2(n, planet_radius_km);
    let mut id_to_comp = vec![-1_i32; n_ids];
    let mut node_comp = vec![-1_i32; n];
    let mut comp_area: Vec<f64> = Vec::new();
    for i in 0..n {
        if !below[i] {
            continue;
        }
        let r = raw[i] as usize;
        if id_to_comp[r] < 0 {
            id_to_comp[r] = comp_area.len() as i32;
            comp_area.push(0.0);
        }
        let c = id_to_comp[r];
        node_comp[i] = c;
        comp_area[c as usize] += areas_m2.map_or(default_area, |arr| arr[i]);
    }
    let mut largest = 0usize;
    for (c, &area) in comp_area.iter().enumerate().skip(1) {
        if area > comp_area[largest] {
            largest = c;
        }
    }
    OceanComponents {
        node_comp,
        comp_area,
        largest,
    }
}

/// The ocean mask from the bodies: the largest body, and every other body big enough to be
/// an enclosed ocean (the smaller keep threshold when the prior mask held most of it).
/// With no node, every node or one body below sea level, the mask is `below` itself.
fn classify_ocean(
    below: &[bool],
    components: Option<&OceanComponents>,
    areas_m2: Option<&[f64]>,
    planet_radius_km: f64,
    prior_ocean: Option<&[bool]>,
    enclosed_min_area_km2: f64,
    enclosed_keep_area_km2: f64,
) -> Vec<bool> {
    let comps = match components {
        Some(c) if c.comp_area.len() > 1 => c,
        _ => return below.to_vec(),
    };
    let n = below.len();
    let n_comps = comps.comp_area.len();
    let mut comp_prior_area = vec![0.0_f64; n_comps];
    if let Some(po) = prior_ocean {
        let default_area = default_node_area_m2(n, planet_radius_km);
        for i in 0..n {
            if below[i] && po[i] {
                comp_prior_area[comps.node_comp[i] as usize] +=
                    areas_m2.map_or(default_area, |arr| arr[i]);
            }
        }
    }

    let mut qualifies = vec![false; n_comps];
    for c in 0..n_comps {
        let was_ocean = prior_ocean.is_some()
            && comp_prior_area[c] >= ENCLOSED_OCEAN_KEEP_OVERLAP_FRACTION * comps.comp_area[c];
        let threshold_m2 = if was_ocean {
            enclosed_keep_area_km2
        } else {
            enclosed_min_area_km2
        } * 1e6;
        if comps.comp_area[c] >= threshold_m2 {
            qualifies[c] = true;
        }
    }
    qualifies[comps.largest] = true;

    (0..n)
        .map(|i| below[i] && qualifies[comps.node_comp[i] as usize])
        .collect()
}

/// Most nodes an incremental update may change, and visit while proving a drained body
/// still connected, before it gives up and the bodies are found afresh.
const INCREMENTAL_MAX_CHANGED: usize = 256;
const INCREMENTAL_MAX_VISITS: usize = 8_192;

/// The new bodies' labelling after `changed` nodes crossed sea level, from the old bodies
/// (`old.node_comp`, over `old_below`) and the symmetric graph (`adj_indptr`, `adj`).
/// `None` when it cannot prove the result: a drained node may have split its body, which
/// a search from the body's remaining neighbours of the drained nodes must rule out within
/// `INCREMENTAL_MAX_VISITS`.
///
/// Why it is exact: the new graph is the old one minus the drained nodes plus the flooded
/// ones. If each old body's remaining nodes are connected in the new graph (they are when
/// all their neighbours of drained nodes are, since any path through a drained node enters
/// and leaves it through those neighbours), the only new connections come through flooded
/// nodes, so the new bodies are the old ones merged through flooded nodes.
fn incremental_labels(
    old_below: &[bool],
    below: &[bool],
    old: &OceanComponents,
    changed: &[usize],
    adj_indptr: &[u32],
    adj: &[u32],
) -> Option<Vec<i32>> {
    let neighbours = |i: usize| &adj[adj_indptr[i] as usize..adj_indptr[i + 1] as usize];
    let n_old = old.comp_area.len();
    // Each old body's remaining neighbours of drained nodes.
    let mut seeds: Vec<(i32, u32)> = Vec::new();
    for &r in changed.iter().filter(|&&i| old_below[i]) {
        for &v in neighbours(r) {
            let vu = v as usize;
            if below[vu] && old_below[vu] {
                seeds.push((old.node_comp[vu], v));
            }
        }
    }
    seeds.sort_unstable();
    seeds.dedup();
    let mut visits = 0usize;
    for group in seeds.chunk_by(|a, b| a.0 == b.0) {
        if group.len() > 1 && !seeds_connected(group, below, &neighbours, &mut visits) {
            return None;
        }
    }

    // Merge old bodies through flooded nodes: ids 0..n_old are old bodies, n_old + j the
    // j-th flooded node.
    let flooded: Vec<usize> = changed.iter().copied().filter(|&i| below[i]).collect();
    let flooded_id = |i: usize| flooded.binary_search(&i).ok().map(|j| (n_old + j) as u32);
    let mut parent: Vec<u32> = (0..(n_old + flooded.len()) as u32).collect();
    for (j, &f) in flooded.iter().enumerate() {
        for &v in neighbours(f) {
            let vu = v as usize;
            if !below[vu] {
                continue;
            }
            let other = flooded_id(vu).unwrap_or(old.node_comp[vu] as u32);
            let (ra, rb) = (uf_find(&mut parent, (n_old + j) as u32), uf_find(&mut parent, other));
            if ra != rb {
                parent[ra as usize] = rb;
            }
        }
    }
    Some(
        (0..below.len())
            .map(|i| {
                if !below[i] {
                    -1
                } else {
                    let id = flooded_id(i).unwrap_or_else(|| old.node_comp[i] as u32);
                    uf_find(&mut parent, id) as i32
                }
            })
            .collect(),
    )
}

/// Whether the `seeds` (one body's remaining neighbours of drained nodes) are connected
/// through below-sea-level nodes: a search from all of them at once, joining searches
/// where they meet, until one remains (true), one runs out of nodes (false: the body
/// split), or `INCREMENTAL_MAX_VISITS` is spent across the call (false).
fn seeds_connected<'a, F: Fn(usize) -> &'a [u32]>(
    seeds: &[(i32, u32)],
    below: &[bool],
    neighbours: &F,
    visits: &mut usize,
) -> bool {
    let mut owner: HashMap<u32, u32> = HashMap::new();
    let mut parent: Vec<u32> = (0..seeds.len() as u32).collect();
    let mut groups = seeds.len();
    let mut queue = VecDeque::new();
    for (g, &(_, s)) in seeds.iter().enumerate() {
        owner.insert(s, g as u32);
        queue.push_back(s);
    }
    while let Some(u) = queue.pop_front() {
        *visits += 1;
        if *visits > INCREMENTAL_MAX_VISITS {
            return false;
        }
        let gu = uf_find(&mut parent, owner[&u]);
        for &v in neighbours(u as usize) {
            if !below[v as usize] {
                continue;
            }
            match owner.get(&v) {
                None => {
                    owner.insert(v, gu);
                    queue.push_back(v);
                }
                Some(&gv) => {
                    let (ra, rb) = (uf_find(&mut parent, gu), uf_find(&mut parent, gv));
                    if ra != rb {
                        parent[ra as usize] = rb;
                        groups -= 1;
                        if groups == 1 {
                            return true;
                        }
                    }
                }
            }
        }
    }
    false
}

/// The last ocean mask a `MarchGraph` computed, with every input it depends on (#1100).
/// Across a march's sea-level re-solves few nodes cross sea level (none in 228 of 243
/// re-solves on a young Density-4 world, a mean of 2.7 on a 67.9 Myr one), so the bodies,
/// the costly part, are reused when the below-sea-level set and areas are bit-identical,
/// or updated around the crossing nodes, and the whole mask is reused when the prior and
/// thresholds are identical too. Bodies are numbered and summed in node order however
/// they were found, so the mask is exactly the one a fresh classification gives.
pub struct OceanMaskMemo {
    below: Vec<bool>,
    areas_m2: Option<Vec<f64>>,
    planet_radius_km: f64,
    components: Option<OceanComponents>,
    prior_ocean: Option<Vec<bool>>,
    enclosed_km2: (f64, f64),
    result: Vec<bool>,
}

/// How a memoised call got its mask (for tests).
#[derive(Debug, PartialEq, Eq, Hash, Clone, Copy)]
pub enum MemoUse {
    Recomputed,
    Updated,
    Reclassified,
    Reused,
}

fn same_bits(a: Option<&[f64]>, b: Option<&[f64]>) -> bool {
    match (a, b) {
        (None, None) => true,
        (Some(a), Some(b)) => {
            a.len() == b.len() && a.iter().zip(b).all(|(x, y)| x.to_bits() == y.to_bits())
        }
        _ => false,
    }
}

/// The nodes whose below-sea-level state differs, or `None` past `INCREMENTAL_MAX_CHANGED`.
fn changed_nodes(old: &[bool], new: &[bool]) -> Option<Vec<usize>> {
    let mut changed = Vec::new();
    for (i, (&a, &b)) in old.iter().zip(new).enumerate() {
        if a != b {
            if changed.len() == INCREMENTAL_MAX_CHANGED {
                return None;
            }
            changed.push(i);
        }
    }
    Some(changed)
}

/// `connected_ocean_mask_core` through `memo`, the march graph's last mask. `adjacency`
/// is the graph's symmetric form of `neighbor_idx` (for incremental updates).
#[allow(clippy::too_many_arguments)]
pub fn connected_ocean_mask_memo(
    memo: &mut Option<OceanMaskMemo>,
    elevation: &[f64],
    sea_level_m: f64,
    neighbor_idx: &[i32],
    k: usize,
    adjacency: Option<(&[u32], &[u32])>,
    areas_m2: Option<&[f64]>,
    prior_ocean: Option<&[bool]>,
    enclosed_min_area_km2: f64,
    enclosed_keep_area_km2: f64,
    planet_radius_km: f64,
) -> (Vec<bool>, MemoUse) {
    let below = below_sea_level(elevation, sea_level_m);
    let enclosed = (enclosed_min_area_km2, enclosed_keep_area_km2);
    let classify = |below: &[bool], comps: Option<&OceanComponents>| {
        classify_ocean(
            below,
            comps,
            areas_m2,
            planet_radius_km,
            prior_ocean,
            enclosed_min_area_km2,
            enclosed_keep_area_km2,
        )
    };
    let mut used = MemoUse::Recomputed;
    let mut components = None;
    if let Some(m) = memo.as_mut().filter(|m| {
        m.planet_radius_km.to_bits() == planet_radius_km.to_bits()
            && same_bits(m.areas_m2.as_deref(), areas_m2)
    }) {
        if m.below == below {
            if m.prior_ocean.as_deref() == prior_ocean
                && m.enclosed_km2.0.to_bits() == enclosed.0.to_bits()
                && m.enclosed_km2.1.to_bits() == enclosed.1.to_bits()
            {
                return (m.result.clone(), MemoUse::Reused);
            }
            m.result = classify(&below, m.components.as_ref());
            m.prior_ocean = prior_ocean.map(<[bool]>::to_vec);
            m.enclosed_km2 = enclosed;
            return (m.result.clone(), MemoUse::Reclassified);
        }
        if let (Some(old), Some((adj_indptr, adj)), false) =
            (m.components.as_ref(), adjacency, below.iter().all(|&b| b))
        {
            components = changed_nodes(&m.below, &below)
                .and_then(|changed| {
                    incremental_labels(&m.below, &below, old, &changed, adj_indptr, adj)
                })
                .map(|raw| {
                    let n_ids = raw.iter().max().map_or(0, |&r| r.max(0) as usize + 1);
                    canonical_components(&below, &raw, n_ids, areas_m2, planet_radius_km)
                });
            if components.is_some() {
                used = MemoUse::Updated;
            }
        }
    }
    if used == MemoUse::Recomputed {
        components = ocean_components(&below, neighbor_idx, k, areas_m2, planet_radius_km);
    }
    let result = classify(&below, components.as_ref());
    if let Some(m) = memo.as_mut().filter(|m| {
        m.planet_radius_km.to_bits() == planet_radius_km.to_bits()
            && same_bits(m.areas_m2.as_deref(), areas_m2)
    }) {
        m.below = below;
        m.components = components;
        m.prior_ocean = prior_ocean.map(<[bool]>::to_vec);
        m.enclosed_km2 = enclosed;
        m.result = result.clone();
    } else {
        *memo = Some(OceanMaskMemo {
            below,
            areas_m2: areas_m2.map(<[f64]>::to_vec),
            planet_radius_km,
            components,
            prior_ocean: prior_ocean.map(<[bool]>::to_vec),
            enclosed_km2: enclosed,
            result: result.clone(),
        });
    }
    (result, used)
}

#[pyfunction]
#[pyo3(signature = (elevations, seed, indptr=None, adjacency=None, neighbor_idx=None, rust_graph=None))]
pub fn seeded_flood_levels<'py>(
    py: Python<'py>,
    elevations: PyReadonlyArray1<'py, f64>,
    seed: PyReadonlyArray1<'py, bool>,
    indptr: Option<PyReadonlyArray1<'py, i64>>,
    adjacency: Option<PyReadonlyArray1<'py, i64>>,
    neighbor_idx: Option<PyReadonlyArray2<'py, i64>>,
    rust_graph: Option<&MarchGraph>,
) -> PyResult<Bound<'py, PyArray1<f64>>> {
    let elev = elevations.as_slice()?;
    let seed_slice = seed.as_slice()?;

    if let Some(rg) = rust_graph {
        if let (Some(fi), Some(fe)) = (&rg.flood_indptr, &rg.flood_edges) {
            let levels = py.detach(|| seeded_flood_levels_core(fi, fe, elev, seed_slice));
            return Ok(PyArray1::from_vec(py, levels));
        }
    }

    if let (Some(ip), Some(adj)) = (indptr, adjacency) {
        let ip_slice = ip.as_slice()?;
        let adj_slice = adj.as_slice()?;
        let levels = py.detach(|| {
            let ip_u: Vec<u32> = ip_slice.iter().map(|&v| v as u32).collect();
            let adj_u: Vec<u32> = adj_slice.iter().map(|&v| v as u32).collect();
            seeded_flood_levels_core(&ip_u, &adj_u, elev, seed_slice)
        });
        return Ok(PyArray1::from_vec(py, levels));
    }

    if let Some(nb) = neighbor_idx {
        let shape = nb.shape();
        let n = shape[0];
        let k = shape[1];
        let nb_slice = nb.as_slice()?;
        let levels = py.detach(|| {
            let (fi, fe) = build_flood_adjacency_from_neighbor_idx(nb_slice, n, k);
            seeded_flood_levels_core(&fi, &fe, elev, seed_slice)
        });
        return Ok(PyArray1::from_vec(py, levels));
    }

    Err(pyo3::exceptions::PyValueError::new_err(
        "seeded_flood_levels requires rust_graph, (indptr, adjacency), or neighbor_idx",
    ))
}

#[pyfunction]
#[allow(clippy::too_many_arguments)]
#[pyo3(signature = (elevations, areas_m2, water_volume_m3, seed, ice_water_m=None, bracket=None, indptr=None, adjacency=None, neighbor_idx=None, rust_graph=None))]
pub fn solve_sea_level_connected<'py>(
    py: Python<'py>,
    elevations: PyReadonlyArray1<'py, f64>,
    areas_m2: PyReadonlyArray1<'py, f64>,
    water_volume_m3: f64,
    seed: PyReadonlyArray1<'py, bool>,
    ice_water_m: Option<PyReadonlyArray1<'py, f64>>,
    bracket: Option<(f64, f64)>,
    indptr: Option<PyReadonlyArray1<'py, i64>>,
    adjacency: Option<PyReadonlyArray1<'py, i64>>,
    neighbor_idx: Option<PyReadonlyArray2<'py, i64>>,
    rust_graph: Option<&MarchGraph>,
) -> PyResult<f64> {
    let elev = elevations.as_slice()?;
    let areas = areas_m2.as_slice()?;
    let seed_slice = seed.as_slice()?;
    let iw_slice = match &ice_water_m {
        Some(arr) => Some(arr.as_slice()?),
        None => None,
    };

    if let Some(rg) = rust_graph {
        if let (Some(fi), Some(fe)) = (&rg.flood_indptr, &rg.flood_edges) {
            let memo = &rg.flood_levels_memo;
            return Ok(py.detach(|| {
                let mut guard = memo.lock().unwrap_or_else(|poisoned| {
                    let mut guard = poisoned.into_inner();
                    *guard = None;
                    guard
                });
                solve_sea_level_connected_memo(
                    Some(&mut guard),
                    fi,
                    fe,
                    elev,
                    areas,
                    iw_slice,
                    water_volume_m3,
                    seed_slice,
                    bracket,
                )
            }));
        }
    }

    if let (Some(ip), Some(adj)) = (indptr, adjacency) {
        let ip_slice = ip.as_slice()?;
        let adj_slice = adj.as_slice()?;
        return Ok(py.detach(|| {
            let ip_u: Vec<u32> = ip_slice.iter().map(|&v| v as u32).collect();
            let adj_u: Vec<u32> = adj_slice.iter().map(|&v| v as u32).collect();
            solve_sea_level_connected_core(
                &ip_u,
                &adj_u,
                elev,
                areas,
                iw_slice,
                water_volume_m3,
                seed_slice,
                bracket,
            )
        }));
    }

    if let Some(nb) = neighbor_idx {
        let shape = nb.shape();
        let n = shape[0];
        let k = shape[1];
        let nb_slice = nb.as_slice()?;
        return Ok(py.detach(|| {
            let (fi, fe) = build_flood_adjacency_from_neighbor_idx(nb_slice, n, k);
            solve_sea_level_connected_core(
                &fi,
                &fe,
                elev,
                areas,
                iw_slice,
                water_volume_m3,
                seed_slice,
                bracket,
            )
        }));
    }

    Err(pyo3::exceptions::PyValueError::new_err(
        "solve_sea_level_connected requires rust_graph, (indptr, adjacency), or neighbor_idx",
    ))
}

#[pyfunction]
#[pyo3(signature = (below, neighbor_idx=None, rust_graph=None))]
pub fn below_sea_components<'py>(
    py: Python<'py>,
    below: PyReadonlyArray1<'py, bool>,
    neighbor_idx: Option<PyReadonlyArray2<'py, i64>>,
    rust_graph: Option<&MarchGraph>,
) -> PyResult<Bound<'py, PyArray1<i32>>> {
    let below_slice = below.as_slice()?;
    let labels = if let Some(rg) = rust_graph {
        if let Some(nb) = &rg.neighbor_idx {
            let n = below_slice.len();
            let k = rg.neighbor_k;
            py.detach(|| below_sea_components_core(below_slice, nb, n, k))
        } else {
            return Err(pyo3::exceptions::PyValueError::new_err("rust_graph missing neighbor_idx"));
        }
    } else if let Some(nb) = neighbor_idx {
        let shape = nb.shape();
        let nb_slice = nb.as_slice()?;
        py.detach(|| {
            let nb_i32: Vec<i32> = nb_slice.iter().map(|&v| v as i32).collect();
            below_sea_components_core(below_slice, &nb_i32, shape[0], shape[1])
        })
    } else {
        return Err(pyo3::exceptions::PyValueError::new_err("neighbor_idx or rust_graph required"));
    };
    Ok(PyArray1::from_vec(py, labels))
}

/// Union-find core of Python `eustasy._seeded_connected_mask`: unions every below-`h` node with
/// its below-`h` neighbors, then marks a node `true` iff it is below `h` and its component's root
/// is reachable from some `seed_below` node (#1043).
pub fn seeded_connected_mask_core(
    neighbor_idx: &[i64],
    n: usize,
    k: usize,
    below: &[bool],
    seed_below: &[bool],
) -> Vec<bool> {
    let mut parent: Vec<u32> = (0..n as u32).collect();
    for i in 0..n {
        if !below[i] {
            continue;
        }
        let row = &neighbor_idx[i * k..(i + 1) * k];
        for &nb in row {
            if nb < 0 {
                continue;
            }
            let nbu = nb as usize;
            if nbu >= n || !below[nbu] {
                continue;
            }
            let ri = uf_find(&mut parent, i as u32);
            let rj = uf_find(&mut parent, nbu as u32);
            if ri != rj {
                parent[ri as usize] = rj;
            }
        }
    }
    let mut seed_roots = vec![false; n];
    for i in 0..n {
        if seed_below[i] {
            let r = uf_find(&mut parent, i as u32) as usize;
            seed_roots[r] = true;
        }
    }
    let mut result = vec![false; n];
    for i in 0..n {
        if below[i] && seed_roots[uf_find(&mut parent, i as u32) as usize] {
            result[i] = true;
        }
    }
    result
}

#[pyfunction]
pub fn seeded_connected_mask<'py>(
    py: Python<'py>,
    neighbor_idx: PyReadonlyArray2<'py, i64>,
    below: PyReadonlyArray1<'py, bool>,
    seed_below: PyReadonlyArray1<'py, bool>,
) -> PyResult<Bound<'py, PyArray1<bool>>> {
    let shape = neighbor_idx.shape();
    let n = shape[0];
    let k = shape[1];
    let nb_slice = neighbor_idx.as_slice()?;
    let below_slice = below.as_slice()?;
    let seed_slice = seed_below.as_slice()?;
    if below_slice.len() != n || seed_slice.len() != n {
        return Err(pyo3::exceptions::PyValueError::new_err(
            "below and seed_below must match neighbor_idx rows",
        ));
    }
    let out = py.detach(|| seeded_connected_mask_core(nb_slice, n, k, below_slice, seed_slice));
    Ok(PyArray1::from_vec(py, out))
}

#[pyfunction]
pub fn flood_adjacency<'py>(
    py: Python<'py>,
    neighbor_idx: PyReadonlyArray2<'py, i64>,
) -> PyResult<(Bound<'py, PyArray1<i64>>, Bound<'py, PyArray1<i64>>)> {
    let shape = neighbor_idx.shape();
    let n = shape[0];
    let k = shape[1];
    let nb_slice = neighbor_idx.as_slice()?;
    let (indptr, adj) = py.detach(|| {
        let (ip, ad) = build_flood_adjacency_from_neighbor_idx(nb_slice, n, k);
        (
            ip.into_iter().map(|v| v as i64).collect::<Vec<i64>>(),
            ad.into_iter().map(|v| v as i64).collect::<Vec<i64>>(),
        )
    });
    Ok((PyArray1::from_vec(py, indptr), PyArray1::from_vec(py, adj)))
}

#[pyfunction]
#[allow(clippy::too_many_arguments)]
#[pyo3(signature = (elevation, sea_level_m, enclosed_min_area_km2, enclosed_keep_area_km2, planet_radius_km, neighbor_idx=None, areas_m2=None, prior_ocean=None, rust_graph=None))]
pub fn connected_ocean_mask<'py>(
    py: Python<'py>,
    elevation: PyReadonlyArray1<'py, f64>,
    sea_level_m: f64,
    enclosed_min_area_km2: f64,
    enclosed_keep_area_km2: f64,
    planet_radius_km: f64,
    neighbor_idx: Option<PyReadonlyArray2<'py, i64>>,
    areas_m2: Option<PyReadonlyArray1<'py, f64>>,
    prior_ocean: Option<PyReadonlyArray1<'py, bool>>,
    rust_graph: Option<&MarchGraph>,
) -> PyResult<Bound<'py, PyArray1<bool>>> {
    let elev_slice = elevation.as_slice()?;
    let areas_slice = match &areas_m2 {
        Some(a) => Some(a.as_slice()?),
        None => None,
    };
    let prior_slice = match &prior_ocean {
        Some(p) => Some(p.as_slice()?),
        None => None,
    };

    let mask = if let Some(rg) = rust_graph {
        if let Some(nb) = &rg.neighbor_idx {
            let k = rg.neighbor_k;
            let memo = &rg.ocean_mask_memo;
            py.detach(|| {
                // A poisoned memo may be half-written: drop it and classify afresh.
                let mut guard = memo.lock().unwrap_or_else(|poisoned| {
                    let mut guard = poisoned.into_inner();
                    *guard = None;
                    guard
                });
                let adjacency = match (&rg.flood_indptr, &rg.flood_edges) {
                    (Some(fi), Some(fe)) => Some((&fi[..], &fe[..])),
                    _ => None,
                };
                connected_ocean_mask_memo(
                    &mut guard,
                    elev_slice,
                    sea_level_m,
                    nb,
                    k,
                    adjacency,
                    areas_slice,
                    prior_slice,
                    enclosed_min_area_km2,
                    enclosed_keep_area_km2,
                    planet_radius_km,
                )
                .0
            })
        } else {
            return Err(pyo3::exceptions::PyValueError::new_err("rust_graph missing neighbor_idx"));
        }
    } else if let Some(nb) = neighbor_idx {
        let shape = nb.shape();
        let nb_slice = nb.as_slice()?;
        py.detach(|| {
            let nb_i32: Vec<i32> = nb_slice.iter().map(|&v| v as i32).collect();
            connected_ocean_mask_core(
                elev_slice,
                sea_level_m,
                &nb_i32,
                shape[1],
                areas_slice,
                prior_slice,
                enclosed_min_area_km2,
                enclosed_keep_area_km2,
                planet_radius_km,
            )
        })
    } else {
        return Err(pyo3::exceptions::PyValueError::new_err("neighbor_idx or rust_graph required"));
    };

    let _ = (RHO_ICE, RHO_WATER);
    Ok(PyArray1::from_vec(py, mask))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn naive_flood(indptr: &[u32], adj: &[u32], elev: &[f64], seed: &[bool]) -> Vec<f64> {
        let n = elev.len();
        let mut level = vec![f64::INFINITY; n];
        let mut heap = BinaryHeap::new();
        for i in 0..n {
            if seed[i] && !elev[i].is_nan() {
                level[i] = elev[i];
                heap.push(FloodEntry {
                    level: level[i],
                    node: i as u32,
                });
            }
        }
        while let Some(FloodEntry { level: reached, node: iu }) = heap.pop() {
            let i = iu as usize;
            if reached > level[i] {
                continue;
            }
            for &nb in &adj[indptr[i] as usize..indptr[i + 1] as usize] {
                let nbu = nb as usize;
                let z = elev[nbu];
                if z.is_nan() {
                    continue;
                }
                let cand = if reached > z { reached } else { z };
                if cand < level[nbu] {
                    level[nbu] = cand;
                    heap.push(FloodEntry { level: cand, node: nb });
                }
            }
        }
        level
    }

    #[test]
    fn test_flood_matches_naive_with_ties_and_nan() {
        let nb = vec![1, -1, 0, 2, 1, 3, 2, 4, 3, -1];
        let (ip, adj) = build_flood_adjacency_from_neighbor_idx(&nb, 5, 2);
        let elev = vec![-100.0, -50.0, -50.0, f64::NAN, -200.0];
        let seed = vec![true, false, false, false, false];
        let fast = seeded_flood_levels_core(&ip, &adj, &elev, &seed);
        let slow = naive_flood(&ip, &adj, &elev, &seed);
        assert_eq!(fast.len(), slow.len());
        for (a, b) in fast.iter().zip(slow.iter()) {
            assert_eq!(a.to_bits(), b.to_bits());
        }
    }

    #[test]
    fn test_bounded_warm_bracket_matches_unlimited_and_fallback() {
        let nb = vec![1, -1, 0, 2, 1, 3, 2, 4, 3, 5, 4, -1];
        let (ip, adj) = build_flood_adjacency_from_neighbor_idx(&nb, 6, 2);
        let elev = vec![-200.0, -150.0, -80.0, -10.0, 200.0, 500.0];
        let areas = vec![1e10; 6];
        let seed = vec![true, false, false, false, false, false];
        let ice_w = vec![0.0, 0.0, 20.0, 5.0, 0.0, 0.0];
        let budget = 2.0e12;

        let unbracketed = solve_sea_level_connected_core(&ip, &adj, &elev, &areas, Some(&ice_w), budget, &seed, None);
        let warm_hit = solve_sea_level_connected_core(
            &ip, &adj, &elev, &areas, Some(&ice_w), budget, &seed, Some((unbracketed - 25.0, unbracketed + 25.0)),
        );
        let stale_miss = solve_sea_level_connected_core(
            &ip, &adj, &elev, &areas, Some(&ice_w), budget, &seed, Some((-300.0, -250.0)),
        );
        assert!((warm_hit - unbracketed).abs() < 1e-10);
        assert_eq!(stale_miss.to_bits(), unbracketed.to_bits());
    }

    /// `connected_ocean_mask_core` as it was before #1100, verbatim: the staged core and the
    /// memo must both reproduce it.
    #[allow(clippy::too_many_arguments)]
    fn reference_ocean_mask(
        elevation: &[f64],
        sea_level_m: f64,
        neighbor_idx: &[i32],
        k: usize,
        areas_m2: Option<&[f64]>,
        prior_ocean: Option<&[bool]>,
        enclosed_min_area_km2: f64,
        enclosed_keep_area_km2: f64,
        planet_radius_km: f64,
    ) -> Vec<bool> {
        let n = elevation.len();
        let mut below = vec![false; n];
        let mut any_below = false;
        let mut all_below = true;
        for i in 0..n {
            let b = elevation[i] <= sea_level_m;
            below[i] = b;
            if b {
                any_below = true;
            } else {
                all_below = false;
            }
        }
        if n == 0 || !any_below || all_below {
            return below;
        }

        let mut parent: Vec<u32> = (0..n as u32).collect();
        for i in 0..n {
            if !below[i] {
                continue;
            }
            let mut ri = uf_find(&mut parent, i as u32);
            let row = &neighbor_idx[i * k..(i + 1) * k];
            for &nb in row {
                if nb < 0 {
                    continue;
                }
                let u = nb as usize;
                if !below[u] {
                    continue;
                }
                let rj = uf_find(&mut parent, u as u32);
                if ri != rj {
                    parent[ri as usize] = rj;
                    ri = rj;
                }
            }
        }

        // Quick check for single below-sea-level component before allocating component maps.
        let mut first_root = u32::MAX;
        let mut single_comp = true;
        for i in 0..n {
            if !below[i] {
                continue;
            }
            let r = uf_find(&mut parent, i as u32);
            if first_root == u32::MAX {
                first_root = r;
            } else if r != first_root {
                single_comp = false;
                break;
            }
        }
        if single_comp {
            return below;
        }

        let mut root_to_comp = vec![-1_i32; n];
        let mut node_comp = vec![-1_i32; n];
        let mut n_comps = 0_usize;
        let default_area = 4.0 * std::f64::consts::PI * (planet_radius_km * 1000.0).powi(2) / (n as f64);

        let mut comp_area: Vec<f64> = Vec::new();
        let mut comp_prior_area: Vec<f64> = Vec::new();

        for i in 0..n {
            if !below[i] {
                continue;
            }
            let r = uf_find(&mut parent, i as u32) as usize;
            let c = if root_to_comp[r] < 0 {
                let idx = n_comps as i32;
                root_to_comp[r] = idx;
                comp_area.push(0.0);
                comp_prior_area.push(0.0);
                n_comps += 1;
                idx
            } else {
                root_to_comp[r]
            };
            node_comp[i] = c;
            let cu = c as usize;
            let a = areas_m2.map_or(default_area, |arr| arr[i]);
            comp_area[cu] += a;
            if let Some(po) = prior_ocean {
                if po[i] {
                    comp_prior_area[cu] += a;
                }
            }
        }

        let mut largest_idx = 0usize;
        let mut largest_area = comp_area[0];
        for c in 1..n_comps {
            if comp_area[c] > largest_area {
                largest_area = comp_area[c];
                largest_idx = c;
            }
        }

        let mut qualifies = vec![false; n_comps];
        for c in 0..n_comps {
            let was_ocean = prior_ocean.is_some()
                && comp_prior_area[c] >= ENCLOSED_OCEAN_KEEP_OVERLAP_FRACTION * comp_area[c];
            let threshold_m2 = if was_ocean {
                enclosed_keep_area_km2
            } else {
                enclosed_min_area_km2
            } * 1e6;
            if comp_area[c] >= threshold_m2 {
                qualifies[c] = true;
            }
        }
        qualifies[largest_idx] = true;

        let mut result = vec![false; n];
        for i in 0..n {
            if below[i] {
                let c = node_comp[i] as usize;
                if qualifies[c] {
                    result[i] = true;
                }
            }
        }
        result
    }

    /// A 40 x 40 lattice (4-neighbour, with -1 padding) whose bed has a deep ocean along
    /// x = 0, two enclosed basins of different sizes, and a coastal shelf at -3..3 m so a
    /// moving sea level floods and drains nodes.
    fn lattice() -> (Vec<f64>, Vec<i32>, Vec<f64>) {
        let w = 40usize;
        let n = w * w;
        let mut elev = vec![500.0; n];
        let mut nb = vec![-1_i32; n * 5];
        let mut areas = vec![0.0; n];
        for y in 0..w {
            for x in 0..w {
                let i = y * w + x;
                areas[i] = 1.0e9 + 1.0e6 * ((i * 7919) % 101) as f64;
                if x < 6 {
                    elev[i] = -2_000.0;
                } else if x < 9 {
                    elev[i] = -3.0 + (y % 7) as f64;
                } else if (14..22).contains(&x) && (5..15).contains(&y) {
                    elev[i] = -400.0;
                } else if (28..31).contains(&x) && (25..28).contains(&y) {
                    elev[i] = -50.0;
                }
                let mut s = 0;
                for (dx, dy) in [(-1i64, 0i64), (1, 0), (0, -1), (0, 1)] {
                    let (xx, yy) = (x as i64 + dx, y as i64 + dy);
                    if (0..w as i64).contains(&xx) && (0..w as i64).contains(&yy) {
                        nb[i * 5 + s] = (yy as usize * w + xx as usize) as i32;
                        s += 1;
                    }
                }
            }
        }
        (elev, nb, areas)
    }

    fn adjacency_of(nb: &[i32], n: usize, k: usize) -> (Vec<u32>, Vec<u32>) {
        let nb64: Vec<i64> = nb.iter().map(|&v| v as i64).collect();
        build_flood_adjacency_from_neighbor_idx(&nb64, n, k)
    }

    #[test]
    fn memo_matches_the_pre_1100_mask_along_a_march_like_sequence() {
        let (elev, nb, areas) = lattice();
        let n = elev.len();
        let (ai, ae) = adjacency_of(&nb, n, 5);
        let adjacency = Some((&ai[..], &ae[..]));
        let (big_basin, small_basin) = (5_000.0, 2_500.0);
        let mut memo = None;
        let mut prior: Option<Vec<bool>> = None;
        use MemoUse::*;
        let steps: &[(f64, Option<&[f64]>, f64, MemoUse)] = &[
            (0.0, Some(&areas), big_basin, Recomputed),
            (0.4, Some(&areas), big_basin, Reclassified), // same below, new prior
            (0.6, Some(&areas), big_basin, Reused),       // prior now settled
            (1.5, Some(&areas), big_basin, Updated),      // shelf nodes flood
            (1.5, Some(&areas), small_basin, Reclassified), // new threshold
            (1.5, None, small_basin, Recomputed),         // default areas
            (-2.5, None, small_basin, Updated),           // shelf drains
            (-2.5, None, small_basin, Reclassified),
            (-2.5, None, small_basin, Reused),
            (-3_000.0, None, small_basin, Recomputed),    // nothing below: too many changes
            (-3_000.0, None, small_basin, Reclassified),
            (-3_000.0, None, small_basin, Reused),
            (1_000.0, None, small_basin, Recomputed),     // everything below
        ];
        for (call, &(sea_level, a, min_km2, expected)) in steps.iter().enumerate() {
            let want = reference_ocean_mask(
                &elev, sea_level, &nb, 5, a, prior.as_deref(), min_km2, 1_000.0, 6371.0,
            );
            let core = connected_ocean_mask_core(
                &elev, sea_level, &nb, 5, a, prior.as_deref(), min_km2, 1_000.0, 6371.0,
            );
            let (got, used) = connected_ocean_mask_memo(
                &mut memo, &elev, sea_level, &nb, 5, adjacency, a, prior.as_deref(), min_km2,
                1_000.0, 6371.0,
            );
            assert_eq!(core, want, "staged core, call {call}");
            assert_eq!(got, want, "memo, call {call}");
            assert_eq!(used, expected, "memo path, call {call}");
            prior = Some(got);
        }
        // An unchanged below set with a changed prior that flips an enclosed basin's
        // threshold: the reclassification must see it.
        let sea_level = 0.0;
        let mut memo = None;
        let first = connected_ocean_mask_memo(
            &mut memo, &elev, sea_level, &nb, 5, adjacency, Some(&areas), None, 1.0e9, 1.0, 6371.0,
        );
        let held: Vec<bool> = (0..n).map(|i| elev[i] <= sea_level).collect();
        let (got, used) = connected_ocean_mask_memo(
            &mut memo, &elev, sea_level, &nb, 5, adjacency, Some(&areas), Some(&held), 1.0e9, 1.0,
            6371.0,
        );
        let want = reference_ocean_mask(
            &elev, sea_level, &nb, 5, Some(&areas), Some(&held), 1.0e9, 1.0, 6371.0,
        );
        assert_eq!(used, MemoUse::Reclassified);
        assert_eq!(got, want);
        assert_ne!(got, first.0, "the prior should keep the enclosed basins");
    }

    /// Sea level random-walks over a rough 60 x 60 lattice (8-neighbour k-NN rows, as the
    /// planet's are) whose shelf is full of saddles, so crossing nodes merge, split and
    /// create bodies; every memoised mask must equal the pre-#1100 core's, through both
    /// incremental updates and the fallbacks.
    #[test]
    fn incremental_updates_match_the_pre_1100_mask_through_merges_and_splits() {
        let w = 60usize;
        let n = w * w;
        let k = 8;
        let mut state = 0x2545_F491_4F6C_DD1D_u64;
        let mut unit = move || {
            state ^= state << 13;
            state ^= state >> 7;
            state ^= state << 17;
            (state % 1_000_000) as f64 / 1_000_000.0
        };
        let mut elev = vec![0.0; n];
        let mut nb = vec![-1_i32; n * k];
        let areas: Vec<f64> = (0..n).map(|_| 1.0e9 * (1.0 + unit())).collect();
        for y in 0..w {
            for x in 0..w {
                let i = y * w + x;
                elev[i] = if x < 4 { -3_000.0 } else { 20.0 * unit() - 10.0 + 0.05 * x as f64 };
                let mut s = 0;
                for (dx, dy) in [(-1i64, 0i64), (1, 0), (0, -1), (0, 1), (-1, -1), (1, 1), (-1, 1), (1, -1)] {
                    let (xx, yy) = (x as i64 + dx, y as i64 + dy);
                    if (0..w as i64).contains(&xx) && (0..w as i64).contains(&yy) && unit() < 0.85 {
                        nb[i * k + s] = (yy as usize * w + xx as usize) as i32;
                        s += 1;
                    }
                }
            }
        }
        let (ai, ae) = adjacency_of(&nb, n, k);
        let mut memo = None;
        let mut prior: Option<Vec<bool>> = None;
        let mut sea_level = -2.0;
        let mut counts = std::collections::HashMap::new();
        for call in 0..600 {
            sea_level += 0.08 * (unit() - 0.5);
            let want = reference_ocean_mask(
                &elev, sea_level, &nb, k, Some(&areas), prior.as_deref(), 20_000.0, 3_000.0, 6371.0,
            );
            let (got, used) = connected_ocean_mask_memo(
                &mut memo, &elev, sea_level, &nb, k, Some((&ai[..], &ae[..])), Some(&areas),
                prior.as_deref(), 20_000.0, 3_000.0, 6371.0,
            );
            assert_eq!(got, want, "call {call}, sea level {sea_level}");
            *counts.entry(used).or_insert(0) += 1;
            prior = Some(got);
        }
        assert!(counts.get(&MemoUse::Updated).copied().unwrap_or(0) > 100, "{counts:?}");
        assert!(counts.get(&MemoUse::Recomputed).copied().unwrap_or(0) > 1, "{counts:?}");
    }
}
