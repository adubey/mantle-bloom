"""The watershed lesson (#1223): follow a year of rain and snow through one drainage basin.

Built in memory from the same fixed seed as `lesson_rain.py` (seed 22, 500x500 grid, 40 steps of
20,000 years), so no saved world is needed. Water is re-solved on the final frozen terrain at
50, 100, 150 and 200% rainfall (`MountainRange.water_year`), because the fields left by `step()`
belong to pre-erosion terrain and miss closure by up to 0.37%.
"""

from __future__ import annotations

import base64
import threading
from collections import OrderedDict
from dataclasses import dataclass

import numpy as np

from . import lesson_params, lesson_watershed_render, range_model

SEED = 22
GRID_CELLS = 500  # 2 km cells
BUILD_STEPS = 40
STEP_YEARS = 20_000.0
MIN_RIVER_M3_S = 50.0
CLOSURE_TOL = 1e-6
ICE_DENSITY_RATIO = 0.917  # ICE_RHO (917) / water density (1000)
SNAP_RADIUS_KM = 10.0
EXPLORE_CACHE_MAXSIZE = 64

# Three disjoint, interior, non-lake, ice-free-outlet watersheds verified on seed 22:
# - icy & lakes receive nearly the same rain (~141 km^3/yr) and river flow (~99-100 km^3/yr)
#   but differ 40x in lake storage (3.1 vs 134.2 km^3).
# - dry sits on the lee side with about a third of the rain, tiny lakes (0.96 km^3), and no ice.
GUIDED_OUTLETS: tuple[tuple[str, int, int], ...] = (
    ("icy", 177, 32),
    ("lakes", 167, 325),
    ("dry", 403, 28),
)


@dataclass(frozen=True)
class _CellBudget:
    area_km2: float
    rain_km3_yr: float
    snow_km3_yr: float
    precip_km3_yr: float
    evap_km3_yr: float
    river_km3_yr: float
    river_m3_s: float
    lake_km3: float
    glacier_water_km3: float
    residual_rel: float


def _trace_mask(rec: np.ndarray, shape: tuple[int, int], outlet_row: int, outlet_col: int) -> np.ndarray:
    """Boolean mask of every cell draining to `(outlet_row, outlet_col)` (inclusive).

    Sets `p[o] = o` before pointer-jumping so interior outlets act as roots instead of walking
    all the way to the map edge (#1223).
    """
    nx = shape[1]
    o = outlet_row * nx + outlet_col
    p = np.where(rec >= 0, rec, np.arange(rec.size, dtype=np.int64))
    p[o] = o
    while True:
        nxt = p[p]
        if np.array_equal(nxt, p):
            break
        p = nxt
    return (p == o).reshape(shape)


def _budget_payload(b: _CellBudget) -> dict:
    return {
        "area_km2": round(b.area_km2, 1),
        "rain_km3_yr": round(b.rain_km3_yr, 4),
        "snow_km3_yr": round(b.snow_km3_yr, 4),
        "precip_km3_yr": round(b.precip_km3_yr, 4),
        "evap_km3_yr": round(b.evap_km3_yr, 4),
        "river_km3_yr": round(b.river_km3_yr, 4),
        "river_m3_s": round(b.river_m3_s, 1),
        "lake_km3": round(b.lake_km3, 4),
        "glacier_water_km3": round(b.glacier_water_km3, 4),
        "residual_rel": b.residual_rel,
    }


def _coord_from_rc(row: int, col: int, dx_km: float) -> tuple[float, float]:
    return (col + 0.5) * dx_km, (row + 0.5) * dx_km


def _rc_from_coord(east_km: float, north_km: float, n: int, dx_km: float) -> tuple[int, int]:
    col = min(max(int(east_km / dx_km), 0), n - 1)
    row = min(max(int(north_km / dx_km), 0), n - 1)
    return row, col


class WatershedLesson:
    """In-memory watershed lesson world; read-only after construction."""

    def __init__(self) -> None:
        model = range_model.MountainRange(n=GRID_CELLS, seed=SEED)
        for _ in range(BUILD_STEPS):
            model.step(STEP_YEARS)
        self._n = model.n
        self._dx = model.dx
        self._dx_km = model.dx / 1000.0
        self._cell_area_m2 = model.dx * model.dx
        self._cell_area_km2 = self._dx_km * self._dx_km
        self._wys: dict[int, range_model.WaterYear] = {
            pct: model.water_year(pct / 100.0) for pct in lesson_params.WATERSHED_RAIN_STOPS
        }
        base = self._wys[100]
        self._flow_dir = base.flow_dir
        self._rec, _ = base._receiver_flat()
        self._imbalances: dict[int, np.ndarray] = {
            pct: wy.imbalance() for pct, wy in self._wys.items()
        }

        interior = np.zeros((self._n, self._n), dtype=bool)
        interior[1:-1, 1:-1] = True
        self._river_mask = (
            interior & (self._flow_dir < 8) & (base.lake <= 1.0) & (base.discharge >= MIN_RIVER_M3_S)
        )
        closes = np.ones((self._n, self._n), dtype=bool)
        for pct in lesson_params.WATERSHED_RAIN_STOPS:
            closes &= (self._imbalances[pct] <= CLOSURE_TOL)
        self._closes_mask = closes
        self._eligible_mask = self._river_mask & self._closes_mask

        self._maps: dict[str, str] = {
            str(pct): lesson_watershed_render.render_land_map(model.z, self._wys[pct], self._river_mask, self._dx)
            for pct in lesson_params.WATERSHED_RAIN_STOPS
        }
        self._stage_maps: dict[str, str] = {
            "dry": lesson_watershed_render.render_stage_map(
                model.z, base, self._river_mask, self._dx,
                show_rivers=False, show_lakes=False, show_snow=False, show_glaciers=False,
            ),
            "rain": lesson_watershed_render.render_stage_map(
                model.z, base, self._river_mask, self._dx,
                show_rivers=True, show_lakes=False, show_snow=False, show_glaciers=False,
            ),
            "lakes": lesson_watershed_render.render_stage_map(
                model.z, base, self._river_mask, self._dx,
                show_rivers=True, show_lakes=True, show_snow=False, show_glaciers=False,
            ),
            "snow": lesson_watershed_render.render_stage_map(
                model.z, base, self._river_mask, self._dx,
                show_rivers=True, show_lakes=True, show_snow=True, show_glaciers=False,
            ),
        }
        self._flow_b64 = base64.b64encode(self._flow_dir.astype(np.uint8).tobytes()).decode("ascii")
        self._lock = threading.Lock()
        self._explore_cache: OrderedDict[tuple[int, int], dict] = OrderedDict()

        # Precompute the three guided outlets and bundle them with `land()` to avoid a burst on
        # shared school IP addresses (60 req / 10 s limit on hosted.py).
        self._guided_basins: dict[str, dict] = {}
        self._guided_entries: list[dict] = []
        for gid, row, col in GUIDED_OUTLETS:
            east_km, north_km = _coord_from_rc(row, col, self._dx_km)
            basin = self._compute_basin(row, col, guided_id=gid)
            self._guided_basins[gid] = basin
            self._guided_entries.append({
                "id": gid,
                "row": row,
                "col": col,
                "east_km": round(east_km, 1),
                "north_km": round(north_km, 1),
                "basin": basin,
            })

        self._land_payload = {
            "n": self._n,
            "dx_km": self._dx_km,
            "rain_stops": list(lesson_params.WATERSHED_RAIN_STOPS),
            "maps": self._maps,
            "stage_maps": self._stage_maps,
            "flow_dir_b64": self._flow_b64,
            "guided_outlets": self._guided_entries,
        }

    def _compute_budget(self, mask: np.ndarray, row: int, col: int, pct: int) -> _CellBudget:
        wy = self._wys[pct]
        area_m2 = self._cell_area_m2
        area_km2 = float(mask.sum()) * self._cell_area_km2
        rain_m3_yr = float(wy.rain[mask].sum()) * area_m2
        snow_m3_yr = float(wy.snow[mask].sum()) * area_m2
        precip_m3_yr = rain_m3_yr + snow_m3_yr
        evap_m3_yr = rain_m3_yr * (1.0 - range_model.RUNOFF_COEFFICIENT)
        river_m3_s = float(wy.discharge[row, col])
        river_m3_yr = river_m3_s * range_model.SECONDS_PER_YEAR
        lake_km3 = float(wy.lake[mask].sum()) * area_m2 / 1e9
        glacier_water_km3 = float(wy.ice[mask].sum()) * area_m2 * ICE_DENSITY_RATIO / 1e9
        residual_rel = abs(precip_m3_yr - evap_m3_yr - river_m3_yr) / precip_m3_yr if precip_m3_yr > 0.0 else 0.0
        return _CellBudget(
            area_km2=area_km2,
            rain_km3_yr=rain_m3_yr / 1e9,
            snow_km3_yr=snow_m3_yr / 1e9,
            precip_km3_yr=precip_m3_yr / 1e9,
            evap_km3_yr=evap_m3_yr / 1e9,
            river_km3_yr=river_m3_yr / 1e9,
            river_m3_s=river_m3_s,
            lake_km3=lake_km3,
            glacier_water_km3=glacier_water_km3,
            residual_rel=residual_rel,
        )

    def _compute_basin(self, row: int, col: int, *, guided_id: str | None = None) -> dict:
        mask = _trace_mask(self._rec, (self._n, self._n), row, col)
        budgets = {
            str(pct): _budget_payload(self._compute_budget(mask, row, col, pct))
            for pct in lesson_params.WATERSHED_RAIN_STOPS
        }
        east_km, north_km = _coord_from_rc(row, col, self._dx_km)
        return {
            "outlet": {
                "row": row,
                "col": col,
                "east_km": round(east_km, 1),
                "north_km": round(north_km, 1),
                "guided_id": guided_id,
            },
            "reason": None,
            "overlay_base64": lesson_watershed_render.render_basin_overlay(mask),
            "budgets": budgets,
        }

    def _snap_river(self, east_km: float, north_km: float, row: int, col: int) -> tuple[int, int] | None:
        """Exact cell if it is a river cell, otherwise the nearest river cell centre within SNAP_RADIUS_KM."""
        if self._river_mask[row, col]:
            return row, col
        reach = int(np.ceil(SNAP_RADIUS_KM / self._dx_km)) + 1
        r0, r1 = max(row - reach, 0), min(row + reach + 1, self._n)
        c0, c1 = max(col - reach, 0), min(col + reach + 1, self._n)
        window = self._river_mask[r0:r1, c0:c1]
        if not window.any():
            return None
        rr, cc = np.nonzero(window)
        rr = rr + r0
        cc = cc + c0
        cand_east = (cc + 0.5) * self._dx_km
        cand_north = (rr + 0.5) * self._dx_km
        d2 = (cand_east - east_km) ** 2 + (cand_north - north_km) ** 2
        best = int(np.argmin(d2))
        if float(d2[best]) > SNAP_RADIUS_KM ** 2:
            return None
        return int(rr[best]), int(cc[best])

    def land(self) -> dict:
        return self._land_payload

    def basin_at(self, east_km: float, north_km: float) -> dict:
        """Resolve a click `(east_km, north_km)` to an exact or snapped river outlet and its budgets."""
        row, col = _rc_from_coord(east_km, north_km, self._n, self._dx_km)
        snapped = self._snap_river(east_km, north_km, row, col)
        if snapped is None:
            return {"outlet": None, "reason": "no_river", "overlay_base64": None, "budgets": None}
        sr, sc = snapped
        if not self._closes_mask[sr, sc]:
            return {"outlet": None, "reason": "ice", "overlay_base64": None, "budgets": None}
        for gid, gr, gc in GUIDED_OUTLETS:
            if (sr, sc) == (gr, gc):
                return self._guided_basins[gid]
        key = (sr, sc)
        with self._lock:
            cached = self._explore_cache.get(key)
            if cached is not None:
                self._explore_cache.move_to_end(key)
                return cached
        answer = self._compute_basin(sr, sc)
        with self._lock:
            self._explore_cache[key] = answer
            self._explore_cache.move_to_end(key)
            while len(self._explore_cache) > EXPLORE_CACHE_MAXSIZE:
                self._explore_cache.popitem(last=False)
        return answer
