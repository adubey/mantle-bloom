import numpy as np
import pytest
from scipy.sparse.csgraph import dijkstra

from app import plate_partition as pp
from app.continent_layout import ContinentLayout
from app.elevation_lines import PLANET_RADIUS_KM, line_spacing_rad
from app.layout_lattice import Lattice, lattice
from app.lithosphere_plate import cratons_first_layout

SPACING = line_spacing_rad(1.0)


@pytest.fixture(scope="module")
def layout() -> ContinentLayout:
    return cratons_first_layout(1, land_fraction=0.29).layout


def test_every_point_has_one_owner_and_every_plate_is_connected(layout):
    assert layout.plate.shape == (layout.lattice.size,)
    assert set(np.unique(layout.plate)) == set(range(layout.num_plates))
    assert pp.label_components(layout.lattice, layout.plate) == layout.num_plates
    assert len(layout.microplate_hosts) == len(pp.MICROPLATE_TARGETS_KM2)
    assert all(layout.continent[layout.plate == plate_id].max(initial=-1) < 0 for plate_id in layout.microplate_hosts)


def test_microplates_are_oceanic_and_keep_their_hosts_connected(layout):
    for plate_id, host_id in layout.microplate_hosts.items():
        cells = layout.plate == plate_id
        assert np.all(layout.continent[cells] < 0)
        assert pp.label_components(layout.lattice, np.where(cells, 1, 0)) == 2
        assert np.count_nonzero(layout.plate == host_id) >= pp.node_floor(1.0)


def _partition_without_microplates(layout):
    labels = layout.plate.copy()
    for microplate_id, host_id in layout.microplate_hosts.items():
        labels[labels == microplate_id] = host_id
    return labels


def test_cores_are_indivisible(layout):
    for core_id in np.unique(layout.core[layout.is_core]):
        assert len(np.unique(layout.plate[layout.core == core_id])) == 1


def test_path_distances_through_a_core_stay_geodesic(layout):
    """Dijkstra crosses a core as ordinary lattice, not as one contracted node, so path length
    over the 8-connected lattice stays close to the great-circle distance: the octile metric's
    8% at worst on a square grid, up to ~15% where cube-sphere cells near a face corner are
    skewed. A contracted core would read far below 1."""
    lat = layout.lattice
    core_id = int(np.bincount(layout.core[layout.is_core]).argmax())
    members = np.flatnonzero(layout.core == core_id)
    nucleus = np.flatnonzero(layout.nucleus_craton == core_id)[0]
    start = int(lat.tree.query(layout.nuclei[nucleus])[1])
    assert layout.core[start] == core_id
    path_km = dijkstra(lat.graph(ring=True), directed=False, indices=start)[members]
    great_km = np.arccos(np.clip(lat.xyz[members] @ lat.xyz[start], -1.0, 1.0)) * PLANET_RADIUS_KM
    far = great_km > 500.0
    assert np.any(far)
    ratio = path_km[far] / great_km[far]
    assert ratio.min() >= 0.99
    assert np.median(ratio) <= 1.08
    assert ratio.max() <= 1.2


def test_each_plate_stays_in_its_area_band_and_above_the_node_floor(layout):
    area = layout.lattice.area_km2
    base_count = int(layout.initial_plate.max()) + 1
    start = np.bincount(layout.initial_plate, weights=area, minlength=base_count)
    final = np.bincount(_partition_without_microplates(layout), weights=area, minlength=base_count)
    assert np.all(final >= pp.PLATE_AREA_BAND[0] * start - 1e-6)
    assert np.all(final <= pp.PLATE_AREA_BAND[1] * start + 1e-6)
    base_counts = np.bincount(_partition_without_microplates(layout), minlength=base_count)
    assert base_counts.min() >= pp.node_floor(1.0)


def test_refinement_never_raises_the_boundary_cost_and_stops_within_its_sweeps(layout):
    costs = np.asarray(layout.refine_costs)
    assert len(costs) - 1 <= pp.REFINE_MAX_SWEEPS
    assert np.all(np.diff(costs) <= 1e-6)
    assert costs[-1] < costs[0]
    final = pp.boundary_cost(layout.lattice, _partition_without_microplates(layout), pp.point_costs(layout.continent, layout.core, layout.belt), layout.land)
    assert final == pytest.approx(costs[-1], rel=1e-9)
    # Cores never move.
    assert np.array_equal(layout.plate[layout.is_core], layout.initial_plate[layout.is_core])


def _cross_at(lat: Lattice, p: int) -> tuple[list[int], list[int]]:
    """p's edge neighbours, and its diagonal neighbours (the rest of its 1-ring)."""
    edge = lat.adj_neighbours[lat.adj_offsets[p] : lat.adj_offsets[p + 1]].tolist()
    ring = lat.ring_neighbours[lat.ring_offsets[p] : lat.ring_offsets[p + 1]].tolist()
    return edge, [q for q in ring if q not in edge]


def test_simple_point_check_refuses_a_move_that_would_cut_a_plate():
    lat = lattice(SPACING)
    # A face-centre cell: four edge neighbours, four diagonals.
    p = int(lat.tree.query(np.array([1.0, 0.0, 0.0]))[1])
    edge, diagonal = _cross_at(lat, p)
    assert len(edge) == 4 and len(diagonal) == 4
    labels = np.ones(lat.size, dtype=np.int64)
    labels[p] = 0
    # Two opposite edge neighbours of p in plate 0, joined only through p.
    def around(q: int) -> set[int]:
        return set(lat.adj_neighbours[lat.adj_offsets[q] : lat.adj_offsets[q + 1]].tolist()) - {p}

    # The edge neighbour across from edge[0] shares no corner cell with it.
    opposite = [q for q in edge if q != edge[0] and not (around(q) & around(edge[0]))]
    labels[[edge[0], opposite[0]]] = 0
    args = (lat.adj_offsets, lat.adj_neighbours, lat.ring_offsets, lat.ring_neighbours)
    assert not pp._is_simple(p, 0, labels, *args)
    # Join them around the ring through a diagonal and the edge neighbour between: now p is simple.
    side = [q for q in edge if q not in (edge[0], opposite[0])][0]
    corners = [d for d in diagonal if np.any(lat.adj_neighbours[lat.adj_offsets[d] : lat.adj_offsets[d + 1]] == side)]
    labels[side] = 0
    labels[corners] = 0
    assert pp._is_simple(p, 0, labels, *args)


def test_a_land_link_costs_more_only_where_land_is_on_both_sides(layout):
    lat = layout.lattice
    cost = pp.point_costs(layout.continent, layout.core, layout.belt)
    rows, cols = lat.adj_rows, lat.adj_neighbours
    crossing = layout.plate[rows] != layout.plate[cols]
    land_both = crossing & layout.land[rows] & layout.land[cols]
    assert np.any(land_both)
    extra = pp.boundary_cost(lat, layout.plate, cost, layout.land) - pp.boundary_cost(lat, layout.plate, cost)
    # Each link appears once from each end.
    assert extra == pytest.approx(0.5 * pp.PLATE_COST_LAND_LINK * lat.adj_length_km[land_both].sum(), rel=1e-9)


def test_the_kept_partition_is_the_cheapest_candidate(layout, monkeypatch):
    """Drawing more candidates can only lower the starting J: the first draw is the same."""

    def start_cost(candidates: int) -> float:
        monkeypatch.setattr(pp, "PARTITION_CANDIDATES", candidates)
        rng = np.random.default_rng(1)
        partition = pp.partition_plates(rng, layout.lattice, 12, layout.continent, layout.core, layout.belt, 1.0, layout.land)
        return partition.refine_costs[0]

    assert start_cost(4) <= start_cost(1)


def test_fallback_reuses_geography_and_stops_at_the_first_success(monkeypatch):
    rng = np.random.default_rng(17)
    lat, continent, core, belt, land, expected = (object() for _ in range(6))
    counts = []

    def partition(got_rng, got_lat, count, got_continent, got_core, got_belt, density, got_land):
        assert (got_rng, got_lat, got_continent, got_core, got_belt, density, got_land) == (
            rng, lat, continent, core, belt, 4.0, land
        )
        counts.append(count)
        if count > 10:
            raise pp.PartitionAttemptsExhausted("no valid partition")
        return expected

    monkeypatch.setattr(pp, "partition_plates", partition)
    assert pp.partition_plates_with_fallback(rng, lat, 12, continent, core, belt, 4.0, land) is expected
    assert counts == [12, 11, 10]


@pytest.mark.parametrize("initial, expected", [(11, [11, 10, 9]), (9, [9]), (8, [8])])
def test_fallback_stops_after_the_minimum_count(monkeypatch, initial, expected):
    counts = []

    def partition(rng, lat, count, continent, core, belt, density, land):
        counts.append(count)
        raise pp.PartitionAttemptsExhausted(f"no valid {count}-plate partition")

    monkeypatch.setattr(pp, "partition_plates", partition)
    with pytest.raises(pp.PartitionAttemptsExhausted, match=f"no valid {expected[-1]}-plate"):
        pp.partition_plates_with_fallback(np.random.default_rng(1), None, initial, None, None, None)
    assert counts == expected


def test_fallback_does_not_hide_other_errors(monkeypatch):
    def partition(*args):
        raise RuntimeError("unexpected failure")

    monkeypatch.setattr(pp, "partition_plates", partition)
    with pytest.raises(RuntimeError, match="unexpected failure"):
        pp.partition_plates_with_fallback(np.random.default_rng(1), None, 12, None, None, None)


@pytest.mark.skipif(not pp._generation_rust.has_kernel("refine_boundaries_rs"), reason="Rust extension not built")
@pytest.mark.parametrize("seed", [1, 2, 3])
def test_rust_refinement_matches_the_numba_sweeps_exactly(seed, monkeypatch):
    """The native sweeps (#1043) replay `_refine`'s arithmetic in the same order, so the
    labels and every J in the history are bit-identical, not just close."""
    layout = cratons_first_layout(seed, land_fraction=0.29).layout
    cost = pp.point_costs(layout.continent, layout.core, layout.belt)
    args = (layout.lattice, layout.initial_plate, cost, layout.core >= 0, pp.node_floor(1.0), layout.land)
    rust_labels, rust_history = pp.refine_boundaries(*args)
    monkeypatch.setattr(pp._generation_rust, "has_kernel", lambda name: False)
    ref_labels, ref_history = pp.refine_boundaries(*args)
    assert np.array_equal(rust_labels, ref_labels)
    assert rust_history == ref_history
    assert len(ref_history) > 2  # several sweeps moved points, so the comparison has teeth


@pytest.mark.skipif(not pp._generation_rust.has_kernel("refine_boundaries_rs"), reason="Rust extension not built")
def test_rust_refinement_rejects_out_of_range_labels():
    lat = lattice(SPACING)
    labels = np.zeros(lat.size, dtype=np.int64)
    labels[0] = 5
    with pytest.raises(ValueError, match="out of range"):
        pp._generation_rust.refine_boundaries(
            labels, np.zeros(lat.size, dtype=bool), np.ones(len(lat.adj_neighbours)), lat.area_km2,
            lat.adj_offsets, lat.adj_neighbours, lat.ring_offsets, lat.ring_neighbours,
            np.zeros(2), np.full(2, np.inf), 1, 1, 0.0,
        )
