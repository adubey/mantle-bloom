#!/usr/bin/env python3
"""Time a synthetic RFC 0022 climate pipeline at density 4 (#1088).

Usage: backend/.venv/bin/python bin/debug/rfc0022_runtime.py --out analysis/issue1088/runtime.json
Static geometry and remap weights are built once. All dynamic stages are timed.
Use rfc0022_mvp.py for the selected combination of both fallbacks.
S1, coarse S2a and the S2b solstice blend use the provisional transport stencil unless --dual is passed.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import statistics
import sys
import time

import mantle_bloom_rust as rust
import numpy as np
from scipy.sparse import coo_matrix, vstack
from scipy.special import i0

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from app.healpix_faces import build_transport_faces, prepare_face_wind  # noqa: E402
from app.healpix_grid import build  # noqa: E402
from app.hydroclimate import climate, fluid_dynamics_healpix as fluid  # noqa: E402
from app.hydroclimate.lfpm import solve_lfpm, solve_lfpm_rates  # noqa: E402

from rfc0022_dual_transport import prepare as prepare_dual  # noqa: E402
from rfc0022_limited_steady import Limiter, solve_limited  # noqa: E402
from rfc0022_local_fallback import prepare_local, solve_local  # noqa: E402


SOLSTICES = (-0.409, 0.409)
CARDINAL_SEASONS = (SOLSTICES[0], 0.0, SOLSTICES[1], 0.0)
MVP_MODES = ("MVP", "MVP4")


def geographic_basis(xyz, lon):
    east = np.stack((-np.sin(lon), np.cos(lon), np.zeros_like(lon)), axis=-1)
    return east, np.cross(xyz, east)


def area_remap(hp, shape, samples=16):
    """Approximate overlaps by equal-area sampling, then close source columns."""
    rows, cols = shape
    sine_edges = np.sin(np.linspace(np.pi / 2, -np.pi / 2, rows + 1))
    delta = sine_edges[:-1] - sine_edges[1:]
    target_fraction = np.repeat(delta / (2 * cols), cols)
    offsets = (np.arange(samples) + 0.5) / samples
    slabs = []
    for start in range(0, rows, 16):
        end = min(start + 16, rows)
        slabs.append(overlap_slab(hp, cols, sine_edges[start:end], delta[start:end], offsets))
    overlaps = vstack(slabs, format="csr")
    shares = np.asarray(overlaps.sum(axis=0)).ravel()
    if np.any(shares == 0.0):
        raise ValueError("Increase overlap sampling so every HEALPix cell is covered")
    overlaps.data /= shares[overlaps.indices] * hp.npix
    return overlaps, target_fraction


def overlap_slab(hp, width, sine_top, delta, offsets):
    rows = len(delta)
    targets = np.arange(rows * width)
    longitude_subpoints = -np.pi + (np.arange(width)[:, None] + offsets) * (2 * np.pi / width)
    latitude_subpoints = np.arcsin(sine_top[:, None] - delta[:, None] * offsets)
    samples = len(offsets)
    # Use a Cartesian product within each slab. Small slabs bound the temporary
    # coordinate arrays while each output row keeps all of its samples.
    lat = np.broadcast_to(latitude_subpoints[:, None, :, None], (rows, width, samples, samples))
    lon = np.broadcast_to(longitude_subpoints[None, :, None, :], lat.shape)
    source = hp.ang2pix(lon.ravel(), lat.ravel())
    weights = np.repeat(delta / (2 * width * samples**2), width * samples**2)
    return coo_matrix((weights, (np.repeat(targets, samples**2), source)),
                      shape=(len(targets), hp.npix)).tocsr()


def geog(xyz):
    x, y, z = np.moveaxis(xyz, -1, 0)
    land = np.exp((x - 1.0) / 0.35) > 0.35
    terrain = np.where(land, 3000.0 * np.exp((x - 1.0) / 0.10), 0.0)
    baseline = 28 - 53 * z**2 + 3 * y
    return land, terrain, baseline


def wind_inputs(hp, static):
    terrain, rotation, terrain_gradient = static
    x = np.ascontiguousarray(hp.world_xyz[:, 0])
    z = np.ascontiguousarray(hp.world_xyz[:, 2])
    land = geog(hp.world_xyz)[0]
    zonal = np.exp(-1.0 / 0.35) * i0(np.sqrt(np.maximum(1 - z*z, 0.0)) / 0.35)
    thermal = z * (np.exp((x - 1.0) / 0.35) - zonal)
    cd = (0.4 / np.log(10.0 / np.where(land, 0.03, 0.0002))) ** 2
    alat = np.abs(np.degrees(hp.lat_rad))
    eddy = 1.5 + 3.5*np.exp(-0.5*((alat-52.0)/14.0)**2) + 4*np.exp(-0.5*((alat-85.0)/13.0)**2)
    return thermal, z, cd, *rotation, eddy, terrain, *terrain_gradient


def winds(hp, inputs, declinations, executor):
    thermal, z, cd, rc, rs, eddy, terrain, tx, ty = inputs

    def wind(declination):
        p = rust.healpix_probe_pressure(thermal, z, declination)
        gx, gy = (np.ascontiguousarray(out) for out in fluid.gradient(p, hp))
        return rust.healpix_probe_balance(gx, gy, z, cd, rc, rs, eddy, terrain, tx, ty)[:3]

    return list(executor.map(wind, declinations))


def remap_winds(snapshots, basis, target_indices, target_basis, shape):
    average = np.mean(np.asarray([season[:2] for season in snapshots]), axis=0)
    vector = average[0, :, None] * basis[0] + average[1, :, None] * basis[1]
    return tuple(np.einsum("ij,ij->i", vector[target_indices], b).reshape(shape) for b in target_basis)


def moisture_inputs(hp, sst, declinations, fine_winds, fine_hp):
    land, terrain, _ = geog(hp.world_xyz)
    z = hp.world_xyz[:, 2]
    beta = np.maximum(1.0, 30 * np.exp(-terrain / 2200))
    # Coarse S2a obtains speeds from the four children but projects the averaged
    # Cartesian wind in each parent basis, so tangent directions stay meaningful.
    east, north = geographic_basis(hp.world_xyz, hp.lon_rad)
    fine_east, fine_north = geographic_basis(fine_hp.world_xyz, fine_hp.lon_rad)
    seasons = []
    for dec, (u, v, eff) in zip(declinations, fine_winds, strict=True):
        if hp.nside != fine_hp.nside:
            vector = (u[:, None] * fine_east + v[:, None] * fine_north).reshape(-1, 4, 3).mean(axis=1)
            u, v = np.sum(vector * east, axis=1), np.sum(vector * north, axis=1)
            eff = eff.reshape(-1, 4).mean(axis=1)
        temp = sst + 8.0 * np.sin(dec) * z
        saturation = saturation_column(temp)
        evap_rate = np.where(land, 0.0, 1.3e-3 * np.maximum(eff, 1.0) / 2000)
        seasons.append((u, v, saturation, evap_rate))
    return beta, seasons


def saturation_column(temp_c, mixing_depth_m=2000.0):
    e_sat = 610.94 * np.exp(17.625 * temp_c / (temp_c + 243.04))
    return (1.2 * mixing_depth_m) * 0.622 * e_sat / (101325 - 0.378 * e_sat)


def prolong(rain, beta):
    weights = (1 / beta).reshape(-1, 4)
    return (rain[:, None] * 4 * weights / weights.sum(axis=1, keepdims=True)).ravel()


def parent_transfer_residual(parent_rain, child_rain):
    scale = parent_rain.max()
    discrepancy = np.max(abs(child_rain.reshape(-1, 4).mean(axis=1) - parent_rain))
    return float(discrepancy / scale if scale else discrepancy)


def water_budget(solution):
    water = solution.water
    evap = float(water.evaporation_kg_m2_s.mean())
    rain = float(water.effective_precipitation_kg_m2_s.mean())
    return {"tier": solution.solver_tier, "krylov_steps": solution.krylov_steps,
            "sweeps": solution.relaxation_sweeps, "active_iterations": water.iterations,
            "linear_residual": solution.relative_linear_residual,
            "ledger": water.relative_ledger_residual,
            "independent_ledger": abs(evap - rain) / max(evap, rain) if evap or rain else 0.0,
            "evap_kg_m2_s": evap, "rain_kg_m2_s": rain,
            "min_vapor_kg_m2": float(water.vapor_kg_m2.min()),
            "min_cloud_kg_m2": float(water.cloud_kg_m2.min())}


class Experiment:
    def __init__(self, dual, limited, local, remap_samples, relaxation, *, density=4, mvp=False):
        self.dual, self.limited, self.local = dual, limited, local
        self.relaxation = relaxation
        self.fine = build(32 if density == 1 else 128)
        self.coarse = self.fine if density == 1 else build(64)
        self.shape = climate.grid_dimensions(float(density))
        self.lat, lon, self.xyz = climate._build_grid(*self.shape)
        self.target_basis = geographic_basis(self.xyz.reshape(-1, 3), np.tile(np.radians(lon), self.shape[0]))
        lam, phi = np.meshgrid(np.radians(lon), np.radians(self.lat))
        self.target_indices = self.fine.ang2pix(lam.ravel(), phi.ravel())
        self.interfaces = {}
        grids = (self.coarse,) if mvp or density == 1 else (self.fine, self.coarse)
        for hp in grids:
            faces = build_transport_faces(hp.nside)
            basis = geographic_basis(hp.world_xyz, hp.lon_rad)
            if dual:
                projection = prepare_dual(hp, faces) if limited else prepare_dual(hp, faces, *basis)
            else:
                projection = prepare_face_wind(faces, hp.world_xyz, *basis)
            source_indices = np.ravel_multi_index(climate.grid_cell_indices(
                np.degrees(hp.lat_rad), np.degrees(hp.lon_rad), self.shape), self.shape)
            self.interfaces[hp.nside] = faces, projection, source_indices
        self.mass_map, self.target_areas = area_remap(self.fine, self.shape, remap_samples)
        self.fine_basis = geographic_basis(self.fine.world_xyz, self.fine.lon_rad)
        east = self.fine_basis[0]
        self.wind_rotation = tuple(
            np.ascontiguousarray(np.sum(vec * east, axis=1)) for vec in (self.fine.east, self.fine.north)
        )
        self.target_ocean = ~geog(self.xyz)[0]
        self.mixing = np.full(self.shape, 0.5)

    def run(self, mode, pool, *, capture=False):
        timing = {}
        stamp = time.perf_counter()

        def checkpoint(label):
            nonlocal stamp
            now = time.perf_counter()
            timing[label] = now - stamp
            stamp = now

        declinations = SOLSTICES if mode in ("S2b", "MVP") else CARDINAL_SEASONS
        hp = self.coarse if mode in ("S2a", *MVP_MODES) else self.fine
        faces, projection, source_indices = self.interfaces[hp.nside]
        _, terrain, _ = geog(self.fine.world_xyz)
        gradient = tuple(np.ascontiguousarray(a) for a in fluid.gradient(terrain, self.fine))
        source = wind_inputs(self.fine, (terrain, self.wind_rotation, gradient))
        land, _, baseline_sst = geog(self.xyz)
        ocean = ~land
        checkpoint("input")
        snapshots = winds(self.fine, source, declinations, pool)
        checkpoint("wind")
        u, v = remap_winds(snapshots, self.fine_basis, self.target_indices, self.target_basis, self.shape)
        checkpoint("wind_remap")
        cu, cv = climate.compute_ocean_currents(u, v, ocean, self.lat, self.xyz, self.mixing)
        sst = climate.advect_ocean_temperature(baseline_sst, cu, cv, ocean, self.lat)
        checkpoint("ocean")
        beta, prepared = moisture_inputs(hp, sst.ravel()[source_indices], declinations, snapshots, self.fine)
        fine_beta = np.maximum(1, 30 * np.exp(-terrain / 2200)) if hp.nside != self.fine.nside else None
        checkpoint("moisture_input")
        if self.limited:
            east, north = geographic_basis(hp.world_xyz, hp.lon_rad)
            rotation = np.sum(east * hp.east, axis=1), np.sum(north * hp.east, axis=1)
            c, s = rotation
            transport = [Limiter(hp, faces, projection, c*u + s*v, -s*u + c*v, 1e5 + 15e3 * np.hypot(u, v))
                         for u, v, _, _ in prepared]
        elif self.local:
            transport = [prepare_local(hp, faces, projection, u, v, 1e5 + 15e3 * np.hypot(u,v))
                         for u, v, _, _ in prepared]
        elif self.dual:
            transport = [projection.rates(u, v, 1e5 + 15e3 * np.hypot(u, v)) for u, v, _, _ in prepared]
        else:
            transport = [projection.apply(u, v) for u, v, _, _ in prepared]
        checkpoint("faces")

        def run_season(args):
            coefficients, (_, _, saturation, evap_rate) = args
            inputs = {"evap_rate_s": evap_rate, "saturation_kg_m2": saturation}
            if self.dual:
                if self.local:
                    return solve_local(hp, faces, projection, coefficients,
                                       dict(beta=beta, tau_c_s=1500, tau_f_s=1500, **inputs), native=True)
                if self.limited:
                    result, _, history, _ = solve_limited(coefficients, 32, dict(
                        beta=beta, tau_c_s=1500, tau_f_s=1500, **inputs,
                    ), self.relaxation)
                    return result, history[-1]
                return solve_lfpm_rates(
                    hp.npix, projection.pairs, coefficients, beta, 1500, 1500,
                    coarse_start=mode not in MVP_MODES, **inputs,
                ), None
            return solve_lfpm(faces, coefficients, 1e5 + 15e3 * abs(coefficients), beta, 1500, 1500, **inputs), None

        answers, outer = zip(*pool.map(run_season, zip(transport, prepared, strict=True)), strict=True)
        checkpoint("solve")
        seasonal_rain = [s.water.effective_precipitation_kg_m2_s for s in answers]
        rainfall = np.mean(seasonal_rain, axis=0)
        nested = hp.nside != self.fine.nside
        fine_rain, mass, flux = self.transfer_rain(rainfall, fine_beta)
        checkpoint("rain_remap")
        annual_transfer = self.transfer_budget(rainfall, fine_rain, mass, nested)
        report = {"seconds": timing, "total_s": sum(timing.values()),
                "limited_iterations": outer if self.limited or self.local else None,
                "ledger": max(s.water.relative_ledger_residual for s in answers),
                "tiers": [s.solver_tier for s in answers],
                "min_vapor_kg_m2": min(float(s.water.vapor_kg_m2.min()) for s in answers),
                "min_cloud_kg_m2": min(float(s.water.cloud_kg_m2.min()) for s in answers),
                "krylov_steps": [s.krylov_steps for s in answers],
                "sweeps": [s.relaxation_sweeps for s in answers],
                "land_rain_share": float(mass[~self.target_ocean.ravel()].sum() / mass.sum()),
                "mean_rain_kg_m2_s": float(mass.sum()),
                "remap_residual": annual_transfer["interface_residual"]}
        if capture:
            annual = flux.reshape(self.shape)
            seasons = []
            for dec, answer, rain in zip(declinations, answers, seasonal_rain, strict=True):
                fine, mass, flux = self.transfer_rain(rain, fine_beta)
                seasons.append({"declination_rad": dec, **water_budget(answer),
                                **self.transfer_budget(rain, fine, mass, nested),
                                "map": flux.reshape(self.shape)})
            return report, {"wind_nside": self.fine.nside, "moisture_nside": hp.nside,
                            "annual_transfer": annual_transfer,
                            "annual_map": annual, "seasons": seasons}
        return report

    def transfer_rain(self, rain, fine_beta):
        fine_rain = prolong(rain, fine_beta) if fine_beta is not None else rain
        mass = self.mass_map @ fine_rain
        return fine_rain, mass, mass / self.target_areas

    @staticmethod
    def transfer_budget(parent_rain, fine_rain, mass, nested):
        source, fine, target = float(parent_rain.mean()), float(fine_rain.mean()), float(mass.sum())
        return {"source_mean_kg_m2_s": source, "fine_mean_kg_m2_s": fine, "target_mean_kg_m2_s": target,
                "max_parent_residual": parent_transfer_residual(parent_rain, fine_rain) if nested else None,
                "global_prolongation_residual": abs(fine - source) / source if source else abs(fine),
                "interface_residual": abs(target - fine) / fine if fine else abs(target)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    transport_modes = parser.add_mutually_exclusive_group()
    transport_modes.add_argument("--dual", action="store_true")
    transport_modes.add_argument("--limited", action="store_true")
    transport_modes.add_argument("--local", action="store_true")
    parser.add_argument("--samples", type=int, default=5)
    parser.add_argument("--remap-samples", type=int, default=16)
    parser.add_argument("--relaxation", type=float, choices=(0.5, 1.0), default=0.5)
    args = parser.parse_args()
    start = time.perf_counter()
    experiment = Experiment(args.dual or args.limited or args.local, args.limited, args.local, args.remap_samples, args.relaxation)
    setup_s = time.perf_counter() - start
    results = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for mode in (("S2a",) if args.limited or args.local else ("S1", "S2a", "S2b")):
            experiment.run(mode, pool)
            samples = [experiment.run(mode, pool) for _ in range(args.samples)]
            median = statistics.median(record["total_s"] for record in samples)
            results[mode] = {"median_s": median, "samples": samples}
            print(mode, median, flush=True)
    remapped_uniform = (experiment.mass_map @ np.ones(experiment.fine.npix)) / experiment.target_areas
    constant_error = remapped_uniform - 1.0
    remap_uniform = {"weighted_rms": float(np.sqrt(np.dot(experiment.target_areas, constant_error**2))),
                     "max": float(abs(constant_error).max())}
    args.out.write_text(json.dumps({"static_setup_s": setup_s, "remap_samples_per_dimension": args.remap_samples,
                                   "limited_relaxation": args.relaxation if args.limited else None,
                                   "uniform_rain_remap_error": remap_uniform,
                                   "results": results}, indent=2) + "\n")


if __name__ == "__main__":
    main()
