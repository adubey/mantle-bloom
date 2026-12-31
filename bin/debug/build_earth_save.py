#!/usr/bin/env python3
"""Build a standalone realistic Earth `.bloom` save from ETOPO 2022 and NNR-MORVEL56 plates.

Samples NOAA ETOPO 2022 (60 arc-second global bedrock and ice-surface GeoTIFFs) onto
Mantle-Bloom's exact 66-plate Earth partition (`real_plates.build_exact_earth_plates`),
inverts Airy isostasy (`lithosphere.crustal_thickness_for_elevation`) so every column
floats at its real Earth elevation/bathymetry, fits mantle convection centers to
NNR-MORVEL56 plate motions, initializes climate, rivers, glaciers, soil, and cratons,
and writes a v5 `.bloom` save.

Usage:
  backend/.venv/bin/python bin/debug/build_earth_save.py \\
      --out "$HOME/Documents/Mantle-Bloom Saves/earth-etopo2022.bloom" \\
      --render-dir ~/mantle-bloom-captures/issue1154/previews
"""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
import time
import urllib.request

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app import (  # noqa: E402
    geometry,
    initial_rock_ages,
    lithosphere,
    real_plates,
    render_image,
    torque,
)
from app.elevation_lines import DEFAULT_NODE_DENSITY, line_spacing_rad  # noqa: E402
from app.hydroclimate import climate, geology, hydrology, ice_sheet  # noqa: E402
from app.persistence import save_world_bytes  # noqa: E402
from app.sparse_quad_patch import PlateWithSparseQuadPatch  # noqa: E402
from app.world import DEFAULT_AXIAL_TILT_DEG, World, finish_generation  # noqa: E402

ETOPO_BED_URL = (
    "https://www.ngdc.noaa.gov/mgg/global/relief/ETOPO2022/data/60s/"
    "60s_bed_elev_gtif/ETOPO_2022_v1_60s_N90W180_bed.tif"
)
ETOPO_SURFACE_URL = (
    "https://www.ngdc.noaa.gov/mgg/global/relief/ETOPO2022/data/60s/"
    "60s_surface_elev_gtif/ETOPO_2022_v1_60s_N90W180_surface.tif"
)


def ensure_etopo_file(path: Path, url: str) -> Path:
    """Download `url` to `path` if not already cached locally."""
    if path.exists() and path.stat().st_size > 0:
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".part")
    print(f"Downloading {url} -> {path} ...", flush=True)
    urllib.request.urlretrieve(url, tmp)
    tmp.replace(path)
    return path


def load_etopo_grid(path: Path, block_factor: int = 3) -> np.ndarray:
    """Load an ETOPO 2022 GeoTIFF and block-average by `block_factor` (default 3 -> 0.05 deg)."""
    setattr(Image, "MAX_IMAGE_PIXELS", None)
    with Image.open(path) as img:
        arr = np.asarray(img, dtype=np.float32)
    if block_factor <= 1:
        return arr
    h, w = arr.shape
    h_trim = (h // block_factor) * block_factor
    w_trim = (w // block_factor) * block_factor
    trimmed = arr[:h_trim, :w_trim]
    return trimmed.reshape(
        h_trim // block_factor, block_factor, w_trim // block_factor, block_factor
    ).mean(axis=(1, 3))


def sample_equirectangular_bilinear(grid: np.ndarray, xyz: np.ndarray) -> np.ndarray:
    """Bilinearly sample a north-up, -180..+180 equirectangular `grid` at unit vectors `xyz`."""
    h, w = grid.shape
    lat_rad, lon_rad = geometry.xyz_to_latlon(xyz)
    lat_deg = np.degrees(lat_rad)
    lon_deg = np.degrees(lon_rad)

    r = (90.0 - lat_deg) * h / 180.0 - 0.5
    c = ((lon_deg + 180.0) * w / 360.0 - 0.5) % w

    r0 = np.clip(np.floor(r).astype(int), 0, h - 1)
    r1 = np.clip(r0 + 1, 0, h - 1)
    c0 = np.floor(c).astype(int) % w
    c1 = (c0 + 1) % w

    dr = np.clip(r - r0, 0.0, 1.0)
    dc = c - np.floor(c)

    v00 = grid[r0, c0]
    v01 = grid[r0, c1]
    v10 = grid[r1, c0]
    v11 = grid[r1, c1]
    return (
        v00 * (1.0 - dr) * (1.0 - dc)
        + v01 * (1.0 - dr) * dc
        + v10 * dr * (1.0 - dc)
        + v11 * dr * dc
    ).astype(float)


def isostatic_column_for_elevation(
    target_elev_m: np.ndarray, crust_type: str
) -> tuple[np.ndarray, np.ndarray]:
    """Return `(hc_m, hm_m)` within physical caps that floats at `target_elev_m` under Airy isostasy."""
    target = np.clip(
        np.asarray(target_elev_m, dtype=float),
        lithosphere.MIN_ELEVATION_M,
        lithosphere.MAX_ELEVATION_M,
    )
    if crust_type == "continental":
        hm = np.full(len(target), lithosphere.REFERENCE_HM_CONTINENTAL_M, dtype=float)
        hc = lithosphere.crustal_thickness_for_elevation(
            target, hm, lithosphere.RHO_CONTINENTAL_CRUST
        )
        hc = np.clip(
            hc, lithosphere.MIN_CRUSTAL_THICKNESS_M, lithosphere.MAX_CRUSTAL_THICKNESS_M
        )
        return hc, hm

    # Oceanic lithosphere: thinner mantle lid near ridges (> -4500 m), thicker cold slab in trenches.
    age_t = np.clip((-target - 2500.0) / 2000.0, 0.0, 1.0)
    hm = lithosphere.YOUNG_RIDGE_HM_M + age_t * (
        lithosphere.REFERENCE_HM_OCEANIC_M - lithosphere.YOUNG_RIDGE_HM_M
    )
    hc = lithosphere.crustal_thickness_for_elevation(
        target, hm, lithosphere.RHO_OCEANIC_CRUST
    )

    too_deep = hc < lithosphere.MIN_CRUSTAL_THICKNESS_M
    if np.any(too_deep):
        hc_floor = lithosphere.MIN_CRUSTAL_THICKNESS_M
        shifted_bracket = target[too_deep] / (
            lithosphere.RHO_ASTHENOSPHERE
            / (lithosphere.RHO_ASTHENOSPHERE - lithosphere.RHO_WATER)
        )
        bracket = shifted_bracket - lithosphere.ISOSTATIC_REFERENCE_OFFSET_M
        hc_term = hc_floor * (
            1.0 - lithosphere.RHO_OCEANIC_CRUST / lithosphere.RHO_ASTHENOSPHERE
        )
        hm_needed = (bracket - hc_term) / (
            1.0 - lithosphere.RHO_LITHOSPHERE_MANTLE / lithosphere.RHO_ASTHENOSPHERE
        )
        hc[too_deep] = hc_floor
        hm[too_deep] = np.clip(
            hm_needed,
            lithosphere.MIN_MANTLE_LITHOSPHERE_THICKNESS_M,
            lithosphere.MAX_MANTLE_LITHOSPHERE_THICKNESS_M,
        )

    hc = np.clip(
        hc, lithosphere.MIN_CRUSTAL_THICKNESS_M, lithosphere.MAX_CRUSTAL_THICKNESS_M
    )
    return hc, hm


def unloaded_bed(bed, depth, ocean):
    """Invert the model's equilibrium ice load at sea level zero (#1485)."""
    rock, water = lithosphere.RHO_ASTHENOSPHERE, lithosphere.RHO_WATER
    # Undo isostatic_elevation's wet scaling where the *loaded* bed is
    # negative. Add the ice mass to recover support before displacement.
    support = bed * np.where(bed < 0., rock - water, rock) + lithosphere.RHO_ICE * depth
    # If the unloaded bed U is still submerged, support = (rock - water) U
    # minus the mass of displaced ocean water (-water * U). Inland pits
    # have the same Airy rescaling but no displaced seawater.
    density = np.where(support >= 0., rock, rock - water - np.where(ocean, water, 0.))
    return np.where(ice_sheet.is_grounded(depth, bed, 0., ocean), support / density, bed)


def import_columns(bed, source_bed, surface, ocean):
    """Reject thin differences, shelf cavities at flotation and deep connected beds (#1485)."""
    # Isostatic thickness limits can move a summit. Only paired heights
    # from the same raster geometry measure ice thickness (#1485).
    depth = np.maximum(surface - source_bed, 0.)
    grounded = ice_sheet.is_grounded(depth, bed, 0., ocean)
    unloaded = unloaded_bed(bed, depth, ocean)
    eligible = ~ocean | (unloaded >= -ice_sheet.MAX_GROUNDING_WATER_DEPTH_M)
    return np.where((depth > 5.) & grounded & eligible, depth, 0.)


def loaded_columns(bed, source_bed, ice, ocean, crust_type):
    """Back the measured relief with a column and its existing ice depression."""
    unloaded = unloaded_bed(bed, ice, ocean)
    # A capped column cannot support the extra relief. Keep the existing
    # summit and discard that load instead of moving the observed bed.
    hc, hm = isostatic_column_for_elevation(np.where(ice > 0., unloaded, source_bed), crust_type)
    rho = lithosphere.RHO_CONTINENTAL_CRUST if crust_type == "continental" else lithosphere.RHO_OCEANIC_CRUST
    supported = np.isclose(lithosphere.isostatic_elevation(hc, hm, rho), unloaded, atol=1e-7, rtol=0.)
    ice = np.where(supported, ice, 0.)
    unsupported = ~supported & (unloaded > bed)
    if unsupported.any():
        hc[unsupported], hm[unsupported] = isostatic_column_for_elevation(source_bed[unsupported], crust_type)
    return dict(crustal_thickness_m=hc, mantle_lithosphere_thickness_m=hm,
                ice_load_deflection_m=np.where(ice > 0., bed - unloaded, 0.), glacier_depth=ice)


def build_earth_world(
    bed_grid: np.ndarray,
    surface_grid: np.ndarray | None = None,
    *,
    node_density: float = DEFAULT_NODE_DENSITY,
    climate_density: float = climate.DEFAULT_CLIMATE_DENSITY,
    seed: int = 1,
    soil_maturity: float | None = 0.5,
) -> World:
    """Construct a full Mantle-Bloom `World` from ETOPO grids and real Earth plates."""
    exact = real_plates.build_exact_earth_plates()
    spacing_rad = line_spacing_rad(node_density)

    plates = []
    source_beds, surfaces = [], []
    for i, crust_type in enumerate(exact.crust_types):
        frame = geometry.plate_frame_from_seed(exact.frame_xyz[i])

        def is_owned(world_pts: np.ndarray, _i: int = i) -> np.ndarray:
            return exact.is_owned(_i, world_pts)

        plate = PlateWithSparseQuadPatch.from_lattice(
            i, frame, crust_type, spacing_rad, is_owned
        )
        world_pts = plate.all_points_and_elevation()[0]
        bed_m = sample_equirectangular_bilinear(bed_grid, world_pts)
        hc, hm = isostatic_column_for_elevation(bed_m, crust_type)
        plate.set_fields_on_plate(
            crustal_thickness_m=hc, mantle_lithosphere_thickness_m=hm
        )
        lithosphere.sync_plate_elevation(plate)

        if surface_grid is not None:
            source_beds.append(bed_m)
            surfaces.append(sample_equirectangular_bilinear(surface_grid, world_pts))

        plates.append(plate)

    if surfaces:
        from app import plates as plate_fields

        points, ordered = plate_fields.gather_node_positions(plates)
        bed = plate_fields.collect_all_elevation(ordered)
        areas = plate_fields.collect_all_accounting_areas_m2(ordered, spacing_rad)
        ocean = hydrology.connected_ocean_mask(points, bed, 0., areas_m2=areas)
        source = np.concatenate(source_beds)
        ice = import_columns(bed, source, np.concatenate(surfaces), ocean)
        offset = 0
        for plate in ordered:
            count = len(plate.cell_keys)
            s = slice(offset, offset + count)
            plate.set_fields_on_plate(**loaded_columns(bed[s], source[s], ice[s], ocean[s], plate.crust_type))
            offset += count

    rng = np.random.default_rng(seed)
    mantle_centers = real_plates.fit_mantle_centers(
        real_plates.load_major_plates(),
        real_plates.load_ridge_trench_candidates(),
        rng,
    )
    world = World(
        seed=seed,
        plates=plates,
        mantle_centers=mantle_centers,
        next_plate_id=len(plates),
        axial_tilt_deg=DEFAULT_AXIAL_TILT_DEG,
        premade_world_id="earth",
        node_density=node_density,
        climate_density=climate_density,
    )
    if soil_maturity is not None:
        geology.seed_initial_soil(world.plates, seed, soil_maturity)
    world.initial_rock_ages = initial_rock_ages.assign_initial_rock_ages(
        world, torque.solve_plates_quasistatic(world)
    )
    for _ in finish_generation(
        world,
        f"Realistic Earth model built from ETOPO 2022 ({len(plates)} plates).",
        initialize_rivers=True, supplied_ice=surface_grid is not None,
    ):
        pass
    return world


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build a realistic Earth .bloom save from ETOPO 2022 and NNR-MORVEL56 plates."
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=Path.home() / "Documents" / "Mantle-Bloom Saves" / "earth-etopo2022.bloom",
        help="Output .bloom path",
    )
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=Path.home() / "mantle-bloom-captures" / "issue1154",
        help="Directory to cache downloaded ETOPO 2022 GeoTIFFs",
    )
    parser.add_argument("--node-density", type=float, default=DEFAULT_NODE_DENSITY)
    parser.add_argument("--climate-density", type=float, default=climate.DEFAULT_CLIMATE_DENSITY)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--soil-maturity", type=float, default=0.5)
    parser.add_argument(
        "--render-dir",
        type=Path,
        default=None,
        help="Optional directory to write preview PNGs (combined, elevation, biome, plates)",
    )
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    t0 = time.perf_counter()

    bed_path = ensure_etopo_file(
        args.cache_dir / "ETOPO_2022_v1_60s_N90W180_bed.tif", ETOPO_BED_URL
    )
    surface_path = ensure_etopo_file(
        args.cache_dir / "ETOPO_2022_v1_60s_N90W180_surface.tif", ETOPO_SURFACE_URL
    )

    print("Loading ETOPO 2022 grids...", flush=True)
    bed_grid = load_etopo_grid(bed_path, block_factor=3)
    surface_grid = load_etopo_grid(surface_path, block_factor=3)

    print("Building Earth World...", flush=True)
    world = build_earth_world(
        bed_grid,
        surface_grid,
        node_density=args.node_density,
        climate_density=args.climate_density,
        seed=args.seed,
        soil_maturity=args.soil_maturity,
    )
    total_nodes = sum(len(p.cell_keys) for p in world.plates)
    print(
        f"Built {len(world.plates)} plates, {total_nodes:,} nodes in {time.perf_counter() - t0:.1f}s",
        flush=True,
    )

    args.out.parent.mkdir(parents=True, exist_ok=True)
    save_bytes = save_world_bytes(world, name="Earth (ETOPO 2022)")
    args.out.write_bytes(save_bytes)
    print(f"Saved {args.out} ({len(save_bytes) / 1e6:.1f} MB)", flush=True)

    if args.render_dir is not None:
        args.render_dir.mkdir(parents=True, exist_ok=True)
        for view in ("combined", "elevation", "biome", "plates"):
            png = render_image.render_png(
                world, projection="eckert4", view=view, width=1440, height=720
            )
            out_png = args.render_dir / f"earth-{view}.png"
            out_png.write_bytes(png)
            print(f"Rendered {out_png}", flush=True)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
