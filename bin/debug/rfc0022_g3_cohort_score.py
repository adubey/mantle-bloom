#!/usr/bin/env python3
"""Score an RFC 0022 G3 held-out cohort from rfc0022_g3_worlds.py output.

Usage:
  backend/.venv/bin/python bin/debug/rfc0022_g3_cohort_score.py \
    heldout-worlds.json [heldout-extension.json ...] --out cohort-score.json

Applies the G3 cohort rules in RFC 0022 (#1093) as written before the seeds are drawn:
- Rain shadow: for each wet-windward land-on-both-sides elevation band, a world with
  no transects is N/A. A band is supported with >= 30 transects across >= 3 worlds. The
  gate uses the equal-world mean windward-wetter fraction and the median of per-world
  raw and terrain-added median contrasts (primary 75% / +150 mm/yr; fallback 65% / +100).
  Both bands must be supported and pass.
- Open-ocean equatorial/subtropical ratio >= 1.8, deep-interior ratio <= 0.45 (fallback
  0.55) and the dynamic range hold on every scored world.
- Warm-western minus cold-eastern coastal rain: equal-world mean over scored worlds > 0.
- Polar land: equal-world mean of per-world polar-land means in 20-250 mm/yr; per-world
  values are diagnostics (2026-11-30 revision).
- Water ledger, positivity and rain transfers from the harness checks.
Runtime is reported, not gated here: it must be read against the reference host.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import statistics

BANDS = ("above_2000_m", "at_or_below_2000_m")


def _mean(values):
    values = [v for v in values if v is not None]
    return statistics.fmean(values) if values else None


def _shadow_band(worlds, band):
    rows = [w["metrics"]["rain_shadow_categories"]["land_wet_windward"][band] for w in worlds]
    rows = [r for r in rows if r["transects"]]
    out = {"transects": sum(r["transects"] for r in rows), "worlds": len(rows)}
    out["supported"] = out["transects"] >= 30 and out["worlds"] >= 3
    if not rows:
        return {**out, "primary": False, "fallback": False}
    fraction = statistics.fmean(r["windward_wetter_fraction"] for r in rows)
    raw = statistics.median(r["raw_contrast_median_mm_yr"] for r in rows)
    added = statistics.median(r["terrain_added_contrast_median_mm_yr"] for r in rows)
    out.update(mean_world_wet_fraction=fraction, median_world_raw_mm_yr=raw, median_world_terrain_added_mm_yr=added,
               primary=out["supported"] and fraction >= 0.75 and raw > 150 and added > 150,
               fallback=out["supported"] and fraction >= 0.65 and raw > 100 and added > 100)
    return out


def _all_scored(worlds, key):
    values = [w["fidelity_checks"][key] for w in worlds if w["fidelity_checks"][key] is not None]
    return {"pass": values.count(True), "scored": len(values), "ok": bool(values) and all(values)}


def score_density(worlds):
    shadow = {band: _shadow_band(worlds, band) for band in BANDS}
    current = _mean(w["fidelity_checks"]["western_minus_eastern_mm_yr"] for w in worlds)
    polar_values = [w["metrics"]["region_mean_mm_yr"]["polar_land"] for w in worlds]
    polar = _mean(polar_values)
    items = {
        "rain_shadow_primary": all(b["primary"] for b in shadow.values()),
        "rain_shadow_fallback": all(b["fallback"] for b in shadow.values()),
        "equatorial_subtropical": _all_scored(worlds, "equatorial_subtropical")["ok"],
        "current_contrast": current is not None and current > 0,
        "interior_primary": _all_scored(worlds, "interior_primary")["ok"],
        "polar_cohort_mean": polar is not None and 20 <= polar <= 250,
        "dynamic_range": _all_scored(worlds, "dynamic_range")["ok"],
    }
    return {"worlds": len(worlds), "items": items, "rain_shadow_bands": shadow,
            "current_contrast_equal_world_mean_mm_yr": current,
            "current_contrast_positive_worlds": sum((w["fidelity_checks"]["western_minus_eastern_mm_yr"] or 0) > 0
                                                    for w in worlds),
            "polar_cohort_mean_mm_yr": polar,
            "polar_per_world_mm_yr": {str(w["seed"]): v for w, v in zip(worlds, polar_values, strict=True)},
            "coverage": {k: _all_scored(worlds, k) for k in ("equatorial_subtropical", "interior_primary",
                                                             "interior_fallback", "dynamic_range")},
            "max_d4_runtime_s": max((w["mvp"]["runtime_max_s"] for w in worlds), default=None)}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("inputs", nargs="+", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    runs = [json.loads(path.read_text()) for path in args.inputs]
    worlds = [w for run in runs for w in run["worlds"]]
    checks = {k: all(run["checks"][k] for run in runs) for k in ("water_ledger", "positivity", "rain_transfers")}
    densities = {str(d): score_density([w for w in worlds if w["density"] == d]) for d in (1, 4)}
    passed = all(checks.values()) and all(
        all(v for k, v in s["items"].items() if k != "rain_shadow_fallback") for s in densities.values())
    output = {"seeds": sorted({w["seed"] for w in worlds}), "inputs": [p.name for p in args.inputs],
              "checks": checks, "densities": densities, "g3_pass_excluding_runtime": passed}
    args.out.write_text(json.dumps(output, indent=2, allow_nan=False) + "\n")
    print(json.dumps({"g3_pass_excluding_runtime": passed, "checks": checks,
                      **{d: s["items"] for d, s in densities.items()}}, indent=2))


if __name__ == "__main__":
    main()
