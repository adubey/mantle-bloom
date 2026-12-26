# Issue #1321 — Fine-step shoreline water-inventory transient

**Base commit (`origin/main`):** `80ddd1cd9a79f576eeb07afb1f8b13caea1994be` (PR #1327 merged)
**Historical baseline in issue:** `d9ff10bd6e11b04ee4e2f69acd3fafb8b760feda`
**RFC:** [RFC 0025](../../rfc/0025-planet-parameters.md) (tracking [#1283](https://github.com/adubey/mantle-bloom/issues/1283))

## Milestone 1 — Reproduction and attribution

### 1. Default `80ddd1cd` runs (all four issue rows)

Using `bin/debug/probe_1321_shoreline.py` against a detached `80ddd1cd` baseline worktree
(`rust_available=true`, imports verified inside the baseline tree):

| Set | Row | Start age | Historical `d9ff10bd` fine peak | `80ddd1cd` worst `R_i/T_i` | Worst step | `80ddd1cd` peak rel | Result | Runtime |
|---|---|---:|---:|---:|---:|---:|---|---:|
| Dev | `heldout large_low_g:1:14229705` | 0 Myr | `3.673e-4` | `0.9983` | 9 | `1.189e-8` | PASS (50/50) | 4m12s |
| Dev | `heldout small_high_g:0:62943655` | 0 Myr | `4.124e-5` | `0.9907` | 33 | `1.071e-8` | PASS (50/50) | 27m36s |
| Verif | `eval20 small_high_g:1:780323822` | 0 Myr | `6.288e-5` | `0.9651` | 42 | `1.077e-8` | PASS (50/50) | 4m40s |
| Verif | `eval20 earth_control:3:50511259` | 30 Myr | `1.689e-3` | `0.9812` | 46 | `8.610e-9` | PASS (50/50 + 30 aging) | 5m18s |

Between `d9ff10bd` and `80ddd1cd`, `backend/app/hydroclimate/eustasy.py` had no solver logic
changes. The only simulation default change affecting trajectories was PR #1325 (`b9c233d0`),
which switched `ice_sheet.MARCH_COST` from `"trend-1k"` to `"approx-pred-tight"`.

### 2. Exact reproduction on `80ddd1cd` with `MARCH_COST_PRESETS["trend-1k"]`

Re-running `heldout large_low_g:1:14229705` on `80ddd1cd` with the pre-PR-#1325 `"trend-1k"`
glacier-march preset reproduced the issue table's peak residual to 16 significant digits at
step 28 (28 Myr), recovering at step 29:

- **Step 27:** `sea_level_m = -413.93 m`, `R/T = 0.4843` (`shoreline_matches_budget = true`)
- **Step 28 (FAIL):** `sea_level_m = -416.35 m`, `residual = 2.0219e15 m³`,
  `tolerance = 6.5591e10 m³`, `R/T = 30,826.3`, `rel = 3.672961369847095e-4`
  (exact match to historical `3.672961369847095e-4` in `analysis/issue1283/interim_failures.json`)
- **Step 29 (RECOVER):** `sea_level_m = -424.61 m`, `R/T = 0.2232` (`shoreline_matches_budget = true`)

### 3. Frozen-state counterfactual attribution (step 28)

- **H3 (post-solve mutation) ruled out:** `mutated_after_solve = false` (`post_solve_residual_m3 == 2.021919596122112e15`).
- **H2 (solver/observer disagreement) ruled out:** `flood_vs_observer_diff_nodes = 0`, both yield
  `5.503500585951032e18 m³`.
- **H1a / Branch A (seed classification lag) ruled out:**
  - `newly_admitted_nodes = 63` (`62` deep interior nodes, elevation `-2944.6 m` to `-435.7 m`).
  - `deep_area_km2 = 3,691,410 km²` (`0.461 × ENCLOSED_OCEAN_MIN_AREA_KM2`).
  - `deep_prior_ocean_nodes = 0`.
  - Adding `newly_admitted` to the seed and re-solving closes numerically at `-417.79 m`
    (below the `-416.35 m` sill), but reclassifying at that level returns
    `deep_nodes_in_reclassified_ocean = 0` (`0.0%` reclassified as ocean).
- **H1b / Branch B (genuine basin-spill gap) confirmed:**
  - `sill_elevation_m = -416.3473596790218 m`
  - `capacity_below_sill_m3 = 5.500949136488648e18 m³`
  - `target_liquid_m3       = 5.501478666354910e18 m³` (`+5.2953e14 m³` above `C_-`)
  - `capacity_at_sill_m3    = 5.503500585951032e18 m³` (`+2.0219e15 m³` above target)
  - `jump_m3                = 2.551449462384640e15 m³` (`target_in_gap = true`)
  - The 62 deep nodes already hold `1.8952e15 m³` of liquid lake water and `6.4644e12 m³` of
    lake ice (plus `9.6838e8 m³` river water, `0` glacier ice), which remain separately booked
    in `trapped_water_volume_m3`.

**Decision:** Select **Branch B (explicit partial filling)** from Implementation plan (v2).
Keep `main_level = nextafter(spill_level, -inf)` so `levels <= sea_level_m` excludes the
receiving basin from the open-ocean mask, solve an explicit fill level `b <= spill_level` for
the receiving basin cells from their ice-adjusted floor `_liquid_floor`, store the compact
partial-fill descriptor on `World`, and integrate it geometrically in
`water_volume_for_sea_level(world, world.sea_level_m)` without reading `ocean_water_volume_m3`.
Hypothetical-level callers (slider, backfill, bootstrap) opt out of the stored fill.
