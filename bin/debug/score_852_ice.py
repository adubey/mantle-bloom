"""Score #852 raw captures after verify_852_ice.py has completed.

Usage: backend/.venv/bin/python bin/debug/score_852_ice.py <capture-dir> > analysis/issue852/results.json
Use 910/, 997/ and checks/ under <capture-dir> as the respective verification output directories.
For the fix, pass <capture-dir>/fix --parity with baseline/ and candidate/ each containing 910/ and 997/.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path

import numpy as np

ARMS = ("warm", "production", "d2", "max", "1", "100", "250", "250000", "1000000")


def relative(a, b):
    return abs(a - b) / max(abs(a), abs(b), 1.)


def measure(step):
    led = step["ledger"]
    err = abs(step["residual_m3"])
    close, acc = led["closing_m3"], led["accumulation_m3"]
    unsigned = sum(abs(v) for k, v in led.items() if k not in ("snow_melted_m3", "capped_nodes"))
    limits = [0.001 * x if x else 1e-10 * max(1., unsigned) for x in (close, acc)]
    checks = [*led.values(), *step.get("frozen", {}).values(), step["min_depth_m"], step["min_flux"]]
    holds = step["holds"]
    checks.extend(h["min_field"] for h in holds)
    if not all(math.isfinite(x) and x >= 0 for x in checks):
        raise ValueError("negative or nonfinite stock or flux in ice capture")
    mismatch = max((relative(*pair) for h in holds for pair in h["fields_m3"].values()), default=0.)
    return dict(
        passed=err < min(limits), gate_fraction=err / min(limits),
        residual_m3=step["residual_m3"], rel_close=err / close if close else None,
        rel_acc=err / acc if acc else None, closing_km3=close / 1e9, accumulation_km3=acc / 1e9,
        depth_error=relative(step["integrated_m3"], close), held_field_error=mismatch,
        nonnegative=True, fields_checked=step.get("fields_checked", False),
        sea_m=step["sea_m"], wall_s=step["wall_s"], nodes=step["nodes"],
        substeps=step["substeps"], held_yr=step["held_years"], settled=step["settled"],
        holds=[{k: v for k, v in h.items() if k != "fields_m3"} for h in holds],
    )


def compare_fields(root):
    with np.load(root / "production.npz") as prod, np.load(root / "d2.npz") as d2:
        area = d2["areas"]
        np.testing.assert_array_equal(area, prod["areas"])
        return float(abs(prod["depth"] - d2["depth"]) @ area / (d2["depth"] @ area))


def score_save(root):
    warmed = hashlib.sha256((root / "warm.bloom").read_bytes()).hexdigest()
    results = {}
    for name in ARMS:
        data = json.loads((root / (name + ".json")).read_text())
        assert data["arm"] == name
        assert data["wind"] == "diagnostic" and data["ice_age_period"] == 0 and data["interval"] == 250
        assert data["mode"] == ("max" if name == "max" else "resolve")
        assert data["preset"] == ("d2" if name == "d2" else "approx-pred-tight")
        assert name == "warm" or data["sha256"] == warmed
        expected = {"warm": [1/365.25]*10, "production": [100000]*3, "d2": [100000], "max": [100000]}
        assert [s["years"] for s in data["steps"]] == (expected[name] if name in expected else [int(name)])
        for step in data["steps"]:
            assert math.isclose(step["held_years"], sum(h["held_years"] for h in step["holds"]), abs_tol=1e-6)
        results[name] = dict(peak_gb=data["peak_gb"], steps=[measure(s) for s in data["steps"]])
    return dict(warm_sha256=warmed, first_depth_l1=compare_fields(root), arms=results)


def parity_record(path, seed):
    data = json.loads((path / "parity.json").read_text())
    assert data["arm"] == "parity" and data["seed"] == seed
    assert data["mode"] == "resolve" and data["preset"] == "approx-pred-tight"
    assert data["wind"] == "diagnostic" and data["ice_age_period"] == 0 and data["interval"] == 250
    step, = data["steps"]
    assert step["years"] == 100000 and measure(step)["passed"]
    with np.load(path / "parity.npz") as arrays:
        hashes = {k + "_sha256": hashlib.sha256(arrays[k].tobytes()).hexdigest() for k in ("depth", "areas")}
    return dict(warm_sha256=data["sha256"], peak_gb=data["peak_gb"], **hashes, **step)


def compare_parity(root, seed):
    pair = {arm: parity_record(root / arm / str(seed)[:3], seed) for arm in ("baseline", "candidate")}
    for key, value in pair["baseline"].items():
        if key not in ("wall_s", "peak_gb"):
            assert pair["candidate"][key] == value, (seed, key)
    return pair


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--parity", action="store_true")
    args = parser.parse_args()
    if args.parity:
        scores = {seed: compare_parity(args.root, seed) for seed in (997271774, 910211954)}
    else:
        scores = {name: score_save(args.root / name) for name in ("910", "997")}
        scores["controls"] = json.loads((args.root / "checks/edge.json").read_text())["steps"]
    print(json.dumps(scores, indent=1, allow_nan=False))


if __name__ == "__main__":
    main()
