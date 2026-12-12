#!/usr/bin/env python3
"""Score #1107's saved rainfall arms with the #1192 present-day Köppen method.

    backend/.venv/bin/python bin/debug/issue1107_koppen_score.py \
        --save "$HOME/Documents/Mantle-Bloom Saves/earth-etopo2022.bloom" \
        --captures "$ISSUE1107_CAPTURE" \
        --koppen "$KOPPEN_TIF" --observed "$OBSERVED_NPZ" \
        --out analysis/issue1107/two-layer-longer-rainout-koppen.json \
        --arms production_baseline=cloud-fraction/production_baseline.npz \
              one_column_longer_rainout=longer-rainout/background_0.01.npz \
              resolved=two-layer-longer-rainout/resolved.npz \
              shallow=two-layer-longer-rainout/shallow.npz \
              fixed_resolved=two-layer-longer-rainout/fixed_resolved.npz \
              fixed_shallow=two-layer-longer-rainout/fixed_shallow.npz

This post-run diagnostic feeds each saved 1-degree rain map to the exact
"modelled temperature, modelled precipitation" classifier arm from #1192.
The two-layer captures store this annual remapped map as `rain`, alongside
seasonal per-layer fields; the scorer uses `rain` once rather than rebuilding
the annual field from seasonal arrays.
Temperature, observation grid, classifier and reference points remain fixed.
The scorer module is loaded from the merged #1192 commit to avoid duplicating
its scoring definitions. This is an exploratory secondary outcome, not a
preregistered gate. A fresh clone must have commit
`7ca1402e0f339c54c86984e0e35e918894f4ef5a` available locally for `git show`.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys
from types import ModuleType

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
KOPPEN_COMMIT = "7ca1402e0f339c54c86984e0e35e918894f4ef5a"
CLOUD_FRACTION_ARMS = ("production_baseline", "hard_control", "pdf_0.05", "pdf_0.1", "pdf_0.15")


def load_merged_scorer():
    source = subprocess.check_output(
        ["git", "show", f"{KOPPEN_COMMIT}:bin/debug/koppen_score.py"],
        cwd=ROOT, text=True,
    )
    module = ModuleType("koppen_score_issue1192")
    module.__file__ = str(ROOT / "bin/debug/koppen_score.py")
    exec(compile(source, module.__file__, "exec"), module.__dict__)
    return module


def parse_arm(spec: str, captures: Path) -> tuple[str, Path]:
    """Accept a capture stem or an explicit NAME=NPZ path relative to captures."""
    if "=" in spec:
        name, filename = spec.split("=", 1)
        if not name or not filename:
            raise ValueError(f"invalid arm specification: {spec!r}")
        path = Path(filename)
        return name, path if path.is_absolute() else captures / path
    return spec, captures / f"{spec}.npz"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    for name in ("save", "captures", "koppen", "observed", "out"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--arms", nargs="+", default=CLOUD_FRACTION_ARMS,
                        help="capture stems or NAME=NPZ paths relative to --captures, in output order")
    args = parser.parse_args()

    sys.path.insert(0, str(BACKEND))
    from app import persistence
    from app.hydroclimate import biomes, climate
    from PIL import Image

    scorer = load_merged_scorer()
    setattr(Image, "MAX_IMAGE_PIXELS", None)
    reference = np.asarray(Image.open(args.koppen))
    ref_lat = 90 - (np.arange(reference.shape[0]) + .5) * 180 / reference.shape[0]
    ref_lon = -180 + (np.arange(reference.shape[1]) + .5) * 360 / reference.shape[1]
    lat, lon = scorer.fibonacci_latlon(scorer.N_POINTS)
    truth = scorer.nearest(ref_lat, ref_lon, reference, lat, lon).astype(int)
    continent = scorer.continent_of(lat, lon)

    world = persistence.load_world_bytes(args.save.read_bytes())
    world.climate_cache = None
    climate.compute_climate_cached(world)
    cached = world.climate_cache
    observed = np.load(args.observed)
    o_lat, o_lon = observed["lat"], observed["lon"]
    mesh_lat, mesh_lon = np.meshgrid(o_lat, o_lon, indexing="ij")
    is_ocean = ~np.isfinite(observed["temperature_c"] + observed["precipitation_mm"])
    model_temp = scorer.nearest(cached.lat_deg, cached.lon_deg, cached.air_temperature_c, mesh_lat, mesh_lon)

    metric_names = ("exact", "major", "near")
    scores = {}
    for arm_spec in args.arms:
        arm, capture_path = parse_arm(arm_spec, args.captures)
        if arm in scores:
            raise ValueError(f"duplicate arm name: {arm}")
        with np.load(capture_path) as saved:
            if "rain" not in saved:
                raise ValueError(f"{capture_path} does not contain the annual remapped 'rain' field")
            candidate_rain = np.asarray(saved["rain"], dtype=float)
        if not np.isfinite(candidate_rain).all():
            raise ValueError(f"{capture_path} annual rain contains nonfinite values")
        if candidate_rain.shape != cached.air_temperature_c.shape:
            raise ValueError(
                f"{capture_path} rain shape {candidate_rain.shape} does not match model grid "
                f"{cached.air_temperature_c.shape}"
            )
        model_rain = scorer.nearest(cached.lat_deg, cached.lon_deg, candidate_rain, mesh_lat, mesh_lon)
        scored_cells = ~is_ocean
        if not np.isfinite(model_temp[scored_cells]).all():
            raise ValueError(f"{arm} has nonfinite sampled model temperature on scored land cells")
        if not np.isfinite(model_rain[scored_cells]).all():
            raise ValueError(f"{arm} has nonfinite sampled rainfall on scored land cells")
        safe_temp = np.where(is_ocean, 0.0, model_temp)
        safe_rain = np.where(is_ocean, 0.0, model_rain)
        ids = biomes.smooth_biome_field(
            safe_temp, safe_rain, np.zeros_like(model_rain),
            np.zeros_like(model_rain), is_ocean, 0.0,
            lat_deg=o_lat, axial_tilt_deg=world.axial_tilt_deg,
        )
        sampled = scorer.to_beck(
            scorer.nearest(o_lat, o_lon, ids, lat, lon), biomes.KOPPEN_CODES,
        )
        full_score = scorer.score(truth, sampled, continent)
        scores[arm] = {metric: full_score[metric] for metric in metric_names}

    published = json.loads(subprocess.check_output(
        ["git", "show", f"{KOPPEN_COMMIT}:analysis/issue1191/koppen.json"],
        cwd=ROOT, text=True,
    ))["classifier_on_1deg_fields"]["modelled_t_modelled_p"]

    result = {
        "method": "#1192 classifier_on_1deg_fields/modelled_t_modelled_p",
        "method_commit": KOPPEN_COMMIT,
        "save": args.save.name,
        "arms": scores,
        "published_1192_modelled_t_modelled_p": published,
    }
    if "production_baseline" in scores:
        result["production_baseline_vs_published_1192_percentage_points"] = {
            metric: 100 * (scores["production_baseline"][metric] - published[metric])
            for metric in metric_names
        }
    if tuple(args.arms) == CLOUD_FRACTION_ARMS:
        result["cloud_fraction_vs_hard_control_percentage_points"] = {
            arm: {metric: 100 * (scores[arm][metric] - scores["hard_control"][metric]) for metric in metric_names}
            for arm in CLOUD_FRACTION_ARMS[2:]
        }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
