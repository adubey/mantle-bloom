//! One indexed lake forest per temperature solve (#1474). Indices are local
//! to this forest, independent of Python object addresses and public lake IDs.
mod balance;
mod routing;
use balance::Water;
use numpy::{PyArray1, PyReadonlyArray1, PyReadwriteArray1};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::PyDict;
use routing::Flow;
use std::cmp::Ordering;
use std::collections::BinaryHeap;

type BodySpec<'py> = (
    i64,
    f64,
    f64,
    Option<f64>,
    bool,
    i64,
    i64,
    i64,
    Vec<usize>,
    PyReadonlyArray1<'py, i64>,
);

struct Body {
    id: i64,
    floor: f64,
    saddle: f64,
    floor_cell: Option<usize>,
    can_merge: bool,
    children: Vec<usize>,
    members: Vec<i64>,
    leaves: Vec<usize>,
    outlet: i64,
    sink: i64,
    trace_node: i64,
    artificial: bool,
    exposed: Vec<i64>,
    covered: Vec<bool>,
    cap: f64,
    dry: f64,
    is_sea: bool,
    limited: bool,
}

#[derive(PartialEq)]
struct Ready(f64, i64, usize, usize);

impl Eq for Ready {}
impl PartialOrd for Ready {
    fn partial_cmp(&self, other: &Self) -> Option<Ordering> {
        Some(self.cmp(other))
    }
}
impl Ord for Ready {
    fn cmp(&self, other: &Self) -> Ordering {
        // Higher floor first, then lower lake ID and earlier arrival (#147).
        self.0
            .partial_cmp(&other.0)
            .unwrap()
            .then_with(|| (other.1, other.2, other.3).cmp(&(self.1, self.2, self.3)))
    }
}

#[pyclass]
pub struct LakeSettler {
    water: Option<Water>,
    flow: Option<Flow>,
    bodies: Vec<Body>,
    roots: Vec<usize>,
    elevation: Vec<f64>,
    relief: Vec<f64>,
    leaf_of: Vec<i64>,
    last_active: Vec<usize>,
    order: Vec<usize>,
    owners: Vec<Option<usize>>,
}

fn invalid(msg: &str) -> PyErr {
    PyValueError::new_err(msg.to_owned())
}

fn lowest(members: &[i64], z: &[f64], ice: Option<&[bool]>) -> Option<usize> {
    members
        .iter()
        .map(|&i| i as usize)
        .filter(|&i| !ice.is_some_and(|a| a[i]))
        .min_by(|&a, &b| z[a].partial_cmp(&z[b]).unwrap_or(Ordering::Equal))
}

#[pymethods]
impl LakeSettler {
    #[new]
    #[allow(clippy::too_many_arguments)]
    fn new(
        specs: Vec<BodySpec<'_>>,
        roots: Vec<usize>,
        elevation: PyReadonlyArray1<'_, f64>,
        relief: PyReadonlyArray1<'_, f64>,
        opening: PyReadonlyArray1<'_, f64>,
        leaf_of: PyReadonlyArray1<'_, i64>,
        tiers: (f64, f64, f64, f64),
        glacier: Option<PyReadonlyArray1<'_, bool>>,
    ) -> PyResult<Self> {
        let z = elevation.as_slice()?;
        let relief = relief.as_slice()?;
        let opening = opening.as_slice()?;
        let leaf_of = leaf_of.as_slice()?;
        let ice = glacier.as_ref().map(|a| a.as_slice()).transpose()?;
        let n = z.len();
        let count = specs.len();
        if [relief.len(), opening.len(), leaf_of.len()]
            .iter()
            .any(|&len| len != n)
            || ice.is_some_and(|a| a.len() != n)
            || roots.iter().any(|&i| i >= count)
            || leaf_of.iter().any(|&i| i >= count as i64)
        {
            return Err(invalid("invalid lake forest dimensions or indices"));
        }
        let (node_area, sea_threshold, lake_cap, sea_cap) = tiers;
        let mut bodies = Vec::with_capacity(count);
        for (id, floor, saddle, rim, drains, sink, outlet, trace_node, children, members) in specs {
            let members = members.as_slice()?;
            // A parent precedes all descendants in iter_all_lakes. Enforce that
            // invariant at the boundary so malformed input cannot loop forever.
            if !floor.is_finite()
                || members.is_empty()
                || members.iter().any(|&i| i < 0 || i as usize >= n)
                || sink >= n as i64
                || children.iter().any(|&i| i <= bodies.len() || i >= count)
            {
                return Err(invalid("invalid lake body or member"));
            }
            let mut floor_cell = if sink >= 0 {
                Some(sink as usize)
            } else {
                lowest(members, z, None)
            };
            if floor_cell.is_some_and(|i| ice.is_some_and(|a| a[i])) {
                floor_cell = lowest(members, z, ice);
            }
            let mut leaves = Vec::new();
            let mut wet = 0;
            for &member in members {
                let i = member as usize;
                wet += usize::from(opening[i] > 0.);
                if leaf_of[i] >= 0 {
                    leaves.push(leaf_of[i] as usize);
                }
            }
            leaves.sort_unstable();
            leaves.dedup();
            let is_sea = wet as f64 * node_area >= sea_threshold;
            let cap = if is_sea { sea_cap } else { lake_cap };
            let covered: Vec<_> = members
                .iter()
                .map(|&m| ice.is_some_and(|a| a[m as usize]))
                .collect();
            let exposed: Vec<_> = members
                .iter()
                .zip(&covered)
                .filter_map(|(&m, &masked)| (!masked).then_some(m))
                .collect();
            let dry = if exposed.is_empty() {
                members
            } else {
                &exposed
            }
            .iter()
            .map(|&m| z[m as usize] - relief[m as usize])
            .fold(f64::INFINITY, f64::min);
            let closed = rim.is_none();
            let rim = rim.unwrap_or(f64::INFINITY);
            bodies.push(Body {
                sink,
                trace_node,
                artificial: exposed.is_empty() || drains || closed || floor + cap < rim - 1e-6,
                exposed,
                covered,
                dry,
                is_sea,
                cap: if drains { dry } else { rim.min(floor + cap) },
                limited: !drains && floor + cap < rim - 1e-6,
                id,
                floor,
                saddle,
                floor_cell,
                children,
                members: members.to_vec(),
                can_merge: drains || floor + cap >= saddle - 1e-6,
                leaves,
                outlet,
            });
        }
        Ok(Self {
            water: None,
            flow: None,
            bodies,
            roots,
            elevation: z.to_vec(),
            relief: relief.to_vec(),
            leaf_of: leaf_of.to_vec(),
            last_active: Vec::new(),
            order: Vec::new(),
            owners: vec![None; count],
        })
    }

    fn configure(
        &mut self,
        arrays: Vec<PyReadonlyArray1<'_, f64>>,
        leaf_rates: Vec<f64>,
        params: (f64, usize, usize, f64),
        trace: bool,
    ) -> PyResult<()> {
        self.water = Some(Water::new(
            &self.bodies,
            self.elevation.len(),
            arrays,
            leaf_rates,
            params,
            trace,
        )?);
        Ok(())
    }

    fn start_routing(
        &mut self,
        ocean: PyReadonlyArray1<'_, bool>,
        overflow: PyReadonlyArray1<'_, f64>,
        totals: (f64, f64),
        spill_floor: f64,
        trace: bool,
    ) -> PyResult<()> {
        self.flow = Some(Flow::new(
            self,
            ocean,
            overflow,
            totals,
            spill_floor,
            trace,
        )?);
        Ok(())
    }

    fn settle(
        &mut self,
        mut depth: PyReadwriteArray1<'_, f64>,
        years: f64,
        supported: &Bound<'_, PyAny>,
        cancel: &Bound<'_, PyAny>,
        digest: &Bound<'_, PyAny>,
    ) -> PyResult<(Vec<usize>, bool, [usize; 3])> {
        // The NumPy write guard stays live across Python calls. Callbacks
        // receive copies. Publish depth only after the whole slice succeeds.
        let mut d = depth.as_slice_mut()?.to_vec();
        if d.len() != self.elevation.len() {
            return Err(invalid("invalid lake depth length"));
        }
        let mut flow = self
            .flow
            .take()
            .ok_or_else(|| invalid("missing lake routing"))?;
        let result = self.settle_slice(&mut flow, &mut d, years, supported, cancel, digest)?;
        self.flow = Some(flow);
        depth.as_slice_mut()?.copy_from_slice(&d);
        Ok(result)
    }

    fn routing<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
        self.flow
            .as_ref()
            .ok_or_else(|| invalid("missing lake routing"))?
            .report(py)
    }

    fn balance<'py>(
        &self,
        py: Python<'py>,
    ) -> PyResult<(
        Vec<f64>,
        Bound<'py, PyArray1<f64>>,
        Vec<Bound<'py, PyArray1<f64>>>,
    )> {
        let w = self
            .water
            .as_ref()
            .ok_or_else(|| invalid("missing lake forcing"))?;
        Ok((
            w.totals.to_vec(),
            PyArray1::from_slice(py, &w.supply),
            w.trace
                .iter()
                .map(|a| PyArray1::from_slice(py, a))
                .collect(),
        ))
    }

    fn active(
        &self,
        depth: PyReadonlyArray1<'_, f64>,
        supported: &Bound<'_, PyAny>,
    ) -> PyResult<Vec<usize>> {
        let depth = depth.as_slice()?;
        if depth.len() != self.elevation.len() {
            return Err(invalid("invalid lake depth length"));
        }
        self.detect(depth, supported)
    }

    fn ordered(&mut self, active: Vec<usize>) -> PyResult<Vec<usize>> {
        if active.iter().any(|&i| i >= self.bodies.len()) {
            return Err(invalid("invalid active lake index"));
        }
        self.prepare_order(&active);
        Ok(self.order.clone())
    }
}

impl LakeSettler {
    fn reaches(&self, child: usize, depth: &[f64], saddle: f64) -> bool {
        // An ice-only branch never has to store water up to the pass (#990).
        let Some(i) = self.bodies[child].floor_cell else {
            return true;
        };
        let (z, r, d) = (self.elevation[i], self.relief[i], depth[i]);
        let level = if d <= 0. {
            z - r
        } else if d >= r {
            z + d
        } else {
            z - r + (4. * r * d).sqrt()
        };
        level >= saddle - 1e-6
    }

    fn detect(&self, depth: &[f64], supported: &Bound<'_, PyAny>) -> PyResult<Vec<usize>> {
        let mut result = Vec::new();
        // The two Python LIFO traversals cancel. Visit roots and siblings in
        // input order, expanding a parent in place when it cannot hold a lake.
        let mut stack: Vec<_> = self.roots.iter().rev().copied().collect();
        while let Some(i) = stack.pop() {
            let b = &self.bodies[i];
            if !b.children.is_empty() {
                let connected =
                    b.can_merge && b.children.iter().all(|&c| self.reaches(c, depth, b.saddle));
                // Keep NumPy's dot rounding at the saddle test (#768).
                if !connected
                    || !supported
                        .call1((
                            i,
                            PyArray1::from_vec(
                                supported.py(),
                                b.members.iter().map(|&m| depth[m as usize]).collect(),
                            ),
                        ))?
                        .is_truthy()?
                {
                    stack.extend(b.children.iter().rev().copied());
                    continue;
                }
            }
            result.push(i);
        }
        Ok(result)
    }

    fn leaf(&self, target: i64) -> Option<usize> {
        usize::try_from(*self.leaf_of.get(target as usize)?).ok()
    }

    fn prepare_order(&mut self, active: &[usize]) {
        if self.last_active == active {
            return;
        }
        self.last_active.clear();
        self.last_active.extend_from_slice(active);
        self.owners.fill(None);
        for &i in active {
            for &leaf in &self.bodies[i].leaves {
                self.owners[leaf] = Some(i);
            }
        }
        let mut indegree = vec![0; self.bodies.len()];
        let mut outgoing = vec![None; self.bodies.len()];
        for &i in active {
            let target = self.bodies[i].outlet;
            if let Some(j) = self
                .leaf(target)
                .and_then(|l| self.owners[l])
                .filter(|&j| j != i)
            {
                outgoing[i] = Some(j);
                indegree[j] += 1;
            }
        }
        let mut ready = BinaryHeap::new();
        let mut arrival = 0;
        let mut enqueue = |queue: &mut BinaryHeap<Ready>, i: usize| {
            let b = &self.bodies[i];
            queue.push(Ready(b.floor, b.id, arrival, i));
            arrival += 1;
        };
        for &i in active {
            if indegree[i] == 0 {
                enqueue(&mut ready, i);
            }
        }
        self.order.clear();
        while let Some(Ready(_, _, _, i)) = ready.pop() {
            self.order.push(i);
            if let Some(j) = outgoing[i] {
                indegree[j] -= 1;
                if indegree[j] == 0 {
                    enqueue(&mut ready, j);
                }
            }
        }
        // Cyclic receivers follow the acyclic prefix, with stable floor/ID ties.
        let start = self.order.len();
        self.order
            .extend(active.iter().copied().filter(|&i| indegree[i] > 0));
        self.order[start..].sort_by(|&i, &j| {
            let (a, b) = (&self.bodies[i], &self.bodies[j]);
            b.floor
                .partial_cmp(&a.floor)
                .unwrap()
                .then_with(|| a.id.cmp(&b.id))
        });
    }
}
