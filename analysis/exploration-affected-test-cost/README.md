# Recent PRs and backend affected-test cost

## Scope and method

This report now contains 30 merged PRs that changed at least one file under backend/ (application code, Rust, tests, or backend config). I retained the original 30-PR sample and continued backward through 15 older merged PRs, so 30 of the 45 merged PRs examined touched backend/. The backend-touching PRs span 2026-12-01 through 2026-12-07. I kept the original cutoff at PR #1182 while extending backward.

Historical check results below come from PR descriptions. Per-PR affected-file counts and test-frequency tables are reconstructed with bin/list_affected_tests.py and the checked-out app import graph at 6af657a7e0 (132 unit-test files). Newer PRs may have different graph/fallback behavior because their base was ahead of this checkout.

affected_test.sh runs test files, not a count of individual test cases. Passed-case totals are not selected-file counts.

## PR-level summary

| PR | Merged date | Backend files touched | Reconstructed affected files | Reported check |
|---|---:|---|---:|---|
| [#1182](https://github.com/adubey/mantle-bloom/pull/1182) Make the tessellated views the default, with the 2D views' overlays and tools | 2026-12-07 | app/globe_mesh.py, app/main.py, app/map_layer_data.py, app/map_overlays.py, unit_tests/test_globe_mesh.py, unit_tests/test_map_layer_data.py | 99 | Affected selector fell back to full backend suite: 2,823 passed, 1 failed; then focused reruns. |
| [#1181](https://github.com/adubey/mantle-bloom/pull/1181) Add a mountain-range view with rain shadows, glaciers and rivers | 2026-12-07 | app/auth.py, app/main.py, app/range_api.py, app/range_climate.py, app/range_model.py, app/range_tectonics.py, rust/src/lib.rs, rust/src/range.rs, unit_tests/test_range_api.py, unit_tests/test_range_climate.py, unit_tests/test_range_model.py, unit_tests/test_range_tectonics.py | 99 | - Targeted unit tests (`test_range_*`, `test_auth`), Rust tests, frontend tests, ruff, `quality_check.sh`, lint and build pass locally. The affected-test run is left to CI. |
| [#1178](https://github.com/adubey/mantle-bloom/pull/1178) Add persistent contact fronts and slab ribbons (RFC 0023 Phase 1a, #1174) | 2026-12-07 | app/collision_polarity.py, app/contact_fronts.py, app/merge_split.py, app/npz_save.py, app/persistence.py, app/quad_tectonics.py, app/slabs.py, app/world.py, unit_tests/test_contact_fronts.py, unit_tests/test_persistence.py, unit_tests/test_slabs.py | 99 | `./bin/affected_test.sh --base origin/main`: 2,829 passed (101/134 files) |
| [#1177](https://github.com/adubey/mantle-bloom/pull/1177) RFC 0023 Phase 1d: exogenous warm-up pressure in mantle.py | 2026-12-07 | app/mantle.py, unit_tests/test_mantle.py | 102 | Focused `test_mantle.py`: 15 passed; no full affected run reported |
| [#1167](https://github.com/adubey/mantle-bloom/pull/1167) Record animations from the tessellated map views (#1166) | 2026-12-06 | app/animation_job.py, app/client_animation.py, app/main.py, app/render_image.py, unit_tests/test_client_animation.py, unit_tests/test_main.py | 99 | No affected-test detail in PR body |
| [#1165](https://github.com/adubey/mantle-bloom/pull/1165) Add WebGL rivers, coastline, plate boundaries, and graticule to tessellated views (#1159) | 2026-12-06 | app/_render_rust.py, app/main.py, app/render_image.py, unit_tests/test_main.py, unit_tests/test_render_image.py | 99 | No affected-test detail in PR body |
| [#1164](https://github.com/adubey/mantle-bloom/pull/1164) Draw plates, their motion and crust in a painter wizard (#1161) | 2026-12-06 | app/geometry.py, app/lithosphere_plate.py, app/main.py, app/mantle.py, app/painted_world.py, app/real_plates.py, app/surface_parity.py, app/world.py, app/worldsketch.py, stress_tests/test_painted_world.py, unit_tests/test_legacy_conversion.py, unit_tests/test_main.py, unit_tests/test_painted_world.py, unit_tests/test_real_plates.py | 109 | No affected-test detail in PR body |
| [#1163](https://github.com/adubey/mantle-bloom/pull/1163) Add Elevation & Biome (tessellated) view with edge AA and blur (#1160) | 2026-12-05 | app/globe_mesh.py, unit_tests/test_globe_mesh.py, unit_tests/test_main.py | 12 | No affected-test detail in PR body |
| [#1162](https://github.com/adubey/mantle-bloom/pull/1162) Paint a planet: land exactly as painted (#1161, part 1) | 2026-12-05 | app/lithosphere_plate.py, app/main.py, app/painted_world.py, app/trace.py, app/world.py, app/worldsketch.py, stress_tests/test_painted_world.py, unit_tests/test_main.py, unit_tests/test_painted_world.py | 100 | No affected-test detail in PR body |
| [#1158](https://github.com/adubey/mantle-bloom/pull/1158) Add the tessellated Elevation and Biome views (#1157) | 2026-12-05 | app/globe_mesh.py, app/main.py, app/render_image.py, unit_tests/test_auth.py, unit_tests/test_globe_mesh.py, unit_tests/test_hosted.py, unit_tests/test_main.py | 99 | No affected-test detail in PR body |
| [#1155](https://github.com/adubey/mantle-bloom/pull/1155) Add standalone realistic Earth .bloom builder from ETOPO 2022 (#1154) | 2026-12-05 | unit_tests/test_build_earth_save.py | 1 | - `./bin/affected_test.sh --base origin/main`: 2 passed |
| [#1151](https://github.com/adubey/mantle-bloom/pull/1151) Omit stale hydrology from world saves | 2026-12-04 | app/npz_save.py, app/persistence.py, app/world.py, unit_tests/test_npz_save.py | 99 | No affected-test detail in PR body |
| [#1148](https://github.com/adubey/mantle-bloom/pull/1148) Use selected microplate and landmass generation in production | 2026-12-04 | app/continent_layout.py, app/lithosphere_plate.py, app/main.py, app/plate_partition.py, app/synthetic_relief.py, unit_tests/test_continent_layout.py, unit_tests/test_faults.py, unit_tests/test_gaps.py, unit_tests/test_main.py, unit_tests/test_npz_save.py, unit_tests/test_plate_partition.py, unit_tests/test_plates.py, unit_tests/test_river_substeps.py, unit_tests/test_synthetic_relief.py, unit_tests/test_world_smoke.py, unit_tests/test_world_stepping.py | 99 | No affected-test detail in PR body |
| [#1147](https://github.com/adubey/mantle-bloom/pull/1147) Exclude seafloor relief from seasonal wind blocking | 2026-12-04 | app/hydroclimate/climate_wind.py, app/hydroclimate/coupled_climate.py, unit_tests/test_climate_wind.py | 99 | - The RFC citation check passed with Crossref. The affected-test mapper selected 94 files for CI. |
| [#1145](https://github.com/adubey/mantle-bloom/pull/1145) Standardize saves directory, 40-world corpus builder, and B2 rotation (#1142) | 2026-12-03 | unit_tests/test_b2_saves.py, unit_tests/test_build_save_corpus.py, unit_tests/test_compute_budget.py | 3 | No affected-test detail in PR body |
| [#1144](https://github.com/adubey/mantle-bloom/pull/1144) Add RFC MVS workflow, 5-way gate triage, scorecards, and A/B map visuals (#1141) | 2026-12-03 | unit_tests/test_render_ab_maps.py | 1 | No affected-test detail in PR body |
| [#1143](https://github.com/adubey/mantle-bloom/pull/1143) Make peer reviews fail-fast with local fallback and eval focus (#1140) | 2026-12-03 | unit_tests/test_peer_review.py | 1 | No affected-test detail in PR body |
| [#1139](https://github.com/adubey/mantle-bloom/pull/1139) Drain the shared world registry between test files (#1137) | 2026-12-03 | unit_tests/test_auth.py, unit_tests/test_public_view.py | 2 | `./bin/affected_test.sh --base origin/main` 149 passed |
| [#1133](https://github.com/adubey/mantle-bloom/pull/1133) Draw climate layers and plate boundaries as overlays on the base maps (#1132) | 2026-12-03 | app/hosted.py, app/main.py, app/map_overlays.py, app/public_view.py, app/render_image.py, unit_tests/test_auth.py, unit_tests/test_hosted.py, unit_tests/test_main.py, unit_tests/test_map_overlays.py, unit_tests/test_public_view.py | 99 | - Affected run: 2,712 passed, 1 failed on the public-route allowlist; after the fix, a rerun passed 2,716. |
| [#1128](https://github.com/adubey/mantle-bloom/pull/1128) RFC 0022 Phase 5: verify and diagnose HEALPix climate | 2026-12-02 | app/hydroclimate/climate.py, app/hydroclimate/coupled_climate.py, rust/src/climate_wind.rs, rust/src/healpix_face_wind.rs, rust/src/lfpm.rs, unit_tests/test_climate.py, unit_tests/test_climate_moisture.py, unit_tests/test_lfpm.py, unit_tests/test_lfpm_reference.py | 101 | No exact affected-file list in PR body |
| [#1127](https://github.com/adubey/mantle-bloom/pull/1127) Retire atmospheric CFD from world stepping and rendering | 2026-12-02 | app/healpix_grid.py, app/hydroclimate/_climate_rust.py, app/hydroclimate/atmosphere_cfd.py, app/hydroclimate/climate.py, app/hydroclimate/climate_wind.py, app/hydroclimate/coupled_climate.py, app/main.py, app/npz_save.py, app/persistence.py, app/render_image.py, app/replay_log.py, app/surface_parity.py, app/trace.py, app/world.py, rust/src/climate.rs, rust/src/lib.rs, stress_tests/test_cfd_rust.py, stress_tests/test_climate.py, stress_tests/test_climate_rust.py, unit_tests/test_atmosphere_cfd.py, unit_tests/test_climate.py, unit_tests/test_main.py, unit_tests/test_npz_save.py, unit_tests/test_persistence.py, unit_tests/test_render_image.py, unit_tests/test_replay_log.py, unit_tests/test_trace.py, unit_tests/test_world_smoke.py | 104 | No exact affected-file list in PR body |
| [#1122](https://github.com/adubey/mantle-bloom/pull/1122) Couple seasonal HEALPix climate to world stepping | 2026-12-02 | app/hydroclimate/_climate_rust.py, app/hydroclimate/atmosphere_cfd.py, app/hydroclimate/climate.py, app/hydroclimate/climate_moisture.py, app/hydroclimate/climate_wind.py, app/hydroclimate/coupled_climate.py, app/render_image.py, app/world.py, rust/src/climate_wind.rs, rust/src/lib.rs, unit_tests/test_climate.py, unit_tests/test_climate_wind.py | 99 | No exact affected-file list in PR body |
| [#1121](https://github.com/adubey/mantle-bloom/pull/1121) Remove the process-wide compute gate now that Numba is gone (#1043) | 2026-12-02 | app/hydroclimate/fluid_dynamics_healpix.py, app/main.py, app/render_image.py, app/replay_log.py, app/trace.py, app/world_registry.py, unit_tests/test_hosted.py, unit_tests/test_main.py, unit_tests/test_public_view.py, unit_tests/test_render_rust.py, unit_tests/test_replay_log.py, unit_tests/test_review_fixes.py, unit_tests/test_trace.py, unit_tests/test_world_registry.py | 100 | No exact affected-file list in PR body |
| [#1120](https://github.com/adubey/mantle-bloom/pull/1120) Implement production HEALPix seasonal moisture | 2026-12-02 | app/healpix_faces.py, app/hydroclimate/climate_moisture.py, app/hydroclimate/climate_wind.py, app/hydroclimate/lfpm.py, app/hydroclimate/lfpm_reference.py, app/hydroclimate/lfpm_remap.py, app/hydroclimate/lfpm_transport.py, unit_tests/test_climate_moisture.py | 102 | No exact affected-file list in PR body |
| [#1118](https://github.com/adubey/mantle-bloom/pull/1118) Port remaining eustasy mask to Rust and retire Numba (#1043) | 2026-12-02 | app/flow_arrows.py, app/healpix_grid.py, app/hydroclimate/_glacier_rust.py, app/hydroclimate/atmosphere_cfd.py, app/hydroclimate/eustasy.py, app/hydroclimate/fluid_dynamics_healpix.py, app/hydroclimate/hydrology.py, app/hydroclimate/ice_sheet.py, app/plate_partition.py, constraints.txt, requirements-runtime.txt, rust/src/eustasy.rs, rust/src/lib.rs, unit_tests/test_atmosphere_cfd.py, unit_tests/test_eustasy.py, unit_tests/test_hosted.py, unit_tests/test_replay_log.py, unit_tests/test_routing_rust.py | 132 (fallback) | No exact affected-file list in PR body |
| [#1117](https://github.com/adubey/mantle-bloom/pull/1117) Add production HEALPix seasonal wind engine (RFC 0022 Phase 1) | 2026-12-01 | app/healpix_grid.py, app/hydroclimate/_climate_rust.py, app/hydroclimate/climate_wind.py, rust/src/cfd.rs, rust/src/climate_wind.rs, rust/src/lib.rs, unit_tests/test_climate_wind.py | 104 | No exact affected-file list in PR body |
| [#1115](https://github.com/adubey/mantle-bloom/pull/1115) Bound the glacier march's distance search at 2,000 km (#1100) | 2026-12-03 | app/hydroclimate/hydrology.py, app/hydroclimate/ice_sheet.py, unit_tests/test_hydrology.py, unit_tests/test_ice_sheet.py | 99 | No exact affected-file list in PR body |
| [#1114](https://github.com/adubey/mantle-bloom/pull/1114) Move plate refinement and the wavefront fill off Numba; drop dead CFD kernels (#1043) | 2026-12-01 | app/_generation_rust.py, app/faults.py, app/healpix_grid.py, app/hydroclimate/fluid_dynamics.py, app/hydroclimate/fluid_dynamics_healpix.py, app/hydroclimate/hydrology.py, app/plate_partition.py, rust/src/cfd.rs, rust/src/lib.rs, rust/src/plate_partition.rs, unit_tests/test_fluid_dynamics.py, unit_tests/test_healpix_grid.py, unit_tests/test_hydrology.py, unit_tests/test_plate_partition.py | 105 | No exact affected-file list in PR body |
| [#1106](https://github.com/adubey/mantle-bloom/pull/1106) Reuse and update the march's ocean bodies between re-solves, results unchanged (#1100) | 2026-12-01 | app/hydroclimate/_glacier_rust.py, rust/src/eustasy.rs, rust/src/graph.rs, unit_tests/test_glacier_rust.py | 99 | No exact affected-file list in PR body |
| [#1105](https://github.com/adubey/mantle-bloom/pull/1105) Build glacier-march domains in place, results unchanged (#1100) | 2026-12-01 | rust/src/plastic.rs | 99 | No exact affected-file list in PR body |

## Frequently touched backend files

### Application and Rust files

| File | PRs |
|---|---:|
| backend/app/main.py | 11 |
| backend/app/render_image.py | 7 |
| backend/app/world.py | 6 |
| backend/rust/src/lib.rs | 6 |
| backend/app/hydroclimate/climate_wind.py | 5 |
| backend/app/healpix_grid.py | 4 |
| backend/app/hydroclimate/coupled_climate.py | 4 |
| backend/app/globe_mesh.py | 3 |
| backend/app/hydroclimate/_climate_rust.py | 3 |
| backend/app/hydroclimate/atmosphere_cfd.py | 3 |
| backend/app/hydroclimate/climate.py | 3 |
| backend/app/hydroclimate/fluid_dynamics_healpix.py | 3 |
| backend/app/hydroclimate/hydrology.py | 3 |
| backend/app/lithosphere_plate.py | 3 |
| backend/app/npz_save.py | 3 |
| backend/app/persistence.py | 3 |
| backend/app/plate_partition.py | 3 |
| backend/app/trace.py | 3 |
| backend/rust/src/climate_wind.rs | 3 |
| backend/app/hydroclimate/_glacier_rust.py | 2 |
| backend/app/hydroclimate/climate_moisture.py | 2 |
| backend/app/hydroclimate/ice_sheet.py | 2 |
| backend/app/mantle.py | 2 |
| backend/app/map_overlays.py | 2 |
| backend/app/painted_world.py | 2 |
| backend/app/replay_log.py | 2 |
| backend/app/surface_parity.py | 2 |
| backend/app/worldsketch.py | 2 |
| backend/rust/src/cfd.rs | 2 |
| backend/rust/src/eustasy.rs | 2 |
| backend/app/_generation_rust.py | 1 |
| backend/app/_render_rust.py | 1 |
| backend/app/animation_job.py | 1 |
| backend/app/auth.py | 1 |
| backend/app/client_animation.py | 1 |
| backend/app/collision_polarity.py | 1 |
| backend/app/contact_fronts.py | 1 |
| backend/app/continent_layout.py | 1 |
| backend/app/faults.py | 1 |
| backend/app/flow_arrows.py | 1 |
| backend/app/geometry.py | 1 |
| backend/app/healpix_faces.py | 1 |
| backend/app/hosted.py | 1 |
| backend/app/hydroclimate/eustasy.py | 1 |
| backend/app/hydroclimate/fluid_dynamics.py | 1 |
| backend/app/hydroclimate/lfpm.py | 1 |
| backend/app/hydroclimate/lfpm_reference.py | 1 |
| backend/app/hydroclimate/lfpm_remap.py | 1 |
| backend/app/hydroclimate/lfpm_transport.py | 1 |
| backend/app/map_layer_data.py | 1 |
| backend/app/merge_split.py | 1 |
| backend/app/public_view.py | 1 |
| backend/app/quad_tectonics.py | 1 |
| backend/app/range_api.py | 1 |
| backend/app/range_climate.py | 1 |
| backend/app/range_model.py | 1 |
| backend/app/range_tectonics.py | 1 |
| backend/app/real_plates.py | 1 |
| backend/app/slabs.py | 1 |
| backend/app/synthetic_relief.py | 1 |
| backend/app/world_registry.py | 1 |
| backend/rust/src/climate.rs | 1 |
| backend/rust/src/graph.rs | 1 |
| backend/rust/src/healpix_face_wind.rs | 1 |
| backend/rust/src/lfpm.rs | 1 |
| backend/rust/src/plastic.rs | 1 |
| backend/rust/src/plate_partition.rs | 1 |
| backend/rust/src/range.rs | 1 |

### Unit-test files changed directly

| Test file | PRs |
|---|---:|
| backend/unit_tests/test_main.py | 10 |
| backend/unit_tests/test_hosted.py | 4 |
| backend/unit_tests/test_auth.py | 3 |
| backend/unit_tests/test_climate.py | 3 |
| backend/unit_tests/test_climate_wind.py | 3 |
| backend/unit_tests/test_globe_mesh.py | 3 |
| backend/unit_tests/test_npz_save.py | 3 |
| backend/unit_tests/test_public_view.py | 3 |
| backend/unit_tests/test_replay_log.py | 3 |
| backend/unit_tests/test_atmosphere_cfd.py | 2 |
| backend/unit_tests/test_climate_moisture.py | 2 |
| backend/unit_tests/test_hydrology.py | 2 |
| backend/unit_tests/test_painted_world.py | 2 |
| backend/unit_tests/test_persistence.py | 2 |
| backend/unit_tests/test_plate_partition.py | 2 |
| backend/unit_tests/test_render_image.py | 2 |
| backend/unit_tests/test_trace.py | 2 |
| backend/unit_tests/test_world_smoke.py | 2 |
| backend/unit_tests/test_b2_saves.py | 1 |
| backend/unit_tests/test_build_earth_save.py | 1 |
| backend/unit_tests/test_build_save_corpus.py | 1 |
| backend/unit_tests/test_client_animation.py | 1 |
| backend/unit_tests/test_compute_budget.py | 1 |
| backend/unit_tests/test_contact_fronts.py | 1 |
| backend/unit_tests/test_continent_layout.py | 1 |
| backend/unit_tests/test_eustasy.py | 1 |
| backend/unit_tests/test_faults.py | 1 |
| backend/unit_tests/test_fluid_dynamics.py | 1 |
| backend/unit_tests/test_gaps.py | 1 |
| backend/unit_tests/test_glacier_rust.py | 1 |
| backend/unit_tests/test_healpix_grid.py | 1 |
| backend/unit_tests/test_ice_sheet.py | 1 |
| backend/unit_tests/test_legacy_conversion.py | 1 |
| backend/unit_tests/test_lfpm.py | 1 |
| backend/unit_tests/test_lfpm_reference.py | 1 |
| backend/unit_tests/test_mantle.py | 1 |
| backend/unit_tests/test_map_layer_data.py | 1 |
| backend/unit_tests/test_map_overlays.py | 1 |
| backend/unit_tests/test_peer_review.py | 1 |
| backend/unit_tests/test_plates.py | 1 |
| backend/unit_tests/test_range_api.py | 1 |
| backend/unit_tests/test_range_climate.py | 1 |
| backend/unit_tests/test_range_model.py | 1 |
| backend/unit_tests/test_range_tectonics.py | 1 |
| backend/unit_tests/test_real_plates.py | 1 |
| backend/unit_tests/test_render_ab_maps.py | 1 |
| backend/unit_tests/test_render_rust.py | 1 |
| backend/unit_tests/test_review_fixes.py | 1 |
| backend/unit_tests/test_river_substeps.py | 1 |
| backend/unit_tests/test_routing_rust.py | 1 |
| backend/unit_tests/test_slabs.py | 1 |
| backend/unit_tests/test_synthetic_relief.py | 1 |
| backend/unit_tests/test_world_registry.py | 1 |
| backend/unit_tests/test_world_stepping.py | 1 |

## How often each test file was selected

| Test file | PRs selecting it |
|---|---:|
| unit_tests/test_auth.py | 26 |
| unit_tests/test_public_view.py | 26 |
| unit_tests/test_billing.py | 25 |
| unit_tests/test_body_limit.py | 25 |
| unit_tests/test_build_earth_save.py | 25 |
| unit_tests/test_globe_mesh.py | 25 |
| unit_tests/test_hosted.py | 25 |
| unit_tests/test_hydrology.py | 25 |
| unit_tests/test_main.py | 25 |
| unit_tests/test_plate_diagnostics.py | 25 |
| unit_tests/test_render_rust.py | 25 |
| unit_tests/test_review_fixes.py | 25 |
| unit_tests/test_world_registry.py | 25 |
| unit_tests/test_animation_job.py | 24 |
| unit_tests/test_atmosphere_cfd.py | 24 |
| unit_tests/test_bathymetry.py | 24 |
| unit_tests/test_biomes.py | 24 |
| unit_tests/test_breaching.py | 24 |
| unit_tests/test_calibrate_plate_forces.py | 24 |
| unit_tests/test_checkpoint.py | 24 |
| unit_tests/test_client_animation.py | 24 |
| unit_tests/test_climate.py | 24 |
| unit_tests/test_climate_moisture.py | 24 |
| unit_tests/test_climate_wind.py | 24 |
| unit_tests/test_coastline.py | 24 |
| unit_tests/test_collision_polarity.py | 24 |
| unit_tests/test_continent_layout.py | 24 |
| unit_tests/test_continental_ledger.py | 24 |
| unit_tests/test_cratons.py | 24 |
| unit_tests/test_cross_section.py | 24 |
| unit_tests/test_crust_transfer.py | 24 |
| unit_tests/test_date_saved_world.py | 24 |
| unit_tests/test_debug_worlds.py | 24 |
| unit_tests/test_erosion.py | 24 |
| unit_tests/test_eustasy.py | 24 |
| unit_tests/test_faults.py | 24 |
| unit_tests/test_faults_rust.py | 24 |
| unit_tests/test_flow_arrows.py | 24 |
| unit_tests/test_g1_world_checks.py | 24 |
| unit_tests/test_gaps.py | 24 |
| unit_tests/test_generation_rust.py | 24 |
| unit_tests/test_geodesic.py | 24 |
| unit_tests/test_geology.py | 24 |
| unit_tests/test_glacier_rust.py | 24 |
| unit_tests/test_hm_ledger.py | 24 |
| unit_tests/test_ice_sheet.py | 24 |
| unit_tests/test_initial_rock_ages.py | 24 |
| unit_tests/test_initial_terrain.py | 24 |
| unit_tests/test_lake_hierarchy_diagnostics.py | 24 |
| unit_tests/test_lakes.py | 24 |
| unit_tests/test_lakes_rust.py | 24 |
| unit_tests/test_legacy_conversion.py | 24 |
| unit_tests/test_lithosphere.py | 24 |
| unit_tests/test_magma_transport.py | 24 |
| unit_tests/test_map_overlays.py | 24 |
| unit_tests/test_measure_d4_lake_lag.py | 24 |
| unit_tests/test_merge_split.py | 24 |
| unit_tests/test_mobile_cover.py | 24 |
| unit_tests/test_npz_save.py | 24 |
| unit_tests/test_orogeny.py | 24 |
| unit_tests/test_overlap_tracking.py | 24 |
| unit_tests/test_painted_world.py | 24 |
| unit_tests/test_persistence.py | 24 |
| unit_tests/test_phase_budget.py | 24 |
| unit_tests/test_phase_budget_diagnostics.py | 24 |
| unit_tests/test_plate_partition.py | 24 |
| unit_tests/test_plate_surface_contract.py | 24 |
| unit_tests/test_plates.py | 24 |
| unit_tests/test_plumes.py | 24 |
| unit_tests/test_quad_merge.py | 24 |
| unit_tests/test_quad_tectonics.py | 24 |
| unit_tests/test_render_image.py | 24 |
| unit_tests/test_replay_log.py | 24 |
| unit_tests/test_rheology.py | 24 |
| unit_tests/test_rift_damage.py | 24 |
| unit_tests/test_rift_lines.py | 24 |
| unit_tests/test_rift_strength.py | 24 |
| unit_tests/test_river_substeps.py | 24 |
| unit_tests/test_routing_rust.py | 24 |
| unit_tests/test_run_control.py | 24 |
| unit_tests/test_sea_ice.py | 24 |
| unit_tests/test_security_headers.py | 24 |
| unit_tests/test_shortening.py | 24 |
| unit_tests/test_sparse_quad_patch.py | 24 |
| unit_tests/test_stats.py | 24 |
| unit_tests/test_stranded_basins.py | 24 |
| unit_tests/test_surface_parity.py | 24 |
| unit_tests/test_synthetic_relief.py | 24 |
| unit_tests/test_terranes.py | 24 |
| unit_tests/test_thin_shell.py | 24 |
| unit_tests/test_torque.py | 24 |
| unit_tests/test_trace.py | 24 |
| unit_tests/test_tuning_knobs.py | 24 |
| unit_tests/test_volcanism.py | 24 |
| unit_tests/test_world.py | 24 |
| unit_tests/test_world_land_distance.py | 24 |
| unit_tests/test_world_smoke.py | 24 |
| unit_tests/test_world_stepping.py | 24 |
| unit_tests/test_worldsketch.py | 24 |
| unit_tests/test_lfpm.py | 7 |
| unit_tests/test_lfpm_reference.py | 7 |
| unit_tests/test_healpix_faces.py | 6 |
| unit_tests/test_healpix_grid.py | 6 |
| unit_tests/test_rfc0022_g3_worlds.py | 5 |
| unit_tests/test_real_plates.py | 4 |
| unit_tests/test_boundary.py | 3 |
| unit_tests/test_mantle.py | 3 |
| unit_tests/test_b2_saves.py | 2 |
| unit_tests/test_build_save_corpus.py | 2 |
| unit_tests/test_compute_budget.py | 2 |
| unit_tests/test_elevation_lines.py | 2 |
| unit_tests/test_fluid_dynamics.py | 2 |
| unit_tests/test_geometry.py | 2 |
| unit_tests/test_peer_review.py | 2 |
| unit_tests/test_render_ab_maps.py | 2 |
| unit_tests/test_convert_saves.py | 1 |
| unit_tests/test_ellipse.py | 1 |
| unit_tests/test_gate2_column_envelope.py | 1 |
| unit_tests/test_healpix_wind_probe.py | 1 |
| unit_tests/test_ledger_history.py | 1 |
| unit_tests/test_list_affected_tests.py | 1 |
| unit_tests/test_noise.py | 1 |
| unit_tests/test_probe_rift_settings.py | 1 |
| unit_tests/test_projections.py | 1 |
| unit_tests/test_quasistatic.py | 1 |
| unit_tests/test_replay_d8_meltwater.py | 1 |
| unit_tests/test_rfc0012_replay_tools.py | 1 |
| unit_tests/test_spatial_index.py | 1 |
| unit_tests/test_surface_fields.py | 1 |
| unit_tests/test_terrain_noise.py | 1 |
| unit_tests/test_users.py | 1 |
| unit_tests/test_world_names.py | 1 |

## Why the same tests keep running

On the report's pinned checkout, the median PR selects **99 of 132 files**, and **24 of 30** select at least 90. The most selected files are `test_auth.py` and `test_public_view.py` at 26 each. Eleven others tie at 25, including `test_billing.py`, `test_body_limit.py`, `test_globe_mesh.py`, `test_hydrology.py`, and `test_render_rust.py`. These counts use the repository's selector with the GitHub file lists supplied as input. The expanded report previously missed the dependency pin fallback for [#1118](https://github.com/adubey/mantle-bloom/pull/1118). Correcting it raises that PR from 104 to 132 and leaves the top counts unchanged.

| Change to this file alone | Test files selected | Direct test importers |
|---|---:|---:|
| `app/main.py` | 11 | 10 |
| `app/auth.py` or `app/public_view.py` | 13 each | 3 and 4 |
| `app/globe_mesh.py` | 12 | 2 |
| `app/render_image.py` | 99 | 6 |
| `app/world.py` | 99 | 63 |
| `app/hydroclimate/hydrology.py` | 99 | 20 |
| `app/hydroclimate/climate_wind.py` | 99 | 3 |

`main.py` was edited in 11 PRs and pulls the simulator into web tests. The larger effect comes from a group of **61 mutually reachable modules** that includes world generation and stepping, climate, hydrology, and image rendering. For example, hydrology imports `_render_rust` for a spill path kernel. `_render_rust` imports `render_image` to build snapshots, and `render_image` imports `world` to drive animation. `world` imports hydrology in turn. `test_biomes.py` already imports only its own app module and still reaches the entire cycle through the biome shading call to `_render_rust`. Even a graph experiment that excludes every `if TYPE_CHECKING:` block leaves 44 modules in the cycle and 90 files per `render_image.py` change. Start by changing dependencies in production code. [Hydrology spill path](../../backend/app/hydroclimate/hydrology.py#L4049) · [Biome shading bridge](../../backend/app/hydroclimate/biomes.py#L211) · [Render snapshot builder](../../backend/app/_render_rust.py#L324)

## Refactoring plan

### 1. Separate numerical kernels from render snapshot assembly

Give hydrology a narrow spill path API that takes the existing graph arrays, elevation, ocean mask, endpoints, ceiling, and node limit. Put the native call and its fallback dispatch on the hydrology side, where the reference implementations already live. Give biome shading a similarly narrow API over class and elevation arrays. Both native adapters should depend on the extension and array conversion only. Keep render snapshot assembly on the render side, with its own availability checks. Preserve the existing Rust and Python parity, missing export behavior, and spill path limits and tie handling. Exercise those behaviors with the kernel adapters and use render integration tests for the snapshot and image.

This is the first change I would make. With just those two import edges redirected to hypothetical leaf modules, a static graph replay drops a `render_image.py` edit from **99 to 22 files**. It also drops the changed-file sets for [tessellated recording #1167](https://github.com/adubey/mantle-bloom/pull/1167), [tessellated lines #1165](https://github.com/adubey/mantle-bloom/pull/1165), and [tessellated views #1158](https://github.com/adubey/mantle-bloom/pull/1158) from **99 to 22** each. Hydrology still selects 98, so this pass primarily helps rendering work. These are graph estimates with existing test imports and the same changed-file lists. The final patch will add files and change imports, so rerun the replay on its actual graph.

### 2. Give the frequently selected web tests smaller entry points

Use the actual middleware and routers on a small FastAPI app in component tests. Give router handlers explicit dependencies for session lookup, world reading and stepping, and rendering where they need those operations. Production binds those dependencies to the existing services. Tests can provide a fresh in-memory registry and small inputs. Prevent that registry setup from importing `main` indirectly through shared fixtures. Keep a compact set of full-app tests for production wiring, including the route inventory and authorization, middleware order on hosted and simulator entry points, and cross-user access to real world routes.

| Current test file | Test through this smaller interface | Keep full-app coverage for |
|---|---|---|
| `test_auth.py`, `test_billing.py`, `test_body_limit.py` | Call token helpers directly. Mount the real auth or billing router for callback and webhook tests with fake providers. Install body limiting on an app with simple routes for request size and stream behavior. | Route allowlist, ownership and access rules, and CORS/auth/body limit ordering on production entry points. |
| `test_public_view.py`, `test_world_registry.py` | Test public step and visibility rules through a public router with injected session lookup and step operations. Test caps, adoption, and metadata directly on fresh registries. | Real step publication, private running-world visibility, and one world serving requests while another holds its lock. |
| `test_hosted.py`, `test_review_fixes.py`, `test_main.py` | Give hosted proxy and worker lifecycle tests the hosted app or `HostedWorker`. Give restore and checkpoint tests a session service. Move plate and lake summary helpers out of `main.py` for direct tests and reuse by the offline diagnostics. | Worker startup and recovery across the hosted/simulator boundary, plus production route registration and streaming. |

The limited app has to run the same production code as the full app, with fakes only at its declared dependencies. Keep those cases in separate test files. A single full-app import in a function is enough for the selector to assign its dependencies to the entire file. [Auth route inventory test](../../backend/unit_tests/test_auth.py#L405) · [Public viewer fixture](../../backend/unit_tests/test_public_view.py#L24) · [Plate diagnostics import of `main`](../../backend/app/plate_diagnostics.py#L28)

### 3. Separate array and state contracts from simulation orchestration

Split `test_globe_mesh.py` into tests for triangulation and encoding over supplied arrays, and tests for sampling a real world's surface. Keep the shared Python/TypeScript golden fixture and a representative generated-world case. In `test_render_rust.py`, separate kernel parity, snapshot construction, and animation or route tests. In `test_hydrology.py`, separate array and field tests from generated and stepped worlds. Move the lake payload assertion with the inspector code. Keep real generation, stepping, save and reload cases where they verify behavior that only exists across modules. For `test_build_earth_save.py`, keep the two numerical checks against the builder's sampling and column calculation. Keep the builder's end-to-end save path covered while narrowing the sampling and column helpers' imports. [Globe mesh tests](../../backend/unit_tests/test_globe_mesh.py#L78) · [Hydrology inspector test](../../backend/unit_tests/test_hydrology.py#L1123) · [Earth builder tests](../../backend/unit_tests/test_build_earth_save.py#L12)

For a first simulation boundary, separate the seasonal wind kernel's grid and climate inputs from the world-to-climate adapter. Let the solver accept the arrays and parameters it actually uses. Keep the coupled solver and stepped-world tests for the effects of winds on currents and moisture. For world state, first move shared constants and small read-only interfaces out of `world.py` where there is a clear consumer. Let generation and stepping orchestrate domain code in one direction, and have inspector and render code consume state or sampled fields. Keep `app.world.World` and save loading compatible. Avoid a single interface exposing every world field or a compatibility module that recreates the same import graph for internal consumers.

### 4. Measure the changes with the same selector

For each extraction, compare selected files for the same 30 PR file lists and representative edits to the new modules. Use names of the extracted modules for edits that would now land there. Compare the selected cases as well as file counts, since splitting a file can increase the number of selected files while reducing actual work. Record the affected pytest step's wall time and slow cases on the same runner and worker count. CI already passes `--durations=15`. [Affected CI step](../../.github/workflows/test.yml#L66)

| Scenario | Acceptance check |
|---|---|
| Routine rendering or layer edit | Aim for at most 25 files on the pinned cohort after the first extraction. Include the relevant render and API tests. Confirm that headless simulation tests are selected only when they use the changed code. |
| Auth, public view, or body limit test split | On a rendering or climate edit, the focused policy and middleware test files are absent and the relevant full-app checks still run. On a policy edit, both focused tests and the production entry points that use the policy are selected. |
| Pure wind or hydrology kernel edit | The kernel tests plus real consumers are selected, including the coupled tests for behavior that flows into the world step. Unrelated tectonics and transport utility tests drop out once their dependency paths are gone. |
| Shared inputs, native kernels, and broad changes | Check the selector's concrete edges for new helpers, fixtures, and native adapters. The pinned selector maps all Rust paths to `_glacier_rust`, so narrowing imports must preserve downstream render and climate coverage for native changes. Map each Rust subsystem to its actual Python callers before relying on a smaller result there. Use broad coverage for shared Rust code and retain the existing fallback for pins, package initializers, and unresolved inputs. |

Once the imports and coverage boundaries are in place, compare a full-suite run with the affected runs for the representative edits. That verifies the behavior across the boundaries and gives a baseline for future timing comparisons. The figures in this report measure selection and do not predict minutes saved.

## Limits

- The 30 backend-touching PRs were selected by continuing backward from the original sample, not by a fixed calendar interval.
- The reconstruction applies all historical changed paths to the graph at the reported commit. The graph and fallback behavior can differ on each PR's own revision.
- PR descriptions do not consistently include exact selected test filenames; historical totals are labeled as reported claims, while reconstructed frequencies are labeled separately.
