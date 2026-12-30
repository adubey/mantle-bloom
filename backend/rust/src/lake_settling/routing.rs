//! Ordered spill transfers for a solve. Use dense indices internally, reserving
//! public lake IDs for diagnostics. Never iterate a hash map to route water.
use super::{invalid, Body, LakeSettler};
use numpy::{PyArray1, PyReadonlyArray1};
use pyo3::exceptions::PyRuntimeError;
use pyo3::prelude::*;
use pyo3::types::PyDict;
use std::collections::{BTreeSet, HashMap, HashSet};

type Transfer = (i64, i64, f64, bool, i64, Option<i64>);

pub(super) struct Flow {
    leaves: Vec<usize>,
    parent: Vec<Option<usize>>,
    ocean: Vec<bool>,
    spill_floor: f64,
    levels: Vec<Option<f64>>,
    spilling: Vec<bool>,
    cap_bodies: [BTreeSet<usize>; 2],
    cap_volume: [f64; 2],
    overflow: Vec<f64>,
    out: f64,
    ocean_out: f64,
    internal: f64,
    trace: Option<Vec<Transfer>>,
    // Preserve first-seen edge order for the final silt reductions (#693).
    edge_index: HashMap<(usize, usize), usize>,
    silt: Vec<(usize, usize, f64)>,
    seen_events: HashSet<(usize, bool)>,
    events: Vec<(usize, bool)>,
}

impl Flow {
    pub(super) fn new(
        graph: &LakeSettler,
        ocean: PyReadonlyArray1<'_, bool>,
        overflow: PyReadonlyArray1<'_, f64>,
        totals: (f64, f64),
        spill_floor: f64,
        trace: bool,
    ) -> PyResult<Self> {
        let n = graph.bodies.len();
        let mut parent = vec![None; n];
        let mut leaves = Vec::new();
        for (i, b) in graph.bodies.iter().enumerate() {
            if b.children.is_empty() {
                leaves.push(i);
            }
            for &c in &b.children {
                parent[c] = Some(i);
            }
        }
        let ocean = ocean.as_slice()?;
        let overflow = overflow.as_slice()?;
        if ocean.len() != graph.elevation.len()
            || overflow.len() != ocean.len()
            || graph.leaf_of.iter().any(|&l| l >= leaves.len() as i64)
            || graph.bodies.iter().any(|b| b.leaves.is_empty())
        {
            return Err(invalid("inconsistent lake routing fields"));
        }
        Ok(Self {
            leaves,
            parent,
            ocean: ocean.to_vec(),
            spill_floor,
            levels: vec![None; n],
            spilling: vec![false; n],
            cap_bodies: Default::default(),
            cap_volume: [0.; 2],
            overflow: overflow.to_vec(),
            out: totals.0,
            ocean_out: totals.1,
            internal: 0.,
            trace: trace.then(Vec::new),
            edge_index: HashMap::new(),
            silt: Vec::new(),
            seen_events: HashSet::new(),
            events: Vec::new(),
        })
    }

    pub(super) fn report<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
        let d = PyDict::new(py);
        d.set_item("levels", &self.levels)?;
        d.set_item("spilling", &self.spilling)?;
        d.set_item("cap_bodies", (&self.cap_bodies[0], &self.cap_bodies[1]))?;
        d.set_item("cap_volume", self.cap_volume)?;
        d.set_item("overflow", PyArray1::from_slice(py, &self.overflow))?;
        d.set_item("totals", (self.out, self.ocean_out, self.internal))?;
        d.set_item("transfers", &self.trace)?;
        d.set_item("events", &self.events)?;
        d.set_item("silt", &self.silt)?;
        Ok(d)
    }

    fn transfer(
        &mut self,
        src: &Body,
        receiver: &Body,
        target: i64,
        from: usize,
        to: usize,
        volume: f64,
    ) {
        self.internal += volume;
        let edge = self.edge_index.entry((from, to)).or_insert_with(|| {
            self.silt.push((from, to, 0.));
            self.silt.len() - 1
        });
        self.silt[*edge].2 += volume;
        if let Some(t) = &mut self.trace {
            t.push((
                src.trace_node,
                target,
                volume,
                true,
                src.id,
                Some(receiver.id),
            ));
        }
    }

    fn export(&mut self, src: &Body, target: i64, volume: f64, deferred: bool) {
        self.out += volume;
        let valid = (target as usize) < self.overflow.len();
        if valid {
            self.overflow[target as usize] += volume;
            if self.ocean[target as usize] {
                self.ocean_out += volume;
            }
        }
        if let Some(t) = &mut self.trace {
            if valid || !deferred {
                t.push((
                    src.trace_node,
                    if valid { target } else { -1 },
                    volume,
                    false,
                    src.id,
                    None,
                ));
            }
        }
    }

    fn ancestor(&self, left: usize, right: usize) -> usize {
        let mut ancestors = BTreeSet::new();
        let mut node = Some(left);
        while let Some(i) = node {
            ancestors.insert(i);
            node = self.parent[i];
        }
        node = Some(right);
        while let Some(i) = node {
            if ancestors.contains(&i) {
                return i;
            }
            node = self.parent[i];
        }
        left
    }

    fn outlet(&self, bodies: &[Body], source: usize) -> i64 {
        let mut node = Some(source);
        while let Some(i) = node {
            if bodies[i].outlet >= 0 {
                return bodies[i].outlet;
            }
            node = self.parent[i];
        }
        -1
    }
}

struct Held {
    leaf: usize,
    sender: usize,
    receiver: usize,
    volume: f64,
}

#[derive(Hash, PartialEq, Eq)]
struct State {
    next: Vec<usize>,
    refreshed: Vec<bool>,
    columns: Vec<u8>,
    held: Vec<(usize, u64)>,
    spilling: Vec<bool>,
    pending: BTreeSet<(usize, usize)>,
    completed: BTreeSet<(usize, usize)>,
    routed: BTreeSet<usize>,
}

struct Slice {
    refreshed: Vec<bool>,
    processed: Vec<bool>,
    spilling: Vec<bool>,
    incoming: Vec<f64>,
    // Insertion order determines the sum when several leaves merge (#1474).
    deferred: Vec<(usize, f64)>,
    held: Vec<Held>,
    pending: BTreeSet<(usize, usize)>,
    completed: BTreeSet<(usize, usize)>,
    routed: BTreeSet<usize>,
    seen: HashSet<State>,
}

impl Slice {
    fn new(n: usize) -> Self {
        Self {
            refreshed: vec![false; n],
            processed: vec![false; n],
            spilling: vec![false; n],
            incoming: vec![0.; n],
            deferred: Vec::new(),
            held: Vec::new(),
            pending: BTreeSet::new(),
            completed: BTreeSet::new(),
            routed: BTreeSet::new(),
            seen: HashSet::new(),
        }
    }

    fn defer(&mut self, leaf: usize, volume: f64) {
        if let Some((_, v)) = self.deferred.iter_mut().find(|(l, _)| *l == leaf) {
            *v += volume;
        } else {
            self.deferred.push((leaf, volume));
        }
    }

    fn hold(&mut self, leaf: usize, sender: usize, receiver: usize, volume: f64) {
        if let Some(h) = self.held.iter_mut().find(|h| h.leaf == leaf) {
            h.volume += volume;
        } else {
            self.held.push(Held {
                leaf,
                sender,
                receiver,
                volume,
            });
        }
    }

    fn complete(&mut self, b: &Body) {
        self.pending.retain(|&(source, leaf)| {
            if b.leaves.binary_search(&leaf).is_ok() {
                self.completed.insert((source, leaf));
                false
            } else {
                true
            }
        });
    }

    fn transition(
        &mut self,
        flow: &mut Flow,
        bodies: &[Body],
        before: &[usize],
        after: &[usize],
    ) -> bool {
        if before == after {
            return false;
        }
        let mut was = vec![false; bodies.len()];
        let mut now = vec![false; bodies.len()];
        for &i in before {
            was[i] = true;
        }
        for &i in after {
            now[i] = true;
        }
        for (ids, other, merge) in [(after, &was, true), (before, &now, false)] {
            for &i in ids {
                if !other[i]
                    && !bodies[i].children.is_empty()
                    && flow.seen_events.insert((i, merge))
                {
                    flow.events.push((i, merge));
                }
            }
        }
        // Only release a held cycle whose own sender or receiver vanished (#696).
        for h in std::mem::take(&mut self.held) {
            if now[h.sender] && now[h.receiver] {
                self.held.push(h);
            } else {
                self.defer(h.leaf, h.volume);
            }
        }
        was != now
    }

    // A previously routed source can export only after this exact handoff
    // completed and the current owner still spills (#731, #794).
    fn check_handoff(
        &self,
        source: usize,
        leaf: usize,
        owner: Option<usize>,
        target: i64,
    ) -> Result<(), String> {
        if self.completed.contains(&(source, leaf)) && owner.is_some_and(|i| self.spilling[i]) {
            Ok(())
        } else {
            Err(format!(
                "Lake flush left an unconsumed cycle owner at node {target}"
            ))
        }
    }

    fn seen_before(&mut self, next: &[usize], columns: Vec<u8>) -> bool {
        let mut held: Vec<_> = self
            .held
            .iter()
            .map(|h| (h.leaf, h.volume.to_bits()))
            .collect();
        held.sort_unstable();
        !self.seen.insert(State {
            next: next.to_vec(),
            refreshed: self.refreshed.clone(),
            columns,
            held,
            spilling: self.spilling.clone(),
            pending: self.pending.clone(),
            completed: self.completed.clone(),
            routed: self.routed.clone(),
        })
    }
}

// Only a topology change without water in flight needs the repeat guard.
// Use the same compact column digest as the reference (#905).
fn column_digest(
    depth: &[f64],
    losses: &[Vec<f64>; 2],
    digest: &Bound<'_, PyAny>,
) -> PyResult<Vec<u8>> {
    let array = |a: &[f64]| PyArray1::from_slice(digest.py(), a);
    digest
        .call1((array(depth), array(&losses[0]), array(&losses[1])))?
        .extract()
}

impl LakeSettler {
    fn receiver(&self, target: i64) -> Option<(usize, usize)> {
        let leaf = self.leaf(target)?;
        Some((leaf, self.owners[leaf]?))
    }

    fn route(&self, flow: &mut Flow, s: &mut Slice, start: usize, volume: f64) {
        let mut source = start;
        let mut target = self.bodies[source].outlet;
        let mut traversed = vec![start];
        // Tiny remainders exit at the outlet even when another body owns it (#959).
        while s.spilling[start] {
            let Some((leaf, receiver)) = self.receiver(target) else {
                break;
            };
            if receiver == start && source == start {
                break;
            }
            let (a, b) = (&self.bodies[source], &self.bodies[receiver]);
            if traversed.contains(&receiver) {
                if a.exposed.is_empty() || b.exposed.is_empty() {
                    s.hold(leaf, source, receiver, volume);
                    return;
                }
                break;
            }
            if !s.processed[receiver] || !s.spilling[receiver] || !b.artificial {
                if s.processed[receiver] {
                    if s.spilling[receiver]
                        && a.artificial
                        && self.receiver(b.outlet).is_some_and(|(_, i)| i == source)
                    {
                        s.hold(leaf, source, receiver, volume);
                        return;
                    }
                    s.defer(leaf, volume);
                } else {
                    s.incoming[receiver] += volume;
                }
                flow.transfer(a, b, target, a.leaves[0], leaf, volume);
                return;
            }
            traversed.push(receiver);
            flow.transfer(a, b, target, a.leaves[0], leaf, volume);
            source = receiver;
            target = b.outlet;
        }
        let b = &self.bodies[source];
        if target as usize >= self.elevation.len() {
            target = b.sink;
            if target as usize >= self.elevation.len() {
                for &l in &b.leaves {
                    let sink = self.bodies[flow.leaves[l]].sink;
                    if (sink as usize) < self.elevation.len() {
                        target = sink;
                        break;
                    }
                }
            }
        }
        flow.export(b, target, volume, false);
    }

    fn source_leaves(&self, held: &Held) -> Vec<usize> {
        let mut leaves = Vec::new();
        let mut stack = vec![held.sender];
        while let Some(i) = stack.pop() {
            let body = &self.bodies[i];
            if body.children.is_empty() {
                if let Some(l) = self.leaf(body.sink) {
                    leaves.push(l);
                }
            } else {
                stack.extend(&body.children);
            }
        }
        if leaves.is_empty() {
            leaves.push(held.leaf);
        }
        leaves.sort_unstable();
        leaves
    }

    fn reroute(&self, flow: &mut Flow, s: &mut Slice) {
        let previous = s.routed.clone();
        for held in std::mem::take(&mut s.held) {
            let mut source = flow.ancestor(held.sender, held.receiver);
            // A past handoff only excludes an owner that is still full (#794).
            let tried = |i: usize| {
                previous.contains(&i)
                    && self
                        .receiver(flow.outlet(&self.bodies, i))
                        .is_none_or(|(_, owner)| s.spilling[owner])
            };
            while tried(source) {
                let Some(parent) = flow.parent[source] else {
                    break;
                };
                source = parent;
            }
            if tried(source) {
                s.held.push(held);
                continue;
            }
            s.routed.insert(source);
            let leaves = self.source_leaves(&held);
            let from = leaves[0];
            let src = &self.bodies[flow.leaves[from]];
            let mut target = flow.outlet(&self.bodies, source);
            if let Some(leaf) = self.leaf(target).filter(|l| !leaves.contains(l)) {
                s.defer(leaf, held.volume);
                flow.transfer(
                    src,
                    &self.bodies[flow.leaves[leaf]],
                    target,
                    from,
                    leaf,
                    held.volume,
                );
                s.pending.insert((source, leaf));
            } else {
                if target as usize >= self.elevation.len() {
                    target = self.bodies[source].sink;
                    if target < 0 {
                        target = src.sink;
                    }
                }
                flow.export(src, target, held.volume, true);
            }
        }
    }

    fn export_held(&self, flow: &mut Flow, s: &Slice) -> PyResult<()> {
        for held in &s.held {
            let source = flow.ancestor(held.sender, held.receiver);
            let mut target = flow.outlet(&self.bodies, source);
            if let Some(leaf) = self.leaf(target) {
                if !self.bodies[source].members.contains(&target) {
                    s.check_handoff(source, leaf, self.owners[leaf], target)
                        .map_err(PyRuntimeError::new_err)?;
                }
            } else if target as usize >= self.elevation.len() {
                target = self.bodies[flow.leaves[held.leaf]].sink;
            }
            let from = self.source_leaves(held)[0];
            flow.export(&self.bodies[flow.leaves[from]], target, held.volume, true);
        }
        Ok(())
    }
}

impl LakeSettler {
    fn pass(
        &mut self,
        flow: &mut Flow,
        s: &mut Slice,
        depth: &mut [f64],
        dt: f64,
        years: f64,
        counts: &mut [usize; 3],
    ) -> PyResult<()> {
        s.processed.fill(false);
        s.incoming.fill(0.);
        for (leaf, volume) in s.deferred.drain(..) {
            if let Some(receiver) = self.owners[leaf] {
                s.incoming[receiver] += volume;
            }
        }
        for &i in &self.order {
            let b = &self.bodies[i];
            if !s.refreshed[i] || s.incoming[i] > 0. {
                counts[match b.members.len() {
                    1 => 0,
                    2..=99 => 1,
                    _ => 2,
                }] += 1;
                s.spilling[i] = false;
                if s.incoming[i] > 0. && !s.pending.is_empty() {
                    s.complete(b);
                }
                let water = self
                    .water
                    .as_mut()
                    .ok_or_else(|| invalid("missing lake forcing"))?;
                let updated = water.advance(
                    i,
                    b,
                    &self.elevation,
                    &self.relief,
                    depth,
                    dt,
                    years,
                    s.incoming[i],
                )?;
                flow.levels[i] = Some(updated.level);
                if !updated.dry {
                    let spills = updated.overflow > flow.spill_floor;
                    if spills && b.limited {
                        let tier = usize::from(b.is_sea);
                        flow.cap_bodies[tier].insert(i);
                        flow.cap_volume[tier] += updated.overflow;
                    }
                    flow.spilling[i] = spills;
                    s.spilling[i] = spills;
                    if updated.overflow > 0. {
                        self.route(flow, s, i, updated.overflow);
                    }
                }
                s.refreshed[i] = true;
            }
            s.processed[i] = true;
        }
        Ok(())
    }

    pub(super) fn settle_slice(
        &mut self,
        flow: &mut Flow,
        depth: &mut [f64],
        years: f64,
        supported: &Bound<'_, PyAny>,
        cancel: &Bound<'_, PyAny>,
        digest: &Bound<'_, PyAny>,
    ) -> PyResult<(Vec<usize>, bool, [usize; 3])> {
        let mut s = Slice::new(self.bodies.len());
        let mut counts = [0; 3];
        let mut repeated = false;
        self.water
            .as_mut()
            .ok_or_else(|| invalid("missing lake forcing"))?
            .begin();
        let mut active = self.detect(depth, supported)?;
        let limit = 2 * flow.leaves.len().max(1) + 3;
        for pass in 0..limit {
            cancel.call0()?;
            self.prepare_order(&active);
            let dt = if pass == 0 { years } else { 0. };
            self.pass(flow, &mut s, depth, dt, years, &mut counts)?;
            let next = self.detect(depth, supported)?;
            let mut changed = s.transition(flow, &self.bodies, &active, &next);
            if changed && s.deferred.is_empty() {
                // Match #1473's `not _first_visit`: a new topology with no
                // pending water settles before reapplying child caps (#1474).
                let columns = column_digest(depth, &self.water.as_ref().unwrap().losses, digest)?;
                changed = s.seen_before(&next, columns);
                repeated |= changed;
            }
            if !changed && s.deferred.is_empty() {
                self.prepare_order(&next);
                if !s.held.is_empty() {
                    self.reroute(flow, &mut s);
                }
                if s.deferred.is_empty() {
                    self.export_held(flow, &s)?;
                    let spilling = s
                        .spilling
                        .iter()
                        .enumerate()
                        .filter_map(|(i, &v)| v.then_some(i))
                        .collect();
                    return Ok((spilling, repeated, counts));
                }
            }
            if pass + 1 == limit {
                let ids = |a: &[usize], b: &[usize]| {
                    let mut result: Vec<_> = a
                        .iter()
                        .filter(|i| !b.contains(i))
                        .map(|&i| self.bodies[i].id)
                        .collect();
                    result.sort_unstable();
                    result.truncate(20);
                    result
                };
                let mut leaves: Vec<_> = s.deferred.iter().map(|&(l, _)| l).collect();
                leaves.sort_unstable();
                leaves.truncate(20);
                let volume: f64 = s.deferred.iter().map(|&(_, v)| v).sum();
                return Err(PyRuntimeError::new_err(format!(
                    "Lake slice failed to settle transfers and topology within its pass bound: bodies entering {:?}, leaving {:?}; deferred {volume} m^3 at leaves {leaves:?}",
                    ids(&next,&active),ids(&active,&next))));
            }
            // A reactivated body must be solved again, with its earlier loss
            // restored from cells, even if its old index is back (#768).
            if active != next {
                let mut retained = vec![false; self.bodies.len()];
                for &i in &next {
                    retained[i] = s.refreshed[i];
                }
                s.refreshed = retained;
            }
            active = next;
        }
        unreachable!()
    }
}

#[cfg(test)]
mod tests {
    use super::Slice;

    #[test]
    fn only_a_completed_handoff_to_the_current_full_owner_allows_export() {
        let mut s = Slice::new(4);
        let (source, leaf, owner) = (0, 1, 2);
        s.spilling[owner] = true;
        s.pending.insert((source, leaf));
        s.completed.extend([(3, leaf), (source, 0)]);
        // A queued handoff and completions on other edges are insufficient.
        let check = |s: &Slice, current| s.check_handoff(source, leaf, current, 42);
        assert_eq!(
            check(&s, Some(owner)).unwrap_err(),
            "Lake flush left an unconsumed cycle owner at node 42"
        );
        s.pending.clear();
        s.completed.insert((source, leaf));
        assert!(check(&s, Some(owner)).is_ok());
        assert!(check(&s, None).is_err());
        assert!(check(&s, Some(3)).is_err());
        s.spilling[owner] = false;
        assert!(check(&s, Some(owner)).is_err());
    }

    #[test]
    fn repeat_requires_the_same_water_and_routing_state() {
        let mut s = Slice::new(3);
        let active = &[0, 1];
        s.hold(1, 0, 1, 2.);
        assert!(!s.seen_before(active, vec![1]));
        assert!(s.seen_before(active, vec![1]));
        // Neither unchanged columns nor identical active bodies suffice (#905).
        assert!(!s.seen_before(&[2], vec![1]));
        assert!(!s.seen_before(active, vec![2]));
        s.hold(1, 0, 1, 1.);
        assert!(!s.seen_before(active, vec![1]));
        s.routed.insert(0);
        assert!(!s.seen_before(active, vec![1]));
        s.pending.insert((0, 1));
        assert!(!s.seen_before(active, vec![1]));
        s.pending.clear();
        s.completed.insert((0, 1));
        assert!(!s.seen_before(active, vec![1]));
        s.spilling[1] = true;
        assert!(!s.seen_before(active, vec![1]));
        s.refreshed[0] = true;
        assert!(!s.seen_before(active, vec![1]));
        assert!(s.seen_before(active, vec![1]));
    }
}
