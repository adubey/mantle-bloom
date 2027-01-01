//! Conservative finite-volume HEALPix C-grid ocean solver (#234).
//!
//! Scalar fields (`eta`, `sst`, `depth`) live at wet HEALPix cell centers while
//! normal velocity `u_n` lives on unique wet-wet cell faces. Land-facing edges are
//! excluded from the active face list so normal flux across coastlines is identically zero.
//!
//! Momentum uses explicit pressure gradient + wind stress + energy-conserving
//! skew-symmetric Coriolis + longitudinal C-grid viscous filter, integrated with
//! 3-stage SSP-RK3 followed by semi-implicit linear/quadratic bottom drag.
//! Continuity conserves mass to floating-point rounding over closed basins.
//! Mixed-layer SST advection uses advective-form donor-cell updates (preserving
//! uniform `T` and the discrete maximum principle; identical to conservative flux
//! form when `div(u_s) == 0`) with semi-implicit relaxation and upwelling.

use crate::generated_constants::{EARTH_GRAVITY_M_S2, OCEAN_AIR_DENSITY_KG_M3};
use numpy::{PyArray1, PyReadonlyArray1, PyReadonlyArray2};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

/// Physical configuration passed from Python (RFC 0025 planet-parameter ready).
#[derive(Clone, Debug)]
struct OceanConfig {
    gravity_m_s2: f64,
    rho_water_kg_m3: f64,
    rho_air_kg_m3: f64,
    drag_coeff_air: f64,
    bottom_drag_linear_s: f64,
    bottom_drag_quad: f64,
    viscosity_m2_s: f64,
    diffusivity_sst_m2_s: f64,
    mixed_layer_depth_m: f64,
    sst_relax_timescale_s: f64,
    upwelling_coeff: f64,
    ekman_surface_coeff: f64,
    advect_sst: bool,
    tidal_diffusivity_m2_s: f64, // additional diapycnal diffusivity (#1288); 0 = off
}

/// Fraction of a cell's contrast with its tidal source removed in one SST substep of length
/// `dt_s`: `1 - exp(-kappa dt / h^2)`, exact for a fixed source (#1288).
fn tidal_exchange_weight(diffusivity_m2_s: f64, thickness_m: f64, dt_s: f64) -> f64 {
    -(-diffusivity_m2_s * dt_s / (thickness_m * thickness_m)).exp_m1()
}

/// Temperature the tidal exchange draws toward. Never warmer than the cell's equilibrium SST,
/// so tides cannot heat a frozen sea from a deep floor held at -1.8 C (#1288).
fn tidal_source_c(deep_temp_c: f64, sst_eq_c: f64) -> f64 {
    deep_temp_c.min(sst_eq_c)
}

/// Precomputed 2x2 symmetric normal-equation inverse for reconstructing a 3D tangent
/// vector at each wet cell center from its incident wet-wet face normals.
#[derive(Clone, Copy, Default)]
struct CellRecon {
    inv_ee: f64,
    inv_en: f64,
    inv_nn: f64,
}

/// Conservative C-grid ocean solver living in Rust (default implementation for #234).
#[pyclass]
pub struct OceanSolver {
    n_wet: usize,
    n_faces: usize,
    config: OceanConfig,

    // Cell geometry & static properties (length n_wet)
    area_m2: Vec<f64>,
    recon: Vec<CellRecon>,

    // Wet-wet face topology & geometry (length n_faces)
    cell_i: Vec<usize>,
    cell_j: Vec<usize>,
    length_m: Vec<f64>,
    distance_m: Vec<f64>,
    h_face_m: Vec<f64>,
    f_face: Vec<f64>,

    // Precomputed face-centered projections of cell tangent basis for Coriolis & reconstruction
    face_dot_ni_east: Vec<f64>,
    face_dot_ni_north: Vec<f64>,
    face_dot_nj_east: Vec<f64>,
    face_dot_nj_north: Vec<f64>,

    // Precomputed energy-conserving skew-symmetric sparse Coriolis operator (CSR).
    // Satisfies sum_e w_e * u_n[e] * (C u_n)[e] == 0 identically on any coastline geometry.
    cor_offsets: Vec<usize>,
    cor_col: Vec<usize>,
    cor_val: Vec<f64>,

    // Prognostic state
    eta_m: Vec<f64>,
    u_n: Vec<f64>,
    sst_c: Vec<f64>,

    // Forcing fields
    tau_n: Vec<f64>,
    sst_eq_c: Vec<f64>,
    deep_temp_cell_c: Vec<f64>,

    // Tidal exchange (#1288): which cells have a represented layer below the mixed layer, and
    // the signed heat each has passed to the deep water [K m^3]. Empty when inactive.
    tidal_eligible: Vec<bool>,
    tidal_exchange_k_m3: Vec<f64>,

    // Scratch buffers (no allocations inside stepping loop)
    u_east: Vec<f64>,
    u_north: Vec<f64>,
    u_n_0: Vec<f64>,
    eta_0: Vec<f64>,
    u_n_rhs: Vec<f64>,
    eta_rhs: Vec<f64>,
    rhs_e: Vec<f64>,
    rhs_n: Vec<f64>,
    div_s: Vec<f64>,
    flux_t: Vec<f64>,
    lap_u: Vec<f64>,
    lap_t: Vec<f64>,
    upwelling_m_s: Vec<f64>,
    u_n_ekman: Vec<f64>,
    total_time_s: f64,
}

#[inline]
fn dot3(a: [f64; 3], b: [f64; 3]) -> f64 {
    a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
}

#[inline]
fn cross3(a: [f64; 3], b: [f64; 3]) -> [f64; 3] {
    [
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    ]
}

#[inline]
fn norm3(a: [f64; 3]) -> f64 {
    dot3(a, a).sqrt()
}

#[inline]
fn unit3(a: [f64; 3]) -> [f64; 3] {
    let n = norm3(a);
    if n > 0.0 {
        [a[0] / n, a[1] / n, a[2] / n]
    } else {
        [0.0, 0.0, 0.0]
    }
}

fn read_vec3<'py>(arr: PyReadonlyArray2<'py, f64>, expected_rows: usize, name: &str) -> PyResult<Vec<[f64; 3]>> {
    let a = arr.as_array();
    if a.nrows() != expected_rows || a.ncols() != 3 {
        return Err(PyValueError::new_err(format!(
            "{name} must have shape ({expected_rows}, 3), got ({}, {})",
            a.nrows(),
            a.ncols()
        )));
    }
    let mut out = Vec::with_capacity(expected_rows);
    for r in 0..expected_rows {
        let v = [a[[r, 0]], a[[r, 1]], a[[r, 2]]];
        if !v[0].is_finite() || !v[1].is_finite() || !v[2].is_finite() {
            return Err(PyValueError::new_err(format!("{name} contains non-finite values")));
        }
        out.push(v);
    }
    Ok(out)
}

#[pymethods]
impl OceanSolver {
    #[new]
    #[allow(clippy::too_many_arguments)]
    #[pyo3(signature = (
        area_m2,
        depth_m,
        f_cell,
        east_xyz,
        north_xyz,
        cell_i,
        cell_j,
        length_m,
        distance_m,
        normal_xyz,
        midpoint_xyz,
        gravity_m_s2 = EARTH_GRAVITY_M_S2,
        rho_water_kg_m3 = 1025.0,
        rho_air_kg_m3 = OCEAN_AIR_DENSITY_KG_M3,
        drag_coeff_air = 1.3e-3,
        bottom_drag_linear_s = 2.0e-6,
        bottom_drag_quad = 2.5e-3,
        viscosity_m2_s = 2.0e4,
        diffusivity_sst_m2_s = 2.0e3,
        mixed_layer_depth_m = 60.0,
        min_depth_m = 20.0,
        sst_relax_timescale_s = 7_776_000.0,
        upwelling_coeff = 0.25,
        deep_temp_c = 4.0,
        ekman_surface_coeff = 0.0,
        advect_sst = true,
        tidal_diffusivity_m2_s = 0.0,
        tidal_min_depth_m = 0.0,
    ))]
    fn new(
        area_m2: PyReadonlyArray1<'_, f64>,
        depth_m: PyReadonlyArray1<'_, f64>,
        f_cell: PyReadonlyArray1<'_, f64>,
        east_xyz: PyReadonlyArray2<'_, f64>,
        north_xyz: PyReadonlyArray2<'_, f64>,
        cell_i: PyReadonlyArray1<'_, i64>,
        cell_j: PyReadonlyArray1<'_, i64>,
        length_m: PyReadonlyArray1<'_, f64>,
        distance_m: PyReadonlyArray1<'_, f64>,
        normal_xyz: PyReadonlyArray2<'_, f64>,
        midpoint_xyz: PyReadonlyArray2<'_, f64>,
        gravity_m_s2: f64,
        rho_water_kg_m3: f64,
        rho_air_kg_m3: f64,
        drag_coeff_air: f64,
        bottom_drag_linear_s: f64,
        bottom_drag_quad: f64,
        viscosity_m2_s: f64,
        diffusivity_sst_m2_s: f64,
        mixed_layer_depth_m: f64,
        min_depth_m: f64,
        sst_relax_timescale_s: f64,
        upwelling_coeff: f64,
        deep_temp_c: f64,
        ekman_surface_coeff: f64,
        advect_sst: bool,
        tidal_diffusivity_m2_s: f64,
        tidal_min_depth_m: f64,
    ) -> PyResult<Self> {
        let area = area_m2.as_slice()?.to_vec();
        let n_wet = area.len();
        if n_wet == 0 {
            return Err(PyValueError::new_err("ocean solver requires at least one wet cell"));
        }
        let depth_raw = depth_m.as_slice()?;
        let f_c = f_cell.as_slice()?;
        if depth_raw.len() != n_wet || f_c.len() != n_wet {
            return Err(PyValueError::new_err("cell array lengths must match area_m2"));
        }
        let east = read_vec3(east_xyz, n_wet, "east_xyz")?;
        let north = read_vec3(north_xyz, n_wet, "north_xyz")?;

        let ci_raw = cell_i.as_slice()?;
        let cj_raw = cell_j.as_slice()?;
        let n_faces = ci_raw.len();
        let len_m = length_m.as_slice()?.to_vec();
        let dist_m = distance_m.as_slice()?.to_vec();
        if cj_raw.len() != n_faces || len_m.len() != n_faces || dist_m.len() != n_faces {
            return Err(PyValueError::new_err("face array lengths must match cell_i"));
        }
        let norm_v = read_vec3(normal_xyz, n_faces, "normal_xyz")?;
        let mid_v = read_vec3(midpoint_xyz, n_faces, "midpoint_xyz")?;

        if !min_depth_m.is_finite() || min_depth_m <= 0.0 {
            return Err(PyValueError::new_err("min_depth_m must be finite and > 0"));
        }
        if !gravity_m_s2.is_finite() || gravity_m_s2 < 0.0 {
            return Err(PyValueError::new_err("gravity_m_s2 must be finite and >= 0"));
        }
        if !rho_water_kg_m3.is_finite() || rho_water_kg_m3 <= 0.0 {
            return Err(PyValueError::new_err("rho_water_kg_m3 must be finite and > 0"));
        }
        if !rho_air_kg_m3.is_finite() || rho_air_kg_m3 < 0.0 {
            return Err(PyValueError::new_err("rho_air_kg_m3 must be finite and >= 0"));
        }
        if !drag_coeff_air.is_finite() || drag_coeff_air < 0.0 {
            return Err(PyValueError::new_err("drag_coeff_air must be finite and >= 0"));
        }
        if !bottom_drag_linear_s.is_finite() || bottom_drag_linear_s < 0.0 {
            return Err(PyValueError::new_err("bottom_drag_linear_s must be finite and >= 0"));
        }
        if !bottom_drag_quad.is_finite() || bottom_drag_quad < 0.0 {
            return Err(PyValueError::new_err("bottom_drag_quad must be finite and >= 0"));
        }
        if !viscosity_m2_s.is_finite() || viscosity_m2_s < 0.0 {
            return Err(PyValueError::new_err("viscosity_m2_s must be finite and >= 0"));
        }
        if !diffusivity_sst_m2_s.is_finite() || diffusivity_sst_m2_s < 0.0 {
            return Err(PyValueError::new_err("diffusivity_sst_m2_s must be finite and >= 0"));
        }
        if !mixed_layer_depth_m.is_finite() || mixed_layer_depth_m <= 0.0 {
            return Err(PyValueError::new_err("mixed_layer_depth_m must be finite and > 0"));
        }
        if !sst_relax_timescale_s.is_finite() || sst_relax_timescale_s < 0.0 {
            return Err(PyValueError::new_err("sst_relax_timescale_s must be finite and >= 0"));
        }
        if !upwelling_coeff.is_finite() || upwelling_coeff < 0.0 {
            return Err(PyValueError::new_err("upwelling_coeff must be finite and >= 0"));
        }
        if !tidal_diffusivity_m2_s.is_finite() || tidal_diffusivity_m2_s < 0.0 {
            return Err(PyValueError::new_err("tidal_diffusivity_m2_s must be finite and >= 0"));
        }
        if !deep_temp_c.is_finite() || !ekman_surface_coeff.is_finite() {
            return Err(PyValueError::new_err("deep_temp_c and ekman_surface_coeff must be finite"));
        }
        if !f_c.iter().all(|x| x.is_finite()) {
            return Err(PyValueError::new_err("f_cell contains non-finite values"));
        }
        if !tidal_min_depth_m.is_finite() || tidal_min_depth_m < 0.0 {
            return Err(PyValueError::new_err("tidal_min_depth_m must be finite and >= 0"));
        }
        let depth: Vec<f64> = depth_raw
            .iter()
            .map(|&d| if d.is_finite() { d.max(min_depth_m) } else { min_depth_m })
            .collect();
        for &a in &area {
            if !a.is_finite() || a <= 0.0 {
                return Err(PyValueError::new_err("area_m2 entries must be finite and > 0"));
            }
        }

        let mut ci = Vec::with_capacity(n_faces);
        let mut cj = Vec::with_capacity(n_faces);
        let mut h_face = Vec::with_capacity(n_faces);
        let mut f_face = Vec::with_capacity(n_faces);
        let mut face_dot_ni_east = Vec::with_capacity(n_faces);
        let mut face_dot_ni_north = Vec::with_capacity(n_faces);
        let mut face_dot_nj_east = Vec::with_capacity(n_faces);
        let mut face_dot_nj_north = Vec::with_capacity(n_faces);
        let mut tangent_xyz = Vec::with_capacity(n_faces);

        let mut counts = vec![0usize; n_wet];
        let mut m_ee = vec![0.0_f64; n_wet];
        let mut m_en = vec![0.0_f64; n_wet];
        let mut m_nn = vec![0.0_f64; n_wet];

        for e in 0..n_faces {
            let i_raw = ci_raw[e];
            let j_raw = cj_raw[e];
            if i_raw < 0 || j_raw < 0 || i_raw as usize >= n_wet || j_raw as usize >= n_wet || i_raw == j_raw {
                return Err(PyValueError::new_err("invalid wet-wet face cell indices"));
            }
            if !len_m[e].is_finite() || len_m[e] <= 0.0 || !dist_m[e].is_finite() || dist_m[e] <= 0.0 {
                return Err(PyValueError::new_err("face length and distance must be finite and > 0"));
            }
            let i = i_raw as usize;
            let j = j_raw as usize;
            if norm3(norm_v[e]) <= 1.0e-12 || norm3(mid_v[e]) <= 1.0e-12 {
                return Err(PyValueError::new_err("normal_xyz and midpoint_xyz must be non-zero"));
            }
            let n_hat = unit3(norm_v[e]);
            let r_hat = unit3(mid_v[e]);
            let t_hat = unit3(cross3(r_hat, n_hat));

            let dni_e = dot3(n_hat, east[i]);
            let dni_n = dot3(n_hat, north[i]);
            let dnj_e = dot3(n_hat, east[j]);
            let dnj_n = dot3(n_hat, north[j]);

            m_ee[i] += dni_e * dni_e;
            m_en[i] += dni_e * dni_n;
            m_nn[i] += dni_n * dni_n;
            m_ee[j] += dnj_e * dnj_e;
            m_en[j] += dnj_e * dnj_n;
            m_nn[j] += dnj_n * dnj_n;

            counts[i] += 1;
            counts[j] += 1;

            ci.push(i);
            cj.push(j);
            h_face.push(0.5 * (depth[i] + depth[j]));
            f_face.push(0.5 * (f_c[i] + f_c[j]));
            face_dot_ni_east.push(dni_e);
            face_dot_ni_north.push(dni_n);
            face_dot_nj_east.push(dnj_e);
            face_dot_nj_north.push(dnj_n);
            tangent_xyz.push(t_hat);
        }

        // Build cell->face incidence list for constructing the skew-symmetric Coriolis operator.
        let mut cf_offsets = vec![0usize; n_wet + 1];
        for i in 0..n_wet {
            cf_offsets[i + 1] = cf_offsets[i] + counts[i];
        }
        let mut cf_cursor = cf_offsets[..n_wet].to_vec();
        let mut cf_faces = vec![0usize; cf_offsets[n_wet]];
        for e in 0..n_faces {
            let i = ci[e];
            let j = cj[e];
            cf_faces[cf_cursor[i]] = e;
            cf_cursor[i] += 1;
            cf_faces[cf_cursor[j]] = e;
            cf_cursor[j] += 1;
        }

        // Precompute regularized 2x2 least-squares inverses for velocity reconstruction.
        // Cells with < 2 wet faces (1-cell dead-end bays) cannot resolve a 2D vector, so
        // use direct normal projection (no determinant amplification).
        let mut recon = vec![CellRecon::default(); n_wet];
        for i in 0..n_wet {
            let a = m_ee[i];
            let b = m_en[i];
            let c = m_nn[i];
            let det = a * c - b * b;
            if counts[i] >= 2 && det > 0.25 {
                recon[i] = CellRecon {
                    inv_ee: c / det,
                    inv_en: -b / det,
                    inv_nn: a / det,
                };
            } else if counts[i] >= 1 {
                // Ill-conditioned dead-end bay or narrow strait: fall back to safe normalized projection.
                let inv_s = 1.0 / (counts[i] as f64);
                recon[i] = CellRecon {
                    inv_ee: inv_s,
                    inv_en: 0.0,
                    inv_nn: inv_s,
                };
            }
        }

        // Build exact energy-conserving skew-symmetric Coriolis matrix (W C = -(W C)^T)
        // where W_e = L_e * d_e * h_e. Factor out the harmonic mean depth h_sym between
        // paired faces so steep shelf breaks never inflate Coriolis by h_ep / h_e (#1324):
        //   m = 0.5 * h_sym * (a_e * c_{e,ep} - a_ep * c_{ep,e}),  a_e = L_e * d_e.
        // Preserves u_n^T W (C u_n) == 0 identically and matches uniform depth exactly.
        let a_face: Vec<f64> = (0..n_faces)
            .map(|e| len_m[e] * dist_m[e])
            .collect();
        let w_face: Vec<f64> = (0..n_faces)
            .map(|e| a_face[e] * h_face[e])
            .collect();
        let mut cor_adj: Vec<Vec<(usize, f64)>> = vec![Vec::new(); n_faces];
        for i in 0..n_wet {
            let r = recon[i];
            let list = &cf_faces[cf_offsets[i]..cf_offsets[i + 1]];
            for a_idx in 0..list.len() {
                let e = list[a_idx];
                let te_e = dot3(tangent_xyz[e], east[i]);
                let te_n = dot3(tangent_xyz[e], north[i]);
                let ne_e = if ci[e] == i { face_dot_ni_east[e] } else { face_dot_nj_east[e] };
                let ne_n = if ci[e] == i { face_dot_ni_north[e] } else { face_dot_nj_north[e] };
                let r_ne_e = r.inv_ee * ne_e + r.inv_en * ne_n;
                let r_ne_n = r.inv_en * ne_e + r.inv_nn * ne_n;

                for b_idx in (a_idx + 1)..list.len() {
                    let ep = list[b_idx];
                    let tep_e = dot3(tangent_xyz[ep], east[i]);
                    let tep_n = dot3(tangent_xyz[ep], north[i]);
                    let nep_e = if ci[ep] == i { face_dot_ni_east[ep] } else { face_dot_nj_east[ep] };
                    let nep_n = if ci[ep] == i { face_dot_ni_north[ep] } else { face_dot_nj_north[ep] };
                    let r_nep_e = r.inv_ee * nep_e + r.inv_en * nep_n;
                    let r_nep_n = r.inv_en * nep_e + r.inv_nn * nep_n;

                    let c_e_ep = 0.5 * f_face[e] * (te_e * r_nep_e + te_n * r_nep_n);
                    let c_ep_e = 0.5 * f_face[ep] * (tep_e * r_ne_e + tep_n * r_ne_n);

                    let h_sym = 2.0 * h_face[e] * h_face[ep] / (h_face[e] + h_face[ep]);
                    let m = 0.5 * h_sym * (a_face[e] * c_e_ep - a_face[ep] * c_ep_e);
                    if m != 0.0 {
                        cor_adj[e].push((ep, m / w_face[e]));
                        cor_adj[ep].push((e, -m / w_face[ep]));
                    }
                }
            }
        }
        let mut cor_offsets = Vec::with_capacity(n_faces + 1);
        let mut cor_col = Vec::new();
        let mut cor_val = Vec::new();
        cor_offsets.push(0);
        for row in cor_adj {
            for (col, val) in row {
                cor_col.push(col);
                cor_val.push(val);
            }
            cor_offsets.push(cor_col.len());
        }

        let config = OceanConfig {
            gravity_m_s2,
            rho_water_kg_m3,
            rho_air_kg_m3,
            drag_coeff_air,
            bottom_drag_linear_s,
            bottom_drag_quad,
            viscosity_m2_s,
            diffusivity_sst_m2_s,
            mixed_layer_depth_m: mixed_layer_depth_m.max(1.0),
            sst_relax_timescale_s,
            upwelling_coeff,
            ekman_surface_coeff,
            advect_sst,
            tidal_diffusivity_m2_s,
        };

        let min_exchange_depth_m = if tidal_min_depth_m > 0.0 {
            tidal_min_depth_m
        } else {
            2.0 * config.mixed_layer_depth_m
        };
        let tidal_eligible: Vec<bool> = depth.iter().map(|&d| d >= min_exchange_depth_m).collect();
        let tidal_active = config.tidal_diffusivity_m2_s > 0.0
            && config.advect_sst
            && tidal_eligible.iter().any(|&e| e);
        let tidal_exchange_k_m3 = if tidal_active { vec![0.0; n_wet] } else { Vec::new() };

        Ok(Self {
            n_wet,
            n_faces,
            config,
            area_m2: area,
            recon,
            cell_i: ci,
            cell_j: cj,
            length_m: len_m,
            distance_m: dist_m,
            h_face_m: h_face,
            f_face,
            face_dot_ni_east,
            face_dot_ni_north,
            face_dot_nj_east,
            face_dot_nj_north,
            cor_offsets,
            cor_col,
            cor_val,
            eta_m: vec![0.0; n_wet],
            u_n: vec![0.0; n_faces],
            sst_c: vec![15.0; n_wet],
            tau_n: vec![0.0; n_faces],
            sst_eq_c: vec![15.0; n_wet],
            deep_temp_cell_c: vec![deep_temp_c; n_wet],
            tidal_eligible,
            tidal_exchange_k_m3,
            u_east: vec![0.0; n_wet],
            u_north: vec![0.0; n_wet],
            u_n_0: vec![0.0; n_faces],
            eta_0: vec![0.0; n_wet],
            u_n_rhs: vec![0.0; n_faces],
            eta_rhs: vec![0.0; n_wet],
            rhs_e: vec![0.0; n_wet],
            rhs_n: vec![0.0; n_wet],
            div_s: vec![0.0; n_wet],
            flux_t: vec![0.0; n_wet],
            lap_u: vec![0.0; n_faces],
            lap_t: vec![0.0; n_wet],
            upwelling_m_s: vec![0.0; n_wet],
            u_n_ekman: vec![0.0; n_faces],
            total_time_s: 0.0,
        })
    }

    #[getter]
    fn n_wet(&self) -> usize {
        self.n_wet
    }

    #[getter]
    fn n_faces(&self) -> usize {
        self.n_faces
    }

    #[getter]
    fn total_time_s(&self) -> f64 {
        self.total_time_s
    }

    /// Set initial free-surface anomaly `eta` [m].
    fn set_eta(&mut self, eta_m: PyReadonlyArray1<'_, f64>) -> PyResult<()> {
        let s = eta_m.as_slice()?;
        if s.len() != self.n_wet {
            return Err(PyValueError::new_err("eta_m length mismatch"));
        }
        if !s.iter().all(|x| x.is_finite()) {
            return Err(PyValueError::new_err("eta_m contains non-finite values"));
        }
        self.eta_m.copy_from_slice(s);
        Ok(())
    }

    /// Set initial face-normal velocity `u_n` [m/s].
    fn set_u_n(&mut self, u_n: PyReadonlyArray1<'_, f64>) -> PyResult<()> {
        let s = u_n.as_slice()?;
        if s.len() != self.n_faces {
            return Err(PyValueError::new_err("u_n length mismatch"));
        }
        if !s.iter().all(|x| x.is_finite()) {
            return Err(PyValueError::new_err("u_n contains non-finite values"));
        }
        self.u_n.copy_from_slice(s);
        self.reconstruct_cell_velocities();
        Ok(())
    }

    /// Set face-normal wind stress `tau_n` [Pa] and clear any stale Ekman drift.
    fn set_wind_stress(&mut self, tau_n: PyReadonlyArray1<'_, f64>) -> PyResult<()> {
        let s = tau_n.as_slice()?;
        if s.len() != self.n_faces {
            return Err(PyValueError::new_err("tau_n length mismatch"));
        }
        if !s.iter().all(|x| x.is_finite()) {
            return Err(PyValueError::new_err("tau_n contains non-finite values"));
        }
        self.tau_n.copy_from_slice(s);
        self.u_n_ekman.fill(0.0);
        Ok(())
    }

    /// Set pre-projected face-normal wind stress `tau_n` [Pa] and surface Ekman velocity
    /// `u_n_ekman` [m/s], e.g. from curved HEALPix arc quadrature (#1097).
    fn set_wind_faces(
        &mut self,
        tau_n: PyReadonlyArray1<'_, f64>,
        u_n_ekman: PyReadonlyArray1<'_, f64>,
    ) -> PyResult<()> {
        let t = tau_n.as_slice()?;
        let ek = u_n_ekman.as_slice()?;
        if t.len() != self.n_faces || ek.len() != self.n_faces {
            return Err(PyValueError::new_err("face wind array length mismatch"));
        }
        if !t.iter().chain(ek.iter()).all(|x| x.is_finite()) {
            return Err(PyValueError::new_err("face wind arrays contain non-finite values"));
        }
        self.tau_n.copy_from_slice(t);
        self.u_n_ekman.copy_from_slice(ek);
        Ok(())
    }

    /// Set 10 m winds on wet cells (`east`, `north` in m/s), computing bulk quadratic
    /// wind stress projected onto every wet-wet face normal (RFC 0022 / #526 contract).
    fn set_wind_cells(
        &mut self,
        wind_east: PyReadonlyArray1<'_, f64>,
        wind_north: PyReadonlyArray1<'_, f64>,
    ) -> PyResult<()> {
        let we = wind_east.as_slice()?;
        let wn = wind_north.as_slice()?;
        if we.len() != self.n_wet || wn.len() != self.n_wet {
            return Err(PyValueError::new_err("wind array length mismatch"));
        }
        if !we.iter().chain(wn.iter()).all(|x| x.is_finite()) {
            return Err(PyValueError::new_err("wind arrays contain non-finite values"));
        }
        let coeff = self.config.rho_air_kg_m3 * self.config.drag_coeff_air;
        let ek_c = self.config.ekman_surface_coeff;
        let mut tx = vec![0.0_f64; self.n_wet];
        let mut ty = vec![0.0_f64; self.n_wet];
        for i in 0..self.n_wet {
            let speed = we[i].hypot(wn[i]);
            tx[i] = coeff * speed * we[i];
            ty[i] = coeff * speed * wn[i];
        }
        for e in 0..self.n_faces {
            let i = self.cell_i[e];
            let j = self.cell_j[e];
            let ti = tx[i] * self.face_dot_ni_east[e] + ty[i] * self.face_dot_ni_north[e];
            let tj = tx[j] * self.face_dot_nj_east[e] + ty[j] * self.face_dot_nj_north[e];
            self.tau_n[e] = 0.5 * (ti + tj);

            if ek_c != 0.0 {
                // Smooth surface Ekman drift projection: downwind at the equator,
                // rotating smoothly to ~45 deg right (NH) / left (SH) of the 10 m wind.
                let angle = (self.f_face[e] / 2.0e-5).tanh() * std::f64::consts::FRAC_PI_4;
                let (sin_a, cos_a) = angle.sin_cos();
                let ui_e = we[i];
                let ui_n = wn[i];
                let uj_e = we[j];
                let uj_n = wn[j];
                let ri_e = ui_e * cos_a + ui_n * sin_a;
                let ri_n = -ui_e * sin_a + ui_n * cos_a;
                let rj_e = uj_e * cos_a + uj_n * sin_a;
                let rj_n = -uj_e * sin_a + uj_n * cos_a;
                let en_i = ri_e * self.face_dot_ni_east[e] + ri_n * self.face_dot_ni_north[e];
                let en_j = rj_e * self.face_dot_nj_east[e] + rj_n * self.face_dot_nj_north[e];
                self.u_n_ekman[e] = ek_c * 0.5 * (en_i + en_j);
            } else {
                self.u_n_ekman[e] = 0.0;
            }
        }
        Ok(())
    }

    /// Set mixed-layer SST `sst_c` [deg C].
    fn set_sst(&mut self, sst_c: PyReadonlyArray1<'_, f64>) -> PyResult<()> {
        let s = sst_c.as_slice()?;
        if s.len() != self.n_wet {
            return Err(PyValueError::new_err("sst_c length mismatch"));
        }
        if !s.iter().all(|x| x.is_finite()) {
            return Err(PyValueError::new_err("sst_c contains non-finite values"));
        }
        self.sst_c.copy_from_slice(s);
        Ok(())
    }

    /// Set radiative equilibrium SST `sst_eq_c` [deg C].
    fn set_sst_eq(&mut self, sst_eq_c: PyReadonlyArray1<'_, f64>) -> PyResult<()> {
        let s = sst_eq_c.as_slice()?;
        if s.len() != self.n_wet {
            return Err(PyValueError::new_err("sst_eq_c length mismatch"));
        }
        if !s.iter().all(|x| x.is_finite()) {
            return Err(PyValueError::new_err("sst_eq_c contains non-finite values"));
        }
        self.sst_eq_c.copy_from_slice(s);
        Ok(())
    }

    /// Set per-cell subsurface thermocline temperature `deep_temp_c` [deg C] for upwelling.
    fn set_deep_temp(&mut self, deep_temp_c: PyReadonlyArray1<'_, f64>) -> PyResult<()> {
        let s = deep_temp_c.as_slice()?;
        if s.len() != self.n_wet {
            return Err(PyValueError::new_err("deep_temp_c length mismatch"));
        }
        if !s.iter().all(|x| x.is_finite()) {
            return Err(PyValueError::new_err("deep_temp_c contains non-finite values"));
        }
        self.deep_temp_cell_c.copy_from_slice(s);
        Ok(())
    }

    /// Reconstruct surface velocity `(u_surf_east, u_surf_north)` combining upper-layer
    /// geostrophic/barotropic flow `u_n` with surface Ekman drift `u_n_ekman` [m/s].
    fn get_surface_velocity<'py>(
        &mut self,
        py: Python<'py>,
    ) -> (Bound<'py, PyArray1<f64>>, Bound<'py, PyArray1<f64>>) {
        self.rhs_e.fill(0.0);
        self.rhs_n.fill(0.0);
        for e in 0..self.n_faces {
            let u = self.u_n[e] + self.u_n_ekman[e];
            let i = self.cell_i[e];
            let j = self.cell_j[e];
            self.rhs_e[i] += self.face_dot_ni_east[e] * u;
            self.rhs_n[i] += self.face_dot_ni_north[e] * u;
            self.rhs_e[j] += self.face_dot_nj_east[e] * u;
            self.rhs_n[j] += self.face_dot_nj_north[e] * u;
        }
        let mut us_e = vec![0.0_f64; self.n_wet];
        let mut us_n = vec![0.0_f64; self.n_wet];
        for i in 0..self.n_wet {
            let r = self.recon[i];
            us_e[i] = r.inv_ee * self.rhs_e[i] + r.inv_en * self.rhs_n[i];
            us_n[i] = r.inv_en * self.rhs_e[i] + r.inv_nn * self.rhs_n[i];
        }
        (PyArray1::from_vec(py, us_e), PyArray1::from_vec(py, us_n))
    }

    /// Recommended stable gravity-wave + Coriolis inertial + viscous timestep [s].
    ///
    /// On a 2D C-grid the maximum gravity-wave eigenvalue is ~2*sqrt(2)*c/d, so SSP-RK3
    /// (imaginary-axis limit sqrt(3)) requires `dt <= ~0.61 * d / c`. We cap `cfl_safety`
    /// accordingly and also bound Coriolis inertial and explicit viscous rates.
    fn max_stable_dt(&self, cfl_safety: f64) -> f64 {
        let g = self.config.gravity_m_s2;
        let nu = self.config.viscosity_m2_s;
        let mut min_dt = f64::INFINITY;
        for e in 0..self.n_faces {
            let d = self.distance_m[e];
            let c = (g * self.h_face_m[e]).sqrt();
            if c > 1.0e-6 {
                let dt_gw = 0.60 * d / c;
                if dt_gw < min_dt {
                    min_dt = dt_gw;
                }
            }
            // SSP-RK3 includes imaginary axis |f * dt| <= sqrt(3) ≈ 1.732.
            let f_abs = self.f_face[e].abs();
            if f_abs > 1.0e-12 {
                let dt_cor = 1.6 / f_abs;
                if dt_cor < min_dt {
                    min_dt = dt_cor;
                }
            }
            if nu > 0.0 {
                let dt_visc = 0.5 * d * d / nu;
                if dt_visc < min_dt {
                    min_dt = dt_visc;
                }
            }
        }
        if min_dt.is_finite() {
            cfl_safety.clamp(0.05, 0.9) * min_dt
        } else {
            60.0
        }
    }

    /// Advance the coupled barotropic + mixed-layer SST state by `n_steps` steps of `dt_s` seconds.
    fn step(&mut self, n_steps: usize, dt_s: f64) -> PyResult<()> {
        if !dt_s.is_finite() || dt_s <= 0.0 {
            return Err(PyValueError::new_err("dt_s must be finite and > 0"));
        }
        for _ in 0..n_steps {
            self.step_once(dt_s)?;
        }
        Ok(())
    }

    /// Total free-surface volume integral `sum_i A_i * eta_i` [m^3].
    fn mass_integral(&self) -> f64 {
        self.area_m2
            .iter()
            .zip(self.eta_m.iter())
            .map(|(a, e)| a * e)
            .sum()
    }

    /// Total mixed-layer heat proxy integral `sum_i A_i * H_ml * T_i` [m^3 deg C].
    fn heat_integral(&self) -> f64 {
        let h_ml = self.config.mixed_layer_depth_m;
        self.area_m2
            .iter()
            .zip(self.sst_c.iter())
            .map(|(a, t)| a * h_ml * t)
            .sum()
    }

    /// Which wet cells are deep enough (>= 2 mixed layers, after depth clamping) to exchange
    /// tidally. Geometry only: independent of whether the diffusivity is zero.
    fn get_tidal_eligible_mask<'py>(&self, py: Python<'py>) -> Bound<'py, PyArray1<bool>> {
        PyArray1::from_slice(py, &self.tidal_eligible)
    }

    /// Copy of the prescribed deep temperature shared by upwelling and tidal exchange.
    fn get_deep_temp<'py>(&self, py: Python<'py>) -> Bound<'py, PyArray1<f64>> {
        PyArray1::from_slice(py, &self.deep_temp_cell_c)
    }

    /// Accumulated signed heat each cell passed to deep water by tidal exchange [K m^3].
    fn get_tidal_deep_exchange<'py>(&self, py: Python<'py>) -> Bound<'py, PyArray1<f64>> {
        if self.tidal_exchange_k_m3.is_empty() {
            PyArray1::zeros(py, self.n_wet, false)
        } else {
            PyArray1::from_slice(py, &self.tidal_exchange_k_m3)
        }
    }

    /// `sum_i` of the accumulated tidal exchange [K m^3]; exactly zero when inactive.
    fn tidal_deep_exchange_integral(&self) -> f64 {
        self.tidal_exchange_k_m3.iter().sum()
    }

    /// Return current prognostic & diagnostic fields as NumPy arrays:
    /// `(eta_m, u_n, u_east, u_north, sst_c, upwelling_m_s, divergence_s)`.
    #[allow(clippy::type_complexity)]
    fn get_state<'py>(
        &self,
        py: Python<'py>,
    ) -> (
        Bound<'py, PyArray1<f64>>,
        Bound<'py, PyArray1<f64>>,
        Bound<'py, PyArray1<f64>>,
        Bound<'py, PyArray1<f64>>,
        Bound<'py, PyArray1<f64>>,
        Bound<'py, PyArray1<f64>>,
        Bound<'py, PyArray1<f64>>,
    ) {
        (
            PyArray1::from_slice(py, &self.eta_m),
            PyArray1::from_slice(py, &self.u_n),
            PyArray1::from_slice(py, &self.u_east),
            PyArray1::from_slice(py, &self.u_north),
            PyArray1::from_slice(py, &self.sst_c),
            PyArray1::from_slice(py, &self.upwelling_m_s),
            PyArray1::from_slice(py, &self.div_s),
        )
    }
}

impl OceanSolver {
    /// Reconstruct wet-cell `(u_east, u_north)` from incident face-normal velocities.
    /// Zero face velocities identically produce zero cell velocities (lake-at-rest exact).
    fn reconstruct_cell_velocities(&mut self) {
        self.rhs_e.fill(0.0);
        self.rhs_n.fill(0.0);
        for e in 0..self.n_faces {
            let u = self.u_n[e];
            let i = self.cell_i[e];
            let j = self.cell_j[e];
            self.rhs_e[i] += self.face_dot_ni_east[e] * u;
            self.rhs_n[i] += self.face_dot_ni_north[e] * u;
            self.rhs_e[j] += self.face_dot_nj_east[e] * u;
            self.rhs_n[j] += self.face_dot_nj_north[e] * u;
        }
        for i in 0..self.n_wet {
            let r = self.recon[i];
            self.u_east[i] = r.inv_ee * self.rhs_e[i] + r.inv_en * self.rhs_n[i];
            self.u_north[i] = r.inv_en * self.rhs_e[i] + r.inv_nn * self.rhs_n[i];
        }
    }

    fn compute_face_laplacian(&mut self) {
        // Compute a smooth cell-vector divergence-free proxy for lateral viscosity:
        // project cell-averaged (u_i + u_j)/2 back to face normal and damp difference (u_avg - u_n),
        // which behaves as a clean scale-selective viscous filter on C-grid checkerboard noise.
        for e in 0..self.n_faces {
            let i = self.cell_i[e];
            let j = self.cell_j[e];
            let un_i = self.u_east[i] * self.face_dot_ni_east[e]
                + self.u_north[i] * self.face_dot_ni_north[e];
            let un_j = self.u_east[j] * self.face_dot_nj_east[e]
                + self.u_north[j] * self.face_dot_nj_north[e];
            let d = self.distance_m[e];
            self.lap_u[e] = (0.5 * (un_i + un_j) - self.u_n[e]) / (d * d);
        }
    }

    /// Compute barotropic tendencies `(d eta / dt, d u_n / dt)` into `(eta_rhs, u_n_rhs)`.
    /// Also refreshes `div_s` and `upwelling_m_s` for SST coupling.
    fn compute_barotropic_rhs(&mut self) -> PyResult<()> {
        let g = self.config.gravity_m_s2;
        let rho0 = self.config.rho_water_kg_m3;
        let nu = self.config.viscosity_m2_s;

        self.reconstruct_cell_velocities();
        if nu > 0.0 {
            self.compute_face_laplacian();
        } else {
            self.lap_u.fill(0.0);
        }

        // Momentum tendency on wet-wet faces (drag applied semi-implicitly post-RK3
        // so shallow shelves H -> H_min never trigger explicit quadratic-drag blowup).
        for e in 0..self.n_faces {
            let i = self.cell_i[e];
            let j = self.cell_j[e];
            let h = self.h_face_m[e];

            let pgf = -g * (self.eta_m[j] - self.eta_m[i]) / self.distance_m[e];

            // Energy-conserving skew-symmetric Coriolis operator.
            let mut cor = 0.0;
            let start = self.cor_offsets[e];
            let end = self.cor_offsets[e + 1];
            for k in start..end {
                cor += self.cor_val[k] * self.u_n[self.cor_col[k]];
            }

            let wind_acc = self.tau_n[e] / (rho0 * h);
            let visc = nu * self.lap_u[e];

            let du = pgf + cor + wind_acc + visc;
            if !du.is_finite() {
                return Err(PyValueError::new_err("non-finite velocity tendency in ocean solver"));
            }
            self.u_n_rhs[e] = du;
        }

        // Continuity tendency on wet cells (exact telescoping volume flux).
        self.div_s.fill(0.0);
        self.upwelling_m_s.fill(0.0);
        let h_ml = self.config.mixed_layer_depth_m;
        for e in 0..self.n_faces {
            let i = self.cell_i[e];
            let j = self.cell_j[e];
            let q = self.length_m[e] * self.h_face_m[e] * self.u_n[e];
            self.div_s[i] += q;
            self.div_s[j] -= q;

            let q_ml = self.length_m[e] * (self.u_n[e] + self.u_n_ekman[e]);
            self.upwelling_m_s[i] += q_ml;
            self.upwelling_m_s[j] -= q_ml;
        }
        for i in 0..self.n_wet {
            let area = self.area_m2[i];
            self.eta_rhs[i] = -self.div_s[i] / area;
            self.div_s[i] /= area;
            self.upwelling_m_s[i] = (self.upwelling_m_s[i] / area) * h_ml;
        }
        Ok(())
    }

    fn step_once(&mut self, dt_s: f64) -> PyResult<()> {
        // 3-stage SSP-RK3 (Shu & Osher 1988) for barotropic (eta, u_n):
        // includes the imaginary axis |lambda * dt| <= sqrt(3) inside its stability region
        // so both Coriolis inertial oscillations and gravity waves remain strictly stable
        // while preserving exact telescoping mass conservation and lake-at-rest.
        self.u_n_0.copy_from_slice(&self.u_n);
        self.eta_0.copy_from_slice(&self.eta_m);

        // Stage 1: y1 = y0 + dt * L(y0)
        self.compute_barotropic_rhs()?;
        for e in 0..self.n_faces {
            self.u_n[e] = self.u_n_0[e] + dt_s * self.u_n_rhs[e];
        }
        for i in 0..self.n_wet {
            self.eta_m[i] = self.eta_0[i] + dt_s * self.eta_rhs[i];
        }

        // Stage 2: y2 = 3/4 y0 + 1/4 (y1 + dt * L(y1))
        self.compute_barotropic_rhs()?;
        for e in 0..self.n_faces {
            self.u_n[e] = 0.75 * self.u_n_0[e] + 0.25 * (self.u_n[e] + dt_s * self.u_n_rhs[e]);
        }
        for i in 0..self.n_wet {
            self.eta_m[i] = 0.75 * self.eta_0[i] + 0.25 * (self.eta_m[i] + dt_s * self.eta_rhs[i]);
        }

        // Stage 3: y_new = 1/3 y0 + 2/3 (y2 + dt * L(y2))
        self.compute_barotropic_rhs()?;
        let one_third = 1.0 / 3.0;
        let two_thirds = 2.0 / 3.0;
        for e in 0..self.n_faces {
            let u_new = one_third * self.u_n_0[e]
                + two_thirds * (self.u_n[e] + dt_s * self.u_n_rhs[e]);
            if !u_new.is_finite() {
                return Err(PyValueError::new_err("non-finite velocity in ocean solver"));
            }
            self.u_n[e] = u_new;
        }
        for i in 0..self.n_wet {
            let eta_new = one_third * self.eta_0[i]
                + two_thirds * (self.eta_m[i] + dt_s * self.eta_rhs[i]);
            if !eta_new.is_finite() {
                return Err(PyValueError::new_err("non-finite eta in ocean solver"));
            }
            self.eta_m[i] = eta_new;
        }

        // Unconditionally stable semi-implicit linear + quadratic bottom drag.
        let r_lin = self.config.bottom_drag_linear_s;
        let cd_bot = self.config.bottom_drag_quad;
        if r_lin > 0.0 || cd_bot > 0.0 {
            for e in 0..self.n_faces {
                let u = self.u_n[e];
                let drag_rate = r_lin + cd_bot * u.abs() / self.h_face_m[e];
                self.u_n[e] = u / (1.0 + dt_s * drag_rate);
            }
        }

        // Lightweight diagnostic refresh (cell velocities + divergence/upwelling) without
        // recomputing the full momentum RHS (#1324).
        self.refresh_diagnostics();

        // Advective-form donor-cell SST transport with per-cell CFL subcycling so the
        // discrete maximum principle holds across every cell regardless of `dt_s`.
        if self.config.advect_sst {
            let kappa = self.config.diffusivity_sst_m2_s;
            self.flux_t.fill(0.0);
            for e in 0..self.n_faces {
                let i = self.cell_i[e];
                let j = self.cell_j[e];
                let len = self.length_m[e];
                let u_s = self.u_n[e] + self.u_n_ekman[e];
                let diff_c = kappa * len / self.distance_m[e];
                // Only incoming advection enters the cell's donor-cell diagonal coefficient.
                if u_s >= 0.0 {
                    self.flux_t[j] += len * u_s;
                } else {
                    self.flux_t[i] += len * (-u_s);
                }
                self.flux_t[i] += diff_c;
                self.flux_t[j] += diff_c;
            }
            let mut max_rate = 0.0_f64;
            for i in 0..self.n_wet {
                let rate = self.flux_t[i] / self.area_m2[i];
                if rate > max_rate {
                    max_rate = rate;
                }
            }
            let n_sub = if max_rate * dt_s > 0.45 {
                ((max_rate * dt_s / 0.45).ceil() as usize).clamp(1, 1024)
            } else {
                1
            };
            let sub_dt = dt_s / (n_sub as f64);
            let tidal_weight = if self.tidal_exchange_k_m3.is_empty() {
                0.0
            } else {
                tidal_exchange_weight(
                    self.config.tidal_diffusivity_m2_s,
                    self.config.mixed_layer_depth_m,
                    sub_dt,
                )
            };
            for _ in 0..n_sub {
                self.step_sst(sub_dt, tidal_weight)?;
            }
        }

        self.total_time_s += dt_s;
        Ok(())
    }

    /// Refresh wet-cell velocities and volume-transport divergence/upwelling diagnostics.
    fn refresh_diagnostics(&mut self) {
        self.reconstruct_cell_velocities();
        self.div_s.fill(0.0);
        self.upwelling_m_s.fill(0.0);
        let h_ml = self.config.mixed_layer_depth_m;
        for e in 0..self.n_faces {
            let i = self.cell_i[e];
            let j = self.cell_j[e];
            let q = self.length_m[e] * self.h_face_m[e] * self.u_n[e];
            self.div_s[i] += q;
            self.div_s[j] -= q;

            let q_ml = self.length_m[e] * (self.u_n[e] + self.u_n_ekman[e]);
            self.upwelling_m_s[i] += q_ml;
            self.upwelling_m_s[j] -= q_ml;
        }
        for i in 0..self.n_wet {
            let area = self.area_m2[i];
            self.div_s[i] /= area;
            self.upwelling_m_s[i] = (self.upwelling_m_s[i] / area) * h_ml;
        }
    }

    fn step_sst(&mut self, dt_s: f64, tidal_weight: f64) -> PyResult<()> {
        let h_ml = self.config.mixed_layer_depth_m;
        let kappa = self.config.diffusivity_sst_m2_s;
        let tau_rad = self.config.sst_relax_timescale_s;
        let up_c = self.config.upwelling_coeff;

        self.flux_t.fill(0.0);
        self.lap_t.fill(0.0);

        for e in 0..self.n_faces {
            let i = self.cell_i[e];
            let j = self.cell_j[e];
            let len = self.length_m[e];
            let u_s = self.u_n[e] + self.u_n_ekman[e];

            // Donor-cell increment advection form:
            //   dT_i/dt += (L_e / A_i) * max(u_in, 0) * (T_nbr - T_i)
            // Properties:
            // 1. Exact maximum principle (zero new extrema even with Ekman divergence).
            // 2. Identical to conservative flux form when div(u_s) == 0.
            // 3. Uniform T == const remains identically const everywhere.
            let dt_ij = self.sst_c[j] - self.sst_c[i];
            if u_s >= 0.0 {
                // Flow leaves i -> enters j: j relaxes toward upwind T_i (T_i - T_j = -dt_ij).
                self.flux_t[j] -= len * h_ml * u_s * dt_ij;
            } else {
                // Flow leaves j -> enters i: i relaxes toward upwind T_j (T_j - T_i = +dt_ij).
                self.flux_t[i] += len * h_ml * (-u_s) * dt_ij;
            }

            // Symmetric lateral heat diffusion.
            if kappa > 0.0 {
                let f_diff = kappa * len * h_ml * dt_ij / self.distance_m[e];
                self.lap_t[i] += f_diff;
                self.lap_t[j] -= f_diff;
            }
        }

        let inv_tau = if tau_rad > 0.0 && tau_rad.is_finite() {
            1.0 / tau_rad
        } else {
            0.0
        };

        for i in 0..self.n_wet {
            let vol = self.area_m2[i] * h_ml;
            // Semi-implicit relaxation + upwelling preserves the discrete maximum principle
            // even for short relaxation timescales or strong coastal divergence (#1324).
            let t_adv_diff = self.sst_c[i] + dt_s * (self.flux_t[i] + self.lap_t[i]) / vol;
            let up_rate = if up_c > 0.0 && self.upwelling_m_s[i] > 0.0 {
                (up_c * self.upwelling_m_s[i] / h_ml).min(1.0 / (5.0 * 86400.0))
            } else {
                0.0
            };
            let numer = t_adv_diff
                + dt_s * (inv_tau * self.sst_eq_c[i] + up_rate * self.deep_temp_cell_c[i]);
            let denom = 1.0 + dt_s * (inv_tau + up_rate);
            let mut t_new = numer / denom;
            if tidal_weight > 0.0 && self.tidal_eligible[i] {
                // Split after radiation/upwelling; the ledger records exactly what left (#1288).
                let source = tidal_source_c(self.deep_temp_cell_c[i], self.sst_eq_c[i]);
                let before = t_new;
                t_new -= tidal_weight * (before - source);
                // Book what left after rounding: a sub-ulp transfer moves no heat (#1288).
                self.tidal_exchange_k_m3[i] += vol * (before - t_new);
            }
            if !t_new.is_finite() {
                return Err(PyValueError::new_err("non-finite SST in ocean solver"));
            }
            self.sst_c[i] = t_new;
        }
        Ok(())
    }
}

/// Helper exposed for tests/diagnostics: check Rust ocean module version.
#[pyfunction]
pub fn ocean_backend_name() -> &'static str {
    "rust"
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn tidal_weight_is_exact_small_and_saturating() {
        let h = 60.0;
        let tiny = tidal_exchange_weight(1.0e-9, h, 1.0);
        assert!((tiny - 1.0e-9 / (h * h)).abs() < 1e-24);
        assert_eq!(tidal_exchange_weight(0.0, h, 1.0e9), 0.0);
        assert_eq!(tidal_exchange_weight(1.0e-4, h, 1.0e15), 1.0);
        let half = (2.0_f64).ln() * h * h / 1.0e-4;
        assert!((tidal_exchange_weight(1.0e-4, h, half) - 0.5).abs() < 1e-15);
    }

    #[test]
    fn tidal_source_never_exceeds_equilibrium() {
        assert_eq!(tidal_source_c(4.0, 20.0), 4.0);
        assert_eq!(tidal_source_c(-1.8, -10.0), -10.0);
    }

    #[test]
    fn dot_and_cross_are_orthogonal() {
        let r = [0.0, 0.0, 1.0];
        let n = [1.0, 0.0, 0.0];
        let t = cross3(r, n);
        assert!((t[0]).abs() < 1e-15);
        assert!((t[1] - 1.0).abs() < 1e-15);
        assert!((t[2]).abs() < 1e-15);
    }
}
