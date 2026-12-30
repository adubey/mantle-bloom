#!/usr/bin/env python3
"""Pilot and build the "Where the water is" lesson's engine data (#1220).

Reads a saved world, changes only its sunlight, and for each scenario prints the five reservoirs'
stock, annual outward flow, residence time and suitability status, plus the convergence evidence
the lesson's fixed rules need (`backend/app/hydroclimate/reservoir_run.py`, `reservoirs.py`).

  backend/.venv/bin/python bin/debug/build_water_lesson.py \\
      --save "$HOME/Documents/Mantle-Bloom Saves/earth-etopo2022.bloom" \\
      --pilot --candidate 4 --years 1 --sensitivity-years 5 --max-passes 8 \\
      --out analysis/issue1220/pilot.json

  # the committed dataset (every stop in lesson_params.WATER_SUNLIGHT_STOPS), from a clean tree:
  backend/.venv/bin/python bin/debug/build_water_lesson.py --save "$SAVE" --build \\
      --out backend/app/data/water_lesson.json
  # rebuild and compare with the committed file (reproducibility only, not correctness):
  backend/.venv/bin/python bin/debug/build_water_lesson.py --save "$SAVE" --verify backend/app/data/water_lesson.json

Run one heavy job at a time after `python3 bin/compute_budget.py check --run sim`. The save is
resolved by the caller (`bin/b2_saves.py resolve`); its SHA-256 is recorded in the output.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict
import hashlib
import json
import math
from pathlib import Path
import resource
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app import lesson_dataset, lesson_params, lesson_water, lesson_water_map, persistence  # noqa: E402
from app.hydroclimate import reservoir_run as rr  # noqa: E402
from app.hydroclimate import reservoirs as rs  # noqa: E402

ROW_LABELS = {
    "atmosphere": "Atmosphere",
    "ocean": "Liquid ocean",
    "rivers": "Rivers",
    "lakes": "Lakes and lake ice",
    "ice": "Glaciers and ice sheets",
}
KM3 = 1.0e9
# Plan amendment v2.1: the guided experiment is visible when the ocean's displayed residence time
# changes by at least this share (fixed before the second pilot, #1220).
OCEAN_VISIBLE_CHANGE = 0.05


def _git_revision() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def _engine_dirty() -> bool:
    """True when backend code differs from the stamped revision, so the stamp would not reproduce it."""
    try:
        status = subprocess.run(
            ["git", "status", "--porcelain", "--", "backend", "bin"], cwd=ROOT, capture_output=True, text=True, check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        return True
    return bool(status.strip())


def _peak_rss_gb() -> float:
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / (1024 ** 3 if sys.platform == "darwin" else 1024 ** 2)


def _time_text(row: rr.Row) -> str:
    if row.status != rs.QUALIFIED or row.residence_years is None:
        return row.status.replace("_", " ")
    if row.residence_years < 1.0:
        return f"{row.residence_years * rs.DAYS_PER_YEAR:.2f} days"
    return f"{row.residence_years:,.1f} years"


def table(results: list[rr.ScenarioResult]) -> str:
    """The checkpoint table: stock, annual outflow and time or status per reservoir and scenario."""
    head = "| Reservoir | " + " | ".join(
        f"{r.change_pct:+g}% stock (km³) | outflow (km³/yr) | time or status" for r in results
    ) + " |"
    rule = "|---|" + "---:|---:|---|" * len(results)
    lines = [head, rule]
    for key, label in ROW_LABELS.items():
        cells = []
        for result in results:
            row = result.rows[key]
            stock = "-" if row.stock_m3 is None else f"{row.stock_m3 / KM3:,.4g}"
            flow = "-" if row.annual_outflow_m3 is None else f"{row.annual_outflow_m3 / KM3:,.4g}"
            cells += [stock, flow, _time_text(row)]
        lines.append(f"| {label} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def breakdown(result: rr.ScenarioResult) -> str:
    """Where each reservoir's water goes (km³/yr) and its longer-interval check, for the evidence."""
    lines = [f"{result.change_pct:+g}% sunlight (multiplier {result.solar_multiplier:.4f} from saved "
             f"{result.saved_solar_multiplier:.4f}; {result.interval_years:g}-year hydrology, "
             f"{result.longer_interval_years or 0:g}-year check)"]
    for key, label in ROW_LABELS.items():
        row = result.rows[key]
        parts = ", ".join(f"{name} {value / KM3:,.4g}" for name, value in row.components_m3_per_year.items())
        longer = "" if row.longer_residence_years is None else f"; longer-interval time {row.longer_residence_years:.4g} y"
        lines.append(f"  {label}: {parts}{longer}")
    return "\n".join(lines)


def _args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--save", type=Path, required=True, help="saved world (.bloom) to read")
    ap.add_argument("--earth-version", help="registered preparation, defaults to the water pin")
    ap.add_argument("--pilot", action="store_true", help="two scenarios: baseline and --candidate")
    ap.add_argument("--build", action="store_true", help="every prepared stop, written to --out as the lesson dataset")
    ap.add_argument("--verify", type=Path, help="rebuild with this dataset's recorded settings and compare")
    ap.add_argument("--control", default="sunlight", choices=["sunlight"])
    ap.add_argument("--planet", default=lesson_params.WATER_PLANET_DEFAULT, choices=lesson_params.WATER_PLANETS,
                    help="which prepared planet the save is (recorded in the dataset)")
    ap.add_argument("--candidate", type=float, default=4.0, help="percent change in sunlight")
    ap.add_argument("--years", type=float, default=1.0, help="hydrology interval, model years")
    ap.add_argument("--sensitivity-years", type=float, default=5.0, help="longer interval for the sensitivity check")
    ap.add_argument("--max-passes", type=int, default=rr.MAX_PASSES)
    ap.add_argument("--spinup-years", type=float, default=rr.DEFAULT_SPINUP_YEARS,
                    help="hydrology run before the measured interval, keeping its water state (0 = none)")
    ap.add_argument("--damping", type=float, default=rr.DEFAULT_DAMPING)
    ap.add_argument("--out", type=Path, help="write the evidence JSON here")
    args = ap.parse_args()
    if sum(bool(m) for m in (args.pilot, args.build, args.verify)) != 1:
        ap.error("give exactly one of --pilot, --build and --verify")
    if args.build and not args.out:
        ap.error("--build needs --out")
    if not rr.MIN_PASSES <= args.max_passes:
        ap.error(f"--max-passes must be at least {rr.MIN_PASSES} (two comparisons need three passes)")
    if not 0.0 <= args.damping < 1.0:
        ap.error("--damping must be in [0, 1)")
    if args.years <= 0 or args.sensitivity_years <= args.years or args.spinup_years < 0:
        ap.error("--years must be positive, --sensitivity-years longer than --years, --spinup-years not negative")
    return args


def run_stops(save_bytes: bytes, stops, settings: dict) -> list[rr.ScenarioResult]:
    """One converged scenario per sunlight change in `stops`, with the recorded `settings`."""
    results: list[rr.ScenarioResult] = []
    for change in stops:
        begin = time.time()
        result = rr.run_scenario(
            save_bytes, float(change), years=settings["years"], longer_years=settings["sensitivity_years"],
            max_passes=settings["max_passes"], damping=settings["damping"], spinup_years=settings["spinup_years"],
            log=lambda message, change=change: print(f"[{change:+g}%] {message}", flush=True),
        )
        print(f"[{change:+g}%] converged={result.converged} passes={len(result.passes)} "
              f"in {time.time() - begin:.0f}s, peak RSS so far {_peak_rss_gb():.2f} GB", flush=True)
        results.append(result)
    return results


def _settings(args: argparse.Namespace) -> dict:
    return {"years": args.years, "sensitivity_years": args.sensitivity_years, "max_passes": args.max_passes,
            "damping": args.damping, "spinup_years": args.spinup_years}


def ocean_guided_verdict(base: rr.Row, changed: rr.Row, settled: bool) -> tuple[bool, str]:
    """Plan amendment v2.1: the guided prediction is visible when the ocean's displayed residence time
    moves by at least `OCEAN_VISIBLE_CHANGE` and the row is qualified at both settings."""
    if base.residence_years and changed.residence_years:
        shown0, shown1 = round(base.residence_years), round(changed.residence_years)
        change = (shown1 - shown0) / shown0
        passed = settled and abs(change) >= OCEAN_VISIBLE_CHANGE and base.status == changed.status == rs.QUALIFIED
        return passed, (f"ocean {shown0} -> {shown1} years displayed ({change:+.1%}); guided-target rule "
                        f"|change| >= {OCEAN_VISIBLE_CHANGE:.0%} and qualified at both settings: "
                        + ("PASS" if passed else "FAIL" + ("" if settled else " (not converged)")))
    return False, (f"ocean row not qualified at both settings ({base.status}, {changed.status}); "
                   "guided-target rule: FAIL")


def compact_row(row: rr.Row) -> dict:
    """What the lesson serves for one reservoir: the unrounded numbers, their status and why, without
    the per-pass evidence (that stays in the analysis directory)."""
    return {
        "key": row.key, "stock_m3": row.stock_m3, "annual_outflow_m3": row.annual_outflow_m3,
        "components_m3_per_year": row.components_m3_per_year, "status": row.status, "reason": row.reason,
        "residence_years": row.residence_years, "longer_residence_years": row.longer_residence_years,
        "storage_change_fraction": row.storage_change_fraction, "interval_years": row.interval_years,
        "notes": row.notes,
    }


def build_map(save_bytes: bytes, results: list[rr.ScenarioResult]) -> dict:
    """The planet's map: the settled world's lakes, ice, raster and largest rivers, and each river's mouth discharge
    at every stop (read at the mouth nodes of the baseline world's rivers)."""
    shared, mouths = lesson_water_map.build_shared_map(persistence.load_world_bytes(save_bytes))
    flows = {}
    for result in results:
        if result.river_discharge_m3_s is None:
            raise ValueError(f"the scenario at {result.change_pct:+g}% returned no river discharge")
        flows[str(int(result.change_pct))] = lesson_water_map.river_flows(result.river_discharge_m3_s, mouths)
    return {**shared, "river_flow_m3_s": flows}


def build_dataset(
    results: list[rr.ScenarioResult], save_name: str, sha: str, settings: dict, planet: str, map_data: dict,
) -> dict:
    """The committed dataset: every stop's rows plus the provenance and fingerprints that make it checkable."""
    control = {
        "id": "sunlight", "unit": "percent change in the sun's strength", "allowed": list(lesson_params.WATER_SUNLIGHT_STOPS),
        "default": lesson_params.WATER_SUNLIGHT_BASELINE, "guided_target": lesson_params.WATER_SUNLIGHT_GUIDED,
    }
    dataset = {
        "id": "water-sunlight",
        "planet": planet,
        "schema_version": lesson_water.SCHEMA_VERSION,
        "engine_revision": _git_revision(),
        "source": {"save_name": save_name, "sha256": sha},
        "settings": settings,
        "control": control,
        "interval": {
            "hydrology_years": settings["years"], "spinup_years": settings["spinup_years"],
            "longer_years": settings["sensitivity_years"],
            "atmosphere": "ratio of the seasonal means of stored vapour and cloud water to precipitation",
            "ocean": "volume held fixed at the saved world's; outflow is evaporation from the connected ocean",
        },
        "map": map_data,
        "scenarios": {
            str(int(r.change_pct)): {
                "change_pct": r.change_pct, "solar_multiplier": r.solar_multiplier, "converged": r.converged,
                "passes": len(r.passes), "final_rain_l1_change": r.passes[-1].rain_l1_change,
                "provenance": r.provenance, "rows": {k: compact_row(row) for k, row in r.rows.items()},
            }
            for r in results
        },
    }
    dataset["prepared"] = {"date": time.strftime("%Y-%m-%d", time.gmtime())}
    dataset["fingerprints"] = {
        "engine_input": lesson_water.engine_input_fingerprint(ROOT),
        "content": lesson_water.content_fingerprint(dataset),
    }
    return dataset


def _differences(left, right, path: str = "", rel_tol: float = 1e-9) -> list[str]:
    """Where two JSON values differ, numbers compared to `rel_tol` (the same code on another machine can
    differ in the last digits)."""
    if isinstance(left, dict) and isinstance(right, dict):
        out = [f"{path}/{k}: only on one side" for k in set(left) ^ set(right)]
        for key in left.keys() & right.keys():
            out += _differences(left[key], right[key], f"{path}/{key}", rel_tol)
        return out
    if isinstance(left, bool) or isinstance(right, bool) or left is None or right is None:
        return [] if type(left) is type(right) and left == right else [f"{path}: {left!r} != {right!r}"]
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return [] if math.isclose(left, right, rel_tol=rel_tol) else [f"{path}: {left} != {right}"]
    return [] if left == right else [f"{path}: {left!r} != {right!r}"]


def verify(path: Path, save_bytes: bytes, sha: str) -> int:
    """Rebuild with the committed dataset's recorded settings and compare its numbers and provenance.
    This establishes reproducibility only; the ledger reconstructions and parity tests establish correctness."""
    committed = lesson_water.load(path)
    if committed["source"]["sha256"] != sha:
        print(f"FAIL: the save's SHA-256 {sha} is not the recorded {committed['source']['sha256']}")
        return 1
    results = run_stops(save_bytes, committed["control"]["allowed"], committed["settings"])
    rebuilt = build_dataset(
        results, committed["source"]["save_name"], sha, committed["settings"], committed["planet"], build_map(save_bytes, results),
    )
    if committed["planet"] == "earth":
        _bind_earth(rebuilt, committed["source"]["earth_version"])
    # Require the same valid, finite output as --build before certifying reuse (#1335).
    try:
        lesson_water.validate(rebuilt)
        json.dumps(rebuilt, default=float, allow_nan=False)
    except (lesson_water.WaterDataUnavailable, ValueError) as error:
        print(f"FAIL: invalid rebuilt dataset: {error}")
        return 1
    volatile = ("prepared", "fingerprints", "engine_revision")
    differences = _differences({k: v for k, v in committed.items() if k not in volatile},
                               {k: v for k, v in rebuilt.items() if k not in volatile})
    same_engine = lesson_dataset.is_current(committed, rebuilt["fingerprints"]["engine_input"])
    print(f"engine inputs {'match' if same_engine else 'DIFFER from'} the committed fingerprint")
    if not same_engine and not differences:
        print("NOTE: outputs match. Use bin/debug/verify_lesson_data.py --record to record verification.")
    for line in sorted(differences)[:40]:
        print("DIFF", line)
    print("reproduced" if not differences else f"FAIL: {len(differences)} differences")
    return 0 if not differences else 1


def _bind_earth(dataset, version):
    import lesson_earth_inputs as earth

    pins, versions = earth.registry()
    selected = version or pins["earth"]
    source = earth.provenance(selected, versions[selected])
    if dataset["source"]["sha256"] != source["sha256"]:
        raise ValueError("wrong settled Earth for the selected preparation")
    dataset["source"] = source
    dataset["fingerprints"]["content"] = lesson_water.content_fingerprint(dataset)


def build(args: argparse.Namespace, save_bytes: bytes, sha: str) -> int:
    if _engine_dirty():
        print("FAIL: backend/ or bin/ has uncommitted changes, so the stamped revision would not reproduce the numbers")
        return 1
    settings = _settings(args)
    results = run_stops(save_bytes, lesson_params.WATER_SUNLIGHT_STOPS, settings)
    print()
    print(table(results))
    by_stop = {int(r.change_pct): r for r in results}
    passed, line = ocean_guided_verdict(
        by_stop[lesson_params.WATER_SUNLIGHT_BASELINE].rows["ocean"],
        by_stop[lesson_params.WATER_SUNLIGHT_GUIDED].rows["ocean"], all(r.converged for r in results),
    )
    print(line)
    if not passed or not all(r.converged for r in results):
        print("FAIL: not writing a dataset that does not meet the fixed rules")
        return 1
    map_data = build_map(save_bytes, results)
    baseline_rows = {key: compact_row(row) for key, row in by_stop[lesson_params.WATER_SUNLIGHT_BASELINE].rows.items()}
    problems = lesson_water_map.reconcile(map_data, baseline_rows)
    if problems:
        print("FAIL: " + "; ".join(problems))
        return 1
    dataset = build_dataset(results, args.save.name, sha, settings, args.planet, map_data)
    if args.planet == "earth":
        _bind_earth(dataset, args.earth_version)
    lesson_water.validate(dataset)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(dataset, indent=1, sort_keys=True, default=float, allow_nan=False) + "\n")
    print(f"wrote {args.out} ({args.out.stat().st_size / 1024:.1f} KiB), peak RSS {_peak_rss_gb():.2f} GB")
    return 0


def main() -> int:
    args = _args()
    save_bytes = args.save.read_bytes()
    sha = hashlib.sha256(save_bytes).hexdigest()
    print(f"save {args.save.name} sha256 {sha} ({len(save_bytes) / 1e6:.1f} MB)", flush=True)
    if args.verify:
        return verify(args.verify, save_bytes, sha)
    if args.build:
        if args.planet == "earth":
            import lesson_earth_inputs as earth

            pins, versions = earth.registry()
            if sha != versions[args.earth_version or pins["earth"]]["settled"]["sha256"]:
                raise ValueError("wrong settled Earth for the selected preparation")
        return build(args, save_bytes, sha)
    started = time.time()
    results = run_stops(save_bytes, (0.0, args.candidate), _settings(args))
    print()
    print(table(results))
    print()
    print("\n".join(breakdown(r) for r in results))
    base, changed = results
    air0, air1 = (r.rows["atmosphere"].residence_years for r in (base, changed))
    if air0 is not None and air1 is not None:
        a0, a1 = air0 * rs.DAYS_PER_YEAR, air1 * rs.DAYS_PER_YEAR
        print(f"\natmosphere {a0:.3f} -> {a1:.3f} model days; displayed difference {round(a1, 1) - round(a0, 1):+.1f} days "
              "(reported, not the guided target after the v2.1 amendment)")
    print(ocean_guided_verdict(base.rows["ocean"], changed.rows["ocean"], all(r.converged for r in results))[1])
    if args.out:
        payload = {
            "save": {"name": args.save.name, "sha256": sha},
            "engine_revision": _git_revision(),
            "engine_dirty": _engine_dirty(),
            "settings": {"years": args.years, "sensitivity_years": args.sensitivity_years,
                         "max_passes": args.max_passes, "damping": args.damping, "spinup_years": args.spinup_years,
                         "candidate_pct": args.candidate},
            "peak_rss_gb": _peak_rss_gb(),
            "seconds": time.time() - started,
            "scenarios": [{k: v for k, v in asdict(r).items() if k != "river_discharge_m3_s"} for r in results],
        }
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(payload, indent=1, default=float))
        print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
