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
        || pairs.ncols() != 2
        || weights.dim() != (pairs.nrows(), 4)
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
                let (i, j) = (edge[0] as usize, edge[1] as usize);
                if i >= east.len() || j >= east.len() {
                    return Err("HEALPix face index outside wind field");
                }
                let velocity = w[0] * east[i] + w[1] * north[i] + w[2] * east[j] + w[3] * north[j];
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
