# #1184 step 1: the render and simulation import cycle

Step 1 of [#1184](https://github.com/adubey/mantle-bloom/issues/1184) removes the import
edges from simulation code into the rendering bridge. Rendering now depends on simulation and
never the reverse. Every count below is a static replay through the affected-test selector's
own import parser, not a measured runtime.

Reproduce with [`bin/debug/affected_test_graph.py`](../../bin/debug/affected_test_graph.py).
Trees other than this checkout are `git archive <rev> backend/app backend/unit_tests
bin/list_affected_tests.py` extracts:

```bash
backend/.venv/bin/python bin/debug/affected_test_graph.py \
    --cohort analysis/issue1184/cohort.json --tree <6af657a7e0 extract> --tree <ccaec7e4 extract> --tree .
```

[`cohort.json`](cohort.json) holds the changed `backend/` paths of the 30 merged PRs from the
#1184 report. At the pinned baseline, the replay reproduces every count in that report.

## Graph before

At `6af657a7e0` the largest mutually reachable group has 61 app modules. It holds world
generation and stepping, climate, hydrology, persistence, and the image renderer. Inside the
group, simulation code reaches rendering through two edges:

```mermaid
flowchart LR
    hydrology["hydroclimate.hydrology"] -- "spill path" --> rr["_render_rust"]
    biomes["hydroclimate.biomes"] -- "EDT, biome blend, relief shade" --> rr
    rr -- "snapshot assembly" --> ri["render_image"]
    ri --> world["world"]
    world --> hydrology
    world --> biomes
```

`hydrology._spill_path` and the `biomes` grid helpers imported `_render_rust` lazily for its
native kernels. `_render_rust` imports `render_image` to build snapshots, and `render_image`
imports `world`, which imports hydrology. So an edit to any rendering module selected the
same 99 of 132 test files as an edit to `world.py`.

PR [#1186](https://github.com/adubey/mantle-bloom/pull/1186) (`main` at `ccaec7e4`, this branch's base) splits
web tests and adds `contact_fronts` from `main`. The group grows to 62 modules, and a render
edit selects 106 of 148 files.

## Graph after

Two adapters in `hydroclimate/` now hold the kernels simulation code calls. Each imports only
`mantle_bloom_rust` and NumPy:

- `_spill_path_rust.spill_path`: CSR neighbour graph, elevation, ocean mask, endpoints,
  ceiling and node limit. `hydrology._spill_path` keeps the reference search and chooses
  between it and the kernel (`_spill_path_can_use_rust`), including the monkeypatch guard
  `_render_rust` used to hold.
- `_biomes_rust`: `grid_edt`, `smooth_biome_field_blend` and `biome_relative_shade_factor`.
  `biomes` dispatches to it as before.

`_render_rust` keeps snapshot construction, image rendering, `fill_rects` and the render
availability check.

```mermaid
flowchart LR
    hydrology["hydroclimate.hydrology"] --> sp["hydroclimate._spill_path_rust"]
    biomes["hydroclimate.biomes"] --> br["hydroclimate._biomes_rust"]
    ri["render_image"] --> rr["_render_rust"]
    rr --> hydrology
    ri --> world["world"]
    world --> hydrology
    world --> biomes
    sp --> ext[("mantle_bloom_rust")]
    br --> ext
    rr --> ext
```

The largest group falls to 56 modules. Six leave it: `render_image`, `_render_rust`,
`map_overlays` and `flow_arrows`, which no module inside it now imports, and
`hydroclimate.biomes` and `hydroclimate.coastline`, which only reached the group back through
`_render_rust`.

| Edit to | Baseline `6af657a7e0` (132 files) | `ccaec7e4`, after #1186 (148) | This branch (150) |
|---|---:|---:|---:|
| `render_image.py`, `_render_rust.py`, `map_overlays.py` | 99 | 106 | 23 |
| `world.py`, `hydrology.py`, `_spill_path_rust.py` | 99 | 106 | 106 |
| `biomes.py`, `_biomes_rust.py` | 99 | 106 | 108 |
| `main.py` | 11 | 9 | 9 |

The 23 files a render edit selects are the render tests (`test_render_image`,
`test_render_rust`, `test_map_overlays`, `test_globe_mesh`, `test_map_layer_data`,
`test_surface_parity`, `test_animation_job`, `test_client_animation`), the full-app and
registry tests (`test_main`, `test_web_assembly`, `test_*_integration`, `test_world_registry`,
`test_session_checkpoint`, `test_review_fixes`, `test_range_api`), and tests that import
`render_image` directly (`test_persistence`, `test_npz_save`, `test_legacy_conversion`,
`test_date_saved_world`, `test_river_substeps`).

Hydrology and climate edits still select about 106 files, as the #1184 report predicted. That
part of the group is world stepping itself and is not changed by this step. A `world.py` edit
no longer selects `test_biomes.py`, and now selects `test_spill_path_rust.py`. A biome edit
still reaches the group through its importers, such as climate, and also selects the two
adapter test files.

## Cohort replay

Selected test files per PR. `*` marks the selector's full-suite fallback (a dependency pin
changed).

| PR | Baseline | After #1186 | This branch |
|---|---:|---:|---:|
| [#1182](https://github.com/adubey/mantle-bloom/pull/1182) | 99 | 106 | 23 |
| [#1167](https://github.com/adubey/mantle-bloom/pull/1167) | 99 | 106 | 23 |
| [#1165](https://github.com/adubey/mantle-bloom/pull/1165) | 99 | 106 | 23 |
| [#1158](https://github.com/adubey/mantle-bloom/pull/1158) | 99 | 107 | 25 |
| [#1133](https://github.com/adubey/mantle-bloom/pull/1133) | 99 | 108 | 27 |
| [#1164](https://github.com/adubey/mantle-bloom/pull/1164) | 109 | 116 | 118 |
| [#1163](https://github.com/adubey/mantle-bloom/pull/1163) | 12 | 10 | 10 |
| [#1118](https://github.com/adubey/mantle-bloom/pull/1118) | 132\* | 148\* | 150\* |
| 22 other PRs | unchanged by this step | | |
| Median of 30 | 99 | 106 | 106 |
| PRs at 90 or more | 24 | 24 | 19 |

The five rendering and map-layer PRs fall from 106 or more to 23 to 27 files. #1133 is at 27
because it also edited `hosted.py`, `public_view.py` and three web test files; its
`render_image.py` and `map_overlays.py` edits alone select 23. #1164 rises by two because its
edits now also select the two adapter test files. The median does not
move because most PRs in the cohort edit world stepping, climate or hydrology.

## Behavior kept

- **Rust/Python parity:** `test_biomes_rust.py` and `test_spill_path_rust.py` test the
  adapters against the Python reference algorithms directly, including tied elevations,
  out-of-range ids, NaN elevations, the spill ceiling, the node limit and an unreachable
  target. Render parity tests in `test_render_rust.py` turn off all three bridges
  (`_force_python`) to compare against an all-Python image.
- **Missing native export:** each adapter checks only the exports it calls. It logs the
  stale-build warning and falls back to Python. `_render_rust` checks only the render
  exports. Before this change one missing export of any kind turned off all of them together.
  The two can only differ on a partly stale build.
- **`MANTLE_BLOOM_DISABLE_RUST=1`:** turns off all three bridges
  (`test_disable_rust_env_falls_back_cleanly`).
- **Monkeypatch guards:** a test that replaces `hydrology._spill_pass_level` or
  `hydrology._fewest_hops_path` still routes spill paths through the replacement.
  `biomes._can_use_rust_biomes` keeps its guards.
