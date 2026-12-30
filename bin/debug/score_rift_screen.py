"""Score each plate's opposing pull from the motion solver's boundary inputs against the rift pass's load ratio later
in the same step, then fit score limits (#1419). `old` uses the velocities the solver started from, `new` the ones it
solved for, `fresh` the rift pass's own forces.

Usage (follow the compute-budget skill first):
    python bin/debug/score_rift_screen.py record SAVE OUT.json STEPS YEARS
    python bin/debug/score_rift_screen.py report A.json [B.json ...]

`report` takes, for each load ratio, the loosest limit that misses no undamaged, unheated pass in any file.
"""
import json, sys, time
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from app import persistence, rift_damage, rift_lines, rift_strength, torque, world as world_mod

def report(paths) -> None:
    rows = [r for f in paths for r in json.loads(Path(f).read_text())]
    cells = sum(r["n"] for r in rows)
    for f in paths:
        one = json.loads(Path(f).read_text())
        for k in ("old", "new"):
            ratio = np.array([r[k] / r["fresh"] for r in one if r[k] is not None and r["fresh"] > 0])
            print(f, f"{k}/fresh percentiles 1,10,50,90,99:", np.percentile(ratio, [1, 10, 50, 90, 99]).round(2).tolist())
    for level in (0.15, 0.2, 0.3):
        for k in ("fresh", "new", "old"):
            hot = [r[k] for r in rows if r["lam"] >= level and r[k] is not None and not (r["damaged"] or r["plume"])]
            if not hot:
                continue
            limit = min(hot)
            keep = [r[k] is None or r["damaged"] or r["plume"] or r[k] >= limit for r in rows]
            share = sum(r["n"] for r, q in zip(rows, keep) if q) / cells
            print(f"lam>={level} {k:5s} limit {limit:.3f}: computes {np.mean(keep):.0%} passes, {share:.0%} cells")


if sys.argv[1] == "report":
    report(sys.argv[2:])
    raise SystemExit
path, out, steps, years = sys.argv[2], sys.argv[3], int(sys.argv[4]), float(sys.argv[5])
w = persistence.load_world_bytes(open(path, "rb").read(), enforce_size_limits=False)
w.simulate_climate_biomes = False
w.split_method = "rift_lines"
solve, classify, side = torque.solve_plates_quasistatic, torque.classify_boundary_nodes, torque.add_contact_drag_side
force, prepare = rift_damage.force_inputs, rift_damage.prepare_plate
captured, stale, strength, last, rows, cost = {}, {}, {}, {}, [], []
in_solve = False
reach_of = {}

def classify_wrapped(plate, neighbours, inputs, reach, cache=None, **kwargs):
    result = classify(plate, neighbours, inputs, reach, cache, **kwargs)
    if in_solve:
        captured[plate.plate_id] = dict(plate=plate, neighbours=neighbours, inputs=inputs, reach=reach, divergent=result[1])
    return result

def side_wrapped(pair, plate, world, neighbours, inputs, collision, spacing, reach):
    if in_solve:
        captured[plate.plate_id].update(collision=collision, spacing=spacing)
    return side(pair, plate, world, neighbours, inputs, collision, spacing, reach)

def cut_score(points, areas, total_n, radius, p, n_eff):
    f = rift_strength.balanced_tangent_force(points, areas, total_n, radius)
    s = rift_lines.section_profile(points, areas, f, p.k_cut, radius)
    valid = np.minimum(s.far_share, 1 - s.far_share) >= p.a_min
    peak = float(np.where(valid, s.pull, 0.0).max())
    return max(peak, 0.0) / (2 * np.sqrt(areas.sum() / np.pi) * n_eff)

def score(world, c, p):
    plate, inputs = c["plate"], c["inputs"]
    subducting = torque.subducting_boundary_mask(plate, inputs, c["reach"])
    craton = torque.contact_craton_m(plate, c["neighbours"], inputs)
    jam = torque.contact_jam_factor(plate, world, c["neighbours"], inputs, c["reach"])
    f = torque.gather_per_node_force_field(plate, world, inputs, c["spacing"], subducting, c["divergent"], c["collision"], craton, jam)
    radius = float(getattr(plate, "planet_radius_m", rift_damage.RADIUS_M))
    return cut_score(f.points_xyz, f.areas_m2, f.total_n, radius, p, strength[plate.plate_id])

def solve_wrapped(world, **kwargs):
    global in_solve
    captured.clear()
    in_solve = True
    try:
        omega = solve(world, **kwargs)
    finally:
        in_solve = False
    p = rift_damage.runtime(world).params
    stale.clear()
    todo = [c for pid, c in captured.items() if pid in strength]
    for c in todo:
        stale[c["plate"].plate_id] = {"old": score(world, c, p)}
    before = {pl.plate_id: np.array(pl.omega, float) for pl in world.plates}
    for pl in world.plates:
        pl.set_omega(omega[pl.plate_id])
    for c in todo:
        inputs = c["inputs"]
        for pid, om in omega.items():
            inputs.neighbor_omega[inputs.neighbor_plate_id == pid] = om
        t = time.perf_counter()
        stale[c["plate"].plate_id]["new"] = score(world, c, p)
        cost.append(time.perf_counter() - t)
    for pl in world.plates:
        pl.set_omega(before[pl.plate_id])
    return omega

def force_wrapped(world, plate):
    last["forces"] = force(world, plate)
    return last["forces"]

def prepare_wrapped(world, plate, p, yrs, *a, **k):
    prep = prepare(world, plate, p, yrs, *a, **k)
    pid = int(plate.plate_id)
    fresh = cut_score(prep.points, prep.areas, last["forces"][0].total_n, prep.radius_m, p, float(np.median(prep.n_eff)))
    strength[plate.plate_id] = float(np.median(prep.n_eff))
    s = stale.get(plate.plate_id, {})
    rows.append(dict(step=step, plate=pid, n=len(prep.points), lam=0.0 if prep.line is None else prep.line.lam, fresh=fresh,
                     old=s.get("old"), new=s.get("new"), damaged=bool(prep.eps.max() > 0), plume=bool(prep.heated.any())))
    return prep

torque.solve_plates_quasistatic, torque.classify_boundary_nodes, torque.add_contact_drag_side = solve_wrapped, classify_wrapped, side_wrapped
rift_damage.force_inputs, rift_damage.prepare_plate = force_wrapped, prepare_wrapped
for step in range(steps):
    world_mod.step_world(w, years)
    if step % 10 == 9:
        json.dump(rows, open(out, "w")); print(step + 1, len(rows), sum(r["new"] is not None for r in rows), flush=True)
json.dump(rows, open(out, "w"))
print("ms per plate to score from solver inputs", round(1000 * float(np.mean(cost)), 2))
