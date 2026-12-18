# Issue #1265: Flow loops in `hydro.flow_target`

## Pre-registration

- **Baseline (Control):** detached `origin/main` worktree at commit `ba550ce6` (`worktrees/issue-1265-baseline`).
- **Experiment:** branch `gemini/issue-1265-flow-loops` (shared channel-preferred `downhill_target` in `lakes.build_lake_hierarchy` plus `_acyclic_spill_outlets` escalation in `compute_spill_routing`, `floor_drain_targets`, and `solve_lakes_prognostic`, and post-solve update of active `drains_at_floor` sinks in `hydrology.compute_hydrology`).
- **Saves & horizons (one 100 kyr step each, plus 2 × 100 kyr steps on freshly generated seed 42):**
  1. `earth-etopo2022-natural-earth-1212-rivers-year0.bloom` (SHA-256 `391328f2907f2331887ad5a9fb90a83b8cbd2f9e7bdbba38fca6b711f2d01f4b`)
  2. `earth-etopo2022-natural-earth-1212-rivers-depth-informed-year0.bloom` (SHA-256 `9e5adee9749ca71c288c092fa186cef8b348225a10123ecb96583d93510765ba`)
  3. `mantle-bloom-seed443034896-67400000y.bloom` (SHA-256 `f0159205445a9a550bb04b45dac97ab11bbfb1b26245b29253f32c86a290f20a`)
  4. Generated non-Earth world (`seed=42`, 2 steps × 100 kyr).
- **Primary metrics & decision thresholds (deterministic 1-step runs; expected run-to-run variability = 0):**
  - `len(flow_cycles(hydro.flow_target))`: expect **drop to `0`** on every save and generated world (gate: `== 0`).
  - Land area draining into a loop: expect **drop to `0.0%`** (from 32–47% on Control).
  - Global and Amazon-box `cycle_settlement`: expect **drop to `0.0 m³/s`**.
  - Amazon Atlantic mouth discharge: expect **large increase** toward real-Earth ~205,600 m³/s (from trapped Manaus loop on Control).
- **Controls / invariants:**
  - `land_water_ledger.residual_m3` remains near floating-point zero on every save.
  - Step runtime remains comparable to Control (no quadratic graph search added).
