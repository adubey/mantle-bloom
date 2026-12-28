//! Inspect the shared Rayon pool initialized from the startup environment (#1409).

use pyo3::prelude::*;

#[pyfunction]
pub fn simulation_pool_threads() -> usize {
    rayon::current_num_threads()
}
