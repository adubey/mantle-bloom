//! Two-layer atmospheric transport on the HEALPix face graph (#1399).
use numpy::{
    PyArray1, PyReadonlyArray1, PyReadonlyArray2, PyReadwriteArray2, PyUntypedArrayMethods,
};
use pyo3::exceptions::{PyRuntimeError, PyValueError};
use pyo3::prelude::*;

struct Face {
    i: usize,
    j: usize,
    row: usize,
}

fn dot(a: &[f64], b: &[f64]) -> f64 {
    a.iter().zip(b).map(|(x, y)| x * y).sum()
}

fn max_abs(a: &[f64]) -> f64 {
    a.iter().map(|x| x.abs()).fold(0., f64::max)
}

// Jacobi-preconditioned CG on the face Laplacian. Pin the last potential
// to zero to remove the constant null mode without changing any flux.
fn potential(faces: &[Face], mut residual: Vec<f64>) -> PyResult<Vec<f64>> {
    let n = residual.len();
    let mut x = vec![0.; n];
    residual[n - 1] = 0.;
    let norm2 = dot(&residual, &residual);
    if norm2 == 0. {
        return Ok(x);
    }
    let mut degree = vec![0.; n];
    for f in faces {
        degree[f.i] += 1.;
        degree[f.j] += 1.;
    }
    let mut direction = vec![0.; n];
    let mut work = vec![0.; n];
    let mut previous = 1.;
    for _ in 0..6000 {
        for i in 0..n {
            work[i] = residual[i] / degree[i];
        }
        let rho = dot(&residual, &work);
        let beta = rho / previous;
        for i in 0..n {
            direction[i] = work[i] + beta * direction[i];
        }
        work.fill(0.);
        for f in faces {
            let difference = direction[f.i] - direction[f.j];
            work[f.i] += difference;
            work[f.j] -= difference;
        }
        work[n - 1] = 0.;
        let alpha = rho / dot(&direction, &work);
        if !alpha.is_finite() {
            break;
        }
        for i in 0..n {
            x[i] += alpha * direction[i];
            residual[i] -= alpha * work[i];
        }
        if dot(&residual, &residual) <= norm2 * 1e-20 {
            return Ok(x);
        }
        previous = rho;
    }
    Err(PyRuntimeError::new_err(
        "moisture column wind balance did not converge",
    ))
}

fn flux(rates: &[f64], row: usize) -> f64 {
    rates[2 * row] - rates[2 * row + 1]
}

fn set_flux(rates: &mut [f64], row: usize, value: f64) {
    // The symmetric part of each forward/reverse pair is diffusion.
    let diffusion = rates[2 * row].min(rates[2 * row + 1]);
    rates[2 * row] = diffusion + value.max(0.);
    rates[2 * row + 1] = diffusion + (-value).max(0.);
}

fn project(
    n: usize,
    faces: &[Face],
    low: &mut [f64],
    high: &mut [f64],
    ml: f64,
    mh: f64,
) -> PyResult<Vec<f64>> {
    let mut divergence = vec![0.; n];
    for f in faces {
        let flow = ml * flux(low, f.row) + mh * flux(high, f.row);
        divergence[f.i] += flow;
        divergence[f.j] -= flow;
    }
    let scale = max_abs(&divergence).max(1e-30);
    let p = potential(faces, divergence)?;
    let mut upward = vec![0.; n];
    let mut residual = vec![0.; n];
    for f in faces {
        let correction = (p[f.i] - p[f.j]) / (ml + mh);
        let lower = flux(low, f.row) - correction;
        let upper = flux(high, f.row) - correction;
        let flow = ml * lower + mh * upper;
        residual[f.i] += flow;
        residual[f.j] -= flow;
        upward[f.i] -= ml * lower;
        upward[f.j] += ml * lower;
    }
    if residual.iter().any(|v| !v.is_finite()) || max_abs(&residual) / scale >= 1e-8 {
        return Err(PyRuntimeError::new_err(
            "moisture column wind balance residual exceeds tolerance",
        ));
    }
    // Only commit the correction once the complete column balances.
    for f in faces {
        let correction = (p[f.i] - p[f.j]) / (ml + mh);
        set_flux(low, f.row, flux(low, f.row) - correction);
        set_flux(high, f.row, flux(high, f.row) - correction);
    }
    Ok(upward)
}

/// Correct advective rates in place. Diffusion-only faces stay untouched.
#[pyfunction]
pub fn project_column_winds_rs<'py>(
    py: Python<'py>,
    n: usize,
    pairs: PyReadonlyArray2<'py, i64>,
    indices: PyReadonlyArray1<'py, i64>,
    mut low: PyReadwriteArray2<'py, f64>,
    mut high: PyReadwriteArray2<'py, f64>,
    ml: f64,
    mh: f64,
) -> PyResult<Bound<'py, PyArray1<f64>>> {
    let shape = pairs.shape();
    if n == 0
        || n > shape[0].saturating_mul(2)
        || shape[1] != 2
        || low.shape() != shape
        || high.shape() != shape
        || !(ml > 0. && mh > 0. && (ml + mh).is_finite())
        || !pairs.is_c_contiguous()
        || !low.is_c_contiguous()
        || !high.is_c_contiguous()
    {
        return Err(PyValueError::new_err(
            "invalid column wind arrays or air masses",
        ));
    }
    let pairs = pairs.as_slice()?;
    let low = low.as_slice_mut()?;
    let high = high.as_slice_mut()?;
    let mut faces = Vec::with_capacity(indices.len());
    let mut used = vec![false; shape[0]];
    for &index in indices.as_slice()? {
        let row = index as usize;
        if row >= used.len() || used[row] {
            return Err(PyValueError::new_err("invalid column wind face index"));
        }
        used[row] = true;
        let i = pairs[2 * row] as usize;
        let j = pairs[2 * row + 1] as usize;
        if i >= n || j >= n || i == j {
            return Err(PyValueError::new_err("invalid column wind cell index"));
        }
        faces.push(Face { i, j, row });
    }
    let upward = py.detach(|| project(n, &faces, low, high, ml, mh))?;
    Ok(PyArray1::from_vec(py, upward))
}
