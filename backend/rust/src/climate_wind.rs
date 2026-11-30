//! Standalone seasonal wind diagnostic for RFC 0022 G1.

use numpy::{IntoPyArray, PyArray2, PyReadonlyArray1, PyReadonlyArray2};
use pyo3::prelude::*;
use rayon::prelude::*;

const EARTH_RADIUS_M: f64 = 6_371_000.0;
const OMEGA: f64 = 7.2921e-5;
const AIR_DENSITY: f64 = 1.2;
const PBL_DEPTH_M: f64 = 1000.0;
const MIN_DRAG_S: f64 = 2.0e-5;
const BRUNT_VAISALA_S: f64 = 0.01;

fn gaussian(x: f64, center: f64, width: f64) -> f64 {
    let z = (x - center) / width;
    (-0.5 * z * z).exp()
}

fn pressure_belt(lat_deg: f64, itcz_deg: f64) -> f64 {
    let pair = |center, width| gaussian(lat_deg, center, width) + gaussian(lat_deg, -center, width);
    101_300.0 - 375.0 * gaussian(lat_deg, itcz_deg, 14.0) + 780.0 * pair(30.0, 11.0)
        - 525.0 * pair(60.0, 11.0)
        + 150.0 * pair(88.0, 8.0)
}

fn smooth_field(
    source: &[f64],
    lat: &[f64],
    height: usize,
    width: usize,
    distance: f64,
) -> Vec<f64> {
    let dlat = std::f64::consts::PI / height as f64;
    let dlon = 2.0 * std::f64::consts::PI / width as f64;
    let offset = (distance / (EARTH_RADIUS_M * dlat)).round().max(1.0) as usize;
    let mut smooth = source.to_vec();
    let mut next = vec![0.0; source.len()];
    for _ in 0..4 {
        next.par_chunks_mut(width).enumerate().for_each(|(r, row)| {
            let rn = r.saturating_sub(offset);
            let rs = (r + offset).min(height - 1);
            let cos_phi = lat[r].to_radians().cos().abs().max(0.05);
            let dx = (distance / (EARTH_RADIUS_M * cos_phi * dlon))
                .round()
                .clamp(1.0, (width / 2) as f64) as usize;
            for c in 0..width {
                row[c] = (4.0 * smooth[r * width + c]
                    + smooth[r * width + (c + width - dx) % width]
                    + smooth[r * width + (c + dx) % width]
                    + smooth[rn * width + c]
                    + smooth[rs * width + c])
                    / 8.0;
            }
        });
        std::mem::swap(&mut smooth, &mut next);
    }
    smooth
}

fn roughness(is_ocean: bool, elevation_m: f64) -> f64 {
    if is_ocean {
        2.0e-4
    } else {
        0.03 + 0.77 * (elevation_m.max(0.0) / 4000.0).clamp(0.0, 1.0)
    }
}

fn drag_coefficient(z0: f64) -> f64 {
    (0.4 / (10.0 / z0.max(1.0e-6)).ln()).powi(2)
}

fn solve_speed(grad_norm: f64, f: f64, cd: f64) -> (f64, f64) {
    let forcing = grad_norm / AIR_DENSITY;
    let drag_slope = cd / PBL_DEPTH_M;
    let residual =
        |speed: f64| speed * (f * f + (MIN_DRAG_S + drag_slope * speed).powi(2)).sqrt() - forcing;
    if f.abs() < 1.0e-9 {
        let speed = 2.0 * forcing
            / (MIN_DRAG_S + (MIN_DRAG_S * MIN_DRAG_S + 4.0 * drag_slope * forcing).sqrt());
        return (speed, residual(speed).abs() / forcing.max(1.0e-12));
    }
    let mut lo = 0.0;
    let mut hi = (forcing / MIN_DRAG_S).max(1.0);
    let mut speed = (forcing / (f * f + MIN_DRAG_S * MIN_DRAG_S).sqrt()).clamp(lo, hi);
    for _ in 0..12 {
        let drag = MIN_DRAG_S + drag_slope * speed;
        let norm = (f * f + drag * drag).sqrt();
        let value = speed * norm - forcing;
        if value.abs() / forcing.max(1.0e-12) < 1.0e-13 {
            break;
        }
        if value > 0.0 {
            hi = speed;
        } else {
            lo = speed;
        }
        let derivative = norm + speed * drag * drag_slope / norm;
        let candidate = speed - value / derivative;
        speed = if candidate.is_finite() && candidate > lo && candidate < hi {
            candidate
        } else {
            0.5 * (lo + hi)
        };
    }
    let rel = residual(speed).abs() / forcing.max(1.0e-12);
    (speed, rel)
}

/// Compute one seasonal W1 wind field. Inputs are (H, W) equirectangular fields; latitude
/// runs north to south and longitude is periodic. Returns u, v, U_eff, pressure, and the
/// maximum relative drag-force residual.
#[pyfunction]
pub fn compute_seasonal_winds_rs<'py>(
    py: Python<'py>,
    lat_deg: PyReadonlyArray1<'py, f64>,
    elevation_m: PyReadonlyArray2<'py, f64>,
    surface_temp_c: PyReadonlyArray2<'py, f64>,
    is_ocean: PyReadonlyArray2<'py, bool>,
    declination_rad: f64,
    thermal_pressure_pa_per_k: f64,
) -> PyResult<(
    Bound<'py, PyArray2<f64>>,
    Bound<'py, PyArray2<f64>>,
    Bound<'py, PyArray2<f64>>,
    Bound<'py, PyArray2<f64>>,
    f64,
)> {
    let lat = lat_deg.as_array();
    let elevation = elevation_m.as_array();
    let temp = surface_temp_c.as_array();
    let ocean = is_ocean.as_array();
    let (height, width) = elevation.dim();
    if height < 3
        || width < 3
        || lat.len() != height
        || temp.dim() != (height, width)
        || ocean.dim() != (height, width)
    {
        return Err(pyo3::exceptions::PyValueError::new_err(
            "seasonal wind shape mismatch",
        ));
    }
    let result = py.detach(|| {
        let dlat = std::f64::consts::PI / height as f64;
        let dlon = 2.0 * std::f64::consts::PI / width as f64;
        let itcz = 0.55 * declination_rad.to_degrees();
        let mut source = vec![0.0; height * width];
        let mut zonal = vec![0.0; height];
        source.par_iter_mut().enumerate().for_each(|(i, value)| {
            let r = i / width;
            let c = i % width;
            // Convert land temperature to a sea-level thermal potential before smoothing.
            *value = temp[[r, c]]
                + if ocean[[r, c]] {
                    0.0
                } else {
                    0.0065 * elevation[[r, c]].max(0.0)
                };
        });
        let lat_values: Vec<f64> = lat.iter().copied().collect();
        let smooth = smooth_field(&source, &lat_values, height, width, 1_000_000.0);
        let terrain: Vec<f64> = elevation.iter().map(|x| x.max(0.0)).collect();
        let regional_terrain = smooth_field(&terrain, &lat_values, height, width, 500_000.0);
        let slope_terrain = smooth_field(&terrain, &lat_values, height, width, 250_000.0);
        zonal.par_iter_mut().enumerate().for_each(|(r, value)| {
            *value = (0..width).map(|c| smooth[r * width + c]).sum::<f64>() / width as f64;
        });
        let mut pressure = vec![0.0; height * width];
        pressure.par_iter_mut().enumerate().for_each(|(i, value)| {
            let r = i / width;
            *value =
                pressure_belt(lat[r], itcz) - thermal_pressure_pa_per_k * (smooth[i] - zonal[r]);
        });
        let mut u = vec![0.0; height * width];
        let mut v = vec![0.0; height * width];
        let mut u_eff = vec![0.0; height * width];
        let max_residual = u
            .par_iter_mut()
            .zip(v.par_iter_mut())
            .zip(u_eff.par_iter_mut())
            .enumerate()
            .map(|(i, ((east_out, north_out), ueff_out))| {
                let r = i / width;
                let phi = lat[r].to_radians();
                let cos_phi = phi.cos().abs().max(0.05);
                let rn = r.saturating_sub(1);
                let rs = (r + 1).min(height - 1);
                let dy = if rn == rs {
                    EARTH_RADIUS_M * dlat
                } else {
                    EARTH_RADIUS_M * dlat * (rs - rn) as f64
                };
                let f = 2.0 * OMEGA * phi.sin();
                let c = i % width;
                let cw = (c + width - 1) % width;
                let ce = (c + 1) % width;
                let dpdx = (pressure[r * width + ce] - pressure[r * width + cw])
                    / (2.0 * EARTH_RADIUS_M * cos_phi * dlon);
                let dpdy = (pressure[rn * width + c] - pressure[rs * width + c]) / dy;
                let grad = dpdx.hypot(dpdy);
                let cd = drag_coefficient(roughness(ocean[[r, c]], elevation[[r, c]]));
                let (speed, residual) = solve_speed(grad, f, cd);
                let drag = MIN_DRAG_S + cd * speed / PBL_DEPTH_M;
                let denom = AIR_DENSITY * (f * f + drag * drag);
                let mut east = -(drag * dpdx + f * dpdy) / denom;
                let mut north = -(drag * dpdy - f * dpdx) / denom;

                // Froude blocking only removes the uphill component; low barriers remain
                // unblocked and high relief redirects most impinging flow along the contour.
                let gx = (slope_terrain[r * width + ce] - slope_terrain[r * width + cw])
                    / (2.0 * EARTH_RADIUS_M * cos_phi * dlon);
                let gy = (slope_terrain[rn * width + c] - slope_terrain[rs * width + c]) / dy;
                let slope = gx.hypot(gy);
                let h = (terrain[i] - regional_terrain[i]).max(0.0);
                let fr = speed / (BRUNT_VAISALA_S * h.max(50.0));
                let blocked = (1.0 - fr).clamp(0.0, 1.0);
                if slope > 1.0e-12 {
                    let nx = gx / slope;
                    let ny = gy / slope;
                    let into = east * nx + north * ny;
                    if into > 0.0 {
                        let along = -east * ny + north * nx;
                        let blocked_e = -along * ny + 0.15 * into * nx;
                        let blocked_n = along * nx + 0.15 * into * ny;
                        east = (1.0 - blocked) * east + blocked * blocked_e;
                        north = (1.0 - blocked) * north + blocked * blocked_n;
                    }
                }
                *east_out = east;
                *north_out = north;
                let abs_lat = lat[r].abs();
                let storm = gaussian(abs_lat, 52.0, 14.0);
                let eddy = 1.5 + 3.5 * storm;
                *ueff_out = east.hypot(north).hypot(eddy).max(1.0);
                residual
            })
            .reduce(|| 0.0, f64::max);
        let to_array = |values: Vec<f64>| {
            numpy::ndarray::Array2::from_shape_vec((height, width), values).unwrap()
        };
        (
            to_array(u),
            to_array(v),
            to_array(u_eff),
            to_array(pressure),
            max_residual,
        )
    });
    Ok((
        result.0.into_pyarray(py),
        result.1.into_pyarray(py),
        result.2.into_pyarray(py),
        result.3.into_pyarray(py),
        result.4,
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pressure_belt_has_trade_and_westerly_gradients() {
        let step = 0.01;
        let trade = pressure_belt(20.0 + step, 0.0) - pressure_belt(20.0 - step, 0.0);
        let westerly = pressure_belt(40.0 + step, 0.0) - pressure_belt(40.0 - step, 0.0);
        assert!(trade > 0.0, "trade-belt pressure rises poleward");
        assert!(westerly < 0.0, "westerly-belt pressure falls poleward");
    }

    #[test]
    fn drag_solver_closes_momentum_balance() {
        let (speed, residual) = solve_speed(0.01, 1.0e-4, drag_coefficient(2.0e-4));
        assert!(speed > 0.0);
        assert!(residual < 1.0e-12);
        let (equatorial_speed, equatorial_residual) =
            solve_speed(0.01, 0.0, drag_coefficient(2.0e-4));
        assert!(equatorial_speed > 0.0);
        assert!(equatorial_residual < 1.0e-12);
    }
}
