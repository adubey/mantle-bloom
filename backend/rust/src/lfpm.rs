//! Diagnostic steady two-column LFPM on a closed HEALPix mesh (#1088).
use numpy::{PyArray2, PyReadonlyArray2};
use pyo3::exceptions::{PyRuntimeError, PyValueError};
use pyo3::prelude::*;
use std::collections::BTreeMap;
use std::time::Instant;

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
    incoming_start: usize,
    incoming_end: usize,
    outgoing: Water,
}

struct Graph {
    rows: Vec<Row>,
    incoming: Vec<(usize, Water)>,
}

fn transport(n: usize, faces: &[Face]) -> Graph {
    let mut rows: Vec<Row> = (0..n).map(|_| Row::default()).collect();
    let mut incoming_counts = vec![0; n];
    for face in faces {
        for component in 0..2 {
            rows[face.i].outgoing[component] += face.ij[component];
            rows[face.j].outgoing[component] += face.ji[component];
        }
        if face.ji != [0.0; 2] {
            incoming_counts[face.i] += 1;
        }
        if face.ij != [0.0; 2] {
            incoming_counts[face.j] += 1;
        }
    }
    let mut total = 0;
    for (row, count) in rows.iter_mut().zip(incoming_counts) {
        row.incoming_start = total;
        total += count;
        row.incoming_end = total;
    }
    let mut incoming = vec![(0, [0.0; 2]); total];
    let mut cursor: Vec<_> = rows.iter().map(|row| row.incoming_start).collect();
    for face in faces {
        if face.ji != [0.0; 2] {
            let index = cursor[face.i];
            incoming[index] = (face.j, face.ji);
            cursor[face.i] += 1;
        }
        if face.ij != [0.0; 2] {
            let index = cursor[face.j];
            incoming[index] = (face.i, face.ij);
            cursor[face.j] += 1;
        }
    }
    Graph { rows, incoming }
}

struct Block {
    matrix: [f64; 4],
    inv: [f64; 4],
}

#[derive(Clone, Copy)]
struct PairedBlock {
    inv: [[f64; 4]; 4],
}

fn invert_four(mut matrix: [[f64; 4]; 4]) -> Option<[[f64; 4]; 4]> {
    let scale = matrix.iter().flatten().map(|v| v.abs()).fold(0.0_f64, f64::max);
    if !scale.is_finite() || scale == 0.0 {
        return None;
    }
    let mut inverse = [[0.0; 4]; 4];
    for (i, row) in inverse.iter_mut().enumerate() {
        row[i] = 1.0;
    }
    for column in 0..4 {
        let pivot = (column..4).max_by(|&a, &b| {
            matrix[a][column].abs().total_cmp(&matrix[b][column].abs())
        })?;
        if matrix[pivot][column].abs() <= scale * 1e-14 {
            return None;
        }
        matrix.swap(column, pivot);
        inverse.swap(column, pivot);
        let diagonal = matrix[column][column];
        for j in 0..4 {
            matrix[column][j] /= diagonal;
            inverse[column][j] /= diagonal;
        }
        for row in 0..4 {
            if row == column {
                continue;
            }
            let factor = matrix[row][column];
            for j in 0..4 {
                matrix[row][j] -= factor * matrix[column][j];
                inverse[row][j] -= factor * inverse[column][j];
            }
        }
    }
    inverse.iter().flatten().all(|value| value.is_finite()).then_some(inverse)
}

fn paired_blocks(graph: &Graph, blocks: &[Block], layer_size: usize) -> Option<Vec<PairedBlock>> {
    if layer_size == 0 || graph.rows.len() != 2 * layer_size {
        return None;
    }
    let mut result = Vec::with_capacity(layer_size);
    for column in 0..layer_size {
        let lower = column;
        let upper = column + layer_size;
        let mut matrix = [[0.0; 4]; 4];
        let low = blocks[lower].matrix;
        let high = blocks[upper].matrix;
        matrix[0][0] = low[0];
        matrix[0][1] = low[1];
        matrix[1][0] = low[2];
        matrix[1][1] = low[3];
        matrix[2][2] = high[0];
        matrix[2][3] = high[1];
        matrix[3][2] = high[2];
        matrix[3][3] = high[3];

        let lower_row = &graph.rows[lower];
        let upper_row = &graph.rows[upper];
        let lower_incoming = &graph.incoming[lower_row.incoming_start..lower_row.incoming_end];
        let upper_incoming = &graph.incoming[upper_row.incoming_start..upper_row.incoming_end];
        let to_lower = lower_incoming.iter().find(|(cell, _)| *cell == upper)?.1;
        let to_upper = upper_incoming.iter().find(|(cell, _)| *cell == lower)?.1;
        matrix[0][2] = -to_lower[0];
        matrix[1][3] = -to_lower[1];
        matrix[2][0] = -to_upper[0];
        matrix[3][1] = -to_upper[1];
        if lower_incoming.iter().any(|(cell, _)| (*cell >= layer_size) != (*cell == upper))
            || upper_incoming.iter().any(|(cell, _)| (*cell < layer_size) != (*cell == lower))
        {
            return None;
        }
        result.push(PairedBlock { inv: invert_four(matrix)? });
    }
    Some(result)
}

fn solve_four(inv: &[[f64; 4]; 4], x: [f64; 4]) -> [f64; 4] {
    let mut out = [0.0; 4];
    for i in 0..4 {
        out[i] = (0..4).map(|j| inv[i][j] * x[j]).sum();
    }
    out
}

fn precondition_paired(
    graph: &Graph,
    blocks: &[PairedBlock],
    layer_size: usize,
    x: &[Water],
    out: &mut [Water],
) {
    let accumulate = |column: usize, local: &mut [f64; 4], out: &[Water], earlier: bool| {
        for (layer, cell) in [column, column + layer_size].into_iter().enumerate() {
            let row = &graph.rows[cell];
            for &(neighbor, coefficient) in
                &graph.incoming[row.incoming_start..row.incoming_end]
            {
                if neighbor == if layer == 0 { column + layer_size } else { column } {
                    continue;
                }
                let neighbor_column = neighbor % layer_size;
                if (earlier && neighbor_column < column) || (!earlier && neighbor_column > column) {
                    local[layer * 2] += coefficient[0] * out[neighbor][0];
                    local[layer * 2 + 1] += coefficient[1] * out[neighbor][1];
                }
            }
        }
    };
    for column in 0..layer_size {
        let mut local = [x[column][0], x[column][1], x[column + layer_size][0], x[column + layer_size][1]];
        accumulate(column, &mut local, out, true);
        let values = solve_four(&blocks[column].inv, local);
        out[column] = [values[0], values[1]];
        out[column + layer_size] = [values[2], values[3]];
    }
    for column in (0..layer_size).rev() {
        let mut local = [0.0; 4];
        accumulate(column, &mut local, out, false);
        let correction = solve_four(&blocks[column].inv, local);
        out[column][0] += correction[0];
        out[column][1] += correction[1];
        out[column + layer_size][0] += correction[2];
        out[column + layer_size][1] += correction[3];
    }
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

fn incoming(graph: &Graph, row_index: usize, x: &[Water], mut sum: Water) -> Water {
    let row = &graph.rows[row_index];
    for &(j, coefficient) in &graph.incoming[row.incoming_start..row.incoming_end] {
        sum[0] += coefficient[0] * x[j][0];
        sum[1] += coefficient[1] * x[j][1];
    }
    sum
}

fn apply(graph: &Graph, blocks: &[Block], x: &[Water], out: &mut [Water]) {
    for (i, y) in out.iter_mut().enumerate() {
        let local = matvec(blocks[i].matrix, x[i]);
        let from_neighbors = incoming(graph, i, x, [0.0; 2]);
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

fn precondition(graph: &Graph, blocks: &[Block], x: &[Water], out: &mut [Water]) {
    // Symmetric block Gauss-Seidel factors carry information along a row of
    // cells during each Krylov step, which is important in long wind bands.
    for i in 0..graph.rows.len() {
        let mut local = x[i];
        let row = &graph.rows[i];
        for &(j, coefficient) in &graph.incoming[row.incoming_start..row.incoming_end] {
            if j < i {
                local[0] += coefficient[0] * out[j][0];
                local[1] += coefficient[1] * out[j][1];
            }
        }
        out[i] = matvec(blocks[i].inv, local);
    }
    for i in (0..graph.rows.len()).rev() {
        let mut local = [0.0; 2];
        let row = &graph.rows[i];
        for &(j, coefficient) in &graph.incoming[row.incoming_start..row.incoming_end] {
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

fn residual(graph: &Graph, blocks: &[Block], rhs: &[Water], x: &[Water], out: &mut [Water]) {
    apply(graph, blocks, x, out);
    for (r, b) in out.iter_mut().zip(rhs) {
        *r = [b[0] - r[0], b[1] - r[1]];
    }
}

fn bicgstab(
    graph: &Graph,
    blocks: &[Block],
    rhs: &[Water],
    x: &mut [Water],
    target_sq: f64,
    max_steps: usize,
    paired: Option<(&[PairedBlock], usize)>,
    preconditioner_seconds: &mut f64,
) -> usize {
    let mut r = vec![[0.0; 2]; x.len()];
    residual(graph, blocks, rhs, x, &mut r);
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
        let start = Instant::now();
        if let Some((paired_blocks, layer_size)) = paired {
            precondition_paired(graph, paired_blocks, layer_size, &p, &mut z);
        } else {
            precondition(graph, blocks, &p, &mut z);
        }
        *preconditioner_seconds += start.elapsed().as_secs_f64();
        apply(graph, blocks, &z, &mut v);
        alpha = rho / dot(&shadow, &v);
        if !alpha.is_finite() {
            return step;
        }
        axpy(x, alpha, &z);
        axpy(&mut r, -alpha, &v);
        if dot(&r, &r) <= target_sq {
            return step + 1;
        }
        let start = Instant::now();
        if let Some((paired_blocks, layer_size)) = paired {
            precondition_paired(graph, paired_blocks, layer_size, &r, &mut z);
        } else {
            precondition(graph, blocks, &r, &mut z);
        }
        *preconditioner_seconds += start.elapsed().as_secs_f64();
        apply(graph, blocks, &z, &mut t);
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
    graph: &Graph,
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
        let neighbor = incoming(graph, i, water, [0.0; 2]);
        residual[i] = [
            graph.rows[i].outgoing[0] * vapor - neighbor[0] + reaction
                - c.recycling * fallout * cloud - evaporation,
            graph.rows[i].outgoing[1] * cloud - neighbor[1] - reaction + fallout * cloud,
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
    signed_krylov_tolerance: f64,
    positive_krylov_tolerance: f64,
    seed_predictor: bool,
    paired_layer_size: Option<usize>,
}

const HUMIDITY_SEED_TOLERANCE: f64 = 1e-8;
const STRICT_HUMIDITY_SEED_TOLERANCE: f64 = 2e-14;
const STRICT_SIGNED_KRYLOV_TOLERANCE: f64 = 1e-11;

struct Report {
    water: Vec<Water>,
    krylov_steps: usize,
    sweeps: usize,
    active_steps: usize,
    relative_linear: f64,
    ledger: f64,
    seed_failures: usize,
    strict_retry: bool,
    warm_start_accepted: bool,
    warm_start_rejected: bool,
    coarse_start_used: bool,
    preconditioner_seconds: f64,
}

fn recover_strictly(
    fast: Result<Report, &'static str>,
    strict_attempt: impl FnOnce() -> Result<Report, &'static str>,
) -> Result<Report, &'static str> {
    match fast {
        Ok(report) => Ok(report),
        Err(_) => strict_attempt().map(|mut report| {
            report.strict_retry = true;
            report
        }),
    }
}

impl Solver {
    fn linear(
        &self,
        graph: &Graph,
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
            // #1241: match the signed solve to its inexact-Newton forcing term.
            let relative_target: f64 = if self.signed_trial {
                self.signed_krylov_tolerance
            } else {
                self.positive_krylov_tolerance
            };
            let paired_start = Instant::now();
            let paired = self.paired_layer_size.and_then(|size| paired_blocks(graph, blocks, size));
            if self.paired_layer_size.is_some() {
                report.preconditioner_seconds += paired_start.elapsed().as_secs_f64();
            }
            let krylov_steps = bicgstab(
                graph,
                blocks,
                rhs,
                &mut report.water,
                relative_target * relative_target * norm_sq,
                self.max_krylov,
                paired.as_deref().map(|paired| (paired, self.paired_layer_size.unwrap_or(0))),
                &mut report.preconditioner_seconds,
            );
            report.krylov_steps += krylov_steps;
            residual(graph, blocks, rhs, &report.water, &mut error);
            report.relative_linear = (dot(&error, &error) / norm_sq).sqrt();
            let tolerance = if self.signed_trial {
                5.0 * self.signed_krylov_tolerance
            } else if self.seed_predictor {
                // #1241: a seed is only a predictor, so accept a small true-residual
                // overshoot rather than restarting the positive solve with relaxation.
                5.0 * self.positive_krylov_tolerance.max(1e-14)
            } else {
                self.positive_krylov_tolerance.max(5e-14)
            };
            if report.relative_linear <= tolerance
                && (self.signed_trial || positive(&report.water))
            {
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
            for i in 0..graph.rows.len() {
                let b = incoming(graph, i, &report.water, rhs[i]);
                report.water[i] = matvec(blocks[i].inv, b);
            }
            if step % 4 == 0 {
                residual(graph, blocks, rhs, &report.water, &mut error);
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
        let graph = transport(cells.len(), faces);
        self.solve_with_graph(cells, &graph, water)
    }

    fn solve_with_graph(
        &self,
        cells: &[Cell],
        graph: &Graph,
        water: Vec<Water>,
    ) -> Result<Report, &'static str> {
        let mut report = Report {
            water,
            krylov_steps: 0,
            sweeps: 0,
            active_steps: 0,
            relative_linear: 0.0,
            ledger: 0.0,
            seed_failures: 0,
            strict_retry: false,
            warm_start_accepted: false,
            warm_start_rejected: false,
            coarse_start_used: false,
            preconditioner_seconds: 0.0,
        };
        let mut active: Vec<_> = cells
            .iter()
            .map(|c| c.evap > 0.0 && c.saturation > 0.0)
            .collect();
        for step in 1..=self.max_active {
            let blocks: Vec<_> = graph.rows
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
            self.linear(graph, &blocks, &rhs, &mut report)?;
            if cells
                .iter()
                .zip(&report.water)
                .zip(&active)
                .all(|((c, w), &a)| a == (c.evap > 0.0 && w[0] < c.saturation))
            {
                report.active_steps = step;
                report.ledger = ledger(cells, &report.water, self.fallout);
                // #1241: the seed is only a predictor; humidity closure checks the final ledger.
                let limit = if self.seed_predictor {
                    1.0
                } else if report.sweeps > 0 {
                    1e-8
                } else {
                    1e-12
                };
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

    #[cfg(test)]
    fn solve_humidity(
        &self,
        cells: &[Cell],
        faces: &[Face],
        max_nonlinear: usize,
        tolerance: f64,
    ) -> Result<Report, &'static str> {
        self.solve_humidity_with_options(cells, faces, max_nonlinear, tolerance, None, false, None)
    }

    fn solve_humidity_with_options(
        &self,
        cells: &[Cell],
        faces: &[Face],
        max_nonlinear: usize,
        tolerance: f64,
        initial: Option<Vec<Water>>,
        coarse_start: bool,
        coarse_layer_size: Option<usize>,
    ) -> Result<Report, &'static str> {
        let had_initial = initial.is_some();
        let mut predictor = initial;
        let mut coarse_start_used = false;
        let graph = transport(cells.len(), faces);
        let (_, zero_norm, zero_objective, _) =
            humidity_residual(&graph, cells, &vec![[0.0; 2]; cells.len()], self.fallout);
        let warm_is_converged = predictor.as_ref().is_some_and(|state| {
            if state.len() != cells.len()
                || !state.iter().flatten().all(|value| value.is_finite() && *value >= 0.0)
            {
                return false;
            }
            let (_, norm, objective, _) = humidity_residual(&graph, cells, state, self.fallout);
            norm <= tolerance && objective.is_finite()
        });
        if coarse_start
            && can_coarsen(cells.len(), coarse_layer_size.or(self.paired_layer_size))
            && !warm_is_converged
        {
            let (coarse_cells, coarse_faces) = coarse_problem(cells, faces);
            let coarse_initial = predictor.as_ref().filter(|state| state.len() == cells.len())
                .map(|state| state.chunks_exact(4).map(|group| [
                    group.iter().map(|water| water[0]).sum::<f64>() / 4.0,
                    group.iter().map(|water| water[1]).sum::<f64>() / 4.0,
                ]).collect());
            let coarse_solver = Self {
                paired_layer_size: self.paired_layer_size.map(|size| size / 4),
                ..*self
            };
            if let Ok(approximation) = coarse_solver.solve_humidity_with_initial(
                &coarse_cells,
                &coarse_faces,
                max_nonlinear,
                tolerance,
                HUMIDITY_SEED_TOLERANCE,
                true,
                coarse_initial,
            ) {
                let candidate: Vec<_> = (0..cells.len())
                    .map(|cell| approximation.water[cell / 4])
                    .collect();
                let candidate_is_better = predictor.as_ref().is_none_or(|current| {
                    let (_, current_norm, current_objective, _) =
                        humidity_residual(&graph, cells, current, self.fallout);
                    let (_, candidate_norm, candidate_objective, _) =
                        humidity_residual(&graph, cells, &candidate, self.fallout);
                    candidate_norm.is_finite()
                        && candidate_objective.is_finite()
                        && candidate_norm <= current_norm
                        && candidate_objective <= current_objective
                });
                if candidate_is_better {
                    predictor = Some(candidate);
                    coarse_start_used = true;
                }
            }
        }

        let mut warm_rejected = false;
        if let Some(candidate) = predictor.filter(|state| {
            state.len() == cells.len()
                && state.iter().flatten().all(|value| value.is_finite() && *value >= 0.0)
        }) {
            let (_, norm, objective, _) = humidity_residual(&graph, cells, &candidate, self.fallout);
            if norm.is_finite() && objective.is_finite() && norm <= zero_norm && objective <= zero_objective {
                if let Ok(mut report) = self.solve_humidity_with_initial(
                    cells, faces, max_nonlinear, tolerance, HUMIDITY_SEED_TOLERANCE, true,
                    Some(candidate),
                ) {
                    report.warm_start_accepted = had_initial && !coarse_start_used;
                    // These flags describe the caller's full-resolution state. A coarse
                    // predictor can be derived from it, but coarse_start_used reports that
                    // path separately (#1241).
                    report.warm_start_rejected = had_initial && coarse_start_used;
                    report.coarse_start_used = coarse_start_used;
                    return Ok(report);
                }
            }
            warm_rejected = had_initial;
        } else if had_initial {
            warm_rejected = true;
        }

        // #1241: fall back to the cheap positive seed, then retry strictly if closure stalls.
        let fast = self.solve_humidity_with_initial(
            cells,
            faces,
            max_nonlinear,
            tolerance,
            HUMIDITY_SEED_TOLERANCE,
            true,
            None,
        );
        let fast = fast.map(|mut report| {
            report.warm_start_rejected = warm_rejected;
            report.coarse_start_used = coarse_start_used;
            report
        });
        recover_strictly(fast, || {
            self.solve_humidity_with_initial(
                cells,
                faces,
                max_nonlinear,
                tolerance,
                STRICT_HUMIDITY_SEED_TOLERANCE,
                false,
                None,
            )
            .map(|mut report| {
                report.warm_start_rejected = warm_rejected;
                report.coarse_start_used = coarse_start_used;
                report
            })
        })
    }

    #[cfg(test)]
    fn solve_humidity_with_seed_tolerance(
        &self,
        cells: &[Cell],
        faces: &[Face],
        max_nonlinear: usize,
        tolerance: f64,
        seed_tolerance: f64,
        inexact_newton: bool,
    ) -> Result<Report, &'static str> {
        self.solve_humidity_with_initial(
            cells, faces, max_nonlinear, tolerance, seed_tolerance, inexact_newton, None,
        )
    }

    fn solve_humidity_with_initial(
        &self,
        cells: &[Cell],
        faces: &[Face],
        max_nonlinear: usize,
        tolerance: f64,
        seed_tolerance: f64,
        inexact_newton: bool,
        initial: Option<Vec<Water>>,
    ) -> Result<Report, &'static str> {
        let graph = transport(cells.len(), faces);
        // Seed Newton with a positive linear solve for the dry-air branch. Starting
        // at zero makes its first admissible steps unnecessarily small at cloud edges.
        let seed_cells: Vec<_> = cells.iter().map(|&cell| Cell {
            condensation: cell.background_exchange * self.condensation,
            exchange: cell.beta * self.condensation,
            ..cell
        }).collect();
        let seed_solver = Self {
            positive_krylov_tolerance: seed_tolerance,
            seed_predictor: true,
            ..*self
        };
        let (mut water, mut total_krylov, mut total_sweeps, seed_failures, mut preconditioner_seconds) =
            if let Some(initial) = initial.filter(|state| state.len() == cells.len()
                && state.iter().flatten().all(|value| value.is_finite() && *value >= 0.0)) {
                (initial, 0, 0, 0, 0.0)
            } else {
                match seed_solver.solve_with_graph(&seed_cells, &graph, vec![[0.0; 2]; cells.len()]) {
                    Ok(report) => (report.water, report.krylov_steps, report.sweeps, 0, report.preconditioner_seconds),
                    Err(_) => (vec![[0.0; 2]; cells.len()], 0, 0, 1, 0.0),
                }
        };
        for nonlinear_step in 1..=max_nonlinear {
            let (residual, norm, objective, _) = humidity_residual(&graph, cells, &water, self.fallout);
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
                        seed_failures,
                        strict_retry: false,
                        warm_start_accepted: false,
                        warm_start_rejected: false,
                        coarse_start_used: false,
                        preconditioner_seconds,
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
            let blocks: Vec<_> = graph.rows.iter().zip(&linearized).zip(&water)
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
                seed_failures: 0,
                strict_retry: false,
                warm_start_accepted: false,
                warm_start_rejected: false,
                coarse_start_used: false,
                preconditioner_seconds: 0.0,
            };
            let signed_krylov_tolerance = if inexact_newton {
                (norm.sqrt() * 1e-3).clamp(STRICT_SIGNED_KRYLOV_TOLERANCE, 1e-3)
            } else {
                STRICT_SIGNED_KRYLOV_TOLERANCE
            };
            let signed_solver = Self {
                signed_trial: true,
                signed_krylov_tolerance,
                ..*self
            };
            signed_solver.linear(&graph, &blocks, &rhs, &mut delta_report)?;
            total_krylov += delta_report.krylov_steps;
            total_sweeps += delta_report.sweeps;
            preconditioner_seconds += delta_report.preconditioner_seconds;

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
                        humidity_residual(&graph, cells, &candidate, self.fallout);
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

fn can_coarsen(cell_count: usize, layer_size: Option<usize>) -> bool {
    let cells_per_layer = layer_size.unwrap_or(cell_count);
    // NESTED HEALPix can only be restricted by fours above nside=1. In layered mode,
    // checking each layer prevents the last 12 cells of one layer joining the next (#1241).
    cells_per_layer > 12 && cells_per_layer % 4 == 0
}

#[pyfunction]
#[pyo3(signature = (pairs, rates_s, fields, tau_c_s, tau_f_s, *, coarse_start=true, max_krylov=300, max_active=100, initial=None, signed_trial=false, max_nonlinear=200, humidity_tolerance=1e-8, paired_layer_size=None, coarse_layer_size=None))]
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
    paired_layer_size: Option<usize>,
    coarse_layer_size: Option<usize>,
) -> PyResult<(Bound<'py, PyArray2<f64>>, usize, usize, usize, f64, f64, usize, bool, bool, bool, bool, f64)> {
    let (pairs, rates, fields) = (pairs.as_array(), rates_s.as_array(), fields.as_array());
    let n = fields.nrows();
    if n < 12
        || n % 12 != 0
        || !(n / 12).is_power_of_two()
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
        signed_krylov_tolerance: STRICT_SIGNED_KRYLOV_TOLERANCE,
        positive_krylov_tolerance: 2e-14,
        seed_predictor: false,
        paired_layer_size: paired_layer_size.filter(|size| *size > 0 && n == 2 * *size),
    };
    let initial = match initial {
        Some(initial) => {
            let values = initial.as_array();
            if values.dim() != (n, 2) || values.iter().any(|&x| !x.is_finite() || x < 0.0) {
                return Err(PyValueError::new_err("invalid LFPM warm start"));
            }
            Some(values
                .rows()
                .into_iter()
                .map(|row| [row[0], row[1]])
                .collect())
        }
        None => None,
    };
    let from_caller = initial.is_some();
    let humidity_closure = fields.ncols() == 8;
    let report = py
        .detach(|| {
            if humidity_closure {
                solver.solve_humidity_with_options(
                    &cells, &faces, max_nonlinear, humidity_tolerance, initial, coarse_start,
                    coarse_layer_size,
                )
            } else {
                let mut initial = initial.unwrap_or_else(|| vec![[0.0; 2]; n]);
                if !from_caller
                    && coarse_start
                    && max_krylov > 0
                    && can_coarsen(n, coarse_layer_size.or(solver.paired_layer_size))
                {
                    let (coarse, edges) = coarse_problem(&cells, &faces);
                    if let Ok(approx) = solver.solve(&coarse, &edges, vec![[0.0; 2]; coarse.len()]) {
                        for (cell, w) in initial.iter_mut().enumerate() {
                            *w = approx.water[cell / 4];
                        }
                    }
                }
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
        report.seed_failures,
        report.strict_retry,
        report.warm_start_accepted,
        report.warm_start_rejected,
        report.coarse_start_used,
        report.preconditioner_seconds,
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
            signed_krylov_tolerance: STRICT_SIGNED_KRYLOV_TOLERANCE,
            positive_krylov_tolerance: 2e-14,
            seed_predictor: false,
            paired_layer_size: None,
        }
    }

    fn humidity_cells() -> Vec<Cell> {
        let mut cells = vec![
            Cell {
                beta: 6.0,
                recycling: 0.18,
                source: 1e-6,
                evap: 6e-6,
                saturation: 30.0,
                condensation: 1.0 / 1500.0,
                exchange: 6.0 / 1500.0,
                cloud_saturation: 24.0,
                humidity_spread: 0.1,
                background_exchange: 0.01,
            };
            12
        ];
        cells[0].source = 3e-5;
        cells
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

    #[test]
    fn humidity_closure_converges_and_reports_seed_status() {
        let cells = humidity_cells();
        let report = solver(300)
            .solve_humidity(&cells, &[], 40, 1e-8)
            .unwrap();
        assert!(report.relative_linear <= 1e-8);
        assert!(report.ledger < 1e-8);
        assert!(positive(&report.water));
        assert_eq!(report.seed_failures, 0);
        assert!(!report.strict_retry);
    }

    #[test]
    fn humidity_accepts_a_valid_warm_start_without_running_the_seed() {
        let cells = humidity_cells();
        let cold = solver(300).solve_humidity(&cells, &[], 40, 1e-8).unwrap();
        let warm = solver(300)
            .solve_humidity_with_options(&cells, &[], 40, 1e-8, Some(cold.water), false, None)
            .unwrap();
        assert!(warm.warm_start_accepted);
        assert!(!warm.warm_start_rejected);
        assert_eq!(warm.seed_failures, 0);
        assert!(warm.relative_linear <= 1e-8);
        assert!(warm.ledger < 1e-8);
        assert!(positive(&warm.water));
    }

    #[test]
    fn coarse_start_does_not_combine_the_nside_one_layers() {
        assert!(!can_coarsen(24, Some(12)));
        assert!(can_coarsen(96, Some(48)));
        assert!(can_coarsen(48, None));
    }

    #[test]
    fn humidity_rejects_an_invalid_warm_start_and_uses_the_cold_recovery_path() {
        let cells = humidity_cells();
        let report = solver(300)
            .solve_humidity_with_options(
                &cells, &[], 40, 1e-8, Some(vec![[f64::NAN, -1.0]; cells.len()]), false, None,
            )
            .unwrap();
        assert!(!report.warm_start_accepted);
        assert!(report.warm_start_rejected);
        assert!(report.relative_linear <= 1e-8);
        assert!(report.ledger < 1e-8);
        assert!(positive(&report.water));
    }

    #[test]
    fn coarse_humidity_start_preserves_a_valid_full_grid_closure() {
        let cells = humidity_cells().repeat(4);
        let report = solver(300)
            .solve_humidity_with_options(&cells, &[], 40, 1e-8, None, true, None)
            .unwrap();
        assert!(report.coarse_start_used);
        assert!(report.relative_linear <= 1e-8);
        assert!(report.ledger < 1e-8);
        assert!(positive(&report.water));
    }

    #[test]
    fn paired_preconditioner_inverts_each_vertical_column_block() {
        let layer_size = 6;
        let cells = vec![Cell {
            beta: 2.0,
            recycling: 0.1,
            condensation: 1.0 / 1000.0,
            exchange: 2.0 / 1000.0,
            cloud_saturation: 20.0,
            background_exchange: 0.01,
            ..Cell::default()
        }; layer_size * 2];
        let faces: Vec<_> = (0..layer_size).map(|cell| Face {
            i: cell,
            j: cell + layer_size,
            ij: [0.1, 0.2],
            ji: [0.15, 0.25],
        }).collect();
        let graph = transport(cells.len(), &faces);
        let blocks: Vec<_> = graph.rows.iter().zip(&cells)
            .map(|(row, cell)| Block::new(row.outgoing, *cell, false, 1.0 / 1900.0))
            .collect();
        let paired = paired_blocks(&graph, &blocks, layer_size).unwrap();
        let rhs: Vec<_> = (0..cells.len()).map(|i| [i as f64 + 1.0, 0.5 * i as f64 + 2.0]).collect();
        let mut actual = vec![[0.0; 2]; cells.len()];
        precondition_paired(&graph, &paired, layer_size, &rhs, &mut actual);
        let mut reconstructed = vec![[0.0; 2]; cells.len()];
        apply(&graph, &blocks, &actual, &mut reconstructed);
        for (got, expected) in reconstructed.iter().flatten().zip(rhs.iter().flatten()) {
            assert!((got - expected).abs() < 1e-10);
        }
        assert!(paired_blocks(&graph, &blocks, layer_size - 1).is_none());
    }

    #[test]
    fn humidity_seed_failure_is_visible_and_closure_recovers_from_zero() {
        let cells = humidity_cells();
        let mut limited = solver(300);
        // Make only the linear predictor fail; nonlinear closure still has its Newton solve.
        limited.max_active = 0;
        let report = limited
            .solve_humidity_with_seed_tolerance(
                &cells,
                &[],
                40,
                1e-8,
                HUMIDITY_SEED_TOLERANCE,
                true,
            )
            .unwrap();
        assert_eq!(report.seed_failures, 1);
        assert!(!report.strict_retry);
        assert!(report.ledger < 1e-8);
        assert!(positive(&report.water));
    }

    #[test]
    fn strict_retry_runs_after_fast_closure_error() {
        let cells = humidity_cells();
        let strict_solver = solver(300);
        let report = recover_strictly(Err("injected fast-path failure"), || {
            strict_solver.solve_humidity_with_seed_tolerance(
                &cells,
                &[],
                40,
                1e-8,
                STRICT_HUMIDITY_SEED_TOLERANCE,
                false,
            )
        })
        .unwrap();
        assert!(report.strict_retry);
        assert_eq!(report.seed_failures, 0);
        assert!(report.ledger < 1e-8);
        assert!(positive(&report.water));
    }

    #[test]
    fn coarse_problem_averages_humidity_closure_fields() {
        let mut cells = humidity_cells();
        for (i, cell) in cells.iter_mut().enumerate() {
            let value = i as f64;
            cell.beta = 2.0 + value;
            cell.recycling = value / 100.0;
            cell.source = 1.0 + value;
            cell.evap = 1.0 + value;
            cell.saturation = 10.0 + 2.0 * value;
            cell.condensation = 0.1 + value;
            cell.exchange = 0.2 + value;
            cell.cloud_saturation = 20.0 + value;
            cell.humidity_spread = value / 100.0;
            cell.background_exchange = 0.01 + value / 100.0;
        }
        let (coarse, edges) = coarse_problem(&cells, &[]);
        assert_eq!(coarse.len(), 3);
        assert!(edges.is_empty());
        let mean = |values: &[f64]| values.iter().sum::<f64>() / 4.0;
        let first = &coarse[0];
        assert_eq!(first.beta, mean(&[2.0, 3.0, 4.0, 5.0]));
        assert_eq!(first.recycling, mean(&[0.0, 0.01, 0.02, 0.03]));
        assert_eq!(first.source, mean(&[1.0, 2.0, 3.0, 4.0]));
        assert_eq!(first.condensation, mean(&[0.1, 1.1, 2.1, 3.1]));
        assert_eq!(first.exchange, mean(&[0.2, 1.2, 2.2, 3.2]));
        assert_eq!(first.cloud_saturation, mean(&[20.0, 21.0, 22.0, 23.0]));
        assert_eq!(first.humidity_spread, mean(&[0.0, 0.01, 0.02, 0.03]));
        assert_eq!(first.background_exchange, mean(&[0.01, 0.02, 0.03, 0.04]));
        let weighted_saturation = (1.0 * 10.0 + 2.0 * 12.0 + 3.0 * 14.0 + 4.0 * 16.0) / 10.0;
        assert_eq!(first.saturation, weighted_saturation);
    }
}
