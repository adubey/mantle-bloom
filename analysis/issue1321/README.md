# Issue #1321 — Fine-step shoreline water-inventory transient

**Base commit (`origin/main`):** `80ddd1cd9a79f576eeb07afb1f8b13caea1994be` (PR #1327 merged)
**Historical baseline in issue:** `d9ff10bd6e11b04ee4e2f69acd3fafb8b760feda`
**RFC:** [RFC 0025](../../rfc/0025-planet-parameters.md) (tracking [#1283](https://github.com/adubey/mantle-bloom/issues/1283))

## Milestone 1 — Reproduction and attribution

### 1. Default `80ddd1cd` runs (all four issue rows)

Using `bin/debug/probe_1321_shoreline.py` against a detached `80ddd1cd` baseline worktree
(`rust_available=true`, `expected_sha` verified, imports verified inside the baseline tree):

| Set | Row | Start age | Historical `d9ff10bd` fine peak | `80ddd1cd` worst `R_i/T_i` | Worst step | `80ddd1cd` peak rel | Result | Runtime |
|---|---|---:|---:|---:|---:|---:|---|---:|
| Dev | `heldout large_low_g:1:14229705` | 0 Myr | `3.673e-4` | `0.9983` | 9 | `1.189e-8` | PASS (50/50) | 4m12s |
| Dev | `heldout small_high_g:0:62943655` | 0 Myr | `4.124e-5` | `0.9907` | 33 | `1.071e-8` | PASS (50/50) | 27m36s |
| Verif | `eval20 small_high_g:1:780323822` | 0 Myr | `6.288e-5` | `0.9651` | 42 | `1.077e-8` | PASS (50/50) | 4m40s |
| Verif | `eval20 earth_control:3:50511259` | 30 Myr | `1.689e-3` | `0.9812` | 46 | `8.610e-9` | PASS (50/50 + 30 aging) | 5m18s |

*Note on passing `R_i/T_i`:* `_bisect_sea_level` stops as soon as `|V - target| < T`, where
`T` equals the gate's solver tolerance. Passing rows naturally land anywhere in `[0, 1)`; values
of `0.965–0.998` are the normal convergence band, not near misses.

Between `d9ff10bd` and `80ddd1cd`, `backend/app/hydroclimate/eustasy.py` had no solver logic
changes. The only simulation default change affecting trajectories was PR #1325 (`b9c233d0`),
which switched `ice_sheet.MARCH_COST` from `"trend-1k"` to `"approx-pred-tight"`.

**Verification target for Milestone 2:** Because PR #1325 shifted the four default rows onto
passing trajectories, Milestone 2 will verify against (a) the deterministic synthetic saddle
and occupied-basin regressions (failing before fix, passing after), (b) the reproducible
`--march-preset trend-1k` `heldout large_low_g:1:14229705` run on `80ddd1cd` below, and
(c) all four default `80ddd1cd` rows remaining passing.

### 2. Reproducible failing run on `80ddd1cd` (`--march-preset trend-1k`)

Command:

```bash
PYTHONPATH="backend:bin/debug:<issue>/bin/debug" backend/.venv/bin/python \
  -m probe_1321_shoreline \
  --expected-root "$baseline" \
  --expected-sha 80ddd1cd9a79f576eeb07afb1f8b13caea1994be \
  --cohort heldout \
  --row large_low_g:1:14229705 \
  --march-preset trend-1k \
  --stop-after-recovery \
  --out "$captures/baseline/large_low_g-14229705-trend1k.json"
```

Result: reproduces the exact historical peak residual (`3.672961369847095e-4`) from
`analysis/issue1283/interim_failures.json` at step 28 (28 Myr), recovering at step 29:

| Step | Age (Myr) | `sea_level_m` | `ocean_node_count` | `glacier_m3` | `lake_liquid_m3` | `trapped_m3` | `R/T` | `shoreline_matches_budget` |
|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 26 | 26 | `-413.76` | 20,926 | `1.099e15` | `1.501e15` | `2.605e15` | `0.220` | `true` |
| 27 | 27 | `-413.93` | 20,998 | `9.028e14` | `2.114e15` | `3.028e15` | `0.484` | `true` |
| **28** | **28** | **`-416.35`** | **21,031** | **`8.936e14`** | **`2.492e15`** | **`3.397e15`** | **`30,826.3`** | **`false`** |
| 29 | 29 | `-424.61` | 21,045 | `1.359e15` | `2.476e15` | `3.847e15` | `0.223` | `true` |

`conserved_changed_from_start = false` and `mutated_after_solve = false` (signed residual and
all conserved owners checked) across every executed step.

### 3. Entry and recovery mechanism (steps 27 → 28 → 29)

- **Entry (27 → 28):** Sea level fell from `-413.93 m` to `-416.35 m` while visible lake liquid
  grew by `+3.78e14 m³` (`trapped_m3` rose `+3.69e14 m³`), lowering the liquid ocean target by
  `3.69e14 m³` into the step-28 sill bracket. Because step 27's sea level (`-413.93 m`) was
  *above* step 28's sill (`-416.35 m`) without admitting these 62 nodes, the sill or basin
  connectivity also shifted between steps 27 and 28 (`total_node_count`: 31,069 → 31,054).
- **Recovery (28 → 29):** A plate split occurred (`plate_count`: 28 → 29, `total_node_count`:
  31,054 → 31,081) and glacier ice grew by `+4.65e14 m³` (nearly matching the `5.30e14 m³`
  excess over `C_-`), dropping sea level to `-424.61 m` (below the `-416.35 m` sill) and
  restoring representability.
- *Limitation recorded per plan v2 §2.5:* because node counts changed across all three steps
  (31,069 → 31,054 → 31,081), per-step opening/resampled-mask arrays were not dumped into the
  summary capture; the exact frozen-state analysis is at the failing step (28).

### 4. Frozen-state counterfactual attribution (step 28)

- **H3 (post-solve mutation) ruled out:** `mutated_after_solve = false` across signed residual,
  `sea_level_m`, `ocean_water_volume_m3`, `reference_water_volume_m3`,
  `water_inventory_multiplier`, `liquid`, and `trapped`.
- **H2 (solver/observer disagreement) ruled out:** `flood_vs_observer_diff_nodes = 0`, both
  yield `5.503500585951032e18 m³`.
- **H1a / Branch A (seed classification lag) ruled out:**
  - `newly_admitted_nodes = 63` (`62` deep interior nodes, bed `-2944.6 m` to `-435.7 m`).
  - `deep_area_km2 = 3,691,410 km²` (`0.461 × ENCLOSED_OCEAN_MIN_AREA_KM2`).
  - `deep_prior_ocean_nodes = 0`.
  - Adding `newly_admitted` to the seed and re-solving closes numerically at `-417.79 m`, but
    reclassifying at that level returns `deep_nodes_in_reclassified_ocean = 0` (`0.0%`).
- **H1b / Branch B (occupied-basin spill gap) confirmed:**
  - `sill_elevation_m = -416.3473596790218 m`
  - `capacity_below_sill_m3 (C_-) = 5.500949136488648e18 m³`
  - `target_liquid_m3            = 5.501478666354910e18 m³` (`+5.2953e14 m³` above `C_-`)
  - `capacity_at_sill_m3 (C_+)   = 5.503500585951032e18 m³` (`+2.0219e15 m³` above target)
  - `jump_m3 (bedrock-to-sill)   = 2.551449462384640e15 m³`
  - **Existing lake occupancy in the 62 deep nodes (thresholded at `_LAKE_MIN_TRAPPED_DEPTH_M = 1.0 m`):**
    - `deep_booked_lake_liquid_m3` = `1.895208757258503e15 m³`
    - `deep_sub1m_lake_liquid_m3`  = `0.0 m³`
    - `deep_lake_ice_m3`           = `6.464375609381342e12 m³`
    - `deep_under_sill_lake_m3`    = `1.901673132867884e15 m³` (**`74.53%`** of `jump_m3`, **`94.05%`** of the `2.0219e15 m³` residual!)
    - `deep_max_lake_surface_m`    = `-425.88 m` (`9.53 m` below the `-416.35 m` sill)
    - `deep_free_capacity_above_lake_m3` = `6.497763295158532e14 m³` (`1.90167e15 + 6.49776e14 = 2.55145e15 = jump_m3`)
  - Thus the `5.2953e14 m³` excess above `C_-` fits physically **on top of** the existing lake
    surface (`5.2953e14 < 6.4978e14 m³`).

### 5. Decision for Milestone 2 (revised Branch B for occupied basins)

Select **Branch B (explicit partial filling above the occupied surface)**:
1. Keep `main_level = np.nextafter(spill_level, -np.inf)` so `levels <= sea_level_m` excludes
   the receiving basin from the open-ocean mask.
2. On the receiving basin cells `B = {i : levels[i] == spill_level}`, solve an explicit fill
   elevation `b <= spill_level` above the **occupied liquid floor**
   `lake_floor = max(floor, elevation + booked_lake_depth + lake_ice_m)` (where
   `booked_lake_depth` respects `_LAKE_MIN_TRAPPED_DEPTH_M = 1.0 m`), so existing trapped lake
   water+ice is never double-counted or displaced beneath the new fill.
3. Store the compact partial-fill descriptor (`spill_level_m`, `fill_level_m`, `node_indices`,
   `node_count`) on `World` (optional, defaults to `None` for full legacy save compatibility).
4. Integrate it geometrically in `water_volume_for_sea_level(world, world.sea_level_m)` using
   `lake_floor` (never reading `ocean_water_volume_m3`), while hypothetical-level callers
   (slider, backfill, bootstrap) pass `include_partial_fill=False`.
5. Clear `partial_ocean_fill = None` at the start of the next `update_sea_level(world)` so it
   never lingers or double-counts into `lake_depth` / `lake_water_ledger`.

### 6. Baseline `--earth-parity` (G0 seed 11 on `80ddd1cd`)

Captured to `$HOME/mantle-bloom-captures/issue-1321/baseline/earth-parity.json` with all 10
climate fields plus `elevation`, `lake_depth`, `lake_ice_m`, `river_water_m`, and
`glacier_depth` hashes. `step_1myr` passes `shoreline_matches_budget = true`.

### 7. Additional notes

- **3.1% outlier (`eval20 small_high_g:18:162868850`, 200 Myr):** Recorded in
  `analysis/issue1283/interim_failures.json` (`0.03107`); out of scope for the four-row matrix
  here. Mechanism remains unconfirmed and should be tracked as a follow-up under #1283.
- **Reduced-reproducer search:** Not run separately because the pre-PR-#1325 `trend-1k` run
  already provides a fast (~2m22s) exact reproduction on `80ddd1cd`, and the 4-cell occupied
  saddle fixture reproduces the exact geometry in `< 10 ms`.
