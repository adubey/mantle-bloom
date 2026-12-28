mod cfd;
mod climate;
mod climate_wind;
mod column_wind;
mod distance;
mod generation;
mod eustasy;
mod faults;
mod flow_arrows;
mod graph;
mod healpix_face_wind;
mod healpix_wind_probe;
mod hydrology;
mod ice_step;
mod lakes;
mod lfpm;
mod ocean;
mod plastic;
mod plate_partition;
mod range;
mod range_glacier;
mod render;
mod spatial;
mod tectonics;

use pyo3::prelude::*;

#[pyfunction]
fn simulation_pool_threads() -> usize {
    rayon::current_num_threads()
}

#[pymodule]
fn mantle_bloom_rust(m: &Bound<'_, PyModule>) -> PyResult<()> {
    // Bump alongside app/_native.py for incompatible signature changes (#1354).
    m.add("API_VERSION", 5)?;
    m.add_function(wrap_pyfunction!(simulation_pool_threads, m)?)?;
    m.add_function(wrap_pyfunction!(lfpm::solve_lfpm_rs, m)?)?;
    m.add_class::<ocean::OceanSolver>()?;
    m.add_function(wrap_pyfunction!(ocean::ocean_backend_name, m)?)?;
    m.add_function(wrap_pyfunction!(range::range_surface_step_rs, m)?)?;
    m.add_function(wrap_pyfunction!(range_glacier::range_glacier_sia_step_rs, m)?)?;
    m.add_function(wrap_pyfunction!(climate_wind::solve_seasonal_winds_rs, m)?)?;
    m.add_function(wrap_pyfunction!(healpix_face_wind::project_face_wind_rs, m)?)?;
    m.add_function(wrap_pyfunction!(healpix_wind_probe::healpix_probe_pressure, m)?)?;
    m.add_function(wrap_pyfunction!(healpix_wind_probe::healpix_probe_balance, m)?)?;
    m.add_function(wrap_pyfunction!(cfd::cfd_gradient_rs, m)?)?;
    m.add_class::<cfd::AtmosphereContext>()?;
    m.add_function(wrap_pyfunction!(cfd::healpix_ang2pix_rs, m)?)?;
    m.add_function(wrap_pyfunction!(cfd::cfd_advect_rs, m)?)?;
    m.add_function(wrap_pyfunction!(cfd::cfd_stencil_rs, m)?)?;
    m.add_function(wrap_pyfunction!(cfd::cfd_stencil_f64_rs, m)?)?;
    m.add_function(wrap_pyfunction!(cfd::cfd_advect_f64_rs, m)?)?;
    m.add_function(wrap_pyfunction!(flow_arrows::stamp_flow_distance_rs, m)?)?;
    m.add_function(wrap_pyfunction!(flow_arrows::trace_flow_rs, m)?)?;
    m.add_function(wrap_pyfunction!(flow_arrows::off_water_count_rs, m)?)?;
    m.add_function(wrap_pyfunction!(flow_arrows::lookup_flow_distance_rs, m)?)?;
    m.add_function(wrap_pyfunction!(faults::nearest_trace_rs, m)?)?;
    m.add_function(wrap_pyfunction!(faults::boundary_strands_rs, m)?)?;
    m.add_function(wrap_pyfunction!(faults::resample_boundary_rs, m)?)?;
    m.add_function(wrap_pyfunction!(faults::boundary_regime_rs, m)?)?;
    m.add_function(wrap_pyfunction!(faults::moment_magnitude_rs, m)?)?;
    m.add_function(wrap_pyfunction!(faults::quake_magnitude_rs, m)?)?;
    m.add_function(wrap_pyfunction!(faults::unloading_stress_rs, m)?)?;
    m.add_function(wrap_pyfunction!(faults::boundary_runs_rs, m)?)?;
    m.add_function(wrap_pyfunction!(faults::relief_transfer_rs, m)?)?;
    m.add_function(wrap_pyfunction!(faults::relief_contrib_rs, m)?)?;
    m.add_function(wrap_pyfunction!(faults::foreign_nearest_rs, m)?)?;
    m.add_function(wrap_pyfunction!(faults::influence_rs, m)?)?;
    m.add_function(wrap_pyfunction!(faults::shear_backtrace_rs, m)?)?;
    m.add_class::<graph::MarchGraph>()?;
    m.add_class::<spatial::KdIndex>()?;
    m.add("SUPPORTS_SPLIT_ICE_CONTRAST", true)?;
    m.add_function(wrap_pyfunction!(ice_step::step_ice, m)?)?;
    m.add_function(wrap_pyfunction!(eustasy::seeded_flood_levels, m)?)?;
    m.add_function(wrap_pyfunction!(eustasy::solve_sea_level_connected, m)?)?;
    m.add_function(wrap_pyfunction!(eustasy::below_sea_components, m)?)?;
    m.add_function(wrap_pyfunction!(eustasy::seeded_connected_mask, m)?)?;
    m.add_function(wrap_pyfunction!(eustasy::flood_adjacency, m)?)?;
    m.add_function(wrap_pyfunction!(eustasy::connected_ocean_mask, m)?)?;
    m.add_function(wrap_pyfunction!(column_wind::project_column_winds_rs, m)?)?;
    m.add_function(wrap_pyfunction!(climate::march_substep_prep, m)?)?;
    m.add_function(wrap_pyfunction!(climate::apply_march_abrasion, m)?)?;
    m.add_function(wrap_pyfunction!(render::render_pool_threads, m)?)?;
    m.add_function(wrap_pyfunction!(render::grid_edt, m)?)?;
    m.add_function(wrap_pyfunction!(render::smooth_biome_field_blend_rs, m)?)?;
    m.add_function(wrap_pyfunction!(render::biome_relative_shade_factor_rs, m)?)?;
    m.add_function(wrap_pyfunction!(render::fill_rects_rs, m)?)?;
    m.add_function(wrap_pyfunction!(render::spill_path_rs, m)?)?;
    m.add_function(wrap_pyfunction!(render::render_biome_or_combined, m)?)?;
    m.add_function(wrap_pyfunction!(render::render_elevation, m)?)?;
    m.add_function(wrap_pyfunction!(render::render_constants_rs, m)?)?;
    m.add_function(wrap_pyfunction!(lakes::lake_components_rs, m)?)?;
    m.add_function(wrap_pyfunction!(lakes::catchment_roots_rs, m)?)?;
    m.add_function(wrap_pyfunction!(lakes::lake_hierarchy_events_rs, m)?)?;
    m.add_function(wrap_pyfunction!(lakes::integrate_body_volume_rs, m)?)?;
    m.add_function(wrap_pyfunction!(hydrology::flow_direction_rs, m)?)?;
    m.add_function(wrap_pyfunction!(hydrology::route_downstream_rs, m)?)?;
    m.add_function(wrap_pyfunction!(hydrology::routing_order_rs, m)?)?;
    m.add_function(wrap_pyfunction!(hydrology::sweep_river_reaches_rs, m)?)?;
    m.add_function(wrap_pyfunction!(generation::priority_flood_rs, m)?)?;
    m.add_function(wrap_pyfunction!(generation::nearest_distance_rs, m)?)?;
    m.add_function(wrap_pyfunction!(generation::nearest_seed_labels_rs, m)?)?;
    m.add_function(wrap_pyfunction!(generation::label_component_count_rs, m)?)?;
    m.add_function(wrap_pyfunction!(tectonics::magma_destination_pairs_rs, m)?)?;
    m.add_function(wrap_pyfunction!(tectonics::boundary_nearest_lists_rs, m)?)?;
    m.add_function(wrap_pyfunction!(tectonics::collision_front_labels_rs, m)?)?;
    m.add_function(wrap_pyfunction!(tectonics::gap_contains_rs, m)?)?;
    m.add_function(wrap_pyfunction!(tectonics::magma_allocate_rs, m)?)?;
    m.add_function(wrap_pyfunction!(plate_partition::refine_boundaries_rs, m)?)?;
    Ok(())
}
