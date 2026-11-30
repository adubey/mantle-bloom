//! Apply precomputed HEALPix face-normal projection weights (#1088).
use numpy::{PyArray1, PyReadonlyArray1, PyReadonlyArray2};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

#[pyfunction]
pub fn project_face_wind_rs<'py>(
    py: Python<'py>,
    pairs: PyReadonlyArray2<'py, i64>,
    coefficients: PyReadonlyArray2<'py, f64>,
    east: PyReadonlyArray1<'py, f64>,
    north: PyReadonlyArray1<'py, f64>,
) -> PyResult<Bound<'py, PyArray1<f64>>> {
    let (pairs, weights) = (pairs.as_array(), coefficients.as_array());
    let (east, north) = (east.as_slice()?, north.as_slice()?);
    if east.len() != north.len()
        || pairs.ncols() == 0
        || weights.dim() != (pairs.nrows(), 2 * pairs.ncols())
        || !east.iter().chain(north).all(|x| x.is_finite())
    {
        return Err(PyValueError::new_err("invalid HEALPix face wind inputs"));
    }
    let output: Result<Vec<_>, _> = py.detach(|| {
        pairs
            .rows()
            .into_iter()
            .zip(weights.rows())
            .map(|(edge, w)| {
                let mut velocity = 0.0;
                for (slot, &idx) in edge.iter().enumerate() {
                    let i = idx as usize;
                    if i >= east.len() {
                        return Err("HEALPix face index outside wind field");
                    }
                    velocity += w[2 * slot] * east[i] + w[2 * slot + 1] * north[i];
                }
                if velocity.is_finite() {
                    Ok(velocity)
                } else {
                    Err("nonfinite HEALPix face velocity")
                }
            })
            .collect()
    });
    Ok(PyArray1::from_vec(
        py,
        output.map_err(PyValueError::new_err)?,
    ))
}
