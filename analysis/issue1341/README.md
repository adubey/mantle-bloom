# Issue #1341 — Break the save-loading dependency cycle

Measurements comparing `origin/main` baseline `0dc68e553a796b8b4a75b2540ce632553546befa`
against branch head `ede1cd82` (after Milestone 1 `save_errors.py` and Milestone 2
`hydroclimate/stranded_basin_tracking.py`, merged with `origin/main` `0dc68e55`).

## Scorecard

| Metric | Baseline (`0dc68e55`) | Branch (`ede1cd82`) | Delta |
|---|---:|---:|---:|
| Largest SCC (modules) | 59 | 56 | −3 |
| `persistence.py` edit, files | 128 | 59 | −69 (−54%) |
| `persistence.py` edit, cases | 3,396 | 1,824 | −1,572 (−46%) |
| `persistence.py` edit, wall time (`-n 0`) | 2,596.7 s | 2,516.3 s | −80.5 s (−3.1%)* |
| `npz_save.py` edit, files | 128 | 59 | −69 (−54%) |
| `npz_save.py` edit, cases | 3,396 | 1,824 | −1,572 (−46%) |
| `npz_save.py` edit, wall time (`-n 0`) | 2,596.7 s | 2,516.3 s | −80.5 s (−3.1%)* |
| `legacy_conversion.py` edit, files | 128 | 59 | −69 (−54%) |
| `world.py` edit, files | 128 | 128 | 0 |
| `sparse_quad_patch.py` edit, files | 128 | 128 | 0 |
| `hydroclimate.stranded_basins` edit, files | 128 | 3 | −125 |
| `hydroclimate.lake_hierarchy_diagnostics` edit, files | 1 | 1 | 0 |
| #1184 cohort median files (30 PRs) | 128.0 | 128.0 | 0 |
| #1184 cohort total cases | 72,946 | 73,220 | +274 (11 PRs unchanged, 11 +14, 8 +15; extra case from `test_list_affected_tests.py`) |
| Dropped 69 files, baseline phase sum | 669.2 s (25.8%) | — | — |

`persistence.py` and `npz_save.py` select identical file sets on both trees (128 on
baseline, 59 on branch), so one serial `-n 0` timing run per tree covers both edits.

\* **Why wall time dropped −80.5 s while the dropped 69 files summed to 669.2 s:**
The machine (8 GB RAM, 6 cores) was under heavier background load during the branch run
(`load 5.0` vs `2.6` at start). On the 59 retained files alone, summed pytest phase
durations rose from `1,921.0 s` (baseline) to `2,511.2 s` (branch) — a **1.31×** host
slowdown (e.g., `test_faults.py`: `165.8 s → 321.9 s`, `test_climate.py`:
`88.4 s → 129.4 s`, `test_world_stepping.py`: `92.1 s → 121.9 s`). The dropped 69 files
genuinely removed **669.2 s (25.8%)** of baseline phase work — larger than the static
309 s estimate from the earlier `e06cc0dd` profile.

## Slowest dropped files (baseline durations)

| Baseline duration | Test file |
|---:|---|
| 164.7 s | `unit_tests/test_erosion.py` |
| 95.7 s | `unit_tests/test_render_animation.py` |
| 67.6 s | `unit_tests/test_plates.py` |
| 48.5 s | `unit_tests/test_map_overlays.py` |
| 43.0 s | `unit_tests/test_stats.py` |
| 36.1 s | `unit_tests/test_atmosphere_cfd.py` |
| 35.4 s | `unit_tests/test_hydrology_world.py` |
| 20.8 s | `unit_tests/test_world_smoke.py` |
| 18.2 s | `unit_tests/test_map_layer_data.py` |
| 12.3 s | `unit_tests/test_flow_arrows.py` |

Full dropped and retained sets are in [`selection.json`](selection.json).

## Conservative selection and #1184 cohort

All 30 PRs in `analysis/issue1184/cohort.json` kept identical selected-file counts
(median 128.0 of 192 files, 19 PRs ≥ 90), because none contains an isolated
`persistence.py` or `npz_save.py` edit. Genuine save consumers remain in the 59-file
selection (`test_persistence.py`, `test_npz_save.py`, `test_legacy_conversion.py`,
`test_sparse_quad_patch.py`, `test_stranded_basins.py`, `test_main.py`,
`test_checkpoint.py`, `test_replay_log.py`, `test_world_registry*.py`,
`test_world_stepping.py`, and the lesson tests). `test_world.py` is excluded from
isolated save edits and retained on `world.py` / `sparse_quad_patch.py` /
`save_errors.py` / `stranded_basin_tracking.py` edits.

Fallback behavior (changed `__init__.py`, dependency pins, parse errors, unresolved
data/helpers) is covered by `backend/unit_tests/test_list_affected_tests.py` (42 passed),
not by `bin/debug/affected_test_graph.py`.

## Lesson verification status

- Before merging `origin/main` (`0dc68e55`), all three lesson datasets matched local
  pinned saves and passed `bin/debug/verify_lesson_data.py --record` identically
  (`e00026e7`).
- After merging `origin/main` (`0dc68e55`, PR #1356 `opencode/climate-ocean-retune`):
  - `melting_lesson.json` matches `melting-lesson.bloom` and was re-verified (`ede1cd82`).
  - `water_lesson.json` and `water_lesson_made_up.json` expect updated saves whose
    SHA-256 digests (`f79539fa38ea...`, `d11deab14d92...`) are not yet present locally
    or in B2. That accounts for the 3 failures in the branch timing run:
    - `test_lesson_water.py::test_the_dataset_matches_the_engine_files_it_was_built_from`
    - `test_lesson_water.py::test_every_prepared_planet_is_complete_converged_and_current[earth]`
    - `test_lesson_water.py::test_every_prepared_planet_is_complete_converged_and_current[made_up]`

## Commands

```bash
# Collect-only counts
(cd "$BASE/backend" && .venv/bin/python -m pytest --collect-only -q -n 0 unit_tests)
(cd "$BRANCH/backend" && .venv/bin/python -m pytest --collect-only -q -n 0 unit_tests)

# Cohort replay
backend/.venv/bin/python bin/debug/affected_test_graph.py \
  --tree "$BASE" --collected "$OUT/base-collected.txt" \
  --tree "$BRANCH" --collected "$OUT/branch-collected.txt" \
  --cohort analysis/issue1184/cohort.json \
  --modules persistence npz_save legacy_conversion save_errors \
  world sparse_quad_patch hydroclimate.hydrology \
  hydroclimate.stranded_basins hydroclimate.stranded_basin_tracking \
  hydroclimate.lake_hierarchy_diagnostics main checkpoint replay_log

# Serial timing (-n 0, ordinary positional argv)
.venv/bin/python -m pytest -q -n 0 --durations=0 --durations-min=0 --junitxml=... <paths>
```

Raw logs, XML reports, and collection outputs are kept out of Git under
`~/mantle-bloom-captures/issue1341/` with `SHA256SUMS`.
