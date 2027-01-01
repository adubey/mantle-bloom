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
