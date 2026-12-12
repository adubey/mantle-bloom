//! Diagnostic steady two-column LFPM on a closed HEALPix mesh (#1088).
use numpy::{PyArray2, PyReadonlyArray2};
use pyo3::exceptions::{PyRuntimeError, PyValueError};
use pyo3::prelude::*;
use std::collections::BTreeMap;

type Water = [f64; 2];

// Largest accepted per-cell recycling: the share of a cell's fallout returned to vapour in the cell.
// Land evapotranspiration e (a share of the rain that reaches the ground) needs recycling = e / (1 + e),
// which is at most 0.5 for any e up to 1, so 0.5 admits every evapotranspiration share. The earlier
// 0.35 cap came from reading regional recycling ratios as a per-cell bound (#1211).
const RECYCLING_MAX: f64 = 0.5;

#[derive(Clone, Copy)]
struct Face {
    i: usize,
    j: usize,
    // Positive directed rates in s^-1, after dividing the shared flux by cell area.
    ij: Water,
    ji: Water,
}

#[derive(Clone, Copy, Default)]
struct Cell {
    beta: f64,
    recycling: f64,
    source: f64,
    evap: f64,
    saturation: f64,
    condensation: f64,
    exchange: f64,
    cloud_saturation: f64,
    humidity_spread: f64,
    background_exchange: f64,
}

#[derive(Default)]
struct Row {
    incoming: Vec<(usize, Water)>,
    outgoing: Water,
}

fn transport(n: usize, faces: &[Face]) -> Vec<Row> {
    let mut rows: Vec<Row> = (0..n).map(|_| Row::default()).collect();
    for face in faces {
        for component in 0..2 {
            rows[face.i].outgoing[component] += face.ij[component];
            rows[face.j].outgoing[component] += face.ji[component];
        }
        if face.ji != [0.0; 2] {
            rows[face.i].incoming.push((face.j, face.ji));
        }
        if face.ij != [0.0; 2] {
            rows[face.j].incoming.push((face.i, face.ij));
        }
    }
    rows
}

struct Block {
    matrix: [f64; 4],
    inv: [f64; 4],
}

impl Block {
    fn new(outgoing: Water, cell: Cell, active: bool, fallout: f64) -> Self {
        let evap = if active { cell.evap } else { 0.0 };
        let condense = cell.condensation;
        let exchange = cell.exchange;
        let a = outgoing[0] + condense + evap;
        let b = exchange + cell.recycling * fallout;
        let d = outgoing[1] + exchange + fallout;
        // Expanded determinant avoids subtracting nearly equal exchange terms.
        let det =
            (outgoing[0] + evap) * d + condense * (outgoing[1] + (1.0 - cell.recycling) * fallout);
        Self {
            matrix: [a, -b, -condense, d],
            inv: [d / det, b / det, condense / det, a / det],
        }
    }
}

fn matvec(m: [f64; 4], x: Water) -> Water {
    [m[0] * x[0] + m[1] * x[1], m[2] * x[0] + m[3] * x[1]]
}

fn incoming(row: &Row, x: &[Water], mut sum: Water) -> Water {
    for &(j, coefficient) in &row.incoming {
        sum[0] += coefficient[0] * x[j][0];
        sum[1] += coefficient[1] * x[j][1];
    }
    sum
}

fn apply(rows: &[Row], blocks: &[Block], x: &[Water], out: &mut [Water]) {
    for (i, y) in out.iter_mut().enumerate() {
        let local = matvec(blocks[i].matrix, x[i]);
        let from_neighbors = incoming(&rows[i], x, [0.0; 2]);
        *y = [local[0] - from_neighbors[0], local[1] - from_neighbors[1]];
    }
}

fn dot(x: &[Water], y: &[Water]) -> f64 {
    x.iter()
        .zip(y)
        .map(|(a, b)| a[0] * b[0] + a[1] * b[1])
        .sum()
}

fn axpy(y: &mut [Water], alpha: f64, x: &[Water]) {
    for (y, x) in y.iter_mut().zip(x) {
        y[0] += alpha * x[0];
        y[1] += alpha * x[1];
    }
}

fn precondition(rows: &[Row], blocks: &[Block], x: &[Water], out: &mut [Water]) {
    // Symmetric block Gauss-Seidel factors carry information along a row of
    // cells during each Krylov step, which is important in long wind bands.
    for i in 0..rows.len() {
        let mut local = x[i];
        for &(j, coefficient) in &rows[i].incoming {
            if j < i {
                local[0] += coefficient[0] * out[j][0];
                local[1] += coefficient[1] * out[j][1];
            }
        }
        out[i] = matvec(blocks[i].inv, local);
    }
    for i in (0..rows.len()).rev() {
        let mut local = [0.0; 2];
        for &(j, coefficient) in &rows[i].incoming {
            if j > i {
                local[0] += coefficient[0] * out[j][0];
                local[1] += coefficient[1] * out[j][1];
            }
        }
        let correction = matvec(blocks[i].inv, local);
        out[i][0] += correction[0];
        out[i][1] += correction[1];
    }
}

fn residual(rows: &[Row], blocks: &[Block], rhs: &[Water], x: &[Water], out: &mut [Water]) {
    apply(rows, blocks, x, out);
    for (r, b) in out.iter_mut().zip(rhs) {
        *r = [b[0] - r[0], b[1] - r[1]];
    }
}

fn bicgstab(
    rows: &[Row],
    blocks: &[Block],
    rhs: &[Water],
    x: &mut [Water],
    target_sq: f64,
    max_steps: usize,
) -> usize {
    let mut r = vec![[0.0; 2]; x.len()];
    residual(rows, blocks, rhs, x, &mut r);
    let shadow = r.clone();
    let mut p = vec![[0.0; 2]; x.len()];
    let (mut v, mut t, mut z) = (p.clone(), p.clone(), p.clone());
    let (mut old_rho, mut alpha, mut omega) = (1.0, 1.0, 1.0);
    for step in 0..max_steps {
        if dot(&r, &r) <= target_sq {
            return step;
        }
        let rho = dot(&shadow, &r);
        let beta = (rho / old_rho) * (alpha / omega);
        if rho == 0.0 || !beta.is_finite() {
            return step;
        }
        for ((p, r), v) in p.iter_mut().zip(&r).zip(&v) {
            *p = [
                r[0] + beta * (p[0] - omega * v[0]),
                r[1] + beta * (p[1] - omega * v[1]),
            ];
        }
        precondition(rows, blocks, &p, &mut z);
        apply(rows, blocks, &z, &mut v);
        alpha = rho / dot(&shadow, &v);
        if !alpha.is_finite() {
            return step;
        }
        axpy(x, alpha, &z);
        axpy(&mut r, -alpha, &v);
        if dot(&r, &r) <= target_sq {
            return step + 1;
        }
        precondition(rows, blocks, &r, &mut z);
        apply(rows, blocks, &z, &mut t);
        omega = dot(&t, &r) / dot(&t, &t);
        if omega == 0.0 || !omega.is_finite() {
            return step + 1;
        }
        axpy(x, omega, &z);
        axpy(&mut r, -omega, &t);
        old_rho = rho;
    }
    max_steps
}

fn positive(x: &[Water]) -> bool {
    x.iter().flatten().all(|&v| v.is_finite() && v >= 0.0)
}

fn ledger(cells: &[Cell], x: &[Water], fallout: f64) -> f64 {
    // Equal areas cancel in the ratio. Sum the two nonnegative totals separately.
    let (input, output) = cells
        .iter()
        .zip(x)
        .fold((0.0_f64, 0.0_f64), |(a, b), (c, w)| {
            (
                a + c.source + c.evap * (c.saturation - w[0]).max(0.0),
                b + (1.0 - c.recycling) * fallout * w[1],
            )
        });
    (input - output).abs() / input.max(output).max(f64::MIN_POSITIVE)
}

fn humidity_moments(vapor: f64, saturation: f64, width: f64, background: f64) -> [f64; 4] {
    let (pdf_excess, pdf_deficit, d_excess, d_deficit) = if width == 0.0 {
        if vapor > saturation {
            (vapor - saturation, 0.0, 1.0, 0.0)
        } else if vapor < saturation {
            (0.0, saturation - vapor, 0.0, -1.0)
        } else {
            (0.0, 0.0, 0.5, -0.5)
        }
    } else if vapor < width * saturation {
        let upper = 2.0 * vapor;
        if upper <= saturation {
            (0.0, saturation - vapor, 0.0, -1.0)
        } else {
            let derivative = saturation.powi(2) / (4.0 * vapor.powi(2));
            ((upper - saturation).powi(2) / (4.0 * vapor),
             saturation.powi(2) / (4.0 * vapor), 1.0 - derivative, -derivative)
        }
    } else {
        let spread = width * saturation;
        let lower = vapor - spread;
        let upper = vapor + spread;
        if lower >= saturation {
            (vapor - saturation, 0.0, 1.0, 0.0)
        } else if upper <= saturation {
            (0.0, saturation - vapor, 0.0, -1.0)
        } else {
            ((upper - saturation).powi(2) / (4.0 * spread),
             (saturation - lower).powi(2) / (4.0 * spread),
             (upper - saturation) / (2.0 * spread),
             -(saturation - lower) / (2.0 * spread))
        }
    };
    let primary = 1.0 - background;
    [
        primary * pdf_excess + background * vapor,
        primary * pdf_deficit + background * saturation,
        primary * d_excess + background,
        primary * d_deficit,
    ]
}

fn humidity_residual(
    rows: &[Row],
    cells: &[Cell],
    water: &[Water],
    fallout: f64,
) -> (Vec<Water>, f64, f64, f64) {
    let mut residual = vec![[0.0; 2]; cells.len()];
    let mut input = 0.0;
    let mut output = 0.0;
    let mut source_scale = 0.0;
    let mut norm = 0.0_f64;
    let mut norm_sq = 0.0_f64;
    for i in 0..cells.len() {
        let c = cells[i];
        let [vapor, cloud] = water[i];
        let [excess, deficit, _, _] = humidity_moments(
            vapor, c.cloud_saturation, c.humidity_spread, c.background_exchange,
        );
        let reaction = (excess - c.beta * cloud * deficit / c.cloud_saturation) / c.condensation.recip();
        let evaporation = c.source + c.evap * (c.saturation - vapor).max(0.0);
        let neighbor = incoming(&rows[i], water, [0.0; 2]);
        residual[i] = [
            rows[i].outgoing[0] * vapor - neighbor[0] + reaction
                - c.recycling * fallout * cloud - evaporation,
            rows[i].outgoing[1] * cloud - neighbor[1] - reaction + fallout * cloud,
        ];
        norm = norm.max(residual[i][0].abs()).max(residual[i][1].abs());
        norm_sq += residual[i][0].powi(2) + residual[i][1].powi(2);
        input += evaporation;
        output += (1.0 - c.recycling) * fallout * cloud;
        source_scale += evaporation;
    }
    let ledger_error = (input - output).abs() / input.max(output).max(f64::MIN_POSITIVE);
    let scale = (source_scale / cells.len() as f64).max(1e-30);
    (residual, norm / scale, (norm_sq / (2 * cells.len()) as f64).sqrt() / scale, ledger_error)
}

#[derive(Clone, Copy)]
struct Solver {
    condensation: f64,
    fallout: f64,
    max_krylov: usize,
    max_active: usize,
    signed_trial: bool,
}

struct Report {
    water: Vec<Water>,
    krylov_steps: usize,
    sweeps: usize,
    active_steps: usize,
    relative_linear: f64,
    ledger: f64,
}

impl Solver {
    fn linear(
        &self,
        rows: &[Row],
        blocks: &[Block],
        rhs: &[Water],
        report: &mut Report,
    ) -> Result<(), &'static str> {
        let norm_sq = dot(rhs, rhs);
        if norm_sq == 0.0 {
            report.water.fill([0.0; 2]);
            report.relative_linear = 0.0;
            return Ok(());
        }
        let mut error = vec![[0.0; 2]; rhs.len()];
        if report.sweeps == 0 && self.max_krylov > 0 {
            // Signed Newton corrections are accepted at 5e-11 below; stop BiCGSTAB
            // at a stricter 1e-11 residual instead of spending work on the S1
            // solution's 2e-14 target.
            let relative_target: f64 = if self.signed_trial { 1e-11 } else { 2e-14 };
            report.krylov_steps += bicgstab(
                rows,
                blocks,
                rhs,
                &mut report.water,
                relative_target * relative_target * norm_sq,
                self.max_krylov,
            );
            residual(rows, blocks, rhs, &report.water, &mut error);
            report.relative_linear = (dot(&error, &error) / norm_sq).sqrt();
            let tolerance = if self.signed_trial { 5e-11 } else { 5e-14 };
            if report.relative_linear <= tolerance && (self.signed_trial || positive(&report.water)) {
                return Ok(());
            }
        }
        if self.signed_trial {
            return Err("LFPM signed trial did not converge");
        }
        // Use an all-positive start after a failed Krylov solve. Local block inversion
        // and nonnegative incoming coefficients preserve positivity in each sweep.
        if report.sweeps == 0 {
            report.water.fill([0.0; 2]);
        }
        for step in 1..=4096 {
            for i in 0..rows.len() {
                let b = incoming(&rows[i], &report.water, rhs[i]);
                report.water[i] = matvec(blocks[i].inv, b);
            }
            if step % 4 == 0 {
                residual(rows, blocks, rhs, &report.water, &mut error);
                report.relative_linear = (dot(&error, &error) / norm_sq).sqrt();
                if report.relative_linear <= 5e-11 && positive(&report.water) {
                    report.sweeps += step;
                    return Ok(());
                }
            }
        }
        Err("LFPM S3 relaxation did not converge")
    }

    fn solve(
        &self,
        cells: &[Cell],
        faces: &[Face],
        water: Vec<Water>,
    ) -> Result<Report, &'static str> {
        let rows = transport(cells.len(), faces);
        let mut report = Report {
            water,
            krylov_steps: 0,
            sweeps: 0,
            active_steps: 0,
            relative_linear: 0.0,
            ledger: 0.0,
        };
        let mut active: Vec<_> = cells
            .iter()
            .map(|c| c.evap > 0.0 && c.saturation > 0.0)
            .collect();
        for step in 1..=self.max_active {
            let blocks: Vec<_> = rows
                .iter()
                .zip(cells)
                .zip(&active)
                .map(|((row, c), &a)| {
                    Block::new(row.outgoing, *c, a, self.fallout)
                })
                .collect();
            let rhs: Vec<_> = cells
                .iter()
                .zip(&active)
                .map(|(c, &a)| [c.source + if a { c.evap * c.saturation } else { 0.0 }, 0.0])
                .collect();
            self.linear(&rows, &blocks, &rhs, &mut report)?;
            if cells
                .iter()
                .zip(&report.water)
                .zip(&active)
                .all(|((c, w), &a)| a == (c.evap > 0.0 && w[0] < c.saturation))
            {
                report.active_steps = step;
                report.ledger = ledger(cells, &report.water, self.fallout);
                let limit = if report.sweeps > 0 { 1e-8 } else { 1e-12 };
                return if report.ledger < limit {
                    Ok(report)
                } else {
                    Err("LFPM water ledger exceeds tolerance")
                };
            }
            for ((a, c), w) in active.iter_mut().zip(cells).zip(&report.water) {
                *a = c.evap > 0.0 && w[0] < c.saturation;
            }
        }
        Err("LFPM evaporation active set did not stabilize")
    }

    fn solve_humidity(
        &self,
        cells: &[Cell],
        faces: &[Face],
        max_nonlinear: usize,
        tolerance: f64,
    ) -> Result<Report, &'static str> {
        let rows = transport(cells.len(), faces);
        // Seed Newton with a positive linear solve for the dry-air branch. Starting
        // at zero makes its first admissible steps unnecessarily small at cloud edges.
        let seed_cells: Vec<_> = cells.iter().map(|&cell| Cell {
            condensation: cell.background_exchange * self.condensation,
            exchange: cell.beta * self.condensation,
            ..cell
        }).collect();
        let seed = self.solve(&seed_cells, faces, vec![[0.0; 2]; cells.len()]);
        let (mut water, mut total_krylov, mut total_sweeps) = match seed {
            Ok(report) => (report.water, report.krylov_steps, report.sweeps),
            Err(_) => (vec![[0.0; 2]; cells.len()], 0, 0),
        };
        for nonlinear_step in 1..=max_nonlinear {
            let (residual, norm, objective, _) = humidity_residual(&rows, cells, &water, self.fallout);
            if norm <= tolerance {
                let error = ledger(cells, &water, self.fallout);
                return if error < 1e-8 {
                    Ok(Report {
                        water,
                        krylov_steps: total_krylov,
                        sweeps: total_sweeps,
                        active_steps: nonlinear_step - 1,
                        relative_linear: norm,
                        ledger: error,
                    })
                } else {
                    Err("LFPM humidity closure water ledger exceeds tolerance")
                };
            }

            let linearized: Vec<_> = cells.iter().zip(&water).map(|(&c, w)| {
                let [_, deficit, d_excess, d_deficit] = humidity_moments(
                    w[0], c.cloud_saturation, c.humidity_spread, c.background_exchange,
                );
                let exchange = c.beta * deficit / c.cloud_saturation * self.condensation;
                let condensation = (d_excess - c.beta * w[1] / c.cloud_saturation * d_deficit)
                    * self.condensation;
                Cell { condensation, exchange, ..c }
            }).collect();
            let blocks: Vec<_> = rows.iter().zip(&linearized).zip(&water)
                .map(|((row, c), w)| {
                    let active = c.evap > 0.0 && w[0] < c.saturation;
                    Block::new(row.outgoing, *c, active, self.fallout)
                }).collect();
            let rhs: Vec<_> = residual.iter()
                .map(|r| [-r[0], -r[1]])
                .collect();
            let mut delta_report = Report {
                water: vec![[0.0; 2]; cells.len()],
                krylov_steps: 0,
                sweeps: 0,
                active_steps: 0,
                relative_linear: 0.0,
                ledger: 0.0,
            };
            let signed_solver = Self { signed_trial: true, ..*self };
            signed_solver.linear(&rows, &blocks, &rhs, &mut delta_report)?;
            total_krylov += delta_report.krylov_steps;
            total_sweeps += delta_report.sweeps;

            let mut step = 1.0;
            let mut accepted = false;
            for _ in 0..40 {
                let candidate: Vec<_> = water.iter().zip(&delta_report.water)
                    .map(|(w, d)| [
                        (w[0] + step * d[0]).max(0.0),
                        (w[1] + step * d[1]).max(0.0),
                    ])
                    .collect();
                if candidate.iter().flatten().all(|value| value.is_finite()) {
                    let (_, candidate_norm, candidate_objective, _) =
                        humidity_residual(&rows, cells, &candidate, self.fallout);
                    if candidate_objective < objective * (1.0 - 1e-4 * step)
                        || candidate_norm <= tolerance
                    {
                        water = candidate;
                        accepted = true;
                        break;
                    }
                }
                step *= 0.5;
            }
            if !accepted {
                return Err("LFPM humidity closure Newton line search failed");
            }
        }
        Err("LFPM humidity closure Newton solve did not converge")
    }
}

// NESTED pixels group in fours. Keep distinct directed transfers on the parent
// boundary and average the source and sink coefficients over their four children.
fn coarse_problem(cells: &[Cell], faces: &[Face]) -> (Vec<Cell>, Vec<Face>) {
    let coarse_cells = cells
        .chunks_exact(4)
        .map(|group| {
            let evap = group.iter().map(|c| c.evap).sum::<f64>();
            Cell {
                beta: group.iter().map(|c| c.beta).sum::<f64>() / 4.0,
                recycling: group.iter().map(|c| c.recycling).sum::<f64>() / 4.0,
                source: group.iter().map(|c| c.source).sum::<f64>() / 4.0,
                evap: evap / 4.0,
                condensation: group.iter().map(|c| c.condensation).sum::<f64>() / 4.0,
                exchange: group.iter().map(|c| c.exchange).sum::<f64>() / 4.0,
                cloud_saturation: group.iter().map(|c| c.cloud_saturation).sum::<f64>() / 4.0,
                humidity_spread: group.iter().map(|c| c.humidity_spread).sum::<f64>() / 4.0,
                background_exchange: group.iter().map(|c| c.background_exchange).sum::<f64>() / 4.0,
                saturation: if evap > 0.0 {
                    group.iter().map(|c| c.evap * c.saturation).sum::<f64>() / evap
                } else {
                    0.0
                },
            }
        })
        .collect();
    let mut edges = BTreeMap::<_, [Water; 2]>::new();
    for f in faces {
        let (i, j) = (f.i / 4, f.j / 4);
        if i != j {
            let rate = edges.entry((i, j)).or_default();
            for component in 0..2 {
                rate[0][component] += f.ij[component] / 4.0;
                rate[1][component] += f.ji[component] / 4.0;
            }
        }
    }
    let coarse_faces = edges
        .into_iter()
        .map(|((i, j), [ij, ji])| Face { i, j, ij, ji })
        .collect();
    (coarse_cells, coarse_faces)
}

#[pyfunction]
#[pyo3(signature = (pairs, rates_s, fields, tau_c_s, tau_f_s, *, coarse_start=true, max_krylov=300, max_active=100, initial=None, signed_trial=false, max_nonlinear=200, humidity_tolerance=1e-8))]
pub fn solve_lfpm_rs<'py>(
    py: Python<'py>,
    pairs: PyReadonlyArray2<'py, i64>,
    rates_s: PyReadonlyArray2<'py, f64>,
    fields: PyReadonlyArray2<'py, f64>,
    tau_c_s: f64,
    tau_f_s: f64,
    coarse_start: bool,
    max_krylov: usize,
    max_active: usize,
    initial: Option<PyReadonlyArray2<'py, f64>>,
    signed_trial: bool,
    max_nonlinear: usize,
    humidity_tolerance: f64,
) -> PyResult<(Bound<'py, PyArray2<f64>>, usize, usize, usize, f64, f64)> {
    let (pairs, rates, fields) = (pairs.as_array(), rates_s.as_array(), fields.as_array());
    let n = fields.nrows();
    if n < 12
        || n % 12 != 0
        || !(n / 12).is_power_of_two()
        || (coarse_start && (n / 12).trailing_zeros() % 2 != 0)
        || ![5, 7, 8].contains(&fields.ncols())
        || pairs.ncols() != 2
        || rates.nrows() != pairs.nrows()
        || ![2, 4].contains(&rates.ncols())
        || max_active == 0
        || max_nonlinear == 0
        || !humidity_tolerance.is_finite()
        || humidity_tolerance <= 0.0
        || [tau_c_s, tau_f_s]
            .iter()
            .any(|t| !t.is_finite() || *t <= 0.0)
    {
        return Err(PyValueError::new_err(
            "invalid LFPM grid, array shape, or solver settings",
        ));
    }
    let mut cells = Vec::with_capacity(n);
    for row in fields.rows() {
        let condensation = if row.len() == 7 { row[5] } else { 1.0 / tau_c_s };
        let c = Cell {
            beta: row[0],
            recycling: row[1],
            source: row[2],
            evap: row[3],
            saturation: row[4],
            condensation,
            exchange: if row.len() == 7 { row[6] } else { row[0] / tau_c_s },
            cloud_saturation: if row.len() == 8 { row[5] } else { 1.0 },
            humidity_spread: if row.len() == 8 { row[6] } else { 0.0 },
            background_exchange: if row.len() == 8 { row[7] } else { 0.01 },
        };
        if row.iter().any(|x| !x.is_finite() || *x < 0.0)
            || c.beta == 0.0
            || c.recycling > RECYCLING_MAX
            || c.condensation == 0.0
            || c.exchange == 0.0
            || (row.len() == 8 && c.cloud_saturation == 0.0)
            || (row.len() == 8 && c.humidity_spread >= 0.5)
            || (row.len() == 8 && (c.background_exchange == 0.0 || c.background_exchange > 1.0))
        {
            return Err(PyValueError::new_err("invalid LFPM cell coefficients"));
        }
        cells.push(c);
    }
    let mut faces = Vec::with_capacity(pairs.nrows());
    for (p, r) in pairs.rows().into_iter().zip(rates.rows()) {
        if p[0] < 0
            || p[0] >= p[1]
            || p[1] as usize >= n
            || r.iter()
                .any(|x| !x.is_finite() || (!signed_trial && *x < 0.0))
        {
            return Err(PyValueError::new_err("invalid LFPM face"));
        }
        faces.push(Face {
            i: p[0] as usize,
            j: p[1] as usize,
            ij: [r[0], if r.len() == 4 { r[2] } else { r[0] }],
            ji: [r[1], if r.len() == 4 { r[3] } else { r[1] }],
        });
    }
    let solver = Solver {
        condensation: 1.0 / tau_c_s,
        fallout: 1.0 / tau_f_s,
        max_krylov,
        max_active,
        signed_trial,
    };
    let initial = initial
        .map(|initial| {
            let values = initial.as_array();
            if values.dim() != (n, 2) || values.iter().any(|&x| !x.is_finite() || x < 0.0) {
                return Err(PyValueError::new_err("invalid LFPM warm start"));
            }
            Ok(values
                .rows()
                .into_iter()
                .map(|row| [row[0], row[1]])
                .collect())
        })
        .transpose()?;
    let from_caller = initial.is_some();
    let humidity_closure = fields.ncols() == 8;
    let report = py
        .detach(|| {
            let mut initial = initial.unwrap_or_else(|| vec![[0.0; 2]; n]);
            if !humidity_closure && !from_caller && coarse_start && max_krylov > 0 && n > 12 {
                let (coarse, edges) = coarse_problem(&cells, &faces);
                if let Ok(approx) = solver.solve(&coarse, &edges, vec![[0.0; 2]; coarse.len()]) {
                    for (cell, w) in initial.iter_mut().enumerate() {
                        *w = approx.water[cell / 4];
                    }
                }
            }
            if humidity_closure {
                solver.solve_humidity(&cells, &faces, max_nonlinear, humidity_tolerance)
            } else {
                solver.solve(&cells, &faces, initial)
            }
        })
        .map_err(PyRuntimeError::new_err)?;
    let water = numpy::ndarray::Array2::from_shape_vec(
        (n, 2),
        report.water.into_iter().flatten().collect(),
    )
    .expect("two columns per cell");
    Ok((
        PyArray2::from_owned_array(py, water),
        report.krylov_steps,
        report.sweeps,
        report.active_steps,
        report.relative_linear,
        report.ledger,
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn closed_ring() -> (Vec<Cell>, Vec<Face>) {
        let mut cells = vec![
            Cell {
                beta: 6.0,
                recycling: 0.18,
                source: 1e-6,
                condensation: 1.0 / 1500.0,
                exchange: 6.0 / 1500.0,
                ..Cell::default()
            };
            12
        ];
        cells[0].source = 3e-5;
        let mut faces: Vec<_> = (0..11)
            .map(|i| Face {
                i,
                j: i + 1,
                ij: [2e-5, 3e-5],
                ji: [1e-5, 1e-5],
            })
            .collect();
        faces.push(Face {
            i: 0,
            j: 11,
            ij: [1e-5, 1e-5],
            ji: [2e-5, 3e-5],
        });
        (cells, faces)
    }

    fn solver(max_krylov: usize) -> Solver {
        Solver {
            condensation: 1.0 / 1500.0,
            fallout: 1.0 / 1900.0,
            max_krylov,
            max_active: 8,
            signed_trial: false,
        }
    }

    #[test]
    fn closed_transport_conserves_water_and_fallback_matches_krylov() {
        let (cells, faces) = closed_ring();
        let opening = vec![[0.0; 2]; cells.len()];
        let krylov = solver(300).solve(&cells, &faces, opening.clone()).unwrap();
        let relaxation = solver(0).solve(&cells, &faces, opening).unwrap();
        assert!(krylov.krylov_steps > 0 && krylov.sweeps == 0);
        assert!(relaxation.sweeps > 0);
        assert!(krylov.ledger < 1e-12);
        assert!(relaxation.ledger < 1e-8);
        assert!(krylov.water[11][1] > 0.0);
        for (actual, expected) in relaxation.water.iter().zip(&krylov.water) {
            for (&component, &target) in actual.iter().zip(expected) {
                assert!(component >= 0.0 && target >= 0.0);
                assert!((component - target).abs() < 1e-10);
            }
        }
    }

    #[test]
    fn closed_transport_without_sources_stays_dry() {
        let (mut cells, faces) = closed_ring();
        for cell in &mut cells {
            cell.source = 0.0;
        }
        let report = solver(300)
            .solve(&cells, &faces, vec![[0.0; 2]; cells.len()])
            .unwrap();
        assert_eq!(report.water, vec![[0.0; 2]; cells.len()]);
        assert_eq!(report.ledger, 0.0);
    }
}
