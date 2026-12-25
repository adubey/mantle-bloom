# Issue #1263: Fast approximation for Glacier March

## Summary and governing principles

This report preregisters and evaluates approximate solutions for Mantle-Bloom's end-of-step
glacier march (`_march_glacier` / `step_ice` / `solve_plastic_body`), complementing the
bit-identical exact optimization work in #1303 (PR #1308). Production defaults (`trend-1k`,
`d2`) remain untouched and bit-identical when the new opt-in `MarchCost` fields are off.

Governing principles (`docs/design-principles.md`):
- **#2 (useful pace):** Current marches dominate world steps (23–48 s per 100 kyr Density-4
  step; 3–5 min per 250 kyr Density-4 seed-30 step).
- **#3 (aggregate fast processes over long steps):** Any step-size / hold approximation must
  state and measure its step-split tolerance (0.25 vs 2×0.125 Myr; 1.0 vs 4×0.25 Myr) and
  drifting-sheet convergence against a 125 yr reference.
- **#6 (material accounting):** Ice, meltwater, calving, overflow, capped, and abraded
  material ledgers must close at least as well as `trend-1k` on every step.
- **#8 (process-specific physics):** Every arm retains an exact Nye plastic profile with full
  6-pass flotation/grounding and basal sliding at the accepted extent (no pure rescaling
  substitutes).
- **#9 (verify and validate):** Compare accuracy, downstream fields, branch stability, and
  wall/CPU cost against both `trend-1k` and `d2` from identical opening saves, plus a
  held-out save not used for threshold tuning.

## Preregistration

Written and committed on branch `gemini/issue-1263-approx-glacier-march` (base `origin/main`
`9e463d36`) before running any candidate approximation arms.

### Motivation from `HEAD` profiling (#1303 M1)

Full-step profiles in PR #1308 on `HEAD` show that after #1100's domain-build and 2,000 km
reach changes, `solve_plastic_body` accounts for **90.5%–96.3%** of Rust `step_ice` time
(with later-pass flotation sweeps taking 55%–65% of total `step_ice` effort), while all four
profiled workloads ran **183–400 substeps and held 0 years** — even when `trend-1k` declared
`settled=True` — because `MARCH_RESOLVE_MAX_BED_CUT_M = 0.01 m` blocks settle-hold on
glaciated worlds and `trend-1k` requires 3 × 30-substep windows (120 substeps) to reach
1 kyr intervals. Current `HEAD` per-stage timings on this machine will be recorded below
alongside the reference arms.

### Worlds and opening states

Every arm for a given world opens from exact identical save bytes.

| World label | Opening state | SHA-256 (prefix) | Horizon | Role |
|---|---|---|---|---|
| `gen5-250k` | `generate_world(5, node_density=0.25)` (7,866 nodes) | `e70bac94b68f` | 1 × 0.25 Myr | Limit-cycle / never-settling world (#822); 125 yr convergence & step-split |
| `gen30-250k` | `generate_world(30, num_plates=8)` (32,126 nodes) | `9ec8cd64701a` | 1 × 0.25 Myr | Drifting marine-terminating world (#822/#1303); 125 yr convergence |
| `young-d4` | `generate_world(0, node_density=4, climate_density=4, fluid_density=2)` warmed 0.1 Myr (125,125 nodes) | `c5cc3d8a90a5` | 1 × 0.1 Myr | Young Density-4 world (per-stage profile + timing) |
| `mature-d4` | `mantle-bloom-seed443034896-67400000y.bloom` (67.4 Myr, 127,936 nodes) | `f0159205445a` | 1 × 0.1 Myr | Mature Density-4 world (per-stage profile + timing) |
| `s649` | `mantle-bloom-seed649658380-6400000y.bloom` (6.4 Myr) | `06167cb4e45f` | 2 × 0.25 Myr | Diagnosis save (#822/#842: fast settle step 0, cycling step 1) |
| `s997` | `mantle-bloom-seed997271774-87400000y.bloom` (87.4 Myr) | `07971ee25cdb` | 1 × 0.25 Myr | Mature diagnosis save (#822/#842) + step-split test |
| `s628` *(held-out)* | `mantle-bloom-seed628977350-226700000y.bloom` (226.7 Myr) | `e5acdb30a642` | 1 × 0.1 Myr | Held-out acceptance save — unexamined until arms are frozen |

### Arms and expected effects

All candidate arms are opt-in `MarchCost` presets; default `trend-1k` and `d2` stay
bit-identical when the new fields are unset.

| Arm | Avenue | Mechanism | Expected march ratio vs `trend-1k` | Expected accuracy vs `trend-1k` |
|---|---|---|---|---|
| `d2` | Reference | Fixed 250 yr D2 march | > 1.0× | Reference |
| `d2-125` | Reference | Fixed 125 yr convergence control (`gen5-250k`, `gen30-250k`) | > 2.0× | Convergence reference |
| `trend-1k` | Reference | Production default | 1.00× | Baseline |
| `approx-root-loose` | A | `trend-1k` + `root_tolerance_m=2000` + `trial_flotation_passes=1` (exact 6-pass final profile) | 0.55–0.75× | Ice ≤ 0.2%, depth L1 ≤ 1% |
| `approx-pred` | A | `approx-root-loose` + clamped predictor–corrector/secant (`plastic_predictor_tol=0.005`, `|Δd| ≤ step_m`, topology-safe fallback, exact final profile) | 0.20–0.45× | Ice ≤ 0.5%, depth L1 ≤ 2% |
| `approx-bed-jump` | B | `trend-1k` + `recurrence=True` + D3 cumulative bed-budget jumps (`bed_budget_max_cut_m=5.0`) | 0.25–0.65× (settling), ~1.0× (drifting) | Ice ≤ 1.0%, depth L1 ≤ 5% |
| `approx-fast-ramp` | B | `approx-bed-jump` + pair-gated ramp 250→500→1000 yr (`trend_fast_ramp=True`) | 0.15–0.60× | Ice ≤ 1.0%, depth L1 ≤ 5% |
| `approx-semi-2k` | B (ablation) | `approx-fast-ramp` + `trend_max_substep_years=2000` + midpoint-extrapolated outer `(ref_depth, ref_heat)` | 0.12–0.40× | Tests whether removing 1-substep outer lag eliminates #822's +3–5% bias > 1 kyr |
| `approx-combined` | A + B | `approx-pred` + `approx-fast-ramp` | **0.08–0.30×** | Ice ≤ 1.0%, depth L1 ≤ 5% |

### Decision thresholds (gates for a promising arm)

1. **Cost (primary):** March wall time `≤ 0.50× trend-1k` on never-settling steps, with
   whole-step wall time, sea-level wall time, and peak RSS reported.
2. **Ice accuracy (same opening state):** Closing ice volume within `±1.0%` and area-weighted
   node-wise depth L1 `≤ 5.0%` vs `trend-1k` (and reported vs `d2`, plus `d2-125` on drifting
   sheets). Margin extent symmetric difference and sea level delta reported.
3. **Ledgers:** Ice-ledger closure `≤ max(1e-3, trend-1k closure + 1e-4)` and land-ledger
   closure `≤ 1e-3` on every step.
4. **Branch stability:** No unexplained `> 20%` single-substep ice move (`worst_substep_move
   ≤ 0.20`).
5. **Downstream fields:** Basal sliding L1, applied glacial abrasion (total & L1), total
   meltwater release, and retained frozen precipitation within `≤ 5%` of `trend-1k`.
6. **Step-size consistency (Principle #3):** Step-split gap (`1 × 0.25 Myr` vs `2 × 0.125 Myr`
   on `gen5` and `s997`; `1 × 1.0 Myr` vs `4 × 0.25 Myr` on `gen5`) no worse than
   `max(10%, trend-1k gap + 2%)`.
7. **Parity:** Both Rust and Python implement the approximate solver and march paths with
   unit-test parity verification.

### Controls and execution protocol

- One fresh process per arm, executed sequentially and alone on this 8 GB Apple Silicon host
  after checking `bin/compute_budget.py`.
- Timing runs execute with `MANTLE_BLOOM_ICE_PROFILE` disabled; per-stage timings and build/
  predictor counters are collected in a separate `--profile-stages` pass.
- Wall-time ratios within ±10% on this single-host setup are treated as noise; larger gains
  (≥ 2×) are verified with repeated timing checks on the primary Density-4 worlds.

## Results

*(Pending — baseline HEAD profile and candidate arm runs to follow commit of this preregistration.)*
