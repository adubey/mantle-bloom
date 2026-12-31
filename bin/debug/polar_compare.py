"""Cross-arm checks and fixed-mask scorecards for #1485.

    PYTHONPATH=backend backend/.venv/bin/python bin/debug/polar_compare.py <data-dir> <output-dir>
"""
import json
from pathlib import Path
import sys

import numpy as np

from probe_polar_ice import (
    erosion, eustasy, geometry, hydrology, ice_sheet, persistence, plates, regions, sea_totals,
    sea_ice, sha256_file,
)


def remaining(lat, lon, covered, area):
    """Broad geographic groups. Leave mismatches along RGI boundaries explicit."""
    other = regions(lat, lon)["other"]
    americas = (lon < -30) & (lon >= -170)
    north_america = americas & (lat >= 30)
    high_asia = (lon >= 65) & (lon < 110) & (lat >= 25) & (lat < 50)
    south = lat < -25
    rest = ~(north_america | high_asia | south)
    return {k: float(area[m & other] @ covered[m & other] / 1e6) for k, m in
            (("north_america", north_america), ("high_asia", high_asia), ("south", south), ("rest", rest))}


def common(lat, mask, fraction, perennial):
    state = sea_ice.SeaIce(lat, perennial, (fraction > 0) & ~perennial, fraction, fraction)
    return sea_totals(lat, mask, state)


def checkpoint(data, folders, label):
    pair = {}
    regional = {}
    for arm, folder in folders.items():
        with np.load(folder / f"{label}-sea.npz") as sea:
            pair[arm] = {k: sea[k] for k in ("shared", "shared_fraction", "shared_perennial")}
        with np.load(folder / f"{label}-land.npz") as land:
            if arm == "control":
                reference = {k: land[k] for k in ("lat", "lon", "elevation", "area")}
            else:
                for k, values in reference.items():
                    np.testing.assert_array_equal(values, land[k])
            regional[arm] = remaining(land["lat"], land["lon"], land["covered"], land["area"])
    shared = pair["control"]["shared"] & pair["fix"]["shared"]
    with np.load(data / "sea.npz") as obs:
        lat = obs["lat"]
        results = {k: common(lat, shared, v["shared_fraction"], v["shared_perennial"]) for k, v in pair.items()}
        for k in ("unfilled", "fraction"):
            results[k] = common(lat, shared, obs[k], obs[k] == 1)
    return dict(shared=results, other_km2=regional)


def marine_exposure(saved):
    """Distinguish the sampled bed-air field from the effective marine melt proxy."""
    world = persistence.load_world_bytes(saved.read_bytes())
    h = world.hydrology_cache
    eustasy._update_hydrology_ocean_mask(world, h, eustasy.trapped_water_volume_m3(world))
    elevation, area = eustasy.hypsometry(world)
    bed = elevation - plates.collect_all_ice_load_deflection(world.plates)
    node = erosion.sample_climate_at_nodes(world, world.climate_cache, h.points, elevation)
    level = world.sea_level_m
    shelf = level - bed <= ice_sheet.MAX_GROUNDING_WATER_DEPTH_M
    grounded = ice_sheet.is_grounded(h.glacier_depth, bed, level, h.is_ocean)
    marine = grounded & h.is_ocean & shelf
    neighbors = h.neighbor_idx
    interior = ~np.any((h.is_ocean & ~marine)[neighbors], axis=1)
    air = hydrology._glacier_air_at_opening(
        node.temperature_c, node.glacier_temperature_c, h.glacier_depth, bed, level, h.is_ocean, neighbors,
        node.ocean_temperature_c,
    )
    result = {}
    for name, region in regions(*np.degrees(geometry.xyz_to_latlon(h.points))).items():
        for group, select in (("front", ~interior), ("interior", interior)):
            m = marine & select & region
            if m.any():
                result[name + "_" + group] = {
                    "km2": area[m].sum() / 1e6,
                    "water_minus_air_c": np.average((node.ocean_temperature_c - node.glacier_temperature_c)[m], weights=area[m]),
                    "applied_minus_air_c": np.average((air - node.glacier_temperature_c)[m], weights=area[m]),
                }
    return result


def check_pairing(data, path, build):
    for name, digest in build["references"].items():
        if sha256_file(data / name) != digest:
            raise ValueError(f"changed reference {name}")
    if sha256_file(path / "start.bloom") != build["sha256"]:
        raise ValueError("changed start save")
    for dt in (100, 250):
        run = json.loads((path / str(dt) / "summary.json").read_text())
        if run["interval"] != dt or run["start_sha256"] != build["sha256"]:
            raise ValueError("mismatched interval or save")
        for key in ("inputs", "references", "probe", "commit", "rust"):
            if run[key] != build[key]:
                raise ValueError(f"changed {key}")
        points = run["checkpoints"]
        if points["later"]["year"] != points["settled"]["year"] + 1000:
            raise ValueError("incomplete follow-up")


def compare(data, out):
    arms = ("control", "fix")
    control, fix = [json.loads((out / arm / "build.json").read_text()) for arm in arms]
    for key in ("inputs", "references", "probe"):
        if control[key] != fix[key]:
            raise ValueError(f"mismatched {key}")
    for arm, build in zip(arms, (control, fix)):
        check_pairing(data, out / arm, build)
    rgi = control["reference"]["rgi_km2"]
    targets = {"north_america": ["01", "02", "03", "04"], "high_asia": ["13", "14", "15"], "south": ["17", "18"]}
    targets["rest"] = sorted(set(rgi).difference(*targets.values()))
    result = {"rgi_km2": {name: sum(rgi[k] for k in keys) for name, keys in targets.items()}}
    result["opening_marine"] = marine_exposure(out / "fix/start.bloom")
    for dt in ("100", "250"):
        folders = {arm: out / arm / dt for arm in arms}
        result[dt] = {k: checkpoint(data, folders, k) for k in ("start", "first", "settled", "later")}
        result[dt]["settled_marine"] = marine_exposure(folders["fix"] / "settled.bloom")
    return result


if __name__ == "__main__":
    print(json.dumps(compare(Path(sys.argv[1]), Path(sys.argv[2])), indent=2))
