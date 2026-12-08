"""Production river and lake inspector payloads shared by routes and diagnostics."""

from __future__ import annotations

import numpy as np

from .hydroclimate import hydrology, lakes

_COORD_DECIMALS = 6


def _round_coords(arr: np.ndarray) -> list:
    return np.round(arr, _COORD_DECIMALS).tolist()


def river_summary(
    fields: hydrology.HydrologyFields, river: hydrology.RiverInfo, river_id: int
) -> dict:
    from_idx, to_idx, _, _ = hydrology.flow_segments(fields, river.member_idx)
    from_points = fields.points[from_idx]
    to_points = fields.points[to_idx]
    segments = np.round(
        np.stack([from_points, to_points], axis=1), _COORD_DECIMALS
    ).tolist()
    return {
        "river_id": river_id,
        "num_nodes": int(len(river.member_idx)),
        "length_m": river.length_m,
        "segments": segments,
        "mouth_xyz": _round_coords(fields.points[river.mouth_idx]),
        "mouth_type": river.mouth_type,
        "flow_rate": river.flow_rate,
        "speed": river.speed,
        "num_tributaries": river.num_tributaries,
    }


def leaf_lakes_by_node(forest: list[lakes.Lake]) -> dict[int, lakes.Lake]:
    """Every land node that belongs to some real catchment (i.e. isn't on a chain that drains
    straight to the ocean without ever passing a local minimum -- see lakes.py's own
    `_OCEAN_CATCHMENT`), mapped to its own *leaf* `Lake` -- the basin the Lake Inspector shows
    for a click that lands on dry, never-merged land."""
    by_node: dict[int, lakes.Lake] = {}
    for lake in lakes.iter_all_lakes(forest):
        if lake.children:
            continue
        for member in lake.members.tolist():
            by_node[member] = lake
    return by_node


def smallest_lake_containing(
    forest: list[lakes.Lake], wet_set: set[int]
) -> lakes.Lake | None:
    """The smallest `Lake` tree node (leaf or merged parent) whose own `members` fully contains
    `wet_set` -- i.e. the basin exactly as currently manifested by a connected body of standing
    water that may already span more than one original leaf catchment. Searches top-down rather
    than needing parent pointers on `Lake` (which nothing else in lakes.py needs): a level whose
    `members` doesn't yet contain the whole wet set can't be the answer, so every other branch at
    that level is skipped."""

    def search(lake: lakes.Lake) -> lakes.Lake | None:
        if not wet_set.issubset(lake.members.tolist()):
            return None
        for child in lake.children:
            found = search(child)
            if found is not None:
                return found
        return lake

    for root in forest:
        found = search(root)
        if found is not None:
            return found
    return None


def river_by_node(
    rivers: list[hydrology.RiverInfo],
) -> dict[int, tuple[int, hydrology.RiverInfo]]:
    """Every river-network member node mapped to `(river_id, river)` -- built once per request
    (same "compute the list, then look members up in it" shape as `_leaf_lakes_by_node`) so
    `_lake_basin_summary`'s outflow-river lookup (see its own docstring) doesn't re-scan every
    river's `member_idx` for every basin in a `/worlds/{world_id}/lakes` call."""
    by_node: dict[int, tuple[int, hydrology.RiverInfo]] = {}
    for river_id, river in enumerate(rivers):
        for member in river.member_idx.tolist():
            by_node[member] = (river_id, river)
    return by_node


def lake_components_sorted(fields: hydrology.HydrologyFields) -> list[np.ndarray]:
    """Every currently-visible lake's node group (`hydrology.lake_components`), in a fixed,
    deterministic order (by each component's own lowest node index) -- so the index into this
    list (`lake_id`) means the same thing across a `/worlds/{world_id}/lakes` call and a same-step
    `/worlds/{world_id}/lake_at` call, the same "meaningful only against this step" contract `river_id`
    already has (see hydrology.group_rivers)."""
    components = hydrology.lake_components(
        fields.lake_depth > hydrology.LAKE_MIN_VISIBLE_DEPTH_M, fields.neighbor_idx
    )
    components.sort(key=lambda members: int(members.min()))
    return components


def lake_basin_summary(
    fields: hydrology.HydrologyFields,
    lake: lakes.Lake,
    lake_id: int | None,
    rivers: list[hydrology.RiverInfo],
    river_by_node: dict[int, tuple[int, hydrology.RiverInfo]],
    is_lake: bool,
) -> dict:
    """One basin's full inspector payload, for both a currently-wet lake (`is_lake=True`, `lake`
    is whatever `_smallest_lake_containing` resolved) and a dry, never-flooded basin
    (`is_lake=False`, `lake` is the leaf catchment straight from `_leaf_lakes_by_node`) -- same
    shape either way, since "a basin nonetheless" (the user's own framing) should read as the
    same kind of information, just without live water. `outlet_*`/`water_elevation_m`/
    `is_spilling` are read directly off `lake` itself (`max_depth`/
    `current_water_elevation`/`is_spilling`, already resolved by `lakes.solve_lakes_prognostic` -- see
    `HydrologyFields.lake_forest`'s own docstring for why this must be the *same* `Lake` object
    that produced `fields.lake_depth`, not a hierarchy rebuilt from a different elevation/silt
    snapshot: the two can genuinely disagree on basin topology, which used to surface as a
    lake's own `outlet_elevation_m` reading *below* its `floor_elevation_m`) -- `outlet_*` is
    `None` for an unresolved closed/endorheic basin with no known spill (a legitimate case, see
    lakes.py's own docstring), not a bug. Rivers "feeding into" this basin are simply every
    `RiverInfo` whose own mouth lands on one of this basin's members, regardless of that
    river's own `mouth_type` label ("lake", or "other" for a river dead-ending in a currently-dry
    sink) -- from this basin's own point of view both are equally "a river that ends here".

    The river actually carrying this basin's *outflow* is different in kind, not just
    direction, from an inflow: an inflow is identified by its mouth landing somewhere inside
    `members` (this basin is wherever it ends), but a basin's own outflow starts just *outside*
    `members` -- at `lake.outlet_target_idx`, the node on the far side of the governing rim
    (see lakes.py's own `compute_spill_routing` docstring) -- so it's found by which river
    network (if any) that specific node belongs to, via `river_by_node`. `None` whenever
    there's no live outflow to show at all: a closed/endorheic basin with no known spill
    (`outlet_target_idx == -1`), a resolved rim that isn't currently `is_spilling` (nothing is
    actually flowing out this step), or -- a real, if narrow, gap right at the moment a lake
    first breaches -- a spilling rim whose own flow hasn't yet cleared
    `hydrology.RIVER_FLOW_PERCENTILE` to register as its own river network at all."""
    members = lake.members

    # `lake.members` is the *geometric* catchment -- every node on the way down to this basin's
    # own floor, not just whichever of them are currently underwater (a leaf's own catchment
    # routinely includes dry higher ground, see lakes.py's own docstring). For a currently-wet
    # lake, the *displayed* extent (what's drawn as water, and what a click needs to land on to
    # read back as "lake") should be the actual flooded subset (`fields.lake_depth`, this step's
    # real, continuity-resolved water state), not the full basin outline -- a dry basin has no
    # such distinction to make, so it keeps showing its whole catchment.
    wet_mask = fields.lake_depth[members] > hydrology.LAKE_MIN_VISIBLE_DEPTH_M
    wet_members = members[wet_mask]
    display_members = wet_members if is_lake and len(wet_members) > 0 else members

    # Bare elevation only picks *which* node represents the floor for the map marker's
    # position. The reported value is the basin's lowest ground under the same hypsometry
    # `lakes.resolve_lakes` used: `lake.floor_elevation` is the lowest cell *mean*, and a lake
    # wet only in its floor cell's low ground has its surface below that (issue #344). That
    # ground is never above `lake.floor_elevation`, so it stays at or below `outlet_elev`.
    floor_node = int(display_members[np.argmin(fields.elevation[display_members])])
    floor_elevation = (
        lake.floor_elevation
        if fields.hypsometry is None
        else fields.hypsometry.dry_level(members)
    )
    outlet_elev = lake.max_depth
    outlet_node = lake.outlet_node_idx

    water_elevation = lake.current_water_elevation if len(wet_members) > 0 else None
    is_spilling = bool(lake.is_spilling) if water_elevation is not None else False

    # Rivers "feeding into" this basin are matched against the full geometric catchment, not
    # just `display_members` -- a river can plausibly end anywhere in the basin (e.g. a dry
    # higher-elevation sink not yet part of the standing water), and that's still meaningfully
    # "a river that ends in this basin" from the user's point of view.
    member_set = set(members.tolist())
    inflow_rivers = [
        {
            "mouth_xyz": _round_coords(fields.points[river.mouth_idx]),
            "flow_rate": river.flow_rate,
            "num_nodes": int(len(river.member_idx)),
            "length_m": river.length_m,
        }
        for river in rivers
        if river.mouth_idx in member_set
    ]

    # See this function's own docstring for why an outflow is looked up by river membership at
    # `outlet_target_idx`, not by mouth like an inflow -- and why `None` covers three distinct,
    # all-legitimate cases (no known spill at all, a resolved-but-dry rim, and a spilling rim
    # too fresh to have grown its own river network yet).
    outflow_river = None
    if is_spilling and lake.outlet_target_idx >= 0:
        found = river_by_node.get(lake.outlet_target_idx)
        if found is not None:
            river_id, river = found
            outflow_river = river_summary(fields, river, river_id)

    return {
        "lake_id": lake_id,
        "is_lake": is_lake,
        "member_count": int(len(display_members)),
        "member_xyz": _round_coords(fields.points[display_members]),
        "floor_xyz": _round_coords(fields.points[floor_node]),
        "floor_elevation_m": float(floor_elevation),
        "outlet_xyz": None
        if outlet_elev is None
        else _round_coords(fields.points[outlet_node]),
        "outlet_elevation_m": outlet_elev,
        "water_elevation_m": None
        if water_elevation is None
        else float(water_elevation),
        "is_spilling": bool(is_spilling),
        "inflow_rivers": inflow_rivers,
        "outflow_river": outflow_river,
    }
