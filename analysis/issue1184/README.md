# #1184 steps 1 and 3: the render cycle and contract-only test files

Step 1 is below; [step 3](#step-3-contract-tests-out-of-the-cycle) follows it.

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

## Step 3: contract tests out of the cycle

Step 3 splits broad test modules so that tests over supplied arrays sit in files that import
only leaf modules. Splitting a test file narrows selection only when its contract half avoids
the large group: a file that imports any group member is selected by every edit to every
member. So the split comes with small source moves that give the contract tests a leaf to
import. Counts are static replays against `6a90573b` (`main` after step 1). Each count gives
test files, with collected test cases in parentheses:

```bash
# <base> is a checkout of 6a90573b with its own backend/.venv.
(cd <base>/backend && .venv/bin/python -m pytest --collect-only -q) > base.txt
(cd backend && .venv/bin/python -m pytest --collect-only -q) > branch.txt
backend/.venv/bin/python bin/debug/affected_test_graph.py --cohort analysis/issue1184/cohort.json \
    --tree <base> --collected base.txt --tree . --collected branch.txt
```

### Source moves

| New leaf | Taken from | Tests over it |
|---|---|---|
| `globe_mesh_core`: triangulation, mesh edges, lake shore field, nearest fill, `encode_payload` over a mesh, attributes and header values | `globe_mesh` (keeps the mesh cache, world sampling, palette and an `encode(world, …)` wrapper, and re-exports the rest) | `test_globe_mesh_core.py` |
| `hydroclimate.climate_grid`: grid sizes, density choices, `build_grid`, `grid_cell_indices` | `climate` (re-exports them) | `test_climate_grid.py` |
| `hydroclimate.insolation`: solar constants, annual insolation, heating index, land and water temperature ranges | `climate` (re-exports them) | `test_insolation.py` |
| `client_frames`: `ClientFrameExchange`, `FrameUploadError` | `client_animation` (re-exports `FrameUploadError`) | `test_client_frames.py` |
| `surface_parity_renders.render_views` | `surface_parity` (now takes `render_views=` from its caller) | `test_surface_parity.py` |

Two import edges change without a new module:

- `climate_wind` imports `climate_grid` and `insolation` rather than `climate`. It was the
  seasonal wind kernel's only route into the group.
- `lithosphere` declares the two `Plate` methods it calls as a local `PlateColumns` Protocol
  rather than importing `plates` under `TYPE_CHECKING`. The selector follows type-only
  imports.

The largest group falls from 56 to 47 modules. Leaving it: `climate_wind`, `climate_moisture`,
`lithosphere`, `rheology`, `rift_lines`, `rift_strength`, `shortening`, `terranes` and
`thin_shell`.

### Test splits

| Before | After |
|---|---|
| `test_globe_mesh.py` (21 tests) | `test_globe_mesh_core.py`: triangulation, edges, encoder and the shared golden fixture over a hand-built octahedron. `test_globe_mesh.py`: sampling a generated world, the palette, and an `encode(world, …)` check against the same fixture. Both share `globe_fixtures.py` |
| `test_render_rust.py` (37) | `test_render_rust.py`: kernel parity and fallbacks. `test_render_snapshot.py`, `test_render_animation.py`, `test_render_routes.py`. Stepped-world fixtures in `render_fixtures.py` |
| `test_hydrology.py` (193 cases) | `test_hydrology.py`: 96 array and field contracts, 0.4 s serial. `test_hydrology_world.py`: 97 generated- and stepped-world cases, 16.5 s |
| `test_climate.py` grid and insolation tests | `test_climate_grid.py`, `test_insolation.py` |
| `test_client_animation.py` exchange tests | `test_client_frames.py` |
| `test_persistence.py` legacy-save render loop | `test_render_image.py` |

The lake spill assertion moved from a hydrology world test to
`test_inspector_payloads.py`, beside the other `lake_basin_summary` checks, as a
supplied-arrays test. `bin/debug/build_earth_save.py` now maps to `test_build_earth_save.py`
in the selector's `EXTRA_TEST_DEPENDENCIES`. Its numerical checks already sat beside their
helpers, and its end-to-end save test is unchanged.

The suite collects 3,333 tests against 3,327 at the baseline. Every baseline test id is still
collected except one renamed globe encoder test. The six new tests cover:

- an empty mesh;
- the golden fixture's palette;
- an unknown globe field;
- a lake's spill;
- the injected surface-parity renderer;
- legacy-save rendering, which moved from `test_persistence.py`.

### Selection

| Edit to | Baseline | This branch |
|---|---:|---:|
| `render_image.py`, `_render_rust.py`, `map_overlays.py` | 23 (758) | 17 (535) |
| `globe_mesh.py` | 10 (377) | 10 (334) |
| `globe_mesh_core.py` | | 11 (346) |
| `client_animation.py` | 13 (383) | 10 (329) |
| `hydro_inspector.py` | 11 (551) | 10 (325) |
| `main.py` | 9 (356) | 9 (322) |
| `world.py`, `hydrology.py`, `climate.py`, `persistence.py` | 106 (2,732) | 100 (2,604) |
| `climate_wind.py` | 106 (2,732) | 102 (2,619) |
| `lithosphere.py` | 106 (2,732) | 107 (2,696) |

A render edit no longer selects `test_persistence`, `test_npz_save`, `test_legacy_conversion`,
`test_date_saved_world`, `test_river_substeps`, `test_session_checkpoint`,
`test_world_registry`, `test_surface_parity` or `test_animation_job`. It now selects the three
new render files. A `world.py` edit no longer selects the climate wind and moisture tests, the
five lithosphere-mechanics tests, `test_g1_world_checks`, `test_build_earth_save` or
`test_animation_job`. Edits to the leaves themselves select about as much as before, because
the group imports them. A leaf edit can select one file more than a `world.py` edit (as
`lithosphere.py` does): the leaf's own test file stays selected, and the group still reaches
the leaf.

Cohort replay of the 30 PRs:

| PR | Baseline | This branch |
|---|---:|---:|
| [#1182](https://github.com/adubey/mantle-bloom/pull/1182) | 23 (758) | 17 (535) |
| [#1167](https://github.com/adubey/mantle-bloom/pull/1167) | 23 (758) | 20 (552) |
| [#1165](https://github.com/adubey/mantle-bloom/pull/1165) | 23 (758) | 17 (535) |
| [#1158](https://github.com/adubey/mantle-bloom/pull/1158) | 25 (853) | 19 (630) |
| [#1133](https://github.com/adubey/mantle-bloom/pull/1133) | 27 (869) | 23 (656) |
| [#1163](https://github.com/adubey/mantle-bloom/pull/1163) | 10 (377) | 10 (334) |
| [#1164](https://github.com/adubey/mantle-bloom/pull/1164) | 118 (2,877) | 122 (2,858) |
| [#1118](https://github.com/adubey/mantle-bloom/pull/1118) | 150\* (3,327) | 158\* (3,333) |
| 17 PRs that edit world stepping, climate or hydrology | 106 to 114 | 100 to 108, 113 to 128 fewer cases each |
| 5 PRs that edit no group member | unchanged | unchanged |
| Median of 30 | 106 (2,732) | 100 (2,604) |
| Total cases over 30 | 57,649 | 54,453 |
| PRs at 90 files or more | 19 | 19 |

All five rendering and map-layer PRs now select at most 25 files, the target in step 4.
#1164 rises by four files: its edits reach both halves of the split hydrology and render
modules. It still selects 19 fewer cases. #1118 changed a dependency pin, so it selects the
full suite.

### Wall time

One machine, both trees' own venvs with the native extension built, run one after another
with `pytest -n 2 --durations=15` over each tree's own selection:

| Selection | Baseline | This branch |
|---|---:|---:|
| `render_image.py` edit | 23 files, 758 tests, 412 s | 17 files, 535 tests, 329 s |
| `world.py` edit | 106 files, 2,732 tests, 784 s | 100 files, 2,604 tests, 794 s |

A render edit runs 20% faster. Serial times of the files it drops: `test_persistence` 92 s,
`test_npz_save` 34 s, `test_legacy_conversion` 24 s, `test_world_registry` 16 s,
`test_river_substeps` 10 s, `test_date_saved_world` 7 s, `test_surface_parity` 6 s; the rest under
a second. A `world.py` edit's run is unchanged within noise: the ten files it drops are fast
contract tests, 1.3 s serially in all. The world-edit cost sits in tests that step real worlds
(`test_faults`, `test_tuning_knobs`, `test_atmosphere_cfd` and the like), which a world edit
should select.

One test sets the floor at two workers for both selections:
`test_render_rust.py::test_disable_rust_env_falls_back_cleanly` takes 116 to 121 s in every
arm, because it renders and steps with every native bridge turned off. It is the largest single
item in either selection and a candidate for a separate change.

The full suite took 13 min 48 s at `-n 2`. 3,332 tests passed. The other, in `test_main`, read
`globe_mesh.MAGIC`; it now reads `globe_mesh_core.MAGIC` and passes.

### Not changed

- **`world.py`:** nothing moved. Dropping `world` imports would not take `client_animation`,
  `map_layer_data` or `world_registry` out of the group, because each also imports
  `persistence` or `hydrology`. No test file imports `world` only for a constant.
- **Hydrology selection:** both halves still import `hydrology`, which is in the group, so a
  hydrology edit selects the same files. The split buys run time: the contract half runs in
  0.4 s serial. Selection would narrow only if the routing and depression kernels moved into
  a leaf module, a larger change than this step.
- **Golden fixture:** `encode_payload` writes the same header keys in the same order, so
  `frontend/tests/fixtures/globe_mesh_v1.bin` is byte-identical. Regenerating it with
  `python -m unit_tests.test_globe_mesh` reproduces the committed bytes.
- **Helper files:** `globe_fixtures.py` and `render_fixtures.py` are not `test_*.py` files.
  An edit to either one selects the full suite through the selector's fallback.

### Rust changes

The selector used to count any change under `backend/rust/` as a change to
`_glacier_rust.py`. That reached most Rust callers only while they sat in the large group, so
moving modules out of it (steps 1 and 3) dropped their tests from Rust edits.
`rust_dependents` in `bin/list_affected_tests.py` now follows the edited source file, the Rust
files that use it, the exports `lib.rs` registers from those, and the app modules and tests
that name them. `lib.rs`, Cargo files and a source nothing in Python names count as every
Rust caller.

| Edit under `backend/rust/` | Test files |
|---|---:|
| `src/healpix_wind_probe.rs` | 1 |
| `src/range.rs` | 10 |
| `src/flow_arrows.rs` | 18 |
| each other source file | 100 to 107 |
| `src/lib.rs`, `Cargo.toml` | 115 |

Most stay broad because their Python callers are in the large group. The change is mainly one
of coverage: for example, a `render` edit now selects `test_biomes_rust.py`, and an
`lfpm.rs` edit selects `test_lfpm.py`. `test_every_native_export_is_traceable` fails if
`lib.rs` gains a registration the selector can't parse, or a module whose exports no Python
file names.

## Closing: the lesson and app edges

Lesson code and tests added since step 3 had widened a `render_image.py` edit from 17 files to 34
on `main` (the issue's 31 was measured earlier, at `cf6c32d2`). The timing and full-suite runs below
name the commits they measured.

### What changed

- `LessonStore` takes its PNG renderer from `main.py` (`_create_lesson_store`), and the melting
  lesson's button projection moved to the `sphere_projection` leaf, so neither imports
  `render_image`.
- The elevation colour ramp moved to the `elevation_palette` leaf, which `section_explorer`
  (added on `main` during this work) imports in place of the renderer.
- Real-renderer lesson cases moved to `test_lesson_render.py`, the snapshot case to
  `test_render_snapshot.py`, and every lesson case that loads `app.hosted` or `app.main`,
  including the two subprocess ones, to `test_lesson_hosted.py`. Three compute-thread cases
  from #1409 that load the renderer or the app moved to `test_render_animation.py` and
  `test_web_assembly.py`.
- `test_range_api.py` exercises the range router on a small app; `test_web_assembly.py` checks
  that the simulator app mounts it. Without this, a full-app test added on `main`
  (`test_world_residency.py`) would have put #1167 at 26 files.
- `bin/check_import_boundaries.py`, run by `bin/quality_check.sh` and CI, lists who may import
  `render_image`, `app.main` and `app.hosted`.

### Selection

Test files, with collected test cases in parentheses, on `main` `a6e19703` and on this branch with
that commit merged:

| Edit to | `main` | This branch |
|---|---:|---:|
| `render_image.py`, `_render_rust.py`, `map_overlays.py` | 34 (1,132) | 22 (773) |
| `auth.py`, `billing.py` | 30 (930) | 24 (728) |
| `public_view.py` | 25 (806) | 18 (595) |
| `body_limit.py` | 22 (761) | 15 (550) |
| `persistence.py`, `npz_save.py` | 66 (2,078) | 67 (2,036) |
| `world.py`, `hydrology.py` | 135 (3,749) | 136 (3,715) |

Of the lesson files, an auth, billing, public-view or body-limit edit now selects only
`test_lesson_hosted.py`.

Cohort replay of the 30 PRs:

| PR | `main` | This branch |
|---|---:|---:|
| [#1182](https://github.com/adubey/mantle-bloom/pull/1182) | 34 (1,132) | 22 (773) |
| [#1167](https://github.com/adubey/mantle-bloom/pull/1167) | 37 (1,150) | 25 (791) |
| [#1165](https://github.com/adubey/mantle-bloom/pull/1165) | 34 (1,132) | 22 (773) |
| [#1158](https://github.com/adubey/mantle-bloom/pull/1158) | 36 (1,235) | 24 (876) |
| [#1133](https://github.com/adubey/mantle-bloom/pull/1133) | 40 (1,262) | 29 (920) |
| [#1163](https://github.com/adubey/mantle-bloom/pull/1163) | 17 (739) | 13 (689) |
| [#1118](https://github.com/adubey/mantle-bloom/pull/1118) (full suite) | 209 (4,819) | 211 (4,861) |
| 18 PRs that edit world stepping, climate or hydrology | 135 to 170 | 136 to 172 |
| Other 5 PRs | unchanged | unchanged |
| Median of 30 | 135 (3,749) | 136 (3,715) |
| Total cases over 30 | 82,877 | 80,921 |

The four rendering PRs are within the 25-file target, #1167 with no margin. #1133 also edited web
modules; its two rendering modules alone select 22. Edits to world stepping select one or two
more files because of the two new test files.

All 30 PRs, files with collected cases in parentheses (`bin/debug/affected_test_graph.py`, the
same revisions as above):

| PR | `main` | This branch |
|---|---:|---:|
| #1182 | 34 (1,132) | 22 (773) |
| #1181 | 170 (4,394) | 172 (4,436) |
| #1178 | 135 (3,749) | 136 (3,715) |
| #1177 | 135 (3,749) | 136 (3,715) |
| #1167 | 37 (1,150) | 25 (791) |
| #1165 | 34 (1,132) | 22 (773) |
| #1164 | 162 (4,191) | 163 (4,157) |
| #1163 | 17 (739) | 13 (689) |
| #1162 | 135 (3,749) | 136 (3,715) |
| #1158 | 36 (1,235) | 24 (876) |
| #1155 | 1 (2) | 1 (2) |
| #1151 | 135 (3,749) | 136 (3,715) |
| #1148 | 135 (3,749) | 136 (3,715) |
| #1147 | 138 (3,834) | 139 (3,800) |
| #1145 | 3 (76) | 3 (76) |
| #1144 | 1 (6) | 1 (6) |
| #1143 | 1 (31) | 1 (31) |
| #1139 | 2 (81) | 2 (81) |
| #1133 | 40 (1,262) | 29 (920) |
| #1128 | 145 (3,972) | 146 (3,938) |
| #1127 | 163 (4,254) | 165 (4,296) |
| #1122 | 163 (4,254) | 165 (4,296) |
| #1121 | 136 (3,771) | 137 (3,737) |
| #1120 | 141 (3,928) | 142 (3,894) |
| #1118 | 209 (4,819) | 211 (4,861) |
| #1117 | 163 (4,254) | 165 (4,296) |
| #1115 | 135 (3,749) | 136 (3,715) |
| #1114 | 164 (4,258) | 166 (4,300) |
| #1106 | 138 (3,804) | 139 (3,801) |
| #1105 | 138 (3,804) | 139 (3,801) |

### No test lost

The suite collects 4,861 tests against 4,819 on `main`. 34 moved between files under the same
names, none disappeared and none is collected twice. The 42 new ones cover the button positions,
the renderer and range-route wiring, the real melting picture, the paused-climate renderer check
and the import check.

### Same lesson output

From one copy of `melting-lesson.bloom`, the builder's extracted sites and picture are
byte-identical before and after the projection moved (compared at `88db2ede`). That local save is
not the one the committed dataset records, so this compares the two revisions rather than
re-verifying the dataset.

### Wall time

Both trees were prepared the same way: `bin/setup.sh`, then `bin/debug/regenerate_lesson_worlds.py`
and `bin/check_lesson_data.py`, so each has its own venv, its native build and freshly rebuilt
lesson data (not committed). Each then ran the unfiltered static selection of a `render_image.py`
edit, one after the other, with `pytest -n 1 --durations=15` (the worker count `compute-budget`
allowed on this 8 GB machine).

| Tree | Commit | Files | Tests | pytest | Result |
|---|---|---:|---:|---:|---|
| `main` | `a6e19703` | 34 | 1,132 | 17 min 49 s | 1,132 passed |
| This branch | `496be072` | 22 | 773 | 15 min 24 s | 773 passed |

A render edit runs about 14% faster on this pair. It is one run per arm on one machine, so read it
as an observed difference, not a benchmark. Both arms pass every test, so neither carries
failures into the comparison. The slowest cases are the same animation and render-route tests in
both arms, which a render edit should run.

### Full suite

The whole backend suite, lesson tests included, at `cd37d213`: **4,837 passed, none failed**, in
46 min 8 s (`pytest unit_tests -n 1` on the same machine). It ran in a disposable checkout with
the lesson data rebuilt first by `bin/debug/regenerate_lesson_worlds.py`, as the release workflow
does ([docs/lessons.md](../../docs/lessons.md)); `bin/check_lesson_data.py` reported the water and
melting datasets valid and current. The rebuilt datasets are not committed.

On the committed data, six lesson-data freshness checks fail, here as on `main` `3fef31c6`: the
data is stale against the engine, which routine runs allow.

Commits after `cd37d213` changed the subprocess checker and its tests, `test_web_assembly.py`, and
merged later `main` (which brought in other PRs' backend changes). The files those commits touched
were rerun on their own and pass. The complete suite was not rerun at the final head.
