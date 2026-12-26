# Issue #1343 — Separate glacier lesson physics tests from HTTP integration dependencies

## Objective and design principle

`backend/unit_tests/test_glacier_lesson.py` previously imported `lesson_routes` and `lesson_store` alongside `lesson_glacier`, `lesson_params`, and `range_model`. Because `bin/list_affected_tests.py` follows module-level transitive imports across whole test files, rendering and persistence edits pulled all five glacier tests — including the ~70 s transient physics test — into unrelated affected-test runs.

This change applies [Design Principle 2 — Keep the planet moving at a useful pace](../../docs/design-principles.md#2-keep-the-planet-moving-at-a-useful-pace): share expensive calculations when inputs have not changed, and measure initialization and test runtime alongside the result. No production code, solver behavior, Rust extension, or save format changed.

## Revisions and environment

- Baseline detached worktree: `1d813a41` (`origin/main` at start of task; `origin/main` later advanced while PR was open).
- Implementation branch: `gemini/issue-1343-split-glacier-tests` (Milestone 1 commit `2940564a`).
- Host: macOS 27.2.1 (Build 26B131), Apple A18 Pro, 6 cores, 8 GiB RAM.
- Runtime: Python 3.14.6, pytest 9.2.0, numpy 2.5.5, Rust extension enabled (`range_model.available()` and `range_glacier_sia_step_rs` verified).

## Gate 0 breakdown and fixture decision

Before splitting the file, we measured standalone `GlacierLesson()` construction and the original five-test file serially (`-n 0`, `-rs -W error::pytest.PytestAssertRewriteWarning`, `--durations=0 --durations-min=0`) on `1d813a41`:

- Standalone `GlacierLesson()` construction: **28.49 s** (baseline, 211.8 MiB peak RSS), **24.22 s** (implementation checkout, 237.0 MiB peak RSS).
- Original `test_glacier_lesson.py` (`5 passed, 0 skipped`):
  - `setup` (`GlacierLesson()` construction): **42.98 s** (34.5% of aggregate)
  - `test_glacier_advances_under_cooling_and_retreats_with_lag_under_warming` call: **70.43 s** (56.5% of aggregate)
  - `test_glacier_route_returns_run_and_validates_query` call: **11.35 s** (9.1% of aggregate)
  - Other 3 tests (`test_temperature_snaps_to_grid_and_clamps`, `test_glacier_crop_arrays_match_dimensions`, `test_two_separate_glacier_segments_exclude_bare_valley`): **0.00 s** each
  - Aggregate test-phase total: **124.78 s** (wall **130.81 s**, peak RSS **293.5 MiB**)

Because construction is ~34.5% of the serial baseline (above the 10% Gate 0 threshold) and the removable physics test is ~56.5%, the split uses a worker-local `@functools.cache` factory `_shared_glacier_lesson()` in `test_glacier_lesson.py`, imported by `test_lesson_glacier_routes.py`.

**Selector tradeoff:** `bin/list_affected_tests.py` does not trace `unit_tests/test_*.py` -> `unit_tests/test_*.py` imports. A comment on `_shared_glacier_lesson()` documents that `test_lesson_glacier_routes.py` imports it so future edits verify both files. Standalone execution of `test_lesson_glacier_routes.py` is verified directly (`1 passed, 0 skipped`, no `PytestAssertRewriteWarning`).

## Static selector verification (12 modules)

Verified against `1d813a41` by running the real `bin/list_affected_tests.py` with only `changed_backend_files()` patched, plus paired full-suite `--collect-only` manifests (both collect **4,196** tests) and `bin/debug/affected_test_graph.py`. Zero full-suite fallbacks occurred.

| Isolated change under `backend/` | Baseline files (cases) | Split files (cases) | Case delta | Physics selected | HTTP selected |
|---|---:|---:|---:|:---:|:---:|
| `app/render_image.py` | 28 (917) | 28 (913) | -4 | No | Yes |
| `app/persistence.py` | 128 (3389) | 128 (3385) | -4 | No | Yes |
| `app/lesson_store.py` | 16 (569) | 16 (565) | -4 | No | Yes |
| `app/lesson_routes.py` | 16 (569) | 16 (565) | -4 | No | Yes |
| `app/lesson_glacier.py` | 16 (569) | 17 (569) | 0 | Yes | Yes |
| `app/range_glacier.py` | 17 (577) | 18 (577) | 0 | Yes | Yes |
| `app/range_model.py` | 18 (592) | 19 (592) | 0 | Yes | Yes |
| `app/lesson_params.py` | 22 (666) | 23 (666) | 0 | Yes | Yes |
| `app/range_climate.py` | 19 (599) | 20 (599) | 0 | Yes | Yes |
| `app/range_tectonics.py` | 19 (601) | 20 (601) | 0 | Yes | Yes |
| `rust/src/range_glacier.rs` | 17 (577) | 18 (577) | 0 | Yes | Yes |
| `rust/src/range.rs` | 18 (592) | 19 (592) | 0 | Yes | Yes |

Total unit test files changed from **189** to **190** (171 app modules; largest mutually reachable group unchanged at 58 modules). Exact consumer sets matched `before | {routes}` (minus `{physics}` for the four broad modules) for all 12 edits.

Against `1d813a41`, the branch diff itself selects exactly:
- `unit_tests/test_glacier_lesson.py`
- `unit_tests/test_lesson_glacier_routes.py`

## Runtime, constructor count, and memory measurements

All serial runs used `cd backend && pytest -p glacier_measure -n 0 -vv -rs -W error::pytest.PytestAssertRewriteWarning --durations=0 --durations-min=0` wrapped in `/usr/bin/time -lp`. The temporary external `glacier_measure` plugin wrapped `GlacierLesson.__init__` without modifying tracked files or retaining references to constructed lessons.

| Run | Passed (skipped) | Constructors | Constructor s | Aggregate s | Wall s | Peak RSS (MiB) | Session-end RSS (MiB) |
|---|---|---:|---:|---:|---:|---:|---:|
| Baseline `P` (serial) | 5 (0) | 1 | 42.95 | 124.78 | 130.81 | 293.5 | 54.5 |
| Split physics `P` (serial) | 4 (0) | 1 | 30.79 | 99.29 | 102.30 | 312.1 | 57.7 |
| Split route `R` (serial) | 1 (0) | 1 | 27.06 | 37.72 | 40.86 | 357.6 | 108.8 |
| Split combined `P R` (serial) | 5 (0) | 1 | 35.53 | 125.97 | 129.58 | 350.8 | 73.2 |
| Split combined `R P` (serial) | 5 (0) | 1 | 36.06 | 133.43 | 138.83 | 324.4 | 32.5 |

Key comparisons (serial, single replicate each on an 8 GiB machine under varying memory compression):

- **Affected glacier savings** (`baseline P` − `split R`):
  - Aggregate: `124.78 − 37.72 = 87.06 s` (**69.8% reduction**).
  - Wall: `130.81 − 40.86 = 89.95 s` (**68.8% reduction**).
- **Combined serial change** (`split P R` − `baseline P`):
  - Aggregate: `+1.19 s` (`125.97` vs `124.78 s`).
  - Wall: `−1.23 s` (`129.58` vs `130.81 s`).
- **Reverse-order serial** (`R P`): `5 passed, 0 skipped`, `ctors=1` — confirms no ordering dependency on cached runs or arrays.
- **Note on RSS:** Session-end RSS on this 8 GiB host reflects macOS memory compression under background load rather than live Python object retention alone (for example, `rss_mib` dropped from 179.5 MiB to 22.9 MiB during baseline constructor execution while `peak_rss_mib` stayed at 293.5 MiB). Under `@functools.cache`, one `GlacierLesson` (~40+ MiB of arrays plus bounded run caches) remains referenced for the lifetime of any worker that requests it.

### Parallel (`-n 2`) measurements

Not executed in this session because `python3 bin/compute_budget.py check --run unit` reported `WAIT` (`8 GB, 2.4–2.6 GB available, pressure 2, load 13.2–18.5`; another simulation process `pid 53373` was reserving `5.6 GB`). Under xdist, separate workers have isolated Python processes, so `@functools.cache` only deduplicates when both files land on the same worker; rendering and persistence edits select only `test_lesson_glacier_routes.py` (at most 1 construction on 1 worker).
