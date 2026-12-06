"""Prototype of persistent-contact-front construction, offline and read-only (#1134 stage 1, #1170).

Takes the node pairing `torque.gather_boundary_force_inputs` already computes (each band node's nearest other-plate node)
and builds paired boundary segments from it: for every plate pair, both sides' band nodes are linked into stretches, each
stretch is cut into chunks about `CHUNK_SPACINGS` node spacings long along its principal axis, and each chunk gets a
tangent (PCA of its nodes in the tangent plane), a normal pointing from plate A to plate B, a length and both plate ids.
No consumer reads these. The script steps one generated world plates-only and, at each `--at` Myr, reports:

- coverage: share of band nodes (and of band length) assigned to a chunk with a usable fit;
- angle between each node's front normal and its nearest-node direction (the current `direction_to_neighbor`);
- angle between the relative motion and the front normal, under both directions, and the transform share each gives:
  the current absolute 1 cm/yr cutoff versus `|normal speed| < sin(theta) * |relative speed|` for a few theta;
- build cost per step against `gather_boundary_force_inputs` for the same world.

    backend/.venv/bin/python bin/debug/contact_fronts.py --settings analysis/issue1170/settings.json \\
        --setting flow4-brake0.5 --seed 591453549 --at 1 120 --out analysis/issue1170/contact-fronts.json
"""

import argparse
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np

HERE = Path(__file__).resolve().parent

LINK_SPACINGS = 2.5  # band nodes this close (in node spacings) belong to one stretch
CHUNK_SPACINGS = 10.0  # a stretch is cut into chunks about this long along its principal axis
MIN_CHUNK_NODES = 4  # fewer nodes than this on both sides together: no usable tangent
MIN_ASPECT = 1.2  # principal / secondary spread; below this the chunk has no clear direction
THETAS_DEG = (10.0, 20.0, 30.0)


def _tangent_normal(pts: np.ndarray, a_pts: np.ndarray, b_pts: np.ndarray):
    """(tangent, normal, aspect) of one chunk, in the tangent plane at its centroid, normal pointing from A toward B."""
    centre = pts.mean(axis=0)
    up = centre / np.linalg.norm(centre)
    flat = pts - np.outer(pts @ up, up)
    flat -= flat.mean(axis=0)
    vals, vecs = np.linalg.eigh(flat.T @ flat)
    tangent = vecs[:, -1]
    tangent -= up * (tangent @ up)
    tangent /= np.linalg.norm(tangent)
    normal = np.cross(up, tangent)
    across = b_pts.mean(axis=0) - a_pts.mean(axis=0)
    if across @ normal < 0:
        normal = -normal
    aspect = float(np.sqrt(vals[-1] / max(vals[-2:-1].sum(), 1e-30)))
    return tangent, normal, aspect


def build_fronts(plates, band_inputs: dict, spacing: float) -> dict:
    """Per plate id: arrays (front_id, normal[n,3]) for its band nodes (front_id -1 = unassigned), plus the front list."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    from scipy.spatial import cKDTree

    pairs: dict[tuple[int, int], list] = {}
    for pid, (idx, nbr, pts) in band_inputs.items():
        for other in np.unique(nbr):
            sel = nbr == other
            key = (min(pid, int(other)), max(pid, int(other)))
            pairs.setdefault(key, []).append((pid, idx[sel], pts[sel]))
    dropped = {"too_few_nodes": 0, "one_sided": 0, "no_clear_direction": 0}
    fronts, assigned = [], {pid: (np.full(len(v[0]), -1, dtype=np.int64), np.zeros((len(v[0]), 3))) for pid, v in band_inputs.items()}
    index_of = {pid: {int(i): k for k, i in enumerate(v[0])} for pid, v in band_inputs.items()}
    for (lo, hi), sides in pairs.items():
        pts = np.concatenate([s[2] for s in sides])
        owner = np.concatenate([np.full(len(s[1]), s[0]) for s in sides])
        node = np.concatenate([s[1] for s in sides])
        if len(pts) < 2:
            continue
        pairs_ij = cKDTree(pts).query_pairs(LINK_SPACINGS * spacing, output_type="ndarray")
        g = coo_matrix((np.ones(len(pairs_ij)), (pairs_ij[:, 0], pairs_ij[:, 1])), shape=(len(pts), len(pts)))
        _, labels = connected_components(g, directed=False)
        for lab in np.unique(labels):
            members = np.flatnonzero(labels == lab)
            sub = pts[members]
            centre = sub.mean(axis=0)
            up = centre / np.linalg.norm(centre)
            flat = sub - np.outer(sub @ up, up)
            _, vecs = np.linalg.eigh((flat - flat.mean(axis=0)).T @ (flat - flat.mean(axis=0)))
            along = (flat - flat.mean(axis=0)) @ vecs[:, -1]
            nchunk = max(1, int(round((along.max() - along.min()) / (CHUNK_SPACINGS * spacing))))
            edges = np.linspace(along.min(), along.max() + 1e-12, nchunk + 1)
            bucket = np.clip(np.searchsorted(edges, along, side="right") - 1, 0, nchunk - 1)
            for c in range(nchunk):
                m = members[bucket == c]
                a, b = m[owner[m] == lo], m[owner[m] == hi]
                if len(m) < MIN_CHUNK_NODES:
                    dropped["too_few_nodes"] += len(m)
                    continue
                if not len(a) or not len(b):
                    dropped["one_sided"] += len(m)
                    continue
                tangent, normal, aspect = _tangent_normal(pts[m], pts[a], pts[b])
                if aspect < MIN_ASPECT:
                    dropped["no_clear_direction"] += len(m)
                    continue
                fid = len(fronts)
                length = float(np.ptp((pts[m] - pts[m].mean(axis=0)) @ tangent)) + spacing
                fronts.append({"plates": (lo, hi), "nodes": int(len(m)), "length_m": length * 6.371e6, "aspect": aspect, "normal": normal})
                for k in m:
                    pid = int(owner[k])
                    row = index_of[pid][int(node[k])]
                    fid_arr, nrm = assigned[pid]
                    fid_arr[row] = fid
                    nrm[row] = normal if pid == lo else -normal  # pointing away from this node's own plate
    return {"fronts": fronts, "assigned": assigned, "dropped_node_slots": dropped}


def _angle_deg(u: np.ndarray, v: np.ndarray) -> np.ndarray:
    c = np.clip(np.sum(u * v, axis=1) / np.maximum(np.linalg.norm(u, axis=1) * np.linalg.norm(v, axis=1), 1e-30), -1.0, 1.0)
    return np.degrees(np.arccos(c))


def measure(world, spacing: float, reach: float) -> dict:
    from app import torque
    from app.torque import BOUNDARY_TRANSFORM_RATE_M_PER_S as thr

    cache = world.boundary_search_cache or torque.BoundarySearchCache()
    plates = sorted((p for p in world.plates if p.node_count() > 0), key=lambda p: p.plate_id)
    t0 = time.perf_counter()
    gathered = {}
    for plate in plates:
        neighbours = cache.neighbours(plate, plates, reach)
        gathered[plate.plate_id] = (plate, torque.gather_boundary_force_inputs(plate, neighbours, spacing, reach, cache))
    t_gather = time.perf_counter() - t0
    band_inputs, vel, near_dir = {}, {}, {}
    for pid, (plate, inp) in gathered.items():
        band = (inp.dist_to_neighbor <= reach) & (inp.neighbor_plate_id >= 0)
        idx = np.flatnonzero(band)
        if not len(idx):
            continue
        band_inputs[pid] = (idx, inp.neighbor_plate_id[idx], inp.own_points[idx])
        rel = np.cross(plate.omega, inp.own_points[idx]) - np.cross(inp.neighbor_omega[idx], inp.own_points[idx])
        vel[pid] = rel * 6.371e6  # m/yr (this plate's velocity relative to the neighbour's)
        near_dir[pid] = inp.direction_to_neighbor[idx]
    t0 = time.perf_counter()
    built = build_fronts(plates, band_inputs, spacing)
    t_build = time.perf_counter() - t0

    n_band = sum(len(v[0]) for v in band_inputs.values())
    ang_nn, ang_motion_front, ang_motion_nn, covered = [], [], [], 0
    close_front, close_nn, speed = [], [], []
    for pid, (fid, nrm) in built["assigned"].items():
        ok = fid >= 0
        covered += int(ok.sum())
        if not ok.any():
            continue
        v, d = vel[pid][ok], near_dir[pid][ok]
        ang_nn.append(_angle_deg(nrm[ok], d))
        ang_motion_front.append(_angle_deg(v, nrm[ok]))
        ang_motion_nn.append(_angle_deg(v, d))
        close_front.append(np.sum(v * nrm[ok], axis=1))
        close_nn.append(np.sum(v * d, axis=1))
        speed.append(np.linalg.norm(v, axis=1))
    cat = lambda xs: np.concatenate(xs) if xs else np.zeros(0)  # noqa: E731
    ang_nn, a_f, a_n, cf, cn, sp = map(cat, (ang_nn, ang_motion_front, ang_motion_nn, close_front, close_nn, speed))
    q = lambda x: [float(np.percentile(x, p)) for p in (10, 50, 90)] if len(x) else None  # noqa: E731
    thr_m_per_yr = thr * 3.15576e7
    out = {
        "plates": len(plates), "band_nodes": n_band, "fronts": len(built["fronts"]),
        "coverage_node_share": covered / n_band if n_band else None,
        "dropped_node_slots_by_reason": built["dropped_node_slots"],
        "front_length_km_p10_p50_p90": q(np.array([f["length_m"] / 1e3 for f in built["fronts"]])),
        "nodes_per_front_p10_p50_p90": q(np.array([f["nodes"] for f in built["fronts"]], dtype=float)),
        "angle_front_normal_vs_nearest_node_dir_deg_p10_p50_p90": q(ang_nn),
        "angle_motion_vs_front_normal_deg_p10_p50_p90": q(a_f),
        "angle_motion_vs_nearest_node_dir_deg_p10_p50_p90": q(a_n),
        "speed_cm_per_yr_p10_p50_p90": q(sp * 100.0),
        "transform_share_current_cutoff_nearest_node": float(np.mean(np.abs(cn) < thr_m_per_yr)) if len(cn) else None,
        "transform_share_current_cutoff_front_normal": float(np.mean(np.abs(cf) < thr_m_per_yr)) if len(cf) else None,
        "transform_share_angle_test": {f"{t:g}deg": float(np.mean(np.abs(cf) < np.sin(np.radians(t)) * sp)) for t in THETAS_DEG} if len(cf) else None,
        "closing_share_front_normal": float(np.mean(cf > thr_m_per_yr)) if len(cf) else None,
        "closing_share_nearest_node": float(np.mean(cn > thr_m_per_yr)) if len(cn) else None,
        "gather_boundary_inputs_s": t_gather, "build_fronts_s": t_build,
    }
    return out


MATCH_SPACINGS = 1.5  # a node continues a front if a previous-step node of that front lies this close
MIN_INHERIT = 0.5  # share of a front's nodes that must continue one previous front for it to inherit that identity


class FrontTracker:
    """Gives each step's fronts an identity that survives the step, by node overlap (#1170): a front inherits the previous
    step's front most of its nodes lie next to. When two fronts claim one parent, the larger overlap keeps the id and the
    other starts a new id that inherits the parent's birth (a split boundary is the same boundary). A front with no parent
    is born now. Identity does not use plate ids, so it survives plate splits and merges."""

    def __init__(self, spacing: float):
        self.spacing = spacing
        self.prev_pts = np.zeros((0, 3))
        self.prev_ids = np.zeros(0, dtype=np.int64)
        self.prev_normals: dict[int, np.ndarray] = {}
        self.birth: dict[int, float] = {}
        self.next_id = 0
        self.log: list[dict] = []

    def step(self, myr: float, built: dict, band_inputs: dict) -> None:
        from scipy.spatial import cKDTree

        pts, local_fid, normals = [], [], []
        for pid, (fid, nrm) in built["assigned"].items():
            ok = fid >= 0
            pts.append(band_inputs[pid][2][ok])
            local_fid.append(fid[ok])
            normals.append(nrm[ok])
        if pts:
            pts, local_fid, normals = np.concatenate(pts), np.concatenate(local_fid), np.concatenate(normals)
        else:
            pts, local_fid, normals = np.zeros((0, 3)), np.zeros(0, dtype=np.int64), np.zeros((0, 3))
        fronts = np.unique(local_fid)
        ids: dict[int, int] = {}
        claims: dict[int, list[tuple[float, int]]] = {}
        parent_of: dict[int, int] = {}
        if len(self.prev_pts) and len(pts):
            d, j = cKDTree(self.prev_pts).query(pts, distance_upper_bound=MATCH_SPACINGS * self.spacing)
            hit = np.isfinite(d)
            for f in fronts:
                m = local_fid == f
                votes = self.prev_ids[j[m & hit]] if (m & hit).any() else np.zeros(0, dtype=np.int64)
                if len(votes):
                    vals, counts = np.unique(votes, return_counts=True)
                    top = int(vals[counts.argmax()])
                    share = float(counts.max() / m.sum())
                    if share >= MIN_INHERIT:
                        claims.setdefault(top, []).append((share, int(f)))
                        parent_of[int(f)] = top
        for parent, cl in claims.items():
            ids[max(cl)[1]] = parent
        for f in fronts:
            f = int(f)
            if f in ids:
                continue
            ids[f] = self.next_id
            self.birth[ids[f]] = self.birth.get(parent_of[f], myr) if f in parent_of else myr
            self.next_id += 1
        drift = []  # angle between a front's normal axis and its parent's (sign-free: side order can swap)
        axis = {}
        for f in fronts:
            axis[ids[int(f)]] = built["fronts"][int(f)]["normal"]
        for i, nrm in axis.items():
            if i in self.prev_normals:
                drift.append(float(np.degrees(np.arccos(np.clip(abs(nrm @ self.prev_normals[i]), 0.0, 1.0)))))
        self.prev_normals = axis
        node_ids = np.array([ids[int(f)] for f in local_fid], dtype=np.int64)
        ages = np.array([myr - self.birth[int(i)] for i in node_ids])
        n_inherit = sum(1 for f in fronts if int(f) in parent_of)
        self.log.append({"myr": myr, "fronts": len(fronts), "inherited": n_inherit, "node_share_inherited": float(np.mean([int(f) in parent_of for f in local_fid])) if len(local_fid) else None,
                         "median_node_age_myr": float(np.median(ages)) if len(ages) else None,
                         "share_nodes_age_lt10": float(np.mean(ages < 10)) if len(ages) else None,
                         "share_nodes_age_ge30": float(np.mean(ages >= 30)) if len(ages) else None,
                         "normal_drift_deg_p50_p90": [float(np.percentile(drift, 50)), float(np.percentile(drift, 90))] if drift else None})
        self.prev_pts, self.prev_ids = pts, node_ids


def track_world(world, spacing: float, reach: float, tracker: FrontTracker, myr: float) -> None:
    from app import torque

    cache = world.boundary_search_cache or torque.BoundarySearchCache()
    plates = sorted((p for p in world.plates if p.node_count() > 0), key=lambda p: p.plate_id)
    band_inputs = {}
    for plate in plates:
        inp = torque.gather_boundary_force_inputs(plate, cache.neighbours(plate, plates, reach), spacing, reach, cache)
        idx = np.flatnonzero((inp.dist_to_neighbor <= reach) & (inp.neighbor_plate_id >= 0))
        if len(idx):
            band_inputs[plate.plate_id] = (idx, inp.neighbor_plate_id[idx], inp.own_points[idx])
    tracker.step(myr, build_fronts(plates, band_inputs, spacing), band_inputs)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--settings", type=Path, required=True)
    ap.add_argument("--setting", required=True)
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--at", type=float, nargs="+", default=[1.0, 120.0])
    ap.add_argument("--step-myr", type=float, default=1.0)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--track", action="store_true", help="build fronts every step and follow their identity (persistence test)")
    args = ap.parse_args()
    sys.path[:0] = [str(HERE), str(HERE.parents[1] / "backend")]
    import calibrate_plate_forces as cal
    import run_rift_lines_d1 as d1
    from app import torque
    from app.elevation_lines import line_spacing_rad

    setting = cal.load_setting(args.settings, args.setting)
    world = d1.make_world(SimpleNamespace(seed=args.seed, node_density=1.0, world_knobs=setting["world_knobs"],
                                          split_method=setting["split_method"], params=setting["params"]))
    cal.apply_module_knobs(setting["module_knobs"])
    spacing = line_spacing_rad(world.node_density)
    reach = torque.boundary_force_reach_rad(spacing)
    results = {}
    targets = sorted(args.at)

    tracker = FrontTracker(spacing)

    def take(world, myr: float) -> None:
        if args.track:
            track_world(world, spacing, reach, tracker, myr)
            return
        if myr in targets:
            results[str(myr)] = measure(world, spacing, reach)
            print(myr, json.dumps(results[str(myr)]), flush=True)

    scratch = args.out.parent / f"{args.out.stem}-scratch"
    scratch.mkdir(parents=True, exist_ok=True)
    recorder = None
    if setting["split_method"] == "rift_lines":
        import rift_line_recorder as rec
        from app import rift_damage

        recorder = rec.Recorder(rift_damage.runtime(world).params.eps_cand)
    d1.step_all(world, SimpleNamespace(years=targets[-1], step_myr=args.step_myr, max_steps=None, snapshot_every=0.0), scratch, recorder, take)
    args.out.write_text(json.dumps({"seed": args.seed, "setting": args.setting, "spacing_rad": spacing, "reach_rad": reach,
                                    "tracking": tracker.log, "constants": {"match_spacings": MATCH_SPACINGS, "min_inherit": MIN_INHERIT, "link_spacings": LINK_SPACINGS, "chunk_spacings": CHUNK_SPACINGS,
                                                  "min_chunk_nodes": MIN_CHUNK_NODES, "min_aspect": MIN_ASPECT}, "at": results}, indent=1) + "\n")
    print("wrote", args.out)


if __name__ == "__main__":
    main()
