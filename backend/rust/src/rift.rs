//! The rift pass's sweep of straight cuts across a plate (#1419): one sort per pull direction serves both the
//! stress fit (`rift_strength.cut_tensor`) and the section pull (`rift_lines.section_profile`).

use numpy::ndarray::Array2;
use numpy::{IntoPyArray, PyArray2, PyReadonlyArray1, PyReadonlyArray2, PyUntypedArrayMethods};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use rayon::prelude::*;

/// One direction's columns, in the cells' own order.
struct Cut {
    beyond: Vec<f64>,
    far_area: Vec<f64>,
    resultant: Vec<f64>,
}

/// Accumulates in the same order as the NumPy it replaced (cumulative sums over a stable sort), so the two agree
/// to the bit. `spacing` of `None` skips the width resultants.
fn sweep_direction(position: &[f64], push: &[f64], areas: &[f64], spacing: Option<f64>) -> Cut {
    let n = position.len();
    // Ties in position keep index order, as a stable argsort does.
    let mut order: Vec<(f64, u32)> = position.iter().copied().zip(0..n as u32).collect();
    order.sort_unstable_by(|a, b| a.0.partial_cmp(&b.0).unwrap_or_else(|| a.0.total_cmp(&b.0)).then(a.1.cmp(&b.1)));

    let mut beyond = vec![0.0; n];
    let mut far_area = vec![0.0; n];
    let (mut pushed, mut area) = (0.0, 0.0);
    for (rank, &(_, i)) in order.iter().enumerate().rev() {
        let i = i as usize;
        // The first term is taken as it is, not added to zero, which would turn -0.0 into 0.0.
        if rank == n - 1 {
            (pushed, area) = (push[i], areas[i]);
        } else {
            pushed += push[i];
            area += areas[i];
        }
        beyond[i] = pushed - 0.5 * push[i];
        far_area[i] = area - 0.5 * areas[i];
    }

    let mut resultant = Vec::new();
    if let Some(spacing) = spacing {
        let mut cumulative = Vec::with_capacity(n + 1);
        cumulative.push(0.0);
        let mut total = 0.0;
        for &(_, i) in &order {
            total += areas[i as usize];
            cumulative.push(total);
        }
        resultant = vec![0.0; n];
        // Both window edges only move forward as the cells are visited in position order.
        let (mut lower, mut upper) = (0, 0);
        for &(at, i) in &order {
            let (low, high) = (at - 0.5 * spacing, at + 0.5 * spacing);
            while lower < n && order[lower].0 < low {
                lower += 1;
            }
            while upper < n && order[upper].0 <= high {
                upper += 1;
            }
            let width = ((cumulative[upper] - cumulative[lower]) / spacing).max(spacing);
            resultant[i as usize] = beyond[i as usize] / width;
        }
    }
    Cut { beyond, far_area, resultant }
}

fn columns<'py>(py: Python<'py>, cuts: &[Cut], n: usize, pick: fn(&Cut) -> &[f64]) -> Bound<'py, PyArray2<f64>> {
    Array2::from_shape_fn((n, cuts.len()), |(i, d)| pick(&cuts[d])[i]).into_pyarray(py)
}

type Sweep<'py> = (Bound<'py, PyArray2<f64>>, Bound<'py, PyArray2<f64>>, Option<Bound<'py, PyArray2<f64>>>);

/// `position` and `push` are (directions, cells). Returns (cells, directions) arrays: the pull beyond each cell's
/// cut, the area beyond it, and (with a `spacing_m`) the pull over the plate's width there.
#[pyfunction]
#[pyo3(signature = (position, push, areas, spacing_m=None))]
pub fn rift_cut_sweep_rs<'py>(
    py: Python<'py>,
    position: PyReadonlyArray2<'py, f64>,
    push: PyReadonlyArray2<'py, f64>,
    areas: PyReadonlyArray1<'py, f64>,
    spacing_m: Option<f64>,
) -> PyResult<Sweep<'py>> {
    let (directions, n) = (position.shape()[0], position.shape()[1]);
    // Rows are sliced out of the flat buffer below, so a Fortran-ordered array would mix directions.
    if push.shape() != position.shape() || !position.is_c_contiguous() || !push.is_c_contiguous() {
        return Err(PyValueError::new_err("position and push must be C-ordered (directions, cells) arrays of one shape"));
    }
    let (position, push, areas) = (position.as_slice()?, push.as_slice()?, areas.as_slice()?);
    if areas.len() != n || n > u32::MAX as usize {
        return Err(PyValueError::new_err("areas must hold one value per cell"));
    }
    if spacing_m.is_some_and(|spacing| !(spacing > 0.0)) {
        return Err(PyValueError::new_err("spacing_m must be positive"));
    }
    let cuts: Vec<Cut> = py.detach(|| {
        (0..directions)
            .into_par_iter()
            .map(|d| sweep_direction(&position[d * n..(d + 1) * n], &push[d * n..(d + 1) * n], areas, spacing_m))
            .collect()
    });
    Ok((
        columns(py, &cuts, n, |c| &c.beyond),
        columns(py, &cuts, n, |c| &c.far_area),
        spacing_m.map(|_| columns(py, &cuts, n, |c| &c.resultant)),
    ))
}
