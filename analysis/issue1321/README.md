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
passing trajectories, Milestone 2 verifies against:
1. Deterministic synthetic regressions (4-cell saddle, occupied basin, perched lake, multi-step
   `step_world`, save/load, perturbed-fill detection) — failing before fix, passing after.
2. Three reproducible `--march-preset trend-1k` failing rows on `80ddd1cd` (below):
   - dev: `heldout large_low_g:1:14229705` (step 28, `3.672961e-4`, `occupied_frac = 0.7453`)
   - verif: `eval20 small_high_g:1:780323822` (step 37, `6.288099e-5`, `occupied_frac = 1.3201`)
   - verif: `eval20 earth_control:3:50511259` (step 30, `1.688868e-3`, `occupied_frac = 0.0156`)
3. All four default `80ddd1cd` rows remaining passing (parity check).

### 2. Reproducible failing runs on `80ddd1cd` (`--march-preset trend-1k`)

Command (example for `large_low_g:1:14229705`):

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

All three tested rows reproduced their exact historical peaks from
`analysis/issue1283/interim_failures.json` (`worktree_dirty=false`, `aging_failures=[]`):

| Role | Row | Fail step | Peak `rel` | `R/T` | Deep nodes | `occupied_frac` | Branch B above `occupied_floor` | Steps with march gaps |
|---|---|---:|---:|---:|---:|---:|---|---|
| Dev | `heldout large_low_g:1:14229705` | 28 | `3.672961e-4` | `30,826.3` | 62 | `0.7453` | feasible (`b=-449.46 m`, res `0.0`) | none |
| Verif | `eval20 small_high_g:1:780323822` | 37 | `6.288099e-5` | `5,650.2` | 16 | `1.3201` | infeasible (`excess=1.88e12 > free=3.01e10`) | step 35 (1, max `90.8`) |
| Verif | `eval20 earth_control:3:50511259` | 30 | `1.688868e-3` | `190,172.8` | 124 | `0.0156` | feasible (`b=-1644.35 m`, res `0.0`) | step 31 (1,876, max `188,088.2`) |

In every case, `seed_retry` reclassified `0` deep nodes as ocean (`deep_area` `0.008–0.461×`
`ENCLOSED_OCEAN_MIN_AREA_KM2`, `deep_prior_ocean_nodes = 0`).

Step-by-step table for `large_low_g:1:14229705` (`trend-1k`):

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

### 5. Decision for Milestone 2 (revised Branch B for empty, occupied, and perched basins)

Select **Branch B (explicit partial filling)** with an explicit `use_occupied_floor` flag:
1. Keep `main_level = np.nextafter(spill_level, -np.inf)` so `levels <= sea_level_m` excludes
   the receiving basin from the open-ocean mask.
2. On the receiving basin cells `B = {i : levels[i] == spill_level}`:
   - When the excess above `C_-` fits within the free capacity above the occupied liquid floor
     `occ = floor + booked_lake_depth + lake_ice_m + river_water_m` (respecting
     `_LAKE_MIN_TRAPPED_DEPTH_M = 1.0 m`), solve `b <= spill_level` above `occ`
     (`use_occupied_floor = True`), as in `large_low_g:1:14229705` step 28 and
     `earth_control:3:50511259` step 30.
   - Otherwise (e.g. a perched inland lake with `occupied_frac > 1`, like
     `small_high_g:1:780323822` step 37), **owner decision (2026-12-26):** return `None` and
     leave the residual visible rather than double-counting inside an occupied lake. Perched
     lake-over-sill spilling is tracked as a follow-up under #1283.
3. Store the compact partial-fill descriptor (`spill_level_m`, `fill_level_m`, `node_indices`,
   `node_count`, `elevations_sum`, `use_occupied_floor`) on `World` (optional, defaults to
   `None` for full legacy save compatibility).
4. Integrate it geometrically in `water_volume_for_sea_level(world, world.sea_level_m)` from
   `(fill_level_m, node_indices, current occupied floor)` — never reading `ocean_water_volume_m3`
   — and return `0.0` when `_seed_anchor` is `None` (cache-less / compact save load).
   Hypothetical-level callers (slider, backfill, bootstrap) pass `include_partial_fill=False`.
5. **Owner decision (2026-12-26):** Keep `partial_ocean_fill` as an end-of-step shoreline
   accounting fill (no `lake_depth` / `lake_water_ledger` handoff), cleared at the start of the
   next `update_sea_level(world)` call. Only ordinary evolution (`world.py`) passes
   `partial_fill=True`; generation snapping, settlement, and live edits leave it `False`.
6. **Note on `_march_sea_level`:** In `large_low_g:1:14229705`, zero march gaps occurred; in
   `small_high_g:1:780323822` and `earth_control:3:50511259`, march gaps occurred at steps 35 and
   31 respectively. Milestone 2 keeps the fix scoped to `eustasy.update_sea_level` (the conserved
   evolution shoreline); `_march_sea_level` only updates the private glacier-march ocean mask and
   is unaffected by the final shoreline check.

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

## Milestone 2 & 3 — Branch B implementation and verification

### Implementation

- Added optional `World.partial_ocean_fill: dict | None = None` (`backend/app/world.py`) storing
  `{spill_level_m, fill_level_m, node_indices, node_count, use_occupied_floor}` (JSON-native,
  no stored volume, defaults to `None` for legacy saves).
- Added `_occupied_liquid_floor`, `_partial_fill_volume_m3`, `_find_spill_bracket`,
  `_bisect_fill_level`, and `_solve_partial_ocean_fill` in `backend/app/hydroclimate/eustasy.py`,
  invoked by `update_sea_level` only when the standard connected solve finishes outside tolerance.
- Added `include_partial_fill: bool = True` to `water_volume_for_sea_level`, opting out in
  `initialize_water_budget`, `set_sea_level_via_water_budget`, `hydrology.py` march bootstrap,
  and `main.py` slider/backfill callers.
- Added unit tests in `backend/unit_tests/test_eustasy.py` (Rust + Python saddle evolution,
  occupied and perched basins, unequal areas, non-circular perturbation detection, next-solve
  clearing) and documented the behavior in `docs/simulation-model/oceans.md`.

### Before / after verification (`80ddd1cd` → `71bdb6ec`, `--march-preset trend-1k`)

Compact summary: [`fine_schedule_summary.json`](fine_schedule_summary.json).

| Row | Baseline (`80ddd1cd`, `trend-1k`) | Fixed (`71bdb6ec`, `dirty=false`) | Worst `R/T` (step) | Start hash | Final ledger | Runtime |
|---|---|---|---:|---|---|---:|
| `heldout large_low_g:1:14229705` (0 Myr, occupied `0.7453`) | FAIL @ 28 (`R/T=30,826.3`, `rel=3.673e-4`) | **PASS (50/50)** | `0.9994` (43) | bit-identical | ok | 330.6s |
| `eval20 earth_control:3:50511259` (30 Myr, empty `0.0156`) | FAIL @ 30 (`R/T=190,172.8`, `rel=1.689e-3`) | **PASS (50/50 + 30 aging)** | `0.9633` (33) | bit-identical | ok | 335.7s |
| `eval20 small_high_g:1:780323822` (0 Myr, perched `1.3201`) | FAIL @ 37 (`R/T=5,650.2`, `rel=6.288e-5`) | *not re-run on `71bdb6ec`; expected to fail (perched lake refused by owner decision 2026-12-26, deferred under #1283)* | — | — | — | — |

`conserved_changed_from_start = false` across all 100 observed fine steps on `71bdb6ec`.

### G0 Earth parity (seed 11, gen + 1 Myr)

Comparing `baseline/earth-parity.json` (`80ddd1cd`) against `fixed/earth-parity.json`:
- `generation_bit_identical = true` (all 10 climate fields + elevation + lake/river/glacier arrays)
- `step_1myr_bit_identical = true` (all 10 climate fields + elevation + lake/river/glacier arrays + `sea_level_m` + `ocean_water_volume_m3`)

No Earth-default re-baseline is required for unaffected steps.
