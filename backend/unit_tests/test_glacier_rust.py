"""Native glacier body ownership at the plastic solver threshold."""

import numpy as np
from scipy.sparse import csr_matrix

from app.hydroclimate import _glacier_rust, ice_sheet


def test_step_ice_preserves_equal_distance_ownership_at_three_node_cutoff():
    # Edges 0-2, 1-2, 0-3 with equal lengths and seeds 0, 1: cell 2 sits at equal graph distance
    # from both seeds, right at the ICE_BODY_MIN_NODES (= 3) domain-size cutoff.
    n = 4
    rows = [0, 2, 1, 2, 0, 3]
    cols = [2, 0, 2, 1, 3, 0]
    w_m = np.full(len(rows), 100_000.0)
    graph = csr_matrix((w_m, (rows, cols)), shape=(n, n))
    step_m = 100_000.0
    rg = _glacier_rust.build_march_graph(graph, step_m)

    pts = np.eye(3)[np.arange(n) % 3]
    nb = np.zeros((n, 3), dtype=int)
    area = np.full(n, 1e9)
    elev = np.zeros(n)
    defl = np.zeros(n)
    prev_depth = np.array([1500.0, 1500.0, 0.0, 0.0])
    temp = np.array([-15.0, -15.0, 15.0, 15.0])
    amp = np.full(n, 5.0)
    precip = np.full(n, 500.0)
    is_ocean = np.zeros(n, dtype=bool)
    mobile = np.zeros(n)
    climate = ice_sheet.SurfaceClimate(precip, temp, amp, temp < 0.0)

    _, _, ice = ice_sheet.step_ice(
        pts, nb, area, elev, defl, -500.0, prev_depth, climate, mobile, is_ocean, 250.0,
        graph=graph, graph_step_m=step_m, rust_graph=rg,
    )

    assert [b.domain_nodes.tolist() for b in ice.bodies] == [[0, 3], [1, 2]]
