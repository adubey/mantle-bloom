#!/usr/bin/env python3
"""Measure the earlier G1 drag iteration against its converged balance (#1078).

Run: backend/.venv/bin/python bin/debug/rfc0022_drag_residual.py --out analysis/issue1078/drag-residual.json
This static, idealized all-ocean calculation is not the revised matched-geography G1 gate.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

import diagnose_geostrophic_ekman_wind as old


def residual(pressure, lat, lon, u, v, z0):
    dx, dy = old.pressure_gradient(pressure, lat, lon)
    f = 2 * old.OMEGA_RAD_S * np.sin(np.radians(lat))[:, None]
    cd = (old.VON_KARMAN / np.log(10 / np.maximum(z0, 1e-6))) ** 2
    drag = old.MIN_PBL_DRAG_PER_S + cd * np.hypot(u, v) / old.PBL_DEPTH_M
    rx = drag * u - f * v + dx / old.AIR_DENSITY_KG_M3
    ry = drag * v + f * u + dy / old.AIR_DENSITY_KG_M3
    forcing = np.hypot(dx, dy) / old.AIR_DENSITY_KG_M3
    return np.hypot(rx, ry), forcing


def converged(pressure, lat, lon, z0):
    """Find speed by bisection of s²(f² + (r0 + k s)²) = |grad P/rho|²."""
    dx, dy = old.pressure_gradient(pressure, lat, lon)
    f = 2 * old.OMEGA_RAD_S * np.sin(np.radians(lat))[:, None]
    cd = (old.VON_KARMAN / np.log(10 / np.maximum(z0, 1e-6))) ** 2
    k = cd / old.PBL_DEPTH_M
    force = np.hypot(dx, dy) / old.AIR_DENSITY_KG_M3
    lower = np.zeros_like(force)
    upper = force / old.MIN_PBL_DRAG_PER_S
    for _ in range(60):
        speed = (lower + upper) / 2
        lhs = speed * np.hypot(f, old.MIN_PBL_DRAG_PER_S + k * speed)
        lower = np.where(lhs < force, speed, lower)
        upper = np.where(lhs >= force, speed, upper)
    speed = (lower + upper) / 2
    r = old.MIN_PBL_DRAG_PER_S + k * speed
    denom = old.AIR_DENSITY_KG_M3 * (f * f + r * r)
    return -(r * dx + f * dy) / denom, -(r * dy - f * dx) / denom


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    lat = np.arange(-90.0, 91.0)
    lon = np.arange(-180.0, 180.0)
    shape = (lat.size, lon.size)
    winds = old.seasonal_winds(lat, lon, np.zeros(shape), np.ones(shape, dtype=bool))
    z0 = np.full(shape, old.ROUGHNESS_OCEAN_M)
    rows = {}
    for season, wind in winds.items():
        exact_u, exact_v = converged(wind["pressure"], lat, lon, z0)
        approximate, force = residual(wind["pressure"], lat, lon, wind["u"], wind["v"], z0)
        exact, _ = residual(wind["pressure"], lat, lon, exact_u, exact_v, z0)
        active = force > 1e-12
        rows[season] = {
            "maximum_relative_residual_three_iterations": float(np.max(approximate[active] / force[active])),
            "maximum_relative_residual_bisection": float(np.max(exact[active] / force[active])),
            "maximum_speed_difference_m_s": float(np.max(np.hypot(wind["u"] - exact_u, wind["v"] - exact_v))),
        }
    result = {"scope": "1-degree all-ocean historical pressure belts; not revised G1", "seasons": rows}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
