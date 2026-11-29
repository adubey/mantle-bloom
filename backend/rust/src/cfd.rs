//! HEALPix CFD numerical kernels (#1043).
use numpy::{
    PyArray1, PyReadonlyArray1, PyReadonlyArray2, PyReadonlyArray3, PyUntypedArrayMethods,
};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

/// Least-squares gradient for the float32 fields used by the atmospheric solver.
#[pyfunction]
pub fn cfd_gradient_rs<'py>(
    py: Python<'py>,
    field: PyReadonlyArray1<'py, f32>,
    neighbours: PyReadonlyArray2<'py, i64>,
    valid: PyReadonlyArray2<'py, bool>,
    dx: PyReadonlyArray2<'py, f32>,
    dy: PyReadonlyArray2<'py, f32>,
    inv: PyReadonlyArray3<'py, f32>,
) -> PyResult<(Bound<'py, PyArray1<f64>>, Bound<'py, PyArray1<f64>>)> {
    let n = field.len();
    let ns = neighbours.shape();
    if ns[0] != n
        || valid.shape() != ns
        || dx.shape() != ns
        || dy.shape() != ns
        || inv.shape() != [n, 2, 2]
    {
        return Err(PyValueError::new_err(
            "incompatible HEALPix gradient shapes",
        ));
    }
    let field = field.as_array();
    let neighbours = neighbours.as_array();
    let valid = valid.as_array();
    let dx = dx.as_array();
    let dy = dy.as_array();
    let inv = inv.as_array();
    let mut gx = vec![0.0; n];
    let mut gy = vec![0.0; n];
    for i in 0..n {
        let (mut x, mut y) = (0.0_f64, 0.0_f64);
        for k in 0..ns[1] {
            if valid[[i, k]] {
                let j = neighbours[[i, k]];
                if j < 0 || j as usize >= n {
                    return Err(PyValueError::new_err("invalid neighbour index"));
                }
                let d = field[j as usize] - field[i];
                x += (dx[[i, k]] * d) as f64;
                y += (dy[[i, k]] * d) as f64;
            }
        }
        gx[i] = inv[[i, 0, 0]] as f64 * x + inv[[i, 0, 1]] as f64 * y;
        gy[i] = inv[[i, 1, 0]] as f64 * x + inv[[i, 1, 1]] as f64 * y;
    }
    Ok((PyArray1::from_vec(py, gx), PyArray1::from_vec(py, gy)))
}

use numpy::PyArray2;
use rayon::prelude::*;
use std::f64::consts::PI;

fn ang2pix(nside: usize, order: usize, lon: f64, lat: f64) -> usize {
    let z = lat.sin();
    let za = z.abs();
    let tt = lon.rem_euclid(2.0 * PI) / (PI / 2.0);
    let (face, ix, iy);
    if za <= 2.0 / 3.0 {
        let jp = (nside as f64 * (0.5 + tt) - nside as f64 * z * 0.75).floor() as usize;
        let jm = (nside as f64 * (0.5 + tt) + nside as f64 * z * 0.75).floor() as usize;
        let (ifp, ifm) = (jp / nside, jm / nside);
        face = if ifp == ifm {
            ifp % 4 + 4
        } else if ifp < ifm {
            ifp % 4
        } else {
            ifm % 4 + 8
        };
        ix = jm % nside;
        iy = nside - jp % nside - 1;
    } else {
        let ntt = (tt.floor() as usize).min(3);
        let tp = tt - ntt as f64;
        let tmp = nside as f64 * (3.0 * (1.0 - za)).sqrt();
        let jp = ((tp * tmp).floor() as usize).min(nside - 1);
        let jm = (((1.0 - tp) * tmp).floor() as usize).min(nside - 1);
        if z >= 0.0 {
            face = ntt;
            ix = nside - jm - 1;
            iy = nside - jp - 1;
        } else {
            face = ntt + 8;
            ix = jp;
            iy = jm;
        }
    }
    let mut ipf = 0;
    for b in 0..order {
        ipf |= ((ix >> b) & 1) << (2 * b);
        ipf |= ((iy >> b) & 1) << (2 * b + 1);
    }
    ipf + face * nside * nside
}

struct Stencil {
    n: usize,
    width: usize,
    nb: Vec<i64>,
    valid: Vec<u8>,
    dx: Vec<f32>,
    dy: Vec<f32>,
    inv: Vec<f32>,
}
impl Stencil {
    fn gradient(&self, f: &[f32]) -> (Vec<f32>, Vec<f32>) {
        let (mut gx, mut gy) = (vec![0.0; self.n], vec![0.0; self.n]);
        for i in 0..self.n {
            let (mut x, mut y) = (0.0_f64, 0.0_f64);
            for k in 0..self.width {
                let t = i * self.width + k;
                if self.valid[t] != 0 {
                    let d = f[self.nb[t] as usize] - f[i];
                    x += (self.dx[t] * d) as f64;
                    y += (self.dy[t] * d) as f64;
                }
            }
            gx[i] = (self.inv[4 * i] as f64 * x + self.inv[4 * i + 1] as f64 * y) as f32;
            gy[i] = (self.inv[4 * i + 2] as f64 * x + self.inv[4 * i + 3] as f64 * y) as f32;
        }
        (gx, gy)
    }
    fn divergence(&self, u: &[f32], v: &[f32]) -> Vec<f64> {
        let mut out = vec![0.0; self.n];
        for i in 0..self.n {
            let (mut ax, mut ay, mut bx, mut by) = (0.0_f64, 0.0_f64, 0.0_f64, 0.0_f64);
            for k in 0..self.width {
                let t = i * self.width + k;
                if self.valid[t] != 0 {
                    let j = self.nb[t] as usize;
                    let (du, dv) = (u[j] - u[i], v[j] - v[i]);
                    ax += (self.dx[t] * du) as f64;
                    ay += (self.dy[t] * du) as f64;
                    bx += (self.dx[t] * dv) as f64;
                    by += (self.dy[t] * dv) as f64;
                }
            }
            out[i] = self.inv[4 * i] as f64 * ax
                + self.inv[4 * i + 1] as f64 * ay
                + self.inv[4 * i + 2] as f64 * bx
                + self.inv[4 * i + 3] as f64 * by;
        }
        out
    }
    fn laplacian(&self, f: &[f32]) -> Vec<f64> {
        let (gx, gy) = self.gradient(f);
        self.divergence(&gx, &gy)
    }
}

struct FastScratch {
    ur: Vec<f32>,
    vr: Vec<f32>,
    fu: Vec<f32>,
    fv: Vec<f32>,
    eta_raw: Vec<f32>,
}
impl FastScratch {
    fn new(n: usize) -> Self {
        Self {
            ur: vec![0.0; n],
            vr: vec![0.0; n],
            fu: vec![0.0; n],
            fv: vec![0.0; n],
            eta_raw: vec![0.0; n],
        }
    }
}
struct FastStencil {
    n: usize,
    offsets: Vec<usize>,
    nb: Vec<usize>,
    dx: Vec<f32>,
    dy: Vec<f32>,
    inv: Vec<f32>,
}
impl FastStencil {
    fn new(st: &Stencil) -> Self {
        let mut r = Self {
            n: st.n,
            offsets: Vec::with_capacity(st.n + 1),
            nb: Vec::new(),
            dx: Vec::new(),
            dy: Vec::new(),
            inv: st.inv.clone(),
        };
        for i in 0..st.n {
            r.offsets.push(r.nb.len());
            for k in 0..st.width {
                let t = i * st.width + k;
                if st.valid[t] != 0 {
                    r.nb.push(st.nb[t] as usize);
                    r.dx.push(st.dx[t]);
                    r.dy.push(st.dy[t]);
                }
            }
        }
        r.offsets.push(r.nb.len());
        r
    }
}
#[allow(clippy::too_many_arguments)]
fn fast_step(
    st: &FastStencil,
    u: &mut [f32],
    v: &mut [f32],
    eta: &mut [f32],
    target: &[f32],
    forcing: &[f64],
    p: &[f64],
    s: &mut FastScratch,
) {
    let n = st.n;
    let dt = p[1];
    for i in 0..n {
        let (mut x, mut y) = (0.0_f64, 0.0_f64);
        for t in st.offsets[i]..st.offsets[i + 1] {
            let d = eta[st.nb[t]] - eta[i];
            x += (st.dx[t] * d) as f64;
            y += (st.dy[t] * d) as f64;
        }
        let gx = st.inv[4 * i] as f64 * x + st.inv[4 * i + 1] as f64 * y;
        let gy = st.inv[4 * i + 2] as f64 * x + st.inv[4 * i + 3] as f64 * y;
        let ui = u[i] as f64;
        let vi = v[i] as f64;
        let nx = forcing[4 * n + i];
        let ny = forcing[5 * n + i];
        let rate = p[7] * forcing[8 * n + i] * (-(ui * nx + vi * ny)).max(0.0);
        let du = forcing[9 * n + i] * vi - p[2] * gx
            + rate * (nx + forcing[6 * n + i])
            + p[8] * (forcing[n + i] - ui);
        let dv = -forcing[9 * n + i] * ui - p[2] * gy
            + rate * (ny + forcing[7 * n + i])
            + p[8] * (forcing[2 * n + i] - vi);
        let den = 1.0 + dt * forcing[3 * n + i];
        s.ur[i] = ((ui + dt * du) / den) as f32;
        s.vr[i] = ((vi + dt * dv) / den) as f32;
    }
    for i in 0..n {
        let (mut a, mut b) = (0.0_f64, 0.0_f64);
        let start = st.offsets[i];
        let end = st.offsets[i + 1];
        for t in start..end {
            let j = st.nb[t];
            a += s.ur[j] as f64;
            b += s.vr[j] as f64;
        }
        let count = (end - start).max(1) as f64;
        let fu = s.ur[i] as f64 + 0.05 * (a / count - s.ur[i] as f64);
        let fv = s.vr[i] as f64 + 0.05 * (b / count - s.vr[i] as f64);
        u[i] = fu as f32;
        v[i] = fv as f32;
        s.fu[i] = (p[3] * fu) as f32;
        s.fv[i] = (p[3] * fv) as f32;
    }
    for i in 0..n {
        let (mut ax, mut ay, mut bx, mut by) = (0.0_f64, 0.0_f64, 0.0_f64, 0.0_f64);
        for t in st.offsets[i]..st.offsets[i + 1] {
            let j = st.nb[t];
            let du = s.fu[j] - s.fu[i];
            let dv = s.fv[j] - s.fv[i];
            ax += (st.dx[t] * du) as f64;
            ay += (st.dy[t] * du) as f64;
            bx += (st.dx[t] * dv) as f64;
            by += (st.dy[t] * dv) as f64;
        }
        let div = st.inv[4 * i] as f64 * ax
            + st.inv[4 * i + 1] as f64 * ay
            + st.inv[4 * i + 2] as f64 * bx
            + st.inv[4 * i + 3] as f64 * by;
        s.eta_raw[i] =
            (eta[i] as f64 - dt * div + dt * p[5] * (target[i] as f64 - eta[i] as f64)) as f32;
    }
    for i in 0..n {
        let mut sum = 0.0_f64;
        let start = st.offsets[i];
        let end = st.offsets[i + 1];
        for t in start..end {
            sum += s.eta_raw[st.nb[t]] as f64;
        }
        eta[i] = (s.eta_raw[i] as f64
            + 0.05 * (sum / (end - start).max(1) as f64 - s.eta_raw[i] as f64))
            as f32;
    }
}

/// The caller supplies independent contiguous snapshots; this function owns the working buffers.
#[pyfunction]
#[allow(clippy::too_many_arguments)]
pub fn atmosphere_step_rs<'py>(
    py: Python<'py>,
    state: PyReadonlyArray2<'py, f32>,
    forcing: PyReadonlyArray2<'py, f64>,
    neighbours: PyReadonlyArray2<'py, i64>,
    valid: PyReadonlyArray2<'py, bool>,
    dx: PyReadonlyArray2<'py, f32>,
    dy: PyReadonlyArray2<'py, f32>,
    inv: PyReadonlyArray3<'py, f32>,
    geometry: PyReadonlyArray3<'py, f64>,
    params: PyReadonlyArray1<'py, f64>,
    nside: usize,
    order: usize,
    nsteps: usize,
    block_size: usize,
) -> PyResult<Bound<'py, PyArray2<f32>>> {
    let shape = state.shape();
    let n = shape[1];
    let ns = neighbours.shape();
    if shape[0] != 4
        || n == 0
        || forcing.shape() != [10, n]
        || ns[0] != n
        || valid.shape() != ns
        || dx.shape() != ns
        || dy.shape() != ns
        || inv.shape() != [n, 2, 2]
        || geometry.shape() != [3, n, 3]
        || params.len() != 11
        || nside == 0
        || !nside.is_power_of_two()
        || u32::try_from(order)
            .ok()
            .and_then(|shift| 1_usize.checked_shl(shift))
            != Some(nside)
        || nside.checked_mul(nside).and_then(|v| v.checked_mul(12)) != Some(n)
        || block_size == 0
    {
        return Err(PyValueError::new_err(
            "invalid atmospheric solver shapes or settings",
        ));
    }
    let stencil = Stencil {
        n,
        width: ns[1],
        nb: neighbours.as_slice()?.to_vec(),
        valid: valid.as_slice()?.iter().map(|&v| u8::from(v)).collect(),
        dx: dx.as_slice()?.to_vec(),
        dy: dy.as_slice()?.to_vec(),
        inv: inv.as_slice()?.to_vec(),
    };
    if stencil
        .nb
        .iter()
        .zip(&stencil.valid)
        .any(|(&j, &ok)| ok != 0 && (j < 0 || j as usize >= n))
    {
        return Err(PyValueError::new_err("invalid HEALPix neighbour"));
    }
    let mut values = state.as_slice()?.to_vec();
    let forcing = forcing.as_slice()?.to_vec();
    let geom = geometry.as_slice()?.to_vec();
    let p = params.as_slice()?.to_vec();
    values = py.detach(move || {
        let mut u = values[0..n].to_vec();
        let mut v = values[n..2 * n].to_vec();
        let mut eta = values[2 * n..3 * n].to_vec();
        let mut temp = values[3 * n..4 * n].to_vec();
        let dt = p[1];
        let mut done = 0;
        let mut scratch = FastScratch::new(n);
        let fast_stencil = FastStencil::new(&stencil);
        while done < nsteps {
            let block = (nsteps - done).min(block_size);
            let outer = dt * block as f64;
            let mean = temp.iter().map(|&x| x as f64).sum::<f64>() / n as f64;
            let target: Vec<f32> = temp
                .iter()
                .map(|&x| (p[4] * (x as f64 - mean)) as f32)
                .collect();
            for _ in 0..block {
                fast_step(
                    &fast_stencil,
                    &mut u,
                    &mut v,
                    &mut eta,
                    &target,
                    &forcing,
                    &p,
                    &mut scratch,
                );
            }
            let lu = stencil.laplacian(&u);
            let lv = stencil.laplacian(&v);
            for i in 0..n {
                u[i] = (u[i] as f64 + outer * p[6] * lu[i]) as f32;
                v[i] = (v[i] as f64 + outer * p[6] * lv[i]) as f32;
            }
            let mut adv = vec![0.0_f32; n];
            for i in 0..n {
                let ox = -(u[i] as f64) * outer;
                let oy = -(v[i] as f64) * outer;
                let mut q = [0.0; 3];
                for j in 0..3 {
                    q[j] = geom[3 * i + j]
                        + (ox * geom[3 * n + 3 * i + j] + oy * geom[6 * n + 3 * i + j]) / p[0];
                }
                let norm = (q[0] * q[0] + q[1] * q[1] + q[2] * q[2]).sqrt();
                let index = ang2pix(
                    nside,
                    order,
                    q[1].atan2(q[0]),
                    (q[2] / norm).clamp(-1.0, 1.0).asin(),
                );
                adv[i] = temp[index];
            }
            let lap = stencil.laplacian(&adv);
            for i in 0..n {
                let diff = adv[i] as f64 + outer * p[9] * lap[i];
                temp[i] = (diff + outer * p[10] * (forcing[i] - diff)) as f32;
            }
            done += block;
        }
        [u, v, eta, temp].concat()
    });
    let arr = numpy::ndarray::Array2::from_shape_vec((4, n), values)
        .map_err(|_| PyValueError::new_err("invalid solver output"))?;
    Ok(PyArray2::from_owned_array(py, arr))
}

#[pyfunction]
pub fn healpix_ang2pix_rs<'py>(
    py: Python<'py>,
    nside: usize,
    order: usize,
    lon: PyReadonlyArray1<'py, f64>,
    lat: PyReadonlyArray1<'py, f64>,
) -> PyResult<Bound<'py, PyArray1<i64>>> {
    if nside == 0 || 1_usize.checked_shl(order as u32) != Some(nside) || lon.len() != lat.len() {
        return Err(PyValueError::new_err("invalid HEALPix lookup inputs"));
    }
    let lon = lon.as_slice()?;
    let lat = lat.as_slice()?;
    if lon.iter().chain(lat).any(|x| !x.is_finite()) {
        return Err(PyValueError::new_err("HEALPix angles must be finite"));
    }
    let out = lon
        .par_iter()
        .zip(lat.par_iter())
        .map(|(&a, &b)| ang2pix(nside, order, a, b) as i64)
        .collect();
    Ok(PyArray1::from_vec(py, out))
}

#[pyfunction]
#[allow(clippy::too_many_arguments)]
pub fn cfd_advect_rs<'py>(
    py: Python<'py>,
    field: PyReadonlyArray1<'py, f32>,
    u: PyReadonlyArray1<'py, f32>,
    v: PyReadonlyArray1<'py, f32>,
    dt: f64,
    geometry: PyReadonlyArray3<'py, f64>,
    radius: f64,
    nside: usize,
    order: usize,
) -> PyResult<Bound<'py, PyArray1<f32>>> {
    let n = field.len();
    if u.len() != n
        || v.len() != n
        || geometry.shape() != [3, n, 3]
        || nside == 0
        || u32::try_from(order)
            .ok()
            .and_then(|s| 1_usize.checked_shl(s))
            != Some(nside)
        || nside.checked_mul(nside).and_then(|v| v.checked_mul(12)) != Some(n)
        || !radius.is_finite()
        || radius <= 0.0
    {
        return Err(PyValueError::new_err("invalid HEALPix advection inputs"));
    }
    let field = field.as_slice()?;
    let u = u.as_slice()?;
    let v = v.as_slice()?;
    let geom = geometry.as_slice()?;
    let mut out = vec![0.0_f32; n];
    for i in 0..n {
        let ox = -(u[i] as f64) * dt;
        let oy = -(v[i] as f64) * dt;
        let mut p = [0.0; 3];
        for k in 0..3 {
            p[k] = geom[3 * i + k]
                + (ox * geom[3 * n + 3 * i + k] + oy * geom[6 * n + 3 * i + k]) / radius;
        }
        let norm = (p[0] * p[0] + p[1] * p[1] + p[2] * p[2]).sqrt();
        let j = ang2pix(
            nside,
            order,
            p[1].atan2(p[0]),
            (p[2] / norm).clamp(-1.0, 1.0).asin(),
        );
        out[i] = field[j];
    }
    Ok(PyArray1::from_vec(py, out))
}

#[pyfunction]
#[allow(clippy::too_many_arguments)]
pub fn cfd_stencil_rs<'py>(
    py: Python<'py>,
    op: u8,
    field: PyReadonlyArray1<'py, f32>,
    second: PyReadonlyArray1<'py, f32>,
    neighbours: PyReadonlyArray2<'py, i64>,
    valid: PyReadonlyArray2<'py, bool>,
    dx: PyReadonlyArray2<'py, f32>,
    dy: PyReadonlyArray2<'py, f32>,
    inv: PyReadonlyArray3<'py, f32>,
    weight: f64,
) -> PyResult<Bound<'py, PyArray1<f64>>> {
    let n = field.len();
    let ns = neighbours.shape();
    if op > 2
        || second.len() != n
        || ns[0] != n
        || valid.shape() != ns
        || dx.shape() != ns
        || dy.shape() != ns
        || inv.shape() != [n, 2, 2]
    {
        return Err(PyValueError::new_err("invalid HEALPix stencil inputs"));
    }
    let st = Stencil {
        n,
        width: ns[1],
        nb: neighbours.as_slice()?.to_vec(),
        valid: valid.as_slice()?.iter().map(|&v| u8::from(v)).collect(),
        dx: dx.as_slice()?.to_vec(),
        dy: dy.as_slice()?.to_vec(),
        inv: inv.as_slice()?.to_vec(),
    };
    if st
        .nb
        .iter()
        .zip(&st.valid)
        .any(|(&j, &ok)| ok != 0 && (j < 0 || j as usize >= n))
    {
        return Err(PyValueError::new_err("invalid HEALPix neighbour"));
    }
    let f = field.as_slice()?;
    let second = second.as_slice()?;
    let mut out = vec![0.0; n];
    if op == 1 {
        out = st.divergence(f, second);
    } else if op == 2 {
        for i in 0..n {
            let (mut total, mut count) = (0.0, 0_usize);
            for k in 0..st.width {
                let t = i * st.width + k;
                if st.valid[t] != 0 {
                    total += f[st.nb[t] as usize] as f64;
                    count += 1;
                }
            }
            out[i] =
                (f[i] as f64 + weight * (total / count.max(1) as f64 - f[i] as f64)) as f32 as f64;
        }
    } else {
        // The standalone Numba Laplacian retains its first gradient in float64.
        let (mut gx, mut gy) = (vec![0.0; n], vec![0.0; n]);
        for i in 0..n {
            let (mut x, mut y) = (0.0, 0.0);
            for k in 0..st.width {
                let t = i * st.width + k;
                if st.valid[t] != 0 {
                    let d = f[st.nb[t] as usize] - f[i];
                    x += (st.dx[t] * d) as f64;
                    y += (st.dy[t] * d) as f64;
                }
            }
            gx[i] = st.inv[4 * i] as f64 * x + st.inv[4 * i + 1] as f64 * y;
            gy[i] = st.inv[4 * i + 2] as f64 * x + st.inv[4 * i + 3] as f64 * y;
        }
        for i in 0..n {
            let (mut ax, mut ay, mut bx, mut by) = (0.0, 0.0, 0.0, 0.0);
            for k in 0..st.width {
                let t = i * st.width + k;
                if st.valid[t] != 0 {
                    let j = st.nb[t] as usize;
                    let dx = st.dx[t] as f64;
                    let dy = st.dy[t] as f64;
                    ax += dx * (gx[j] - gx[i]);
                    ay += dy * (gx[j] - gx[i]);
                    bx += dx * (gy[j] - gy[i]);
                    by += dy * (gy[j] - gy[i]);
                }
            }
            out[i] = st.inv[4 * i] as f64 * ax
                + st.inv[4 * i + 1] as f64 * ay
                + st.inv[4 * i + 2] as f64 * bx
                + st.inv[4 * i + 3] as f64 * by;
        }
    }
    Ok(PyArray1::from_vec(py, out))
}

/// Equirectangular-grid CFD stencils, retaining the original periodic edge rules.
#[pyfunction]
#[allow(clippy::too_many_arguments)]
pub fn regular_cfd_rs<'py>(
    py: Python<'py>,
    op: u8,
    field: PyReadonlyArray2<'py, f64>,
    second: PyReadonlyArray2<'py, f64>,
    third: PyReadonlyArray2<'py, f64>,
    rows: PyReadonlyArray1<'py, f64>,
    rows2: PyReadonlyArray1<'py, f64>,
    cols: PyReadonlyArray1<'py, f64>,
    p: PyReadonlyArray1<'py, f64>,
) -> PyResult<Bound<'py, numpy::PyArray3<f64>>> {
    let shape = field.shape();
    let (h, w) = (shape[0], shape[1]);
    if op > 5
        || h == 0
        || w == 0
        || second.shape() != shape
        || third.shape() != shape
        || rows.len() != h
        || rows2.len() != h
        || cols.len() != w
        || p.len() != 4
    {
        return Err(PyValueError::new_err("invalid regular-grid stencil inputs"));
    }
    let f = field.as_array();
    let v = second.as_array();
    let wind_north = third.as_array();
    let rows = rows.as_array();
    let rows2 = rows2.as_array();
    let cols = cols.as_array();
    let p = p.as_array();
    let mut out = numpy::ndarray::Array3::<f64>::zeros((2, h, w));
    for i in 0..h {
        let (im, ip) = ((i + h - 1) % h, (i + 1) % h);
        let mean = if op == 0 {
            f.row(i).iter().sum::<f64>() / w as f64
        } else {
            0.0
        };
        for j in 0..w {
            let (jm, jp) = ((j + w - 1) % w, (j + 1) % w);
            let value = match op {
                0 => {
                    if rows[i] == 0.0 {
                        f[[i, j]]
                    } else {
                        f[[i, j]] * (1.0 - rows[i]) + mean * rows[i]
                    }
                }
                1 => {
                    out[[1, i, j]] = (f[[im, j]] - f[[ip, j]]) / (2.0 * p[0]);
                    (f[[i, jp]] - f[[i, jm]]) / (2.0 * rows[i])
                }
                2 => {
                    (f[[i, jp]] + f[[i, jm]] - 2.0 * f[[i, j]]) / (rows[i] * rows[i])
                        + (f[[ip, j]] + f[[im, j]] - 2.0 * f[[i, j]]) / (p[0] * p[0])
                }
                3 => {
                    (f[[i, jp]] - f[[i, jm]]) / (2.0 * rows[i])
                        + (v[[im, j]] - v[[ip, j]]) / (2.0 * p[0])
                }
                4 => {
                    f[[i, j]]
                        + p[3]
                            * (0.25 * (f[[i, jp]] + f[[i, jm]] + f[[ip, j]] + f[[im, j]])
                                - f[[i, j]])
                }
                5 => {
                    let lat = rows[i] - wind_north[[i, j]] * p[1] / p[2];
                    let lon = cols[j] - v[[i, j]] * p[1] / (p[2] * rows2[i]);
                    let row = (((90.0 - lat) * h as f64 / 180.0 - 0.5).round_ties_even() as isize)
                        .clamp(0, h as isize - 1) as usize;
                    let col = (((lon + 180.0) * w as f64 / 360.0 - 0.5).round_ties_even() as isize)
                        .rem_euclid(w as isize) as usize;
                    f[[row, col]]
                }
                _ => unreachable!(),
            };
            out[[0, i, j]] = value;
        }
    }
    Ok(numpy::PyArray3::from_owned_array(py, out))
}

#[pyfunction]
#[allow(clippy::too_many_arguments)]
pub fn cfd_stencil_f64_rs<'py>(
    py: Python<'py>,
    op: u8,
    field: PyReadonlyArray1<'py, f64>,
    second: PyReadonlyArray1<'py, f64>,
    neighbours: PyReadonlyArray2<'py, i64>,
    valid: PyReadonlyArray2<'py, bool>,
    dx: PyReadonlyArray2<'py, f32>,
    dy: PyReadonlyArray2<'py, f32>,
    inv: PyReadonlyArray3<'py, f32>,
    weight: f64,
) -> PyResult<(Bound<'py, PyArray1<f64>>, Bound<'py, PyArray1<f64>>)> {
    let n = field.len();
    let ns = neighbours.shape();
    if op > 3
        || second.len() != n
        || ns[0] != n
        || valid.shape() != ns
        || dx.shape() != ns
        || dy.shape() != ns
        || inv.shape() != [n, 2, 2]
    {
        return Err(PyValueError::new_err("invalid HEALPix stencil inputs"));
    }
    let st = Stencil {
        n,
        width: ns[1],
        nb: neighbours.as_slice()?.to_vec(),
        valid: valid.as_slice()?.iter().map(|&v| u8::from(v)).collect(),
        dx: dx.as_slice()?.to_vec(),
        dy: dy.as_slice()?.to_vec(),
        inv: inv.as_slice()?.to_vec(),
    };
    if st
        .nb
        .iter()
        .zip(&st.valid)
        .any(|(&j, &ok)| ok != 0 && (j < 0 || j as usize >= n))
    {
        return Err(PyValueError::new_err("invalid HEALPix neighbour"));
    }
    let f = field.as_slice()?;
    let second = second.as_slice()?;
    let gradient = |input: &[f64]| {
        let (mut gx, mut gy) = (vec![0.0; n], vec![0.0; n]);
        for i in 0..n {
            let (mut x, mut y) = (0.0, 0.0);
            for k in 0..st.width {
                let t = i * st.width + k;
                if st.valid[t] != 0 {
                    let d = input[st.nb[t] as usize] - input[i];
                    x += st.dx[t] as f64 * d;
                    y += st.dy[t] as f64 * d;
                }
            }
            gx[i] = st.inv[4 * i] as f64 * x + st.inv[4 * i + 1] as f64 * y;
            gy[i] = st.inv[4 * i + 2] as f64 * x + st.inv[4 * i + 3] as f64 * y;
        }
        (gx, gy)
    };
    let (mut out, mut out2) = (vec![0.0; n], vec![0.0; n]);
    if op == 0 {
        (out, out2) = gradient(f);
    } else if op == 3 {
        for i in 0..n {
            let (mut total, mut count) = (0.0, 0_usize);
            for k in 0..st.width {
                let t = i * st.width + k;
                if st.valid[t] != 0 {
                    total += f[st.nb[t] as usize];
                    count += 1;
                }
            }
            out[i] = f[i] + weight * (total / count.max(1) as f64 - f[i]);
        }
    } else {
        let (a, b) = if op == 1 {
            gradient(f)
        } else {
            (f.to_vec(), second.to_vec())
        };
        for i in 0..n {
            let (mut ax, mut ay, mut bx, mut by) = (0.0, 0.0, 0.0, 0.0);
            for k in 0..st.width {
                let t = i * st.width + k;
                if st.valid[t] != 0 {
                    let j = st.nb[t] as usize;
                    let dx = st.dx[t] as f64;
                    let dy = st.dy[t] as f64;
                    ax += dx * (a[j] - a[i]);
                    ay += dy * (a[j] - a[i]);
                    bx += dx * (b[j] - b[i]);
                    by += dy * (b[j] - b[i]);
                }
            }
            out[i] = st.inv[4 * i] as f64 * ax
                + st.inv[4 * i + 1] as f64 * ay
                + st.inv[4 * i + 2] as f64 * bx
                + st.inv[4 * i + 3] as f64 * by;
        }
    }
    Ok((PyArray1::from_vec(py, out), PyArray1::from_vec(py, out2)))
}

#[pyfunction]
#[allow(clippy::too_many_arguments)]
pub fn cfd_advect_f64_rs<'py>(
    py: Python<'py>,
    field: PyReadonlyArray1<'py, f64>,
    u: PyReadonlyArray1<'py, f64>,
    v: PyReadonlyArray1<'py, f64>,
    dt: f64,
    geometry: PyReadonlyArray3<'py, f64>,
    radius: f64,
    nside: usize,
    order: usize,
) -> PyResult<Bound<'py, PyArray1<f64>>> {
    let n = field.len();
    if u.len() != n
        || v.len() != n
        || geometry.shape() != [3, n, 3]
        || nside == 0
        || u32::try_from(order)
            .ok()
            .and_then(|s| 1_usize.checked_shl(s))
            != Some(nside)
        || nside.checked_mul(nside).and_then(|v| v.checked_mul(12)) != Some(n)
        || !radius.is_finite()
        || radius <= 0.0
    {
        return Err(PyValueError::new_err("invalid HEALPix advection inputs"));
    }
    let field = field.as_slice()?;
    let u = u.as_slice()?;
    let v = v.as_slice()?;
    let geom = geometry.as_slice()?;
    let mut out = vec![0.0; n];
    for i in 0..n {
        let ox = -u[i] * dt;
        let oy = -v[i] * dt;
        let mut p = [0.0; 3];
        for k in 0..3 {
            p[k] = geom[3 * i + k]
                + (ox * geom[3 * n + 3 * i + k] + oy * geom[6 * n + 3 * i + k]) / radius;
        }
        let norm = (p[0] * p[0] + p[1] * p[1] + p[2] * p[2]).sqrt();
        out[i] = field[ang2pix(
            nside,
            order,
            p[1].atan2(p[0]),
            (p[2] / norm).clamp(-1.0, 1.0).asin(),
        )];
    }
    Ok(PyArray1::from_vec(py, out))
}
