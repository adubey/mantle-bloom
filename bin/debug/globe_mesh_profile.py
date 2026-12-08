#!/usr/bin/env python3
"""Profiles the tessellated views' server side (globe_mesh.py, GET /worlds/{id}/globe) on a save.

Prints the mesh size (vertices V, triangles T, longest edge in km), the time to triangulate,
gather each field's attributes and encode it, and each field's payload size. Then, through the
real app routes (a TestClient on the local no-login path), times /globe for each field next to
the 2D /render of the same view in the "globe" projection, so the two can be compared.

Usage: backend/.venv/bin/python bin/debug/globe_mesh_profile.py SAVE.mbworld [--repeat 3]
"""

from __future__ import annotations

import argparse
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from app import globe_mesh, globe_mesh_core, persistence, render_image  # noqa: E402
from app.elevation_lines import PLANET_RADIUS_KM  # noqa: E402


def _ms(seconds: float) -> str:
    return f"{1e3 * seconds:8.0f} ms"


def _profile_module(save: bytes) -> None:
    world = persistence.load_world_bytes(save)
    started = time.perf_counter()
    render_image._node_cloud_and_tree(world)
    clouded = time.perf_counter()
    mesh = globe_mesh.globe_mesh(world)
    meshed = time.perf_counter()
    if mesh is None:
        print("empty world")
        return
    print(f"node cloud      {_ms(clouded - started)}")
    print(f"triangulation   {_ms(meshed - clouded)}  V={len(mesh.positions):,} T={len(mesh.triangles):,}")
    print(f"longest edge    {globe_mesh_core.max_edge_length_rad(mesh) * PLANET_RADIUS_KM:8.0f} km")
    for field in globe_mesh.FIELDS:
        t0 = time.perf_counter()
        attributes = globe_mesh.field_attributes(world, mesh, field)
        t1 = time.perf_counter()
        payload = globe_mesh.encode(world, field, mesh, attributes)
        t2 = time.perf_counter()
        per_vertex = len(payload) / len(mesh.positions)
        print(
            f"{field:<10} attributes {_ms(t1 - t0)}  encode {_ms(t2 - t1)}  "
            f"payload {len(payload) / 1e6:6.2f} MB ({per_vertex:.1f} B/vertex)"
        )


def _time_route(client, path: str, params: dict, repeat: int) -> tuple[float, int]:
    times, size = [], 0
    for _ in range(repeat):
        t0 = time.perf_counter()
        resp = client.get(path, params=params)
        times.append(time.perf_counter() - t0)
        resp.raise_for_status()
        size = len(resp.content)
    return statistics.median(times), size


def _profile_routes(save: bytes, repeat: int) -> None:
    from fastapi.testclient import TestClient

    from app import main as app_main

    session = app_main._registry.create(name="globe-profile")
    app_main._wire_session(session)
    with session.lock:
        app_main._set_world(session, persistence.load_world_bytes(save))
    base = f"/worlds/{session.world_id}"
    # A loopback client on a loopback host: the local no-login path.
    with TestClient(app_main.app, base_url="http://localhost", client=("127.0.0.1", 50000)) as client:
        t0 = time.perf_counter()
        client.get(f"{base}/globe", params={"field": "elevation"}).raise_for_status()
        print(f"\n/globe elevation, cold mesh  {_ms(time.perf_counter() - t0)}")
        for label, path, params in (
            ("/globe elevation", "globe", {"field": "elevation"}),
            ("/render elevation", "render", {"view": "elevation", "projection": "globe"}),
            ("/globe biome", "globe", {"field": "biome"}),
            ("/render biome", "render", {"view": "biome", "projection": "globe"}),
            ("/globe combined", "globe", {"field": "combined"}),
            ("/render combined", "render", {"view": "combined", "projection": "globe"}),
        ):
            median, size = _time_route(client, f"{base}/{path}", params, repeat)
            print(f"{label:<28} {_ms(median)}  ({size / 1e6:.2f} MB, median of {repeat})")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("save", type=Path)
    parser.add_argument("--repeat", type=int, default=3)
    args = parser.parse_args()
    save = args.save.read_bytes()
    _profile_module(save)
    _profile_routes(save, args.repeat)


if __name__ == "__main__":
    main()
