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
# Earth mean radius (km); default for RFC 0025 worlds and PyO3 fallbacks.
EARTH_RADIUS_KM = 6371.0
# Earth surface gravity (m/s^2); default for RFC 0025 worlds and PyO3 fallbacks.
EARTH_GRAVITY_M_S2 = 9.81
# Legacy Earth rotation rate (rad/s) for the wind solver and G1 diagnostic (RFC 0025 §7).
EARTH_OMEGA_WIND_RAD_S = 7.2921e-05
# Legacy Earth rotation rate (rad/s) for the fluid/CFD solver (RFC 0025 §7).
EARTH_OMEGA_FLUID_RAD_S = 7.292e-05
# Standard sea-level air density (kg/m^3) used as the default in OceanSolver.
OCEAN_AIR_DENSITY_KG_M3 = 1.225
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
# Map canvas background color (#0b1020).
BACKGROUND_RGB = (11, 16, 32)
# Inland lake fill color.
LAKE_COLOR_RGB = (58, 92, 122)
# Enclosed sea-tier basin fill color.
SEA_COLOR_RGB = (42, 128, 140)
# River overlay color (#4dd8e6).
RIVER_COLOR_RGB = (77, 216, 230)
# Grounded glacier overlay color.
GLACIER_COLOR_RGB = (221, 240, 245)
# Elevation-view mountain relief overlay color.
MOUNTAIN_OVERLAY_RGB = (196, 64, 56)
# Elevation-view plains & plateaus overlay color.
PLAINS_PLATEAU_OVERLAY_RGB = (214, 188, 74)
# Opacity of terrain relief overlay washes.
TERRAIN_OVERLAY_ALPHA = 0.35
# Voronoi cell splat overlap multiplier to prevent hairline gaps.
CELL_OVERLAP_FACTOR = 1.15
# Gaussian antialiasing blur radius (px) for filled cells.
CELL_BLUR_RADIUS_PX = 1.0
# Gaussian antialiasing blur radius (px) for river lines.
RIVER_BLUR_RADIUS_PX = 0.6
# Hypsometric elevation color ramp stops (m relative to sea level).
ELEVATION_STOP_E = (-11000.0, -4000.0, -1500.0, -200.0, 0.0, 40.0, 200.0, 1200.0, 3000.0, 6000.0, 9000.0)
# Hypsometric elevation color ramp RGB values matching ELEVATION_STOP_E.
ELEVATION_STOP_RGB = (
    (10.0, 10.0, 40.0),
    (15.0, 40.0, 110.0),
    (40.0, 110.0, 190.0),
    (90.0, 160.0, 205.0),
    (150.0, 195.0, 222.0),
    (205.0, 205.0, 155.0),
    (90.0, 150.0, 60.0),
    (170.0, 160.0, 90.0),
    (120.0, 90.0, 60.0),
    (195.0, 188.0, 178.0),
    (222.0, 217.0, 210.0),
)
# Half-width of Combined-view relief shading applied to biome colors.
BIOME_SHADE_AMPLITUDE = 0.25
# Minimum neighbour share to relabel a speckle biome cell.
BIOME_VOTE_MIN_NEIGHBOUR_FRACTION = 0.65
# Number of biome majority-vote cleanup passes.
BIOME_VOTE_ITERATIONS = 2
# Minimum disagreeing neighbours before a biome cell counts as ragged.
BIOME_RAGGED_MIN_DISAGREEING_NEIGHBOURS = 6
# Soft-biome transition width for temperature comparisons (deg C).
SOFT_TEMP_BLEND_C = 1.4
# Soft-biome transition width for seasonal share fractions.
SOFT_SHARE_BLEND = 0.04
# Soft-biome transition width for month-count comparisons.
SOFT_MONTHS_BLEND = 0.5
# Soft-biome transition width for latitude bands (deg).
SOFT_LAT_BLEND_DEG = 1.5
# Soft-biome transition width for continentality.
SOFT_CONTINENTALITY_BLEND = 0.05
# Soft-biome transition width for single-month precipitation (mm).
SOFT_PRECIP_MONTH_BLEND_MM = 12.0
# Proportional soft-biome transition width for annual/aridity precipitation thresholds.
SOFT_PRECIP_FRACTION = 0.08
# Minimum soft-biome transition width for precipitation thresholds (mm).
SOFT_PRECIP_FLOOR_MM = 20.0
# Sea-surface-temperature realm cutoffs (deg C) for pelagic biomes.
PELAGIC_SST_EDGES = (2.0, 12.0, 19.0, 24.0)
# Latitude cutoff (deg) for the equatorial pelagic band.
EQUATORIAL_LAT_DEG = 6.0
# Freezing point of seawater (deg C).
SEAWATER_FREEZING_C = -1.8
# Background upward ocean heat flux under sea ice (W/m^2).
OCEAN_HEAT_FLUX_W_M2 = 2.0
# Perennial sea-ice cover fraction threshold for the Polar Sea Ice biome.
POLAR_SEA_ICE_FRACTION = 0.5
# Lower edge of the marginal sea-ice cover ramp.
PERENNIAL_COVER_LOW = 0.65
# Upper edge of the marginal sea-ice cover ramp.
PERENNIAL_COVER_HIGH = 1.25
# Baseline normalized sunlight factor.
SUNLIGHT = 1.0
# Minimum normalized insolation floor.
INSOLATION_FLOOR = 0.03
# Declination samples used to integrate annual-mean insolation.
AXIAL_TILT_DECLINATION_SAMPLES = 24
# Baseline land temperature map minimum (deg C).
LAND_TEMP_MIN_C = -32.0
# Baseline land temperature map range (deg C).
LAND_TEMP_RANGE_C = 68.085
# Baseline ocean temperature map minimum (deg C).
WATER_TEMP_MIN_C = -2.0
# Baseline ocean temperature map range (deg C).
WATER_TEMP_RANGE_C = 30.0
