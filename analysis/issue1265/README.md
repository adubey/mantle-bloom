# Issue #1265: Flow loops in `hydro.flow_target`

## Takeaway

Every flow loop in `hydro.flow_target` across both Earth saves (280 and 98 loops) and generated non-Earth worlds (171 loops on a mature 67.4 Myr save, 24 loops on a freshly generated world) came from two exact topological bugs: (1) `lakes.build_lake_hierarchy` partitioned catchments by pure steepest descent while `_compute_flow_direction` routed non-sink nodes by channel preference, causing pit spill targets to land back inside their own channel-preferred catchments (the Manaus Amazon loop); and (2) unmerged sibling bodies that both drain (`drains_at_floor` siblings under sub-cell relief or tier-depth-capped siblings) published each other as spill targets instead of escalating to their parent's outlet. Sharing the channel-preferred `downhill_target` with `build_lake_hierarchy` and escalating mutually draining siblings via `_acyclic_spill_outlets` eliminates **100% of `flow_target` loops** (`flow_cycles(hydro.flow_target) == []`), drops `cycle_settlement` to **0.0 m³/s** everywhere, raises Amazon Atlantic mouth discharge **8.4×–8.5×** (3,550 → 29,710 m³/s on the 1,212-river Earth save; 1,678 → 14,283 m³/s on depth-informed), and keeps runtime, peak RSS, and water-ledger closure unchanged. (`ice_flow_target` cycles also drop from 183/36/8 → 0 on the two Earth saves and fresh `seed=42`, and from 95 → 3 on the 67.4 Myr generated save, where the 3 remaining 2-node pairs are glacier-margin ice-surface vs. bed reversals in `_ice_surface_flow_target`, outside `flow_target`.)

## Scorecard Table

Deterministic 1-step (100 kyr) runs on `origin/main` (`ba550ce6`, detached baseline worktree) vs. `gemini/issue-1265-flow-loops` (`8161d81a`). All runs executed sequentially with no other heavy runs active (`compute_budget.py` reported `RUN: nothing else is running`). Run-to-run variability is `0` for these deterministic single-step probes.

| Metric (units) | Control (`origin/main` @ `ba550ce6`) | Experiment (`issue-1265` @ `8161d81a`) | Δ | Variability / Noise | Gate / Target | Earth / Paper Ref | Status |
|---|---:|---:|---:|---:|---:|---:|---|
| Earth 1212-rivers: `flow_cycles` (count) | 280 | 0 | −280 | 0 | `== 0` | 0 (physical DAG) | `PASS` |
| Earth 1212-rivers: land area in loops (%) | 47.35 | 0.00 | −47.35 | 0 | `== 0` | 0% | `PASS` |
| Earth 1212-rivers: land area to ocean (%) | 42.49 | 86.01 | +43.52 | 0 | increase | ~82% exorheic | `PASS` |
| Earth 1212-rivers: Amazon-box `cycle_settlement` (m³/s) | 85,578.7 | 0.0 | −85,578.7 | 0 | `== 0` | 0 | `PASS` |
| Earth 1212-rivers: Manaus-box `cycle_settlement` (m³/s) | 52,907.8 | 0.0 | −52,907.8 | 0 | `== 0` | 0 | `PASS` |
| Earth 1212-rivers: Amazon mouth discharge (m³/s) | 3,550.2 | 29,710.0 | +26,159.8 | 0 | increase | ~205,600 (Earth) | `PASS` |
| Earth depth-informed: `flow_cycles` (count) | 98 | 0 | −98 | 0 | `== 0` | 0 | `PASS` |
| Earth depth-informed: Amazon-box `cycle_settlement` (m³/s) | 48,913.3 | 0.0 | −48,913.3 | 0 | `== 0` | 0 | `PASS` |
| Earth depth-informed: Amazon mouth discharge (m³/s) | 1,677.6 | 14,283.2 | +12,605.6 | 0 | increase | ~205,600 (Earth) | `PASS` |
| Generated 67.4 Myr (`seed443034896`): `flow_cycles` (count) | 171 | 0 | −171 | 0 | `== 0` | 0 | `PASS` |
| Generated 67.4 Myr: land area in loops (%) | 46.76 | 0.00 | −46.76 | 0 | `== 0` | 0% | `PASS` |
| Generated 67.4 Myr: global `cycle_settlement` (m³/s) | 5,575,141.4 | 0.0 | −5,575,141.4 | 0 | `== 0` | 0 | `PASS` |
| Generated fresh (`seed=42`, 2 steps): `flow_cycles` (count) | 24 | 0 | −24 | 0 | `== 0` | 0 | `PASS` |
| Generated fresh (`seed=42`): land area in loops (%) | 31.85 | 0.00 | −31.85 | 0 | `== 0` | 0% | `PASS` |
| Earth 1212-rivers: step runtime (s) | 16.18 | 16.09 | −0.09 | ±0.3 | comparable | — | `PASS` |
| Earth 1212-rivers: `land_water_ledger.residual_m3` (m³) | −680.0 | +150.1 | — | machine ε | ≈ 0 | 0 | `PASS` |

Note on Amazon mouth discharge: on this single 100 kyr step, Amazon ocean-draining area rises from **17.55% → 98.43%** (1212-rivers) and **15.56% → 90.77%** (depth-informed) and `cycle_settlement` drops to **0.0 m³/s**. Remaining gap between ~29,710 m³/s and real-Earth 205,600 m³/s is expected first-step behaviour unrelated to loops: in-transit river evaporation over the tropical lowland plus shallow floodplain lakes along the flat ETOPO Amazon basin that absorb first-step inflow (e.g. `mouth_type="lake"` reaches at `-2.56°, -56.96°` carrying 14,142 m³/s and `-3.77°, -62.89°` carrying 12,569 m³/s).

## Root Causes (Answers to Issue #1265 Questions)

1. **How do loops form?** Every edge on a non-sink land node is strictly downhill, so strictly downhill edges form a DAG and every cycle must include at least one pit spill edge. All 549 cycles observed on Control across the three saves fall into two exact mechanisms:
   - **Channel-preference vs. steepest-descent catchment mismatch** (243/280 loops on Earth 1212-rivers, 78/98 on Earth depth-informed, 16/171 on the 67.4 Myr generated save): `lakes.build_lake_hierarchy` built catchments via pure steepest descent (`_catchment_roots`) ignoring `prev_channel_depth`, whereas `_compute_flow_direction` routed non-sink nodes along the deepest downhill channel (`prev_channel_depth > 5.0 m`). When a ridge/sill node had a lower non-channel bank outside the pit but a deeper channel leading back into the pit, `build_lake_hierarchy` placed that node outside the pit's catchment and (aided by its channel-lowered `interface_pass_elevation`) chose it as the pit's `outlet_target_idx`.
   - **Unmerged mutually-draining sibling lake pairs** (37/280 on Earth 1212-rivers, 20/98 on Earth depth-informed, **155/171** on the 67.4 Myr generated save): In the Kruskal merge tree, every internal parent `P` has two children `(L, R)` whose outlets point into each other's subtrees (`L -> R` and `R -> L`). When both `L` and `R` drain without merging into `P` — because one or both have `drains_at_floor=True` (zero depth yields `z - relief < P.min_depth` in `_already_merged`), or a tier depth cap (`1800 m`) prevents merging, or `ever_spilling_ids` marked both across slices — `compute_spill_routing` and `solve_lakes_prognostic` published their individual `outlet_target_idx` values (and `hydrology.compute_hydrology` skipped updating `drains_at_floor` sinks after the lake solve), closing a 2-sink cycle.
2. **Do loops appear in generated (non-Earth) worlds?** Yes — heavily. Both the 67.4 Myr generated save (`171` loops, `46.76%` of land area) and a freshly generated `seed=42` world after 2 steps (`24` loops, `31.85%` of land area) exhibited the same two mechanisms, dominated by unmerged spilling sibling pairs.
3. **Role of ETOPO lowland sampling noise around Manaus:** ETOPO sampling noise creates the shallow 14.6 m pit (`43816` at `-3.17°, -59.32°`) behind a 25.5–29.6 m sill (`43817` at `-58.73°`, `43818` at `-58.14°`) east of Manaus. On the 1,212-river save, node `43818` (29.6 m) has a lower non-channel neighbor `43887` (12.2 m, downstream toward the Atlantic) and a deeper-channel neighbor `43817` (25.5 m, `chan=38.5 m`) leading back into pit `43816`. Because `_catchment_roots` ignored channel preference, it assigned `43818` to `43887`'s catchment and spilled `43816 -> 43818`, closing `43816 -> 43818 -> 43817 -> 43816`. Once `build_lake_hierarchy` shares `downhill_target`, `43818` belongs to `43816`'s catchment and the pit spills directly across the boundary edge `(43818, 43887)` to `43887` and on to the Atlantic.

## Pre-registration

- **Baseline (Control):** detached `origin/main` worktree at commit `ba550ce6` (`worktrees/issue-1265-baseline`).
- **Experiment:** branch `gemini/issue-1265-flow-loops` (`8161d81a`).
- **Saves & SHA-256:**
  1. `earth-etopo2022-natural-earth-1212-rivers-year0.bloom` (`391328f2907f2331887ad5a9fb90a83b8cbd2f9e7bdbba38fca6b711f2d01f4b`), 1 × 100 kyr
  2. `earth-etopo2022-natural-earth-1212-rivers-depth-informed-year0.bloom` (`9e5adee9749ca71c288c092fa186cef8b348225a10123ecb96583d93510765ba`), 1 × 100 kyr
  3. `mantle-bloom-seed443034896-67400000y.bloom` (`f0159205445a9a550bb04b45dac97ab11bbfb1b26245b29253f32c86a290f20a`), 1 × 100 kyr
  4. Generated non-Earth world (`seed=42`), 2 × 100 kyr
- **Commands:**
  ```bash
  PYTHONPATH=backend backend/.venv/bin/python bin/debug/flow_loops_ab.py \
    "<local-save>" --years 100000 --amazon --out "<scratch-output>.json"

  PYTHONPATH=backend backend/.venv/bin/python bin/debug/flow_loops_ab.py \
    --generate-seed 42 --steps 2 --years 100000 --out "<scratch-output>.json"
  ```
- **Runtime & Peak RSS (isolated runs, `compute_budget.py`: `RUN: nothing else is running`):**
  - Earth 1212-rivers: Control `16.18 s` / `1097.6 MB` vs. Experiment `16.09 s` / `1052.3 MB`
  - Earth depth-informed: Control `15.49 s` / `1100.0 MB` vs. Experiment `15.30 s` / `1095.8 MB`
  - Generated 67.4 Myr: Control `33.61 s` / `1121.5 MB` vs. Experiment `34.50 s` / `1130.5 MB`
  - Generated `seed=42` (2 steps): Control `13.71 s` / `908.8 MB` vs. Experiment `13.68 s` / `916.5 MB`
- **Full structured comparison:** [ab_comparison.json](ab_comparison.json)
