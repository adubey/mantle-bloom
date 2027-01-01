"""Generated from constants/shared_constants.json by bin/generate_constants.py.

Do not edit by hand; edit constants/shared_constants.json and re-run the generator (#1504).
"""

# Seconds in one nominal 24-hour day.
SECONDS_PER_DAY = 86400.0
# Seconds in one Julian year (365.25 * 86400).
SECONDS_PER_YEAR = 31557600.0
# Nominal days in one Julian year.
EARTH_YEAR_DAYS = 365.25
# Newtonian constant of gravitation (CODATA 2018).
GRAVITATIONAL_CONSTANT_M3_KG_S2 = 6.6743e-11
# Earth mass in kilograms.
EARTH_MASS_KG = 5.9722e+24
# Standard parallel of the Behrmann cylindrical equal-area projection, in degrees.
BEHRMANN_STANDARD_PARALLEL_DEG = 30.0
# Eckert IV scale factor: 2 / sqrt(pi * (4 + pi)).
ECKERT4_C = 0.4222382003157712
# Eckert IV right-hand-side factor: 2 + pi / 2.
ECKERT4_RHS_SCALE = 3.5707963267948966
# 4-byte magic prefix for GET /worlds/{world_id}/globe binary payloads.
GLOBE_MESH_MAGIC = "MBGL"
# Base elevation offset (m) for quantized /range binary frames.
RANGE_ELEVATION_OFFSET_M = -4000.0
# Quantization step (m) for /range binary frame elevations.
RANGE_ELEVATION_STEP_M = 0.25
# Log-scale quantization resolution for /range binary frame river discharge.
RANGE_DISCHARGE_CODES_PER_DECADE = 40.0
