//! Plate-boundary refinement for cratons-first layouts (#1043).
//!
//! Replaces the Numba `plate_partition._refine` with the same arithmetic in the same order,
//! so labels and the J history are bit-identical to it.
use numpy::{PyReadonlyArray1, PyReadwriteArray1};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

fn check_csr(offsets: &[i64], neighbours: &[i64], n: usize, what: &str) -> PyResult<()> {
    if offsets.len() != n + 1
        || offsets[0] != 0
        || offsets.windows(2).any(|w| w[1] < w[0])
        || offsets[n] as usize != neighbours.len()
    {
        return Err(PyValueError::new_err(format!(
            "{what} offsets is not a valid CSR pointer array"
        )));
    }
    if neighbours.iter().any(|&j| j < 0 || j as usize >= n) {
        return Err(PyValueError::new_err(format!(
            "{what} neighbour index out of range"
        )));
    }
    Ok(())
}

struct Lattice<'a> {
    adj_offsets: &'a [i64],
    adj: &'a [i64],
    ring_offsets: &'a [i64],
    ring: &'a [i64],
}

impl Lattice<'_> {
    fn edges(&self, p: usize) -> std::ops::Range<usize> {
        self.adj_offsets[p] as usize..self.adj_offsets[p + 1] as usize
    }
}

/// Scratch buffers reused across `is_simple` calls.
#[derive(Default)]
struct Scratch {
    members: Vec<usize>,
    seen: Vec<bool>,
    stack: Vec<usize>,
}

/// Whether `p`'s `label` edge neighbours stay connected through its 1-ring once `p` leaves,
/// moving only along edge links between same-label ring points (`plate_partition._is_simple`).
fn is_simple(p: usize, label: i64, labels: &[i64], lat: &Lattice, s: &mut Scratch) -> bool {
    s.members.clear();
    for &q in &lat.ring[lat.ring_offsets[p] as usize..lat.ring_offsets[p + 1] as usize] {
        if labels[q as usize] == label {
            s.members.push(q as usize);
        }
    }
    let m = s.members.len();
    if m == 0 {
        return true;
    }
    // Start the search from an edge neighbour of p with the label.
    let start = s
        .members
        .iter()
        .position(|&q| lat.edges(p).any(|e| lat.adj[e] as usize == q));
    let Some(start) = start else {
        return true;
    };
    s.seen.clear();
    s.seen.resize(m, false);
    s.stack.clear();
    s.seen[start] = true;
    s.stack.push(start);
    while let Some(idx) = s.stack.pop() {
        let q = s.members[idx];
        for e in lat.edges(q) {
            let r = lat.adj[e] as usize;
            for k in 0..m {
                if !s.seen[k] && s.members[k] == r {
                    s.seen[k] = true;
                    s.stack.push(k);
                }
            }
        }
    }
    for e in lat.edges(p) {
        let q = lat.adj[e] as usize;
        if labels[q] != label {
            continue;
        }
        if (0..m).any(|k| s.members[k] == q && !s.seen[k]) {
            return false;
        }
    }
    true
}

struct RefineInput<'a> {
    frozen: &'a [bool],
    link_cost: &'a [f64],
    area: &'a [f64],
    area_lo: &'a [f64],
    area_hi: &'a [f64],
    node_floor: i64,
    max_sweeps: usize,
    j_start: f64,
}

/// Greedy boundary sweeps lowering J (`plate_partition._refine`); updates `labels` in place
/// and returns J before the first sweep and after each one.
fn refine(labels: &mut [i64], lat: &Lattice, inp: &RefineInput) -> Vec<f64> {
    let n_plates = inp.area_lo.len();
    let mut plate_area = vec![0.0_f64; n_plates];
    let mut plate_nodes = vec![0_i64; n_plates];
    for (p, &l) in labels.iter().enumerate() {
        plate_area[l as usize] += inp.area[p];
        plate_nodes[l as usize] += 1;
    }
    let mut history = vec![inp.j_start];
    let mut j = inp.j_start;
    let mut candidates: Vec<i64> = Vec::with_capacity(8);
    let mut released: Vec<f64> = Vec::with_capacity(8);
    let mut scratch = Scratch::default();
    for _ in 0..inp.max_sweeps {
        let mut moved = false;
        for p in 0..labels.len() {
            if inp.frozen[p] {
                continue;
            }
            let a = labels[p];
            let edges = lat.edges(p);
            let nbrs = &lat.adj[edges.clone()];
            // An interior point has no neighbouring plate to move to; skipping it before
            // summing its link costs leaves every sum below in `_refine`'s order.
            if nbrs.iter().all(|&q| labels[q as usize] == a) {
                continue;
            }
            // Moving p from `a` to a neighbouring plate `b` makes p's links to `a` start
            // crossing (`exposed`) and its links to `b` stop crossing (`released[b]`).
            candidates.clear();
            released.clear();
            let mut exposed = 0.0_f64;
            for (&q, &c) in nbrs.iter().zip(&inp.link_cost[edges]) {
                let lq = labels[q as usize];
                if lq == a {
                    exposed += c;
                    continue;
                }
                match candidates.iter().position(|&b| b == lq) {
                    Some(k) => released[k] += c,
                    None => {
                        candidates.push(lq);
                        released.push(0.0 + c);
                    }
                }
            }
            let au = a as usize;
            if plate_area[au] - inp.area[p] < inp.area_lo[au]
                || plate_nodes[au] - 1 < inp.node_floor
            {
                continue;
            }
            // The move that lowers J most (negative change), lowest plate id on a tie.
            let mut best: Option<usize> = None;
            let mut best_cost_change = -1e-9_f64;
            for (k, &b) in candidates.iter().enumerate() {
                let cost_change = exposed - released[k];
                if plate_area[b as usize] + inp.area[p] > inp.area_hi[b as usize] {
                    continue;
                }
                let tie_win = matches!(best, Some(bk) if cost_change == best_cost_change && b < candidates[bk]);
                if cost_change < best_cost_change || tie_win {
                    best = Some(k);
                    best_cost_change = cost_change;
                }
            }
            let Some(best) = best else {
                continue;
            };
            if !is_simple(p, a, labels, lat, &mut scratch) {
                continue;
            }
            let b = candidates[best];
            let bu = b as usize;
            labels[p] = b;
            plate_area[au] -= inp.area[p];
            plate_area[bu] += inp.area[p];
            plate_nodes[au] -= 1;
            plate_nodes[bu] += 1;
            j += best_cost_change;
            moved = true;
        }
        history.push(j);
        if !moved {
            break;
        }
    }
    history
}

#[pyfunction]
#[pyo3(signature = (labels, frozen, link_cost, area, adj_offsets, adj_neighbours, ring_offsets, ring_neighbours, area_lo, area_hi, node_floor, max_sweeps, j_start))]
#[allow(clippy::too_many_arguments)]
pub fn refine_boundaries_rs(
    py: Python<'_>,
    mut labels: PyReadwriteArray1<'_, i64>,
    frozen: PyReadonlyArray1<'_, bool>,
    link_cost: PyReadonlyArray1<'_, f64>,
    area: PyReadonlyArray1<'_, f64>,
    adj_offsets: PyReadonlyArray1<'_, i64>,
    adj_neighbours: PyReadonlyArray1<'_, i64>,
    ring_offsets: PyReadonlyArray1<'_, i64>,
    ring_neighbours: PyReadonlyArray1<'_, i64>,
    area_lo: PyReadonlyArray1<'_, f64>,
    area_hi: PyReadonlyArray1<'_, f64>,
    node_floor: i64,
    max_sweeps: usize,
    j_start: f64,
) -> PyResult<Vec<f64>> {
    let labels = labels.as_slice_mut()?;
    let n = labels.len();
    let lat = Lattice {
        adj_offsets: adj_offsets.as_slice()?,
        adj: adj_neighbours.as_slice()?,
        ring_offsets: ring_offsets.as_slice()?,
        ring: ring_neighbours.as_slice()?,
    };
    check_csr(lat.adj_offsets, lat.adj, n, "adjacency")?;
    check_csr(lat.ring_offsets, lat.ring, n, "ring")?;
    let inp = RefineInput {
        frozen: frozen.as_slice()?,
        link_cost: link_cost.as_slice()?,
        area: area.as_slice()?,
        area_lo: area_lo.as_slice()?,
        area_hi: area_hi.as_slice()?,
        node_floor,
        max_sweeps,
        j_start,
    };
    if inp.frozen.len() != n || inp.area.len() != n || inp.link_cost.len() != lat.adj.len() {
        return Err(PyValueError::new_err("incompatible refinement shapes"));
    }
    let n_plates = inp.area_lo.len();
    if inp.area_hi.len() != n_plates || labels.iter().any(|&l| l < 0 || l as usize >= n_plates) {
        return Err(PyValueError::new_err(
            "plate label out of range of the area bands",
        ));
    }
    Ok(py.detach(|| refine(labels, &lat, &inp)))
}

#[test]
fn simple_point_requires_an_alternate_path_around_the_ring() {
    // Row-major 3x3 patch. Only the centre's ring is queried.
    let lat = Lattice {
        adj_offsets: &[0, 2, 5, 7, 10, 14, 17, 19, 22, 24],
        adj: &[
            1, 3, 0, 2, 4, 1, 5, 0, 4, 6, 1, 3, 5, 7, 2, 4, 8, 3, 7, 4, 6, 8, 5, 7,
        ],
        ring_offsets: &[0, 0, 0, 0, 0, 8, 8, 8, 8, 8],
        ring: &[0, 1, 2, 3, 5, 6, 7, 8],
    };
    let mut scratch = Scratch::default();
    let mut labels = [1, 1, 1, 0, 0, 0, 1, 1, 1];
    assert!(!is_simple(4, 0, &labels, &lat, &mut scratch));
    labels[..3].fill(0);
    assert!(is_simple(4, 0, &labels, &lat, &mut scratch));
}
