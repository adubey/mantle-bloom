"""Sample GPlates reconstructions and export local present-day vectors and trenches (#1191).

Run in a separate environment with numpy and pygplates 1.1.0. For example:
    python bin/debug/plate_reconstruction.py --rotations Merdith/Rotations/*.rot \
        --topologies Merdith/Topologies/*.gpml --present merdith.npz --out merdith.json
Add --compare merdith.npz when sampling the second reconstruction. Keep NPZs outside git.
See analysis/issue1191/plate-method.md for sampling, conventions and tolerances.
"""

import argparse
import json
import time
from collections import defaultdict
from pathlib import Path

import numpy as np

from earth_plate_speed import fibonacci
from earth_speed_reference import classify

RADIUS_KM = 6371.0
AGES = (0, 50, 100, 150, 200, 250, 500, 750, 950)


def remove_spin(points, velocities):
    inertia = len(points) * np.eye(3) - points.T @ points
    spin = np.linalg.solve(inertia, np.cross(points, velocities).sum(axis=0))
    return velocities - np.cross(spin, points)


def motion(points, velocities, owners, *, grid_size):
    speed = np.linalg.norm(remove_spin(points, velocities), axis=1)
    _, counts = np.unique(owners, return_counts=True)
    shares = counts[counts >= grid_size * 0.001] / grid_size
    return dict(mean_cm_yr=float(speed.mean()), rms_cm_yr=float(np.sqrt(np.mean(speed**2))),
                plates=len(shares), median_area_share=float(np.median(shares)),
                largest_area_share=float(shares.max()))


def compare(points, predicted, reference):
    valid = np.isfinite(reference).all(axis=1) & np.isfinite(predicted).all(axis=1)
    p = points[valid]
    a = remove_spin(p, predicted[valid])
    b = remove_spin(p, reference[valid])
    return vector_errors(a, b)


def vector_errors(a, b):
    """Score velocities after a common-area spin correction, also for regional subsets."""
    speed = np.linalg.norm(a, axis=1)
    target = np.linalg.norm(b, axis=1)
    moving = target >= 1.0
    valid = moving & (speed > 1e-10)
    angles = np.degrees(np.arctan2(np.linalg.norm(np.cross(a[valid], b[valid]), axis=1),
                                   (a[valid] * b[valid]).sum(axis=1)))
    count = int(moving.sum())
    return dict(points=len(a), mean_cm_yr=float(speed.mean()), rms_cm_yr=float(np.sqrt(np.mean(speed**2))),
                reference_mean_cm_yr=float(target.mean()), speed_mae_cm_yr=float(np.abs(speed - target).mean()),
                vector_rmse_cm_yr=float(np.sqrt(np.mean(np.sum((a - b)**2, axis=1)))),
                direction_points=count, stationary_misses=count - len(angles),
                within_30_deg=float((angles <= 30 + 1e-10).sum() / count) if count else None,
                median_deg=float(np.median(angles)) if len(angles) else None,
                over_90_deg=float((angles > 90).sum() / count) if count else None)


def boundary_stats(stats, pg):
    lengths = defaultdict(float)
    trenches = []
    skipped = 0.0
    for s in stats:
        km = s.boundary_length * RADIUS_KM
        speed = s.convergence_velocity_magnitude
        closing = s.convergence_velocity_orthogonal
        if not np.isfinite(speed) or not np.isfinite(closing):
            skipped += km
            continue
        lengths[classify(speed, closing)] += km
        feature = s.boundary_feature
        if feature.get_feature_type() != pg.FeatureType.gpml_subduction_zone:
            continue
        lengths["subduction"] += km
        polarity = feature.get_enumeration(pg.PropertyName.gpml_subduction_polarity)
        if polarity in ("Left", "Right"):
            # Boundary normal points left. Polarity denotes the overriding side.
            normal = np.array(s.boundary_normal.to_xyz()) * (1 if polarity == "Left" else -1)
            trenches.append([*s.boundary_point.to_xyz(), *normal, km])
    total = sum(lengths[k] for k in ("converging", "diverging", "sliding"))
    return dict(boundary_km=total, excluded_km=skipped,
                **{k + "_share": lengths[k] / total for k in ("converging", "diverging", "sliding", "subduction")},
                oriented_km=sum(row[-1] for row in trenches)), np.array(trenches)


def sample(snapshot, points, pg):
    options = dict(velocity_delta_time=5.0, velocity_units=pg.VelocityUnits.cms_per_yr,
                   earth_radius_in_kms=RADIUS_KM)
    vectors, locations = snapshot.get_point_velocities(
        points.tolist(), return_point_locations=True, resolve_topology_types=pg.ResolveTopologyType.boundary, **options)
    velocities = np.full_like(points, np.nan)
    owners = np.full(len(points), -1)
    for i, (vector, location) in enumerate(zip(vectors, locations, strict=True)):
        plate = location.located_in_resolved_boundary()
        if plate is not None and vector is not None:
            owners[i] = plate.get_feature().get_reconstruction_plate_id()
            velocities[i] = vector.to_xyz()
    valid = np.isfinite(velocities).all(axis=1)
    stats = snapshot.calculate_plate_boundary_statistics(20 / RADIUS_KM, **options)
    boundary, trenches = boundary_stats(stats, pg)
    row = dict(coverage=float(valid.mean()), **motion(points[valid], velocities[valid], owners[valid], grid_size=len(points)), **boundary)
    return row, velocities, trenches


def main():
    import pygplates as pg

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rotations", type=Path, nargs="+", required=True)
    parser.add_argument("--topologies", type=Path, nargs="+", required=True)
    parser.add_argument("--present", type=Path, required=True)
    parser.add_argument("--compare", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    start = time.monotonic()
    model = pg.TopologicalModel(sorted(args.topologies), pg.RotationModel(sorted(args.rotations)))
    points = fibonacci(20000)
    output = {"slices_ma": {}}
    for age in AGES:
        row, velocities, trenches = sample(model.topological_snapshot(age), points, pg)
        output["slices_ma"][age] = row
        if age == 0:
            np.savez_compressed(args.present, points=points, velocities=velocities, trenches=trenches)
            if args.compare:
                with np.load(args.compare) as other:
                    np.testing.assert_allclose(points, other["points"], atol=1e-12, rtol=0)
                    output["present_vs_first"] = compare(points, velocities, other["velocities"])
        print(age, row, flush=True)
    output["seconds"] = round(time.monotonic() - start, 2)
    args.out.write_text(json.dumps(output, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
