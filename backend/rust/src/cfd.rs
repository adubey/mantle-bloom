//! HEALPix CFD numerical kernels (#1043).
use numpy::{
    PyArray1, PyReadonlyArray1, PyReadonlyArray2, PyReadonlyArray3, PyUntypedArrayMethods,
};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use rayon::prelude::*;
use crate::generated_constants::EARTH_OMEGA_FLUID_RAD_S;
use std::f64::consts::PI;

// ERA5 mean 10 m speed by absolute latitude, 5° to 85° (#526).
fn wind_target(latitude_deg: f64, coriolis: f64) -> (f64, f64) {
    const SPEED: [f64; 9] = [5.5, 6.7, 6.6, 7.3, 8.9, 9.4, 8.0, 6.6, 5.9];
    let lat = latitude_deg.abs();
    let band = ((lat - 5.) / 10.).clamp(0., 8.);
    let i = (band as usize).min(7);
    let speed = SPEED[i] + (SPEED[i + 1] - SPEED[i]) * (band - i as f64);
    let poleward = if (30.0..60.0).contains(&lat) { 1. } else { -1. };
    let direction = if latitude_deg >= 0. { poleward } else { -poleward };
    let deflection = 1.8 * coriolis / (2. * EARTH_OMEGA_FLUID_RAD_S);
    let v = direction * speed / (1. + deflection * deflection).sqrt();
    (deflection * v, v)
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum StencilOp {
    Gradient,
    Laplacian,
    Divergence,
    Noise,
}
impl TryFrom<&str> for StencilOp {
    type Error = PyErr;
    fn try_from(value: &str) -> PyResult<Self> {
        match value {
            "gradient" => Ok(Self::Gradient),
            "laplacian" => Ok(Self::Laplacian),
            "divergence" => Ok(Self::Divergence),
            "noise" => Ok(Self::Noise),
            _ => Err(PyValueError::new_err("unknown HEALPix stencil operation")),
        }
    }
}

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

fn ang2pix_z(nside: usize, order: usize, lon: f64, z: f64) -> usize {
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

fn ang2pix(nside: usize, order: usize, lon: f64, lat: f64) -> usize {
    ang2pix_z(nside, order, lon, lat.sin())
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

// Standalone operations keep the GIL while borrowing the caller's immutable arrays.
// This avoids copying the full grid on every call (#1043).
struct StencilRef<'a> {
    width: usize,
    nb: &'a [i64],
    valid: &'a [bool],
    dx: &'a [f32],
    dy: &'a [f32],
    inv: &'a [f32],
}
impl StencilRef<'_> {
    fn divergence(&self, u: &[f32], v: &[f32]) -> Vec<f64> {
        let mut out = vec![0.0; u.len()];
        for i in 0..u.len() {
            let (mut ax, mut ay, mut bx, mut by) = (0.0_f64, 0.0_f64, 0.0_f64, 0.0_f64);
            for k in 0..self.width {
                let t = i * self.width + k;
                if self.valid[t] {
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
            + p[8] * ((forcing[n + i] as f32 - u[i]) as f64);
        let dv = -forcing[9 * n + i] * ui - p[2] * gy
            + rate * (ny + forcing[7 * n + i])
            + p[8] * ((forcing[2 * n + i] as f32 - v[i]) as f64);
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
            (eta[i] as f64 - dt * div + dt * p[5] * ((target[i] - eta[i]) as f64)) as f32;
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

/// Immutable per-step snapshots shared by every cancellation-sized chunk (#1043).
#[pyclass(frozen)]
pub struct AtmosphereContext {
    n: usize,
    stencil: Stencil,
    fast_stencil: FastStencil,
    forcing: Vec<f64>,
    geometry: Vec<f64>,
    params: Vec<f64>,
    nside: usize,
    order: usize,
    block_size: usize,
}
#[pymethods]
impl AtmosphereContext {
    #[new]
    #[allow(clippy::too_many_arguments)]
    fn new(
        forcing: PyReadonlyArray2<'_, f64>,
        neighbours: PyReadonlyArray2<'_, i64>,
        valid: PyReadonlyArray2<'_, bool>,
        dx: PyReadonlyArray2<'_, f32>,
        dy: PyReadonlyArray2<'_, f32>,
        inv: PyReadonlyArray3<'_, f32>,
        geometry: PyReadonlyArray3<'_, f64>,
        params: PyReadonlyArray1<'_, f64>,
        nside: usize,
        order: usize,
        block_size: usize,
    ) -> PyResult<Self> {
        let ns = neighbours.shape();
        let n = ns[0];
        if n == 0
            || forcing.shape() != [9, n]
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
        let params = params.as_slice()?.to_vec();
        if !params[0].is_finite() || params[0] <= 0.0 {
            return Err(PyValueError::new_err("invalid planet radius"));
        }
        // Keep the latitude-band forcing in the native solver (#1399). The caller
        // supplies equilibrium temperature, latitude, drag, terrain and Coriolis f.
        let input = forcing.as_slice()?;
        let mut forcing = vec![0.; 10 * n];
        forcing[..n].copy_from_slice(&input[..n]);
        forcing[3 * n..].copy_from_slice(&input[2 * n..]);
        for i in 0..n {
            let (u, v) = wind_target(input[n + i], input[8 * n + i]);
            forcing[n + i] = u;
            forcing[2 * n + i] = v;
        }
        let fast_stencil = FastStencil::new(&stencil);
        Ok(Self {
            n,
            stencil,
            fast_stencil,
            forcing,
            geometry: geometry.as_slice()?.to_vec(),
            params,
            nside,
            order,
            block_size,
        })
    }

    fn step<'py>(
        &self,
        py: Python<'py>,
        u: PyReadonlyArray1<'py, f32>,
        v: PyReadonlyArray1<'py, f32>,
        eta: PyReadonlyArray1<'py, f32>,
        temp: PyReadonlyArray1<'py, f32>,
        nsteps: usize,
    ) -> PyResult<(
        Bound<'py, PyArray1<f32>>,
        Bound<'py, PyArray1<f32>>,
        Bound<'py, PyArray1<f32>>,
        Bound<'py, PyArray1<f32>>,
    )> {
        let n = self.n;
        if [u.len(), v.len(), eta.len(), temp.len()] != [n; 4] {
            return Err(PyValueError::new_err("invalid atmospheric state shapes"));
        }
        let (mut u, mut v, mut eta, mut temp) = (
            u.as_slice()?.to_vec(),
            v.as_slice()?.to_vec(),
            eta.as_slice()?.to_vec(),
            temp.as_slice()?.to_vec(),
        );
        let (stencil, fast_stencil, forcing, geom, p) = (
            &self.stencil,
            &self.fast_stencil,
            &self.forcing,
            &self.geometry,
            &self.params,
        );
        let (block_size, nside, order) = (self.block_size, self.nside, self.order);
        let (u, v, eta, temp) = py.detach(move || {
            let dt = p[1];
            let mut done = 0;
            let mut scratch = FastScratch::new(n);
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
                        fast_stencil,
                        &mut u,
                        &mut v,
                        &mut eta,
                        &target,
                        forcing,
                        p,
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
            (u, v, eta, temp)
        });
        Ok((
            PyArray1::from_vec(py, u),
            PyArray1::from_vec(py, v),
            PyArray1::from_vec(py, eta),
            PyArray1::from_vec(py, temp),
        ))
    }
}

#[pyfunction]
pub fn healpix_ang2pix_rs<'py>(
    py: Python<'py>,
    nside: usize,
    order: usize,
    lon: PyReadonlyArray1<'py, f64>,
    lat: PyReadonlyArray1<'py, f64>,
) -> PyResult<Bound<'py, PyArray1<i64>>> {
    if nside == 0
        || u32::try_from(order)
            .ok()
            .and_then(|v| 1_usize.checked_shl(v))
            != Some(nside)
        || nside
            .checked_mul(nside)
            .and_then(|v| v.checked_mul(12))
            .and_then(|v| i64::try_from(v).ok())
            .is_none()
        || lon.len() != lat.len()
    {
        return Err(PyValueError::new_err("invalid HEALPix lookup inputs"));
    }
    let lon = lon.as_slice()?;
    let lat = lat.as_slice()?;
    if lon.iter().chain(lat).any(|x| !x.is_finite()) {
        return Err(PyValueError::new_err("HEALPix angles must be finite"));
    }
    // Own the snapshots before releasing the GIL: Python can mutate its arrays concurrently.
    let (lon, lat) = (lon.to_vec(), lat.to_vec());
    let out = py.detach(move || {
        lon.par_iter()
            .zip(lat.par_iter())
            .map(|(&a, &b)| ang2pix(nside, order, a, b) as i64)
            .collect()
    });
    Ok(PyArray1::from_vec(py, out))
}

#[inline]
fn spread_bits(mut v: usize) -> usize {
    v = (v | (v << 8)) & 0x00FF_00FF;
    v = (v | (v << 4)) & 0x0F0F_0F0F;
    v = (v | (v << 2)) & 0x3333_3333;
    (v | (v << 1)) & 0x5555_5555
}

#[inline]
fn ang2pix_precomputed(
    nside: usize,
    face_stride: usize,
    nside_f: f64,
    tt: f64,
    ntt: usize,
    tp: f64,
    t_eq: f64,
    z: f64,
    is_eq: bool,
    z_term: f64,
) -> usize {
    let (face, ix, iy);
    if is_eq {
        let jp = (t_eq - z_term).floor() as usize;
        let jm = (t_eq + z_term).floor() as usize;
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
        let jp = ((tp * z_term).floor() as usize).min(nside - 1);
        let jm = (((1.0 - tp) * z_term).floor() as usize).min(nside - 1);
        let _ = (tt, nside_f);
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
    let ipf = spread_bits(ix) | (spread_bits(iy) << 1);
    ipf + face * face_stride
}

#[pyfunction]
#[allow(clippy::type_complexity)]
pub fn area_remap_rs<'py>(
    py: Python<'py>,
    nside: usize,
    order: usize,
    rows: usize,
    cols: usize,
    samples: usize,
) -> PyResult<(
    Bound<'py, PyArray1<f64>>,
    Bound<'py, PyArray1<i32>>,
    Bound<'py, PyArray1<i32>>,
    Bound<'py, PyArray1<f64>>,
)> {
    let npix = nside
        .checked_mul(nside)
        .and_then(|v| v.checked_mul(12))
        .filter(|&v| i32::try_from(v).is_ok());
    let n_targets = rows
        .checked_mul(cols)
        .filter(|&v| v > 0 && i32::try_from(v).is_ok());
    let samples_sq = samples.checked_mul(samples).filter(|&v| v > 0);
    if nside == 0
        || order > 15
        || u32::try_from(order)
            .ok()
            .and_then(|v| 1_usize.checked_shl(v))
            != Some(nside)
        || npix.is_none()
        || n_targets.is_none()
        || samples_sq.is_none()
    {
        return Err(PyValueError::new_err("invalid area_remap inputs"));
    }
    let npix = npix.unwrap();
    let n_targets = n_targets.unwrap();
    let samples_sq = samples_sq.unwrap();
    let face_stride = nside * nside;
    let nside_f = nside as f64;

    let result: Result<(Vec<f64>, Vec<i32>, Vec<i32>, Vec<f64>), &'static str> = py.detach(move || {
        let mut sine_edges = Vec::with_capacity(rows + 1);
        for r in 0..=rows {
            let lat = (PI / 2.0) - (r as f64) * (PI / rows as f64);
            sine_edges.push(lat.sin());
        }
        let delta: Vec<f64> = (0..rows).map(|r| sine_edges[r] - sine_edges[r + 1]).collect();
        let offsets: Vec<f64> = (0..samples)
            .map(|s| (s as f64 + 0.5) / samples as f64)
            .collect();
        let dlon = 2.0 * PI / cols as f64;
        // Precompute longitude-dependent HEALPix terms once per sub-column (cols * samples)
        // instead of inside the 2D sample loop (#1546).
        let lon_terms: Vec<(f64, usize, f64, f64)> = (0..cols)
            .flat_map(|c| {
                let cf = c as f64;
                offsets.iter().map(move |&o| {
                    let lon = -PI + (cf + o) * dlon;
                    let tt = lon.rem_euclid(2.0 * PI) / (PI / 2.0);
                    let ntt = (tt.floor() as usize).min(3);
                    let tp = tt - ntt as f64;
                    let t_eq = nside_f * (0.5 + tt);
                    (tt, ntt, tp, t_eq)
                })
            })
            .collect();

        // Compute each latitude row's CSR rows in parallel, tallying unique pixels per target cell
        // directly instead of sorting all samples^2 hits (#1546).
        let row_chunks: Vec<(Vec<i32>, Vec<f64>, Vec<usize>)> = (0..rows)
            .into_par_iter()
            .map(|r| {
                let sample_weight = delta[r] / (2.0 * cols as f64 * samples_sq as f64);
                let z_terms: Vec<(f64, bool, f64)> = offsets
                    .iter()
                    .map(|&o| {
                        let z = sine_edges[r] - delta[r] * o;
                        let za = z.abs();
                        if za <= 2.0 / 3.0 {
                            (z, true, nside_f * z * 0.75)
                        } else {
                            (z, false, nside_f * (3.0 * (1.0 - za)).sqrt())
                        }
                    })
                    .collect();
                let mut counts: Vec<(usize, u32)> = Vec::with_capacity(16);
                let mut r_indices = Vec::with_capacity(cols * 4);
                let mut r_data = Vec::with_capacity(cols * 4);
                let mut r_nnz = Vec::with_capacity(cols);
                for c in 0..cols {
                    let lon_slice = &lon_terms[c * samples..(c + 1) * samples];
                    counts.clear();
                    for &(z, is_eq, z_term) in &z_terms {
                        for &(tt, ntt, tp, t_eq) in lon_slice {
                            let pix = ang2pix_precomputed(
                                nside, face_stride, nside_f, tt, ntt, tp, t_eq, z, is_eq, z_term,
                            );
                            if let Some(entry) = counts.iter_mut().find(|(p, _)| *p == pix) {
                                entry.1 += 1;
                            } else {
                                counts.push((pix, 1));
                            }
                        }
                    }
                    counts.sort_unstable_by_key(|&(pix, _)| pix);
                    for &(pix, cnt) in &counts {
                        r_indices.push(pix as i32);
                        r_data.push(cnt as f64 * sample_weight);
                    }
                    r_nnz.push(counts.len());
                }
                (r_indices, r_data, r_nnz)
            })
            .collect();

        let total_nnz: usize = row_chunks.iter().map(|(idx, _, _)| idx.len()).sum();
        if i32::try_from(total_nnz).is_err() {
            return Err("area_remap CSR exceeds i32 index capacity");
        }
        let mut indptr = Vec::with_capacity(n_targets + 1);
        let mut indices = Vec::with_capacity(total_nnz);
        let mut data = Vec::with_capacity(total_nnz);
        let mut shares = vec![0.0_f64; npix];
        indptr.push(0_i32);
        let mut cursor = 0_i32;
        for (r_indices, r_data, r_nnz) in row_chunks {
            for (&col, &val) in r_indices.iter().zip(r_data.iter()) {
                shares[col as usize] += val;
            }
            indices.extend_from_slice(&r_indices);
            data.extend_from_slice(&r_data);
            for nnz in r_nnz {
                cursor += nnz as i32;
                indptr.push(cursor);
            }
        }
        if shares.iter().any(|&s| s == 0.0) {
            return Err("Increase overlap sampling so every HEALPix cell is covered");
        }
        let npix_f = npix as f64;
        for (val, &col) in data.iter_mut().zip(indices.iter()) {
            *val /= shares[col as usize] * npix_f;
        }
        let mut target_fraction = Vec::with_capacity(n_targets);
        let denom = 2.0 * cols as f64;
        for &d in &delta {
            let frac = d / denom;
            target_fraction.extend(std::iter::repeat_n(frac, cols));
        }
        Ok((data, indices, indptr, target_fraction))
    });

    let (data, indices, indptr, target_fraction) =
        result.map_err(PyValueError::new_err)?;
    Ok((
        PyArray1::from_vec(py, data),
        PyArray1::from_vec(py, indices),
        PyArray1::from_vec(py, indptr),
        PyArray1::from_vec(py, target_fraction),
    ))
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
    op: &str,
    field: PyReadonlyArray1<'py, f32>,
    second: PyReadonlyArray1<'py, f32>,
    neighbours: PyReadonlyArray2<'py, i64>,
    valid: PyReadonlyArray2<'py, bool>,
    dx: PyReadonlyArray2<'py, f32>,
    dy: PyReadonlyArray2<'py, f32>,
    inv: PyReadonlyArray3<'py, f32>,
    weight: f64,
) -> PyResult<Bound<'py, PyArray1<f64>>> {
    let op = StencilOp::try_from(op)?;
    if op == StencilOp::Gradient {
        return Err(PyValueError::new_err(
            "use cfd_gradient_rs for float32 gradient",
        ));
    }
    let n = field.len();
    let ns = neighbours.shape();
    if second.len() != n
        || ns[0] != n
        || valid.shape() != ns
        || dx.shape() != ns
        || dy.shape() != ns
        || inv.shape() != [n, 2, 2]
    {
        return Err(PyValueError::new_err("invalid HEALPix stencil inputs"));
    }
    let st = StencilRef {
        width: ns[1],
        nb: neighbours.as_slice()?,
        valid: valid.as_slice()?,
        dx: dx.as_slice()?,
        dy: dy.as_slice()?,
        inv: inv.as_slice()?,
    };
    if st
        .nb
        .iter()
        .zip(st.valid)
        .any(|(&j, &ok)| ok && (j < 0 || j as usize >= n))
    {
        return Err(PyValueError::new_err("invalid HEALPix neighbour"));
    }
    let f = field.as_slice()?;
    let second = second.as_slice()?;
    if op == StencilOp::Divergence {
        return Ok(PyArray1::from_vec(py, st.divergence(f, second)));
    }
    let mut out = vec![0.0; n];
    if op == StencilOp::Noise {
        for i in 0..n {
            let (mut total, mut count) = (0.0, 0_usize);
            for k in 0..st.width {
                let t = i * st.width + k;
                if st.valid[t] {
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
                if st.valid[t] {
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
                if st.valid[t] {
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

#[pyfunction]
#[allow(clippy::too_many_arguments)]
pub fn cfd_stencil_f64_rs<'py>(
    py: Python<'py>,
    op: &str,
    field: PyReadonlyArray1<'py, f64>,
    second: PyReadonlyArray1<'py, f64>,
    neighbours: PyReadonlyArray2<'py, i64>,
    valid: PyReadonlyArray2<'py, bool>,
    dx: PyReadonlyArray2<'py, f32>,
    dy: PyReadonlyArray2<'py, f32>,
    inv: PyReadonlyArray3<'py, f32>,
    weight: f64,
) -> PyResult<(Bound<'py, PyArray1<f64>>, Bound<'py, PyArray1<f64>>)> {
    let op = StencilOp::try_from(op)?;
    let n = field.len();
    let ns = neighbours.shape();
    if second.len() != n
        || ns[0] != n
        || valid.shape() != ns
        || dx.shape() != ns
        || dy.shape() != ns
        || inv.shape() != [n, 2, 2]
    {
        return Err(PyValueError::new_err("invalid HEALPix stencil inputs"));
    }
    let st = StencilRef {
        width: ns[1],
        nb: neighbours.as_slice()?,
        valid: valid.as_slice()?,
        dx: dx.as_slice()?,
        dy: dy.as_slice()?,
        inv: inv.as_slice()?,
    };
    if st
        .nb
        .iter()
        .zip(st.valid)
        .any(|(&j, &ok)| ok && (j < 0 || j as usize >= n))
    {
        return Err(PyValueError::new_err("invalid HEALPix neighbour"));
    }
    let f = field.as_slice()?;
    let second = second.as_slice()?;
    let gradient = |input: &[f64]| {
        crate::climate_wind::least_squares_gradient(
            input, st.width, st.nb, st.valid, st.dx, st.dy, st.inv,
        )
    };
    if op == StencilOp::Gradient {
        let (gx, gy) = gradient(f);
        return Ok((PyArray1::from_vec(py, gx), PyArray1::from_vec(py, gy)));
    }
    let mut out = vec![0.0; n];
    if op == StencilOp::Noise {
        for i in 0..n {
            let (mut total, mut count) = (0.0, 0_usize);
            for k in 0..st.width {
                let t = i * st.width + k;
                if st.valid[t] {
                    total += f[st.nb[t] as usize];
                    count += 1;
                }
            }
            out[i] = f[i] + weight * (total / count.max(1) as f64 - f[i]);
        }
    } else {
        let gradients = (op == StencilOp::Laplacian).then(|| gradient(f));
        let (a, b): (&[f64], &[f64]) = match &gradients {
            Some((a, b)) => (a, b),
            None => (f, second),
        };
        for i in 0..n {
            let (mut ax, mut ay, mut bx, mut by) = (0.0, 0.0, 0.0, 0.0);
            for k in 0..st.width {
                let t = i * st.width + k;
                if st.valid[t] {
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
    Ok((
        PyArray1::from_vec(py, out),
        PyArray1::from_vec(py, Vec::new()),
    ))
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

#[cfg(test)]
mod wind_tests {
    use super::wind_target;

    #[test]
    fn trades_and_westerlies_reverse_with_rotation_at_fixed_speed() {
        for (lat, speed, eastward) in [(15.0_f64, 6.7, false), (45., 8.9, true), (75., 6.6, false)] {
            let f = 2. * 7.292e-5 * lat.to_radians().sin();
            let (u, v) = wind_target(lat, f);
            assert_eq!(u > 0., eastward);
            assert!((u.hypot(v) - speed).abs() < 1e-12);
            assert_eq!(wind_target(lat, -f), (-u, v));
            assert_eq!(wind_target(-lat, -f), (u, -v));
        }
    }
}
