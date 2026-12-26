"""Stranded-basin offline CLI and report formatter (#122, #1341).

The pure detection and cross-step tracking logic lives in `stranded_basin_tracking.py`
so simulation modules do not transitively import `persistence` through this CLI.
This module keeps the `python -m app.hydroclimate.stranded_basins` entry point,
report formatting, and explicit compatibility re-exports for older callers and saves.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from .stranded_basin_tracking import (
    MATCH_DISTANCE_RAD as MATCH_DISTANCE_RAD,
    StrandedBasin as StrandedBasin,
    StrandedBasinTrack as StrandedBasinTrack,
    enrich_with_persistence as enrich_with_persistence,
    find_stranded_basins as find_stranded_basins,
    reconcile_world_tracks as reconcile_world_tracks,
)

if TYPE_CHECKING:
    from ..world import World

# Convention only -- nothing in the engine hardcodes a step size -- but every long-run save
# examined in GitHub issues #119, #120, and #126, and the UI's Step/Play buttons, uses 100 ky,
# so reporting an approximate step count next to raw elapsed years is what makes
# "12.4 My (124 steps)" legible. Mirrors
# plate_diagnostics.CONVENTIONAL_YEARS_PER_STEP.
CONVENTIONAL_YEARS_PER_STEP = 100_000.0


# ---------------------------------------------------------------------------
# Offline dump: python -m app.hydroclimate.stranded_basins <save.mbworld> [--json]
# ---------------------------------------------------------------------------


def build_report(world: "World") -> dict:
    """Structured stranded-basin diagnostics for `world` -- the payload behind both the text
    dump and `--json`. Reads `world.hydrology_cache` (persisted in the save, same as the
    climate cache) and the persisted `world.stranded_basin_tracks`; a world never stepped
    with climate on has no hydrology snapshot and reports an empty list."""
    fields = getattr(world, "hydrology_cache", None)
    tracks = getattr(world, "stranded_basin_tracks", []) or []
    have_hydrology = fields is not None and len(fields.points) > 0
    basins: list[StrandedBasin] = []
    if have_hydrology:
        basins = find_stranded_basins(
            fields.lake_forest, fields.elevation, fields.points, fields.lake_depth, world.sea_level_m
        )
        enrich_with_persistence(basins, tracks, world.elapsed_years)
    return {
        "seed": world.seed,
        "elapsed_years": world.elapsed_years,
        "approx_steps": round(world.elapsed_years / CONVENTIONAL_YEARS_PER_STEP),
        "node_density": world.node_density,
        "sea_level_m": world.sea_level_m,
        "have_hydrology_snapshot": bool(have_hydrology),
        "stranded_basins": [
            {
                "floor_elevation_m": round(b.floor_elevation_m, 1),
                "depth_below_sea_level_m": round(b.depth_below_sea_level_m, 1),
                "catchment_node_count": b.catchment_node_count,
                "flooded_node_count": b.flooded_node_count,
                "water_elevation_m": None if b.water_elevation_m is None else round(b.water_elevation_m, 1),
                "centroid_lat_deg": b.centroid_lat_deg,
                "centroid_lon_deg": b.centroid_lon_deg,
                "centroid_xyz": [round(c, 6) for c in b.centroid_xyz],
                "floor_xyz": [round(c, 6) for c in b.floor_xyz],
                "first_seen_years": b.first_seen_years,
                "persisted_years": b.persisted_years,
                "steps_seen": b.steps_seen,
            }
            for b in basins
        ],
    }


def format_report(report: dict) -> str:
    lines: list[str] = []
    lines.append("mantle-bloom stranded-basin diagnostics")
    lines.append(f"  seed:          {report['seed']}")
    lines.append(
        f"  elapsed:       {report['elapsed_years']:,.0f} yr"
        f"  (~{report['approx_steps']:,} steps @ 100 ky)"
    )
    lines.append(f"  node_density:  {report['node_density']}")
    lines.append(f"  sea level:     {report['sea_level_m']:.1f} m")
    if not report["have_hydrology_snapshot"]:
        lines.append("")
        lines.append("  no hydrology snapshot in this save (never stepped with climate on) -- nothing to report")
        return "\n".join(line.rstrip() for line in lines)

    basins = report["stranded_basins"]
    lines.append(
        f"  stranded basins: {len(basins)}"
        f"   (endorheic, floor below sea level, no ocean drainage)"
    )
    lines.append("")
    if not basins:
        lines.append("  (none)")
        return "\n".join(line.rstrip() for line in lines)

    header = (
        f"  {'floor':>8} {'depth<SL':>9} {'catch':>7} {'flooded':>8} {'water':>8}"
        f"  {'centroid lat,lon':>18}  {'persisted':>20}"
    )
    lines.append(header)
    lines.append("  " + "-" * (len(header) - 2))
    for b in basins:
        water = "--" if b["water_elevation_m"] is None else f"{b['water_elevation_m']:>8.0f}"
        pole = f"{b['centroid_lat_deg']:+7.1f},{b['centroid_lon_deg']:+8.1f}"
        persisted_my = (b["persisted_years"] or 0.0) / 1e6
        persisted = f"{persisted_my:.1f} My ({b['steps_seen']} steps)"
        lines.append(
            f"  {b['floor_elevation_m']:>8.0f} {b['depth_below_sea_level_m']:>9.0f}"
            f" {b['catchment_node_count']:>7} {b['flooded_node_count']:>8} {water}"
            f"  {pole:>18}  {persisted:>20}"
        )
    return "\n".join(line.rstrip() for line in lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.hydroclimate.stranded_basins",
        description="List endorheic below-sea-level basins with no ocean drainage in a saved world.",
    )
    parser.add_argument("save", type=Path, help="path to a .mbworld save file")
    parser.add_argument("--json", action="store_true", help="emit the structured report as JSON")
    args = parser.parse_args(argv)

    if not args.save.is_file():
        parser.error(f"no such file: {args.save}")
    from .. import persistence

    world = persistence.load_world_bytes(args.save.read_bytes())
    report = build_report(world)

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(format_report(report))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
