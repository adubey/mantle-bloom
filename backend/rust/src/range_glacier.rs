//! 2D transient Shallow Ice Approximation (SIA) solver on a frozen `/range` crop (#1256).
//!
//! Uses the same Glen's flow law constants and seasonal snow/melt physics as `range.rs` and
//! `range_climate.py`, integrating persistent 2D ice thickness $H(x, y, t)$ forward in time
//! with adaptive CFL substeps and exact finite-volume mass conservation.

use crate::generated_constants::EARTH_GRAVITY_M_S2;
use numpy::{PyArray1, PyReadonlyArray1};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

const ICE_PER_WATER: f64 = 1000.0 / 917.0;
const ICE_FLOW_A: f64 = 3.0e-16;
const ICE_RHO: f64 = 917.0;
const MAX_SUBSTEP_YR: f64 = 5.0;
/// 2D SIA glacier solver substep cap (the 1D Python solver in range_glacier.py uses 20_000).
const MAX_SUBSTEPS: usize = 40_000;

struct SiaResult {
    ice: Vec<f64>,
    snow_added_m3: f64,
    melted_m3: f64,
    edge_out_m3: f64,
}

fn interp_uniform(x: f64, x0: f64, step: f64, table: &[f64]) -> f64 {
    let pos = (x - x0) / step;
    if pos <= 0.0 {
        return table[0];
    }
    let last = table.len() - 1;
    if pos >= last as f64 {
        return table[last];
    }
    let i = pos as usize;
    let frac = pos - i as f64;
    table[i] * (1.0 - frac) + table[i + 1] * frac
}

#[allow(clippy::too_many_arguments)]
fn step_sia_2d(
    z: &[f64],
    mut ice: Vec<f64>,
    nx: usize,
    ny: usize,
    dx: f64,
    dt_yr: f64,
    precip: &[f64],
    sea_level_t_c: f64,
    lapse_k_per_m: f64,
    table_t0: f64,
    table_dt: f64,
    snow_frac_table: &[f64],
    melt_table: &[f64],
    gravity_m_s2: f64,
) -> Result<SiaResult, &'static str> {
    let n = nx * ny;
    let rho_g = ICE_RHO * gravity_m_s2;
    let glen_prefactor = 0.4 * ICE_FLOW_A * rho_g * rho_g * rho_g;
    let area = dx * dx;
    let mut remaining = dt_yr;
    let mut substeps = 0;
    let mut snow_added_m3 = 0.0;
    let mut melted_m3 = 0.0;
    let mut edge_out_m3 = 0.0;

    let mut s = vec![0.0; n];
    let mut qx = vec![0.0; ny * (nx - 1)];
    let mut qy = vec![0.0; (ny - 1) * nx];
    let mut edge_flux = vec![0.0; n];
    let mut out_rate = vec![0.0; n];
    let mut scale = vec![1.0; n];
    let mut flux_net = vec![0.0; n];

    while remaining > 0.0 {
        substeps += 1;
        if substeps > MAX_SUBSTEPS {
            return Err("2D glacier SIA solver exceeded MAX_SUBSTEPS");
        }

        for i in 0..n {
            s[i] = z[i] + ice[i];
        }

        let mut d_max = 0.0_f64;

        // X-faces: between (r, c) and (r, c + 1).
        for r in 0..ny {
            let row = r * nx;
            for c in 0..(nx - 1) {
                let i0 = row + c;
                let i1 = i0 + 1;
                let ds_dx = (s[i1] - s[i0]) / dx;
                let donor_has_ice = if ds_dx < 0.0 { ice[i0] > 0.0 } else { ice[i1] > 0.0 };
                if !donor_has_ice {
                    qx[r * (nx - 1) + c] = 0.0;
                    continue;
                }
                let h_face = 0.5 * (ice[i0] + ice[i1]);
                // Cross-slope is zeroed on the crop's outer rows/columns (lesson crop approximation).
                let ds_dy = if r > 0 && r + 1 < ny {
                    0.25 * ((s[i0 + nx] - s[i0 - nx]) + (s[i1 + nx] - s[i1 - nx])) / dx
                } else {
                    0.0
                };
                let grad2 = ds_dx * ds_dx + ds_dy * ds_dy;
                let d = glen_prefactor * h_face.powi(5) * grad2;
                if d > d_max {
                    d_max = d;
                }
                qx[r * (nx - 1) + c] = dx * (-d * ds_dx);
            }
        }

        // Y-faces: between (r, c) and (r + 1, c).
        for r in 0..(ny - 1) {
            for c in 0..nx {
                let i0 = r * nx + c;
                let i1 = i0 + nx;
                let ds_dy = (s[i1] - s[i0]) / dx;
                let donor_has_ice = if ds_dy < 0.0 { ice[i0] > 0.0 } else { ice[i1] > 0.0 };
                if !donor_has_ice {
                    qy[i0] = 0.0;
                    continue;
                }
                let h_face = 0.5 * (ice[i0] + ice[i1]);
                let ds_dx = if c > 0 && c + 1 < nx {
                    0.25 * ((s[i0 + 1] - s[i0 - 1]) + (s[i1 + 1] - s[i1 - 1])) / dx
                } else {
                    0.0
                };
                let grad2 = ds_dx * ds_dx + ds_dy * ds_dy;
                let d = glen_prefactor * h_face.powi(5) * grad2;
                if d > d_max {
                    d_max = d;
                }
                qy[i0] = dx * (-d * ds_dy);
            }
        }

        // Free outflow across the four crop edges when the terrain/ice slopes downward toward the edge.
        edge_flux.fill(0.0);
        for r in 0..ny {
            let left = r * nx;
            if ice[left] > 0.0 {
                let slope = ((s[left + 1] - s[left]) / dx).max(0.0);
                let d = glen_prefactor * ice[left].powi(5) * slope * slope;
                d_max = d_max.max(d);
                edge_flux[left] += dx * d * slope;
            }
            let right = r * nx + nx - 1;
            if ice[right] > 0.0 {
                let slope = ((s[right - 1] - s[right]) / dx).max(0.0);
                let d = glen_prefactor * ice[right].powi(5) * slope * slope;
                d_max = d_max.max(d);
                edge_flux[right] += dx * d * slope;
            }
        }
        for c in 0..nx {
            let bot = c;
            if ice[bot] > 0.0 {
                let slope = ((s[bot + nx] - s[bot]) / dx).max(0.0);
                let d = glen_prefactor * ice[bot].powi(5) * slope * slope;
                d_max = d_max.max(d);
                edge_flux[bot] += dx * d * slope;
            }
            let top = (ny - 1) * nx + c;
            if ice[top] > 0.0 {
                let slope = ((s[top - nx] - s[top]) / dx).max(0.0);
                let d = glen_prefactor * ice[top].powi(5) * slope * slope;
                d_max = d_max.max(d);
                edge_flux[top] += dx * d * slope;
            }
        }

        let dt_cfl = if d_max > 1.0e-12 {
            0.2 * area / d_max
        } else {
            MAX_SUBSTEP_YR
        };
        let dt_sub = remaining.min(MAX_SUBSTEP_YR).min(dt_cfl);

        // Per-cell outgoing-flux scaling so thin donor cells never over-drain.
        out_rate.fill(0.0);
        for r in 0..ny {
            for c in 0..(nx - 1) {
                let f = qx[r * (nx - 1) + c];
                if f > 0.0 {
                    out_rate[r * nx + c] += f;
                } else if f < 0.0 {
                    out_rate[r * nx + c + 1] -= f;
                }
            }
        }
        for r in 0..(ny - 1) {
            for c in 0..nx {
                let f = qy[r * nx + c];
                if f > 0.0 {
                    out_rate[r * nx + c] += f;
                } else if f < 0.0 {
                    out_rate[(r + 1) * nx + c] -= f;
                }
            }
        }
        for i in 0..n {
            out_rate[i] += edge_flux[i];
            let vol = ice[i] * area;
            let needed = out_rate[i] * dt_sub;
            scale[i] = if needed > vol && needed > 0.0 {
                vol / needed
            } else {
                1.0
            };
        }

        flux_net.fill(0.0);
        for r in 0..ny {
            for c in 0..(nx - 1) {
                let i0 = r * nx + c;
                let raw = qx[r * (nx - 1) + c];
                let f = raw * if raw >= 0.0 { scale[i0] } else { scale[i0 + 1] };
                flux_net[i0] -= f;
                flux_net[i0 + 1] += f;
            }
        }
        for r in 0..(ny - 1) {
            for c in 0..nx {
                let i0 = r * nx + c;
                let raw = qy[i0];
                let f = raw * if raw >= 0.0 { scale[i0] } else { scale[i0 + nx] };
                flux_net[i0] -= f;
                flux_net[i0 + nx] += f;
            }
        }
        let mut step_edge = 0.0;
        for i in 0..n {
            let ef = edge_flux[i] * scale[i];
            flux_net[i] -= ef;
            step_edge += ef * dt_sub;
        }
        edge_out_m3 += step_edge;

        for i in 0..n {
            let mean_t = sea_level_t_c - lapse_k_per_m * s[i];
            let sf = interp_uniform(mean_t, table_t0, table_dt, snow_frac_table);
            let mp = interp_uniform(mean_t, table_t0, table_dt, melt_table);
            // Note: snow on bare warm ground is added and melted in the same substep (zero net ice).
            let snow_vol = precip[i] * sf * ICE_PER_WATER * area * dt_sub;
            let melt_pot_vol = mp * ICE_PER_WATER * area * dt_sub;
            let vol = ice[i] * area;
            let avail = (vol + flux_net[i] * dt_sub + snow_vol).max(0.0);
            let melted = avail.min(melt_pot_vol);
            ice[i] = (avail - melted) / area;
            snow_added_m3 += snow_vol;
            melted_m3 += melted;
        }

        remaining -= dt_sub;
    }

    Ok(SiaResult {
        ice,
        snow_added_m3,
        melted_m3,
        edge_out_m3,
    })
}

/// Step a persistent 2D glacier field `ice` (m) on bed `z` (m) for `dt_yr` years using the
/// Shallow Ice Approximation. Returns `(ice_out, snow_added_m3, melted_m3, edge_out_m3)`.
#[pyfunction]
#[pyo3(signature = (z, ice, nx, dx, dt_yr, precip, sea_level_t_c, lapse_k_per_m, table_t0, table_dt, snow_frac_table, melt_table, gravity_m_s2 = EARTH_GRAVITY_M_S2))]
#[allow(clippy::too_many_arguments, clippy::type_complexity)]
pub fn range_glacier_sia_step_rs<'py>(
    py: Python<'py>,
    z: PyReadonlyArray1<'py, f64>,
    ice: PyReadonlyArray1<'py, f64>,
    nx: usize,
    dx: f64,
    dt_yr: f64,
    precip: PyReadonlyArray1<'py, f64>,
    sea_level_t_c: f64,
    lapse_k_per_m: f64,
    table_t0: f64,
    table_dt: f64,
    snow_frac_table: PyReadonlyArray1<'py, f64>,
    melt_table: PyReadonlyArray1<'py, f64>,
    gravity_m_s2: f64,
) -> PyResult<(Bound<'py, PyArray1<f64>>, f64, f64, f64)> {
    let z_sl = z.as_slice()?;
    let ice_sl = ice.as_slice()?;
    let p_sl = precip.as_slice()?;
    let n = z_sl.len();
    if nx < 3 || !n.is_multiple_of(nx) || n / nx < 3 {
        return Err(PyValueError::new_err("grid must be at least 3 x 3"));
    }
    if ice_sl.len() != n || p_sl.len() != n {
        return Err(PyValueError::new_err("ice and precip must match z in length"));
    }
    if dx <= 0.0 || dt_yr < 0.0 || table_dt <= 0.0 {
        return Err(PyValueError::new_err("dx and table_dt must be positive, dt_yr non-negative"));
    }
    if !gravity_m_s2.is_finite() || gravity_m_s2 <= 0.0 {
        return Err(PyValueError::new_err("gravity_m_s2 must be finite and positive"));
    }
    let sf = snow_frac_table.as_slice()?;
    let mt = melt_table.as_slice()?;
    if sf.len() < 2 || sf.len() != mt.len() {
        return Err(PyValueError::new_err("snow/melt tables must have matching length >= 2"));
    }
    let ice_vec = ice_sl.iter().map(|&v| v.max(0.0)).collect();
    let ny = n / nx;
    let out = py
        .detach(|| {
            step_sia_2d(
                z_sl,
                ice_vec,
                nx,
                ny,
                dx,
                dt_yr,
                p_sl,
                sea_level_t_c,
                lapse_k_per_m,
                table_t0,
                table_dt,
                sf,
                mt,
                gravity_m_s2,
            )
        })
        .map_err(PyValueError::new_err)?;
    Ok((
        PyArray1::from_vec(py, out.ice),
        out.snow_added_m3,
        out.melted_m3,
        out.edge_out_m3,
    ))
}
