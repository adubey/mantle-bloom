// Generated from constants/shared_constants.json by bin/generate_constants.py.
// Do not edit by hand; edit constants/shared_constants.json and re-run the generator (#1504).

/// Seconds in one nominal 24-hour day.
#[allow(dead_code)]
pub const SECONDS_PER_DAY: f64 = 86400.0;
/// Seconds in one Julian year (365.25 * 86400).
#[allow(dead_code)]
pub const SECONDS_PER_YEAR: f64 = 31557600.0;
/// Nominal days in one Julian year.
#[allow(dead_code)]
pub const EARTH_YEAR_DAYS: f64 = 365.25;
/// Newtonian constant of gravitation (CODATA 2018).
#[allow(dead_code)]
pub const GRAVITATIONAL_CONSTANT_M3_KG_S2: f64 = 6.6743e-11;
/// Earth mass in kilograms.
#[allow(dead_code)]
pub const EARTH_MASS_KG: f64 = 5.9722e+24;
/// Earth mean radius (km); default for RFC 0025 worlds and PyO3 fallbacks.
#[allow(dead_code)]
pub const EARTH_RADIUS_KM: f64 = 6371.0;
/// Earth surface gravity (m/s^2); default for RFC 0025 worlds and PyO3 fallbacks.
#[allow(dead_code)]
pub const EARTH_GRAVITY_M_S2: f64 = 9.81;
/// Legacy Earth rotation rate (rad/s) for the wind solver and G1 diagnostic (RFC 0025 §7).
#[allow(dead_code)]
pub const EARTH_OMEGA_WIND_RAD_S: f64 = 7.2921e-05;
/// Legacy Earth rotation rate (rad/s) for the fluid/CFD solver (RFC 0025 §7).
#[allow(dead_code)]
pub const EARTH_OMEGA_FLUID_RAD_S: f64 = 7.292e-05;
/// Standard sea-level air density (kg/m^3) used as the default in OceanSolver.
#[allow(dead_code)]
pub const OCEAN_AIR_DENSITY_KG_M3: f64 = 1.225;
/// Standard parallel of the Behrmann cylindrical equal-area projection, in degrees.
#[allow(dead_code)]
pub const BEHRMANN_STANDARD_PARALLEL_DEG: f64 = 30.0;
/// Eckert IV scale factor: 2 / sqrt(pi * (4 + pi)).
#[allow(dead_code)]
pub const ECKERT4_C: f64 = 0.4222382003157712;
/// Eckert IV right-hand-side factor: 2 + pi / 2.
#[allow(dead_code)]
pub const ECKERT4_RHS_SCALE: f64 = 3.5707963267948966;
/// 4-byte magic prefix for GET /worlds/{world_id}/globe binary payloads.
#[allow(dead_code)]
pub const GLOBE_MESH_MAGIC: &str = "MBGL";
/// Base elevation offset (m) for quantized /range binary frames.
#[allow(dead_code)]
pub const RANGE_ELEVATION_OFFSET_M: f64 = -4000.0;
/// Quantization step (m) for /range binary frame elevations.
#[allow(dead_code)]
pub const RANGE_ELEVATION_STEP_M: f64 = 0.25;
/// Log-scale quantization resolution for /range binary frame river discharge.
#[allow(dead_code)]
pub const RANGE_DISCHARGE_CODES_PER_DECADE: f64 = 40.0;
/// Map canvas background color (#0b1020).
#[allow(dead_code)]
pub const BACKGROUND_RGB: [u8; 3] = [11, 16, 32];
/// Inland lake fill color.
#[allow(dead_code)]
pub const LAKE_COLOR_RGB: [u8; 3] = [58, 92, 122];
/// Enclosed sea-tier basin fill color.
#[allow(dead_code)]
pub const SEA_COLOR_RGB: [u8; 3] = [42, 128, 140];
/// River overlay color (#4dd8e6).
#[allow(dead_code)]
pub const RIVER_COLOR_RGB: [u8; 3] = [77, 216, 230];
/// Grounded glacier overlay color.
#[allow(dead_code)]
pub const GLACIER_COLOR_RGB: [u8; 3] = [221, 240, 245];
/// Elevation-view mountain relief overlay color.
#[allow(dead_code)]
pub const MOUNTAIN_OVERLAY_RGB: [u8; 3] = [196, 64, 56];
/// Elevation-view plains & plateaus overlay color.
#[allow(dead_code)]
pub const PLAINS_PLATEAU_OVERLAY_RGB: [u8; 3] = [214, 188, 74];
/// Opacity of terrain relief overlay washes.
#[allow(dead_code)]
pub const TERRAIN_OVERLAY_ALPHA: f64 = 0.35;
/// Voronoi cell splat overlap multiplier to prevent hairline gaps.
#[allow(dead_code)]
pub const CELL_OVERLAP_FACTOR: f64 = 1.15;
/// Gaussian antialiasing blur radius (px) for filled cells.
#[allow(dead_code)]
pub const CELL_BLUR_RADIUS_PX: f64 = 1.0;
/// Gaussian antialiasing blur radius (px) for river lines.
#[allow(dead_code)]
pub const RIVER_BLUR_RADIUS_PX: f64 = 0.6;
/// Hypsometric elevation color ramp stops (m relative to sea level).
#[allow(dead_code)]
pub const ELEVATION_STOP_E: [f64; 11] = [-11000.0, -4000.0, -1500.0, -200.0, 0.0, 40.0, 200.0, 1200.0, 3000.0, 6000.0, 9000.0];
/// Hypsometric elevation color ramp RGB values matching ELEVATION_STOP_E.
#[allow(dead_code)]
pub const ELEVATION_STOP_RGB: [[f64; 3]; 11] = [
    [10.0, 10.0, 40.0],
    [15.0, 40.0, 110.0],
    [40.0, 110.0, 190.0],
    [90.0, 160.0, 205.0],
    [150.0, 195.0, 222.0],
    [205.0, 205.0, 155.0],
    [90.0, 150.0, 60.0],
    [170.0, 160.0, 90.0],
    [120.0, 90.0, 60.0],
    [195.0, 188.0, 178.0],
    [222.0, 217.0, 210.0],
];
/// Half-width of Combined-view relief shading applied to biome colors.
#[allow(dead_code)]
pub const BIOME_SHADE_AMPLITUDE: f64 = 0.25;
/// Minimum neighbour share to relabel a speckle biome cell.
#[allow(dead_code)]
pub const BIOME_VOTE_MIN_NEIGHBOUR_FRACTION: f64 = 0.65;
/// Number of biome majority-vote cleanup passes.
#[allow(dead_code)]
pub const BIOME_VOTE_ITERATIONS: usize = 2;
/// Minimum disagreeing neighbours before a biome cell counts as ragged.
#[allow(dead_code)]
pub const BIOME_RAGGED_MIN_DISAGREEING_NEIGHBOURS: usize = 6;
/// Soft-biome transition width for temperature comparisons (deg C).
#[allow(dead_code)]
pub const SOFT_TEMP_BLEND_C: f64 = 1.4;
/// Soft-biome transition width for seasonal share fractions.
#[allow(dead_code)]
pub const SOFT_SHARE_BLEND: f64 = 0.04;
/// Soft-biome transition width for month-count comparisons.
#[allow(dead_code)]
pub const SOFT_MONTHS_BLEND: f64 = 0.5;
/// Soft-biome transition width for latitude bands (deg).
#[allow(dead_code)]
pub const SOFT_LAT_BLEND_DEG: f64 = 1.5;
/// Soft-biome transition width for continentality.
#[allow(dead_code)]
pub const SOFT_CONTINENTALITY_BLEND: f64 = 0.05;
/// Soft-biome transition width for single-month precipitation (mm).
#[allow(dead_code)]
pub const SOFT_PRECIP_MONTH_BLEND_MM: f64 = 12.0;
/// Proportional soft-biome transition width for annual/aridity precipitation thresholds.
#[allow(dead_code)]
pub const SOFT_PRECIP_FRACTION: f64 = 0.08;
/// Minimum soft-biome transition width for precipitation thresholds (mm).
#[allow(dead_code)]
pub const SOFT_PRECIP_FLOOR_MM: f64 = 20.0;
/// Sea-surface-temperature realm cutoffs (deg C) for pelagic biomes.
#[allow(dead_code)]
pub const PELAGIC_SST_EDGES: [f64; 4] = [2.0, 12.0, 19.0, 24.0];
/// Latitude cutoff (deg) for the equatorial pelagic band.
#[allow(dead_code)]
pub const EQUATORIAL_LAT_DEG: f64 = 6.0;
/// Freezing point of seawater (deg C).
#[allow(dead_code)]
pub const SEAWATER_FREEZING_C: f64 = -1.8;
/// Background upward ocean heat flux under sea ice (W/m^2).
#[allow(dead_code)]
pub const OCEAN_HEAT_FLUX_W_M2: f64 = 2.0;
/// Perennial sea-ice cover fraction threshold for the Polar Sea Ice biome.
#[allow(dead_code)]
pub const POLAR_SEA_ICE_FRACTION: f64 = 0.5;
/// Lower edge of the marginal sea-ice cover ramp.
#[allow(dead_code)]
pub const PERENNIAL_COVER_LOW: f64 = 0.65;
/// Upper edge of the marginal sea-ice cover ramp.
#[allow(dead_code)]
pub const PERENNIAL_COVER_HIGH: f64 = 1.25;
/// Baseline normalized sunlight factor.
#[allow(dead_code)]
pub const SUNLIGHT: f64 = 1.0;
/// Minimum normalized insolation floor.
#[allow(dead_code)]
pub const INSOLATION_FLOOR: f64 = 0.03;
/// Declination samples used to integrate annual-mean insolation.
#[allow(dead_code)]
pub const AXIAL_TILT_DECLINATION_SAMPLES: usize = 24;
/// Baseline land temperature map minimum (deg C).
#[allow(dead_code)]
pub const LAND_TEMP_MIN_C: f64 = -32.0;
/// Baseline land temperature map range (deg C).
#[allow(dead_code)]
pub const LAND_TEMP_RANGE_C: f64 = 68.085;
/// Baseline ocean temperature map minimum (deg C).
#[allow(dead_code)]
pub const WATER_TEMP_MIN_C: f64 = -2.0;
/// Baseline ocean temperature map range (deg C).
#[allow(dead_code)]
pub const WATER_TEMP_RANGE_C: f64 = 30.0;
