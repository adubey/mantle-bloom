use std::cmp::Ordering;

use rayon::join;

const LEAF_SIZE: usize = 16;
const LEAF_BIT: u32 = 1 << 31;
const NO_NODE: u32 = u32::MAX;
// Median splits keep the depth near log2(n / LEAF_SIZE), so 64 slots cover any u32-sized cloud.
const STACK_DEPTH: usize = 64;
// Parallelize top-level tree builds above this point count.
const PARALLEL_BUILD_MIN: usize = 8192;

/// How a squared distance is rounded.
///
/// `scipy.spatial.cKDTree` sums `dx², dy², dz²` in that order, but whether each product is
/// rounded before the add depends on how its wheel was compiled: clang's default
/// `-ffp-contract=on` fuses `s += d * d` into a multiply-add on arm64, while baseline x86-64
/// builds round every product. Using the same rounding as the installed scipy keeps every
/// distance, and every threshold and nearest-node choice built on one, bit-identical to the
/// Python fallback (#1042).
pub trait Metric: Copy + Send + Sync + 'static {
    fn norm2(dx: f64, dy: f64, dz: f64) -> f64;

    #[inline(always)]
    fn d2(a: [f64; 3], b: [f64; 3]) -> f64 {
        Self::norm2(a[0] - b[0], a[1] - b[1], a[2] - b[2])
    }
}

/// Every product rounded: `(dx*dx + dy*dy) + dz*dz`.
#[derive(Clone, Copy)]
pub struct Plain;

/// The last two products fused into multiply-adds: `fma(dz, dz, fma(dy, dy, dx*dx))`.
#[derive(Clone, Copy)]
pub struct Fused;

impl Metric for Plain {
    #[inline(always)]
    fn norm2(dx: f64, dy: f64, dz: f64) -> f64 {
        dx * dx + dy * dy + dz * dz
    }
}

impl Metric for Fused {
    #[inline(always)]
    fn norm2(dx: f64, dy: f64, dz: f64) -> f64 {
        dz.mul_add(dz, dy.mul_add(dy, dx * dx))
    }
}

/// Largest `f32` value `<= v` (guaranteed conservative lower bound in `f64`).
#[inline(always)]
fn floor_f32(v: f64) -> f32 {
    let f = v as f32;
    if (f as f64) > v { f.next_down() } else { f }
}

/// Smallest `f32` value `>= v` (guaranteed conservative upper bound in `f64`).
#[inline(always)]
fn ceil_f32(v: f64) -> f32 {
    let f = v as f32;
    if (f as f64) < v { f.next_up() } else { f }
}

#[inline(always)]
fn box_to_f32(lo: [f64; 3], hi: [f64; 3]) -> ([f32; 3], [f32; 3]) {
    (
        [floor_f32(lo[0]), floor_f32(lo[1]), floor_f32(lo[2])],
        [ceil_f32(hi[0]), ceil_f32(hi[1]), ceil_f32(hi[2])],
    )
}

/// Lower bound on `M::d2(p, q)` for every point `q` in the conservative `f32` box `[lo, hi]`.
///
/// Since `(lo[a] as f64) <= q[a] <= (hi[a] as f64)`, each branchless per-axis offset is at most
/// `|p[a] - q[a]|` as rounded (IEEE 754 subtraction is monotonic), and squaring and both `Plain`
/// and `Fused` sums are monotonic in non-negative operands, so the bound never exceeds any point's
/// own computed distance, exact ties included.
#[inline(always)]
fn box_bound_f32<M: Metric>(lo: [f32; 3], hi: [f32; 3], p: [f64; 3]) -> f64 {
    let dx = (lo[0] as f64 - p[0]).max(0.0).max(p[0] - hi[0] as f64);
    let dy = (lo[1] as f64 - p[1]).max(0.0).max(p[1] - hi[1] as f64);
    let dz = (lo[2] as f64 - p[2]).max(0.0).max(p[2] - hi[2] as f64);
    M::norm2(dx, dy, dz)
}

/// One internal tree split with both children's conservative `f32` bounding boxes stored inline,
/// fitting in a single 64-byte cache line so traversal evaluates both children without chasing
/// pointers into pruned subtrees.
#[repr(C, align(64))]
#[derive(Clone, Copy)]
struct InternalNode {
    left_lo: [f32; 3],
    left_hi: [f32; 3],
    right_lo: [f32; 3],
    right_hi: [f32; 3],
    /// High bit (`LEAF_BIT`) distinguishes a leaf index (`leaf_starts[i]..leaf_starts[i+1]`)
    /// from an internal node index into `nodes`.
    left: u32,
    right: u32,
}

/// Balanced static 3D k-d tree over unit-sphere node positions.
///
/// Median splits along each node's widest axis, with every internal node keeping both children's
/// tight conservative `f32` bounding boxes inline in one cache line and leaves stored in SoA
/// layout (`px`, `py`, `pz`, `ids`) for auto-vectorized SIMD distance sweeps.
///
/// Exact squared-distance ties break toward the smaller original point index, whatever the
/// tree's layout. `cKDTree` keeps whichever tied point its traversal reaches first, which
/// depends on its leaf size and build options, so the two agree on every query without an
/// exact tie (#1042).
pub struct KdTree {
    nodes: Vec<InternalNode>,
    /// Contiguous leaf point-range boundaries: leaf `i` covers `leaf_starts[i]..leaf_starts[i+1]`.
    leaf_starts: Vec<u32>,
    px: Vec<f64>,
    py: Vec<f64>,
    pz: Vec<f64>,
    ids: Vec<u32>,
    root: u32,
    root_lo: [f32; 3],
    root_hi: [f32; 3],
}

#[inline(always)]
fn better(a: (f64, u32), b: (f64, u32)) -> bool {
    a.0 < b.0 || (a.0 == b.0 && a.1 < b.1)
}

#[inline]
fn bounds(items: &[(u32, [f64; 3])]) -> ([f64; 3], [f64; 3]) {
    let mut lo0 = f64::INFINITY;
    let mut lo1 = f64::INFINITY;
    let mut lo2 = f64::INFINITY;
    let mut hi0 = f64::NEG_INFINITY;
    let mut hi1 = f64::NEG_INFINITY;
    let mut hi2 = f64::NEG_INFINITY;
    for &(_, p) in items {
        lo0 = lo0.min(p[0]);
        lo1 = lo1.min(p[1]);
        lo2 = lo2.min(p[2]);
        hi0 = hi0.max(p[0]);
        hi1 = hi1.max(p[1]);
        hi2 = hi2.max(p[2]);
    }
    ([lo0, lo1, lo2], [hi0, hi1, hi2])
}

#[inline(always)]
fn leaf_d2s<M: Metric>(
    p: [f64; 3],
    xs: &[f64],
    ys: &[f64],
    zs: &[f64],
    out: &mut [f64; LEAF_SIZE],
) -> usize {
    let len = xs.len();
    assert!(len <= LEAF_SIZE && ys.len() == len && zs.len() == len);
    let (px, py, pz) = (p[0], p[1], p[2]);
    let dst = &mut out[..len];
    let xs = &xs[..len];
    let ys = &ys[..len];
    let zs = &zs[..len];
    for i in 0..len {
        let dx = px - xs[i];
        let dy = py - ys[i];
        let dz = pz - zs[i];
        dst[i] = M::norm2(dx, dy, dz);
    }
    len
}

struct SubtreeBuild {
    nodes: Vec<InternalNode>,
    leaf_starts: Vec<u32>,
    root: u32,
    lo: [f32; 3],
    hi: [f32; 3],
}

impl KdTree {
    pub fn build(points: &[[f64; 3]]) -> Self {
        let items: Vec<(u32, [f64; 3])> = points
            .iter()
            .enumerate()
            .map(|(i, &p)| (i as u32, p))
            .collect();
        Self::build_from_items(items)
    }

    /// Build directly from a flat contiguous `(n, 3)` float64 slice without an intermediate
    /// `Vec<[f64; 3]>` copy.
    pub fn build_flat(xs: &[f64]) -> Self {
        let n = xs.len() / 3;
        let items: Vec<(u32, [f64; 3])> = (0..n)
            .map(|i| (i as u32, [xs[3 * i], xs[3 * i + 1], xs[3 * i + 2]]))
            .collect();
        Self::build_from_items(items)
    }

    fn build_from_items(mut items: Vec<(u32, [f64; 3])>) -> Self {
        let n = items.len();
        if n == 0 {
            return Self {
                nodes: Vec::new(),
                leaf_starts: Vec::new(),
                px: Vec::new(),
                py: Vec::new(),
                pz: Vec::new(),
                ids: Vec::new(),
                root: NO_NODE,
                root_lo: [0.0; 3],
                root_hi: [0.0; 3],
            };
        }

        let (nodes, mut leaf_starts, root, root_lo, root_hi) = if n >= PARALLEL_BUILD_MIN {
            let sub = Self::build_subtree_par(&mut items, 0, 3);
            (sub.nodes, sub.leaf_starts, sub.root, sub.lo, sub.hi)
        } else {
            let mut nodes = Vec::with_capacity((n / LEAF_SIZE).max(1));
            let mut leaf_starts = Vec::with_capacity((n / LEAF_SIZE).max(1) + 1);
            let (root, lo, hi) = Self::build_node_seq(&mut items, 0, &mut nodes, &mut leaf_starts);
            (nodes, leaf_starts, root, lo, hi)
        };
        leaf_starts.push(n as u32);

        let mut px = Vec::with_capacity(n);
        let mut py = Vec::with_capacity(n);
        let mut pz = Vec::with_capacity(n);
        let mut ids = Vec::with_capacity(n);
        for (id, p) in items {
            ids.push(id);
            px.push(p[0]);
            py.push(p[1]);
            pz.push(p[2]);
        }
        Self {
            nodes,
            leaf_starts,
            px,
            py,
            pz,
            ids,
            root,
            root_lo,
            root_hi,
        }
    }

    pub fn len(&self) -> usize {
        self.ids.len()
    }

    fn split_axis(lo: [f64; 3], hi: [f64; 3]) -> usize {
        let span = [hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2]];
        if span[1] > span[0] && span[1] >= span[2] {
            1
        } else if span[2] > span[0] && span[2] > span[1] {
            2
        } else {
            0
        }
    }

    fn build_node_seq(
        items: &mut [(u32, [f64; 3])],
        base_offset: u32,
        nodes: &mut Vec<InternalNode>,
        leaf_starts: &mut Vec<u32>,
    ) -> (u32, [f32; 3], [f32; 3]) {
        let (lo64, hi64) = bounds(items);
        let (lo32, hi32) = box_to_f32(lo64, hi64);
        let len = items.len();
        if len <= LEAF_SIZE {
            let leaf_idx = leaf_starts.len() as u32;
            leaf_starts.push(base_offset);
            return (LEAF_BIT | leaf_idx, lo32, hi32);
        }

        let axis = Self::split_axis(lo64, hi64);
        let mid = len / 2;
        items.select_nth_unstable_by(mid, |a, b| {
            a.1[axis]
                .partial_cmp(&b.1[axis])
                .unwrap_or(Ordering::Equal)
        });
        let (left_slice, right_slice) = items.split_at_mut(mid);
        let node_idx = nodes.len() as u32;
        nodes.push(InternalNode {
            left_lo: [0.0; 3],
            left_hi: [0.0; 3],
            right_lo: [0.0; 3],
            right_hi: [0.0; 3],
            left: NO_NODE,
            right: NO_NODE,
        });
        let (left, left_lo, left_hi) =
            Self::build_node_seq(left_slice, base_offset, nodes, leaf_starts);
        let (right, right_lo, right_hi) =
            Self::build_node_seq(right_slice, base_offset + mid as u32, nodes, leaf_starts);
        nodes[node_idx as usize] = InternalNode {
            left_lo,
            left_hi,
            right_lo,
            right_hi,
            left,
            right,
        };
        (node_idx, lo32, hi32)
    }

    fn build_subtree_par(
        items: &mut [(u32, [f64; 3])],
        base_offset: u32,
        par_depth: u32,
    ) -> SubtreeBuild {
        let len = items.len();
        if par_depth == 0 || len < PARALLEL_BUILD_MIN / 2 {
            let mut nodes = Vec::with_capacity((len / LEAF_SIZE).max(1));
            let mut leaf_starts = Vec::with_capacity((len / LEAF_SIZE).max(1));
            let (root, lo, hi) =
                Self::build_node_seq(items, base_offset, &mut nodes, &mut leaf_starts);
            return SubtreeBuild {
                nodes,
                leaf_starts,
                root,
                lo,
                hi,
            };
        }

        let (lo64, hi64) = bounds(items);
        let (lo32, hi32) = box_to_f32(lo64, hi64);
        let axis = Self::split_axis(lo64, hi64);
        let mid = len / 2;
        items.select_nth_unstable_by(mid, |a, b| {
            a.1[axis]
                .partial_cmp(&b.1[axis])
                .unwrap_or(Ordering::Equal)
        });
        let (left_slice, right_slice) = items.split_at_mut(mid);
        let (left_sub, right_sub) = join(
            || Self::build_subtree_par(left_slice, base_offset, par_depth - 1),
            || Self::build_subtree_par(right_slice, base_offset + mid as u32, par_depth - 1),
        );

        let left_node_off = 1_u32;
        let right_node_off = 1_u32 + left_sub.nodes.len() as u32;
        let right_leaf_off = left_sub.leaf_starts.len() as u32;

        let remap = |child: u32, node_off: u32, leaf_off: u32| -> u32 {
            if (child & LEAF_BIT) != 0 {
                LEAF_BIT | ((child & !LEAF_BIT) + leaf_off)
            } else {
                child + node_off
            }
        };

        let mut nodes = Vec::with_capacity(1 + left_sub.nodes.len() + right_sub.nodes.len());
        nodes.push(InternalNode {
            left_lo: left_sub.lo,
            left_hi: left_sub.hi,
            right_lo: right_sub.lo,
            right_hi: right_sub.hi,
            left: remap(left_sub.root, left_node_off, 0),
            right: remap(right_sub.root, right_node_off, right_leaf_off),
        });
        for mut n in left_sub.nodes {
            n.left = remap(n.left, left_node_off, 0);
            n.right = remap(n.right, left_node_off, 0);
            nodes.push(n);
        }
        for mut n in right_sub.nodes {
            n.left = remap(n.left, right_node_off, right_leaf_off);
            n.right = remap(n.right, right_node_off, right_leaf_off);
            nodes.push(n);
        }

        let mut leaf_starts =
            Vec::with_capacity(left_sub.leaf_starts.len() + right_sub.leaf_starts.len());
        leaf_starts.extend_from_slice(&left_sub.leaf_starts);
        leaf_starts.extend_from_slice(&right_sub.leaf_starts);

        SubtreeBuild {
            nodes,
            leaf_starts,
            root: 0,
            lo: lo32,
            hi: hi32,
        }
    }

    /// Visit every leaf that may hold a point within `limit(state)` squared distance of `p`,
    /// nearer child first, descending directly into the nearer child without pushing it onto the
    /// stack and checking each popped node's bound against the tightened limit.
    #[inline(always)]
    fn walk<M: Metric, S>(
        &self,
        p: [f64; 3],
        state: &mut S,
        limit: impl Fn(&S) -> f64,
        mut leaf: impl FnMut(&mut S, &[f64], &[f64], &[f64], &[u32]),
    ) {
        if self.root == NO_NODE {
            return;
        }
        if box_bound_f32::<M>(self.root_lo, self.root_hi, p) > limit(state) {
            return;
        }
        let mut stack = [(0u32, 0.0f64); STACK_DEPTH];
        let mut sp = 0usize;
        let mut cur = self.root;

        loop {
            if (cur & LEAF_BIT) != 0 {
                let li = (cur & !LEAF_BIT) as usize;
                let s = self.leaf_starts[li] as usize;
                let e = self.leaf_starts[li + 1] as usize;
                leaf(state, &self.px[s..e], &self.py[s..e], &self.pz[s..e], &self.ids[s..e]);
            } else {
                let node = &self.nodes[cur as usize];
                let bl = box_bound_f32::<M>(node.left_lo, node.left_hi, p);
                let br = box_bound_f32::<M>(node.right_lo, node.right_hi, p);
                let ((near, bn), (far, bf)) = if bl <= br {
                    ((node.left, bl), (node.right, br))
                } else {
                    ((node.right, br), (node.left, bl))
                };
                let lim = limit(state);
                if bn <= lim {
                    if bf <= lim {
                        stack[sp] = (far, bf);
                        sp += 1;
                    }
                    cur = near;
                    continue;
                }
            }

            let lim = limit(state);
            loop {
                if sp == 0 {
                    return;
                }
                sp -= 1;
                let (next, bound) = stack[sp];
                if bound <= lim {
                    cur = next;
                    break;
                }
            }
        }
    }

    /// The nearest point with squared distance strictly below `ub2`, as `(d2, id)`.
    pub fn nearest<M: Metric>(&self, p: [f64; 3], ub2: f64) -> Option<(f64, u32)> {
        let mut best = (f64::INFINITY, u32::MAX);
        let mut d2s = [0.0f64; LEAF_SIZE];
        self.walk::<M, _>(
            p,
            &mut best,
            |b| b.0.min(ub2),
            |b, xs, ys, zs, ids| {
                let len = leaf_d2s::<M>(p, xs, ys, zs, &mut d2s);
                let cap = b.0.min(ub2);
                let mut min_d2 = f64::INFINITY;
                for &d2 in &d2s[..len] {
                    min_d2 = min_d2.min(d2);
                }
                if min_d2 <= cap {
                    for i in 0..len {
                        let d2 = d2s[i];
                        if d2 <= b.0 && d2 < ub2 {
                            let cand = (d2, ids[i]);
                            if better(cand, *b) {
                                *b = cand;
                            }
                        }
                    }
                }
            },
        );
        (best.1 != u32::MAX).then_some(best)
    }

    /// Exact nearest point strictly below `ub2`, warm-started from an optional known point in the
    /// tree `(hint_pt, hint_id)`, returning `(d2, id, winning_pt)` so coherent batches can chain
    /// hints across adjacent queries.
    #[inline]
    pub fn nearest_with_hint<M: Metric>(
        &self,
        p: [f64; 3],
        ub2: f64,
        hint: Option<([f64; 3], u32)>,
    ) -> Option<(f64, u32, [f64; 3])> {
        let mut best = match hint {
            Some((hp, hid)) => {
                let hd2 = M::d2(p, hp);
                if hd2 < ub2 {
                    (hd2, hid, hp)
                } else {
                    (f64::INFINITY, u32::MAX, [0.0; 3])
                }
            }
            None => (f64::INFINITY, u32::MAX, [0.0; 3]),
        };
        let mut d2s = [0.0f64; LEAF_SIZE];
        self.walk::<M, _>(
            p,
            &mut best,
            |b| b.0.min(ub2),
            |b, xs, ys, zs, ids| {
                let len = leaf_d2s::<M>(p, xs, ys, zs, &mut d2s);
                let cap = b.0.min(ub2);
                let mut min_d2 = f64::INFINITY;
                for &d2 in &d2s[..len] {
                    min_d2 = min_d2.min(d2);
                }
                if min_d2 <= cap {
                    for i in 0..len {
                        let d2 = d2s[i];
                        if d2 <= b.0 && d2 < ub2 {
                            let cand = (d2, ids[i]);
                            if better(cand, (b.0, b.1)) {
                                *b = (d2, ids[i], [xs[i], ys[i], zs[i]]);
                            }
                        }
                    }
                }
            },
        );
        (best.1 != u32::MAX).then_some(best)
    }

    /// Up to `k` nearest points with squared distance strictly below `ub2`, appended to `out`
    /// sorted ascending by `(d2, id)`.
    pub fn knn<M: Metric>(&self, p: [f64; 3], k: usize, ub2: f64, out: &mut Vec<(f64, u32)>) {
        out.clear();
        if k == 0 {
            return;
        }
        let mut d2s = [0.0f64; LEAF_SIZE];
        self.walk::<M, _>(
            p,
            out,
            |b| if b.len() == k { b[k - 1].0 } else { ub2 },
            |b, xs, ys, zs, ids| {
                let len = leaf_d2s::<M>(p, xs, ys, zs, &mut d2s);
                let mut cur_lim = if b.len() == k { b[k - 1].0 } else { ub2 };
                let mut min_d2 = f64::INFINITY;
                for &d2 in &d2s[..len] {
                    min_d2 = min_d2.min(d2);
                }
                if min_d2 > cur_lim {
                    return;
                }
                for i in 0..len {
                    let d2 = d2s[i];
                    if d2 > cur_lim || !(d2 < ub2) {
                        continue;
                    }
                    let cand = (d2, ids[i]);
                    if b.len() == k {
                        if !better(cand, b[k - 1]) {
                            continue;
                        }
                        b.pop();
                    }
                    let mut pos = b.len();
                    while pos > 0 && better(cand, b[pos - 1]) {
                        pos -= 1;
                    }
                    b.insert(pos, cand);
                    if b.len() == k {
                        cur_lim = b[k - 1].0;
                    }
                }
            },
        );
    }

    /// Ids of every point with squared distance at most `r2` (cKDTree's `query_ball_point`
    /// test), appended to `out` in ascending order.
    pub fn ball<M: Metric>(&self, p: [f64; 3], r2: f64, out: &mut Vec<u32>) {
        let start = out.len();
        let mut d2s = [0.0f64; LEAF_SIZE];
        self.walk::<M, _>(
            p,
            out,
            |_| r2,
            |b, xs, ys, zs, ids| {
                let len = leaf_d2s::<M>(p, xs, ys, zs, &mut d2s);
                for i in 0..len {
                    if d2s[i] <= r2 {
                        b.push(ids[i]);
                    }
                }
            },
        );
        out[start..].sort_unstable();
    }

    /// How many points lie within squared distance `r2`.
    pub fn ball_count<M: Metric>(&self, p: [f64; 3], r2: f64) -> usize {
        let mut count = 0usize;
        let mut d2s = [0.0f64; LEAF_SIZE];
        self.walk::<M, _>(
            p,
            &mut count,
            |_| r2,
            |c, xs, ys, zs, _| {
                let len = leaf_d2s::<M>(p, xs, ys, zs, &mut d2s);
                let mut local = 0usize;
                for &d2 in &d2s[..len] {
                    local += usize::from(d2 <= r2);
                }
                *c += local;
            },
        );
        count
    }

    /// Every point position in original index order.
    pub fn points_by_id(&self) -> Vec<[f64; 3]> {
        let n = self.ids.len();
        let mut out = vec![[0.0; 3]; n];
        for i in 0..n {
            out[self.ids[i] as usize] = [self.px[i], self.py[i], self.pz[i]];
        }
        out
    }

    #[inline]
    pub fn query_nearest(&self, p: [f64; 3]) -> usize {
        self.nearest::<Plain>(p, f64::INFINITY).map_or(0, |(_, id)| id as usize)
    }

    /// Exact nearest neighbor, warm-started from a previously found `(point, id)`
    /// (for example, the adjacent pixel/cell in a scanline).
    #[inline]
    pub fn query_nearest_with_hint(&self, p: [f64; 3], hint_pt: [f64; 3], hint_id: usize) -> usize {
        let mut best = (Plain::d2(p, hint_pt), hint_id as u32);
        let mut d2s = [0.0f64; LEAF_SIZE];
        self.walk::<Plain, _>(
            p,
            &mut best,
            |b| b.0,
            |b, xs, ys, zs, ids| {
                let len = leaf_d2s::<Plain>(p, xs, ys, zs, &mut d2s);
                let mut min_d2 = f64::INFINITY;
                for &d2 in &d2s[..len] {
                    min_d2 = min_d2.min(d2);
                }
                if min_d2 <= b.0 {
                    for i in 0..len {
                        let d2 = d2s[i];
                        if d2 <= b.0 {
                            let cand = (d2, ids[i]);
                            if better(cand, *b) {
                                *b = cand;
                            }
                        }
                    }
                }
            },
        );
        if best.1 == u32::MAX { 0 } else { best.1 as usize }
    }

    /// Return up to `k` nearest neighbor indices sorted ascending by `(dist2, id)`.
    pub fn query_knn(&self, p: [f64; 3], k: usize) -> Vec<usize> {
        let mut best = Vec::with_capacity(k + 1);
        self.knn::<Plain>(p, k, f64::INFINITY, &mut best);
        best.into_iter().map(|(_, id)| id as usize).collect()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sort_by_distance_then_id(best: &mut [(f64, u32)]) {
        best.sort_by(|a, b| a.0.partial_cmp(&b.0).unwrap_or(Ordering::Equal).then_with(|| a.1.cmp(&b.1)));
    }

    fn cloud(n: usize) -> Vec<[f64; 3]> {
        (0..n)
            .map(|i| {
                let lat = -1.2 + 2.4 * ((i * 73 % n) as f64 / n as f64);
                let lon = -3.0 + 6.0 * ((i * 137 % n) as f64 / n as f64);
                [lat.cos() * lon.cos(), lat.cos() * lon.sin(), lat.sin()]
            })
            .collect()
    }

    fn brute<M: Metric>(pts: &[[f64; 3]], q: [f64; 3]) -> Vec<(f64, u32)> {
        let mut all: Vec<(f64, u32)> = pts.iter().enumerate().map(|(i, p)| (M::d2(q, *p), i as u32)).collect();
        sort_by_distance_then_id(&mut all);
        all
    }

    #[test]
    fn nearest_and_knn_match_bruteforce() {
        let pts = cloud(200);
        let tree = KdTree::build(&pts);
        for q_idx in [0usize, 17, 99, 199] {
            let q = [pts[q_idx][0] + 0.01, pts[q_idx][1] - 0.02, pts[q_idx][2] + 0.005];
            let all = brute::<Plain>(&pts, q);
            assert_eq!(tree.query_nearest(q), all[0].1 as usize);
            assert_eq!(tree.query_nearest_with_hint(q, pts[0], 0), all[0].1 as usize);
            assert_eq!(tree.query_nearest_with_hint(q, pts[q_idx], q_idx), all[0].1 as usize);
            let expected_knn: Vec<usize> = all.iter().take(9).map(|x| x.1 as usize).collect();
            assert_eq!(tree.query_knn(q, 9), expected_knn);
        }
    }

    #[test]
    fn bounded_ball_and_count_match_bruteforce() {
        let pts = cloud(500);
        let tree = KdTree::build(&pts);
        for q_idx in [3usize, 250, 499] {
            let q = [pts[q_idx][0] - 0.004, pts[q_idx][1] + 0.003, pts[q_idx][2]];
            let all = brute::<Fused>(&pts, q);
            let ub2 = all[4].0;
            let mut got = Vec::new();
            tree.knn::<Fused>(q, 8, ub2, &mut got);
            let expected: Vec<(f64, u32)> = all.iter().copied().filter(|x| x.0 < ub2).take(8).collect();
            assert_eq!(got, expected);
            assert_eq!(tree.nearest::<Fused>(q, all[0].0), None);

            let r2 = all[20].0;
            let mut ball = Vec::new();
            tree.ball::<Fused>(q, r2, &mut ball);
            let mut expected_ball: Vec<u32> = all.iter().filter(|x| x.0 <= r2).map(|x| x.1).collect();
            expected_ball.sort_unstable();
            assert_eq!(ball, expected_ball);
            assert_eq!(tree.ball_count::<Fused>(q, r2), expected_ball.len());
        }
    }

    #[test]
    fn clustered_cloud_far_queries_match_bruteforce() {
        // A tight cap queried from the far side of the sphere: box bounds must still admit the
        // true nearest points.
        let pts: Vec<[f64; 3]> = cloud(2000).into_iter().filter(|p| p[2] > 0.6).collect();
        let tree = KdTree::build(&pts);
        for q in [[0.0, 0.0, -1.0], [1.0, 0.0, 0.0], [0.0, -0.6, -0.8], [0.3, 0.3, 0.9055]] {
            let all = brute::<Fused>(&pts, q);
            assert_eq!(tree.nearest::<Fused>(q, f64::INFINITY), Some(all[0]));
            let mut got = Vec::new();
            tree.knn::<Fused>(q, 5, f64::INFINITY, &mut got);
            assert_eq!(got, all[..5].to_vec());
        }
    }

    #[test]
    fn parallel_build_and_hint_chain_match_bruteforce() {
        let pts = cloud(10_000);
        let tree = KdTree::build(&pts);
        let mut hint = None;
        for q_idx in [0usize, 1, 2, 1234, 5678, 9999] {
            let q = [pts[q_idx][0] + 0.001, pts[q_idx][1] - 0.002, pts[q_idx][2] + 0.0005];
            let all = brute::<Fused>(&pts, q);
            let res = tree.nearest_with_hint::<Fused>(q, f64::INFINITY, hint).unwrap();
            assert_eq!((res.0, res.1), all[0]);
            hint = Some((res.2, res.1));
        }
    }

    #[test]
    fn exact_ties_pick_the_lowest_index() {
        let base = cloud(64);
        let mut pts = base.clone();
        pts.extend(base.iter().rev().copied());
        let tree = KdTree::build(&pts);
        for (i, q) in base.iter().enumerate() {
            let twin = (2 * base.len() - 1 - i) as u32;
            assert_eq!(tree.nearest::<Plain>(*q, f64::INFINITY), Some((0.0, i as u32)));
            assert_eq!(
                tree.nearest_with_hint::<Plain>(*q, f64::INFINITY, Some((*q, twin)))
                    .map(|(d, id, _)| (d, id)),
                Some((0.0, i as u32))
            );
            let mut two = Vec::new();
            tree.knn::<Plain>(*q, 2, f64::INFINITY, &mut two);
            assert_eq!(two, vec![(0.0, i as u32), (0.0, twin)]);
        }
    }

    #[test]
    fn single_leaf_and_empty_tree_work() {
        let empty = KdTree::build(&[]);
        let mut out = Vec::new();
        assert_eq!(empty.nearest::<Plain>([1.0, 0.0, 0.0], f64::INFINITY), None);
        empty.knn::<Plain>([1.0, 0.0, 0.0], 3, f64::INFINITY, &mut out);
        assert!(out.is_empty());
        assert_eq!(empty.ball_count::<Plain>([1.0, 0.0, 0.0], 4.0), 0);

        let small = cloud(7);
        let stree = KdTree::build(&small);
        for (i, &p) in small.iter().enumerate() {
            assert_eq!(stree.nearest::<Fused>(p, f64::INFINITY), Some((0.0, i as u32)));
        }
    }
}
