"""Calibrate a fixed Atlantic flow and run from the saved 200 Ma control (#1191).

    PYTHONPATH=backend backend/.venv/bin/python bin/debug/atlantic_flow.py fit \
        --control "$DATA/reconstructed" --out "$OUT"
    # For a portable rerun, prepare unpacks the checked-in inputs and fitted weights.
    PYTHONPATH=backend backend/.venv/bin/python bin/debug/atlantic_flow.py prepare --out "$OUT"
    PYTHONPATH=backend backend/.venv/bin/python bin/debug/atlantic_flow.py run --out "$OUT"
"""

import argparse
import json
from dataclasses import replace
from pathlib import Path
from time import monotonic

import numpy as np
from scipy.optimize import lsq_linear
from scipy.spatial import cKDTree

from app import geometry, mantle, pangaea, persistence
from app.elevation_lines import effective_is_continental_from_codes
from app.rift_strength import RiftLineParams
from earth_plate_speed import fibonacci
from earth_trench_motion import ownership, predict
from pangaea_motion import check_start, create, distance, sites, trajectory

# Upwellings along the two Atlantic margins, downwellings outside both flanks.
# Coordinates are latitude then longitude in the fixed geographic frame.
UP = [(46, 0), (27, -4), (11, -9), (-4, -3), (-18, 7), (-33, 3), (-47, 0)]
DOWN = [(35, -64), (10, -57), (-18, -45), (-42, -47),
        (45, 54), (20, 50), (-5, 47), (-30, 50)]
SCALE = 6371e5  # radians/year to cm/year
CAP = 4 * mantle.MANTLE_FLOW_REFERENCE_RATE
PAIRS = [(0, 1), (2, 3)]


def read_control(folder, myr):
    with (folder / f"pangaea-reconstructed-{myr}.bloom").open("rb") as stream:
        world = persistence.load_world_file(stream, enforce_size_limits=True)
    with np.load(folder / f"{myr}.npz") as data:
        markers = data["markers"]
    if world.elapsed_years != myr * 1e6 or world.mantle_centers or world.pinned_omegas:
        raise ValueError("Expected the original unforced control")
    return world, markers


def seed_margin(world, line):
    """Give the band permanent inherited strain, without thinning, heating or breaking cells."""
    params = RiftLineParams()
    tree = cKDTree(line)
    ids = pangaea.reconstruction_ids(world.plates)
    plate, = [p for p in world.plates if ids[p.plate_id] == 701]
    points, _ = plate.all_points_and_elevation()
    metres = 2 * 6371000 * np.arcsin(np.clip(tree.query(points)[0] / 2, 0, 1))
    continental = effective_is_continental_from_codes(
        plate.collect("crust_type_code"), plate.crust_type == "continental")
    strain = plate.collect("rift_strain")
    inherited = params.eps_soft * np.clip(2 - metres / params.w0_m, 0, 1)
    updated = np.maximum(strain, np.where(continental, inherited, 0))
    changed = updated > strain
    if not changed.any() or np.any(updated[changed] >= params.eps_break):
        raise ValueError("Expected inherited weakness below failure")
    plate.set_fields_on_plate(rift_strain=updated)
    return dict(changed_nodes=int(changed.sum()), saturated_nodes=int((updated[changed] == params.eps_soft).sum()))


def spacing_rates(points, velocities):
    """Derivative of great-circle spacing in the velocity units, positive for opening."""
    a, b = points[::2], points[1::2]
    return -((a * velocities[1::2] + b * velocities[::2]).sum(axis=1)
             / np.linalg.norm(np.cross(a, b), axis=1))


def basis():
    return [mantle.ConvectionCenter(geometry.latlon_to_xyz(*np.radians(ll)), sign * CAP,
                                    mantle.FIT_CENTER_FALLOFF_RAD)
            for group, sign in [(UP, 1), (DOWN, -1)] for ll in group]


def scaled(centers, weights):
    return [replace(c, strength=float(c.strength * w)) for c, w in zip(centers, weights, strict=True)]


def response(folder, time, centers):
    world, markers = read_control(folder, time)
    points = markers[:4]
    ids = ownership(world, points)
    world.mantle_flow_multiplier = 1.0
    velocity = predict(world, points, ids)
    base = spacing_rates(points, velocity)
    lat, lon = geometry.xyz_to_latlon(points)
    north = geometry.latlon_to_xyz(lat + np.pi / 2, lon)
    meridional = (velocity * north).sum(axis=1)
    drift = []
    columns = []
    for center in centers:
        world.mantle_centers = [center]
        solved = predict(world, points, ids)
        columns.append(spacing_rates(points, solved) - base)
        drift.append((solved * north).sum(axis=1) - meridional)
    # A rigid plate cannot move two of its sites apart. Omit that impossible row.
    return np.column_stack(columns), base, ids[::2] != ids[1::2], meridional, np.column_stack(drift)


def fit(folder, out):
    centers = basis()
    _, start = read_control(folder, 0)
    end = sites()[1]
    target = np.array([(distance(end[a], end[b]) - distance(start[a], start[b])) / 2000 for a, b in PAIRS])
    rows, rhs, checks = [], [], []
    for time in (0, 60, 110, 160, 170):
        matrix, base, separate, drift, sensitivity = response(folder, time, centers)
        rows.extend(matrix[separate])
        rhs.extend((target - base)[separate])
        # In the control both pairs drift towards their respective poles. Oppose
        # this common drift before they leave the starting Atlantic flow field.
        if time <= 60:
            rows.extend(sensitivity)
            rhs.extend(-drift)
        checks.append(dict(myr=time, base=base.tolist(), separate=separate.tolist()))
        print(checks[-1], flush=True)

    # Apply opposing basal traction even where the initial rigid solve has zero
    # relative motion. Sample the two flanks 8 degrees either side of each axis.
    flanks = geometry.latlon_to_xyz(*np.radians(
        [(lat, lon + dx) for lat, lon in UP for dx in (-8, 8)]).T)
    fields = np.column_stack([spacing_rates(flanks, mantle.flow_at(flanks, [c])) for c in centers]) * SCALE
    rows.extend(fields)
    rhs.extend([8.0] * len(UP))
    # Penalize eastward sweep of the entire supercontinent. The two sides
    # should move apart instead of being towed together by one sink.
    east = geometry.latlon_to_xyz(np.zeros(len(flanks)), geometry.xyz_to_latlon(flanks)[1] + np.pi / 2)
    common = np.column_stack([(mantle.flow_at(flanks, [c]) * east).sum(axis=1)
                              for c in centers]).reshape(len(UP), 2, -1).mean(axis=1) * SCALE
    rows.extend(common)
    rhs.extend(np.zeros(len(UP)))
    rows.extend(3 * np.eye(len(centers)))
    rhs.extend(np.zeros(len(centers)))
    result = lsq_linear(rows, rhs, bounds=(0, 1), method="bvls")
    if not result.success:
        raise ValueError(result.message)
    weights = result.x
    grid = fibonacci(20000)
    peak = np.linalg.norm(mantle.flow_at(grid, scaled(centers, weights)), axis=1).max()
    weights *= min(1.0, CAP / peak)
    for check in checks:
        w, markers = read_control(folder, check["myr"])
        w.mantle_flow_multiplier = 1.0
        w.mantle_centers = scaled(centers, weights)
        points = markers[:4]
        check["fit"] = spacing_rates(points, predict(w, points, ownership(w, points))).tolist()
    report = dict(target_cm_yr=target.tolist(), controls=checks, weights=weights.tolist(),
                  flank_cm_yr=(fields @ weights).tolist(), peak_cm_yr=float(min(peak, CAP) * SCALE))
    print(report, flush=True)
    (out / "fit.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")


def prepare(out):
    """Restore the small inputs without pyGPlates, a source archive or a previous run."""
    analysis = Path(__file__).resolve().parents[2] / "analysis" / "issue1191"
    data = json.loads((analysis / "atlantic-inputs.json").read_text())
    fit_data = json.loads((analysis / "atlantic.json").read_text())["fit"]
    out.mkdir(parents=True, exist_ok=True)
    with (out / "sites.npz").open("xb") as f:
        np.savez_compressed(f, markers=data["markers"], source_ids=data["source_ids"])
    with (out / "margin.npy").open("xb") as f:
        np.save(f, data["margin"])
    with (out / "fit.json").open("x") as f:
        json.dump(fit_data, f, indent=2)


def run(folder, out, amplitude):
    start = monotonic()
    if folder is None:
        world = create(reconstructed=True)
        with np.load(out / "sites.npz") as data:
            markers = data["markers"]
    else:
        world, markers = read_control(folder, 0)
    initial = check_start(world)
    initial.update(seed_margin(world, np.load(out / "margin.npy")))
    fit_data = json.loads((out / "fit.json").read_text())
    world.mantle_centers = scaled(basis(), np.array(fit_data["weights"]) * amplitude)
    world.mantle_flow_multiplier = 1.0
    dest = out / ("atlantic" if amplitude == 1 else "half")
    dest.mkdir()
    print(initial, flush=True)
    trajectory("atlantic", dest, world, markers, sites()[1], start,
               dict(initial=initial, fit=fit_data, amplitude=amplitude))


def checkpoint(folder, amplitude):
    """A resume needs the tracer coordinates as well as the world at the same step."""
    report = json.loads((folder / "scores.json").read_text())
    time = report["rows"][-1]["myr"]
    if time >= 200 or report.get("amplitude", 1.0) != amplitude:
        raise ValueError("Already finished or wrong flow amplitude")
    if [r["myr"] for r in report["rows"]] != list(range(0, time + 1, 10)):
        raise ValueError("Missing checkpoint scores")
    with (folder / f"pangaea-{folder.name}-{time}.bloom").open("rb") as stream:
        world = persistence.load_world_file(stream, enforce_size_limits=True)
    with np.load(folder / f"{time}.npz") as data:
        markers = data["markers"]
    if world.elapsed_years != time * 1e6 or world.seed != report["seed"] or markers.shape != sites()[1].shape:
        raise ValueError("Mismatched world and tracer checkpoint")
    return world, markers, report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "fit", "run", "resume"))
    parser.add_argument("--control", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--amplitude", type=float, choices=(0.5, 1.0), default=1.0)
    args = parser.parse_args()
    if args.action == "prepare":
        prepare(args.out)
    elif args.action == "resume":
        folder = args.out / ("atlantic" if args.amplitude == 1 else "half")
        world, markers, report = checkpoint(folder, args.amplitude)
        trajectory("atlantic", folder, world, markers, sites()[1], monotonic() - report["seconds"], report)
    elif args.action == "fit":
        if not args.control:
            parser.error("fit requires --control")
        fit(args.control, args.out)
    else:
        run(args.control, args.out, args.amplitude)
