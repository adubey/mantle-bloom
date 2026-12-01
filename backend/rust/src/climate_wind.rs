//! Production HEALPix seasonal wind engine for RFC 0022 Phase 1 (#1112).
use numpy::{
    ndarray::Array2, PyArray1, PyArray2, PyReadonlyArray1, PyReadonlyArray2, PyReadonlyArray3,
    PyUntypedArrayMethods,
};
use pyo3::exceptions::{PyNotImplementedError, PyValueError};
use pyo3::prelude::*;
use rayon::prelude::*;

const CORIOLIS_OMEGA_RAD_S: f64 = 7.2921e-5;
const AIR_DENSITY_KG_M3: f64 = 1.2;
const BASE_DRAG_PER_S: f64 = 2e-5;
const BOUNDARY_LAYER_DEPTH_M: f64 = 1000.0;
const NEWTON_DRAG_ITERS: usize = 7;
const BLOCKING_FROUDE_SCALE: f64 = 0.01;
const MIN_RELIEF_M: f64 = 50.0;
const MAX_BLOCKING_FACTOR: f64 = 0.85;
const BASE_PRESSURE_PA: f64 = 101300.0;

#[repr(u8)]
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum WindModel {
    HybridBeltThermal = 0,
    KinematicBeltThermal = 1,
    DiagnosticWrapped = 2,
}

impl TryFrom<u8> for WindModel {
    type Error = &'static str;

    fn try_from(value: u8) -> Result<Self, Self::Error> {
        match value {
            0 => Ok(Self::HybridBeltThermal),
            1 => Ok(Self::KinematicBeltThermal),
            2 => Ok(Self::DiagnosticWrapped),
            _ => Err("unknown WindModel code"),
        }
    }
}

fn gaussian(x: f64, center: f64, width: f64) -> f64 {
    (-0.5 * ((x - center) / width).powi(2)).exp()
}

fn gaussian_pair(x: f64, center: f64, width: f64) -> f64 {
    gaussian(x, center, width) + gaussian(x, -center, width)
}

pub fn zonal_pressure_pa(
    z: f64,
    declination_rad: f64,
    thermal_anomaly_k: f64,
    thermal_pa_per_k: f64,
) -> f64 {
    BASE_PRESSURE_PA
        - 468.75 * gaussian(z, (0.25 * declination_rad).sin(), 0.24)
        + 975.0 * gaussian_pair(z, 30.0_f64.to_radians().sin(), 0.18)
        - 656.25 * gaussian_pair(z, 60.0_f64.to_radians().sin(), 0.12)
        + 187.5 * gaussian_pair(z, 88.0_f64.to_radians().sin(), 0.04)
        - thermal_pa_per_k * thermal_anomaly_k
}

struct StencilGeometry<'a> {
    n: usize,
    width: usize,
    nb: &'a [i64],
    valid: &'a [bool],
    dx: &'a [f32],
    dy: &'a [f32],
    inv: &'a [f32],
}

pub fn least_squares_gradient(
    field: &[f64],
    width: usize,
    nb: &[i64],
    valid: &[bool],
    dx: &[f32],
    dy: &[f32],
    inv: &[f32],
) -> (Vec<f64>, Vec<f64>) {
    let n = field.len();
    let mut gx = vec![0.0; n];
    let mut gy = vec![0.0; n];
    gx.par_iter_mut()
        .zip(gy.par_iter_mut())
        .enumerate()
        .for_each(|(i, (gx_i, gy_i))| {
            let (mut x, mut y) = (0.0_f64, 0.0_f64);
            let row = i * width;
            for k in 0..width {
                let t = row + k;
                if valid[t] {
                    let d = field[nb[t] as usize] - field[i];
                    x += dx[t] as f64 * d;
                    y += dy[t] as f64 * d;
                }
            }
            let inv_row = 4 * i;
            *gx_i = inv[inv_row] as f64 * x + inv[inv_row + 1] as f64 * y;
            *gy_i = inv[inv_row + 2] as f64 * x + inv[inv_row + 3] as f64 * y;
        });
    (gx, gy)
}

#[allow(clippy::too_many_arguments)]
pub fn solve_pixel_balance(
    px: f64,
    py: f64,
    z: f64,
    cd: f64,
    rot_c: f64,
    rot_s: f64,
    eddy: f64,
    ridge_height: f64,
    relief_x: f64,
    relief_y: f64,
) -> (f64, f64, f64, f64) {
    let f = 2.0 * CORIOLIS_OMEGA_RAD_S * z;
    let force = px.hypot(py) / AIR_DENSITY_KG_M3;
    let mut speed = force / f.hypot(BASE_DRAG_PER_S);
    for _ in 0..NEWTON_DRAG_ITERS {
        let drag = BASE_DRAG_PER_S + cd * speed / BOUNDARY_LAYER_DEPTH_M;
        let norm = f.hypot(drag);
        let denom = norm + speed * drag * cd / BOUNDARY_LAYER_DEPTH_M / norm;
        speed = (speed - (speed * norm - force) / denom).max(0.0);
    }
    let drag = BASE_DRAG_PER_S + cd * speed / BOUNDARY_LAYER_DEPTH_M;
    let norm = f.hypot(drag);
    let residual = (speed * norm - force).abs() / force.max(1e-12);
    let den = AIR_DENSITY_KG_M3 * (f * f + drag * drag);
    let mut u = -(drag * px + f * py) / den;
    let mut v = -(drag * py - f * px) / den;

    let slope = relief_x.hypot(relief_y);
    if slope > 1e-12 {
        let nx = relief_x / slope;
        let ny = relief_y / slope;
        let into = u * nx + v * ny;
        if into > 0.0 {
            let blocked =
                (1.0 - speed / (BLOCKING_FROUDE_SCALE * ridge_height.max(MIN_RELIEF_M)))
                    .clamp(0.0, 1.0);
            let reduction = MAX_BLOCKING_FACTOR * blocked * into;
            u -= reduction * nx;
            v -= reduction * ny;
        }
    }

    (
        u * rot_c + v * rot_s,
        -u * rot_s + v * rot_c,
        u.hypot(v).hypot(eddy),
        residual,
    )
}

#[allow(clippy::too_many_arguments)]
fn solve_season_core(
    declination_rad: f64,
    thermal_anomaly: &[f64],
    z: &[f64],
    cd: &[f64],
    rot_c: &[f64],
    rot_s: &[f64],
    eddy: &[f64],
    ridge_height: &[f64],
    relief_x: &[f64],
    relief_y: &[f64],
    geom: &StencilGeometry<'_>,
    thermal_pa_per_k: f64,
) -> (Vec<f64>, Vec<f64>, Vec<f64>, f64) {
    let n = geom.n;
    let pressure: Vec<f64> = (0..n)
        .into_par_iter()
        .map(|i| zonal_pressure_pa(z[i], declination_rad, thermal_anomaly[i], thermal_pa_per_k))
        .collect();
    let (px, py) = least_squares_gradient(
        &pressure,
        geom.width,
        geom.nb,
        geom.valid,
        geom.dx,
        geom.dy,
        geom.inv,
    );

    let mut u = vec![0.0; n];
    let mut v = vec![0.0; n];
    let mut u_eff = vec![0.0; n];
    let max_res = (0..n)
        .into_par_iter()
        .zip(u.par_iter_mut())
        .zip(v.par_iter_mut())
        .zip(u_eff.par_iter_mut())
        .map(|(((i, u_i), v_i), eff_i)| {
            let (out_u, out_v, out_eff, res) = solve_pixel_balance(
                px[i],
                py[i],
                z[i],
                cd[i],
                rot_c[i],
                rot_s[i],
                eddy[i],
                ridge_height[i],
                relief_x[i],
                relief_y[i],
            );
            *u_i = out_u;
            *v_i = out_v;
            *eff_i = out_eff;
            res
        })
        .reduce(|| 0.0_f64, f64::max);

    (u, v, u_eff, max_res)
}

#[pyfunction]
#[allow(clippy::too_many_arguments)]
pub fn compute_seasonal_winds_rs<'py>(
    py: Python<'py>,
    model: u8,
    declinations: PyReadonlyArray1<'py, f64>,
    thermal_anomalies: PyReadonlyArray2<'py, f64>,
    z: PyReadonlyArray1<'py, f64>,
    cd: PyReadonlyArray1<'py, f64>,
    rot_c: PyReadonlyArray1<'py, f64>,
    rot_s: PyReadonlyArray1<'py, f64>,
    eddy: PyReadonlyArray1<'py, f64>,
    terrain: PyReadonlyArray1<'py, f64>,
    ridge_height: PyReadonlyArray1<'py, f64>,
    neighbours: PyReadonlyArray2<'py, i64>,
    valid: PyReadonlyArray2<'py, bool>,
    dx: PyReadonlyArray2<'py, f32>,
    dy: PyReadonlyArray2<'py, f32>,
    inv: PyReadonlyArray3<'py, f32>,
    thermal_pa_per_k: f64,
) -> PyResult<(
    Bound<'py, PyArray2<f64>>,
    Bound<'py, PyArray2<f64>>,
    Bound<'py, PyArray2<f64>>,
    Bound<'py, PyArray1<f64>>,
)> {
    let model = WindModel::try_from(model).map_err(PyValueError::new_err)?;
    if model != WindModel::HybridBeltThermal {
        return Err(PyNotImplementedError::new_err(
            "only WindModel::HybridBeltThermal (W1) is implemented for the MVP",
        ));
    }

    let k = declinations.len();
    let n = z.len();
    let ns = neighbours.shape();
    if k == 0
        || n == 0
        || thermal_anomalies.shape() != [k, n]
        || [
            cd.len(),
            rot_c.len(),
            rot_s.len(),
            eddy.len(),
            terrain.len(),
            ridge_height.len(),
        ]
        .iter()
        .any(|&len| len != n)
        || ns[0] != n
        || ns[1] == 0
        || valid.shape() != ns
        || dx.shape() != ns
        || dy.shape() != ns
        || inv.shape() != [n, 2, 2]
        || !thermal_pa_per_k.is_finite()
    {
        return Err(PyValueError::new_err("invalid seasonal wind input shapes"));
    }

    let declinations = declinations.as_slice()?.to_vec();
    if declinations.iter().any(|d| !d.is_finite()) {
        return Err(PyValueError::new_err("declinations must be finite"));
    }
    let thermal_anomalies = thermal_anomalies.as_slice()?.to_vec();
    let z = z.as_slice()?.to_vec();
    let cd = cd.as_slice()?.to_vec();
    let rot_c = rot_c.as_slice()?.to_vec();
    let rot_s = rot_s.as_slice()?.to_vec();
    let eddy = eddy.as_slice()?.to_vec();
    let terrain = terrain.as_slice()?.to_vec();
    let ridge_height = ridge_height.as_slice()?.to_vec();
    let nb = neighbours.as_slice()?.to_vec();
    let valid_slice = valid.as_slice()?.to_vec();
    let dx = dx.as_slice()?.to_vec();
    let dy = dy.as_slice()?.to_vec();
    let inv = inv.as_slice()?.to_vec();
    let width = ns[1];

    if nb
        .iter()
        .zip(valid_slice.iter())
        .any(|(&j, &ok)| ok && (j < 0 || j as usize >= n))
    {
        return Err(PyValueError::new_err("invalid HEALPix neighbour index"));
    }

    let results: Vec<(Vec<f64>, Vec<f64>, Vec<f64>, f64)> = py.detach(move || {
        let geom = StencilGeometry {
            n,
            width,
            nb: &nb,
            valid: &valid_slice,
            dx: &dx,
            dy: &dy,
            inv: &inv,
        };
        let (relief_x, relief_y) = least_squares_gradient(
            &terrain,
            geom.width,
            geom.nb,
            geom.valid,
            geom.dx,
            geom.dy,
            geom.inv,
        );
        declinations
            .par_iter()
            .enumerate()
            .map(|(season_idx, &dec)| {
                let thermal_slice = &thermal_anomalies[season_idx * n..(season_idx + 1) * n];
                solve_season_core(
                    dec,
                    thermal_slice,
                    &z,
                    &cd,
                    &rot_c,
                    &rot_s,
                    &eddy,
                    &ridge_height,
                    &relief_x,
                    &relief_y,
                    &geom,
                    thermal_pa_per_k,
                )
            })
            .collect()
    });

    let mut u_flat = Vec::with_capacity(k * n);
    let mut v_flat = Vec::with_capacity(k * n);
    let mut eff_flat = Vec::with_capacity(k * n);
    let mut residuals = Vec::with_capacity(k);
    for (u_s, v_s, eff_s, res) in results {
        u_flat.extend_from_slice(&u_s);
        v_flat.extend_from_slice(&v_s);
        eff_flat.extend_from_slice(&eff_s);
        residuals.push(res);
    }

    let u_arr = Array2::from_shape_vec((k, n), u_flat).expect("k*n elements");
    let v_arr = Array2::from_shape_vec((k, n), v_flat).expect("k*n elements");
    let eff_arr = Array2::from_shape_vec((k, n), eff_flat).expect("k*n elements");

    Ok((
        PyArray2::from_owned_array(py, u_arr),
        PyArray2::from_owned_array(py, v_arr),
        PyArray2::from_owned_array(py, eff_arr),
        PyArray1::from_vec(py, residuals),
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn wind_model_enum_conversion() {
        assert_eq!(WindModel::try_from(0), Ok(WindModel::HybridBeltThermal));
        assert_eq!(WindModel::try_from(1), Ok(WindModel::KinematicBeltThermal));
        assert_eq!(WindModel::try_from(2), Ok(WindModel::DiagnosticWrapped));
        assert!(WindModel::try_from(3).is_err());
    }

    #[test]
    fn zero_gradient_gives_zero_wind_and_eddy_floor() {
        for z in [-1.0, 0.0, 0.5, 1.0] {
            let (u, v, eff, res) =
                solve_pixel_balance(0.0, 0.0, z, 0.001367, 1.0, 0.0, 2.3, 0.0, 0.0, 0.0);
            assert_eq!(u, 0.0);
            assert_eq!(v, 0.0);
            assert!((eff - 2.3).abs() < 1e-15);
            assert_eq!(res, 0.0);
        }
    }

    #[test]
    fn drag_balance_closes_residual_across_latitudes_and_equator() {
        // Equatorward pressure increase (py < 0 in NH, py > 0 in SH) drives westerlies (u > 0).
        for (z, py) in [(-0.7, 0.002), (0.0, 0.001), (0.5, -0.002), (0.95, -0.002)] {
            let (u, _v, eff, res) =
                solve_pixel_balance(0.0, py, z, 0.001367, 1.0, 0.0, 1.8, 0.0, 0.0, 0.0);
            assert!(res < 1e-12, "residual {res} exceeded 1e-12 at z={z}");
            if z != 0.0 {
                assert!(u > 0.0, "expected westerly u > 0 at z={z}, got {u}");
            }
            assert!(eff >= 1.8);
        }
    }

    #[test]
    fn orographic_blocking_reduces_upslope_and_preserves_downslope() {
        let (u_flat, v_flat, _, _) =
            solve_pixel_balance(0.0, -0.002, 0.5, 0.001367, 1.0, 0.0, 2.0, 0.0, 0.0, 0.0);
        assert!(u_flat > 0.0);
        // Upslope terrain gradient pointing +x opposes +u wind.
        let (u_up, _, _, _) =
            solve_pixel_balance(0.0, -0.002, 0.5, 0.001367, 1.0, 0.0, 2.0, 3000.0, 0.01, 0.0);
        assert!(u_up < u_flat && u_up >= 0.0);
        // Downslope terrain gradient (-x) leaves wind unchanged.
        let (u_down, v_down, _, _) =
            solve_pixel_balance(0.0, -0.002, 0.5, 0.001367, 1.0, 0.0, 2.0, 3000.0, -0.01, 0.0);
        assert!((u_down - u_flat).abs() < 1e-15);
        assert!((v_down - v_flat).abs() < 1e-15);
    }

    #[test]
    fn basis_rotation_preserves_vector_magnitude() {
        let theta = 0.73_f64;
        let (u0, v0, eff0, _) = solve_pixel_balance(
            -0.001, 0.0015, 0.6, 0.0014, 1.0, 0.0, 2.2, 0.0, 0.0, 0.0,
        );
        let (u1, v1, eff1, _) = solve_pixel_balance(
            -0.001,
            0.0015,
            0.6,
            0.0014,
            theta.cos(),
            theta.sin(),
            2.2,
            0.0,
            0.0,
            0.0,
        );
        assert!((u0.hypot(v0) - u1.hypot(v1)).abs() < 1e-14);
        assert!((eff0 - eff1).abs() < 1e-14);
    }

    #[test]
    fn least_squares_gradient_recovers_linear_plane() {
        // Single node 0 surrounded by 4 orthogonal neighbours at +/- 1000 m.
        let width = 4;
        let n = 5;
        let mut nb = vec![0_i64; n * width];
        let mut valid = vec![false; n * width];
        let mut dx = vec![0.0_f32; n * width];
        let mut dy = vec![0.0_f32; n * width];
        let mut inv = vec![0.0_f32; n * 4];
        let offsets = [(1, 1000.0_f32, 0.0_f32), (2, -1000.0, 0.0), (3, 0.0, 1000.0), (4, 0.0, -1000.0)];
        for (k, (j, ox, oy)) in offsets.into_iter().enumerate() {
            nb[k] = j as i64;
            valid[k] = true;
            dx[k] = ox;
            dy[k] = oy;
        }
        inv[0] = 1.0 / (2.0 * 1000.0_f32 * 1000.0_f32);
        inv[3] = inv[0];
        // f(x, y) = 3e-3 * x - 2e-3 * y
        let field = vec![0.0, 3.0, -3.0, -2.0, 2.0];
        let (gx, gy) = least_squares_gradient(&field, width, &nb, &valid, &dx, &dy, &inv);
        assert!((gx[0] - 3e-3).abs() < 1e-9);
        assert!((gy[0] + 2e-3).abs() < 1e-9);
    }
}
