"""v5 world saves: a zip of `.npy` arrays plus a JSON manifest (#596).

Replaces pickle for newly written saves. Every value the save holds is `None`, a
scalar, a string, a dict/list/tuple/set, an `np.ndarray`, or a dataclass composed of
those (see the Stage 1 inventory in `analysis/issue594/inventory.json`) -- anything
else fails closed with `TypeError` at save time rather than being silently dropped.
The two exceptions are explicit encodings: live plate references re-link by id, and the
HEALPix grid (a pure scaffold of `healpix_grid.build`) rebuilds from `nside`.
Arrays load with `allow_pickle=False`, so unlike a pickle a v5 save carries no code.

Layout: `manifest.json` holds the envelope (`format`, `version`, `surface`), the
world's scalars and small containers, one entry per plate, and references to array
entries; each array lives at `a/<path>.npy`. Array-valued fields of dataclass lists
(fault traces, magma parcels, quakes, ...) are packed into one entry per
(list, field) as a ragged concatenation plus offsets -- one entry per array would
make thousands of zip entries and dominate write time (see #594).

Three drop profiles share the codec. User saves drop the erosion cache (overwritten
whole by every erosion call, read only by a debug view); all three profiles drop the
unserializable derived scratch (k-d trees, the HEALPix grid, the boundary-search
cache), which rebuilds lazily; replay-log records keep the erosion cache too. The
climate and hydrology caches and the polarity frame are kept by the default and
exact profiles for the H9 exact-continuation gate
(`surface_parity_gates.load_continuation`). The `compact` profile drops those caches
for a smaller file and provides approximate continuation. Loading discards legacy
atmospheric CFD state from all profiles. The loader recomputes
a missing `climate_cache` for a save that was stepped (its `hydrology_cache_step`
is kept) as a safety net for saves that predate it; a never-stepped world keeps the
empty-cache signal its readers rely on.
"""

from __future__ import annotations

import dataclasses
import importlib
import io
import json
import math
import zipfile
from typing import BinaryIO

import numpy as np

from . import healpix_grid
from .sparse_quad_patch import PlateWithSparseQuadPatch
from .world import World

COMPRESSLEVEL = 6
FORMAT = "mantle-bloom-world"
VERSION = 5
SURFACES = ("quad", "empty")
# Keep valid default/exact saves from mature worlds loadable while bounding the
# attacker-controlled ZIP expansion points before any member is read (#925, #936).
# Enforced on untrusted upload routes (`enforce_size_limits=True`), not local/debug loads.
MAX_V5_UNCOMPRESSED_BYTES = 512 * 1024 * 1024
MAX_V5_MANIFEST_BYTES = 128 * 1024 * 1024
MAX_V5_HEALPIX_NSIDE = 512

_INT64_MIN = -(2**63)
_INT64_MAX = 2**63 - 1
_MISSING = object()

# The H9 hard gate (`surface_parity_gates.load_continuation`) requires a step from a
# default/exact-loaded world to land on identical authoritative state to a step from
# the in-memory world -- so every cache the next step reads before recomputing it
# must survive those saves. Climate and collision polarity remain step-read caches.
# Hydrology is a step-read cache and holds references to its source plates. Preserve it
# for exact continuation unless a merge retired one of those plates; then omit the cache
# so the save can load (#1150). Resuming that merged world rebuilds hydrology on the next
# climate step, so exact continuation across that boundary is not guaranteed. The erosion
# cache is overwritten on every step and exact replay alone keeps it for debug views.
_RETIRED_HYDROLOGY_DROP = frozenset({"hydrology_cache"})
_SAVE_DROP = frozenset({"erosion_cache"})
# Compact also omits the legacy atmosphere field for compatibility with
# the existing manifest layout. The loader drops that payload in all profiles.
_STEP_CACHES = frozenset(
    {
        "climate_cache",
        "hydrology_cache",
        "atmosphere_cfd_state",
        "collision_polarity_frame",
    }
)
_DERIVED_SCRATCH = frozenset(
    {
        "land_kdtree_cache",
        "node_kdtree_cache",
        "node_position_tree_cache",
        "node_healpix_grid_cache",
        "node_healpix_index_cache",
        "node_kdtree_relief_cache",
        "node_hillshade_cache",
        "water_inventory_readout_cache",
        "boundary_search_cache",
        "rift_runtime",
        "slab_step",
        "slab_solve_cache",
        "slab_flow_snapshot",
        "_topology_state",
    }
)


# Dataclass fields this build no longer declares, by class, that saves from an earlier build
# still carry. `thaw` drops them before rebuilding the class, so those saves load; any other
# field the class lacks still fails the load as a changed shape. A retired name stays reserved:
# remove its entry before reusing it, or saves would silently drop the new field.
_RETIRED_ICE_LEDGER_FIELDS = frozenset({"frozen_lake_m3", "frozen_river_ice_m3", "frozen_river_capped_m3"})
_RETIRED_FIELDS = {
    # D5 retires the cached river and lake conversion diagnostics (#991).
    "app.hydroclimate.ice_sheet.IceLedger": _RETIRED_ICE_LEDGER_FIELDS,
    # A transient per-node lake-ice trace, saved empty unless lineage tracing was on (#757).
    "app.hydroclimate.hydrology.HydrologyFields": frozenset({"lake_ice_trace"}),
}
# Dataclass-list columns added after earlier v5 saves, filled from dataclass defaults on load (#1261, #1271).
_BACKFILL_DCLIST_FIELDS = {
    "app.contact_fronts.ContactFront": frozenset({"polarity", "jam_break_age_years", "last_jam_years"}),
}


def _drop_for(*, profile: str) -> frozenset:
    """The world-attribute names the save omits. `exact` keeps the erosion cache for
    replay debug views; `default` drops it too; `compact` additionally drops the
    remaining step-read caches (see `_STEP_CACHES`). Default/exact saves omit hydrology
    only if its `plates_in_order` contains a retired plate. All three drop the
    unserializable derived scratch."""
    if profile == "exact":
        return _DERIVED_SCRATCH
    if profile == "default":
        return _DERIVED_SCRATCH | _SAVE_DROP
    if profile == "compact":
        return _DERIVED_SCRATCH | _SAVE_DROP | _STEP_CACHES
    raise ValueError(f"unknown save profile {profile!r}")


def _freeze_scalar(value, path: str):
    """`None`, an exact-typed scalar, or a tagged non-finite float. Exact-type matching
    matters: `np.float64` subclasses `float`, and silently keeping one as a JSON float
    loses the type (`replay_log._feed` hashes type names)."""
    if value is None or type(value) in (bool, int, str):
        return value
    if type(value) is float:
        if math.isfinite(value):
            return value
        return {"__nonfinite__": "nan" if math.isnan(value) else ("inf" if value > 0 else "-inf")}
    if isinstance(value, bytes):
        # The manifest is JSON, so raw bytes have no encoding: fail here with the path
        # instead of dying later in json.dumps with no location (#596 review).
        raise TypeError(f"unencodable bytes at {path}; tag-encode the field or drop it from the save")
    if isinstance(value, np.generic):
        item = value.item()
        if isinstance(item, bytes):
            raise TypeError(f"unencodable numpy bytes scalar ({value.dtype}) at {path}")
        return {"__np_scalar__": {"dtype": str(value.dtype), "value": item}}
    raise TypeError(f"unencodable scalar {type(value).__name__} at {path}")


def _pack_arrays(field: str, path: str, vals: list, arrays: dict) -> dict:
    """Pack one array-valued column of a dataclass list into a single zip entry: the
    concatenation of every present array plus per-item lengths, shapes, and an explicit
    null bitmap (an empty array and a missing one both have length 0, so lengths alone
    cannot tell them apart)."""
    nulls = [i for i, v in enumerate(vals) if v is None]
    present = [(i, v) for i, v in enumerate(vals) if v is not None]
    if not present:
        return {"__packed__": f"{path}.{field}", "dtype": None, "lengths": [0] * len(vals), "shapes": [], "nulls": nulls}
    dtype = present[0][1].dtype
    for i, v in present:
        if v.dtype != dtype:
            raise TypeError(f"mixed dtypes in {path}.{field}: {dtype} vs {v.dtype} (item {i})")
    flat = np.concatenate([np.ravel(np.ascontiguousarray(v)) for _, v in present])
    entry = f"{path}.{field}"
    arrays[entry] = flat
    present_at = dict(present)
    lengths, shapes = [], []
    for i in range(len(vals)):
        v = present_at.get(i)
        lengths.append(0 if v is None else v.size)
        shapes.append([] if v is None else list(v.shape))
    assert sum(lengths) == flat.size
    return {"__packed__": entry, "dtype": str(dtype), "lengths": lengths, "shapes": shapes, "nulls": nulls}


def _freeze_dataclass_list(items: list, path: str, arrays: dict) -> dict:
    """Encode a same-typed dataclass list column-wise: scalars inline in the manifest,
    each array-valued field as one packed entry (see `_pack_arrays`)."""
    cls = type(items[0])
    if any(type(item) is not cls for item in items):
        raise TypeError(f"mixed dataclass list at {path}")
    cols = {}
    for f in dataclasses.fields(cls):
        vals = [getattr(item, f.name) for item in items]
        if all(v is None or isinstance(v, np.ndarray) for v in vals):
            cols[f.name] = _pack_arrays(f.name, path, vals, arrays)
        elif all(isinstance(v, np.generic) for v in vals):
            # Route through _freeze_scalar so numpy bytes scalars fail with a path (#596).
            cols[f.name] = [_freeze_scalar(v, f"{path}.{f.name}[{i}]") for i, v in enumerate(vals)]
        else:
            # Scalars, tuples, nested dataclasses -- encoded per item; correctness over
            # packing for the rare non-array column.
            cols[f.name] = [freeze(v, f"{path}.{f.name}[{i}]", arrays) for i, v in enumerate(vals)]
    return {"__dclist__": f"{cls.__module__}.{cls.__qualname__}", "cols": cols}


def freeze(value, path: str, arrays: dict):
    """Encode `value` into manifest-safe structure, stashing arrays in `arrays`."""
    if isinstance(value, PlateWithSparseQuadPatch):
        # A live plate reference (see `HydrologyFields.plates_in_order`): the loader
        # re-links it to the loaded plate with the same id (see `thaw`).
        return {"__plate_ref__": value.plate_id}
    if isinstance(value, healpix_grid.HealpixGrid):
        # The grid is a pure scaffold: `healpix_grid.build` is its only constructor, so
        # the loader rebuilds it from `nside` instead of carrying every derived array.
        # `NodePixelIndex` (the query cache built over a grid) is dropped, never saved.
        if not isinstance(value.nside, int) or value.nside <= 0:
            raise TypeError(f"bad HEALPix nside {value.nside!r} at {path}")
        return {"__healpix_grid__": value.nside}
    if value is None or type(value) in (bool, int, float, str, bytes) or isinstance(value, np.generic):
        return _freeze_scalar(value, path)
    if isinstance(value, np.ndarray):
        arrays[path] = np.ascontiguousarray(value)
        return {"__npy__": path}
    if isinstance(value, (set, frozenset)):
        tag = "__frozenset__" if isinstance(value, frozenset) else "__set__"
        items = sorted((freeze(v, f"{path}#{i}", arrays) for i, v in enumerate(value)), key=repr)
        return {tag: items}
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        cls = type(value)
        return {
            "__dc__": f"{cls.__module__}.{cls.__qualname__}",
            "fields": {f.name: freeze(getattr(value, f.name), f"{path}.{f.name}", arrays) for f in dataclasses.fields(value)},
        }
    if isinstance(value, (list, tuple)):
        if path == "world/stats_history" and isinstance(value, list) and value and all(isinstance(v, dict) for v in value):
            return _freeze_stats_history(value, path, arrays)
        if value and all(dataclasses.is_dataclass(v) and not isinstance(v, type) for v in value):
            if len({type(v) for v in value}) == 1:
                return _freeze_dataclass_list(list(value), path, arrays)
        tag = "__tuple__" if isinstance(value, tuple) else "__list__"
        return {tag: [freeze(v, f"{path}[{i}]", arrays) for i, v in enumerate(value)]}
    if isinstance(value, dict):
        return {"__dict__": [[freeze(k, f"{path}<k{i}>", arrays), freeze(v, f"{path}<{i}>", arrays)] for i, (k, v) in enumerate(value.items())]}
    raise TypeError(f"unencodable {type(value).__name__} at {path}")


def _resolve(dotted: str):
    """Import `a.b.C` by trying the longest importable module prefix first. Only
    dataclass types resolve, and only under `app.`: thaw instantiates the result
    with manifest-controlled keyword arguments, so external classes and callables
    with side effects must fail before import (#596 review, #925)."""
    if not isinstance(dotted, str) or not dotted.startswith("app."):
        raise _corrupt(f"v5 save names a class outside app.: {dotted!r}")
    parts = dotted.split(".")
    for i in range(len(parts) - 1, 0, -1):
        try:
            obj = importlib.import_module(".".join(parts[:i]))
        except ImportError:
            continue
        for part in parts[i:]:
            obj = getattr(obj, part, None)
            if obj is None:
                raise _corrupt(f"v5 save names an unresolved class {dotted!r}")
        if not (isinstance(obj, type) and dataclasses.is_dataclass(obj)):
            raise _corrupt(f"v5 save names a non-dataclass {dotted!r}")
        return obj
    raise _corrupt(f"v5 save names an unresolved class {dotted!r}")


def _thaw_packed(node: dict, zf: zipfile.ZipFile) -> list:
    """Split one packed column back into per-item arrays (`None` exactly where the null
    bitmap says so -- a present-but-empty array keeps its shape)."""
    if node["dtype"] is None:
        return [None] * len(node["lengths"])
    nulls = set(node["nulls"])
    try:
        with zf.open(f"a/{node['__packed__']}.npy") as fh:
            flat = np.load(fh, allow_pickle=False)
    except KeyError as exc:
        raise _corrupt(f"v5 save is missing array {node['__packed__']!r}") from exc
    except ValueError as exc:
        raise _corrupt(f"v5 save holds an unreadable array {node['__packed__']!r}: {exc}") from exc
    dtype = np.dtype(node["dtype"])
    if flat.dtype != dtype:
        raise _corrupt(f"v5 array {node['__packed__']!r} changed dtype {flat.dtype} to {dtype}")
    items, cursor = [], 0
    for i, (length, shape) in enumerate(zip(node["lengths"], node["shapes"])):
        try:
            items.append(None if i in nulls else flat[cursor : cursor + length].reshape(shape))
        except ValueError as exc:
            raise _corrupt(f"v5 array {node['__packed__']!r} item {i} does not fit shape {shape}: {exc}") from exc
        cursor += length
    if cursor != flat.size:
        raise _corrupt(f"v5 array {node['__packed__']!r} has inconsistent offsets")
    return items


def thaw(node, zf: zipfile.ZipFile, plates_by_id: dict | None = None):
    """Rebuild a `freeze`d value, reading arrays from the open zip. Plate references
    (`__plate_ref__`) resolve against `plates_by_id`, so the world dict must thaw after
    the plates are built; a reference with no table (or to an unknown id) is corrupt."""
    if isinstance(node, dict) and set(node) == {"__dc__", "fields"}:
        cls = _resolve(node["__dc__"])
        retired = _RETIRED_FIELDS.get(node["__dc__"], frozenset())
        fields = {k: v for k, v in node["fields"].items() if k not in retired}
        try:
            return cls(**{k: thaw(v, zf, plates_by_id) for k, v in fields.items()})
        except TypeError as exc:
            raise _corrupt(f"v5 dataclass {node['__dc__']!r} changed shape: {exc}") from exc
    if isinstance(node, dict) and set(node) == {"__dclist__", "cols"}:
        cls = _resolve(node["__dclist__"])
        names = [f.name for f in dataclasses.fields(cls)]
        backfill = _BACKFILL_DCLIST_FIELDS.get(node["__dclist__"], frozenset())
        col_names = set(node["cols"])
        missing = set(names) - col_names
        extra = col_names - set(names)
        if extra or not missing.issubset(backfill):
            raise _corrupt(f"v5 dataclass list {node['__dclist__']!r} changed fields")
        cols = {k: _thaw_column(v, zf, plates_by_id) for k, v in node["cols"].items()}
        n_items = len(next(iter(cols.values()))) if cols else 0
        fields_by_name = {f.name: f for f in dataclasses.fields(cls)}
        for k in missing:
            f = fields_by_name[k]
            if f.default is not dataclasses.MISSING:
                cols[k] = [f.default for _ in range(n_items)]
            elif f.default_factory is not dataclasses.MISSING:
                cols[k] = [f.default_factory() for _ in range(n_items)]
            else:
                raise _corrupt(f"v5 dataclass list {node['__dclist__']!r} missing non-default field {k!r}")
        try:
            return [cls(**{k: cols[k][i] for k in names}) for i in range(n_items)]
        except (TypeError, IndexError) as exc:
            raise _corrupt(f"v5 dataclass list {node['__dclist__']!r} changed shape: {exc}") from exc
    if isinstance(node, dict) and len(node) == 1:
        [[tag, payload]] = node.items()
        return _thaw_tagged(tag, payload, node, zf, plates_by_id)
    if isinstance(node, dict):
        raise _corrupt(f"v5 manifest holds a bare dict where a tagged value belongs: {str(node)[:120]}")
    return node


def _thaw_tagged(tag: str, payload, node: dict, zf: zipfile.ZipFile, plates_by_id: dict | None):
    """Rebuild one tagged manifest value. Kept separate so `thaw` stays under the
    complexity cap."""
    if tag == "__plate_ref__":
        if plates_by_id is None or payload not in plates_by_id:
            raise _corrupt(f"v5 save references unknown plate {payload!r}")
        return plates_by_id[payload]
    if tag == "__healpix_grid__":
        if type(payload) is not int or payload <= 0 or payload > MAX_V5_HEALPIX_NSIDE or payload & (payload - 1):
            raise _corrupt(f"v5 save holds a bad HEALPix nside {payload!r}")
        try:
            return healpix_grid.build(payload)
        except Exception as exc:
            raise _corrupt(f"v5 save holds a bad HEALPix nside {payload!r}: {exc}") from exc
    if tag == "__npy__":
        try:
            with zf.open(f"a/{payload}.npy") as fh:
                return np.load(fh, allow_pickle=False)
        except KeyError as exc:
            raise _corrupt(f"v5 save is missing array {payload!r}") from exc
        except ValueError as exc:
            raise _corrupt(f"v5 save holds an unreadable array {payload!r}: {exc}") from exc
    if tag == "__packed__":
        return _thaw_packed(node, zf)
    if tag == "__stats_history__":
        return _thaw_stats_history(payload, zf, plates_by_id)
    if tag == "__nonfinite__":
        return {"nan": math.nan, "inf": math.inf, "-inf": -math.inf}[payload]
    if tag == "__np_scalar__":
        return np.dtype(payload["dtype"]).type(payload["value"])
    if tag in ("__list__", "__tuple__"):
        items = [thaw(v, zf, plates_by_id) for v in payload]
        return tuple(items) if tag == "__tuple__" else items
    if tag in ("__set__", "__frozenset__"):
        items = [thaw(v, zf, plates_by_id) for v in payload]
        try:
            return frozenset(items) if tag == "__frozenset__" else set(items)
        except TypeError as exc:
            raise _corrupt(f"v5 set holds an unhashable item: {exc}") from exc
    if tag == "__dict__":
        try:
            return {thaw(k, zf, plates_by_id): thaw(v, zf, plates_by_id) for k, v in payload}
        except TypeError as exc:
            raise _corrupt(f"v5 dict holds an unhashable key: {exc}") from exc
    raise _corrupt(f"v5 manifest holds an unknown tag {tag!r}")


def _pack_stats_series(
    values: list,
    field_path: str,
    float_cols: list[np.ndarray],
    int_cols: list[np.ndarray],
    arrays: dict,
) -> dict:
    """Encode one 1D column of stats_history into the shared float64/int64 2D array or JSON fallback."""
    missing = [i for i, v in enumerate(values) if v is _MISSING]
    nulls = [i for i, v in enumerate(values) if v is None]
    present = [v for v in values if v is not _MISSING and v is not None]
    if present and all(type(v) is float for v in present):
        col_idx = len(float_cols)
        float_cols.append(np.array([v if (v is not _MISSING and v is not None) else 0.0 for v in values], dtype=np.float64))
        spec: dict = {"kind": "float", "col": col_idx}
    elif present and all(type(v) is int and _INT64_MIN <= v <= _INT64_MAX for v in present):
        col_idx = len(int_cols)
        int_cols.append(np.array([v if (v is not _MISSING and v is not None) else 0 for v in values], dtype=np.int64))
        spec = {"kind": "int", "col": col_idx}
    else:
        items = [freeze(v, f"{field_path}[{i}]", arrays) if v is not _MISSING else None for i, v in enumerate(values)]
        spec = {"kind": "json", "values": items}
        if missing:
            spec["missing"] = missing
        return spec
    if missing:
        spec["missing"] = missing
    if nulls:
        spec["nulls"] = nulls
    return spec


def _freeze_stats_history(history: list[dict], path: str, arrays: dict) -> dict:
    """Pack `World.stats_history` into columnar `.npy` array members instead of repeating
    every stat key as JSON dict entries in `manifest.json` (#936)."""
    float_cols: list[np.ndarray] = []
    int_cols: list[np.ndarray] = []
    fields_spec: list[dict] = []
    top_keys = list(dict.fromkeys(k for s in history for k in s))
    for key in top_keys:
        values = [s[key] if key in s else _MISSING for s in history]
        present = [v for v in values if v is not _MISSING and v is not None]
        if present and all(type(v) is dict for v in present) and all(isinstance(k, str) for d in present for k in d):
            subkeys = list(dict.fromkeys(k for d in present for k in d))
            subfields = []
            for sk in subkeys:
                subvals = [v[sk] if (isinstance(v, dict) and sk in v) else _MISSING for v in values]
                subspec = _pack_stats_series(subvals, f"{path}.{key}.{sk}", float_cols, int_cols, arrays)
                subspec["name"] = sk
                subfields.append(subspec)
            entry: dict = {"name": key, "kind": "dict", "subfields": subfields}
            missing = [i for i, v in enumerate(values) if v is _MISSING]
            nulls = [i for i, v in enumerate(values) if v is None]
            if missing:
                entry["missing"] = missing
            if nulls:
                entry["nulls"] = nulls
            fields_spec.append(entry)
        else:
            spec = _pack_stats_series(values, f"{path}.{key}", float_cols, int_cols, arrays)
            spec["name"] = key
            fields_spec.append(spec)
    if float_cols:
        arrays[f"{path}.float64"] = np.column_stack(float_cols)
    if int_cols:
        arrays[f"{path}.int64"] = np.column_stack(int_cols)
    return {
        "__stats_history__": {
            "path": path,
            "length": len(history),
            "float_cols": len(float_cols),
            "int_cols": len(int_cols),
            "fields": fields_spec,
        }
    }


def _load_stats_table(zf: zipfile.ZipFile, entry: str, expected_shape: tuple[int, int], expected_dtype: np.dtype) -> np.ndarray:
    try:
        with zf.open(f"a/{entry}.npy") as fh:
            arr = np.load(fh, allow_pickle=False)
    except KeyError as exc:
        raise _corrupt(f"v5 save is missing array {entry!r}") from exc
    except ValueError as exc:
        raise _corrupt(f"v5 save holds an unreadable array {entry!r}: {exc}") from exc
    if arr.shape != expected_shape or arr.dtype != expected_dtype:
        raise _corrupt(f"v5 stats_history array {entry!r} shape/dtype mismatch: {arr.shape} {arr.dtype}")
    return arr


def _unpack_stats_series(
    spec: dict,
    n: int,
    float_arr: np.ndarray | None,
    int_arr: np.ndarray | None,
    zf: zipfile.ZipFile,
    plates_by_id: dict | None,
) -> list:
    kind = spec["kind"]
    nulls = set(spec.get("nulls", ()))
    if kind == "float":
        col = float_arr[:, spec["col"]].tolist()
        return [None if i in nulls else col[i] for i in range(n)]
    if kind == "int":
        col = int_arr[:, spec["col"]].tolist()
        return [None if i in nulls else col[i] for i in range(n)]
    if kind == "json":
        missing = set(spec.get("missing", ()))
        vals = spec["values"]
        if len(vals) != n:
            raise _corrupt("v5 stats_history json column length mismatch")
        return [None if i in missing else thaw(vals[i], zf, plates_by_id) for i in range(n)]
    raise _corrupt(f"v5 stats_history unknown column kind {kind!r}")


def _thaw_stats_history(payload: dict, zf: zipfile.ZipFile, plates_by_id: dict | None) -> list[dict]:
    """Rebuild `World.stats_history` from its columnar `.npy` array members."""
    n = payload["length"]
    n_float = payload["float_cols"]
    n_int = payload["int_cols"]
    if type(n) is not int or n < 0 or type(n_float) is not int or n_float < 0 or type(n_int) is not int or n_int < 0:
        raise _corrupt("v5 stats_history header has invalid counts")
    path = payload["path"]
    float_arr = _load_stats_table(zf, f"{path}.float64", (n, n_float), np.dtype(np.float64)) if n_float else None
    int_arr = _load_stats_table(zf, f"{path}.int64", (n, n_int), np.dtype(np.int64)) if n_int else None
    snapshots: list[dict] = [{} for _ in range(n)]
    for field_spec in payload["fields"]:
        name = field_spec["name"]
        if field_spec["kind"] == "dict":
            missing = set(field_spec.get("missing", ()))
            nulls = set(field_spec.get("nulls", ()))
            dicts: list = [None if i in nulls else (_MISSING if i in missing else {}) for i in range(n)]
            for subspec in field_spec["subfields"]:
                subname = subspec["name"]
                submissing = set(subspec.get("missing", ()))
                subvals = _unpack_stats_series(subspec, n, float_arr, int_arr, zf, plates_by_id)
                for i in range(n):
                    if dicts[i] is not None and dicts[i] is not _MISSING and i not in submissing:
                        dicts[i][subname] = subvals[i]
            for i in range(n):
                if dicts[i] is not _MISSING:
                    snapshots[i][name] = dicts[i]
        else:
            missing = set(field_spec.get("missing", ()))
            vals = _unpack_stats_series(field_spec, n, float_arr, int_arr, zf, plates_by_id)
            for i in range(n):
                if i not in missing:
                    snapshots[i][name] = vals[i]
    return snapshots


def _thaw_column(col, zf: zipfile.ZipFile, plates_by_id: dict | None = None) -> list:
    if isinstance(col, dict) and set(col) == {"__packed__", "dtype", "lengths", "shapes", "nulls"}:
        return _thaw_packed(col, zf)
    if isinstance(col, list):
        return [thaw(v, zf, plates_by_id) for v in col]
    raise _corrupt(f"v5 dataclass-list column changed shape: {str(col)[:120]}")


def _corrupt(reason: str) -> Exception:
    """`persistence.CorruptSaveError`, imported lazily: this module is imported by
    `persistence`, so a module-level import would be circular."""
    from .persistence import CorruptSaveError

    return CorruptSaveError(reason)


def _unsupported(reason: str) -> Exception:
    from .persistence import UnsupportedSaveVersionError

    return UnsupportedSaveVersionError(reason)


def _validate_v5_zip_sizes(zf: zipfile.ZipFile) -> None:
    """Refuse declared ZIP expansion before reading even the manifest (#925)."""
    infos = zf.infolist()
    total_size = sum(info.file_size for info in infos)
    if total_size > MAX_V5_UNCOMPRESSED_BYTES:
        raise _corrupt(f"v5 save expands beyond the {MAX_V5_UNCOMPRESSED_BYTES}-byte limit")
    try:
        manifest_size = zf.getinfo("manifest.json").file_size
    except KeyError as exc:
        raise _corrupt("v5 save is missing manifest.json") from exc
    if manifest_size > MAX_V5_MANIFEST_BYTES:
        raise _corrupt(f"v5 manifest exceeds the {MAX_V5_MANIFEST_BYTES}-byte limit")


def is_v5(data: bytes) -> bool:
    """Whether `data` is a v5 zip save (rather than a pickled v1-v4 save)."""
    return data[:4] == b"PK\x03\x04"


def is_v5_file(file: BinaryIO) -> bool:
    """`is_v5` for an open binary file: peeks at the zip magic, then rewinds, so the
    loader that runs next still sees the whole stream. The file must be seekable."""
    magic = file.read(4)
    file.seek(0)
    return is_v5(magic)


def save_world_v5(world: World, *, profile: str, name: str | None = None, compress: bool = False) -> bytes:
    """Serialize `world` as a v5 zip (`manifest.json` plus one `.npy` per array).
    `default` (user saves, checkpoints) drops the erosion cache; `exact`
    (replay-log records) keeps it too, so a replay re-steps exactly including its
    debug views; default/exact profiles omit hydrology only when it refers to a retired
    plate after a climate-disabled merge (#1150). `compact`
    additionally drops the step-read caches for a smaller file whose first post-load
    step rebuilds them as it goes (approximately, not
    identically -- see `persistence.save_compact_bytes`). Unserializable derived
    scratch is dropped by all three profiles; the default and exact profiles keep
    every other cache so a post-load step lands on identical state (H9). `name`
    is record metadata, not world state: the manifest carries it (see
    `persistence.load_world_name`) so an import can restore the planet's display
    name, but the loader ignores it -- an older build reads a named save fine
    and just drops the name (#652). Only File > Save passes one; checkpoints
    stay nameless so their bytes don't churn with renames. `compress` deflates the
    entries (see below); the caller chooses because a replay-log record is written
    before every logged step, where the extra seconds per save would add up."""
    from . import sparse_quad_patch
    from .persistence import world_surface
    from .sparse_quad_patch import PlateWithSparseQuadPatch

    # v5 never holds line-backed plates: they only exist transiently while an old save
    # converts on load. `world_surface` refuses a mixed world with the same message the
    # pickle path always raised.
    surface = world_surface(world)
    if surface == "lines":
        raise _corrupt("v5 saves cannot hold line-backed plates")
    drop = _drop_for(profile=profile)
    cache = world.hydrology_cache
    if cache is not None:
        live_plate_ids = {plate.plate_id for plate in world.plates}
        if any(plate.plate_id not in live_plate_ids for plate in cache.plates_in_order):
            drop = drop | _RETIRED_HYDROLOGY_DROP
    skip = set(PlateWithSparseQuadPatch._TOPOLOGY_CACHES) | set(PlateWithSparseQuadPatch._GEOMETRY_CACHES)
    arrays: dict[str, np.ndarray] = {}
    plates = []
    for i, plate in enumerate(world.plates):
        state = {k: freeze(v, f"plates/{i}/{k}", arrays) for k, v in vars(plate).items() if k not in skip}
        state["_plate_surface_version"] = sparse_quad_patch.QUAD_SURFACE_FORMAT_VERSION
        plates.append(state)
    manifest = {
        "format": FORMAT,
        "version": VERSION,
        "surface": surface,
        "plates": plates,
        # "plates" itself is excluded here: it rides in the per-plate list above.
        "world": {k: freeze(v, f"world/{k}", arrays) for k, v in vars(world).items() if k not in drop and k != "plates"},
    }
    if name is not None:
        manifest["name"] = name
    buf = io.BytesIO()
    # Deflate (level 6) shrinks a save to about 30% (27-33% on a young, a mature and a
    # 355 MB world; level 9 gains under 1% for 4x the time, lzma is 4-5 points smaller but
    # an uncommon zip method). `zipfile` reads either method, so old stored saves still load.
    method, level = (zipfile.ZIP_DEFLATED, COMPRESSLEVEL) if compress else (zipfile.ZIP_STORED, None)
    with zipfile.ZipFile(buf, "w", method, compresslevel=level) as zf:
        zf.writestr("manifest.json", json.dumps(manifest))
        for path in sorted(arrays):
            # Write straight into the zip: `np.save` streams header-then-data, so the
            # unseekable entry works and each array is copied once, not twice (#596).
            with zf.open(f"a/{path}.npy", "w") as entry:
                np.save(entry, arrays[path], allow_pickle=False)
    return buf.getvalue()


def load_world_v5(data: bytes, *, enforce_size_limits: bool = False) -> World:
    """The `World` in v5 bytes. Raises `CorruptSaveError` for anything that is not a
    readable v5 save and `UnsupportedSaveVersionError` for a newer v5 or a plate
    surface format this build does not read. Never loads partially."""
    from .persistence import SaveFormatError

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            return _load_world_v5_from_zip(zf, enforce_size_limits=enforce_size_limits)
    except Exception as exc:
        if isinstance(exc, SaveFormatError):
            raise
        raise _corrupt(f"not a readable mantle-bloom save ({type(exc).__name__}: {exc})") from exc


def load_world_v5_file(file: BinaryIO, *, enforce_size_limits: bool = False) -> World:
    """`load_world_v5` from an already-open binary file: entries stream from disk, so
    a large save never sits in RAM as bytes alongside the world it builds (see
    `persistence.load_world_file`). Same errors, same validation. The file is read
    from its current position and must stay open for the call."""
    from .persistence import SaveFormatError

    try:
        with zipfile.ZipFile(file) as zf:
            return _load_world_v5_from_zip(zf, enforce_size_limits=enforce_size_limits)
    except Exception as exc:
        if isinstance(exc, SaveFormatError):
            raise
        raise _corrupt(f"not a readable mantle-bloom save ({type(exc).__name__}: {exc})") from exc


def _load_world_v5_from_zip(zf: zipfile.ZipFile, *, enforce_size_limits: bool = False) -> World:
    """The manifest/plates/world body of `load_world_v5`, shared by the bytes and
    file entry points, which differ only in where the zip streams from."""
    from .sparse_quad_patch import (
        LEGACY_QUAD_SURFACE_FORMAT_VERSIONS,
        QUAD_SURFACE_FORMAT_VERSION,
        PlateWithSparseQuadPatch,
    )

    from .persistence import SaveFormatError

    try:
        if enforce_size_limits:
            _validate_v5_zip_sizes(zf)
        manifest = json.loads(zf.read("manifest.json"))
    except Exception as exc:
        raise _corrupt(f"not a readable mantle-bloom save ({type(exc).__name__}: {exc})") from exc
    if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
        raise _corrupt(f"not a mantle-bloom save (format {manifest.get('format')!r})" if isinstance(manifest, dict) else "not a mantle-bloom save")
    version = manifest.get("version")
    if version != VERSION:
        raise _unsupported(f"unsupported save format version {version!r}; this build reads v5 plates in 1-{QUAD_SURFACE_FORMAT_VERSION}")
    if manifest.get("surface") not in SURFACES:
        raise _corrupt(f"save declares unknown surface {manifest.get('surface')!r}")
    try:
        plates = []
        for state in manifest["plates"]:
            # The writer always emits an int (QUAD_SURFACE_FORMAT_VERSION); a
            # missing, null or non-int version is tampering, not a newer
            # format, so it is corrupt rather than unsupported (#596 review).
            plate_version = state.get("_plate_surface_version")
            if type(plate_version) is not int:
                raise _corrupt("v5 plate entry is missing its surface version")
            if plate_version != QUAD_SURFACE_FORMAT_VERSION and plate_version not in LEGACY_QUAD_SURFACE_FORMAT_VERSIONS:
                raise _unsupported(
                    f"unsupported sparse quad surface format version {plate_version!r}; "
                    f"this build reads versions 1-{QUAD_SURFACE_FORMAT_VERSION}"
                )
            plate = PlateWithSparseQuadPatch.__new__(PlateWithSparseQuadPatch)
            plate.__dict__.update({k: thaw(v, zf) for k, v in state.items() if k != "_plate_surface_version"})
            plate._reset_caches()
            plate._validate_leaf_topology()
            plates.append(plate)
        # Plate references elsewhere (see `HydrologyFields.plates_in_order`) re-link to
        # the loaded plates by id, so the cache reads the world's own plates.
        plates_by_id = {plate.plate_id: plate for plate in plates}
        if len(plates_by_id) != len(plates):
            raise _corrupt("v5 save holds two plates with one id")
        world_dict = {k: thaw(v, zf, plates_by_id) for k, v in manifest["world"].items()}
        actual = "empty" if not plates else "quad"
        if manifest.get("surface") != actual:
            raise _corrupt(f"save declares a {manifest.get('surface')!r} world but holds a {actual!r} one")
    except Exception as exc:  # noqa: BLE001 - every unreadable shape maps to CorruptSaveError
        if isinstance(exc, SaveFormatError):
            raise
        raise _corrupt(f"v5 save contradicts itself ({type(exc).__name__}: {exc})") from exc
    world = World.__new__(World)
    world.__dict__.update(world_dict)
    world.plates = plates
    for name in _SAVE_DROP | _STEP_CACHES | _DERIVED_SCRATCH:
        world.__dict__.setdefault(name, None)
    # Clamp legacy out-of-range planet scalars before any load-time climate rebuild.
    from .persistence import _migrate_legacy_planet_ranges

    _migrate_legacy_planet_ranges(world)
    # Inconsistent arrays surface here, not as raw compute errors: the loader either
    # returns a whole world or raises `CorruptSaveError` (#596 review).
    try:
        _rebuild_climate(world)
    except Exception as exc:
        from .persistence import SaveFormatError

        if isinstance(exc, SaveFormatError):
            raise
        raise _corrupt(f"v5 save has inconsistent arrays: {exc}") from exc
    return world


def _rebuild_climate(world: World) -> None:
    """Recompute `climate_cache` for a save that was stepped, so the first post-load
    step's transpiration reads a real field instead of the zeros path. A never-stepped
    world (`hydrology_cache_step is None`) keeps the empty-cache signal its readers
    rely on, as does a stepped world the record profile saved with its cache."""
    if world.climate_cache is not None or world.hydrology_cache_step is None or not world.plates:
        return
    from .hydroclimate import climate

    world.climate_cache = climate.compute_climate(world, *climate.grid_dimensions(world.climate_density))

