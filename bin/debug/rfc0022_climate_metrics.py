"""Regional rainfall scorecard shared by the G3b and production climate diagnostics."""

from dataclasses import dataclass

import numpy as np
from scipy.sparse import csr_matrix
from scipy.spatial import cKDTree

from app.healpix_grid import PLANET_RADIUS_M, HealpixGrid


@dataclass(frozen=True, eq=False)
class ClimateRegionGrid:
    """The latitude–longitude interface and its overlap with the fine HEALPix rain."""

    lat: np.ndarray
    xyz: np.ndarray
    east: np.ndarray
    ocean: np.ndarray
    target_areas: np.ndarray
    mass_map: csr_matrix
    fine: HealpixGrid

    @property
    def shape(self):
        return self.ocean.shape


def water_budget(solution):
    water = solution.water
    evap = float(water.evaporation_kg_m2_s.mean())
    rain = float(water.effective_precipitation_kg_m2_s.mean())
    return {"tier": solution.solver_tier, "krylov_steps": solution.krylov_steps,
            "sweeps": solution.relaxation_sweeps, "active_iterations": water.iterations,
            "linear_residual": solution.relative_linear_residual,
            "ledger": water.relative_ledger_residual,
            "independent_ledger": abs(evap - rain) / max(evap, rain) if evap or rain else 0.0,
            "evap_kg_m2_s": evap, "rain_kg_m2_s": rain,
            "min_vapor_kg_m2": float(water.vapor_kg_m2.min()),
            "min_cloud_kg_m2": float(water.cloud_kg_m2.min())}


def season_water_budget(dec, answer, ocean):
    """Measure seasonal external fluxes and lifetime on the equal-area solve grid."""
    water = answer.water
    rain = water.effective_precipitation_kg_m2_s.sum()
    evap = water.evaporation_kg_m2_s.sum()
    return {"declination_rad": dec, **water_budget(answer),
            "residence_time_days": float((water.vapor_kg_m2.sum() + water.cloud_kg_m2.sum()) / rain / 86400) if rain else None,
            "inland_water_evap_kg_m2_s": float(water.evaporation_kg_m2_s[~ocean].mean()) if (~ocean).any() else None,
            "recycled_kg_m2_s": float((water.precipitation_kg_m2_s - water.effective_precipitation_kg_m2_s).mean()),
            "ocean_evaporation_share": float(water.evaporation_kg_m2_s[ocean].sum() / evap) if evap else None,
            "ocean_precipitation_share": float(water.effective_precipitation_kg_m2_s[ocean].sum() / rain) if rain else None}


def distance_to_mask(xyz, mask):
    if not mask.any():
        return np.full(mask.shape, np.inf)
    chord = cKDTree(xyz[mask]).query(xyz.reshape(-1, 3), workers=1)[0].reshape(mask.shape)
    return (2.0 * PLANET_RADIUS_M / 1000.0) * np.arcsin(np.clip(chord / 2.0, 0, 1))


def _ratio(a, b):
    return a / b if a is not None and b else None


def boundary_currents(exp, rainfall, sst_departure, current_v, coast_distance):
    """Match temperature and rain across directional coasts in 5-degree bands."""
    if exp.ocean.all() or not exp.ocean.any():
        return []
    xyz = exp.xyz.reshape(-1, 3)
    _, nearest = cKDTree(exp.xyz[~exp.ocean]).query(xyz, workers=1)
    landward_east = np.einsum("ij,ij->i", exp.xyz[~exp.ocean][nearest] - xyz, exp.east)
    landward_east = landward_east.reshape(exp.shape)
    lat = exp.lat[:, None]
    poleward = np.sign(lat) * current_v
    coast = exp.ocean & (coast_distance <= 500) & (abs(landward_east) > 0.25 * coast_distance * 1000 / PLANET_RADIUS_M)
    west = coast & (landward_east < 0) & (poleward > 0.05) & (sst_departure > 0.5)
    east = coast & (landward_east > 0) & (poleward < -0.05) & (sst_departure < -0.5)
    area = exp.target_areas.reshape(exp.shape)
    matches = []
    for hemisphere in (-1, 1):
        for lower in range(20, 60, 5):
            band = (lat * hemisphere >= lower) & (lat * hemisphere < lower + 5)
            warm, cold = west & band, east & band
            if not (warm.any() and cold.any()):
                continue
            matches.append({
                "hemisphere": "N" if hemisphere > 0 else "S", "lower_latitude_deg": lower,
                "area_fraction": [float(area[m].sum()) for m in (warm, cold)],
                "rain_mm_yr": [float(np.average(rainfall[m], weights=area[m])) for m in (warm, cold)],
            })
    return matches


def _striping_fraction(exp, rainfall, open_ocean):
    """Relative RMS of adjacent-row second differences in open-ocean zonal rain."""
    wet = open_ocean & (abs(exp.lat[:, None]) < 65)
    count = wet.sum(axis=1)
    means = np.divide((rainfall * wet).sum(axis=1), count, out=np.zeros(len(count)), where=count > 0)
    return _latitude_roughness(means, count)


def _latitude_roughness(means, coverage):
    wet = coverage > 0
    valid = wet[:-2] & wet[1:-1] & wet[2:]
    if not valid.any():
        return None
    level = float(means[1:-1][valid].mean())
    return _ratio(float(np.sqrt(np.mean(np.diff(means, n=2)[valid]**2))), level)


def _common_band_roughness(rain, lat, weights):
    """Use identical two-degree bands for native and compatibility grid comparisons."""
    bins = np.clip(((lat + 90) // 2).astype(int), 0, 89)
    area = np.bincount(bins, weights=weights * (abs(lat) < 65), minlength=90)
    mass = np.bincount(bins, weights=rain * weights * (abs(lat) < 65), minlength=90)
    mean = np.divide(mass, area, out=np.zeros_like(mass), where=area > 0)
    return _latitude_roughness(mean, area)


def region_metrics(exp, rainfall, native_rain, sst_departure, current_v):
    """Measure the G3b regions using annual interface rain and SST departures."""
    ocean = exp.ocean
    land = ~ocean
    area = exp.target_areas.reshape(exp.shape)
    lat = abs(exp.lat[:, None])
    land_distance = distance_to_mask(exp.xyz, land)
    ocean_distance = distance_to_mask(exp.xyz, ocean)
    open_ocean = ocean & (land_distance > 500.0)
    coastal_ocean = ocean & (land_distance <= 500.0) & (lat >= 20.0) & (lat <= 60.0)
    masks = {
        "equatorial_ocean": open_ocean & (lat < 15.0),
        "subtropical_ocean": open_ocean & (lat >= 20.0) & (lat <= 35.0),
        "warm_coastal_sst_proxy": coastal_ocean & (sst_departure > 0.5),
        "cold_coastal_sst_proxy": coastal_ocean & (sst_departure < -0.5),
        "near_coast_land": land & (ocean_distance < 500.0),
        "deep_interior": land & (ocean_distance > 1500.0),
        "polar_land": land & (lat >= 60.0),
    }
    means = {name: float(np.average(rainfall[mask], weights=area[mask])) if mask.any() else None
             for name, mask in masks.items()}
    coast_bands = (0, 500, 1000, 1500, 2000, np.inf)
    coast_profile = []
    for low, high in zip(coast_bands[:-1], coast_bands[1:], strict=True):
        mask = land & (ocean_distance >= low) & (ocean_distance < high)
        coast_profile.append(float(np.average(rainfall[mask], weights=area[mask])) if mask.any() else None)
    currents = boundary_currents(exp, rainfall, sst_departure, current_v, land_distance)
    native_open = (exp.mass_map.T.tocsr() @ open_ocean.ravel().astype(float)) * exp.fine.npix
    target_lat = np.repeat(exp.lat, exp.shape[1])
    ocean_areas = (area * open_ocean).ravel()
    unit_remap = (exp.mass_map @ np.ones(exp.fine.npix)) / exp.target_areas
    striping = {"native": _common_band_roughness(native_rain, np.degrees(exp.fine.lat_rad), native_open),
                "compatibility": _common_band_roughness(rainfall.ravel(), target_lat, ocean_areas),
                "uniform_remap_control": _common_band_roughness(unit_remap, target_lat, ocean_areas)}

    return {
        "region_mean_mm_yr": means,
        "matched_boundary_currents": currents,
        "open_ocean_row_striping_fraction": _striping_fraction(exp, rainfall, open_ocean),
        "common_band_striping": striping,
        "region_area_fraction": {name: float(area[mask].sum()) for name, mask in masks.items()},
        "equatorial_subtropical_ratio": _ratio(means["equatorial_ocean"], means["subtropical_ocean"]),
        "warm_cold_coastal_sst_proxy_ratio": _ratio(means["warm_coastal_sst_proxy"], means["cold_coastal_sst_proxy"]),
        "interior_coast_ratio": _ratio(means["deep_interior"], means["near_coast_land"]),
        "land_rain_by_coast_distance_mm_yr": coast_profile,
        "global_mean_mm_yr": float(np.sum(rainfall * area)),
        "global_min_mm_yr": float(rainfall.min()),
        "global_max_mm_yr": float(rainfall.max()),
        "area_fraction_over_6000_mm_yr": float(area[rainfall > 6000.0].sum()),
    }
