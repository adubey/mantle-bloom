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
on `main` (`3fef31c6`, the baseline here unless noted; the issue's 31 was measured earlier, at
`cf6c32d2`).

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

Test files, with collected test cases in parentheses:

| Edit to | `main` | This branch |
|---|---:|---:|
| `render_image.py`, `_render_rust.py`, `map_overlays.py` | 34 (1,130) | 22 (772) |
| `auth.py`, `billing.py` | 30 (929) | 24 (727) |
| `public_view.py` | 25 (805) | 18 (594) |
| `body_limit.py` | 22 (760) | 15 (549) |
| `persistence.py`, `npz_save.py` | 63 (2,057) | 64 (2,015) |
| `world.py`, `hydrology.py` | 133 (3,731) | 134 (3,697) |

Of the lesson files, an auth, billing, public-view or body-limit edit now selects only
`test_lesson_hosted.py`.

Cohort replay of the 30 PRs:

| PR | `main` | This branch |
|---|---:|---:|
| [#1182](https://github.com/adubey/mantle-bloom/pull/1182) | 34 (1,130) | 22 (772) |
| [#1167](https://github.com/adubey/mantle-bloom/pull/1167) | 37 (1,148) | 25 (790) |
| [#1165](https://github.com/adubey/mantle-bloom/pull/1165) | 34 (1,130) | 22 (772) |
| [#1158](https://github.com/adubey/mantle-bloom/pull/1158) | 36 (1,233) | 24 (875) |
| [#1133](https://github.com/adubey/mantle-bloom/pull/1133) | 40 (1,260) | 29 (919) |
| [#1163](https://github.com/adubey/mantle-bloom/pull/1163) | 17 (738) | 13 (688) |
| [#1118](https://github.com/adubey/mantle-bloom/pull/1118) (full suite) | 207 (4,800) | 209 (4,837) |
| 18 PRs that edit world stepping, climate or hydrology | 133 to 168 | 134 to 170 |
| Other 5 PRs | unchanged | unchanged |
| Median of 30 | 133 (3,731) | 134 (3,697) |
| Total cases over 30 | 82,523 | 80,532 |

The four rendering PRs are within the 25-file target, #1167 with no margin. #1133 also edited web
modules; its two rendering modules alone select 22. Edits to world stepping select one or two
more files because of the two new test files.

### No test lost

The suite collects 4,837 tests against 4,800 on `main`. 34 moved between files under the same
names, none disappeared and none is collected twice. The 37 new ones cover the button positions,
the renderer and range-route wiring, the real melting picture, the paused-climate renderer check
and the import check.

### Same lesson output

From one copy of `melting-lesson.bloom`, the builder's extracted sites and picture are
byte-identical before and after the projection moved (compared at `88db2ede`). That local save is
not the one the committed dataset records, so this compares the two revisions rather than
re-verifying the dataset.

### Wall time

The unfiltered static selection of a `render_image.py` edit, each tree with its own venv and
native build, run one after the other with `pytest -n 1 --durations=15` (the worker count
`compute-budget` allowed on this 8 GB machine). Timed one merge of `main` earlier than the counts
above (branch at `918937a4`):

| Tree | Files | Tests | pytest | Result |
|---|---:|---:|---:|---|
| `main` (`e65899cc`) | 33 | 1,076 | 19 min 21 s | 1,071 passed, 5 failed |
| This branch | 22 | 726 | 16 min 26 s | 726 passed |

A render edit runs 15% faster. The five failures on `main` are the four stale lesson-data checks
described below and one compute-thread case that #1424 broke (fixed on `main` since). Most of
the remaining time is in animation and rendering tests that a render edit should run.

`bin/affected_test.sh` leaves lesson files out of routine runs, so what CI runs for a render edit
is two files fewer than the static count.

### Full suite

The whole backend suite, lesson tests included, at ef5c1705 (`pytest unit_tests`, `-n 1`):
4,825 passed and 6 failed in 48 min 54 s. All six fail the same way on `main` 3fef31c6: the
committed lesson data is stale against the engine, which routine runs allow and the release
workflow regenerates ([docs/lessons.md](../../docs/lessons.md)). This branch does not regenerate
it. They are:

- `test_check_lesson_data`: `test_committed_data_passes_without_site_packages_or_repo_cwd` and
  `test_preflight_accepts_real_comment_edits_without_restamping`
- `test_lesson_melting`: `test_the_committed_data_was_extracted_by_the_current_code`
- `test_lesson_water`: `test_the_dataset_matches_the_engine_files_it_was_built_from`, and
  `test_every_prepared_planet_is_complete_converged_and_current` for `earth` and `made_up`

Changes after ef5c1705 to the boundary checker and its tests were run on their own, not in this
full run.
