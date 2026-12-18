#!/usr/bin/env python3
"""Issue #318: what are the front merges whose records disagree on polarity? Replays a save
and, whenever front matching absorbs a record whose lower plate differs from the record that
survives, records both: how each was decided (source, scope, ambiguous, fallback basis), age,
contact steps, split lineage, stored size, and the share of the merged front each covered.

    cd backend
    .venv/bin/python ../bin/debug/diagnose_polarity_merge_conflicts.py \\
        ~/Downloads/mantle-bloom-seed997271774-87400000y.mbworld --myr 43.1 \\
        --out ../analysis/issue318/merge-conflicts-seed997271774.json
"""

from __future__ import annotations

import copy

import numpy as np
from scipy.spatial import cKDTree

from polarity_replay_lib import load_polarity_replay, replay

from app import collision_polarity as cp, contact_fronts as cf, geometry  # noqa: E402


def _describe(front: cf.ContactFront, now: float) -> dict:
    pol = front.polarity
    return {
        "front_id": front.front_id,
        "lower": pol.lower_plate_id if pol is not None else None,
        "source": pol.source if pol is not None else None,
        "scope": pol.scope if pol is not None else None,
        "ambiguous": pol.ambiguous if pol is not None else None,
        "fallback_basis": pol.fallback_basis if pol is not None else None,
        "age_myr": (now - pol.established_years) / 1e6 if pol is not None else 0.0,
        "since_contact_myr": (now - pol.last_contact_years) / 1e6 if pol is not None else 0.0,
        "contact_steps": pol.contact_steps if pol is not None else 0,
        "parent_id": pol.parent_id if pol is not None else None,
        "stored_points": {
            str(front.plate_ids[0]): int(len(front.side_a_points)),
            str(front.plate_ids[1]): int(len(front.side_b_points)),
        },
        "votes": pol.votes if pol is not None else {},
    }


def _coverage_chunk(stored_front: cf.ContactFront, pts_a: np.ndarray, pts_b: np.ndarray, plate_a, plate_b, tol: float) -> float:
    """Share of `chunk`'s nodes within `tol` of `stored_front`'s stored nodes."""
    hit = total = 0
    for pts_w, stored_local, plate in (
        (pts_a, stored_front.side_a_points, plate_a),
        (pts_b, stored_front.side_b_points, plate_b),
    ):
        total += len(pts_w)
        if not len(stored_local) or not len(pts_w):
            continue
        stored_world = geometry.to_world(plate.frame, stored_local)
        hit += int(np.isfinite(cKDTree(stored_world).query(pts_w, distance_upper_bound=tol)[0]).sum())
    return hit / total if total else 0.0


def main() -> None:
    args, world = load_polarity_replay(__doc__)
    conflicts: list[dict] = []
    merges = {"total": 0}
    match = cf._match_pair

    def match_and_record(w, pair, chunks, stored, plate_a, plate_b, spacing_rad, retreat_distances, now, stats=None):
        before = {f.front_id: copy.deepcopy(f) for f in stored if f.polarity is not None}
        active_pairs, unmatched = match(
            w, pair, chunks, stored, plate_a, plate_b, spacing_rad, retreat_distances, now, stats
        )
        after = {f.front_id for _, f in active_pairs} | {f.front_id for f in unmatched}
        absorbed = [f for fid, f in before.items() if fid not in after]
        merges["total"] += len(absorbed)
        tol = cp.FRONT_MATCH_SPACINGS * spacing_rad
        for gone in absorbed:
            if not active_pairs:
                continue
            covers = [
                _coverage_chunk(gone, chunk.pts_a_world, chunk.pts_b_world, plate_a, plate_b, tol)
                for chunk, _ in active_pairs
            ]
            k = int(np.argmax(covers))
            win_chunk, survivor = active_pairs[k]
            if survivor.polarity is None or survivor.polarity.lower_plate_id == gone.polarity.lower_plate_id:
                continue
            prior = before.get(survivor.front_id)
            ref = prior if prior is not None else survivor
            conflicts.append(
                {
                    "elapsed_myr": now / 1e6,
                    "pair": list(pair),
                    "merged_front_nodes": {
                        str(pair[0]): int(len(win_chunk.pts_a_world)),
                        str(pair[1]): int(len(win_chunk.pts_b_world)),
                    },
                    "survivor": _describe(ref, now),
                    "survivor_coverage": _coverage_chunk(
                        ref, win_chunk.pts_a_world, win_chunk.pts_b_world, plate_a, plate_b, tol
                    ),
                    "absorbed": _describe(gone, now),
                    "absorbed_coverage": covers[k],
                    "fronts_this_step": len(active_pairs),
                }
            )
        return active_pairs, unmatched

    cf._match_pair = match_and_record
    replay(
        world,
        args,
        lambda: f"{merges['total']} merges, {len(conflicts)} conflicts",
        lambda: {"merges": merges["total"], "conflicts": conflicts},
    )


if __name__ == "__main__":
    main()
