//! Apply precomputed HEALPix face-normal projection weights (#1088).
use numpy::ndarray::ArrayView1;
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
            .map(|(edge, w)| project_face(edge, w, east, north))
            .collect()
    });
    Ok(PyArray1::from_vec(
        py,
        output.map_err(PyValueError::new_err)?,
    ))
}

fn project_face(
    edge: ArrayView1<'_, i64>,
    weights: ArrayView1<'_, f64>,
    east: &[f64],
    north: &[f64],
) -> Result<f64, &'static str> {
    let mut velocity = 0.0;
    for (slot, &idx) in edge.iter().enumerate() {
        let i = idx as usize;
        if i >= east.len() {
            return Err("HEALPix face index outside wind field");
        }
        velocity += weights[2 * slot] * east[i] + weights[2 * slot + 1] * north[i];
    }
    if velocity.is_finite() {
        Ok(velocity)
    } else {
        Err("nonfinite HEALPix face velocity")
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use numpy::ndarray::arr1;

    #[test]
    fn face_projection_combines_both_components_and_reverses_orientation() {
        let cells = arr1(&[2, 0]);
        let weights = arr1(&[0.5, -0.5, 0.25, 0.75]);
        let east = [8.0, 0.0, 6.0];
        let north = [4.0, 0.0, 2.0];
        assert_eq!(
            project_face(cells.view(), weights.view(), &east, &north),
            Ok(7.0)
        );
        assert_eq!(
            project_face(cells.view(), (-weights).view(), &east, &north),
            Ok(-7.0)
        );
    }

    #[test]
    fn face_projection_rejects_invalid_indices_and_nonfinite_velocity() {
        let wet = [1.0];
        let weights = arr1(&[1.0, 1.0]);
        assert!(project_face(arr1(&[-1]).view(), weights.view(), &wet, &wet).is_err());
        assert!(project_face(arr1(&[0]).view(), weights.view(), &[f64::NAN], &wet).is_err());
    }
}
