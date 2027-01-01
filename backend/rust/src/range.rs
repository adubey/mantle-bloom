//! Surface processes for the regional mountain-range view (app/range_model.py): drainage
//! routing, balance-flux glaciers, stream-power river erosion and sediment transport on a
//! square grid with open edges, where water, ice and sediment leaving the map are gone.

use numpy::{PyArray1, PyReadonlyArray1, PyUntypedArrayMethods};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use std::cmp::Reverse;
use std::collections::{BinaryHeap, VecDeque};

const OUTLET_DIR: u8 = 8;
const NEIGHBOURS: [(isize, isize); 8] = [
    (1, 0),
    (1, 1),
    (0, 1),
    (-1, 1),
    (-1, 0),
    (-1, -1),
    (0, -1),
    (1, -1),
];
use crate::generated_constants::EARTH_GRAVITY_M_S2;
use crate::generated_constants::SECONDS_PER_YEAR;
/// Rise per cell across a filled depression, so flats still drain. It builds up over long
/// flats, so it only ever steers routing; water depth uses the true spill level.
const FILL_EPS_M: f64 = 1e-3;
/// Shallower standing water than this is a wet channel, not a lake.
const LAKE_DEPTH_M: f64 = 1.0;
/// Unresolved boulders, bedrock joints and bends: without them channels on a smooth slope
/// run ruler-straight along the grid.
const ROUTING_ROUGHNESS: f64 = 1.5;
/// Fluvial incision `E = K Q^0.5 S`, Q in m^3/yr; K = 3e-6 balances 3 mm/yr of uplift at
/// S ~ 0.03 where Q ~ 1e9 m^3/yr (a ~1000 km^2 mountain catchment).
const FLUVIAL_K: f64 = 3.0e-6;
/// Landslides hold hillslopes at about this gradient when averaged over a few hundred metres.
const THRESHOLD_SLOPE: f64 = 0.7;
/// Frost shattering, mass wasting and rare storms erode even rainless summits: the least
/// runoff (m/yr) the erosion law sees.
const MIN_EROSIVE_RUNOFF: f64 = 0.15;
/// Sediment capacity as a volume fraction of water discharge per unit slope. Lowland rivers
/// like the Ganges carry ~3e-4 by volume at slopes of ~1e-4.
const CAPACITY_PER_SLOPE: f64 = 6.0;
/// Even a near-flat reach keeps its fine load moving.
const MIN_TRANSPORT_SLOPE: f64 = 3.0e-4;
/// Distance over which a river drops 1 - 1/e of the load it can't hold.
const DEPOSIT_LENGTH_M: f64 = 120_000.0;
/// Alluvial fans don't build steeper than this.
const MAX_DEPOSIT_SLOPE: f64 = 0.04;
/// Below this ice discharge (m^3/yr) a cell has snow patches, not a flowing glacier.
const MIN_ICE_FLUX: f64 = 2.0e6;
/// Volume of ice holding a unit volume of water.
const ICE_PER_WATER: f64 = 1000.0 / 917.0;
/// Glen's A (Pa^-3 yr^-1) times four, standing in for basal sliding.
const ICE_FLOW_A: f64 = 3.0e-16;
const ICE_RHO: f64 = 917.0;
/// Abrasion rate per unit ice speed (Humphrey & Raymond 1994).
const GLACIAL_K: f64 = 1.0e-4;
const MAX_GLACIAL_EROSION: f64 = 5.0e-3;

struct Grid {
    nx: usize,
    ny: usize,
    dx: f64,
}

impl Grid {
    fn neighbour(&self, i: usize, d: usize) -> Option<usize> {
        let (ox, oy) = NEIGHBOURS[d];
        let x = (i % self.nx) as isize + ox;
        let y = (i / self.nx) as isize + oy;
        if x < 0 || y < 0 || x >= self.nx as isize || y >= self.ny as isize {
            None
        } else {
            Some(y as usize * self.nx + x as usize)
        }
    }

    fn is_edge(&self, i: usize) -> bool {
        let (x, y) = (i % self.nx, i / self.nx);
        x == 0 || y == 0 || x == self.nx - 1 || y == self.ny - 1
    }

    fn step_length(&self, d: u8) -> f64 {
        if d % 2 == 1 {
            self.dx * std::f64::consts::SQRT_2
        } else {
            self.dx
        }
    }
}

struct Drainage {
    /// Downstream cell; a cell that drains off the map is its own receiver.
    receiver: Vec<u32>,
    dir: Vec<u8>,
    /// Every cell, each after its receiver.
    order: Vec<u32>,
    /// Surface the flow is routed down: filled depressions, tilted by `FILL_EPS_M` a cell.
    filled: Vec<f64>,
    /// True water level (the spill height inside a depression), above `z` only in a lake.
    level: Vec<f64>,
}

#[derive(PartialEq, PartialOrd)]
struct Level(f64);
impl Eq for Level {}
#[allow(clippy::derive_ord_xor_partial_ord)]
impl Ord for Level {
    fn cmp(&self, other: &Self) -> std::cmp::Ordering {
        self.0.total_cmp(&other.0)
    }
}

/// Priority-flood (Barnes et al. 2014) from the map edge, then steepest descent on the
/// filled surface.
fn fill_depressions(grid: &Grid, z: &[f64]) -> (Vec<f64>, Vec<f64>) {
    let n = z.len();
    let mut filled = vec![f64::NAN; n];
    let mut level = z.to_vec();
    let mut heap = BinaryHeap::new();
    let mut pit: VecDeque<usize> = VecDeque::new();
    for i in 0..n {
        if grid.is_edge(i) {
            filled[i] = z[i];
            heap.push(Reverse((Level(z[i]), i as u32)));
        }
    }
    loop {
        let i = match pit.pop_front() {
            Some(i) => i,
            None => match heap.pop() {
                Some(Reverse((_, i))) => i as usize,
                None => break,
            },
        };
        for d in 0..8 {
            let Some(j) = grid.neighbour(i, d) else {
                continue;
            };
            if !filled[j].is_nan() {
                continue;
            }
            level[j] = z[j].max(level[i]);
            if z[j] <= filled[i] {
                filled[j] = filled[i] + FILL_EPS_M;
                pit.push_back(j);
            } else {
                filled[j] = z[j];
                heap.push(Reverse((Level(z[j]), j as u32)));
            }
        }
    }
    (filled, level)
}

/// A fixed pseudo-random number in [0, 1) for each cell and direction.
fn hash01(i: usize, d: usize) -> f64 {
    let mut h = (i as u64)
        .wrapping_mul(8)
        .wrapping_add(d as u64)
        .wrapping_mul(0x9E37_79B9_7F4A_7C15);
    h ^= h >> 31;
    h = h.wrapping_mul(0xBF58_476D_1CE4_E5B9);
    (h >> 11) as f64 / (1u64 << 53) as f64
}

fn drain(grid: &Grid, z: &[f64]) -> Drainage {
    let n = z.len();
    let (filled, level) = fill_depressions(grid, z);
    let mut receiver: Vec<u32> = (0..n as u32).collect();
    let mut dir = vec![OUTLET_DIR; n];
    for i in 0..n {
        if grid.is_edge(i) {
            continue;
        }
        let mut best = 0.0;
        for d in 0..8 {
            let Some(j) = grid.neighbour(i, d) else {
                continue;
            };
            let slope = (filled[i] - filled[j]) / grid.step_length(d as u8)
                * (1.0 + ROUTING_ROUGHNESS * hash01(i, d));
            if slope > best {
                best = slope;
                receiver[i] = j as u32;
                dir[i] = d as u8;
            }
        }
    }
    let order = upstream_order(grid, &receiver);
    Drainage {
        receiver,
        dir,
        order,
        filled,
        level,
    }
}

/// Braun & Willett (2013) stack: breadth-first up the donor tree from every outlet.
fn upstream_order(grid: &Grid, receiver: &[u32]) -> Vec<u32> {
    let n = receiver.len();
    let mut order: Vec<u32> = (0..n as u32)
        .filter(|&i| receiver[i as usize] == i)
        .collect();
    let mut head = 0;
    while head < order.len() {
        let i = order[head] as usize;
        head += 1;
        for d in 0..8 {
            if let Some(j) = grid.neighbour(i, d) {
                if j != i && receiver[j] as usize == i {
                    order.push(j as u32);
                }
            }
        }
    }
    order
}

/// Annual water and ice budgets per cell, all in metres of water per year.
struct Climate<'a> {
    precip: &'a [f64],
    snowfall: &'a [f64],
    melt_potential: &'a [f64],
}

struct Fluxes {
    /// Discharge that drives river erosion: water, subglacial water (taken as the ice
    /// flux) and a floor for rainless ground, m^3/yr.
    erosive: Vec<f64>,
    /// Water discharge leaving each cell, m^3/yr.
    water: Vec<f64>,
    /// Ice discharge leaving each cell, m^3/yr of water equivalent.
    ice: Vec<f64>,
}

/// Route ice and water downstream together. Snow beyond what can melt joins the ice flux;
/// melt beyond the snowfall eats the ice arriving from upstream and becomes river water. A
/// glacier's tongue melts over its whole width, however fine the grid, and calves in a lake.
fn route_fluxes(
    grid: &Grid,
    z: &[f64],
    drainage: &Drainage,
    climate: &Climate,
    runoff_coef: f64,
) -> Fluxes {
    let n = drainage.order.len();
    let area = grid.dx * grid.dx;
    let mut water = vec![0.0; n];
    let mut ice = vec![0.0; n];
    let mut erosive = vec![0.0; n];
    for &i in drainage.order.iter().rev() {
        let i = i as usize;
        let snow = climate.snowfall[i];
        let rain = (climate.precip[i] - snow).max(0.0);
        let melt = climate.melt_potential[i];
        let supply = ice[i] + snow * area;
        let width = if ice[i] < MIN_ICE_FLUX {
            grid.dx
        } else {
            glacier_width(ice[i] * ICE_PER_WATER).max(grid.dx)
        };
        let melted = if drainage.level[i] - z[i] > LAKE_DEPTH_M {
            supply
        } else {
            // Net ablation acts on the full width; snow already fell cell by cell.
            let flanks = (melt - snow).max(0.0) * (width * grid.dx - area);
            (melt * area + flanks).min(supply)
        };
        ice[i] = supply - melted;
        let local = rain * runoff_coef * area + melted;
        water[i] += local;
        erosive[i] += local.max(MIN_EROSIVE_RUNOFF * area);
        let r = drainage.receiver[i] as usize;
        if r != i {
            water[r] += water[i];
            ice[r] += ice[i];
            erosive[r] += erosive[i];
        }
    }
    for i in 0..n {
        erosive[i] += ice[i];
    }
    Fluxes {
        erosive,
        water,
        ice,
    }
}

struct Glaciers {
    thickness: Vec<f64>,
    /// Erosion rate under the ice, m/yr.
    erosion: Vec<f64>,
}

/// Valley width grows slowly with discharge: ~0.6 km at 1e6 m^3 of ice a year, ~4 km at 1e10.
fn glacier_width(flux: f64) -> f64 {
    40.0 * flux.powf(0.2)
}

/// Invert Glen's law for the thickness that carries `flux` at `slope`.
fn glacier_thickness(flux: f64, slope: f64, gravity_m_s2: f64) -> f64 {
    let per_width = flux / glacier_width(flux);
    let drive = (ICE_RHO * gravity_m_s2 * slope.max(0.02)).powi(3);
    (per_width / (0.4 * ICE_FLOW_A * drive))
        .powf(0.2)
        .min(900.0)
}

/// Thickness along each flow line, spread across its valley with a parabolic cross-section
/// so that abrasion widens V-shaped valleys into U-shaped ones.
fn glaciers(grid: &Grid, z: &[f64], drainage: &Drainage, ice: &[f64], gravity_m_s2: f64) -> Glaciers {
    let n = z.len();
    let mut thickness = vec![0.0; n];
    let mut erosion = vec![0.0; n];
    for i in 0..n {
        let r = drainage.receiver[i] as usize;
        if ice[i] < MIN_ICE_FLUX || r == i {
            continue;
        }
        let slope = (drainage.filled[i] - drainage.filled[r]) / grid.step_length(drainage.dir[i]);
        let flux = ice[i] * ICE_PER_WATER;
        let h = glacier_thickness(flux, slope, gravity_m_s2);
        let width = glacier_width(flux);
        let speed = flux / (width * h);
        let rate = (GLACIAL_K * speed).min(MAX_GLACIAL_EROSION);
        stamp_cross_section(grid, z, i, h, width, rate, &mut thickness, &mut erosion);
    }
    Glaciers { thickness, erosion }
}

#[allow(clippy::too_many_arguments)]
fn stamp_cross_section(
    grid: &Grid,
    z: &[f64],
    centre: usize,
    h: f64,
    width: f64,
    rate: f64,
    thickness: &mut [f64],
    erosion: &mut [f64],
) {
    let half = 0.5 * width / grid.dx;
    let radius = half.floor() as isize;
    let (cx, cy) = ((centre % grid.nx) as isize, (centre / grid.nx) as isize);
    let surface = z[centre] + h;
    for oy in -radius..=radius {
        for ox in -radius..=radius {
            let (x, y) = (cx + ox, cy + oy);
            if x < 0 || y < 0 || x >= grid.nx as isize || y >= grid.ny as isize {
                continue;
            }
            let d2 = (ox * ox + oy * oy) as f64;
            let shape = 1.0 - d2 / ((half + 1.0) * (half + 1.0));
            if shape <= 0.0 {
                continue;
            }
            let j = y as usize * grid.nx + x as usize;
            let t = (surface - z[j]).min(h * shape);
            if t > 0.0 {
                thickness[j] = thickness[j].max(t);
                erosion[j] = erosion[j].max(rate * shape);
            }
        }
    }
}

/// Implicit stream-power incision (n = 1) from the outlets up, plus the slope limit.
fn incise(
    grid: &Grid,
    z: &mut [f64],
    drainage: &Drainage,
    erosive: &[f64],
    erodibility: &[f64],
    dt: f64,
) {
    for &i in &drainage.order {
        let i = i as usize;
        let r = drainage.receiver[i] as usize;
        if r == i || z[i] <= z[r] {
            continue;
        }
        let len = grid.step_length(drainage.dir[i]);
        let lake = drainage.level[i] - z[i] > LAKE_DEPTH_M;
        if !lake {
            let f = FLUVIAL_K * erodibility[i] * dt * erosive[i].sqrt() / len;
            z[i] = (z[i] + f * z[r]) / (1.0 + f);
        }
        z[i] = z[i].min(z[r] + THRESHOLD_SLOPE * len);
    }
}

/// Connected bodies of standing water deeper than `LAKE_DEPTH_M`.
struct Lakes {
    /// Lake id per cell, or `u32::MAX` on dry ground.
    id: Vec<u32>,
    cells: Vec<Vec<u32>>,
}

fn find_lakes(grid: &Grid, z: &[f64], level: &[f64]) -> Lakes {
    let wet = |i: usize| level[i] - z[i] > LAKE_DEPTH_M;
    let mut id = vec![u32::MAX; z.len()];
    let mut cells: Vec<Vec<u32>> = Vec::new();
    for start in 0..z.len() {
        if !wet(start) || id[start] != u32::MAX {
            continue;
        }
        let label = cells.len() as u32;
        id[start] = label;
        let mut members = vec![start as u32];
        let mut head = 0;
        while head < members.len() {
            let i = members[head] as usize;
            head += 1;
            for d in 0..8 {
                if let Some(j) = grid.neighbour(i, d) {
                    if wet(j) && id[j] == u32::MAX {
                        id[j] = label;
                        members.push(j as u32);
                    }
                }
            }
        }
        cells.push(members);
    }
    Lakes { id, cells }
}

/// Spread `depth_sum` metres-of-fill over a lake from its deepest point up.
fn settle(z: &mut [f64], members: &[u32], depth_sum: f64) {
    let mut beds: Vec<f64> = members.iter().map(|&i| z[i as usize]).collect();
    beds.sort_by(f64::total_cmp);
    let mut below = 0.0;
    let mut level = beds[0] + depth_sum;
    for k in 0..beds.len() {
        below += beds[k];
        level = (depth_sum + below) / (k + 1) as f64;
        if k + 1 == beds.len() || level <= beds[k + 1] {
            break;
        }
    }
    for &i in members {
        z[i as usize] = z[i as usize].max(level);
    }
}

/// Carry eroded rock downstream. Lakes trap it, and rivers drop what they can't hold.
/// Returns the volume (m^3) that left the map.
fn transport_sediment(
    grid: &Grid,
    z: &mut [f64],
    before: &[f64],
    drainage: &Drainage,
    // Includes subglacial flow, so debris under a glacier is carried on, not piled up.
    discharge: &[f64],
    dt: f64,
) -> f64 {
    let n = z.len();
    let area = grid.dx * grid.dx;
    // Basins as they stood before this step: a freshly cut channel is not a lake.
    let lakes = find_lakes(grid, before, &drainage.level);
    // Room left in each lake and the fill it has caught, both as summed depth (m).
    let mut room: Vec<f64> = lakes
        .cells
        .iter()
        .map(|m| {
            m.iter()
                .map(|&i| (drainage.level[i as usize] - z[i as usize]).max(0.0))
                .sum()
        })
        .collect();
    let mut caught = vec![0.0; lakes.cells.len()];
    let mut load = vec![0.0; n];
    // Lowest bed draining into each cell: depositing above it would dam the river.
    let mut ceiling = vec![f64::INFINITY; n];
    let mut exported = 0.0;
    for &i in drainage.order.iter().rev() {
        let i = i as usize;
        let r = drainage.receiver[i] as usize;
        load[i] += (before[i] - z[i]).max(0.0) * area;
        if r == i {
            exported += load[i];
            continue;
        }
        let lake = lakes.id[i];
        if lake != u32::MAX {
            // Settle where the flow leaves the lake, once its inflows have gathered.
            if lakes.id[r] != lake {
                let k = lake as usize;
                let dropped = load[i].min(room[k] * area);
                load[i] -= dropped;
                room[k] -= dropped / area;
                caught[k] += dropped / area;
            }
        } else {
            let len = grid.step_length(drainage.dir[i]);
            let slope = ((drainage.filled[i] - drainage.filled[r]) / len).max(MIN_TRANSPORT_SLOPE);
            let capacity = CAPACITY_PER_SLOPE * discharge[i] * slope * dt;
            let excess = (load[i] - capacity).max(0.0) * -(-len / DEPOSIT_LENGTH_M).exp_m1();
            let fan = z[r] + MAX_DEPOSIT_SLOPE * len;
            let head = (fan.min(ceiling[i] - FILL_EPS_M) - z[i]).max(0.0);
            let dropped = excess.min(head * area);
            z[i] += dropped / area;
            load[i] -= dropped;
        }
        load[r] += load[i];
        ceiling[r] = ceiling[r].min(z[i]);
    }
    for (members, &fill) in lakes.cells.iter().zip(&caught) {
        if fill > 0.0 {
            settle(z, members, fill);
        }
    }
    exported
}

/// Edge cells are where water leaves, so no river runs through them to shape them. The north
/// and south edges, far out on the two continents, are fixed at the base level their rivers
/// run down to. The west and east edges, which the range runs through, erode as fast as their
/// inland neighbour did, and flexure can't sink them far below it.
/// Returns the rock volume (m^3) this took off the map; negative if it added rock.
fn set_edges(grid: &Grid, z: &mut [f64], before: &[f64], base_level: f64) -> f64 {
    let (nx, ny) = (grid.nx, grid.ny);
    let mut removed = 0.0;
    for y in 0..ny {
        for x in 0..nx {
            let i = y * nx + x;
            if !grid.is_edge(i) {
                continue;
            }
            let old = z[i];
            if y == 0 || y == ny - 1 {
                z[i] = base_level;
            } else {
                let inland = y * nx + x.clamp(1, nx - 2);
                let eroded = (before[inland] - z[inland]).max(0.0);
                let lowered = (old - eroded).max(old.min(base_level));
                z[i] = lowered.max((z[inland] - 0.5).min(base_level));
            }
            removed += (old - z[i]) * grid.dx * grid.dx;
        }
    }
    removed
}

struct Settings {
    runoff_coef: f64,
    base_level: f64,
    dt: f64,
    gravity_m_s2: f64,
}

struct StepOutput {
    z: Vec<f64>,
    discharge: Vec<f32>,
    ice: Vec<f32>,
    lake: Vec<f32>,
    dir: Vec<u8>,
    sediment_out: f64,
    edge_out: f64,
}

fn step(
    grid: &Grid,
    mut z: Vec<f64>,
    climate: &Climate,
    erodibility: &[f64],
    settings: &Settings,
) -> StepOutput {
    let dt = settings.dt;
    let drainage = drain(grid, &z);
    let fluxes = route_fluxes(grid, &z, &drainage, climate, settings.runoff_coef);
    let ice = glaciers(grid, &z, &drainage, &fluxes.ice, settings.gravity_m_s2);
    let before = z.clone();
    for i in 0..z.len() {
        let r = drainage.receiver[i] as usize;
        // Ice abrades down to the bed of the cell below, no further: letting it overdeepen
        // compounds cell by cell into trenches the water can never leave.
        z[i] = (z[i] - ice.erosion[i] * dt).max(before[r].min(before[i]));
    }
    incise(grid, &mut z, &drainage, &fluxes.erosive, erodibility, dt);
    let sediment_out = transport_sediment(grid, &mut z, &before, &drainage, &fluxes.erosive, dt);
    let edge_out = set_edges(grid, &mut z, &before, settings.base_level);
    // Depth of the water that stood in each basin while this step's rivers ran.
    let lake = (0..z.len())
        .map(|i| {
            let depth = drainage.level[i] - before[i];
            if depth > LAKE_DEPTH_M {
                depth as f32
            } else {
                0.0
            }
        })
        .collect();
    StepOutput {
        discharge: fluxes
            .water
            .iter()
            .map(|q| (q / SECONDS_PER_YEAR) as f32)
            .collect(),
        ice: ice.thickness.iter().map(|&t| t as f32).collect(),
        lake,
        dir: drainage.dir,
        z,
        sediment_out,
        edge_out,
    }
}

/// One surface-process step on an `ny` x `nx` grid (row-major, flattened). Returns
/// `(z, discharge_m3s, ice_m, lake_depth_m, flow_dir, sediment_out_m3, edge_out_m3)`.
#[pyfunction]
#[pyo3(signature = (z, nx, precip, snowfall, melt_potential, erodibility, runoff_coef, base_level, dx, dt, gravity_m_s2 = EARTH_GRAVITY_M_S2))]
#[allow(clippy::too_many_arguments, clippy::type_complexity)]
pub fn range_surface_step_rs<'py>(
    py: Python<'py>,
    z: PyReadonlyArray1<'py, f64>,
    nx: usize,
    precip: PyReadonlyArray1<'py, f64>,
    snowfall: PyReadonlyArray1<'py, f64>,
    melt_potential: PyReadonlyArray1<'py, f64>,
    erodibility: PyReadonlyArray1<'py, f64>,
    runoff_coef: f64,
    base_level: f64,
    dx: f64,
    dt: f64,
    gravity_m_s2: f64,
) -> PyResult<(
    Bound<'py, PyArray1<f64>>,
    Bound<'py, PyArray1<f32>>,
    Bound<'py, PyArray1<f32>>,
    Bound<'py, PyArray1<f32>>,
    Bound<'py, PyArray1<u8>>,
    f64,
    f64,
)> {
    let n = z.len();
    if nx < 3 || !n.is_multiple_of(nx) || n / nx < 3 {
        return Err(PyValueError::new_err("grid must be at least 3 x 3"));
    }
    let fields = [&precip, &snowfall, &melt_potential, &erodibility];
    if fields.iter().any(|f| f.len() != n) {
        return Err(PyValueError::new_err("all fields must match z in length"));
    }
    if !gravity_m_s2.is_finite() || gravity_m_s2 <= 0.0 {
        return Err(PyValueError::new_err("gravity_m_s2 must be finite and positive"));
    }
    let grid = Grid { nx, ny: n / nx, dx };
    let z = z.as_slice()?.to_vec();
    let climate = Climate {
        precip: precip.as_slice()?,
        snowfall: snowfall.as_slice()?,
        melt_potential: melt_potential.as_slice()?,
    };
    let erodibility = erodibility.as_slice()?;
    let settings = Settings {
        runoff_coef,
        base_level,
        dt,
        gravity_m_s2,
    };
    let out = py.detach(|| step(&grid, z, &climate, erodibility, &settings));
    Ok((
        PyArray1::from_vec(py, out.z),
        PyArray1::from_vec(py, out.discharge),
        PyArray1::from_vec(py, out.ice),
        PyArray1::from_vec(py, out.lake),
        PyArray1::from_vec(py, out.dir),
        out.sediment_out,
        out.edge_out,
    ))
}
