// Generated from constants/shared_constants.json by bin/generate_constants.py.
// Do not edit by hand; edit constants/shared_constants.json and re-run the generator (#1504).

// Nominal days in one Julian year.
export const EARTH_YEAR_DAYS = 365.25;
// Newtonian constant of gravitation (CODATA 2018).
export const GRAVITATIONAL_CONSTANT_M3_KG_S2 = 6.6743e-11;
// Earth mass in kilograms.
export const EARTH_MASS_KG = 5.9722e+24;
// Earth mean radius (km); default for RFC 0025 worlds and PyO3 fallbacks.
export const EARTH_RADIUS_KM = 6371.0;
// Earth surface gravity (m/s^2); default for RFC 0025 worlds and PyO3 fallbacks.
export const EARTH_GRAVITY_M_S2 = 9.81;
// Standard parallel of the Behrmann cylindrical equal-area projection, in degrees.
export const BEHRMANN_STANDARD_PARALLEL_DEG = 30.0;
// Eckert IV scale factor: 2 / sqrt(pi * (4 + pi)).
export const ECKERT4_C = 0.4222382003157712;
// Eckert IV right-hand-side factor: 2 + pi / 2.
export const ECKERT4_RHS_SCALE = 3.5707963267948966;
// 4-byte magic prefix for GET /worlds/{world_id}/globe binary payloads.
export const GLOBE_MESH_MAGIC = "MBGL";
// Base elevation offset (m) for quantized /range binary frames.
export const RANGE_ELEVATION_OFFSET_M = -4000.0;
// Quantization step (m) for /range binary frame elevations.
export const RANGE_ELEVATION_STEP_M = 0.25;
// Log-scale quantization resolution for /range binary frame river discharge.
export const RANGE_DISCHARGE_CODES_PER_DECADE = 40.0;
// Inland lake fill color.
export const LAKE_COLOR_RGB = [58, 92, 122] as const;
// Enclosed sea-tier basin fill color.
export const SEA_COLOR_RGB = [42, 128, 140] as const;
// River overlay color (#4dd8e6).
export const RIVER_COLOR_RGB = [77, 216, 230] as const;
