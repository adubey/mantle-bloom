"""Verify RFC 0022 Phase 4 save continuation and climate rendering.

From the repository root, after checking the compute budget and the trusted
fixture's SHA-256, run:

    backend/.venv/bin/python bin/debug/rfc0022_phase4_compat.py <save> > <report.json>

The check renders wind and temperature, then advances one 0.5 Myr production
step. The report contains the source basename, initial age, pixel counts,
and post-step moisture and water ledger residuals.
"""

from __future__ import annotations

import argparse
import io
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from app import persistence, render_image  # noqa: E402
from app.world import step_world  # noqa: E402


def climate_pixels(world) -> dict[str, int]:
    counts = {}
    for view in ("wind", "temperature"):
        png = render_image.render_png(world, "eckert4", view, 550, 306)
        with Image.open(io.BytesIO(png)) as image:
            pixels = np.asarray(image.convert("RGB"))
        counts[view] = int(np.any(pixels != render_image.BACKGROUND_RGB, axis=-1).sum())
        if view == "wind":
            counts["wind_arrows"] = int(np.all(pixels == render_image.WIND_ARROW_COLOR, axis=-1).sum())
    if not all(counts.values()):
        raise RuntimeError(f"climate view was blank: {counts}")
    return counts


def check(path: Path) -> dict:
    with path.open("rb") as save_file:
        world = persistence.load_world_file(save_file)
    start = world.elapsed_years
    if world.atmosphere_cfd_state is not None:
        raise RuntimeError("loaded world retains retired atmosphere state")
    pixels = climate_pixels(world)
    step_world(world, 500_000)
    if world.atmosphere_cfd_state is not None or world.elapsed_years != start + 500_000:
        raise RuntimeError("legacy world failed to advance without CFD")
    fields = world.climate_cache
    if not np.all(np.isfinite(fields.precipitation_mm)) or fields.precipitation_mm.mean() <= 0:
        raise RuntimeError("post-step precipitation is invalid")
    history = fields.moisture_history
    hydro = world.hydrology_cache
    water = hydro.land_water_ledger
    supply = water.rain_m3 + water.meltwater_m3
    ice = hydro.ice.ledger
    # Gross throughput keeps closure meaningful when the step melts all the ice (G4).
    ice_throughput = max(ice.closing_m3, ice.accumulation_m3, ice.surface_melt_m3, 1.0)
    return {
        "save": path.name,
        "seed": world.seed,
        "initial_years": start,
        "final_years": world.elapsed_years,
        "pixels": pixels,
        "atmospheric_residual": history.atmospheric_residual,
        "interface_residual": history.interface_residual,
        "land_water_residual": abs(water.residual_m3) / max(supply, 1.0),
        "ice_residual": abs(ice.residual_m3) / ice_throughput,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("save", type=Path)
    print(json.dumps(check(parser.parse_args().save), indent=2))
