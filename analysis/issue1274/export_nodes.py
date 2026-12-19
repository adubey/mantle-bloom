"""Probe A stage 1 (#1274): export the Earth save's nodes for the fine-pass comparison.

Writes node positions, accounting areas, production elevations, the production
connected-ocean mask, the production 8-nearest-neighbour graph and the land pit
count (land nodes with no strictly lower neighbour) to one .npz.

Usage: backend/.venv/bin/python analysis/issue1274/export_nodes.py SAVE OUT.npz
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from app import persistence  # noqa: E402
from app.elevation_lines import line_spacing_rad  # noqa: E402
from app.hydroclimate import hydrology, hydrology_routing  # noqa: E402
from app.plates import collect_all_accounting_areas_m2  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("save", type=Path)
    ap.add_argument("out", type=Path)
    args = ap.parse_args()

    data = args.save.read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    world = persistence.load_world_bytes(data)

    points, elevation, _lake, _glacier, channel, _w, _silt, _bare_ocean, plates = hydrology._gather_nodes(world)
    neighbor_idx = hydrology._build_neighbor_graph(points, world=world)
    areas = collect_all_accounting_areas_m2(plates, line_spacing_rad(world.node_density))
    is_ocean = hydrology.connected_ocean_mask(
        points, elevation, world.sea_level_m, neighbor_idx,
        areas_m2=areas,
        prior_ocean=hydrology.sample_is_ocean(world, points, np.zeros(len(points), dtype=bool)),
    )
    if world.premade_world_id == "earth":
        is_ocean = hydrology.force_earth_strait_connections(points, is_ocean, elevation, world.sea_level_m, neighbor_idx)

    target = hydrology_routing._downhill_flow_target(elevation, is_ocean, neighbor_idx, channel)
    land_pits = int(np.sum((target < 0) & ~is_ocean))

    unit = points / np.linalg.norm(points, axis=1, keepdims=True)
    np.savez_compressed(
        args.out, points=unit, elevation=elevation, areas_m2=areas, is_ocean=is_ocean,
        neighbor_idx=neighbor_idx, channel_depth=channel,
    )
    summary = {
        "save_sha256": sha,
        "nodes": int(len(points)),
        "land_nodes": int(np.sum(~is_ocean)),
        "land_pits_production_graph": land_pits,
        "sea_level_m": float(world.sea_level_m),
        "premade_world_id": world.premade_world_id,
        "median_node_area_km2": float(np.median(areas) / 1e6),
        "land_area_km2": float(areas[~is_ocean].sum() / 1e6),
        "channel_nodes": int(np.sum(channel > 0)),
    }
    print(json.dumps(summary, indent=2))
    args.out.with_suffix(".json").write_text(json.dumps(summary, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
