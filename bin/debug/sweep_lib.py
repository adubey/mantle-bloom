"""Shared plumbing for the parameter-sensitivity sweep (see run_sweep.py) -- issue: land
percent trending low / ice-cap percent trending high on long runs, suspected to trace back to
plate-collision behavior (GitHub issue #171). Kept separate from run_sweep.py so
aggregate_sweep.py can import PARAM_SPECS/CHECKPOINT_YEARS without pulling in the
multiprocessing orchestration.

Every job (one parameter, one multiplier-of-baseline, one seed) runs in a worker process from
a fresh `generate_world` -- never against one of the big `.mbworld` saves in ~/Downloads, which
are mid-history snapshots with whatever state a long play session left them in, not a
reproducible starting point a sweep can vary one knob against. `node_density=1.0` (the
production default, not debug_worlds.py's 0.5 fast-iteration density) so results reflect what a
real save actually does; a 10,000,000-year step size (one of the UI's own "years per step"
choices) keeps a 120 My run to 12 steps.

Four of PARAM_SPECS's eight parameters (max_rotation_rate, rain_erosion, river_erosion,
collision_uplift_distance) showed a clean, repeated null result across three independent runs
of increasing power and were dropped from run_sweep.py's default --params by GitHub issue #199
-- see CONFIRMED_NULL_PARAMS/DEFAULT_SWEEP_PARAMS and the per-parameter comments on PARAM_SPECS
below for each one's confirming run. They're still fully available via an explicit --params.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import numpy as np  # noqa: E402

from app import mantle, node_sampling, planet, render_image, stats
from app.hydroclimate import biomes  # noqa: E402
from app.elevation_lines import line_spacing_rad  # noqa: E402
from app import lithosphere  # noqa: E402
from app.world import World, generate_world, step_world  # noqa: E402

# Ten seeds pulled from real reported-problem saves under ~/Downloads (filenames encode seed
# and elapsed years), not arbitrary small integers -- so the sweep's baseline behavior is
# checked against the exact plate-generation seeds that produced the "land disappears" /
# "ice cap everywhere" reports, alongside several other seeds that ran long without collapsing
# (for contrast). `generate_world(seed=...)` reproduces a seed's plate layout and mantle
# convection centers exactly; it does not, and cannot, reproduce a save's mid-history state --
# only ever the same starting point that produced it. First 5 are #171's original sweep; the
# next 5 were added when the seed count was doubled for the node_density=2.0/150-180 My rerun.
SWEEP_SEEDS = (
    829071382, 579428537, 896200538, 331006609, 673790085,
    331015891, 875551829, 926698457, 495717634, 343559903,
)

CHECKPOINT_YEARS = (30_000_000, 60_000_000, 90_000_000, 120_000_000)
STEP_YEARS = 10_000_000  # evenly divides every checkpoint above

NODE_DENSITY = 1.0
MULTIPLIERS = (0.25, 0.5, 1.0, 2.0, 4.0)

BASELINE_AVG_RATE_CM_YR = mantle.rad_per_yr_to_cm_per_yr(mantle.MANTLE_FLOW_REFERENCE_RATE)
BASELINE_MAX_RATE_CM_YR = mantle.rad_per_yr_to_cm_per_yr(mantle.MAX_PLATE_RATE)


@dataclass(frozen=True)
class ParamSpec:
    label: str
    unit: str
    baseline: float
    # Set for the two rotation-rate knobs (mantle.py module constants -- see
    # _apply_rotation_rate_overrides for why a plain module-attribute assignment isn't enough
    # on its own); `world_field` is set for the rest (a plain World dataclass field, see
    # world.TUNING_MULTIPLIER_FIELDS). Exactly one of the two is non-None.
    rotation_kind: str | None = None  # "avg" | "max"
    world_field: str | None = None


PARAM_SPECS: dict[str, ParamSpec] = {
    "avg_rotation_rate": ParamSpec(
        "Average continental rotation rate", "cm/yr", BASELINE_AVG_RATE_CM_YR, rotation_kind="avg"
    ),
    # Confirmed null (|z| < 2.4, mostly < 1) on all four outcome stats at n=200 in issue #171's
    # Run D -- see https://github.com/adubey/mantle-bloom/issues/171#issuecomment-5736252594.
    # Dropped from run_sweep.py's default --params by issue #199; still runnable via an explicit
    # --params max_rotation_rate if a future change to the rotation-rate cap motivates rechecking.
    "max_rotation_rate": ParamSpec(
        "Maximum continental rotation rate", "cm/yr", BASELINE_MAX_RATE_CM_YR, rotation_kind="max"
    ),
    # Confirmed null (|z| < 1) at n=200 in issue #171's Run D -- see
    # https://github.com/adubey/mantle-bloom/issues/171#issuecomment-5736252594. Dropped from
    # run_sweep.py's default --params by issue #199; still runnable via an explicit
    # --params rain_erosion if a future change to erosion code motivates rechecking.
    "rain_erosion": ParamSpec("Rain erosion", "x baseline", 1.0, world_field="rain_erosion_multiplier"),
    # Confirmed null (|z| < 1) at n=200 in issue #171's Run D -- see
    # https://github.com/adubey/mantle-bloom/issues/171#issuecomment-5736252594. Dropped from
    # run_sweep.py's default --params by issue #199; still runnable via an explicit
    # --params river_erosion if a future change to erosion code motivates rechecking.
    "river_erosion": ParamSpec("River erosion", "x baseline", 1.0, world_field="river_erosion_multiplier"),
    "glacier_erosion": ParamSpec("Glacier erosion", "x baseline", 1.0, world_field="glacier_erosion_multiplier"),
    "volcanism": ParamSpec("Volcanism", "x baseline", 1.0, world_field="volcanism_multiplier"),
    "collision_uplift_amount": ParamSpec(
        "Collision uplift amount", "x baseline", 1.0, world_field="collision_uplift_multiplier"
    ),
    # Confirmed null (|z| < 1) at n=200 in issue #171's Run D -- see
    # https://github.com/adubey/mantle-bloom/issues/171#issuecomment-5736252594. Dropped from
    # run_sweep.py's default --params by issue #199; still runnable via an explicit
    # --params collision_uplift_distance if a future change to uplift-reach code motivates
    # rechecking.
    "collision_uplift_distance": ParamSpec(
        "Collision uplift distance (reach)", "x baseline", 1.0, world_field="collision_uplift_reach_multiplier"
    ),
}

# Parameters with a repeated, clean null result across three independent runs of increasing
# power (n=5, n=10, n=200) on all four outcome stats -- see the PARAM_SPECS comments above and
# GitHub issue #199. Excluded from run_sweep.py's default --params so a routine sweep doesn't
# keep re-verifying the same nulls (the n=200 Run D sweep of all 8 took ~13 hours on 4-8
# workers); still fully available via an explicit --params.
CONFIRMED_NULL_PARAMS = ("max_rotation_rate", "rain_erosion", "river_erosion", "collision_uplift_distance")

# run_sweep.py's default --params: every PARAM_SPECS entry except the confirmed nulls above.
# Order follows PARAM_SPECS so --help output and job ordering stay stable.
DEFAULT_SWEEP_PARAMS = tuple(p for p in PARAM_SPECS if p not in CONFIRMED_NULL_PARAMS)

# The sentinel param name for an un-overridden run (every multiplier at 1.0) -- run once per
# seed and shared across every real parameter's own multiplier=1.0 point rather than re-run
# per parameter, since it's the same world either way. See run_sweep.build_jobs.
BASELINE_PARAM = "baseline"


def add_seed_grid_args(parser: argparse.ArgumentParser) -> None:
    """The `--seeds --checkpoints --node-density` options every sweep-style script shares."""
    parser.add_argument("--seeds", default=",".join(str(s) for s in SWEEP_SEEDS))
    parser.add_argument(
        "--checkpoints", default=",".join(str(y // 1_000_000) for y in CHECKPOINT_YEARS), help="Myr, comma-separated"
    )
    parser.add_argument("--node-density", type=float, default=NODE_DENSITY)


def parse_seed_grid(args: argparse.Namespace) -> tuple[list[int], list[int]]:
    """`(seeds, checkpoint_years)` from the options `add_seed_grid_args` added."""
    seeds = [int(s) for s in args.seeds.split(",")]
    checkpoint_years = [int(float(m) * 1_000_000) for m in args.checkpoints.split(",")]
    return seeds, checkpoint_years


def _apply_rotation_rate_overrides(avg_cm_yr: float, max_cm_yr: float) -> None:
    """Point every consumer of mantle.py's two rotation-rate constants at new values for the
    *next* generate_world/step_world call. A plain `mantle.MANTLE_FLOW_REFERENCE_RATE = x`
    module-attribute assignment alone is not enough: `generate_convection_centers`'s own
    `reference_rate` parameter and `clamp_rate`'s own `max_rate`/`min_rate` parameters default
    to these constants, and Python binds a function's default argument values once, at def
    time (module import) -- so a later attribute reassignment never reaches code that relies on
    that default. Reassigning `__defaults__` on both functions (alongside the module attributes
    themselves, which the handful of *direct* readers -- merge_split.py's collision speed
    fraction, plate_diagnostics.py/render_image.py's speed-normalized visuals -- do pick up)
    is what actually changes the rotation behavior; confirmed empirically (avg_rotation_rate up
    -> mean plate speed up; max_rotation_rate up -> more plates railing above the old cap).
    Always called unconditionally at the top of every job (even ones that don't touch rotation
    rate) so a worker process reused across jobs never leaks a previous job's override."""
    avg_rad = mantle.cm_per_yr_to_rad_per_yr(avg_cm_yr)
    max_rad = mantle.cm_per_yr_to_rad_per_yr(max_cm_yr)
    mantle.MANTLE_FLOW_REFERENCE_RATE = avg_rad
    mantle.MAX_PLATE_RATE = max_rad
    mantle.generate_convection_centers.__defaults__ = (8, avg_rad)
    mantle.clamp_rate.__defaults__ = (mantle.MIN_PLATE_RATE, max_rad)


def _land_volume_above_sea_km3(world: World) -> float:
    """Total continental+oceanic crust volume actually standing above sea level -- unlike
    stats.py's `total_continental_crust_volume_km3` (continental crustal thickness regardless of
    submergence), this is the "topographic excess" a collision pumping up a plateau adds to and
    erosion/land loss drains from, so it's the one stat here that can directly distinguish
    "land is disappearing" (this falls) from "land is fine but crust is just thicker/thinner
    underwater" (the crust-volume stat would move, this wouldn't).

    Each node is weighted by its accounting area (`Plate.accounting_areas_m2`: exact cells on
    quads, which are not equal-area) times `stats.overlap_area_weights`, so ground two plates
    overlap is counted once. Before issue #289 this used one nominal node area and summed every
    plate in full; that version is kept as `_land_volume_above_sea_nominal_km3` for comparison
    with earlier runs."""
    spacing_rad = line_spacing_rad(world.node_density)
    weights = stats.overlap_area_weights(world)
    total_m3 = 0.0
    for plate in world.plates:
        if plate.plate_id not in weights:
            continue
        _, elevation = plate.all_points_and_elevation()
        above = np.clip(elevation - world.sea_level_m, 0.0, None)
        total_m3 += float(np.dot(above, plate.accounting_areas_m2(spacing_rad) * weights[plate.plate_id]))
    return total_m3 / 1.0e9


def _land_volume_above_sea_nominal_km3(world: World) -> float:
    """The pre-#289 `_land_volume_above_sea_km3`: nominal node area, every plate summed in
    full. Kept so new runs can still be lined up against earlier sweep results."""
    area_m2 = lithosphere.node_area_m2(line_spacing_rad(world.node_density))
    total_m3 = 0.0
    for plate in world.plates:
        _, elevation = plate.all_points_and_elevation()
        above = elevation[elevation > world.sea_level_m] - world.sea_level_m
        total_m3 += float(np.sum(above)) * area_m2
    return total_m3 / 1.0e9


def _plains_fraction_of_world(world: World) -> float | None:
    """Fraction of all elevation-line nodes (land + ocean, the same node cloud render_image's
    Elevation view classifies) whose *local relief* falls under render_image's own
    MOUNTAIN_RELIEF_THRESHOLD_M -- i.e. the exact "Plains & Plateaus" legend toggle's own
    definition, reused rather than reinvented so this stat means the same thing here as it does
    on screen. None for a degenerate empty-world edge case (never expected in practice)."""
    cloud = render_image._render_nodes(world)
    if cloud is None:
        return None
    all_points, all_elevation, _all_owner = cloud
    n = len(all_points)
    if n == 0:
        return None
    tree = node_sampling.neighborhood(world, all_points)
    codes = render_image._classify_terrain_relief(
        all_points, all_elevation, tree, world.sea_level_m, planet_radius_m=planet.radius_m(world),
    )
    return float(np.count_nonzero(codes == render_image._TERRAIN_PLAINS_PLATEAU)) / n


def compute_outcome_stats(world: World) -> dict:
    """The four outcome stats the sweep tracks, at one instant. `land_fraction` and
    `ice_cap_fraction` are both climate-grid-based (stats.compute_stats's own equirectangular
    resample, so they share a denominator with each other); `plains_fraction` is node-cloud-based
    (see `_plains_fraction_of_world`) since that's the only place the game already draws a
    mountain/plains distinction -- the two therefore aren't on quite the same underlying grid,
    same as the live app's own Stats panel vs. Elevation-view legend never are either."""
    snapshot = stats.compute_stats(world)
    land_fraction = snapshot["land_fraction"]
    if land_fraction is None:
        raise RuntimeError("the sweep's land and ice outcomes need a world that simulates climate (#1295)")
    # biomes.BIOME_NAMES holds display names ("Ice Cap"), not the Koppen letter code -- look the
    # key up via biomes.ICE_CAP rather than hardcoding "EF" (confirmed by hand this actually
    # matters: a first pass of this sweep silently read 0.0 for every one of 660 records because
    # of exactly this mismatch, even on a seed/checkpoint directly confirmed via
    # climate.compute_climate_cached to have hundreds of real Ice Cap cells).
    ice_share_of_land = snapshot["biome_land_fraction"].get(biomes.BIOME_NAMES[biomes.ICE_CAP], 0.0)
    return {
        "land_fraction": land_fraction,
        "ice_cap_fraction": land_fraction * ice_share_of_land,
        "plains_fraction": _plains_fraction_of_world(world),
        "land_volume_above_sea_km3": _land_volume_above_sea_km3(world),
        "land_volume_above_sea_nominal_km3": _land_volume_above_sea_nominal_km3(world),
        "plate_overlap_area_fraction": snapshot["plate_overlap_area_fraction"],
        "sea_level_m": world.sea_level_m,
        # Kept alongside for cross-checking the land-volume stat against the game's own
        # existing conservation-check metric (see stats.py's own module docstring, GitHub
        # issues #119/#120) -- not one of the four requested outcome stats itself.
        "total_continental_crust_volume_km3": snapshot["total_continental_crust_volume_km3"],
        "total_continental_crust_volume_dedup_km3": snapshot["total_continental_crust_volume_dedup_km3"],
    }


def run_one_job(
    param_name: str,
    multiplier: float,
    seed: int,
    node_density: float = NODE_DENSITY,
    checkpoint_years: tuple[int, ...] = CHECKPOINT_YEARS,
) -> list[dict]:
    """Runs one (parameter, multiplier-of-baseline, seed) job from a fresh `generate_world`
    out to `checkpoint_years`' last entry, returning one outcome-stats record per checkpoint.
    `param_name == BASELINE_PARAM` runs with every knob at its untouched default (multiplier is
    still recorded, always 1.0) -- see PARAM_SPECS/BASELINE_PARAM's own docstrings for why this
    is shared across every real parameter's own multiplier=1.0 point rather than re-run per
    parameter. `node_density`/`checkpoint_years` default to this module's own constants so old
    call sites are unaffected; a run at different values records them on every row (see
    run_sweep.py's own dedup key) so results at incompatible settings never silently average
    together in the same output file. Every row also records `"surface": "quad"`, which tells
    it apart from line-backed rows written before #251."""
    _apply_rotation_rate_overrides(BASELINE_AVG_RATE_CM_YR, BASELINE_MAX_RATE_CM_YR)

    value = None
    spec = None if param_name == BASELINE_PARAM else PARAM_SPECS[param_name]
    if spec is not None:
        value = spec.baseline * multiplier
        if spec.rotation_kind == "avg":
            _apply_rotation_rate_overrides(value, BASELINE_MAX_RATE_CM_YR)
        elif spec.rotation_kind == "max":
            _apply_rotation_rate_overrides(BASELINE_AVG_RATE_CM_YR, value)

    world = generate_world(seed=seed, node_density=node_density)

    if spec is not None and spec.world_field is not None:
        setattr(world, spec.world_field, value)

    records = []
    years_done = 0.0
    for checkpoint in checkpoint_years:
        while years_done < checkpoint:
            step = min(STEP_YEARS, checkpoint - years_done)
            step_world(world, years=step)
            years_done += step
        record = {
            "parameter": param_name,
            "multiplier": multiplier,
            "value": value,
            "seed": seed,
            "checkpoint_years": checkpoint,
            "node_density": node_density,
            "surface": "quad",
        }
        record.update(compute_outcome_stats(world))
        records.append(record)
    return records
