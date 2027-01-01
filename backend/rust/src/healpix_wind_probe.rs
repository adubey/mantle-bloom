//! Native kernels for the standalone HEALPix G1 diagnostic (#1085).
use numpy::{PyArray1, PyReadonlyArray1};
use crate::generated_constants::EARTH_OMEGA_WIND_RAD_S;
use pyo3::prelude::*;
use rayon::prelude::*;

fn gaussian(x: f64, c: f64, w: f64) -> f64 {
    (-0.5 * ((x - c) / w).powi(2)).exp()
}
fn pair(x: f64, c: f64, w: f64) -> f64 {
    gaussian(x, c, w) + gaussian(x, -c, w)
}

#[pyfunction]
pub fn healpix_probe_pressure<'py>(
    py: Python<'py>,
    thermal_basis: PyReadonlyArray1<'py, f64>,
    z: PyReadonlyArray1<'py, f64>,
    declination: f64,
) -> PyResult<Bound<'py, PyArray1<f64>>> {
    let thermal_basis = thermal_basis.as_slice()?;
    let z = z.as_slice()?;
    if thermal_basis.len() != z.len() {
        return Err(pyo3::exceptions::PyValueError::new_err("shape mismatch"));
    }
    let p = py.detach(|| {
        thermal_basis
            .par_iter()
            .zip(z.par_iter())
            .map(|(&basis, &z)| {
                let thermal = 200.0 * declination.sin() * basis;
                101300.0 - 468.75 * gaussian(z, (0.25 * declination).sin(), 0.24)
                    + 975.0 * pair(z, 30.0_f64.to_radians().sin(), 0.18)
                    - 656.25 * pair(z, 60.0_f64.to_radians().sin(), 0.12)
                    + 187.5 * pair(z, 88.0_f64.to_radians().sin(), 0.04)
                    - 100.0 * thermal
            })
            .collect::<Vec<_>>()
    });
    Ok(PyArray1::from_vec(py, p))
}

#[pyfunction]
pub fn healpix_probe_balance<'py>(
    py: Python<'py>,
    px: PyReadonlyArray1<'py, f64>,
    pygrad: PyReadonlyArray1<'py, f64>,
    z: PyReadonlyArray1<'py, f64>,
    cd: PyReadonlyArray1<'py, f64>,
    rot_c: PyReadonlyArray1<'py, f64>,
    rot_s: PyReadonlyArray1<'py, f64>,
    eddy: PyReadonlyArray1<'py, f64>,
    relief: PyReadonlyArray1<'py, f64>,
    terrain_x: PyReadonlyArray1<'py, f64>,
    terrain_y: PyReadonlyArray1<'py, f64>,
) -> PyResult<(
    Bound<'py, PyArray1<f64>>,
    Bound<'py, PyArray1<f64>>,
    Bound<'py, PyArray1<f64>>,
    f64,
)> {
    let px = px.as_slice()?;
    let pygrad = pygrad.as_slice()?;
    let z = z.as_slice()?;
    let cd = cd.as_slice()?;
    let rot_c = rot_c.as_slice()?;
    let rot_s = rot_s.as_slice()?;
    let eddy = eddy.as_slice()?;
    let relief = relief.as_slice()?;
    let terrain_x = terrain_x.as_slice()?;
    let terrain_y = terrain_y.as_slice()?;
    let n = px.len();
    if [
        pygrad.len(),
        z.len(),
        cd.len(),
        rot_c.len(),
        rot_s.len(),
        eddy.len(),
        relief.len(),
        terrain_x.len(),
        terrain_y.len(),
    ]
    .iter()
    .any(|&m| m != n)
    {
        return Err(pyo3::exceptions::PyValueError::new_err("shape mismatch"));
    }
    let mut out = vec![(0.0, 0.0, 0.0, 0.0); n];
    py.detach(|| {
        out.par_iter_mut().enumerate().for_each(|(i, out)| {
            // Standalone Earth G1 diagnostic; fixed Earth omega (RFC 0025 §7).
            let f = 2.0 * EARTH_OMEGA_WIND_RAD_S * z[i];
            let force = px[i].hypot(pygrad[i]) / 1.2;
            let mut speed = force / f.hypot(2e-5);
            for _ in 0..7 {
                let drag = 2e-5 + cd[i] * speed / 1000.0;
                let norm = f.hypot(drag);
                speed = (speed
                    - (speed * norm - force) / (norm + speed * drag * cd[i] / 1000.0 / norm))
                    .max(0.0);
            }
            let drag = 2e-5 + cd[i] * speed / 1000.0;
            let norm = f.hypot(drag);
            let residual = (speed * norm - force).abs() / force.max(1e-12);
            let den = 1.2 * (f * f + drag * drag);
            let mut u = -(drag * px[i] + f * pygrad[i]) / den;
            let mut v = -(drag * pygrad[i] - f * px[i]) / den;
            let slope = terrain_x[i].hypot(terrain_y[i]);
            if slope > 1e-12 {
                let nx = terrain_x[i] / slope;
                let ny = terrain_y[i] / slope;
                let into = u * nx + v * ny;
                let blocked = (1.0 - speed / (0.01 * relief[i].max(50.0))).clamp(0.0, 1.0);
                if into > 0.0 {
                    let reduction = 0.85 * blocked * into;
                    u -= reduction * nx;
                    v -= reduction * ny;
                }
            }
            *out = (
                u * rot_c[i] + v * rot_s[i],
                -u * rot_s[i] + v * rot_c[i],
                u.hypot(v).hypot(eddy[i]),
                residual,
            );
        })
    });
    let maxres = out.iter().map(|x| x.3).fold(0.0_f64, f64::max);
    let mut u = Vec::with_capacity(n);
    let mut v = Vec::with_capacity(n);
    let mut e = Vec::with_capacity(n);
    for a in out {
        u.push(a.0);
        v.push(a.1);
        e.push(a.2);
    }
    Ok((
        PyArray1::from_vec(py, u),
        PyArray1::from_vec(py, v),
        PyArray1::from_vec(py, e),
        maxres,
    ))
}
