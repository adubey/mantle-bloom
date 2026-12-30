//! Per-body slice balance. Volumes are m³, columns metres, rates per year.
//! Never combine the two loss reductions: their last bits affect later spills.
use super::{invalid, Body};
use crate::lakes::{depth_and_wet, integrate_body_volume_core};
use numpy::PyReadonlyArray1;
use pyo3::prelude::*;

pub(super) struct Water {
    area: Vec<f64>,
    evap: Vec<f64>,
    sub: Vec<f64>,
    sources: Vec<Vec<f64>>,
    rates: Vec<[f64; 5]>,
    leaf_rates: Vec<f64>,
    boost: f64,
    iterations: usize,
    newton: usize,
    tolerance: f64,
    pub(super) totals: [f64; 7],
    pub(super) supply: Vec<f64>,
    pub(super) trace: Vec<Vec<f64>>,
    pub(super) losses: [Vec<f64>; 2],
    scratch: [Vec<f64>; 2],
}

// Match the pinned NumPy contiguous float64 reduction. Its inner loop uses
// eight lanes, then a balanced tree, with the remaining elements added last.
// Splitting on an eight-element boundary matters at a saddle (#905, #1474).
// Contiguous arrays reduce in one tree even beyond NumPy’s iterator buffer.
fn sum(x: &[f64]) -> f64 {
    if x.len() < 8 {
        return x.iter().fold(-0., |s, v| s + v);
    }
    if x.len() > 128 {
        let (left, right) = x.split_at(x.len() / 2 / 8 * 8);
        return sum(left) + sum(right);
    }
    let mut lanes = [0.; 8];
    lanes.copy_from_slice(&x[..8]);
    let mut blocks = x[8..].chunks_exact(8);
    for block in &mut blocks {
        for i in 0..8 {
            lanes[i] += block[i];
        }
    }
    let [a, b, c, d, e, f, g, h] = lanes;
    let total = ((a + b) + (c + d)) + ((e + f) + (g + h));
    blocks.remainder().iter().fold(total, |s, v| s + v)
}

fn gather(buf: &mut Vec<f64>, members: &[i64], f: impl Fn(usize) -> f64) -> f64 {
    buf.clear();
    buf.extend(members.iter().map(|&m| f(m as usize)));
    sum(buf)
}

pub(super) struct Update {
    pub level: f64,
    pub overflow: f64,
    pub dry: bool,
}

impl Water {
    pub(super) fn new(
        bodies: &[Body],
        n: usize,
        arrays: Vec<PyReadonlyArray1<'_, f64>>,
        leaf_rates: Vec<f64>,
        params: (f64, usize, usize, f64),
        trace: bool,
    ) -> PyResult<Self> {
        if arrays.len() != 8
            || bodies
                .iter()
                .any(|b| b.leaves.iter().any(|&l| l >= leaf_rates.len()))
        {
            return Err(invalid("invalid lake forcing or leaf rates"));
        }
        let mut sources = Vec::new();
        for field in arrays {
            let a = field.as_slice()?;
            if a.len() != n {
                return Err(invalid("lake forcing length mismatch"));
            }
            sources.push(a.to_vec());
        }
        let area = sources.remove(0);
        let evap = sources.remove(0);
        let sub = sources.remove(0);
        let mut buf = Vec::new();
        let rates = bodies
            .iter()
            .map(|b| std::array::from_fn(|k| gather(&mut buf, &b.members, |i| sources[k][i])))
            .collect();
        Ok(Self {
            area,
            evap,
            sub,
            sources,
            rates,
            supply: vec![0.; leaf_rates.len()],
            leaf_rates,
            boost: params.0,
            iterations: params.1,
            newton: params.2,
            tolerance: params.3,
            totals: [0.; 7],
            trace: if trace {
                vec![vec![0.; n]; 6]
            } else {
                Vec::new()
            },
            losses: std::array::from_fn(|_| vec![0.; n]),
            scratch: [buf, Vec::new()],
        })
    }

    pub(super) fn begin(&mut self) {
        for a in &mut self.losses {
            a.fill(0.);
        }
    }

    fn charge_sources(&mut self, index: usize, body: &Body, dt: f64) -> f64 {
        if dt <= 0. {
            return 0.;
        }
        let rates = self.rates[index];
        for (total, rate) in self.totals.iter_mut().zip(rates) {
            *total += rate * dt;
        }
        if !self.trace.is_empty() {
            for (row, source) in self.trace[..4].iter_mut().zip(&self.sources) {
                for &m in &body.members {
                    let i = m as usize;
                    row[i] += source[i] * dt;
                }
            }
        }
        let supply = rates[0] * dt;
        if rates[0] > 0. {
            for &leaf in &body.leaves {
                self.supply[leaf] += supply * self.leaf_rates[leaf] / rates[0];
            }
        }
        supply
    }

    pub(super) fn advance(
        &mut self,
        index: usize,
        b: &Body,
        z: &[f64],
        r: &[f64],
        depth: &mut [f64],
        dt: f64,
        years: f64,
        pending: f64,
    ) -> PyResult<Update> {
        let supply = self.charge_sources(index, b, dt) + pending;
        let buf = &mut self.scratch[0];
        let prior = gather(buf, &b.members, |i| self.losses[0][i])
            + gather(buf, &b.members, |i| self.losses[1][i]);
        if supply <= 0. && prior <= 0. && !b.members.iter().any(|&m| depth[m as usize] > 0.) {
            return Ok(Update {
                level: b.dry,
                overflow: 0.,
                dry: true,
            });
        }
        let stored = gather(buf, &b.members, |i| depth[i] * self.area[i]);
        // Flushes restore all provisional loss, including children's charges,
        // but do not add another slice's supply (#768).
        let available = stored + supply + prior;
        let (lost, overflow, level) = match b.exposed.as_slice() {
            [] => (0., available, b.dry),
            [node] => {
                let i = *node as usize;
                self.single(available, b.cap, years, i, z[i], r[i])
            }
            members => {
                let (_, lost, overflow, level) = integrate_body_volume_core(
                    available,
                    members,
                    b.cap,
                    b.dry,
                    years,
                    z,
                    r,
                    &self.area,
                    &self.evap,
                    Some(&self.sub),
                    self.boost,
                    self.iterations,
                    self.newton,
                    self.tolerance,
                )
                .map_err(pyo3::exceptions::PyValueError::new_err)?;
                (lost, overflow, level)
            }
        };
        self.project(b, z, r, depth, level, years, lost);
        Ok(Update {
            level,
            overflow,
            dry: false,
        })
    }

    // One exposed cell has an analytic inverse. Preserve the operation order
    // of the scalar branch even for a multi-cell basin under ice (#990).
    fn single(
        &self,
        available: f64,
        cap: f64,
        dt: f64,
        i: usize,
        z: f64,
        r: f64,
    ) -> (f64, f64, f64) {
        let (area, ev, sub) = (self.area[i], self.evap[i], self.sub[i]);
        if r <= 0. {
            let loss = if cap > z { area * (ev + sub) * dt } else { 0. };
            let surplus = available - area * (cap - z).max(0.) - loss;
            if surplus > 0. {
                return (loss, surplus, cap);
            }
            if available <= loss {
                return (available.max(0.), 0., z);
            }
            return (loss, 0., z + (available - loss) / area);
        }
        let wet = if cap >= z + r {
            1.
        } else {
            ((cap - (z - r)) / (2. * r)).clamp(0., 1.)
        };
        let column = if wet >= 1. {
            (cap - z).max(0.)
        } else {
            r * wet * wet
        };
        let loss = area * wet * (ev * (1. + self.boost * (1. - wet)) + sub) * dt;
        let surplus = available - area * column - loss;
        if surplus > 0. {
            return (loss, surplus, cap);
        }
        let q = available.max(0.) / area;
        if cap >= z + r && q >= r + (ev + sub) * dt {
            return (area * (ev + sub) * dt, 0., z + q - (ev + sub) * dt);
        }
        let alpha = r - ev * dt * self.boost;
        let beta = dt * (ev * (1. + self.boost) + sub);
        let denom = beta + (beta * beta + 4. * alpha * q).max(0.).sqrt();
        let w = if alpha.abs() <= 1e-15 && beta > 0. {
            q / beta
        } else if denom > 0. {
            2. * q / denom
        } else {
            0.
        };
        let w = w.clamp(0., wet);
        let lost = area * w * (ev * (1. + self.boost * (1. - w)) + sub) * dt;
        (lost.min(available), 0., z - r + 2. * r * w)
    }

    fn project(
        &mut self,
        b: &Body,
        z: &[f64],
        r: &[f64],
        depth: &mut [f64],
        level: f64,
        dt: f64,
        lost: f64,
    ) {
        let [ev, sub] = &mut self.scratch;
        ev.clear();
        sub.clear();
        for (k, &m) in b.members.iter().enumerate() {
            let i = m as usize;
            let (d, w) = if b.covered[k] {
                (0., 0.)
            } else {
                depth_and_wet(level, z[i], r[i])
            };
            depth[i] = d;
            ev.push(self.area[i] * w * self.evap[i] * (1. + self.boost * (1. - w)) * dt);
            sub.push(self.area[i] * w * self.sub[i] * dt);
        }
        let total = sum(ev) + sum(sub);
        if lost <= 0. || total > 0. {
            let scale = if lost <= 0. { 0. } else { lost / total };
            for x in ev.iter_mut().chain(sub.iter_mut()) {
                *x *= scale;
            }
        } else {
            // A body can dry completely and still lose water this slice.
            let mut weights = gather(ev, &b.members, |i| {
                self.area[i] * (self.evap[i] + self.sub[i])
            });
            if weights <= 0. {
                weights = gather(ev, &b.members, |i| self.area[i]);
            }
            for (k, &m) in b.members.iter().enumerate() {
                let i = m as usize;
                let fallback = lost * ev[k] / weights.max(1.);
                let rate = self.evap[i] + self.sub[i];
                let fraction = if rate > 0. { self.evap[i] / rate } else { 1. };
                ev[k] = fallback * fraction;
                sub[k] = fallback * (1. - fraction);
            }
        }
        for (field, values) in self.scratch.iter_mut().enumerate() {
            for (&m, value) in b.members.iter().zip(values.iter_mut()) {
                let i = m as usize;
                let delta = *value - self.losses[field][i];
                self.losses[field][i] = *value;
                if !self.trace.is_empty() {
                    self.trace[4 + field][i] += delta;
                }
                *value = delta;
            }
            self.totals[5 + field] += sum(values);
        }
    }
}
