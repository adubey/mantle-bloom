//! Geometry primitives for the wind and current streamline renderer (#1043).
use numpy::{PyReadonlyArray2, PyReadwriteArray2, PyUntypedArrayMethods};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use std::f64::consts::PI;

#[pyfunction]
pub fn stamp_flow_distance_rs(
    mut distance: PyReadwriteArray2<'_, f64>,
    path: PyReadonlyArray2<'_, f64>,
    radius: f64,
) -> PyResult<()> {
    let shape = distance.shape();
    let (h, w) = (shape[0], shape[1]);
    if h == 0
        || w == 0
        || path.shape()[1] != 3
        || !radius.is_finite()
        || !(0.0..=PI).contains(&radius)
    {
        return Err(PyValueError::new_err(
            "invalid occupancy grid, path or radius",
        ));
    }
    let path = path.as_array();
    let mut distance = distance.as_array_mut();
    let (dlat, dlon) = (PI / h as f64, 2.0 * PI / w as f64);
    let cos_radius = radius.cos();
    for p in path.rows() {
        let lat = p[2].clamp(-1.0, 1.0).asin();
        let lon = p[1].atan2(p[0]);
        let lo = (((PI / 2.0 - lat - radius) / dlat) as isize).max(0);
        let hi = (((PI / 2.0 - lat + radius) / dlat) as isize).min(h as isize - 1);
        let half = if lat.abs() + radius >= PI / 2.0 {
            PI
        } else {
            (radius.sin() / lat.cos()).min(1.0).asin()
        };
        let (clo, chi) = if half >= PI {
            (0, w as isize - 1)
        } else {
            (
                ((lon - half + PI) / dlon).floor() as isize,
                ((lon + half + PI) / dlon).floor() as isize,
            )
        };
        for row in lo..=hi {
            let cell_lat = PI / 2.0 - (row as f64 + 0.5) * dlat;
            for c in clo..=chi {
                let col = c.rem_euclid(w as isize) as usize;
                let cell_lon = -PI + (col as f64 + 0.5) * dlon;
                let dot = cell_lat.cos() * cell_lon.cos() * p[0]
                    + cell_lat.cos() * cell_lon.sin() * p[1]
                    + cell_lat.sin() * p[2];
                if dot >= cos_radius {
                    let angle = dot.min(1.0).acos();
                    if angle < distance[[row as usize, col]] {
                        distance[[row as usize, col]] = angle;
                    }
                }
            }
        }
    }
    Ok(())
}

use numpy::ndarray::{ArrayView2, ArrayView3};
use numpy::{PyReadonlyArray1, PyReadonlyArray3, PyReadwriteArray1};

type Point = [f64; 3];
fn latlon(p: Point) -> (f64, f64) {
    (p[2].clamp(-1.0, 1.0).asin(), p[1].atan2(p[0]))
}
fn bilinear(field: ArrayView2<'_, f64>, lat: f64, lon: f64) -> f64 {
    let (h, w) = field.dim();
    let fr = (PI / 2.0 - lat) / PI * h as f64 - 0.5;
    let fc = (lon + PI) / (2.0 * PI) * w as f64 - 0.5;
    let rf = fr.floor();
    let mut tr = fr - rf;
    let r0 = if rf < 0.0 {
        tr = 0.0;
        0
    } else if rf >= (h - 1) as f64 {
        tr = 0.0;
        h - 1
    } else {
        rf as usize
    };
    let r1 = (r0 + 1).min(h - 1);
    let cf = fc.floor();
    let tc = fc - cf;
    let c0 = (cf as isize).rem_euclid(w as isize) as usize;
    let c1 = (c0 + 1) % w;
    (1.0 - tr) * ((1.0 - tc) * field[[r0, c0]] + tc * field[[r0, c1]])
        + tr * ((1.0 - tc) * field[[r1, c0]] + tc * field[[r1, c1]])
}
fn direction(fields: ArrayView3<'_, f64>, p: Point, sign: f64, floors: &[f64]) -> (Point, f64) {
    let (lat, lon) = latlon(p);
    let sample = |i| bilinear(fields.index_axis(numpy::ndarray::Axis(0), i), lat, lon);
    let (u, v, coast) = (sample(0), sample(1), sample(3));
    let speed = u.hypot(v);
    if sample(2) < 0.5 || speed < floors[0] + (floors[1] - floors[0]) * coast {
        return ([0.0; 3], coast);
    }
    let (slat, clat) = lat.sin_cos();
    let (slon, clon) = lon.sin_cos();
    (
        [
            sign * (-u * slon - v * slat * clon) / speed,
            sign * (u * clon - v * slat * slon) / speed,
            sign * v * clat / speed,
        ],
        coast,
    )
}
fn advance(p: Point, d: Point, h: f64) -> Point {
    let q = [p[0] + h * d[0], p[1] + h * d[1], p[2] + h * d[2]];
    let norm = (q[0] * q[0] + q[1] * q[1] + q[2] * q[2]).sqrt();
    [q[0] / norm, q[1] / norm, q[2] / norm]
}
fn lookup(distance: ArrayView2<'_, f64>, p: Point) -> f64 {
    let (lat, lon) = latlon(p);
    let (h, w) = distance.dim();
    let row = (((PI / 2.0 - lat) / PI * h as f64) as usize).min(h - 1);
    let col = (((lon + PI) / (2.0 * PI) * w as f64) as usize).min(w - 1);
    distance[[row, col]]
}
#[pyfunction]
#[allow(clippy::too_many_arguments)]
pub fn trace_flow_rs(
    seed: PyReadonlyArray1<'_, f64>,
    sign: f64,
    fields: PyReadonlyArray3<'_, f64>,
    distance: PyReadonlyArray2<'_, f64>,
    steps: PyReadonlyArray1<'_, f64>,
    max_length: f64,
    turn_limits: PyReadonlyArray1<'_, f64>,
    limits: PyReadonlyArray1<'_, f64>,
    floors: PyReadonlyArray1<'_, f64>,
    mut out: PyReadwriteArray2<'_, f64>,
    mut out_coast: PyReadwriteArray1<'_, f64>,
) -> PyResult<(usize, f64, f64, f64)> {
    let seed = seed.as_slice()?;
    let steps = steps.as_slice()?;
    let turn_limits = turn_limits.as_slice()?;
    let limits = limits.as_slice()?;
    let floors = floors.as_slice()?;
    let shape = fields.shape();
    let dshape = distance.shape();
    let oshape = out.shape();
    if seed.len() != 3
        || steps.len() != 2
        || turn_limits.len() != 2
        || limits.len() != 3
        || floors.len() != 2
        || shape[0] != 4
        || shape[1] == 0
        || shape[2] == 0
        || dshape[0] == 0
        || dshape[1] == 0
        || oshape[0] == 0
        || oshape[1] != 3
        || out_coast.len() != oshape[0]
    {
        return Err(PyValueError::new_err("invalid streamline array shapes"));
    }
    let fields = fields.as_array();
    let distance = distance.as_array();
    let mut out = out.as_array_mut();
    let mut out_coast = out_coast.as_array_mut();
    let mut p = [seed[0], seed[1], seed[2]];
    for k in 0..3 {
        out[[0, k]] = p[k];
    }
    let (mut prev, coast) = direction(fields, p, sign, floors);
    out_coast[0] = coast;
    let (mut n, mut length, mut turn, mut total) = (1, 0.0, 0.0_f64, 0.0);
    if prev == [0.0; 3] {
        return Ok((n, length, turn, total));
    }
    while n < out.shape()[0] {
        let (d, coast) = direction(fields, p, sign, floors);
        let h = steps[0] + (steps[1] - steps[0]) * coast;
        if d == [0.0; 3] || length + h > max_length + 1e-12 {
            break;
        }
        let (used, _) = direction(fields, advance(p, d, 0.5 * h), sign, floors);
        if used == [0.0; 3] {
            break;
        }
        let q = advance(p, used, h);
        let (lat, lon) = latlon(q);
        if bilinear(fields.index_axis(numpy::ndarray::Axis(0), 2), lat, lon) < 0.5 {
            break;
        }
        let cross = [
            prev[1] * used[2] - prev[2] * used[1],
            prev[2] * used[0] - prev[0] * used[2],
            prev[0] * used[1] - prev[1] * used[0],
        ];
        let angle = (cross[0] * q[0] + cross[1] * q[1] + cross[2] * q[2])
            .atan2(prev[0] * used[0] + prev[1] * used[1] + prev[2] * used[2]);
        let next = turn + angle;
        let next_total = total + angle.abs();
        let stop = limits[0] + (limits[1] - limits[0]) * coast;
        if next.abs() > turn_limits[0]
            || next_total > turn_limits[1]
            || lat.abs() > limits[2]
            || lookup(distance, q) < stop
        {
            break;
        }
        for k in 0..3 {
            out[[n, k]] = q[k];
        }
        out_coast[n] = coast;
        n += 1;
        length += h;
        turn = next;
        total = next_total;
        prev = used;
        p = q;
    }
    Ok((n, length, turn.abs(), total))
}

#[pyfunction]
pub fn off_water_count_rs(
    mask: PyReadonlyArray2<'_, f64>,
    points: PyReadonlyArray2<'_, f64>,
) -> PyResult<usize> {
    let shape = mask.shape();
    if shape[0] == 0 || shape[1] == 0 || points.shape()[1] != 3 {
        return Err(PyValueError::new_err("invalid mask or point shapes"));
    }
    let mask = mask.as_array();
    let mut count = 0;
    for p in points.as_array().rows() {
        let (lat, lon) = latlon([p[0], p[1], p[2]]);
        if bilinear(mask, lat, lon) < 0.5 {
            count += 1;
        }
    }
    Ok(count)
}

#[pyfunction]
pub fn lookup_flow_distance_rs(
    distance: PyReadonlyArray2<'_, f64>,
    point: PyReadonlyArray1<'_, f64>,
) -> PyResult<f64> {
    let shape = distance.shape();
    let point = point.as_slice()?;
    if shape[0] == 0 || shape[1] == 0 || point.len() != 3 || point.iter().any(|x| !x.is_finite()) {
        return Err(PyValueError::new_err("invalid occupancy grid or point"));
    }
    Ok(lookup(distance.as_array(), [point[0], point[1], point[2]]))
}
