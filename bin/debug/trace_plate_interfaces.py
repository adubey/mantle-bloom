"""Identify adjacent crust and mantle work at the four observed speed peaks (#494).

From the repository root, repeat for each seed in EVENTS with a fresh output file.
    PYTHONPATH=backend backend/.venv/bin/python bin/debug/trace_plate_interfaces.py \
        580014012 "$HOME/mantle-bloom-captures/issue-494/interfaces-580014012.jsonl"

Observe three consecutive solves using the live geometry. Report instantaneous powers,
not a million years of energy extrapolated from a vanishing contact.
"""

import argparse
import json
from pathlib import Path
from unittest.mock import patch

import numpy as np

from app import mantle, torque
from app.elevation_lines import line_spacing_rad
from app.world import generate_world, step_world

# Seed -> (one-based step with the fastest occupied node, plate, node speed in cm/yr).
EVENTS = {
    580014012: (93, 8, 56.62881487818968),
    111065103: (127, 10, 60.02690122125204),
    326494039: (404, 130, 98.72164138246323),
    748935664: (491, 129, 37.2809553592236),
}
CM_YEAR = torque.SECONDS_PER_YEAR * 100


def basal(inputs, plate, spacing, velocity, flow):
    area = plate.accounting_areas_m2(spacing)
    mantle_v = flow * (inputs.planet_radius_m / torque.SECONDS_PER_YEAR)
    slip = velocity - mantle_v
    drag = torque.ASTHENOSPHERE_VISCOSITY_PA_S / torque.SHEAR_ZONE_THICKNESS_M
    heating = drag * np.sum(slip**2, axis=1)
    return {
        "peak_mantle_relative_cm_yr": np.linalg.norm(slip, axis=1).max() * CM_YEAR,
        "mean_basal_flux_w_m2": np.average(heating, weights=area),
        "basal_dissipation_w": heating @ area,
        "basal_plate_power_w": -drag * np.sum(slip * velocity, axis=1) @ area,
    }


def boundary(inputs, reach, omegas, velocity, own_land):
    normal = torque.effective_direction(inputs)
    rows = []
    for i in np.flatnonzero(
        (inputs.dist_to_neighbor <= reach) & (inputs.neighbor_plate_id >= 0)
    ):
        q = int(inputs.neighbor_plate_id[i])
        point = inputs.own_points[i]
        v = (
            velocity[i]
            - np.cross(omegas[q], point)
            * inputs.planet_radius_m
            / torque.SECONDS_PER_YEAR
        )
        n = normal[i] - point * (normal[i] @ point)
        if np.linalg.norm(n) < 1e-12:
            raise ValueError("Undefined interface normal")
        n /= np.linalg.norm(n)
        rows.append(
            {
                "node": int(i),
                "neighbor": q,
                "own": "land" if own_land[i] else "ocean",
                "other": "ocean" if inputs.neighbor_is_oceanic[i] else "land",
                "front": bool(
                    inputs.front_id is not None
                    and inputs.front_id[i] >= 0
                    and inputs.front_neighbor_plate_id[i] == q
                    and np.any(inputs.front_normal[i])
                ),
                "relative_cm_yr": np.linalg.norm(v) * CM_YEAR,
                "closing_cm_yr": (v @ n) * CM_YEAR,
                "sliding_cm_yr": abs(v @ np.cross(point, n)) * CM_YEAR,
            }
        )
    return rows


def observe(implementation, world, target, kwargs):
    capture = {}
    classify = torque.classify_boundary_nodes

    def record(plate, neighbours, inputs, reach_rad, *args, **kw):
        masks = classify(plate, neighbours, inputs, reach_rad, *args, **kw)
        if plate.plate_id == target:
            capture.update(
                plate=plate, inputs=inputs, reach=reach_rad, divergent=masks[1]
            )
        return masks

    # Stay inside the solve's temporary flow snapshot to see precisely its mantle velocity.
    with patch.object(torque, "classify_boundary_nodes", record):
        omegas = implementation(world, **kwargs)
    data = {"step": world.steps_taken, "plate_id": target, "present": bool(capture)}
    if capture:
        data.update(measure(world, omegas, **capture))
    return omegas, data


def measure(world, omegas, plate, inputs, reach, divergent):
    spacing = line_spacing_rad(world.node_density)
    own_land = torque.own_is_continental(plate, inputs)
    points = inputs.own_points
    velocity = (
        np.cross(omegas[plate.plate_id], points)
        * inputs.planet_radius_m
        / torque.SECONDS_PER_YEAR
    )
    flow = mantle.world_flow_at(world, points)
    ridge = torque.ridge_push_force_vectors_n(plate, inputs, divergent, spacing)
    speed = np.linalg.norm(velocity, axis=1) * CM_YEAR
    return {
        "nodes": len(points),
        "continental_nodes": int(own_land.sum()),
        "fastest_node": int(speed.argmax()),
        "speed_cm_yr": speed.max(),
        "ridge_plate_power_w": np.sum(ridge * velocity),
        "boundary": boundary(inputs, reach, omegas, velocity, own_land),
        **basal(inputs, plate, spacing, velocity, flow),
    }


def run(seed, stream):
    event, target, expected = EVENTS[seed]
    world = generate_world(seed=seed, node_density=1.0)
    world.simulate_climate_biomes = False
    original = torque._solve_plates_quasistatic_impl

    def trace(world, **kwargs):
        omegas, data = observe(original, world, target, kwargs)
        if world.steps_taken == event:
            np.testing.assert_allclose(data["speed_cm_yr"], expected, rtol=1e-8)
        print(
            json.dumps(data, allow_nan=False, default=lambda x: x.item()),
            file=stream,
            flush=True,
        )
        return omegas

    for step in range(1, event + 2):
        rows = []
        if step < event - 1:
            step_world(world, 1e6, motion_diagnostics=rows)
        else:
            with patch.object(torque, "_solve_plates_quasistatic_impl", trace):
                step_world(world, 1e6, motion_diagnostics=rows)
        assert (
            len(rows) == 1 and rows[0]["step"] == step and rows[0]["solver_converged"]
        )
        if step % 100 == 0 or step == event + 1:
            print(seed, step, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("seed", type=int, choices=EVENTS)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    with args.out.open("x") as stream:
        run(args.seed, stream)
