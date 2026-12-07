"""How long do the model's trenches last, and does slab pull act where floor actually went down? (#1170)

Exploration of first-class boundaries and slabs. Steps one generated world plates-only and, after every step, reads
the evidence `collision_polarity` already bins in each plate's own frame (`World.collision_evidence`):

- `consumption`/`upper`: oceanic-coded cells this plate overrode at retreat, binned where they were consumed. These are
  the step's actual trench sites (the overriding plate's side).
- `slab`/`lower`: this plate's `torque.subducting_boundary_mask` nodes, i.e. where slab pull acted this step.

`run` records, per step, the world position of every bin observed that step, and every `--every` Myr each plate's exact
boundary-band length and slab-pull length (`torque.boundary_node_length_m`). It also records, per step, whether each
pulling bin has consumption on the same plate within `NEAR_BINS` bins in the preceding `MEMORY_MYR` ("pull with a slab").
`analyze` links each step's consumption sites into trench stretches (connected bins) and follows them through time by
world-position overlap, so a trench keeps its identity through plate splits, merges and id changes.

    run       (compute-budget first; plates-only, about 1 GB, a few minutes per 100 Myr):
              backend/.venv/bin/python bin/debug/trench_persistence.py run --settings analysis/issue1170/settings.json \\
                  --setting defaults --seed 591453549 --years 200 --out <captures>/defaults-591453549.npz
    analyze   backend/.venv/bin/python bin/debug/trench_persistence.py analyze --runs <captures> \\
                  --earth analysis/issue995/earth-boundary-shares.json --out analysis/issue1170/trench-persistence.json
"""

import argparse
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np

HERE = Path(__file__).resolve().parent

KIND_CONSUMED = 0  # consumption evidence, overriding side
KIND_PULL = 1  # slab evidence (subducting mask), down-going side
LINK_BINS = 2.5  # bins this close (in bin widths) belong to one stretch
MATCH_BINS = 2.5  # a stretch continues a track if its sites lie this close to the track's last sites
GAP_STEPS = 3  # a track survives this many steps without a matching stretch
MEMORY_MYR = 10.0  # "pull with a slab": consumption on the same plate within this window...
NEAR_BINS = 1.5  # ...and this many bin widths of the pulling bin
SAMPLE_MYR = (50.0, 100.0, 150.0, 200.0)


def _observed(store, since: float):
    return store.last_seen >= since  # stamped with the step's start time (the prepass runs before elapsed advances)


def boundary_inputs(world, spacing: float, reach: float):
    """Yield (plate, inputs, band) for every non-empty plate, with the world's force forms applied, as the step's force
    pass reads them. Shared by this script and `contact_fronts.py`."""
    from app import torque

    forms = torque.force_forms(world)
    cache = world.boundary_search_cache or torque.BoundarySearchCache()
    plates = sorted((p for p in world.plates if p.node_count() > 0), key=lambda p: p.plate_id)
    for plate in plates:
        found = cache.neighbours(plate, plates, reach)
        inputs = torque.gather_boundary_force_inputs(plate, found, spacing, reach, cache)
        torque.apply_force_forms(world, plate, found, inputs, forms)
        yield plate, inputs, (inputs.dist_to_neighbor <= reach) & (inputs.neighbor_plate_id >= 0)


def step_plates_only(world, setting: dict, years: float, step_myr: float, out: Path, take) -> None:
    """Step `world` plates-only for `years` Myr, calling `take(world, myr)` after each step, with RFC 0018's rift-line
    recorder when the setting splits along rift lines. Scratch output goes beside `out`."""
    sys.path[:0] = [str(HERE), str(HERE.parents[1] / "backend")]
    import run_rift_lines_d1 as d1

    scratch = out.parent / f"{out.stem}-scratch"
    scratch.mkdir(parents=True, exist_ok=True)
    recorder = None
    if setting["split_method"] == "rift_lines":
        import rift_line_recorder as rec
        from app import rift_damage

        recorder = rec.Recorder(rift_damage.runtime(world).params.eps_cand)
    d1.step_all(world, SimpleNamespace(years=years, step_myr=step_myr, max_steps=None, snapshot_every=0.0), scratch, recorder, take)


def run(args: argparse.Namespace) -> None:
    sys.path[:0] = [str(HERE), str(HERE.parents[1] / "backend")]
    import calibrate_plate_forces as cal
    import run_rift_lines_d1 as d1
    from app import collision_polarity as cp
    from app import geometry, torque
    from app.elevation_lines import line_spacing_rad

    setting = cal.load_setting(args.settings, args.setting)
    if args.seed in cal.refused_seeds():
        sys.exit(f"seed {args.seed} is held out")
    world = d1.make_world(SimpleNamespace(seed=args.seed, node_density=1.0, world_knobs=setting["world_knobs"],
                                          split_method=setting["split_method"], params=setting["params"]))
    cal.apply_module_knobs(setting["module_knobs"])
    spacing = line_spacing_rad(world.node_density)
    bin_rad = cp.EVIDENCE_BIN_SPACINGS * spacing
    rows = {k: [] for k in ("myr", "kind", "plate", "neighbour", "x", "y", "z", "with_slab")}
    lengths = []
    state = {"since": world.elapsed_years}

    def take(world, myr: float) -> None:
        since = state["since"]
        stamps = set()
        for plate in world.plates:
            store = world.collision_evidence.get(plate.plate_id)
            if store is None or not len(store) or plate.node_count() == 0:
                continue
            seen = _observed(store, since)
            stamps.update(np.unique(store.last_seen[seen]).tolist())
            local = store.local_points()
            for kind, source, role in ((KIND_CONSUMED, cp.SOURCE_CONSUMPTION, cp.ROLE_UPPER), (KIND_PULL, cp.SOURCE_SLAB, cp.ROLE_LOWER)):
                sel = seen & (store.source == source) & (store.role == role)
                if not sel.any():
                    continue
                xyz = geometry.to_world(plate.frame, local[sel])
                with_slab = np.zeros(int(sel.sum()), dtype=bool)
                if kind == KIND_PULL:
                    past = (store.source == cp.SOURCE_CONSUMPTION) & (store.role == cp.ROLE_LOWER) & (store.last_seen >= world.elapsed_years - MEMORY_MYR * 1e6)
                    if past.any():
                        from scipy.spatial import cKDTree

                        dist, _ = cKDTree(local[past]).query(local[sel])
                        with_slab = dist <= NEAR_BINS * bin_rad
                n = len(xyz)
                rows["myr"].append(np.full(n, myr))
                rows["kind"].append(np.full(n, kind, dtype=np.int8))
                rows["plate"].append(np.full(n, plate.plate_id, dtype=np.int64))
                rows["neighbour"].append(store.neighbour[sel])
                for i, axis in enumerate("xyz"):
                    rows[axis].append(xyz[:, i])
                rows["with_slab"].append(with_slab)
        if len(stamps) > 1 and myr <= 3:
            print("evidence stamps this step:", sorted(stamps), "elapsed", world.elapsed_years, flush=True)
        state["since"] = world.elapsed_years
        if round(myr / args.every) * args.every == myr:
            reach = torque.boundary_force_reach_rad(spacing)
            count = 0
            for plate, inputs, band in boundary_inputs(world, spacing, reach):
                count += 1
                if not band.any():
                    lengths.append((myr, plate.plate_id, float(plate.node_areas_m2().sum()), 0.0, 0.0, 0.0))
                    continue
                ds = torque.boundary_node_length_m(inputs, spacing)
                mask = torque.subducting_boundary_mask(plate, inputs, reach)
                pulling = torque.pulling_nodes(plate, inputs, mask)
                lengths.append((myr, plate.plate_id, float(plate.node_areas_m2().sum()), float(ds[band].sum()),
                                float(ds[mask].sum()), float(ds[pulling].sum())))
            print(myr, "Myr", count, "plates", flush=True)

    step_plates_only(world, setting, args.years, args.step_myr, args.out, take)
    cat = {k: (np.concatenate(v) if v else np.zeros(0)) for k, v in rows.items()}
    np.savez_compressed(args.out, **cat, lengths=np.array(lengths, dtype=float), bin_rad=bin_rad, seed=args.seed,
                        setting=args.setting, step_myr=args.step_myr, years=args.years)
    print("wrote", args.out, flush=True)


# --- analysis -------------------------------------------------------------------------------------------------------


def _components(xyz: np.ndarray, link: float) -> np.ndarray:
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    from scipy.spatial import cKDTree

    pairs = cKDTree(xyz).query_pairs(link, output_type="ndarray")
    n = len(xyz)
    graph = coo_matrix((np.ones(len(pairs)), (pairs[:, 0], pairs[:, 1])), shape=(n, n)) if len(pairs) else coo_matrix((n, n))
    return connected_components(graph, directed=False)[1]


def track_trenches(myr: np.ndarray, xyz: np.ndarray, bin_rad: float, step_myr: float) -> list[dict]:
    """Link each step's consumption sites into stretches and follow them by overlap. A stretch claimed by an existing track
    continues it; extra stretches off one track start new tracks that inherit its birth (a split trench is the same
    trench); a stretch touching several tracks continues the oldest and ends the others (merged). Returns every track
    with its birth, last step, per-step site counts and how it ended."""
    from scipy.spatial import cKDTree

    tracks: list[dict] = []
    live: list[int] = []
    for t in np.unique(myr):
        pts = xyz[myr == t]
        labels = _components(pts, LINK_BINS * bin_rad)
        comps = [pts[labels == c] for c in range(labels.max() + 1)]
        claims: dict[int, list[tuple[float, int]]] = {}
        touched: list[list[int]] = []
        for ci, comp in enumerate(comps):
            hits = []
            for ti in live:
                d, _ = cKDTree(tracks[ti]["last_pts"]).query(comp)
                share = float(np.mean(d <= MATCH_BINS * bin_rad))
                if share > 0:
                    hits.append((share, ti))
            touched.append([ti for _, ti in hits])
            for share, ti in hits:
                claims.setdefault(ti, []).append((share * len(comp), ci))
        owner: dict[int, int] = {}  # component -> track it continues
        for ti, cl in claims.items():
            best = max(cl)[1]
            if best not in owner or tracks[ti]["birth"] < tracks[owner[best]]["birth"]:
                owner[best] = ti
        for ci, comp in enumerate(comps):
            if ci in owner:
                ti = owner[ci]
            else:
                parents = touched[ci]
                birth = min((tracks[p]["birth"] for p in parents), default=t)
                tracks.append({"birth": birth, "first_seen": t, "last": t, "sizes": {}, "end": None, "inherited": bool(parents),
                               "last_pts": comp})
                ti = len(tracks) - 1
                live.append(ti)
            tr = tracks[ti]
            tr["last"], tr["last_pts"] = t, comp
            tr["sizes"][float(t)] = tr["sizes"].get(float(t), 0) + len(comp)
            for other in touched[ci]:
                if other != ti and other in live and tracks[other]["last"] < t and other not in owner.values():
                    tracks[other]["end"] = "merged"
        still = []
        for ti in live:
            tr = tracks[ti]
            if tr["end"] == "merged":
                continue
            if t - tr["last"] > GAP_STEPS * step_myr:
                tr["end"] = "ended"
                continue
            still.append(ti)
        live = still
    for ti in live:
        tracks[ti]["end"] = "censored"
    for tr in tracks:
        del tr["last_pts"]
    return tracks


def site_ages(myr: np.ndarray, xyz: np.ndarray, bin_rad: float, step_myr: float, sample: float) -> np.ndarray:
    """Age of each consumption site active at `sample`, with no tracking or merging (the track birth saturates at the run
    length when dense trenches merge, #1170). A site's age is how far back its location has had consumption within
    MATCH_BINS bins at every step, allowing GAP_STEPS missed steps in a row."""
    from scipy.spatial import cKDTree

    pts = xyz[myr == sample]
    ages = np.full(len(pts), step_myr)
    alive = np.ones(len(pts), dtype=bool)
    misses = np.zeros(len(pts), dtype=int)
    t = sample - step_myr
    while alive.any() and t >= myr.min() - 1e-9:
        prev = xyz[np.isclose(myr, t)]
        if len(prev):
            d, _ = cKDTree(prev).query(pts[alive])
            hit = d <= MATCH_BINS * bin_rad
        else:
            hit = np.zeros(int(alive.sum()), dtype=bool)
        idx = np.flatnonzero(alive)
        misses[idx[hit]] = 0
        ages[idx[hit]] = sample - t + step_myr
        misses[idx[~hit]] += 1
        alive[idx[misses[idx] > GAP_STEPS]] = False
        t -= step_myr
    return ages


def two_sided_pull_share(plate: np.ndarray, neighbour: np.ndarray, xyz: np.ndarray, bin_rad: float) -> float:
    """Share of one step's pulling bins whose neighbour also pulls toward this plate within `NEAR_BINS` bins: the
    contacts where both sides pull (ocean meeting ocean under the gate test), which PB2002 counts once."""
    from scipy.spatial import cKDTree

    if not len(xyz):
        return float("nan")
    tree = cKDTree(xyz)
    both = np.zeros(len(xyz), dtype=bool)
    for i, near in enumerate(tree.query_ball_point(xyz, NEAR_BINS * bin_rad)):
        both[i] = any(plate[j] == neighbour[i] and neighbour[j] == plate[i] for j in near)
    return float(both.mean())


def earth_convention_pulling(pulling_m: float, band_m: float, plate: np.ndarray, neighbour: np.ndarray, xyz: np.ndarray,
                             bin_rad: float) -> dict:
    """The pulling share on PB2002's convention (#1171 review): each interface counted once. `band_m` sums both sides
    of every interface, so half of it is the interface length. The upper bound counts a contact where both sides pull
    twice; the lower bound removes the second side, estimated from the share of pulling bins that face a pulling bin."""
    if band_m <= 0:
        return {}
    both = two_sided_pull_share(plate, neighbour, xyz, bin_rad)
    upper = pulling_m / (0.5 * band_m)
    return {
        "two_sided_pull_bin_share": both,
        "pulling_share_once_upper": float(upper),
        "pulling_share_once_lower": float(upper * (1.0 - 0.5 * both)) if np.isfinite(both) else float("nan"),
    }


def _weighted_median(values: np.ndarray, weights: np.ndarray) -> float:
    if not len(values):
        return float("nan")
    order = np.argsort(values)
    cum = np.cumsum(weights[order])
    return float(values[order][np.searchsorted(cum, 0.5 * cum[-1])])


def analyze_run(path: Path) -> dict:
    d = np.load(path)
    bin_rad, step = float(d["bin_rad"]), float(d["step_myr"])
    consumed = d["kind"] == KIND_CONSUMED
    xyz = np.stack([d["x"], d["y"], d["z"]], axis=1)
    tracks = track_trenches(d["myr"][consumed], xyz[consumed], bin_rad, step)
    out = {"seed": int(d["seed"]), "setting": str(d["setting"]), "bin_km": bin_rad * 6371.0, "tracks": len(tracks), "samples": {}}
    final = float(d["years"])
    for sample in SAMPLE_MYR:
        if sample > final:
            continue
        # Age of the trench under each consumption site active in the window ending at `sample` (GAP_STEPS wide, so a
        # trench that skipped a step still counts), weighted by its site count.
        ages, weights = [], []
        for tr in tracks:
            recent = [s for s in tr["sizes"] if sample - GAP_STEPS * step < s <= sample]
            if recent:
                ages.append(sample - tr["birth"])
                weights.append(tr["sizes"][max(recent)])
        ages, weights = np.array(ages, dtype=float), np.array(weights, dtype=float)
        site = site_ages(d["myr"][consumed], xyz[consumed], bin_rad, step, sample)
        pull = (d["kind"] == KIND_PULL) & (d["myr"] == sample)
        lengths = d["lengths"][d["lengths"][:, 0] == sample] if len(d["lengths"]) else np.zeros((0, 6))
        row = {
            "active_trenches": len(ages),
            "median_trench_age_myr": _weighted_median(ages, weights),
            "share_sites_on_trench_over_30myr": float(weights[ages >= 30].sum() / weights.sum()) if weights.sum() else float("nan"),
            "share_sites_on_trench_under_10myr": float(weights[ages < 10].sum() / weights.sum()) if weights.sum() else float("nan"),
            "site_median_age_myr": float(np.median(site)) if len(site) else float("nan"),
            "site_share_over_30myr": float((site >= 30).mean()) if len(site) else float("nan"),
            "site_share_under_10myr": float((site < 10).mean()) if len(site) else float("nan"),
            "pull_bins": int(pull.sum()),
            "pull_bins_with_slab_share": float(d["with_slab"][pull].mean()) if pull.any() else float("nan"),
        }
        if len(lengths):
            band, mask, pulling = lengths[:, 3], lengths[:, 4], lengths[:, 5]
            area = lengths[:, 2]
            row["subducting_share_of_boundary"] = float(mask.sum() / band.sum()) if band.sum() else float("nan")
            row["pulling_share_of_boundary"] = float(pulling.sum() / band.sum()) if band.sum() else float("nan")
            row.update(earth_convention_pulling(pulling.sum(), band.sum(), d["plate"][pull], d["neighbour"][pull], xyz[pull], bin_rad))
            per_plate = np.divide(pulling, band, out=np.zeros_like(band), where=band > 0)
            row["area_share_plates_pulled_under_10pct"] = float(area[per_plate < 0.10].sum() / area.sum())
            row["plates"] = int(len(lengths))
        out["samples"][str(int(sample))] = row
    lifetimes = np.array([tr["last"] - tr["birth"] + step for tr in tracks if tr["end"] != "censored" and tr["first_seen"] > 10], dtype=float)
    sizes = np.array([sum(tr["sizes"].values()) for tr in tracks if tr["end"] != "censored" and tr["first_seen"] > 10], dtype=float)
    out["completed_lifetime_myr"] = {"count": int(len(lifetimes)), "median": float(np.median(lifetimes)) if len(lifetimes) else None,
                                     "site_weighted_median": _weighted_median(lifetimes, sizes),
                                     "ended": int(sum(tr["end"] == "ended" for tr in tracks)), "merged": int(sum(tr["end"] == "merged" for tr in tracks))}
    return out


def earth_reference(path: Path) -> dict:
    e = json.loads(path.read_text())
    plates = e["plates"]
    area = np.array([p["area_share"] for p in plates.values()])
    share = np.array([p["pulled_share_of_perimeter"] for p in plates.values()])
    return {"subduction_share_of_boundary": e["subduction_share_of_boundary"],
            "area_share_plates_pulled_under_10pct": float(area[share < 0.10].sum() / area.sum())}


def analyze(args: argparse.Namespace) -> None:
    runs = [analyze_run(p) for p in sorted(args.runs.glob("*.npz"))]
    summary = {}
    for setting in sorted({r["setting"] for r in runs}):
        group = [r for r in runs if r["setting"] == setting]
        per_sample = {}
        for sample in sorted({s for r in group for s in r["samples"]}, key=float):
            rows = [r["samples"][sample] for r in group if sample in r["samples"]]
            per_sample[sample] = {k: float(np.nanmedian([row[k] for row in rows if k in row])) for k in rows[0] if k != "plates"}
        summary[setting] = {"seeds": [r["seed"] for r in group], "median_over_seeds": per_sample}
    result = {"constants": {"link_bins": LINK_BINS, "match_bins": MATCH_BINS, "gap_steps": GAP_STEPS, "memory_myr": MEMORY_MYR,
                            "near_bins": NEAR_BINS}, "summary": summary, "runs": runs}
    if args.earth:
        result["earth"] = earth_reference(args.earth)
    args.out.write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps({"earth": result.get("earth"), "summary": summary}, indent=1))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--settings", type=Path, required=True)
    r.add_argument("--setting", required=True)
    r.add_argument("--seed", type=int, required=True)
    r.add_argument("--years", type=float, default=200.0)
    r.add_argument("--step-myr", type=float, default=1.0)
    r.add_argument("--every", type=float, default=50.0)
    r.add_argument("--out", type=Path, required=True)
    r.set_defaults(fn=run)
    a = sub.add_parser("analyze")
    a.add_argument("--runs", type=Path, required=True)
    a.add_argument("--earth", type=Path)
    a.add_argument("--out", type=Path, required=True)
    a.set_defaults(fn=analyze)
    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
