"""Issue #1421 prototype: splice an old ocean solution onto a new coastline.

The ocean is cut into latitude bands, and each band's water into runs that end at continents
(land bodies of at least `continent_cells` cells both before and after; smaller islands don't cut, and
neither does a landmass that only just crossed the size, which would restretch whole rings). Along each HEALPix
ring a run has a west and an east coast. Squishing maps a new run's longitudes back onto the old
run's. The coast displacement is shared by every ring of one connected piece of a band (its median),
so `band_deg` sets the scale over which coast motion is averaged; `band_deg=0` leaves each ring
on its own.

A cell whose source is itself keeps its old values exactly, so an unmoved coast transfers without
loss.
"""

from __future__ import annotations

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components

from app.hydroclimate import ocean

TAU = 2.0 * np.pi


def adjacency(nside: int, radius_m: float):
    """Every face of the global grid, wet or dry, as a pair of cell index arrays."""
    faces = ocean._cached_faces(nside, radius_m)
    return np.asarray(faces.cell_i), np.asarray(faces.cell_j)


def components(mask: np.ndarray, ci: np.ndarray, cj: np.ndarray, group: np.ndarray | None = None) -> np.ndarray:
    """Labels of the connected parts of `mask` (-1 outside it); faces between groups don't connect."""
    keep = mask[ci] & mask[cj]
    if group is not None:
        keep &= group[ci] == group[cj]
    n = mask.size
    graph = csr_matrix((np.ones(keep.sum()), (ci[keep], cj[keep])), shape=(n, n))
    labels = connected_components(graph, directed=False)[1]
    return np.where(mask, labels, -1)


class Coasts:
    """One coastline: the runs of water along each ring, and the band piece of every cell."""

    def __init__(self, mesh: ocean.OceanMesh, band_deg: float, continent: np.ndarray):
        grid = ocean._cached_grid(mesh.nside)
        ci, cj = adjacency(mesh.nside, mesh.planet_radius_m)
        n = mesh.n_global
        self.wet = np.zeros(n, bool)
        self.wet[mesh.wet_indices] = True
        self.continent = continent
        lat = np.degrees(grid.lat_rad)
        self.lon = np.mod(grid.lon_rad, TAU)
        _, self.ring = np.unique(np.round(lat, 6), return_inverse=True)
        if band_deg > 0:
            # One band is centred on the equator.
            band = np.floor((lat + band_deg / 2.0) / band_deg).astype(int)
        else:
            band = self.ring
        self.piece = components(~self.continent, ci, cj, band)
        self.rings = [self._runs(np.flatnonzero(self.ring == r)) for r in range(self.ring.max() + 1)]

    def _runs(self, cells: np.ndarray) -> list[tuple[np.ndarray, float, float]]:
        """`(cells west to east, west coast, east coast)` for each stretch between continents. A ring
        with no continent on it is one run with no coasts (NaN)."""
        cells = cells[np.argsort(self.lon[cells])]
        blocked = self.continent[cells]
        if not blocked.any():
            return [(cells, np.nan, np.nan)]
        cells = np.roll(cells, -int(np.argmax(blocked)))
        blocked = self.continent[cells]
        half = np.pi / cells.size
        runs = []
        edges = np.flatnonzero(np.diff(np.append(blocked, True).astype(int)))
        for start, stop in zip(edges[::2] + 1, edges[1::2] + 1, strict=True):
            run = cells[start:stop]
            west = self.lon[run[0]] - half
            runs.append((run, west, west + np.mod(self.lon[run[-1]] - self.lon[run[0]], TAU) + 2.0 * half))
        return runs


def _continents(mesh: ocean.OceanMesh, cells: int) -> tuple[np.ndarray, np.ndarray]:
    """Labels of the landmasses, and which cells belong to one of at least `cells` cells."""
    dry = np.ones(mesh.n_global, bool)
    dry[mesh.wet_indices] = False
    land = components(dry, *adjacency(mesh.nside, mesh.planet_radius_m))
    sizes = np.bincount(land[dry], minlength=mesh.n_global)
    return land, dry & (sizes[np.maximum(land, 0)] >= cells)


def paired_coasts(old_mesh, new_mesh, band_deg: float, continent_cells: int) -> tuple[Coasts, Coasts]:
    """The two coastlines, cut only at landmasses that are continents on both."""
    (old_land, old_big), (new_land, new_big) = (_continents(m, continent_cells) for m in (old_mesh, new_mesh))
    both = old_big & new_big
    # An isthmus that joins an island to a continent must not turn the island's far shore into the
    # continent's coast, so land that was only an island on either side never cuts.
    islands = ((old_land >= 0) & ~old_big) | ((new_land >= 0) & ~new_big)
    return (
        Coasts(old_mesh, band_deg, old_big & np.isin(old_land, old_land[both]) & ~islands),
        Coasts(new_mesh, band_deg, new_big & np.isin(new_land, new_land[both]) & ~islands),
    )


def _wrap(angle: float) -> float:
    return (angle + np.pi) % TAU - np.pi


def _match(run, old_runs):
    """The old run sharing the most cells with this new one, or None."""
    shared = [np.intersect1d(run, old[0], assume_unique=True).size for old in old_runs]
    return old_runs[int(np.argmax(shared))] if shared and max(shared) > 0 else None


def coast_shifts(old: Coasts, new: Coasts):
    """Each new run with its matched old run and how far its coasts moved (west, east, radians)."""
    out = []
    for ring, runs in enumerate(new.rings):
        for run in runs:
            source = _match(run[0], old.rings[ring])
            if source is None:
                continue
            if np.isnan(run[1]) or np.isnan(source[1]):
                out.append((run, source, 0.0, 0.0))
            else:
                out.append((run, source, _wrap(run[1] - source[1]), _wrap(run[2] - source[2])))
    return out


def sources(old: Coasts, new: Coasts) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """For every global cell, two old cells and the weight of the second (-1: no source)."""
    n = new.wet.size
    first, second, weight = np.full(n, -1), np.full(n, -1), np.zeros(n)
    matched = coast_shifts(old, new)
    moves: dict[int, list[tuple[float, float]]] = {}
    for run, _, west, east in matched:
        for piece in np.unique(new.piece[run[0]]):
            moves.setdefault(int(piece), []).append((west, east))
    shared = {piece: np.median(np.array(values), axis=0) for piece, values in moves.items()}
    for run, source, _, _ in matched:
        cells, west, east = run
        donors = source[0][old.wet[source[0]]]
        if donors.size == 0:
            continue
        move = np.array([shared[int(p)] for p in new.piece[cells]])
        lon = new.lon[cells]
        if not np.isnan(west) and not np.isnan(source[1]):
            s = np.mod(lon - west, TAU) / (east - west)
            old_west = west - move[:, 0]
            lon = old_west + s * (east - move[:, 1] - old_west)
        first[cells], second[cells], weight[cells] = _interpolate(donors, old.lon[donors], lon)
    return first, second, weight


def _interpolate(donors: np.ndarray, donor_lon: np.ndarray, lon: np.ndarray):
    """Linear interpolation in longitude among a ring run's old wet cells, clamped at its ends."""
    offset = np.mod(donor_lon - donor_lon[0], TAU)
    at = np.mod(lon - donor_lon[0] + 1e-6, TAU) - 1e-6
    at = np.where(at > 0.5 * (offset[-1] + TAU), at - TAU, at)
    hi = np.clip(np.searchsorted(offset, at), 0, donors.size - 1)
    lo = np.maximum(hi - 1, 0)
    span = offset[hi] - offset[lo]
    w = np.clip(np.divide(at - offset[lo], span, out=np.zeros_like(at), where=span > 0), 0.0, 1.0)
    w[w < 1e-4] = 0.0
    w[w > 1.0 - 1e-4] = 1.0
    return donors[lo], donors[hi], w


def identity_sources(old: Coasts, new: Coasts) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The control: every cell that was already wet keeps its own values."""
    first = np.where(old.wet, np.arange(old.wet.size), -1)
    return first, first.copy(), np.zeros(old.wet.size)


def flood_fill(values: np.ndarray, known: np.ndarray, wet: np.ndarray, ci, cj) -> np.ndarray:
    """Give wet cells with no source the mean of their known wet neighbours, spreading outwards.
    A sea with no known cell at all stays at zero."""
    values, known = values.copy(), known.copy()
    a = np.concatenate([ci, cj])
    b = np.concatenate([cj, ci])
    while True:
        edge = wet[a] & ~known[a] & known[b]
        if not edge.any():
            return values
        total = np.zeros(known.size)
        count = np.zeros(known.size)
        np.add.at(total, a[edge], values[b[edge]])
        np.add.at(count, a[edge], 1)
        hit = count > 0
        values[hit] = total[hit] / count[hit]
        known |= hit


def transfer(old_mesh, state, new_mesh, src, old_eq: np.ndarray, new_eq: np.ndarray) -> dict[str, np.ndarray]:
    """`eta`, `u_n` and `sst` on the new mesh from the old `state`, given each cell's sources.

    SST travels as its anomaly from equilibrium, so a cell with nothing to inherit starts where the
    full solve starts it."""
    first, second, weight = src
    n = new_mesh.n_global
    ci, cj = adjacency(new_mesh.nside, new_mesh.planet_radius_m)
    wet = np.zeros(n, bool)
    wet[new_mesh.wet_indices] = True
    known = wet & (first >= 0)

    def pull(values):
        full = state.expand_global(old_mesh, values)
        out = np.zeros(n)
        out[known] = (1 - weight[known]) * full[first[known]] + weight[known] * full[second[known]]
        return flood_fill(out, known, wet, ci, cj)[new_mesh.wet_indices]

    eta = pull(state.eta_m)
    u_e, u_n_cell = pull(state.u_east), pull(state.u_north)
    sst = new_eq + pull(state.sst_c - old_eq)

    velocity = u_e[:, None] * new_mesh.east_xyz + u_n_cell[:, None] * new_mesh.north_xyz
    normal = new_mesh.normal_xyz / np.linalg.norm(new_mesh.normal_xyz, axis=1)[:, None]
    face = np.einsum("fk,fk->f", 0.5 * (velocity[new_mesh.cell_i] + velocity[new_mesh.cell_j]), normal)

    # A face between two cells that kept their own values keeps its own velocity: no smoothing.
    own = known & (((first == np.arange(n)) & (weight == 0)) | ((second == np.arange(n)) & (weight == 1)))
    old_wet = old_mesh.wet_indices
    lookup = dict(zip((old_wet[old_mesh.cell_i] * n + old_wet[old_mesh.cell_j]).tolist(), state.u_n.tolist(), strict=True))
    gi, gj = new_mesh.wet_indices[new_mesh.cell_i], new_mesh.wet_indices[new_mesh.cell_j]
    for f in np.flatnonzero(own[gi] & own[gj]):
        face[f] = lookup.get(int(gi[f]) * n + int(gj[f]), face[f])
    return {"eta": eta, "u_n": face, "sst": sst}
